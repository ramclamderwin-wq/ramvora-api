"""Web app (standalone RAMVORA) server routes: /web/api/*.

Sign-in is a session cookie, never an API key, and these routes are not part of the
public developer API (excluded from the API reference). Every route that reads or
changes customer data resolves the account from the session and filters by it.

Protection against cross-site requests: the cookie is SameSite=Lax, and every
state-changing request from a signed-in browser must also send the X-CSRF-Token
header that only the RAMVORA page can read (from /web/api/me).
"""
from __future__ import annotations

import logging
import os
import re
from decimal import Decimal
from typing import Any

from fastapi import APIRouter, Depends, File, Form, Query, Request, Response, UploadFile
from fastapi.responses import PlainTextResponse
from pydantic import BaseModel, Field

from app import accounts, invoice_store
from app.email_delivery import send_existing_account_email, send_password_reset_email, send_verification_email
from app.net import client_ip
from app.platform import ApiError, quota_for
from app.products import default_product
from app.security import (
    UsageLimitExceeded, get_account, key_scopes, key_usage, requests_by_product, reserve_public_rate_limit,
    rotate_api_key, api_key_hint, key_hint, disable_account_api_key, delete_customer_local_data, usage_window,
)

logger = logging.getLogger("invoice_api")
router = APIRouter(prefix="/web/api", include_in_schema=False)
COOKIE = "rv_session"
EMAIL_RE = r"^[^\s@]+@[^\s@]+\.[^\s@]+$"


# --------------------------------------------------------------------------- helpers

def _throttle(subject: str, action: str, limit: int, window: int) -> None:
    try:
        reserve_public_rate_limit(subject, action, limit, window)
    except UsageLimitExceeded as exc:
        raise ApiError(429, "rate_limited", "Too many attempts. Please wait a few minutes and try again.") from exc


def _base_url(request: Request) -> str:
    return (os.getenv("APP_BASE_URL") or str(request.base_url)).rstrip("/")


def _set_cookie(response: Response, request: Request, token: str) -> None:
    secure = request.url.scheme == "https" or os.getenv("COOKIE_SECURE", "").lower() in {"1", "true", "yes"}
    response.set_cookie(COOKIE, token, max_age=accounts.SESSION_MAX_DAYS * 86400, httponly=True,
                        secure=secure, samesite="lax", path="/")


def _send(kind: str, user: dict[str, Any], request: Request) -> None:
    """Email a verify/reset link; failures are logged, never shown (no account enumeration)."""
    if accounts.recent_token_count(user["id"], kind) >= 5:
        return
    token = accounts.issue_email_token(user["id"], kind)
    path = "/verify" if kind == "verify" else "/reset-password"
    link = f"{_base_url(request)}{path}?token={token}"
    try:
        (send_verification_email if kind == "verify" else send_password_reset_email)(user["email"], link)
    except Exception as exc:  # email outage must not reveal whether the account exists
        logger.error("auth_email_failed kind=%s reason=%s", kind, exc)


def _send_existing_account(user: dict[str, Any], request: Request) -> None:
    """Signup with an already-verified email: email a sign-in link instead of a dead end.
    The page shows the same answer either way, so nobody learns whether the account exists."""
    try:  # at most 3 of these per address per hour; silently skip beyond that
        reserve_public_rate_limit(str(user["email"]).lower(), "web_signup_exists", 3, 3600)
    except UsageLimitExceeded:
        return
    base = _base_url(request)
    try:
        send_existing_account_email(user["email"], f"{base}/login", f"{base}/forgot-password")
    except Exception as exc:  # email outage must not reveal whether the account exists
        logger.error("auth_email_failed kind=exists reason=%s", exc)


class WebSession(BaseModel):
    user: dict[str, Any]
    account: dict[str, Any]
    csrf: str


def current(request: Request) -> WebSession:
    """Signed-in user + their account. Raises 401 if not signed in."""
    session = accounts.get_session(request.cookies.get(COOKIE, ""))
    if not session:
        raise ApiError(401, "unauthorized", "Please sign in.")
    user = accounts.get_user(int(session["user_id"]))
    if not user or not user["email_verified_at"] or not user["account_id"]:
        raise ApiError(401, "unauthorized", "Please sign in.")
    account = get_account(int(user["account_id"]))
    if not account:
        raise ApiError(401, "unauthorized", "Please sign in.")
    if request.method not in ("GET", "HEAD") and request.headers.get("x-csrf-token") != session["csrf_token"]:
        raise ApiError(403, "csrf_failed", "Your session expired. Reload the page and try again.")
    return WebSession(user=user, account=account, csrf=session["csrf_token"])


def _usage(account: dict[str, Any]) -> dict[str, Any]:
    pid = default_product().id
    u = key_usage(int(account["id"]), quota_for(account, pid), pid)
    start, end = usage_window(int(account["id"]))
    return {**u, "period_start": start, "resets_at": end}


def _plan_info(plan_id: str | None) -> dict[str, Any]:
    plan = default_product().plan(plan_id or "")
    if not plan:
        return {"id": plan_id, "name": (plan_id or "Custom").title(), "price_usd_month": None, "monthly_quota": None}
    return {"id": plan.id, "name": plan.name, "price_usd_month": plan.price_usd_month, "monthly_quota": plan.quota}


# --------------------------------------------------------------------------- auth

class SignupBody(BaseModel):
    email: str = Field(min_length=5, max_length=254, pattern=EMAIL_RE)
    password: str = Field(min_length=1, max_length=accounts.MAX_PASSWORD)
    name: str | None = Field(default=None, max_length=100)


class EmailBody(BaseModel):
    email: str = Field(min_length=5, max_length=254, pattern=EMAIL_RE)


class LoginBody(BaseModel):
    email: str = Field(min_length=3, max_length=254)
    password: str = Field(min_length=1, max_length=accounts.MAX_PASSWORD)


class TokenBody(BaseModel):
    token: str = Field(min_length=10, max_length=200)


class ResetBody(TokenBody):
    password: str = Field(min_length=1, max_length=accounts.MAX_PASSWORD)


class ChangePasswordBody(BaseModel):
    current_password: str = Field(min_length=1, max_length=accounts.MAX_PASSWORD)
    new_password: str = Field(min_length=1, max_length=accounts.MAX_PASSWORD)


GENERIC_SIGNUP = {"status": "check_email",
                  "message": "Check your inbox. If this email is new, we've sent a link to confirm it. "
                             "If it already has an account, we've emailed you a link to sign in instead."}


GENERIC_RESEND = {"status": "check_email",
                  "message": "Check your inbox. If this email is waiting to be confirmed, we've sent the link again."}


@router.post("/signup")
def signup(body: SignupBody, request: Request) -> dict[str, str]:
    _throttle(client_ip(request), "web_signup", 10, 3600)
    problem = accounts.password_problem(body.password, body.email)
    if problem:
        raise ApiError(422, "weak_password", problem)
    user, created = accounts.create_user(body.email, body.password, body.name)
    if created or not user["email_verified_at"]:
        _send("verify", user, request)
    else:
        _send_existing_account(user, request)
    return GENERIC_SIGNUP  # same answer whether or not the email already has an account


@router.post("/resend-verification")
def resend_verification(body: EmailBody, request: Request) -> dict[str, str]:
    _throttle(client_ip(request), "web_resend", 10, 3600)
    user = accounts.get_user_by_email(body.email)
    if user and not user["email_verified_at"]:
        _send("verify", user, request)
    return GENERIC_RESEND


@router.post("/verify")
def verify(body: TokenBody, request: Request, response: Response) -> dict[str, Any]:
    _throttle(client_ip(request), "web_verify", 30, 3600)
    user_id = accounts.consume_email_token(body.token, "verify")
    if not user_id:
        raise ApiError(400, "invalid_link", "This link is invalid or has expired. Sign in to get a new one.")
    accounts.mark_verified(user_id)
    raw, csrf = accounts.create_session(user_id)
    _set_cookie(response, request, raw)
    return {"status": "verified", "csrf": csrf}


@router.post("/login")
def login(body: LoginBody, request: Request, response: Response) -> dict[str, Any]:
    _throttle(client_ip(request), "web_login", 30, 600)
    try:
        user = accounts.authenticate(body.email, body.password)
    except accounts.AuthError as exc:
        status = {"invalid": 401, "locked": 423, "unverified": 403}.get(exc.code, 401)
        raise ApiError(status, {"unverified": "email_unverified"}.get(exc.code, exc.code), str(exc)) from exc
    if not user["account_id"]:  # verified before an account existed (should not happen); repair it
        user = accounts.mark_verified(int(user["id"]))
    raw, csrf = accounts.create_session(int(user["id"]))
    _set_cookie(response, request, raw)
    return {"status": "signed_in", "csrf": csrf}


@router.post("/logout")
def logout(request: Request, response: Response, me: WebSession = Depends(current)) -> dict[str, str]:
    accounts.delete_session(request.cookies.get(COOKIE, ""))
    response.delete_cookie(COOKIE, path="/")
    return {"status": "signed_out"}


@router.post("/password/forgot")
def forgot_password(body: EmailBody, request: Request) -> dict[str, str]:
    _throttle(client_ip(request), "web_forgot", 10, 3600)
    user = accounts.get_user_by_email(body.email)
    if user and user["email_verified_at"]:
        _send("reset", user, request)
    return {"status": "check_email", "message": "If an account exists for this email, we've sent a reset link."}


@router.post("/password/reset")
def reset_password(body: ResetBody, request: Request) -> dict[str, str]:
    _throttle(client_ip(request), "web_reset", 20, 3600)
    user_id = accounts.consume_email_token(body.token, "reset")
    if not user_id:
        raise ApiError(400, "invalid_link", "This link is invalid or has expired. Ask for a new one.")
    user = accounts.get_user(user_id)
    problem = accounts.password_problem(body.password, user["email"] if user else "")
    if problem:
        raise ApiError(422, "weak_password", problem)
    accounts.set_password(user_id, body.password)
    return {"status": "password_changed", "message": "Password changed. Sign in with your new password."}


