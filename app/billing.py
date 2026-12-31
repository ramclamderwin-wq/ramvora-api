from __future__ import annotations

import os
import logging
from datetime import datetime, timezone, timedelta
import secrets
from typing import Any

import stripe
from cryptography.fernet import Fernet
from app.security import (
    apply_stripe_subscription_event, checkout_key_delivery, mark_checkout_email_sent,
    provision_checkout_key, record_stripe_event, get_key_record_by_customer_id,
    create_recovery_code, prepare_recovery_key, mark_recovery_email_sent,
    apply_customer_hold_event, claim_checkout_email_delivery, release_checkout_email_delivery,
    customer_products, end_entitlements_except, set_entitlement,
    attach_subscription_to_account,
)
from app.products import default_product, get_product, price_lookup
from app.email_delivery import send_api_key_email, send_recovery_code_email

# The original product's plans (sign-up product) come from the registry. Names and
# environment variables are unchanged: STRIPE_PRICE_STARTER, PLAN_STARTER_MONTHLY_LIMIT...
_SIGNUP_PRODUCT = default_product()
PLAN_PRICE_ENV = {plan.id: plan.stripe_price_env for plan in _SIGNUP_PRODUCT.paid_plans}
PLAN_LIMIT_ENV = {plan.id: plan.quota_env for plan in _SIGNUP_PRODUCT.plans if plan.quota_env}
DEFAULT_LIMITS = {plan.id: plan.monthly_quota for plan in _SIGNUP_PRODUCT.plans}
logger = logging.getLogger(__name__)


def _configure() -> stripe.StripeClient:
    secret = os.getenv("STRIPE_SECRET_KEY")
    if not secret:
        raise RuntimeError("Stripe billing is not configured.")
    # Keep credentials scoped to this client; do not mutate SDK global state.
    return stripe.StripeClient(secret, max_network_retries=2)


def _monthly_limit(plan: str) -> int:
    env_name = PLAN_LIMIT_ENV.get(plan)
    return int(os.getenv(env_name, str(DEFAULT_LIMITS[plan])) if env_name else DEFAULT_LIMITS[plan])


def _within_payment_grace(record: dict[str, Any]) -> bool:
    started = record.get("past_due_since")
    if not started:
        return False
    try:
        past_due_at = datetime.fromisoformat(started)
    except (TypeError, ValueError):
        return False
    if past_due_at.tzinfo is None:
        past_due_at = past_due_at.replace(tzinfo=timezone.utc)
    grace_hours = int(os.getenv("PAYMENT_GRACE_HOURS", "72"))
    return datetime.now(timezone.utc) - past_due_at <= timedelta(hours=grace_hours)


def _stripe_period_value(subscription: Any, field: str) -> str | None:
    value = subscription.get(field)
    if value is None:
        # Newer Stripe API versions may expose billing periods on subscription items.
        items = (subscription.get("items") or {}).get("data") or []
        value = next((item.get(field) for item in items if item.get(field) is not None), None)
    if value is None:
        return None
    try:
        return datetime.fromtimestamp(int(value), timezone.utc).isoformat()
    except (TypeError, ValueError, OSError):
        logger.warning("Stripe subscription returned an invalid %s timestamp.", field)
        return None


def create_checkout_session(plan: str, email: str) -> str:
    client = _configure()
    if not all(os.getenv(name) for name in ("API_KEY_ENCRYPTION_KEY", "RESEND_API_KEY", "FROM_EMAIL")):
        raise RuntimeError("Secure API-key encryption and email delivery must be configured before accepting paid signups.")
    try:
        Fernet(os.environ["API_KEY_ENCRYPTION_KEY"].encode("ascii"))
    except (ValueError, TypeError, KeyError) as exc:
        raise RuntimeError("API_KEY_ENCRYPTION_KEY must be a valid Fernet key before accepting paid signups.") from exc
    price_id = os.getenv(PLAN_PRICE_ENV[plan])
    if not price_id:
        raise RuntimeError(f"The Stripe price for {plan} is not configured.")
    success_url = os.getenv("CHECKOUT_SUCCESS_URL")
    cancel_url = os.getenv("CHECKOUT_CANCEL_URL")
    if not success_url or not cancel_url:
        raise RuntimeError("Checkout success and cancel URLs are not configured.")
    session = client.v1.checkout.sessions.create(params={
        "mode": "subscription",
        "customer_email": email,
        "line_items": [{"price": price_id, "quantity": 1}],
        "success_url": success_url,
        "cancel_url": cancel_url,
        "metadata": {"plan": plan, "signup_email": email},
        "subscription_data": {"metadata": {"plan": plan, "signup_email": email}},
    })
    return str(session.url)


