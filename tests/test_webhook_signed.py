"""Addendum: webhook matrix with REAL Stripe signatures, end to end through POST /v1/billing/webhook.

The other lifecycle tests stub out signature checking. Here each event is serialised to JSON, signed
exactly as Stripe signs it (HMAC-SHA256 over "<timestamp>.<payload>" with the webhook secret), and
verified by the real stripe SDK (StripeClient.construct_event). Stripe's API (subscription/charge
look-ups) is still faked; no network calls are made.
"""
from __future__ import annotations

import hashlib
import hmac
import json
import sqlite3
import time
from datetime import datetime, timedelta, timezone

import pytest
import stripe
from fastapi.testclient import TestClient

import app.billing as billing
from app.main import app
from app.security import get_key_record
from tests.test_lifecycle import PRICES, FakeStripe, stripe_env  # noqa: F401  (fixture)

SECRET = "whsec_test"


def sign(payload: bytes, secret: str = SECRET, ts: int | None = None) -> str:
    ts = int(time.time()) if ts is None else ts
    mac = hmac.new(secret.encode(), f"{ts}.".encode() + payload, hashlib.sha256).hexdigest()
    return f"t={ts},v1={mac}"


@pytest.fixture
def signed(stripe_env, monkeypatch):
    fake = stripe_env
    real = stripe.StripeClient("sk_test_signed_matrix")
    original = fake.client

    def client():
        c = original()
        c.construct_event = real.construct_event       # the SDK's genuine signature check
        return c
    monkeypatch.setattr(billing, "_configure", client)
    with TestClient(app) as http:
        fake.http = http
        yield fake


def post(fake, event, **sign_kw):
    payload = json.dumps(event).encode()
    headers = {"Stripe-Signature": sign(payload, **sign_kw), "Content-Type": "application/json"}
    return fake.http.post("/v1/billing/webhook", content=payload, headers=headers)


def checkout(fake, n=1, customer="cus_1", plan="starter"):
    sub = f"sub_{n}"
    fake.set_subscription(sub, customer, plan=plan)
    session = {"id": f"cs_{n}", "object": "checkout.session", "status": "complete", "mode": "subscription",
               "payment_status": "paid", "metadata": {"plan": plan},
               "customer_details": {"email": f"buyer{n}@example.com"}, "customer": customer, "subscription": sub}
    r = post(fake, fake.event("checkout.session.completed", session))
    assert r.status_code == 200, r.text
    return fake.sent_keys[-1][1], sub


def usage_status(fake, key):
    return fake.http.get("/v1/usage", headers={"Authorization": f"Bearer {key}"}).status_code


# --- signature failures: nothing changes -------------------------------------

@pytest.mark.parametrize("case", ["wrong_secret", "tampered", "old_timestamp", "missing", "garbage"])
def test_badly_signed_events_are_rejected_and_change_nothing(signed, case):
    signed.set_subscription("sub_1", "cus_1")
    session = {"id": "cs_1", "status": "complete", "mode": "subscription", "payment_status": "paid",
               "metadata": {"plan": "starter"}, "customer_details": {"email": "x@example.com"},
               "customer": "cus_1", "subscription": "sub_1"}
    event = signed.event("checkout.session.completed", session)
    payload = json.dumps(event).encode()
    sig = {"wrong_secret": sign(payload, "whsec_other"),
           "tampered": sign(payload),
           "old_timestamp": sign(payload, ts=int(time.time()) - 3600),   # replay outside Stripe's 5-minute window
           "missing": None, "garbage": "t=1,v1=deadbeef"}[case]
    if case == "tampered":
        payload = payload.replace(b'"payment_status": "paid"', b'"payment_status": "paid", "x": 1')
    headers = {"Content-Type": "application/json", **({"Stripe-Signature": sig} if sig else {})}
    r = signed.http.post("/v1/billing/webhook", content=payload, headers=headers)
    assert r.status_code == 400
    assert signed.sent_keys == []
    with sqlite3.connect(signed.db) as conn:
        assert conn.execute("SELECT COUNT(*) FROM api_keys WHERE subscription_id IS NOT NULL").fetchone()[0] == 0
        assert conn.execute("SELECT COUNT(*) FROM stripe_webhook_events").fetchone()[0] == 0