@router.post("/password/change")
def change_password(body: ChangePasswordBody, request: Request, response: Response,
                    me: WebSession = Depends(current)) -> dict[str, Any]:
    if not accounts.verify_password(body.current_password, me.user["password_hash"]):
        raise ApiError(400, "wrong_password", "Your current password is not correct.")
    problem = accounts.password_problem(body.new_password, me.user["email"])
    if problem:
        raise ApiError(422, "weak_password", problem)
    accounts.set_password(int(me.user["id"]), body.new_password)  # signs out every session
    raw, csrf = accounts.create_session(int(me.user["id"]))       # keep this browser signed in
    _set_cookie(response, request, raw)
    return {"status": "password_changed", "csrf": csrf}


# --------------------------------------------------------------------------- me / profile

@router.get("/me")
def me_view(me: WebSession = Depends(current)) -> dict[str, Any]:
    acc = me.account
    product = default_product()
    return {
        "user": {"email": me.user["email"], "name": me.user["name"], "email_verified": bool(me.user["email_verified_at"]),
                 "created_at": me.user["created_at"]},
        "account": {"plan": _plan_info(acc.get("plan")), "subscription_status": acc.get("subscription_status"),
                    "has_subscription": bool(acc.get("subscription_id")) and acc.get("subscription_status") in {"active", "trialing", "past_due"},
                    "on_hold": bool(acc.get("access_hold_reason")), "active": bool(acc.get("active"))},
        "usage": _usage(acc),
        "plans": [{"id": p.id, "name": p.name, "price_usd_month": p.price_usd_month, "monthly_quota": p.quota,
                   "free": p.is_free, "available": p.is_free or bool(p.stripe_price_id)} for p in product.plans],
        "storage": {"ready": invoice_store.storage_ready(), "retention_days": invoice_store.retention_days()},
        "tax_categories": _tax_categories(int(acc["id"])),
        "features": {"quickbooks_export": _quickbooks_on(), "bank_statements": _statements_on(), "appfolio_export": _appfolio_on()},
        "currency_choices": _currency_choices(),
        "settings": accounts.get_settings(int(acc["id"])),
        "payments_mode": _payments_mode(),
        "is_owner": _is_owner(me),
        "csrf": me.csrf,
    }


class SettingBody(BaseModel):
    name: str = Field(min_length=1, max_length=40)
    value: bool


@router.post("/settings")
def change_setting(body: SettingBody, me: WebSession = Depends(current)) -> dict[str, Any]:
    """Website choices for the account, such as "I categorize in QuickBooks"."""
    try:
        return {"settings": accounts.set_setting(int(me.account["id"]), body.name, body.value)}
    except ValueError as exc:
        raise ApiError(422, "invalid_request", str(exc)) from exc


def _is_owner(me: WebSession) -> bool:
    from app import owner
    return owner.is_owner(me.user["email"])


@router.get("/owner/summary")
def owner_summary(include_tests: bool = Query(default=False), me: WebSession = Depends(current)) -> dict[str, Any]:
    """Website numbers for the owner only (OWNER_EMAILS). Everyone else gets "not found"."""
    from app import owner
    if not _is_owner(me):
        raise ApiError(404, "not_found", "Not found.")
    return owner.summary(include_tests=include_tests)


class TestMarkBody(BaseModel):
    subject: str = Field(min_length=6, max_length=40)
    test: bool


@router.post("/owner/test-mark")
def owner_test_mark(body: TestMarkBody, request: Request, me: WebSession = Depends(current)) -> dict[str, Any]:
    """The owner marks an account as a test account (left out of the numbers) or as a real one."""
    from app import owner
    from app.net import client_fingerprint
    if not _is_owner(me):
        raise ApiError(404, "not_found", "Not found.")
    try:
        owner.set_test_flag(body.subject, body.test, client_fingerprint(request))
    except ValueError as exc:
        raise ApiError(422, "invalid_request", str(exc)) from exc
    return {"subject": body.subject, "test": body.test}


class GivePagesBody(BaseModel):
    subject: str = Field(min_length=6, max_length=40)
    pages: int = Field(ge=1, le=10_000)
    note: str = Field(default="", max_length=200)


class SubjectBody(BaseModel):
    subject: str = Field(min_length=6, max_length=40)


class FindBody(BaseModel):
    email: str = Field(min_length=3, max_length=254)


def _owner_only(me: WebSession) -> None:
    if not _is_owner(me):
        raise ApiError(404, "not_found", "Not found.")


@router.post("/owner/give-pages")
def owner_give_pages(body: GivePagesBody, request: Request, me: WebSession = Depends(current)) -> dict[str, Any]:
    """Free extra pages for one account, until its next monthly reset. Plans and Stripe are not touched."""
    from app import owner
    from app.net import client_fingerprint
    _owner_only(me)
    try:
        return owner.give_pages(body.subject, body.pages, body.note, client_fingerprint(request))
    except (ValueError, LookupError) as exc:
        raise ApiError(422, "invalid_request", str(exc)) from exc


@router.post("/owner/remove-pages")
def owner_remove_pages(body: SubjectBody, request: Request, me: WebSession = Depends(current)) -> dict[str, Any]:
    from app import owner
    from app.net import client_fingerprint
    _owner_only(me)
    try:
        return {"removed": owner.take_back_pages(body.subject, client_fingerprint(request))}
    except ValueError as exc:
        raise ApiError(422, "invalid_request", str(exc)) from exc


@router.post("/owner/find")
def owner_find(body: FindBody, me: WebSession = Depends(current)) -> dict[str, Any]:
    from app import owner
    _owner_only(me)
    found = owner.find_account(body.email)
    if not found:
        raise ApiError(404, "not_found", "No account with that email.")
    return found


def _chosen_currency(code: str) -> str | None:
    from app import currency_choice
    try:
        return currency_choice.valid(code)
    except ValueError as exc:
        raise ApiError(422, "invalid_request", "Choose a currency from the list, or \"Auto\".") from exc


def _chosen_direction(direction: str) -> str | None:
    from app import sales
    try:
        return sales.valid(direction)
    except ValueError as exc:
        raise ApiError(422, "invalid_request", str(exc)) from exc


def _currency_choices() -> list[str]:
    from app import currency_choice
    return list(currency_choice.CHOICES)


def _quickbooks_on() -> bool:
    from app import quickbooks
    return quickbooks.enabled()


def _appfolio_on() -> bool:
    from app import appfolio
    return appfolio.enabled()


def _statements_on() -> bool:
    from app import bank_statements
    return bank_statements.enabled()


def _tax_categories(account_id: int | None = None) -> dict[str, Any]:
    from app.categories import DISCLAIMER, catalogue
    from app import custom_categories, transaction_categories
    return {"items": catalogue(), "disclaimer": DISCLAIMER, "transactions": transaction_categories.catalogue(),
            "custom": custom_categories.catalogue(account_id), "custom_lines": list(custom_categories.LINES)}


class CustomCategoryBody(BaseModel):
    name: str = Field(min_length=1, max_length=80)
    schedule_c_line: str = Field(default="27a", max_length=20)
    saved: bool = True


class CustomSavedBody(BaseModel):
    saved: bool


@router.post("/categories")
def create_custom_category(body: CustomCategoryBody, me: WebSession = Depends(current)) -> dict[str, Any]:
    """The customer adds their own category; "saved" offers it in the menus from now on."""
    from app import custom_categories
    try:
        cat = custom_categories.create(int(me.account["id"]), body.name, body.schedule_c_line, body.saved)
    except custom_categories.CustomCategoryError as exc:
        raise ApiError(422, "invalid_request", str(exc)) from exc
    return {"category": cat, "custom": custom_categories.catalogue(int(me.account["id"]))}


@router.post("/categories/{category_id}/saved")
def set_custom_category_saved(category_id: str, body: CustomSavedBody, me: WebSession = Depends(current)) -> dict[str, Any]:
    """Show or hide one of the customer's categories in the menus (rows that use it keep it)."""
    from app import custom_categories
    cat = custom_categories.set_saved(int(me.account["id"]), category_id, body.saved)
    if not cat:
        raise ApiError(404, "not_found", "That category was not found.")
    return {"category": cat, "custom": custom_categories.catalogue(int(me.account["id"]))}


class ProfileBody(BaseModel):
    name: str = Field(default="", max_length=100)


@router.post("/profile")
def update_profile(body: ProfileBody, me: WebSession = Depends(current)) -> dict[str, str]:
    accounts.update_name(int(me.user["id"]), body.name)
    return {"status": "saved"}


# --------------------------------------------------------------------------- invoices

def _web_result(text: str) -> dict[str, Any]:
    """Header fields plus line items, from the same engine the API uses."""
    from app import main as core
    result = core.extract_invoice_fields(text)
    ci = core._commercial_invoice_result(text)
    result["line_items"] = ci.get("line_items") or []
    result["line_items_total"] = ci.get("line_items_total")
    from app import sales
    found = sales.bill_to(text, (result.get("fields") or {}).get("supplier_name"))
    if found:
        result["bill_to"] = found     # used if the customer says this is an invoice they sent
    result["line_item_issues"] = [i for i in (ci.get("issues") or []) if str(i.get("field", "")).startswith("line_items")]
    from app.receipts import is_receipt, receipt_items
    if is_receipt(text):
        # A till receipt has no quantity/price table header; saying so is noise, not something to check.
        result["line_item_issues"] = [i for i in result["line_item_issues"]
                                      if not str(i.get("message", "")).startswith("No line-item table header")]
        if not result["line_items"]:
            # Read the receipt's own item lines ("2x margarita  $24.72") instead.
            f = result.get("fields") or {}
            items, issues = receipt_items(text, f.get("subtotal"), f.get("total"), f.get("tax"), f.get("tip"))
            if items:
                result["line_items"] = items
                result["line_items_total"] = f"{sum(Decimal(i['line_total']) for i in items):.2f}"
                result["line_item_issues"] = issues
    if result["line_item_issues"] or any(item.get("fields_needing_review") for item in result["line_items"]):
        result["fields_needing_review"] = sorted(set(result.get("fields_needing_review") or []) | {"line_items"})
    return result