def cancel_customer_subscriptions(customer_id: str) -> None:
    """Cancel all non-terminal subscriptions before local customer data is erased."""
    client = _configure()
    subscriptions = client.v1.subscriptions.list(params={"customer": customer_id, "status": "all", "limit": 100})
    for subscription in subscriptions.get("data", []):
        status = str(subscription.get("status", ""))
        subscription_id = str(subscription.get("id") or "")
        if subscription_id and status not in {"canceled", "incomplete_expired"}:
            client.v1.subscriptions.cancel(subscription_id)


def create_portal_session(key_record: dict[str, Any], return_url: str | None = None) -> str:
    client = _configure()
    customer_id = key_record.get("stripe_customer_id")
    if not customer_id:
        raise ValueError("No Stripe customer is associated with this API key.")
    return_url = return_url or os.getenv("CUSTOMER_PORTAL_RETURN_URL")
    if not return_url:
        raise RuntimeError("Customer portal return URL is not configured.")
    return str(
        client.v1.billing_portal.sessions.create(params={"customer": customer_id, "return_url": return_url}).url
    )


def request_api_key_recovery(email: str) -> None:
    client = _configure()
    if not all(os.getenv(name) for name in ("API_KEY_ENCRYPTION_KEY", "RESEND_API_KEY", "FROM_EMAIL")):
        raise RuntimeError("Secure key encryption and email delivery are not configured.")
    try:
        Fernet(os.environ["API_KEY_ENCRYPTION_KEY"].encode("ascii"))
    except (ValueError, TypeError, KeyError) as exc:
        raise RuntimeError("API_KEY_ENCRYPTION_KEY is invalid.") from exc
    try:
        customers = client.v1.customers.list(params={"email": email, "limit": 10})
    except Exception:
        logger.warning("Stripe customer lookup failed during account recovery.")
        return
    for customer in customers.get("data", []):
        customer_id = str(customer.get("id") or "")
        record = get_key_record_by_customer_id(customer_id)
        if not record or not record["active"] or not record.get("subscription_id"):
            continue
        subscription = client.v1.subscriptions.retrieve(record["subscription_id"])
        status = str(subscription.get("status", "canceled"))
        if status not in {"active", "trialing", "past_due"}:
            continue
        if status == "past_due" and not _within_payment_grace(record):
            continue
        code = f"{secrets.randbelow(1_000_000):06d}"
        create_recovery_code(email, customer_id, code)
        try:
            send_recovery_code_email(email, code)
        except Exception:
            logger.warning("Recovery email delivery failed.")
        return
    # Do not disclose whether an email has an account or active subscription.


def confirm_api_key_recovery(email: str, code: str) -> None:
    client = _configure()
    # Validate billing eligibility before consuming the one-time code or rotating credentials.
    # Rotation and encrypted pending delivery are committed atomically; retries reuse that key.
    try:
        customers = client.v1.customers.list(params={"email": email, "limit": 10})
    except Exception as exc:
        raise RuntimeError("Unable to verify the billing account for recovery.") from exc
    for customer in customers.get("data", []):
        customer_id = str(customer.get("id") or "")
        record = get_key_record_by_customer_id(customer_id)
        if not record or not record["active"] or not record.get("subscription_id"):
            continue
        subscription = client.v1.subscriptions.retrieve(record["subscription_id"])
        status = str(subscription.get("status", "canceled"))
        if status not in {"active", "trialing", "past_due"}:
            continue
        if status == "past_due" and not _within_payment_grace(record):
            continue
        new_key = prepare_recovery_key(email, code, customer_id, record["id"])
        if not new_key:
            continue
        send_api_key_email(email, new_key)
        mark_recovery_email_sent(email, code)
        return
    raise ValueError("The recovery code is invalid, expired, or already used, or the account is not eligible.")