# --- the lifecycle, all through genuinely signed requests --------------------

def test_signed_checkout_then_duplicate_delivery(signed):
    key, sub = checkout(signed)
    assert usage_status(signed, key) == 200
    # Stripe re-delivers the very same event (same id): one key, one email.
    signed.set_subscription(sub, "cus_1")
    last = signed.event("customer.subscription.updated", dict(signed.subscriptions[sub]))
    assert post(signed, last).json()["outcome"] == "applied"
    assert post(signed, last).json()["outcome"] == "duplicate"
    assert len(signed.sent_keys) == 1


def test_signed_out_of_order_events_cannot_resurrect_access(signed):
    key, sub = checkout(signed)
    signed.subscriptions[sub]["status"] = "canceled"
    newer = signed.event("customer.subscription.deleted", dict(signed.subscriptions[sub]))
    assert post(signed, newer).json()["outcome"] == "applied"
    older = signed.event("customer.subscription.updated", dict(signed.subscriptions[sub], status="active"),
                         created=newer["created"] - 100)
    assert post(signed, older).json()["outcome"] == "stale"
    assert usage_status(signed, key) == 401


def test_signed_upgrade_and_downgrade(signed):
    key, sub = checkout(signed)
    signed.set_subscription(sub, "cus_1", plan="business")
    post(signed, signed.event("customer.subscription.updated", dict(signed.subscriptions[sub])))
    assert (get_key_record(key)["plan"], get_key_record(key)["monthly_limit"]) == ("business", 20000)
    signed.set_subscription(sub, "cus_1", plan="starter")
    post(signed, signed.event("customer.subscription.updated", dict(signed.subscriptions[sub])))
    assert (get_key_record(key)["plan"], get_key_record(key)["monthly_limit"]) == ("starter", 1000)


def test_signed_failed_payment_grace_expiry_and_recovery(signed):
    key, sub = checkout(signed)
    signed.subscriptions[sub]["status"] = "past_due"
    inv = {"id": "in_f", "object": "invoice", "customer": "cus_1", "subscription": sub}
    assert post(signed, signed.event("invoice.payment_failed", inv)).status_code == 200
    assert usage_status(signed, key) == 200                      # inside the grace period
    old = (datetime.now(timezone.utc) - timedelta(hours=100)).isoformat()
    with sqlite3.connect(signed.db) as conn:
        conn.execute("UPDATE api_keys SET past_due_since=?", (old,))
    assert usage_status(signed, key) == 402                      # grace over
    signed.subscriptions[sub]["status"] = "active"
    assert post(signed, signed.event("invoice.paid", inv)).status_code == 200
    assert usage_status(signed, key) == 200                      # paid again: access back


def test_signed_refund_and_dispute_place_holds(signed):
    key, _ = checkout(signed)
    charge = {"id": "ch_1", "object": "charge", "customer": "cus_1", "amount": 1900, "amount_refunded": 1900}
    assert post(signed, signed.event("charge.refunded", charge)).json()["outcome"] == "hold_applied"
    assert usage_status(signed, key) == 403
    key2, _ = checkout(signed, n=2, customer="cus_2")
    signed.charges["ch_2"] = {"id": "ch_2", "customer": "cus_2"}
    dp = {"id": "dp_2", "object": "dispute", "charge": "ch_2", "status": "needs_response"}
    assert post(signed, signed.event("charge.dispute.created", dp)).status_code == 200
    assert usage_status(signed, key2) == 403


def test_signed_cancellation_ends_paid_access(signed):
    key, sub = checkout(signed)
    signed.subscriptions[sub]["status"] = "canceled"
    post(signed, signed.event("customer.subscription.deleted", dict(signed.subscriptions[sub])))
    assert get_key_record(key)["subscription_status"] == "canceled"
    assert usage_status(signed, key) == 401