# Live progress of uploads being read right now, so the page can show "Reading page 3 of 11".
# Kept in memory only (one server process), keyed by account and a random id the page picks.
_PROGRESS: dict[tuple[int, str], dict[str, Any]] = {}
_PROGRESS_ID = re.compile(r"^[A-Za-z0-9]{8,40}$")


@router.get("/progress/{progress_id}")
def upload_progress(progress_id: str, me: WebSession = Depends(current)) -> dict[str, Any]:
    p = _PROGRESS.get((int(me.account["id"]), progress_id)) or {}
    return {k: p[k] for k in ("stage", "done", "total") if k in p}


@router.get("/uploads/busy")
def uploads_busy(me: WebSession = Depends(current)) -> dict[str, Any]:
    """Is a file from this account being read right now (this tab or another)? The page waits
    for "busy": false before sending the next file, instead of sending it to be refused."""
    from app import main as core
    return {"busy": core._FILE_JOBS_BY_KEY.get(int(me.account["id"]), 0) >= core.MAX_FILE_JOBS_PER_KEY}


@router.post("/invoices")
async def upload_invoice(file: UploadFile = File(...), folder_id: str = Form("", max_length=64),
                         currency: str = Form("", max_length=8), direction: str = Form("", max_length=16),
                         progress_id: str = Form("", max_length=40),
                         me: WebSession = Depends(current)) -> dict[str, Any]:
    from app import main as core
    key = (int(me.account["id"]), progress_id) if _PROGRESS_ID.match(progress_id or "") else None
    if key is None:
        return await _upload_invoice(file, folder_id, currency, direction, me)
    if len(_PROGRESS) > 500:
        _PROGRESS.clear()           # never grows without bound; a page just shows "Reading..." meanwhile
    _PROGRESS[key] = {"stage": "waiting"}
    token = core.UPLOAD_PROGRESS.set(_PROGRESS[key])
    try:
        return await _upload_invoice(file, folder_id, currency, direction, me)
    finally:
        core.UPLOAD_PROGRESS.reset(token)
        _PROGRESS.pop(key, None)


async def _upload_invoice(file: UploadFile, folder_id: str, currency: str, direction: str,
                          me: WebSession) -> dict[str, Any]:
    from app import main as core
    from fastapi import HTTPException
    from app.main import enforce_account_access
    enforce_account_access(me.account)
    await core.convert_heic_upload(file)      # an iPhone photo is saved and read as a JPEG
    chosen = _chosen_currency(currency)
    sent = _chosen_direction(direction)
    folder_id = folder_id.strip() or None
    if folder_id:
        folder = invoice_store.get_folder(int(me.account["id"]), folder_id)
        if not folder:
            raise ApiError(404, "not_found", "That folder was not found. It may have been deleted.")
        if not invoice_store.folder_accepts(folder, "invoices"):
            raise ApiError(422, "invalid_request", f"\"{folder['name']}\" is for bank statements only. Pick another folder.")
    if (file.filename or "").lower().endswith(".pdf"):
        # A PDF over the page limits is read in the background instead of being refused.
        from fastapi.concurrency import run_in_threadpool
        head = await file.read(core.MAX_UPLOAD_BYTES + 1)
        await file.seek(0)
        if len(head) <= core.MAX_UPLOAD_BYTES and await run_in_threadpool(core._needs_background, head):
            return {"job": await _start_job(file, folder_id, me, chosen, sent)}
    try:
        doc_id = invoice_store.start_document(int(me.account["id"]), int(me.user["id"]), "web", file.filename or "upload",
                                              folder_id)
    except invoice_store.StorageNotConfigured as exc:
        logger.error("results_storage_unconfigured")
        raise ApiError(503, "unavailable", "Uploads are temporarily unavailable. Please try again later.") from exc
    filename = os.path.basename(file.filename or "upload")[:200]
    try:
        result = await core._extract_upload(file, me.account, _web_result, default_product().id, folder_id)
    except HTTPException as exc:
        if exc.status_code == 429 and "limit" in str(exc.detail).lower():
            invoice_store.delete_documents(int(me.account["id"]), [doc_id])
            raise ApiError(429, "quota_exceeded",
                           "You've used all the pages in your plan this month. Upgrade to keep processing invoices.") from exc
        invoice_store.fail_document(doc_id, str(exc.detail))
        if exc.status_code in RETRYABLE_STATUS:      # not for a blank, locked or unsupported file
            await _keep_failed_original(doc_id, file, filename)
        raise
    except Exception:
        invoice_store.fail_document(doc_id, "Processing failed.")
        await _keep_failed_original(doc_id, file, filename)
        raise
    except BaseException:
        # The upload was cancelled part-way (the browser closed or the connection dropped).
        invoice_store.fail_document(doc_id, "The upload was interrupted before it finished. Please upload the file again.")
        raise
    from app import ai_fallback
    if ai_fallback.enabled():
        # Second reader (off unless the owner turned it on): Claude re-reads an invoice whose
        # free reading does not add up. Never fails the upload.
        from fastapi.concurrency import run_in_threadpool
        from app.categories import categorise
        try:
            await file.seek(0)
            data = await file.read()
            await run_in_threadpool(ai_fallback.improve_upload, result, data, file.filename or "",
                                    recategorise=lambda r: categorise(r, int(me.account["id"]), folder_id))
        except Exception:
            logger.exception("ai_reader_failed")
    if chosen:
        from app import currency_choice
        currency_choice.apply(result, chosen)
    if sent:
        from app import sales
        sales.apply(result, sent)
    pages = int((result.get("source") or {}).get("pages") or 1)
    invoices = result.get("invoices") if isinstance(result.get("invoices"), list) else []
    if len(invoices) > 1:
        # Several invoices in one file (QA addendum 9): one saved row per invoice, each with
        # its page range; all rows share the one stored original.
        source = result.get("source")
        def bundle(e: dict[str, Any]) -> dict[str, Any]:
            return {"page_start": e["page_start"], "page_end": e["page_end"], "file_pages": pages,
                    "index": e["index"], "count": len(invoices)}

        def own(e: dict[str, Any]) -> dict[str, Any]:
            part = {k: v for k, v in e.items() if k not in ("index", "page_start", "page_end", "pages", "status", "error")}
            part["source"] = source
            part["multiple_invoices_detected"] = True
            return part
        first, rest = invoices[0], invoices[1:]
        if first["status"] == "ok":
            invoice_store.complete_document(doc_id, {**own(first), "_bundle": bundle(first)}, filename, first["pages"])
        else:
            invoice_store.complete_document(doc_id, {"fields": {}, "_bundle": bundle(first)}, filename, first["pages"])
            invoice_store.fail_document(doc_id, first.get("error") or "Processing failed.")
        for e in rest:
            invoice_store.add_bundle_document(doc_id, own(e) if e["status"] == "ok" else None, filename, e["pages"],
                                              bundle(e), e.get("error"))
    else:
        invoice_store.complete_document(doc_id, result, filename, pages)
    try:
        await file.seek(0)
        kept = invoice_store.save_original(doc_id, await file.read(), filename)
        if kept == "disk_full":
            logger.error("original_not_kept reason=disk_full")
    except Exception:  # keeping the original must never fail an upload that already succeeded
        logger.exception("original_not_kept reason=error")
    doc = invoice_store.get_document(int(me.account["id"]), doc_id)
    if doc is not None and len(invoices) > 1:
        doc["bundle"] = [{"id": d["id"], "status": d["status"], "page_start": d["page_start"], "page_end": d["page_end"],
                          "supplier_name": d.get("supplier_name"), "invoice_number": d.get("invoice_number"),
                          "total": d.get("total"), "currency": d.get("currency"), "error": d.get("error")}
                         for d in invoice_store.bundle_documents(int(me.account["id"]), doc_id)]
    return doc


# Failures worth trying again (time ran out, busy, an error on our side). A blank page, a locked
# PDF or an unsupported file fails the same way every time, so it gets no "Try again".
RETRYABLE_STATUS = {408, 429, 500, 502, 503, 504}


async def _keep_failed_original(doc_id: str, file: UploadFile, filename: str) -> None:
    """A file that could not be read is kept (encrypted, deleted with its record) so "Try again"
    works later without finding the file again. Never changes the outcome of the upload."""
    try:
        await file.seek(0)
        invoice_store.save_original(doc_id, await file.read(), filename)
    except Exception:
        logger.exception("failed_original_not_kept")