def _subscription_plan(subscription: Any) -> str | None:
    """Resolve one unambiguous plan from all configured subscription item prices."""
    items = subscription.get("items") or {}
    data = items.get("data") or []
    configured_prices = {
        os.getenv(env_name): plan
        for plan, env_name in PLAN_PRICE_ENV.items()
        if os.getenv(env_name)
    }
    matched = {
        configured_prices.get(str((item.get("price") or {}).get("id")))
        for item in data
        if str((item.get("price") or {}).get("id")) in configured_prices
    }
    matched.discard(None)
    if len(matched) > 1:
        logger.error("Stripe subscription has multiple configured plan prices; retaining the existing entitlement.")
        return None
    if len(matched) == 1:
        return next(iter(matched))
    metadata = subscription.get("metadata") or {}
    plan = metadata.get("plan")
    return plan if plan in PLAN_PRICE_ENV else None


def _invoice_subscription_id(invoice: Any) -> str | None:
    subscription_id = invoice.get("subscription")
    if subscription_id:
        return str(subscription_id)
    parent = invoice.get("parent") or {}
    details = parent.get("subscription_details") or {}
    subscription_id = details.get("subscription")
    return str(subscription_id) if subscription_id else None


def _apply_subscription_event(event: Any, event_type: str, subscription_id: str) -> str:
    event_obj = event["data"]["object"]
    try:
        # Always reconcile against Stripe's current object. A delayed webhook
        # must not overwrite a newer subscription state with an old snapshot.
        current = _configure().v1.subscriptions.retrieve(subscription_id)
    except Exception:
        if event_type == "customer.subscription.deleted":
            current = event_obj
        else:
            raise
    status = str(current.get("status", event_obj.get("status", "canceled")))
    if current.get("pause_collection"):
        status = "paused"
    plan = _subscription_plan(current) or _subscription_plan(event_obj)
    customer_id = current.get("customer") or event_obj.get("customer")
    event_id = event.get("id")
    if not event_id:
        raise ValueError("Stripe webhook event is missing its event ID.")
    outcome = apply_stripe_subscription_event(
        str(event_id),
        int(event.get("created") or 0),
        event_type,
        subscription_id,
        status,
        plan,
        str(customer_id) if customer_id else None,
        _monthly_limit(plan) if plan else None,
        _stripe_period_value(current, "current_period_start"),
        _stripe_period_value(current, "current_period_end"),
    )
    if customer_id:
        sync_product_entitlements(str(customer_id), current, status)
    return outcome


def sync_product_entitlements(customer_id: str, subscription: Any, status: str) -> list[str]:
    """Mirror additional products on the subscription into product_entitlements.

    One Stripe subscription carries one item per product. The original product's
    item is handled by the existing plan logic (unchanged); every other item whose
    price is configured in the registry becomes an entitlement for that product.
    Products removed from the subscription are marked ended.
    """
    record = get_key_record_by_customer_id(customer_id)
    if not record:
        return []
    lookup = price_lookup()
    access = "active" if status in ("active", "trialing", "past_due") else status
    kept: set[str] = set()
    for item in ((subscription.get("items") or {}).get("data") or []):
        match = lookup.get(str((item.get("price") or {}).get("id")))
        if not match or match[0].id == default_product().id:
            continue
        product, plan = match
        set_entitlement(int(record["id"]), product.id, plan.id, plan.quota, access,
                        str(item.get("id")) if item.get("id") else None)
        kept.add(product.id)
    end_entitlements_except(int(record["id"]), kept)
    return sorted(kept)


def add_product_to_subscription(key_record: dict[str, Any], product_id: str, plan_id: str) -> dict[str, str]:
    """Add another product to the customer's existing subscription (one bill).

    Stripe prorates the new item. Access starts when Stripe confirms the change
    (customer.subscription.updated webhook), never before.
    """
    product = get_product(product_id)
    if not product or not product.purchasable:
        raise ValueError("That product is not available to add.")
    plan = product.plan(plan_id)
    if not plan:
        raise ValueError("Unknown plan for that product.")
    if product.id in customer_products(key_record):
        raise ValueError("Your account already has that product. Use the billing portal to change plans.")
    subscription_id = key_record.get("subscription_id")
    if not subscription_id:
        raise LookupError("This account has no subscription to add a product to.")
    if not plan.stripe_price_id:
        raise RuntimeError(f"The Stripe price for {product.id}/{plan.id} is not configured.")
    item = _configure().v1.subscription_items.create(params={
        "subscription": str(subscription_id),
        "price": plan.stripe_price_id,
        "quantity": 1,
        "proration_behavior": "create_prorations",
        "metadata": {"product": product.id, "plan": plan.id},
    })
    return {"status": "pending_confirmation", "product": product.id, "plan": plan.id,
            "subscription_item_id": str(item.get("id") or "")}