@router.post("/invoices/{doc_id}/retry")
async def retry_invoice(doc_id: str, me: WebSession = Depends(current)) -> dict[str, Any]:
    """Read a failed upload again from its kept original, as a new upload (its pages count only if
    it is read this time). The failed record is removed once the new one exists."""
    import io
    from fastapi import HTTPException
    from starlette.datastructures import Headers
    account_id = int(me.account["id"])
    doc = invoice_store.get_document(account_id, doc_id)
    if not doc:
        raise ApiError(404, "not_found", "That upload was not found. It may have been deleted.")
    if not doc.get("can_retry"):
        raise ApiError(422, "invalid_request", "This upload can't be tried again here. Please upload the file again.")
    kept = invoice_store.load_original(account_id, doc_id)
    if not kept:
        raise ApiError(422, "invalid_request", "The file wasn't kept, so it can't be tried again. Please upload it again.")
    data, content_type, filename = kept
    upload = UploadFile(io.BytesIO(data), filename=filename, headers=Headers({"content-type": content_type}))
    try:
        new = await _upload_invoice(upload, doc.get("folder_id") or "", "", "", me)
    except HTTPException as exc:
        # Out of pages, or uploads paused: nothing new was saved, so the failed record stays.
        if exc.status_code not in (429, 503):
            invoice_store.delete_documents(account_id, [doc_id])   # the new failed record replaces it
        raise
    except Exception:
        invoice_store.delete_documents(account_id, [doc_id])
        raise
    invoice_store.delete_documents(account_id, [doc_id])
    return new


async def _start_job(file: UploadFile, folder_id: str | None, me: "WebSession",
                     currency: str | None = None, direction: str | None = None) -> dict[str, Any]:
    from fastapi.concurrency import run_in_threadpool
    from app import jobs
    from app.main import _record_request
    _record_request(me.account, default_product().id)
    try:
        return await run_in_threadpool(jobs.create_job, me.account, file.file, file.filename or "upload.pdf",
                                       kind="web", product_id=default_product().id, user_id=int(me.user["id"]),
                                       folder_id=folder_id, currency=currency, direction=direction)
    except jobs.JobError as exc:
        raise ApiError(exc.status, exc.code, exc.message) from exc
    except invoice_store.StorageNotConfigured as exc:
        raise ApiError(503, "unavailable", "Uploads are temporarily unavailable. Please try again later.") from exc


@router.post("/jobs")
async def upload_large_file(file: UploadFile = File(...), folder_id: str = Form("", max_length=64),
                            currency: str = Form("", max_length=8), direction: str = Form("", max_length=16),
                            me: WebSession = Depends(current)) -> dict[str, Any]:
    """A large PDF (up to 5,000 pages / 200 MB), read in the background."""
    from app.main import enforce_account_access
    enforce_account_access(me.account)
    chosen = _chosen_currency(currency)
    sent = _chosen_direction(direction)
    folder_id = folder_id.strip() or None
    if folder_id and not invoice_store.get_folder(int(me.account["id"]), folder_id):
        raise ApiError(404, "not_found", "That folder was not found. It may have been deleted.")
    if not (file.filename or "").lower().endswith(".pdf"):
        raise ApiError(415, "unsupported_file", "Large files must be PDFs. Photos can be uploaded the normal way.")
    return {"job": await _start_job(file, folder_id, me, chosen, sent)}


@router.get("/jobs")
def list_large_files(me: WebSession = Depends(current)) -> dict[str, Any]:
    from app import jobs
    return {"items": jobs.list_jobs(int(me.account["id"]))}


@router.post("/jobs/{job_id}/cancel")
def cancel_large_file(job_id: str, me: WebSession = Depends(current)) -> dict[str, Any]:
    from app import jobs
    job = jobs.cancel_job(int(me.account["id"]), job_id)
    if job is None:
        raise ApiError(404, "not_found", "That file was not found.")
    return {"job": job}


@router.get("/invoices")
def list_invoices(me: WebSession = Depends(current), q: str = Query("", max_length=100),
                  status: str = Query("", pattern="^(|processing|done|failed)$"),
                  review: str = Query("", pattern="^(|flagged|clear|duplicate)$"), currency: str = Query("", max_length=3),
                  date_from: str = Query("", pattern=r"^(|\d{4}-\d{2}-\d{2})$"),
                  date_to: str = Query("", pattern=r"^(|\d{4}-\d{2}-\d{2})$"),
                  folder: str = Query("", pattern="^(|unfiled|[0-9a-f]{32})$"),
                  job: str = Query("", pattern="^(|[0-9a-f]{32})$"),
                  limit: int = Query(25, ge=1, le=200), offset: int = Query(0, ge=0)) -> dict[str, Any]:
    return invoice_store.list_documents(int(me.account["id"]), q=q, status=status, review=review, currency=currency,
                                        date_from=date_from, date_to=date_to, folder=folder, job=job,
                                        limit=limit, offset=offset)


# --------------------------------------------------------------------------- folders

class FolderBody(BaseModel):
    name: str = Field(max_length=200)
    kind: str = Field(default="both", pattern="^(both|invoices|statements)$")  # ignored by rename
    parent_id: str | None = Field(default=None, max_length=64)   # create inside this folder; ignored by rename


class FolderKindBody(BaseModel):
    kind: str = Field(pattern="^(both|invoices|statements)$")


class MoveBody(BaseModel):
    ids: list[str] = Field(min_length=1, max_length=200)
    folder_id: str | None = Field(default=None, max_length=64)  # null = Unfiled


@router.get("/folders")
def get_folders(me: WebSession = Depends(current)) -> dict[str, Any]:
    account_id = int(me.account["id"])
    out = {"items": invoice_store.list_folders(account_id), "unfiled": invoice_store._unfiled_count(account_id),
           "max": invoice_store.MAX_FOLDERS, "max_depth": invoice_store.MAX_FOLDER_DEPTH}
    if _statements_on():
        from app import statement_store
        out["unfiled_statements"] = statement_store.folder_counts(account_id)[1]
    return out


@router.post("/folders")
def create_folder(body: FolderBody, me: WebSession = Depends(current)) -> dict[str, Any]:
    try:
        kind = body.kind if _statements_on() else "both"   # folder types only matter once statements exist
        return invoice_store.create_folder(int(me.account["id"]), body.name, kind, body.parent_id or None)
    except invoice_store.FolderError as exc:
        raise ApiError(422, "invalid_request", str(exc)) from exc


@router.post("/folders/{folder_id}/rename")
def rename_folder(folder_id: str, body: FolderBody, me: WebSession = Depends(current)) -> dict[str, Any]:
    try:
        folder = invoice_store.rename_folder(int(me.account["id"]), folder_id, body.name)
    except invoice_store.FolderError as exc:
        raise ApiError(422, "invalid_request", str(exc)) from exc
    if not folder:
        raise ApiError(404, "not_found", "That folder was not found. It may have been deleted.")
    return folder


@router.post("/folders/{folder_id}/kind")
def set_folder_kind(folder_id: str, body: FolderKindBody, me: WebSession = Depends(current)) -> dict[str, Any]:
    """What a folder holds: invoices and statements, invoices only, or statements only."""
    try:
        folder = invoice_store.set_folder_kind(int(me.account["id"]), folder_id, body.kind)
    except invoice_store.FolderError as exc:
        raise ApiError(422, "invalid_request", str(exc)) from exc
    if not folder:
        raise ApiError(404, "not_found", "That folder was not found. It may have been deleted.")
    return folder


class FolderMoveBody(BaseModel):
    parent_id: str | None = Field(default=None, max_length=64)   # null = top level


@router.post("/folders/{folder_id}/move")
def move_folder(folder_id: str, body: FolderMoveBody, me: WebSession = Depends(current)) -> dict[str, Any]:
    """Put a folder inside another folder, or back at the top level."""
    try:
        folder = invoice_store.move_folder(int(me.account["id"]), folder_id, body.parent_id or None)
    except invoice_store.FolderError as exc:
        raise ApiError(422, "invalid_request", str(exc)) from exc
    if not folder:
        raise ApiError(404, "not_found", "That folder was not found. It may have been deleted.")
    return folder


class FolderDeleteBody(BaseModel):
    delete_contents: bool = False


@router.post("/folders/{folder_id}/delete")
def delete_folder(folder_id: str, body: FolderDeleteBody | None = None,
                  me: WebSession = Depends(current)) -> dict[str, Any]:
    """Deletes the folder. By default its invoices and statements move to Unfiled; with
    delete_contents=true they are permanently deleted too."""
    if body and body.delete_contents:
        gone = invoice_store.delete_folder_and_contents(int(me.account["id"]), folder_id)
        if gone is None:
            raise ApiError(404, "not_found", "That folder was not found. It may have been deleted.")
        return {"status": "deleted", "moved_to_unfiled": 0, "deleted": gone}
    moved = invoice_store.delete_folder(int(me.account["id"]), folder_id)
    if moved is None:
        raise ApiError(404, "not_found", "That folder was not found. It may have been deleted.")
    return {"status": "deleted", "moved_to_unfiled": moved}


@router.post("/invoices/move")
def move_invoices(body: MoveBody, me: WebSession = Depends(current)) -> dict[str, Any]:
    try:
        moved = invoice_store.move_documents(int(me.account["id"]), body.ids, body.folder_id or None)
    except invoice_store.FolderError as exc:
        raise ApiError(404, "not_found", str(exc)) from exc
    return {"status": "moved", "moved": moved}


@router.get("/invoices/{doc_id}/neighbours")
def invoice_neighbours(doc_id: str, me: WebSession = Depends(current), q: str = Query("", max_length=100),
                       review: str = Query("", pattern="^(|flagged|clear|duplicate)$"),
                       currency: str = Query("", max_length=3),
                       date_from: str = Query("", pattern=r"^(|\d{4}-\d{2}-\d{2})$"),
                       date_to: str = Query("", pattern=r"^(|\d{4}-\d{2}-\d{2})$"),
                       folder: str = Query("", pattern="^(|unfiled|[0-9a-f]{32})$"),
                       job: str = Query("", pattern="^(|[0-9a-f]{32})$")) -> dict[str, Any]:
    """Previous / next invoice in the list the customer came from (same folder and filters)."""
    return invoice_store.neighbours(int(me.account["id"]), doc_id, q=q, review=review, currency=currency,
                                    date_from=date_from, date_to=date_to, folder=folder, job=job)


@router.get("/invoices/{doc_id}")
def get_invoice(doc_id: str, me: WebSession = Depends(current)) -> dict[str, Any]:
    doc = invoice_store.get_document(int(me.account["id"]), doc_id)
    if not doc:
        raise ApiError(404, "not_found", "That invoice result was not found. It may have been deleted.")
    return doc


PREVIEW_MAX_SIDE = 2000


def _original_or_404(me: "WebSession", doc_id: str) -> tuple[bytes, str, str]:
    found = invoice_store.load_original(int(me.account["id"]), doc_id)
    if not found:
        raise ApiError(404, "not_found", "The original file for this invoice is not available.")
    return found


class LineEdit(BaseModel):
    line_no: int = Field(ge=1, le=10000)
    description: str | None = Field(default=None, max_length=300)
    quantity: str | None = Field(default=None, max_length=30)
    unit_price: str | None = Field(default=None, max_length=30)
    line_total: str | None = Field(default=None, max_length=30)
    checked: bool | None = None     # the customer looked at the line: it no longer needs checking
    remove: bool | None = None      # take the line off the invoice (it is not an item)


class EditBody(BaseModel):
    fields: dict[str, str | None] = Field(default_factory=dict)
    line_items: list[LineEdit] = Field(default_factory=list, max_length=500)
    checked: list[str] = Field(default_factory=list, max_length=40)     # flagged values the customer checked
    unchecked: list[str] = Field(default_factory=list, max_length=40)   # ... and takes back
    not_duplicate: bool | None = None   # "Not a duplicate" on a possible duplicate (False takes it back)
    note: str | None = Field(default=None, max_length=2000)   # the customer's own note ("" removes it)


@router.post("/invoices/{doc_id}/edit")
def edit_invoice(doc_id: str, body: EditBody, me: WebSession = Depends(current)) -> dict[str, Any]:
    """The customer corrects extracted values (header fields and line items)."""
    try:
        doc = invoice_store.edit_document(int(me.account["id"]), doc_id, body.fields,
                                          [l.model_dump(exclude_unset=True) for l in body.line_items],
                                          checked=body.checked, unchecked=body.unchecked,
                                          not_duplicate=body.not_duplicate, note=body.note)
    except ValueError as exc:
        raise ApiError(422, "invalid_request", str(exc)) from exc
    if not doc:
        raise ApiError(404, "not_found", "That invoice result was not found. It may have been deleted.")
    return doc


class CategoryBody(BaseModel):
    category: str = Field(min_length=1, max_length=40)
    line_no: int | None = Field(default=None, ge=1, le=10000)
    remember: bool = True
    all_lines: bool = False      # also set every line to this category (owner request 2026-12-12)


@router.post("/invoices/{doc_id}/category")
def set_invoice_category(doc_id: str, body: CategoryBody, me: WebSession = Depends(current)) -> dict[str, Any]:
    """The customer sets the suggested tax category of an invoice, or of one line. Setting the
    invoice's category also remembers it for that supplier (unless remember is false)."""
    from app import categories
    account_id = int(me.account["id"])
    try:
        doc = invoice_store.set_tax_category(account_id, doc_id, body.category, body.line_no,
                                             all_lines=body.all_lines and body.line_no is None)
    except ValueError as exc:
        raise ApiError(422, "invalid_request", str(exc)) from exc
    if not doc:
        raise ApiError(404, "not_found", "That invoice result was not found. It may have been deleted.")
    remembered = False
    if body.line_no is None and body.remember and (doc.get("result") or {}).get("direction") != "sent":
        remembered = categories.remember_category(account_id, doc.get("supplier_name"), body.category,
                                                  doc.get("folder_id"))
    doc["remembered_for_supplier"] = remembered
    return doc


class BulkCategoryBody(BaseModel):
    ids: list[str] = Field(min_length=1, max_length=500)
    category: str = Field(min_length=1, max_length=40)


@router.post("/invoices/category")
def set_categories_at_once(body: BulkCategoryBody, me: WebSession = Depends(current)) -> dict[str, Any]:
    """Set the tax category of many invoices at once, and of all their lines (owner request
    2026-12-12: "an option where i can change all tax categories at once"). Supplier memory is
    not changed: that stays a choice made on one invoice."""
    account_id = int(me.account["id"])
    changed, missing = 0, 0
    for doc_id in dict.fromkeys(body.ids):
        try:
            doc = invoice_store.set_tax_category(account_id, doc_id, body.category, None, all_lines=True)
        except ValueError as exc:
            raise ApiError(422, "invalid_request", str(exc)) from exc
        if doc:
            changed += 1
        else:
            missing += 1
    if not changed:
        raise ApiError(404, "not_found", "None of the selected invoices are available.")
    return {"changed": changed, "skipped": missing}


class DirectionBody(BaseModel):
    direction: str = Field(min_length=1, max_length=16)


@router.post("/invoices/{doc_id}/direction")
def set_invoice_direction(doc_id: str, body: DirectionBody, me: WebSession = Depends(current)) -> dict[str, Any]:
    """Mark an invoice as one the customer sent (sales) or a bill they received."""
    doc = invoice_store.set_direction(int(me.account["id"]), doc_id, _chosen_direction(body.direction))
    if not doc:
        raise ApiError(404, "not_found", "That invoice result was not found. It may have been deleted.")
    return doc


@router.get("/invoices/{doc_id}/original")
def download_original(doc_id: str, me: WebSession = Depends(current)) -> Response:
    """The exact file that was uploaded (decrypted for its owner only), as a download."""
    data, content_type, filename = _original_or_404(me, doc_id)
    safe = "".join(c if c.isalnum() or c in "._- " else "_" for c in filename)[:150] or "invoice"
    return Response(data, media_type=content_type, headers={
        "Content-Disposition": f'attachment; filename="{safe}"', "Cache-Control": "private, no-store",
        "X-Content-Type-Options": "nosniff"})


@router.get("/invoices/{doc_id}/preview")
def preview_original(doc_id: str, page: int = Query(1, ge=1, le=50), me: WebSession = Depends(current)) -> Response:
    """A JPEG picture of one page of the original, for showing next to the result."""
    import io as _io
    from PIL import Image, ImageOps
    data, content_type, _ = _original_or_404(me, doc_id)
    page_count = 1
    try:
        if content_type == "application/pdf":
            import pypdfium2 as pdfium
            from app.main import _PDFIUM_LOCK
            with _PDFIUM_LOCK:
                document = pdfium.PdfDocument(data)
                try:
                    page_count = len(document)
                    if page > page_count:
                        raise ApiError(404, "not_found", "That page does not exist.")
                    pdf_page = document[page - 1]
                    try:
                        # Sized by the LONGER side: the picture is shrunk to PREVIEW_MAX_SIDE anyway, and a
                        # long receipt drawn by its width alone (2000 x 8300 px, over 200 MB) ran the
                        # 512 MB server out of memory when a few were opened at once (2026-12-16).
                        longest = max(pdf_page.get_size()) or 842
                        bitmap = pdf_page.render(scale=min(3.0, PREVIEW_MAX_SIDE / longest))
                        try:
                            view = bitmap.to_pil()
                            image = view.convert("RGB")
                            view.close()
                        finally:
                            bitmap.close()
                    finally:
                        pdf_page.close()
                finally:
                    document.close()
        else:
            if page != 1:
                raise ApiError(404, "not_found", "That page does not exist.")
            picture = Image.open(_io.BytesIO(data))
            picture.draft("RGB", (PREVIEW_MAX_SIDE, PREVIEW_MAX_SIDE))   # a big JPEG is decoded at a smaller size
            image = ImageOps.exif_transpose(picture)
            image = image.convert("RGB")
        image.thumbnail((PREVIEW_MAX_SIDE, PREVIEW_MAX_SIDE))
        out = _io.BytesIO()
        # JPEG, not PNG: a scanned page as PNG was 1.3 MB and took 1-3 s just to compress, so the
        # preview box stayed blank for seconds (Re-check 21). At quality 90 it is ~0.3 MB and instant.
        image.save(out, "JPEG", quality=90)
    except ApiError:
        raise
    except Exception as exc:
        logger.exception("preview_failed")
        raise ApiError(422, "unreadable", "A preview of this file could not be made. Download the original instead.") from exc
    return Response(out.getvalue(), media_type="image/jpeg", headers={
        "Cache-Control": "private, no-store", "X-Page-Count": str(page_count), "X-Content-Type-Options": "nosniff"})


def _file_response(body: str, filename: str, media: str) -> PlainTextResponse:
    return PlainTextResponse(body, media_type=media, headers={
        "Content-Disposition": f'attachment; filename="{filename}"', "Cache-Control": "no-store"})


def _export(docs: list[dict[str, Any]], fmt: str, stem: str) -> PlainTextResponse:
    if fmt == "json":
        return _file_response(invoice_store.export_json(docs), f"{stem}.json", "application/json")
    if fmt == "items_csv":
        return _file_response(invoice_store.export_items_csv(docs), f"{stem}-line-items.csv", "text/csv; charset=utf-8")
    return _file_response(invoice_store.export_csv(docs), f"{stem}.csv", "text/csv; charset=utf-8")


@router.get("/invoices/{doc_id}/download")
def download_invoice(doc_id: str, format: str = Query("json", pattern="^(json|csv|items_csv)$"),
                     me: WebSession = Depends(current)) -> PlainTextResponse:
    doc = invoice_store.get_document(int(me.account["id"]), doc_id)
    if not doc or doc["status"] != "done":
        raise ApiError(404, "not_found", "That invoice result was not found.")
    invoice_store.record_event(int(me.account["id"]), [doc_id], f"Downloaded as {_FORMAT_NAMES[format]}")
    return _export([doc], format, f"ramvora-{doc_id[:8]}")


_FORMAT_NAMES = {"csv": "CSV", "items_csv": "line items CSV", "json": "JSON"}