def _deliver_checkout_key(session: Any) -> str:
    if session.get("status") != "complete" or session.get("mode") != "subscription":
        return "not_complete"
    if session.get("payment_status") not in {"paid", "no_payment_required"}:
        return "payment_pending"
    metadata = session.get("metadata") or {}
    if metadata.get("account_id"):
        return _link_account_checkout(session, metadata)
    session_id = str(session.get("id") or "")
    subscription_id = session.get("subscription")
    customer_id = session.get("customer")
    email = (
        (session.get("customer_details") or {}).get("email")
        or session.get("customer_email")
        or metadata.get("signup_email")
    )
    if not session_id or not subscription_id or not customer_id or not email:
        raise ValueError("Completed Checkout session is missing customer or subscription details.")
    current = _configure().v1.subscriptions.retrieve(str(subscription_id))
    status = str(current.get("status", "incomplete"))
    if status not in {"active", "trialing"}:
        raise RuntimeError("The Stripe subscription is not active yet; key delivery will retry.")
    plan = _subscription_plan(current) or metadata.get("plan")
    if plan not in PLAN_PRICE_ENV:
        raise ValueError("Unable to map the completed Checkout subscription to a configured plan.")
    provision_checkout_key(
        session_id, str(email), plan, str(customer_id), str(subscription_id),
        _monthly_limit(plan),
        current_period_start=_stripe_period_value(current, "current_period_start"),
        current_period_end=_stripe_period_value(current, "current_period_end"),
    )
    delivery = checkout_key_delivery(session_id)
    if not delivery:
        raise RuntimeError("The provisioned API key could not be loaded for email delivery.")
    if not delivery["email_sent_at"]:
        if not claim_checkout_email_delivery(session_id):
            return "delivery_in_progress"
        try:
            send_api_key_email(str(delivery["email"]), str(delivery["api_key"]))
            mark_checkout_email_sent(session_id)
        except Exception:
            release_checkout_email_delivery(session_id)
            raise
    return "email_delivered"


def _charge_customer_id(charge_or_dispute: Any) -> str:
    customer_id = charge_or_dispute.get("customer")
    if not customer_id:
        charge_id = charge_or_dispute.get("charge")
        if isinstance(charge_id, dict):
            customer_id = charge_id.get("customer")
        elif charge_id:
            charge = _configure().v1.charges.retrieve(str(charge_id))
            customer_id = charge.get("customer")
    if not customer_id:
        logger.error("Stripe billing event is missing the customer reference.")
        raise ValueError("Stripe billing event is missing the customer reference.")
    return str(customer_id)


def _dispute_hold_reason(event_type: str, dispute: Any) -> str | None:
    """Map a dispute event to an access hold. Never lifts an existing hold."""
    if event_type == "charge.dispute.created":
        return "disputed"
    if event_type == "charge.dispute.closed":
        status = str(dispute.get("status") or "")
        if status == "won":
            return None  # existing hold stays until an administrator reviews it
        if status == "lost":
            return "dispute_lost"
        return "disputed"
    # charge.dispute.updated: evidence/status changes; the hold was set on creation.
    return None