class ExportBody(BaseModel):
    ids: list[str] = Field(min_length=1, max_length=200)
    format: str = Field(pattern="^(json|csv|items_csv)$")


@router.post("/invoices/export")
def export_invoices(body: ExportBody, me: WebSession = Depends(current)) -> PlainTextResponse:
    docs = invoice_store.get_documents(int(me.account["id"]), body.ids)
    if not docs:
        raise ApiError(404, "not_found", "None of the selected results are available to export.")
    invoice_store.record_event(int(me.account["id"]), [d["id"] for d in docs], f"Downloaded as {_FORMAT_NAMES[body.format]}")
    return _export(docs, body.format, f"ramvora-export-{len(docs)}")


def _folder_file_name(folder: dict[str, Any] | None) -> str:
    """A tidy file-name part for a folder: "Chrome check - statements" -> "Chrome-check-statements"."""
    import re as _re
    return _re.sub(r"[^A-Za-z0-9]+", "-", folder["name"] if folder else "unfiled").strip("-")[:40].strip("-") or "folder"


class FolderExportBody(BaseModel):
    folder: str = Field(pattern="^(all|unfiled|[0-9a-f]{32})$")       # "all" = every invoice of the account
    format: str = Field(pattern="^(json|csv|items_csv)$")


@router.post("/invoices/export-folder")
def export_invoice_folder(body: FolderExportBody, me: WebSession = Depends(current)) -> PlainTextResponse:
    """Every invoice in one folder (or Unfiled, or "all" of them), in one file."""
    import re as _re
    account_id = int(me.account["id"])
    folder = None if body.folder in ("all", "unfiled") else invoice_store.get_folder(account_id, body.folder)
    if body.folder not in ("all", "unfiled") and not folder:
        raise ApiError(404, "not_found", "That folder was not found. It may have been deleted.")
    docs = invoice_store.folder_documents(account_id, body.folder)
    if not docs:
        raise ApiError(404, "not_found", "This folder has no finished invoices to export.")
    name = "all" if body.folder == "all" else _folder_file_name(folder)
    if len(docs) <= 500:     # a whole-account export of thousands is not worth slowing down for
        invoice_store.record_event(account_id, [d["id"] for d in docs], f"Downloaded as {_FORMAT_NAMES[body.format]} (whole folder)")
    return _export(docs, body.format, f"ramvora-{name}-invoices-{len(docs)}")


class QuickBooksCheckBody(BaseModel):
    # Either the invoices picked in the list, or a whole folder ("unfiled" = in no folder), so any
    # upload can go to QuickBooks without ticking rows first (owner request 2026-12-17).
    ids: list[str] = Field(default_factory=list, max_length=200)
    folder: str | None = Field(default=None, max_length=64)
    job: str | None = Field(default=None, max_length=64)      # every invoice found in one large file


class AppFolioCheckBody(BaseModel):     # unchanged: AppFolio still takes picked invoices only
    ids: list[str] = Field(min_length=1, max_length=200)


class QuickBooksBody(BaseModel):
    ids: list[str] = Field(default_factory=list, max_length=200)
    folder: str | None = Field(default=None, max_length=64)
    job: str | None = Field(default=None, max_length=64)
    target: str = Field(pattern="^(desktop|online)$")
    mode: str = Field(pattern="^(bills|paid|sales)$")
    payment_type: str = Field(default="bank", pattern="^(bank|credit_card)$")
    payment_account: str = Field(default="", max_length=100)
    accounts: dict[str, str] = Field(default_factory=dict, max_length=40)
    date_format: str = Field(default="mdy", pattern="^(mdy|dmy)$")


def _quickbooks_docs(ids: list[str], me: "WebSession", folder: str | None = None,
                     job: str | None = None) -> list[dict[str, Any]]:
    from app import quickbooks
    if not quickbooks.enabled():
        raise ApiError(404, "not_found", "Not Found")
    account_id = int(me.account["id"])
    if folder:
        if folder not in ("all", "unfiled") and not invoice_store.get_folder(account_id, folder):
            raise ApiError(404, "not_found", "That folder was not found. It may have been deleted.")
        docs = invoice_store.folder_documents(account_id, folder)
        if not docs:
            raise ApiError(404, "not_found", "This folder has no finished invoices to export.")
        return docs
    if job:
        found = invoice_store.list_documents(account_id, job=job, status="done", limit=200)["items"]
        ids = [d["id"] for d in found]
        if not ids:
            raise ApiError(404, "not_found", "No finished invoices were found in this file yet.")
    if not ids:
        raise ApiError(422, "invalid_request", "Choose at least one invoice, or a folder.")
    docs = invoice_store.get_documents(account_id, ids)
    if not docs:
        raise ApiError(404, "not_found", "None of the selected results are available to export.")
    return docs


@router.post("/invoices/quickbooks/check")
def quickbooks_check(body: QuickBooksCheckBody, me: WebSession = Depends(current)) -> dict[str, Any]:
    """What a QuickBooks download would contain, before the file is made (new; separate from /export)."""
    from app import quickbooks
    return quickbooks.summary(_quickbooks_docs(body.ids, me, body.folder, body.job))


@router.post("/invoices/quickbooks")
def quickbooks_export(body: QuickBooksBody, me: WebSession = Depends(current)) -> PlainTextResponse:
    from app import quickbooks
    docs = _quickbooks_docs(body.ids, me, body.folder, body.job)
    if any(len(k) > 40 or len(v) > 100 for k, v in body.accounts.items()):
        raise ApiError(422, "invalid_request", "Account names can be up to 100 characters.")
    text, ext, plan = quickbooks.build(docs, body.target, body.mode, accounts=body.accounts,
                                       payment_type=body.payment_type, payment_account=body.payment_account, date_format=body.date_format)
    if not plan.entries:
        raise ApiError(422, "invalid_request", "None of the selected invoices can go into QuickBooks yet. "
                                               "Check the reasons listed and fix the invoices first.")
    invoice_store.record_event(int(me.account["id"]), [e.doc_id for e in plan.entries][:500],
                               f"Downloaded for QuickBooks {'Online' if body.target == 'online' else 'Desktop'}")
    name = f"ramvora-quickbooks-{body.target}-{body.mode}-{len(plan.entries)}.{ext}"
    media = "text/plain; charset=utf-8" if ext == "iif" else "text/csv; charset=utf-8"
    response = _file_response(text, name, media)
    response.headers["X-Export-Included"] = str(len(plan.entries))
    response.headers["X-Export-Skipped"] = str(len(plan.skipped))
    return response


class AppFolioBody(BaseModel):
    ids: list[str] = Field(min_length=1, max_length=200)
    property_name: str = Field(default="", max_length=100)
    accounts: dict[str, str] = Field(default_factory=dict, max_length=40)
    due_days: int = Field(default=0, ge=0, le=365)
    date_format: str = Field(default="mdy", pattern="^(mdy|dmy)$")


def _appfolio_docs(ids: list[str], me: "WebSession") -> list[dict[str, Any]]:
    from app import appfolio
    if not appfolio.enabled():
        raise ApiError(404, "not_found", "Not Found")
    docs = invoice_store.get_documents(int(me.account["id"]), ids)
    if not docs:
        raise ApiError(404, "not_found", "None of the selected results are available to export.")
    return docs


@router.post("/invoices/appfolio/check")
def appfolio_check(body: AppFolioCheckBody, me: WebSession = Depends(current)) -> dict[str, Any]:
    """What an AppFolio bill file would contain, before it is made."""
    from app import appfolio
    return appfolio.summary(_appfolio_docs(body.ids, me))


@router.post("/invoices/appfolio")
def appfolio_export(body: AppFolioBody, me: WebSession = Depends(current)) -> PlainTextResponse:
    from app import appfolio
    docs = _appfolio_docs(body.ids, me)
    if any(len(k) > 40 or len(v) > 100 for k, v in body.accounts.items()):
        raise ApiError(422, "invalid_request", "Account names can be up to 100 characters.")
    text, plan = appfolio.build(docs, property_name=body.property_name, accounts=body.accounts,
                                due_days=body.due_days, date_format=body.date_format)
    if not plan.entries:
        raise ApiError(422, "invalid_request", "None of the selected invoices can go into AppFolio yet. "
                                               "Check the reasons listed and fix the invoices first.")
    invoice_store.record_event(int(me.account["id"]), [e.doc_id for e in plan.entries], "Downloaded for AppFolio")
    response = _file_response(text, f"ramvora-appfolio-bills-{len(plan.entries)}.csv", "text/csv; charset=utf-8")
    response.headers["X-Export-Included"] = str(len(plan.entries))
    response.headers["X-Export-Skipped"] = str(len(plan.skipped))
    return response


class DeleteBody(BaseModel):
    ids: list[str] | None = Field(default=None, max_length=200)
    all: bool = False


@router.post("/invoices/delete")
def delete_invoices(body: DeleteBody, me: WebSession = Depends(current)) -> dict[str, Any]:
    if body.all:
        deleted = invoice_store.delete_documents(int(me.account["id"]), None)
    else:
        deleted = invoice_store.delete_documents(int(me.account["id"]), body.ids or [])
    return {"status": "deleted", "deleted": deleted}


# --------------------------------------------------------------------------- developer access

@router.get("/developer")
def developer(request: Request, me: WebSession = Depends(current)) -> dict[str, Any]:
    acc = me.account
    issued = acc.get("key_issued")
    return {
        "has_key": issued is None or bool(issued),  # NULL = key issued the old way (API customers)
        # Masked key (prefix + last 4). Keys made before this was stored have none.
        "key_hint": api_key_hint(int(acc["id"])) if (issued is None or bool(issued)) else None,
        "scopes": sorted(key_scopes(acc)),
        "requests_last_hour": requests_by_product(int(acc["id"])),
        "usage": _usage(acc),
        "base_url": _base_url(request),
        "docs_url": "/docs/" + default_product().docs_slug,
    }


@router.post("/developer/key")
def create_developer_key(me: WebSession = Depends(current)) -> dict[str, str]:
    from app.main import enforce_account_access
    enforce_account_access(me.account)
    try:
        raw = rotate_api_key(int(me.account["id"]))
    except ValueError as exc:
        raise ApiError(409, "conflict", str(exc)) from exc
    return {"api_key": raw, "key_hint": key_hint(raw),
            "warning": "Copy this key now. It is shown only once. Any previous key stopped working."}


@router.post("/developer/key/disable")
def disable_developer_key(me: WebSession = Depends(current)) -> dict[str, str]:
    disable_account_api_key(int(me.account["id"]))
    return {"status": "disabled"}


# --------------------------------------------------------------------------- billing

class PlanBody(BaseModel):
    plan: str = Field(min_length=2, max_length=40)


@router.post("/billing/checkout")
def web_checkout(body: PlanBody, request: Request, me: WebSession = Depends(current)) -> dict[str, str]:
    from app.billing import create_account_checkout
    try:
        return {"checkout_url": create_account_checkout(me.account, me.user["email"], body.plan, _base_url(request))}
    except LookupError as exc:
        raise ApiError(409, "has_subscription", str(exc)) from exc
    except ValueError as exc:
        raise ApiError(422, "invalid_request", str(exc)) from exc
    except RuntimeError as exc:
        logger.error("web_checkout_unavailable reason=%s", exc)
        raise ApiError(503, "unavailable", "Checkout is temporarily unavailable. Please try again later.") from exc


@router.post("/billing/change-plan")
def web_change_plan(body: PlanBody, request: Request, me: WebSession = Depends(current)) -> dict[str, str]:
    from app.billing import change_account_plan, create_account_checkout
    try:
        result = change_account_plan(me.account, body.plan)
        if result["action"] == "checkout":
            return {"action": "checkout", "checkout_url": create_account_checkout(me.account, me.user["email"], body.plan, _base_url(request))}
        return result
    except ValueError as exc:
        raise ApiError(422, "invalid_request", str(exc)) from exc
    except (RuntimeError, LookupError) as exc:
        logger.error("web_change_plan_failed reason=%s", exc)
        raise ApiError(503, "unavailable", "Plan changes are temporarily unavailable. Please try again later.") from exc


@router.post("/billing/portal")
def web_portal(request: Request, me: WebSession = Depends(current)) -> dict[str, str]:
    from app.billing import create_portal_session
    try:
        return {"portal_url": create_portal_session(me.account, _base_url(request) + "/app#billing")}
    except ValueError as exc:
        raise ApiError(409, "no_subscription", "You don't have a paid subscription yet. Choose a plan first.") from exc
    except RuntimeError as exc:
        logger.error("web_portal_unavailable reason=%s", exc)
        raise ApiError(503, "unavailable", "The billing portal is temporarily unavailable.") from exc


def _payments_mode() -> str:
    """"test" while the server uses a Stripe test key, so the billing page can say no real card is charged."""
    from app.owner import payments_mode
    return payments_mode()


@router.get("/billing/history")
def web_billing_history(me: WebSession = Depends(current)) -> dict[str, Any]:
    from app.billing import billing_history, scheduled_change
    try:
        out: dict[str, Any] = {"invoices": billing_history(me.account)}
    except Exception as exc:
        logger.error("billing_history_failed reason=%s", exc)
        return {"invoices": [], "unavailable": True}
    try:
        out["scheduled_change"] = scheduled_change(me.account)
    except Exception as exc:  # the page still works without it
        logger.error("scheduled_change_failed reason=%s", exc)
    return out


@router.post("/billing/keep-plan")
def web_keep_plan(me: WebSession = Depends(current)) -> dict[str, str]:
    """Cancel a scheduled downgrade: the current plan simply continues."""
    from app.billing import keep_current_plan
    return keep_current_plan(me.account)


# --------------------------------------------------------------------------- account deletion

class DeleteAccountBody(BaseModel):
    password: str = Field(min_length=1, max_length=accounts.MAX_PASSWORD)
    confirm: str = Field(pattern="^DELETE$")


@router.post("/account/delete")
def delete_account(body: DeleteAccountBody, response: Response, me: WebSession = Depends(current)) -> dict[str, Any]:
    if not accounts.verify_password(body.password, me.user["password_hash"]):
        raise ApiError(400, "wrong_password", "Your password is not correct.")
    customer_id = me.account.get("stripe_customer_id")
    if customer_id:
        from app.billing import cancel_customer_subscriptions
        try:
            cancel_customer_subscriptions(str(customer_id))
        except Exception as exc:
            logger.exception("account_delete_cancel_failed")
            raise ApiError(503, "unavailable", "We couldn't cancel your subscription, so nothing was deleted. "
                                               "Please try again or contact support.") from exc
    deleted = delete_customer_local_data(int(me.account["id"]))
    response.delete_cookie(COOKIE, path="/")
    return {"status": "deleted", "records_deleted": deleted,
            "note": "Stripe keeps payment records as the law requires. Encrypted backups expire on their normal schedule."}


# --------------------------------------------------------------------------- bank statements
# Owner request 2026-12-05. Switched off unless BANK_STATEMENTS=on. Since 2026-12-08 what was read is
# saved (encrypted, 90 days, never the PDF) in the customer's folders; see app/statement_store.py.

def _require_statements() -> None:
    if not _statements_on():
        raise ApiError(404, "not_found", "Not Found")


def _pdf_page_count(data: bytes) -> int:
    import pypdfium2 as pdfium
    from app import main as core
    if not data.startswith(b"%PDF"):
        raise ApiError(400, "invalid_request", "The file does not appear to be a valid PDF.")
    with core._PDFIUM_LOCK:
        try:
            document = pdfium.PdfDocument(data)
        except Exception as exc:
            raise ApiError(400, "invalid_request", "The uploaded PDF is invalid or unreadable.") from exc
        try:
            count = len(document)
        finally:
            document.close()
    if count < 1:
        raise ApiError(400, "invalid_request", "The uploaded PDF contains no pages.")
    return count


@router.get("/statements/jobs")
def statement_jobs_list(me: WebSession = Depends(current)) -> dict[str, Any]:
    from app import statement_jobs
    _require_statements()
    return {"items": statement_jobs.list_for(int(me.account["id"]))}


@router.get("/statements/jobs/{job_id}")
def statement_job(job_id: str, me: WebSession = Depends(current)) -> dict[str, Any]:
    from app import statement_jobs
    _require_statements()
    job = statement_jobs.get(int(me.account["id"]), job_id)
    if not job:
        raise ApiError(404, "not_found", "This statement is no longer being read. If the server restarted, upload it "
                                         "again; no pages were charged.")
    return job


@router.post("/statements/jobs/{job_id}/cancel")
def statement_job_cancel(job_id: str, me: WebSession = Depends(current)) -> dict[str, Any]:
    from app import statement_jobs
    _require_statements()
    job = statement_jobs.cancel(int(me.account["id"]), job_id)
    if not job:
        raise ApiError(404, "not_found", "That statement was not found.")
    return job


@router.post("/statements/read")
async def read_statement(file: UploadFile = File(...), folder_id: str = Form("", max_length=64),
                         me: WebSession = Depends(current)) -> dict[str, Any]:
    import asyncio
    from fastapi import HTTPException
    from fastapi.concurrency import run_in_threadpool
    from app import bank_statements, main as core
    from app.layout import words_from_image
    from app.security import release_usage_reservation
    _require_statements()
    core.enforce_account_access(me.account)
    pid = default_product().id
    core._record_request(me.account, pid)
    from app import statement_store
    folder_id = folder_id.strip() or None
    if folder_id:
        try:
            statement_store.check_folder(int(me.account["id"]), folder_id)
        except invoice_store.FolderError as exc:
            raise ApiError(422, "invalid_request", f"{exc} Pick another folder.") from exc
    filename = os.path.basename(file.filename or "statement.pdf")[:200]
    if not filename.lower().endswith(".pdf"):
        raise ApiError(415, "unsupported_file", "Upload the bank statement as a PDF.")
    from app import statement_jobs
    data = await file.read(statement_jobs.MAX_STATEMENT_JOB_BYTES + 1)
    if len(data) > statement_jobs.MAX_STATEMENT_JOB_BYTES:
        raise ApiError(413, "file_too_large", f"This file is larger than {statement_jobs.MAX_STATEMENT_JOB_BYTES // (1024 * 1024)} MB. "
                                              "Split it and try again.")
    if not data:
        raise ApiError(400, "invalid_request", "The file is empty.")
    # A long statement (or a big file) is read in the background with progress instead of being refused.
    if len(data) > core.MAX_UPLOAD_BYTES or await run_in_threadpool(core._needs_background, data):
        total = await run_in_threadpool(_pdf_page_count, data)
        try:
            job = statement_jobs.start(account=me.account, user_id=int(me.user["id"]), data=data, filename=filename,
                                       folder_id=folder_id, pages=total, product_id=pid)
        except statement_jobs.StatementJobError as exc:
            raise ApiError(exc.status, exc.code, exc.message) from exc
        return {"job": job}
    try:
        pages = await run_in_threadpool(core._preflight_page_count, data, ".pdf")
    except HTTPException as exc:
        raise ApiError(exc.status_code, "invalid_request", str(exc.detail)) from exc
    try:
        reservation = core._reserve_page_usage(me.account, pages, pid)
    except HTTPException as exc:
        raise ApiError(exc.status_code, "usage_limit", str(exc.detail)) from exc
    try:
        try:
            await asyncio.wait_for(core._FILE_PROCESSING_SEMAPHORE.acquire(), timeout=core.FILE_QUEUE_WAIT_SECONDS)
        except asyncio.TimeoutError:
            raise ApiError(503, "busy", "RAMVORA is busy reading other files. Please retry in about 15 seconds. No pages were charged.")
        try:
            statement, _pages, _ocr = await run_in_threadpool(
                bank_statements.read_pdf, data, max_pages=core.MAX_PDF_PAGES, max_scanned=core.MAX_OCR_PAGES,
                lock=core._PDFIUM_LOCK, render_scan=core._render_scan, ocr_words=words_from_image)
        except ValueError as exc:
            raise ApiError(413, "too_many_pages", f"{exc} No pages were charged.") from exc
        except HTTPException as exc:
            raise ApiError(exc.status_code, "unreadable", str(exc.detail)) from exc
        finally:
            core._FILE_PROCESSING_SEMAPHORE.release()
        if not statement["transactions"]:
            raise ApiError(422, "no_transactions", "No transactions were found in this file. It may not be a bank "
                                                   "statement, or its layout is not supported yet. No pages were charged.")
    except Exception:
        release_usage_reservation(me.account["id"], reservation)
        raise
    statement["filename"] = filename
    statement["pages_charged"] = pages
    from app import transaction_categories
    transaction_categories.categorise(statement, int(me.account["id"]), folder_id or None)
    # Saved (encrypted) in the chosen folder so it can be opened, corrected and exported later.
    try:
        saved = statement_store.save(int(me.account["id"]), int(me.user["id"]), statement, folder_id)
        statement.update(id=saved["id"], folder_id=folder_id, expires_at=saved["expires_at"], saved=True)
    except invoice_store.StorageNotConfigured:
        logger.error("results_storage_unconfigured")
        statement["saved"] = False
        statement["warnings"].append("This statement could not be saved right now; download the files before you leave.")
    return statement