def handle_webhook(payload: bytes, signature: str | None) -> dict[str, str]:
    client = _configure()
    webhook_secret = os.getenv("STRIPE_WEBHOOK_SECRET")
    if not webhook_secret:
        raise RuntimeError("Stripe webhook signing secret is not configured.")
    if not signature:
        raise ValueError("Missing Stripe-Signature header.")
    try:
        event = client.construct_event(payload, signature, webhook_secret)
    except Exception as exc:
        if exc.__class__.__name__ == "SignatureVerificationError":
            raise ValueError("Invalid Stripe webhook signature.") from exc
        raise

    event_type = event["type"]
    obj = event["data"]["object"]
    event_id = event.get("id")
    if not event_id:
        raise ValueError("Stripe webhook event is missing its event ID.")
    if event_type in {"checkout.session.completed", "checkout.session.async_payment_succeeded"}:
        outcome = _deliver_checkout_key(obj)
        # Record only after delivery succeeds. If email delivery fails, Stripe
        # retries and the encrypted key is reused rather than regenerated.
        if outcome == "email_delivered":
            record_stripe_event(str(event_id), int(event.get("created") or 0), event_type)
    elif event_type in {
        "customer.subscription.updated",
        "customer.subscription.deleted",
        "customer.subscription.paused",
        "customer.subscription.resumed",
    }:
        subscription_id = str(obj.get("id") or "")
        if not subscription_id:
            raise ValueError("Stripe subscription event is missing its subscription ID.")
        outcome = _apply_subscription_event(event, event_type, subscription_id)
    elif event_type == "charge.refunded":
        amount = int(obj.get("amount") or 0)
        refunded = int(obj.get("amount_refunded") or 0)
        reason = "refunded" if amount > 0 and refunded >= amount else "refund_review"
        outcome = apply_customer_hold_event(
            str(event_id), int(event.get("created") or 0), event_type, _charge_customer_id(obj), reason
        )
        logger.warning("Stripe refund event processed (%s): %s.", reason, outcome)
    elif event_type in {"charge.dispute.created", "charge.dispute.updated", "charge.dispute.closed"}:
        outcome = apply_customer_hold_event(
            str(event_id), int(event.get("created") or 0), event_type,
            _charge_customer_id(obj), _dispute_hold_reason(event_type, obj),
        )
        logger.warning("Stripe dispute event %s processed: %s.", event_type, outcome)
    elif event_type in {"invoice.payment_failed", "invoice.paid"}:
        subscription_id = _invoice_subscription_id(obj)
        if subscription_id:
            outcome = _apply_subscription_event(event, event_type, subscription_id)
        else:
            outcome = record_stripe_event(
                str(event.get("id") or ""), int(event.get("created") or 0), event_type
            )
    else:
        outcome = record_stripe_event(
            str(event.get("id") or ""), int(event.get("created") or 0), event_type
        )
    return {"received": "true", "event_type": event_type, "outcome": outcome}


# --------------------------------------------------------------------------- web accounts (one subscription, website + API)

def _link_account_checkout(session: Any, metadata: dict[str, Any]) -> str:
    """A signed-in customer paid from the web app: attach the plan to their existing account.

    No new API key is created and nothing is emailed: the customer already has the
    dashboard, and their developer key (if any) keeps working with the new allowance.
    """
    try:
        account_id = int(metadata["account_id"])
    except (TypeError, ValueError):
        raise ValueError("Checkout session has an invalid account reference.")
    subscription_id, customer_id = session.get("subscription"), session.get("customer")
    if not subscription_id or not customer_id:
        raise ValueError("Completed Checkout session is missing customer or subscription details.")
    current = _configure().v1.subscriptions.retrieve(str(subscription_id))
    if str(current.get("status", "incomplete")) not in {"active", "trialing"}:
        raise RuntimeError("The Stripe subscription is not active yet; linking will retry.")
    plan = _subscription_plan(current) or metadata.get("plan")
    if plan not in PLAN_PRICE_ENV:
        raise ValueError("Unable to map the completed Checkout subscription to a configured plan.")
    outcome = attach_subscription_to_account(
        account_id, plan, str(customer_id), str(subscription_id), _monthly_limit(plan),
        _stripe_period_value(current, "current_period_start"), _stripe_period_value(current, "current_period_end"))
    return "email_delivered" if outcome.startswith("linked") or outcome == "already_linked" else outcome


def _plan_price(plan_id: str) -> str:
    env_name = PLAN_PRICE_ENV.get(plan_id)
    if not env_name:
        raise ValueError("That plan cannot be bought online.")
    price_id = os.getenv(env_name)
    if not price_id:
        raise RuntimeError(f"The Stripe price for {plan_id} is not configured.")
    return price_id