class StatementRow(BaseModel):
    date: str | None = Field(default=None, max_length=10)
    description: str = Field(default="", max_length=400)
    money_out: str | None = Field(default=None, max_length=20)
    money_in: str | None = Field(default=None, max_length=20)
    balance: str | None = Field(default=None, max_length=20)
    category: str | None = Field(default=None, max_length=40)
    category_status: str | None = Field(default=None, max_length=20)
    category_reason: str | None = Field(default=None, max_length=300)


class StatementExportBody(BaseModel):
    rows: list[StatementRow] = Field(min_length=1, max_length=3000)
    target: str = Field(pattern="^(excel|online|desktop)$")
    date_format: str = Field(default="mdy", pattern="^(mdy|dmy)$")
    account_type: str = Field(default="bank", pattern="^(bank|credit_card)$")
    account: str = Field(default="", max_length=100)
    out_account: str = Field(default="", max_length=100)
    in_account: str = Field(default="", max_length=100)
    use_categories: bool = False    # QuickBooks Desktop: book each row to its category's account
    filename: str = Field(default="statement", max_length=200)


@router.post("/statements/export")
def export_statement(body: StatementExportBody, me: WebSession = Depends(current)) -> PlainTextResponse:
    import re as _re
    from app import custom_categories, statement_export
    _require_statements()
    try:
        text, ext, written, skipped = statement_export.build(
            [r.model_dump() for r in body.rows], body.target, body.date_format, account_type=body.account_type,
            account=body.account, out_account=body.out_account, in_account=body.in_account,
            use_categories=body.use_categories, custom=custom_categories.all_for(int(me.account["id"])))
    except ValueError as exc:
        raise ApiError(422, "invalid_request", str(exc)) from exc
    if not written:
        raise ApiError(422, "invalid_request", "None of the rows have a date and an amount.")
    stem = _re.sub(r"[^A-Za-z0-9_-]+", "-", os.path.splitext(body.filename)[0]).strip("-")[:60] or "statement"
    suffix = {"excel": "spreadsheet", "online": "quickbooks-online", "desktop": "quickbooks-desktop"}[body.target]
    media = "text/plain; charset=utf-8" if ext == "iif" else "text/csv; charset=utf-8"
    response = _file_response(text, f"{stem}-{suffix}.{ext}", media)
    response.headers["X-Export-Included"] = str(written)
    response.headers["X-Export-Skipped"] = str(len(skipped))
    return response


# Saved statements (owner request 2026-12-08): filed in the customer's folders like invoices.

class StatementIdsBody(BaseModel):
    ids: list[str] | None = Field(default=None, max_length=200)
    all: bool = False


class StatementMoveBody(BaseModel):
    ids: list[str] = Field(min_length=1, max_length=200)
    folder_id: str | None = Field(default=None, max_length=64)  # null = Unfiled


class SavedRow(StatementRow):
    needs_review: bool = False
    checked: bool = False          # the customer looked at a highlighted row and marked it as checked


class StatementRowsBody(BaseModel):
    rows: list[SavedRow] = Field(max_length=3000)


class StatementFolderExportBody(BaseModel):
    folder: str = Field(pattern="^(unfiled|[0-9a-f]{32})$")
    target: str = Field(pattern="^(excel|online|desktop)$")
    date_format: str = Field(default="mdy", pattern="^(mdy|dmy)$")
    bank_account: str = Field(default="", max_length=100)
    card_account: str = Field(default="", max_length=100)
    out_account: str = Field(default="", max_length=100)
    in_account: str = Field(default="", max_length=100)
    use_categories: bool = False


class StatementCategoryBody(BaseModel):
    row: int = Field(ge=0, le=5000)
    category: str = Field(min_length=1, max_length=40)
    remember: bool = True


@router.get("/statements")
def list_saved_statements(me: WebSession = Depends(current), folder: str = Query("", pattern="^(|unfiled|[0-9a-f]{32})$"),
                          limit: int = Query(50, ge=1, le=200), offset: int = Query(0, ge=0)) -> dict[str, Any]:
    from app import statement_store
    _require_statements()
    return statement_store.list_statements(int(me.account["id"]), folder=folder, limit=limit, offset=offset)


@router.post("/statements/move")
def move_statements(body: StatementMoveBody, me: WebSession = Depends(current)) -> dict[str, Any]:
    from app import statement_store
    _require_statements()
    try:
        moved = statement_store.move(int(me.account["id"]), body.ids, body.folder_id or None)
    except invoice_store.FolderError as exc:
        raise ApiError(422, "invalid_request", str(exc)) from exc
    return {"status": "moved", "moved": moved}


@router.post("/statements/delete")
def delete_statements(body: StatementIdsBody, me: WebSession = Depends(current)) -> dict[str, Any]:
    from app import statement_store
    _require_statements()
    deleted = statement_store.delete(int(me.account["id"]), None if body.all else (body.ids or []))
    return {"status": "deleted", "deleted": deleted}


@router.post("/statements/export-folder")
def export_statement_folder(body: StatementFolderExportBody, me: WebSession = Depends(current)) -> Response:
    """Every saved statement in one folder (or Unfiled) as one ZIP, a file per statement."""
    import re as _re
    from app import custom_categories, statement_export, statement_store
    _require_statements()
    account_id = int(me.account["id"])
    folder = None if body.folder == "unfiled" else invoice_store.get_folder(account_id, body.folder)
    if body.folder != "unfiled" and not folder:
        raise ApiError(404, "not_found", "That folder was not found. It may have been deleted.")
    statements = statement_store.folder_statements(account_id, body.folder)
    if not statements:
        raise ApiError(404, "not_found", "This folder has no saved bank statements to export.")
    data, included, _notes = statement_export.folder_zip(
        statements, body.target, body.date_format, folder_name=folder["name"] if folder else "Unfiled",
        bank_account=body.bank_account, card_account=body.card_account, out_account=body.out_account,
        in_account=body.in_account, use_categories=body.use_categories,
        custom=custom_categories.all_for(account_id))
    if not included:
        raise ApiError(422, "invalid_request", "None of the statements in this folder have rows with a date and an amount.")
    name = _folder_file_name(folder)
    suffix = statement_export.SUFFIX[body.target]
    return Response(data, media_type="application/zip", headers={
        "Content-Disposition": f'attachment; filename="ramvora-{name}-{suffix}.zip"',
        "Cache-Control": "no-store", "X-Export-Included": str(included)})


@router.get("/statements/{statement_id}")
def get_saved_statement(statement_id: str, me: WebSession = Depends(current)) -> dict[str, Any]:
    from app import statement_store
    _require_statements()
    found = statement_store.get_statement(int(me.account["id"]), statement_id)
    if not found:
        raise ApiError(404, "not_found", "That statement was not found. It may have been deleted or expired.")
    return found


@router.post("/statements/{statement_id}/category")
def set_statement_category(statement_id: str, body: StatementCategoryBody, me: WebSession = Depends(current)) -> dict[str, Any]:
    """The customer sets the category of one transaction; rows with the same payee follow, and the
    choice is remembered for that payee (unless remember is false)."""
    from app import statement_store
    _require_statements()
    try:
        found = statement_store.set_category(int(me.account["id"]), statement_id, body.row, body.category, body.remember)
    except ValueError as exc:
        raise ApiError(422, "invalid_request", str(exc)) from exc
    if not found:
        raise ApiError(404, "not_found", "That statement was not found. It may have been deleted or expired.")
    return found


@router.post("/statements/{statement_id}/rows")
def save_statement_rows(statement_id: str, body: StatementRowsBody, me: WebSession = Depends(current)) -> dict[str, Any]:
    """Keep the customer's corrections to a saved statement."""
    from app import statement_store
    _require_statements()
    found = statement_store.save_rows(int(me.account["id"]), statement_id, [r.model_dump() for r in body.rows])
    if not found:
        raise ApiError(404, "not_found", "That statement was not found. It may have been deleted or expired.")
    return found