def create_account_checkout(account: dict[str, Any], email: str, plan_id: str, base_url: str) -> str:
    """Stripe Checkout for a signed-in customer; the webhook links it to this account."""
    if account.get("subscription_id") and account.get("subscription_status") in {"active", "trialing", "past_due"}:
        raise LookupError("You already have a subscription. Change plans instead.")
    price_id = _plan_price(plan_id)
    client = _configure()
    meta = {"plan": plan_id, "account_id": str(account["id"]), "source": "web"}
    params: dict[str, Any] = {
        "mode": "subscription",
        "line_items": [{"price": price_id, "quantity": 1}],
        "client_reference_id": str(account["id"]),
        "success_url": base_url.rstrip("/") + "/app?checkout=success#overview",
        "cancel_url": base_url.rstrip("/") + "/app?checkout=cancelled#billing",
        "metadata": meta,
        "subscription_data": {"metadata": meta},
    }
    if account.get("stripe_customer_id"):
        params["customer"] = account["stripe_customer_id"]
    else:
        params["customer_email"] = email
    return str(client.v1.checkout.sessions.create(params=params).url)


def change_account_plan(account: dict[str, Any], plan_id: str) -> dict[str, str]:
    """Upgrade or downgrade an existing paid subscription (prorated by Stripe).

    The new allowance applies when Stripe confirms the change through the webhook.
    Moving to the Free plan means cancelling, which is done in the billing portal.
    """
    product = default_product()
    plan = product.plan(plan_id)
    if plan is None:
        raise ValueError("Unknown plan.")
    if plan.is_free:
        return {"action": "portal", "message": "To move to the Free plan, cancel your subscription in the billing portal."}
    if account.get("plan") == plan_id:
        raise ValueError("You are already on that plan.")
    subscription_id = account.get("subscription_id")
    if not subscription_id or account.get("subscription_status") not in {"active", "trialing", "past_due"}:
        return {"action": "checkout"}
    new_price = _plan_price(plan_id)
    client = _configure()
    sub = client.v1.subscriptions.retrieve(str(subscription_id))
    signup_prices = {os.getenv(env) for env in PLAN_PRICE_ENV.values() if os.getenv(env)}
    item = next((i for i in ((sub.get("items") or {}).get("data") or [])
                 if str((i.get("price") or {}).get("id")) in signup_prices), None)
    if item is None:
        raise RuntimeError("Could not find the current plan on the Stripe subscription.")
    if str((item.get("price") or {}).get("id")) == str(new_price):
        # Stripe already has this plan (e.g. a repeated click before our record caught up): nothing to do.
        return {"action": "updated", "plan": plan_id, "message": "You are already on that plan."}
    meta = {"plan": plan_id, "account_id": str(account["id"]), "source": "web"}
    current_plan = str(account.get("plan") or "")
    upgrade = current_plan not in DEFAULT_LIMITS or _monthly_limit(plan_id) > _monthly_limit(current_plan)
    schedule_id = sub.get("schedule")
    if schedule_id:
        # A downgrade is already scheduled for the end of the month: this change replaces it.
        client.v1.subscription_schedules.release(str(schedule_id))
    if upgrade:
        # Owner decision 2026-12-01: upgrades charge the price difference immediately. With
        # pending_if_incomplete the new plan only applies once that payment succeeds, so a failed
        # card can't get the bigger allowance for free.
        client.v1.subscriptions.update(str(subscription_id), params={
            "items": [{"id": item["id"], "price": new_price}],
            "proration_behavior": "always_invoice",
            "payment_behavior": "pending_if_incomplete",
        })
        client.v1.subscriptions.update(str(subscription_id), params={"metadata": meta})
        return {"action": "updated", "plan": plan_id,
                "message": "Upgraded. The price difference for the rest of this month has been charged; your new "
                           "allowance appears as soon as Stripe confirms the payment (usually seconds)."}
    # Downgrades take effect at the end of the month already paid for (no refund); the current
    # allowance stays until then. A subscription schedule switches the price at renewal.
    period_end = item.get("current_period_end") or sub.get("current_period_end")
    current_price = str((item.get("price") or {}).get("id"))
    schedule = client.v1.subscription_schedules.create(params={"from_subscription": str(subscription_id)})
    phases = schedule.get("phases") or []
    start = phases[0].get("start_date") if phases else sub.get("current_period_start")
    client.v1.subscription_schedules.update(str(schedule["id"]), params={
        "end_behavior": "release",
        "phases": [
            {"items": [{"price": current_price, "quantity": 1}], "start_date": start, "end_date": period_end,
             "metadata": {"plan": current_plan, "account_id": str(account["id"]), "source": "web"}},
            {"items": [{"price": new_price, "quantity": 1}], "proration_behavior": "none", "metadata": meta},
        ],
    })
    when = datetime.fromtimestamp(int(period_end), tz=timezone.utc).strftime("%B %-d, %Y") if period_end else "the end of this billing month"
    effective = datetime.fromtimestamp(int(period_end), tz=timezone.utc).date().isoformat() if period_end else ""
    return {"action": "scheduled", "plan": plan_id, "effective_at": effective,
            "message": f"Your plan changes to {plan.name} on {when}. You keep your current plan and allowance until then; no refund is due."}


def scheduled_change(account: dict[str, Any]) -> dict[str, str] | None:
    """A plan change waiting for the end of the paid month (a scheduled downgrade), if any."""
    subscription_id = account.get("subscription_id")
    if not subscription_id:
        return None
    client = _configure()
    sub = client.v1.subscriptions.retrieve(str(subscription_id))
    if sub.get("cancel_at_period_end") or sub.get("cancel_at"):
        # Cancelled in the billing portal: paid access continues until the period ends, then Free.
        items = (sub.get("items") or {}).get("data") or [{}]
        ends = sub.get("cancel_at") or items[0].get("current_period_end") or sub.get("current_period_end")
        free = default_product().free_plan
        if ends and free is not None:
            return {"plan": free.id, "plan_name": free.name, "kind": "cancel",
                    "effective_at": datetime.fromtimestamp(int(ends), tz=timezone.utc).date().isoformat()}
    schedule_id = sub.get("schedule")
    if isinstance(schedule_id, dict):
        schedule_id = schedule_id.get("id")
    if not schedule_id:
        return None
    schedule = client.v1.subscription_schedules.retrieve(str(schedule_id))
    now = datetime.now(timezone.utc).timestamp()
    price_to_plan = {os.getenv(env): plan for plan, env in PLAN_PRICE_ENV.items() if os.getenv(env)}
    for phase in schedule.get("phases") or []:
        start = phase.get("start_date") or 0
        price = ((phase.get("items") or [{}])[0] or {}).get("price")
        price = price.get("id") if isinstance(price, dict) else price
        if start > now and price in price_to_plan:
            plan = default_product().plan(price_to_plan[price])
            return {"plan": plan.id, "plan_name": plan.name,
                    "effective_at": datetime.fromtimestamp(int(start), tz=timezone.utc).date().isoformat()}
    return None


def keep_current_plan(account: dict[str, Any]) -> dict[str, str]:
    """Release a scheduled downgrade so the current plan continues unchanged."""
    subscription_id = account.get("subscription_id")
    if not subscription_id:
        return {"action": "none", "message": "There is no scheduled plan change."}
    client = _configure()
    sub = client.v1.subscriptions.retrieve(str(subscription_id))
    changed = False
    if sub.get("cancel_at_period_end") or sub.get("cancel_at"):
        client.v1.subscriptions.update(str(subscription_id), params={"cancel_at_period_end": False})
        changed = True
    schedule_id = sub.get("schedule")
    if isinstance(schedule_id, dict):
        schedule_id = schedule_id.get("id")
    if schedule_id:
        client.v1.subscription_schedules.release(str(schedule_id))
        changed = True
    if not changed:
        return {"action": "none", "message": "There is no scheduled plan change."}
    return {"action": "kept", "message": "Done. The scheduled change was cancelled; your current plan continues."}


def billing_history(account: dict[str, Any], limit: int = 12) -> list[dict[str, Any]]:
    """Recent Stripe invoices for this customer (amounts in the invoice currency)."""
    customer_id = account.get("stripe_customer_id")
    if not customer_id:
        return []
    result = _configure().v1.invoices.list(params={"customer": customer_id, "limit": max(1, min(limit, 24))})
    out = []
    for inv in (result.get("data") or []):
        out.append({
            "number": inv.get("number"), "created": inv.get("created"), "status": inv.get("status"),
            "amount_due": inv.get("amount_due"), "amount_paid": inv.get("amount_paid"),
            "currency": (inv.get("currency") or "").upper(),
            "hosted_invoice_url": inv.get("hosted_invoice_url"), "invoice_pdf": inv.get("invoice_pdf"),
        })
    return out

