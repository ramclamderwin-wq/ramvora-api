from __future__ import annotations

import io
import asyncio
import contextvars
import copy
import os
import base64
import hashlib
import json
from functools import lru_cache
import re
import shutil
import warnings
import logging
import secrets
import time
from contextlib import asynccontextmanager
from pathlib import Path
from typing import Any
from datetime import datetime, timezone, timedelta

import pypdfium2 as pdfium
import pypdfium2.raw as pdfium_c
import pytesseract
from fastapi import Depends, FastAPI, File, Header, HTTPException, Request, Response, UploadFile
from fastapi.middleware.cors import CORSMiddleware
from PIL import Image, ImageOps, UnidentifiedImageError
from pydantic import BaseModel, Field
from starlette.concurrency import run_in_threadpool

from app.security import (
    UsageLimitExceeded, get_key_record, init_db, key_usage,
    reserve_usage, reserve_request_event, release_usage_reservation, release_usage_units, reserve_public_rate_limit,
    rotate_api_key, revoke_api_key, database_health_check, delete_customer_local_data,
    expire_past_due_access, count_public_rate_limit,
)
from app.billing import (
    create_checkout_session, create_portal_session, handle_webhook,
    request_api_key_recovery, confirm_api_key_recovery, cancel_customer_subscriptions,
)
from app.extraction import extract_invoice_fields
from app.bundles import Split, split_pages
from app.categories import categorise
from app.commercial_invoice import extract_commercial_invoice
from app.admin import router as admin_router
from app import owner as owner_stats
from app.net import client_ip
from app.layout import reconstruct, words_from_image, words_from_pdf_page
from app.photo_prep import prepare_photo
from app.receipt_zone import reread_items
from app.photo import best_reading, consistency, header_fields, is_believable, is_complete
from app.products import default_product, get_product, visible_products
from app.platform import ApiError, install_error_handlers, mount_products, quota_for
from app.security import (
    add_to_waitlist, customer_products, key_scopes, requests_by_product, usage_history, usage_window,
)
from app.billing import add_product_to_subscription

APP_NAME = "RAMVORA API"
APP_VERSION = "0.6.0"
APP_TAGLINE = "Built for what's next."
logger = logging.getLogger("invoice_api")


class _NoQueryStrings(logging.Filter):
    """Request logs keep the page address but not what follows "?" (privacy review 2026-12-14):
    search words typed in the web app, like supplier names, must not end up in the server logs."""
    def filter(self, record: logging.LogRecord) -> bool:
        args = record.args
        if isinstance(args, tuple) and len(args) >= 3 and isinstance(args[2], str) and "?" in args[2]:
            record.args = args[:2] + (args[2].split("?", 1)[0],) + args[3:]
        return True


logging.getLogger("uvicorn.access").addFilter(_NoQueryStrings())
MAX_UPLOAD_BYTES = int(os.getenv("MAX_UPLOAD_BYTES", str(25 * 1024 * 1024)))  # owner decision 2026-12-02: 25 MB
MAX_WEBHOOK_BODY_BYTES = int(os.getenv("MAX_WEBHOOK_BODY_BYTES", str(1024 * 1024)))
# Every other endpoint (JSON bodies such as /v1/extract-text, at most 200,000
# characters) is capped too, so oversized bodies are never buffered in memory.
MAX_JSON_BODY_BYTES = int(os.getenv("MAX_JSON_BODY_BYTES", str(1024 * 1024)))
_UPLOAD_PATHS = {"/v1/extract-file", "/v1/extract-pdf"}


def _is_job_upload_path(path: str) -> bool:
    """Large files read in the background get their own, larger body limit (app/jobs.py)."""
    return path in ("/v1/invoices/jobs", "/web/api/jobs")


def _is_upload_path(path: str) -> bool:
    """File-upload routes get the large body limit: legacy paths and any product's */extract-file."""
    return (path in _UPLOAD_PATHS or path in ("/web/api/invoices", "/web/api/statements/read")
            or (path.startswith("/v1/") and path.endswith("/extract-file")))
MAX_PDF_PAGES = int(os.getenv("MAX_PDF_PAGES", "50"))  # owner decision 2026-12-02 (scanned pages stay at MAX_OCR_PAGES)
MAX_IMAGE_PIXELS = int(os.getenv("MAX_IMAGE_PIXELS", "25000000"))
JOBS_API_HINT = "POST /v1/invoices/jobs"  # large files: read in the background (app/jobs.py)
MAX_PDF_PAGE_PIXELS = int(os.getenv("MAX_PDF_PAGE_PIXELS", "16000000"))
MAX_OCR_PAGES = int(os.getenv("MAX_OCR_PAGES", "15"))  # was 5; owner request 2026-12-02 (11-page receipt scan)
PDF_SCAN_MAX_SCALE = float(os.getenv("PDF_SCAN_MAX_SCALE", "4.17"))  # 300 dpi
OCR_TIMEOUT_SECONDS = int(os.getenv("OCR_TIMEOUT_SECONDS", "30"))
# One wall-clock budget per upload covering EVERY OCR pass (pages, photo clean-up
# versions, fallbacks). Each Tesseract call gets only the time that is left, and
# Tesseract runs as a child process that pytesseract kills when its time is up.
# 60 s (was 30): the live server reads about 1.7x slower than a developer machine, and a long
# or faint receipt used the whole 30 s before its item lines could be re-read (Recheck 20).
OCR_REQUEST_BUDGET_SECONDS = float(os.getenv("OCR_REQUEST_BUDGET_SECONDS", "60"))
# A PDF with several scanned pages gets more time: each extra scanned page adds this much, up to
# the maximum. Each page gets a fair share, so one hard page cannot use up the others' time.
OCR_SECONDS_PER_EXTRA_PAGE = float(os.getenv("OCR_SECONDS_PER_EXTRA_PAGE", "45"))      # was 35
OCR_MAX_REQUEST_BUDGET_SECONDS = float(os.getenv("OCR_MAX_REQUEST_BUDGET_SECONDS", "600"))  # was 420
# Very large images are scaled down before OCR (faster, bounded memory). 12 MP keeps
# an A4 page at about 340 dpi, more than OCR needs.
OCR_MAX_PIXELS = int(os.getenv("OCR_MAX_PIXELS", "12000000"))
OCR_MIN_TEXT_HEIGHT_PX = int(os.getenv("OCR_MIN_TEXT_HEIGHT_PX", "10"))
# Fairness: how many files are processed at once, how long a file may wait for a
# slot before the API answers 503 + Retry-After, and how many files (running or
# waiting) one account may have at a time.
FILE_QUEUE_WAIT_SECONDS = float(os.getenv("FILE_QUEUE_WAIT_SECONDS", "20"))
MAX_FILE_JOBS_PER_KEY = int(os.getenv("MAX_FILE_JOBS_PER_KEY", "1"))
# Extra OCR passes for hard photos (shadows, stamps, small text). Only runs when the
# first reading does not reconcile; set to "false" to always use a single pass.
# Phone photos of a receipt on a table: crop to the paper, straighten, turn upright first.
# Receipts whose item lines did not add up are re-read in that area only (several cleaned-up versions).
RECEIPT_ITEM_REREAD = os.getenv("RECEIPT_ITEM_REREAD", "true").strip().lower() not in {"0", "false", "no", "off"}
PHOTO_PREP = os.getenv("PHOTO_PREP", "true").strip().lower() not in ("0", "false", "no", "off")
PHOTO_RESCUE = os.getenv("PHOTO_RESCUE", "true").strip().lower() not in ("0", "false", "no", "off")
# A receipt photo whose numbers do not add up is read once more at another size before the result is
# shown; the reading that adds up is kept (owner's store receipts, 2026-12-19).
PHOTO_SECOND_READ = os.getenv("PHOTO_SECOND_READ", "true").strip().lower() not in ("0", "false", "no", "off")
# Scanned invoices with a ruled "Date | Invoice #" box: read the box again when the first reading
# has no invoice number or date (owner report 2026-12-11). HEADER_BOX_RESCUE=off switches it off.
HEADER_BOX_RESCUE = os.getenv("HEADER_BOX_RESCUE", "true").strip().lower() not in ("0", "false", "no", "off")
OCR_LANGUAGES = os.getenv("OCR_LANGUAGES", "eng+spa")
_FILE_PROCESSING_SEMAPHORE = asyncio.Semaphore(int(os.getenv("MAX_CONCURRENT_FILE_JOBS", "2")))
_FILE_JOBS_BY_KEY: dict[int, int] = {}
_OCR_DEADLINE = __import__("threading").local()
# PDFium is not thread-safe: two threads inside it at once corrupt its heap and kill the
# whole process. Every PDFium call goes through this lock; OCR (Tesseract) runs outside it.
_PDFIUM_LOCK = __import__("threading").Lock()
TESSERACT_CMD = os.getenv("TESSERACT_CMD")
if TESSERACT_CMD:
    pytesseract.pytesseract.tesseract_cmd = TESSERACT_CMD

Image.MAX_IMAGE_PIXELS = MAX_IMAGE_PIXELS


async def _backup_scheduler() -> None:
    """Periodic encrypted backups when BACKUP_ENABLED=true (see app/backup.py)."""
    from app import backup
    interval = max(1.0, float(os.getenv("BACKUP_INTERVAL_HOURS", "24"))) * 3600
    await asyncio.sleep(max(0.0, float(os.getenv("BACKUP_FIRST_DELAY_MINUTES", "10"))) * 60)
    while True:
        try:
            await run_in_threadpool(backup.run_backup)
        except Exception as exc:  # keep the API running; failures are recorded and logged
            backup.record_failure(exc)
        await asyncio.sleep(interval)


async def _retention_scheduler() -> None:
    """Delete saved results past their 90-day retention (and expired sessions/links) every hour."""
    from app.invoice_store import purge_expired
    from app.jobs import purge as purge_jobs
    while True:
        try:
            await run_in_threadpool(purge_jobs)
        except Exception:
            logger.exception("job_purge_failed")
        try:
            counts = await run_in_threadpool(purge_expired)
            if any(counts.values()):
                logger.info("retention_purge results=%s sessions=%s email_links=%s",
                            counts["results"], counts["sessions"], counts["email_links"])
        except Exception:
            logger.exception("retention_purge_failed")
        await asyncio.sleep(3600)


@asynccontextmanager
async def lifespan(application: FastAPI):
    init_db()
    from app import jobs
    jobs.start_worker()   # large files read in the background; continues any file left mid-way
    tasks = [asyncio.create_task(_retention_scheduler())]
    if os.getenv("BACKUP_ENABLED", "").lower() in {"1", "true", "yes"}:
        tasks.append(asyncio.create_task(_backup_scheduler()))
    try:
        yield
    finally:
        jobs.stop_worker()
        for task in tasks:
            task.cancel()


ACCOUNT_TAG = "Account & billing"


def _openapi_tags() -> list[dict[str, str]]:
    tags = [{"name": ACCOUNT_TAG, "description": "One account, one API key system and one bill for every RAMVORA product."}]
    for product in visible_products():
        suffix = " (beta)" if product.status == "beta" else " (coming soon)" if product.status == "coming_soon" else ""
        tags.append({"name": product.name + suffix, "description": f"{product.tagline} Prefix: `{product.api_prefix}`."})
        if product.id == "invoices":
            tags.append({"name": "RAMVORA Bank Statements", "description": (
                "Bank and credit card statements: every transaction, checked against the balances. Uses the "
                "same key, scope (`invoices:write`) and monthly pages as RAMVORA Invoices. Prefix: `/v1/statements`.")})
    return tags


from app.monitoring import init_monitoring  # noqa: E402

MONITORING_ON = init_monitoring()

app = FastAPI(
    title=APP_NAME,
    lifespan=lifespan,
    description=("RAMVORA: APIs that read business documents for you. One account and one API key work "
                 "across every product; endpoints are grouped by product below. Verify every result "
                 "against the original document. Built for what's next."),
    version=APP_VERSION,
    docs_url="/docs/reference",
    redoc_url="/docs/redoc",
    openapi_tags=_openapi_tags(),
)
install_error_handlers(app)


def _openapi_with_key_button() -> dict[str, Any]:
    """The API reference gets an "Authorize" button for the API key (Bearer), so developers can
    use "Try it out". This only describes how keys are sent; it does not change authentication."""
    if app.openapi_schema:
        return app.openapi_schema
    from fastapi.openapi.utils import get_openapi
    schema = get_openapi(title=app.title, version=app.version, description=app.description,
                         routes=app.routes, tags=app.openapi_tags)
    schema.setdefault("components", {}).setdefault("securitySchemes", {})["ApiKey"] = {
        "type": "http", "scheme": "bearer",
        "description": "Your RAMVORA API key (starts with iia_live_ or iia_test_). "
                       "Create one in the app under Developer API.",
    }
    for path, ops in schema.get("paths", {}).items():
        if not path.startswith("/v1/") or path == "/v1/billing/webhook":
            continue
        for op in ops.values():
            if isinstance(op, dict):
                op.setdefault("security", [{"ApiKey": []}])
    app.openapi_schema = schema
    return schema


app.openapi = _openapi_with_key_button  # type: ignore[method-assign]


class UploadBodySizeLimitMiddleware:
    """Reject oversized upload bodies before multipart parsing can spool them."""
    def __init__(self, application, max_bytes: int):
        self.application = application
        self.max_bytes = max_bytes

    async def __call__(self, scope, receive, send):
        path = scope.get("path")
        if scope["type"] != "http":
            await self.application(scope, receive, send)
            return

        if path == "/v1/billing/webhook":
            body_limit = MAX_WEBHOOK_BODY_BYTES
        elif _is_job_upload_path(path or "") and scope.get("method") == "POST":
            from app.jobs import MAX_JOB_UPLOAD_BYTES
            body_limit = MAX_JOB_UPLOAD_BYTES + 128 * 1024
        elif _is_upload_path(path or ""):
            body_limit = self.max_bytes
        else:
            body_limit = MAX_JSON_BODY_BYTES
        headers = dict(scope.get("headers", []))
        content_length = headers.get(b"content-length")
        if content_length:
            try:
                if int(content_length) > body_limit:
                    await self._reject(send)
                    return
            except ValueError:
                await self._reject(send)
                return

        total = 0
        oversized = False

        async def limited_receive():
            nonlocal total, oversized
            if oversized:
                return {"type": "http.request", "body": b"", "more_body": False}
            message = await receive()
            if message["type"] == "http.request":
                total += len(message.get("body", b""))
                if total > body_limit:
                    oversized = True
                    return {"type": "http.request", "body": b"", "more_body": False}
            return message

        async def guarded_send(message):
            if not oversized:
                await send(message)

        await self.application(scope, limited_receive, guarded_send)
        if oversized:
            await self._reject(send)

    async def _reject(self, send):
        body = b'{"detail":"Request body exceeds the configured size limit."}'
        await send({
            "type": "http.response.start",
            "status": 413,
            "headers": [
                (b"content-type", b"application/json"),
                (b"content-length", str(len(body)).encode("ascii")),
                (b"cache-control", b"no-store"),
            ],
        })
        await send({"type": "http.response.body", "body": body})


app.include_router(admin_router)
app.add_middleware(
    UploadBodySizeLimitMiddleware,
    max_bytes=MAX_UPLOAD_BYTES + 128 * 1024,
)
app.add_middleware(
    CORSMiddleware,
    allow_origins=os.getenv("CORS_ORIGINS", "").split(","),
    allow_credentials=False,
    allow_methods=["GET", "POST", "DELETE"],
    allow_headers=["*"],
)


_SIGNUP_PLANS = "|".join(re.escape(p.id) for p in default_product().paid_plans)


class CheckoutRequest(BaseModel):
    plan: str = Field(pattern=rf"^({_SIGNUP_PLANS})$")
    email: str = Field(min_length=5, max_length=254, pattern=r"^[^\s@]+@[^\s@]+\.[^\s@]+$")
    # Optional; new accounts start with the sign-up product. Others are added from the dashboard.
    product: str | None = Field(default=None, max_length=40)


class AddProductRequest(BaseModel):
    product: str = Field(min_length=2, max_length=40)
    plan: str = Field(min_length=2, max_length=40)


class WaitlistRequest(BaseModel):
    product: str = Field(min_length=2, max_length=40)
    email: str = Field(min_length=5, max_length=254, pattern=r"^[^\s@]+@[^\s@]+\.[^\s@]+$")


class RecoveryRequest(BaseModel):
    email: str = Field(min_length=5, max_length=254, pattern=r"^[^\s@]+@[^\s@]+\.[^\s@]+$")


class RecoveryConfirmRequest(BaseModel):
    email: str = Field(min_length=5, max_length=254, pattern=r"^[^\s@]+@[^\s@]+\.[^\s@]+$")
    code: str = Field(pattern=r"^\d{6}$")


HOLD_DETAIL = "API access is suspended pending a billing review. Contact support."


def _active_key_record(authorization: str | None, request: Request | None = None) -> dict[str, Any]:
    if not authorization or not authorization.startswith("Bearer "):
        raise HTTPException(status_code=401, detail="A valid Bearer API key is required.")
    ip = client_ip(request) if request is not None else None
    limit = int(os.getenv("INVALID_KEY_RATE_LIMIT", "30"))
    if ip and count_public_rate_limit(ip, "invalid_api_key", 60) >= limit:
        raise HTTPException(status_code=429, detail="Too many invalid API key attempts. Please wait and try again.")
    record = get_key_record(authorization[7:].strip())
    if not record and ip:
        try:
            reserve_public_rate_limit(ip, "invalid_api_key", limit + 1, 60)
        except UsageLimitExceeded:
            pass
    if not record or record.get("revoked_at"):
        raise HTTPException(status_code=401, detail="API key is invalid or inactive.")
    if record.get("access_hold_reason"):
        raise HTTPException(status_code=403, detail=HOLD_DETAIL)
    if not record["active"]:
        raise HTTPException(status_code=401, detail="API key is invalid or inactive.")
    return record


def require_api_key(request: Request, authorization: str | None = Header(default=None)) -> dict[str, Any]:
    record = _active_key_record(authorization, request)
    _enforce_payment_grace(record)
    return record


def enforce_account_access(record: dict[str, Any]) -> dict[str, Any]:
    """The same account checks the API applies, for web app requests (no API key involved)."""
    if record.get("access_hold_reason"):
        raise HTTPException(status_code=403, detail=HOLD_DETAIL)
    if not record.get("active"):
        raise HTTPException(status_code=402, detail="This account is not active. Choose a plan to continue.")
    _enforce_payment_grace(record)
    return record


def _enforce_payment_grace(record: dict[str, Any]) -> None:
    if record.get("subscription_status") == "past_due":
        started = record.get("past_due_since")
        grace_hours = int(os.getenv("PAYMENT_GRACE_HOURS", "72"))
        # Legacy past_due rows without a timestamp cannot receive an indefinite grace period.
        if not started:
            expire_past_due_access(record["id"])
            raise HTTPException(status_code=402, detail="Payment is overdue. Update your payment method to restore API access.")
        try:
            past_due_at = datetime.fromisoformat(started)
        except ValueError:
            past_due_at = datetime.now(timezone.utc) - timedelta(hours=grace_hours + 1)
        if past_due_at.tzinfo is None:
            past_due_at = past_due_at.replace(tzinfo=timezone.utc)
        if datetime.now(timezone.utc) - past_due_at > timedelta(hours=grace_hours):
            expire_past_due_access(record["id"])
            raise HTTPException(status_code=402, detail="Payment is overdue. Update your payment method to restore API access.")


def require_deletion_key(authorization: str | None = Header(default=None)) -> dict[str, Any]:
    """Allow a known key to request erasure even if it has already been revoked."""
    if not authorization or not authorization.startswith("Bearer "):
        raise HTTPException(status_code=401, detail="A valid Bearer API key is required.")
    record = get_key_record(authorization[7:].strip())
    if not record:
        raise HTTPException(status_code=401, detail="API key is invalid.")
    return record


def require_billing_key(request: Request, authorization: str | None = Header(default=None)) -> dict[str, Any]:
    return _active_key_record(authorization, request)


def _throttle_public_request(request: Request, action: str, default_limit: int, window_seconds: int) -> None:
    subject = client_ip(request)
    try:
        limit = int(os.getenv(f"{action.upper()}_RATE_LIMIT", str(default_limit)))
        reserve_public_rate_limit(subject, action, limit, window_seconds)
    except UsageLimitExceeded as exc:
        raise HTTPException(status_code=429, detail=str(exc)) from exc


@app.post("/v1/billing/checkout", tags=[ACCOUNT_TAG])
def billing_checkout(body: CheckoutRequest, http_request: Request) -> dict[str, str]:
    """Start a subscription (new account). Returns a Stripe Checkout URL."""
    if body.product and body.product != default_product().id:
        raise ApiError(422, "invalid_request",
                       f"New accounts start with {default_product().name}. Add other products from your dashboard.",
                       body.product)
    _throttle_public_request(http_request, "checkout", 5, 3600)
    try:
        url = create_checkout_session(body.plan, body.email)
    except RuntimeError as exc:
        # The specific configuration problem is for operators, not the public.
        logger.error("checkout_unavailable reason=%s", exc)
        raise HTTPException(status_code=503, detail="Checkout is temporarily unavailable. Please try again later.") from exc
    except Exception as exc:
        raise HTTPException(status_code=502, detail="Unable to create Stripe Checkout session.") from exc
    return {"checkout_url": url}


@app.post("/v1/keys/rotate", tags=[ACCOUNT_TAG])
def api_key_rotate(key_record: dict[str, Any] = Depends(require_api_key)) -> dict[str, str]:
    try:
        raw_key = rotate_api_key(key_record["id"])
    except ValueError as exc:
        raise HTTPException(status_code=409, detail=str(exc)) from exc
    return {"api_key": raw_key, "warning": "Your previous key is now invalid. Save this replacement securely."}


@app.post("/v1/keys/revoke", tags=[ACCOUNT_TAG])
def api_key_revoke(key_record: dict[str, Any] = Depends(require_billing_key)) -> dict[str, str]:
    from app.security import account_has_web_user, disable_account_api_key
    if account_has_web_user(int(key_record["id"])):
        # A web account keeps working; only its developer key stops.
        disable_account_api_key(int(key_record["id"]))
        return {"status": "revoked"}
    revoke_api_key(key_record["id"])
    return {"status": "revoked"}


@app.post("/v1/billing/recovery/request", tags=[ACCOUNT_TAG])
def billing_recovery_request(body: RecoveryRequest, response: Response, http_request: Request) -> dict[str, str]:
    _throttle_public_request(http_request, "recovery_request", 5, 3600)
    response.headers["Cache-Control"] = "no-store, no-cache, must-revalidate, private"
    try:
        reserve_public_rate_limit(body.email.lower(), "recovery_email", 3, 3600)
        request_api_key_recovery(body.email.lower())
    except UsageLimitExceeded as exc:
        raise HTTPException(status_code=429, detail=str(exc)) from exc
    except RuntimeError as exc:
        logger.error("recovery_unavailable reason=%s", exc)
        raise HTTPException(status_code=503, detail="Key recovery is temporarily unavailable. Please try again later.") from exc
    except Exception as exc:
        raise HTTPException(status_code=502, detail="Unable to process the recovery request right now.") from exc
    return {"message": "If an eligible subscription exists for that email, a verification code has been sent."}


@app.post("/v1/billing/recovery/confirm", tags=[ACCOUNT_TAG])
def billing_recovery_confirm(body: RecoveryConfirmRequest, response: Response, http_request: Request) -> dict[str, str]:
    _throttle_public_request(http_request, "recovery_confirm", 10, 600)
    response.headers["Cache-Control"] = "no-store, no-cache, must-revalidate, private"
    response.headers["Pragma"] = "no-cache"
    try:
        confirm_api_key_recovery(body.email.lower(), body.code)
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc
    except RuntimeError as exc:
        logger.error("recovery_unavailable reason=%s", exc)
        raise HTTPException(status_code=503, detail="Key recovery is temporarily unavailable. Please try again later.") from exc
    except Exception as exc:
        raise HTTPException(status_code=502, detail="Unable to complete key recovery right now.") from exc
    return {"message": "Your API key has been rotated and sent to your verified email address."}


@app.delete("/v1/account", tags=[ACCOUNT_TAG])
def delete_account(key_record: dict[str, Any] = Depends(require_deletion_key)) -> dict[str, Any]:
    customer_id = key_record.get("stripe_customer_id")
    if customer_id:
        try:
            cancel_customer_subscriptions(str(customer_id))
        except Exception as exc:
            logger.exception("Stripe subscription cancellation failed during account deletion.")
            raise HTTPException(
                status_code=503,
                detail="Unable to cancel the billing subscription. No local account data was deleted; retry or contact support.",
            ) from exc
    deleted = delete_customer_local_data(int(key_record["id"]))
    return {
        "status": "deleted",
        "local_api_records_deleted": deleted,
        "billing_records": "Stripe retains payment and invoice records as required by its legal obligations.",
    }


@app.post("/v1/billing/portal", tags=[ACCOUNT_TAG])
def billing_portal(
    key_record: dict[str, Any] = Depends(require_billing_key),
) -> dict[str, str]:
    try:
        url = create_portal_session(key_record)
    except ValueError as exc:
        raise HTTPException(status_code=409, detail=str(exc)) from exc
    except RuntimeError as exc:
        logger.error("portal_unavailable reason=%s", exc)
        raise HTTPException(status_code=503, detail="The billing portal is temporarily unavailable. Please try again later.") from exc
    except Exception as exc:
        raise HTTPException(status_code=502, detail="Unable to create Stripe customer portal session.") from exc
    return {"portal_url": url}


@app.post("/v1/billing/webhook", include_in_schema=False)
async def billing_webhook(
    request: Request,
    stripe_signature: str | None = Header(default=None, alias="Stripe-Signature"),
) -> dict[str, str]:
    payload = await request.body()
    try:
        return handle_webhook(payload, stripe_signature)
    except ValueError as exc:
        raise HTTPException(status_code=400, detail="Invalid Stripe webhook signature or payload.") from exc
    except RuntimeError as exc:
        raise HTTPException(status_code=503, detail=str(exc)) from exc
    except Exception as exc:
        raise HTTPException(status_code=500, detail="Stripe webhook processing failed.") from exc


def _record_request(key_record: dict[str, Any], product_id: str | None = None) -> None:
    """Count an API attempt (tagged with its product) for throttling, regardless of billable outcome."""
    rpm = int(os.getenv("REQUESTS_PER_MINUTE", "60"))
    try:
        reserve_request_event(key_record["id"], rpm, product_id or default_product().id)
    except UsageLimitExceeded as exc:
        raise HTTPException(status_code=429, detail=str(exc)) from exc


def _reserve_page_usage(key_record: dict[str, Any], pages: int, product_id: str | None = None) -> str:
    """Reserve billable units against this product's monthly allowance on the account."""
    rpm = int(os.getenv("REQUESTS_PER_MINUTE", "60"))
    pid = product_id or default_product().id
    try:
        return reserve_usage(
            key_record["id"], quota_for(key_record, pid), rpm,
            units=pages, count_request=False, product_id=pid,
        )
    except UsageLimitExceeded as exc:
        raise HTTPException(status_code=429, detail=str(exc)) from exc


def _preflight_page_count(data: bytes, suffix: str) -> int:
    """Validate enough of the upload to know billable page units before OCR."""
    if suffix == ".pdf":
        if not data.startswith(b"%PDF"):
            raise HTTPException(status_code=400, detail="The file does not appear to be a valid PDF.")
        with _PDFIUM_LOCK:
            try:
                document = pdfium.PdfDocument(data)
            except Exception as exc:
                raise HTTPException(status_code=400, detail="The uploaded PDF is invalid or unreadable.") from exc
            try:
                page_count = len(document)
            finally:
                document.close()
        if page_count < 1:
            raise HTTPException(status_code=400, detail="The uploaded PDF contains no pages.")
        if page_count > MAX_PDF_PAGES:
            raise HTTPException(status_code=413, detail=(
                f"PDF exceeds the {MAX_PDF_PAGES}-page limit. Send it to {JOBS_API_HINT} "
                "to read it in the background."))
        return page_count

    try:
        with warnings.catch_warnings():
            warnings.simplefilter("error", Image.DecompressionBombWarning)
            image = Image.open(io.BytesIO(data))
            if image.width <= 0 or image.height <= 0 or image.width * image.height > MAX_IMAGE_PIXELS:
                raise HTTPException(status_code=413, detail="Image dimensions are too large.")
            image.verify()
    except HTTPException:
        raise
    except (UnidentifiedImageError, OSError, Image.DecompressionBombError, Image.DecompressionBombWarning) as exc:
        raise HTTPException(status_code=400, detail="The uploaded image is invalid, unsafe, or unreadable.") from exc
    return 1


def _needs_background(data: bytes) -> bool:
    """A PDF too big to read while the customer waits (over the page or scanned-page limit)."""
    if not data.startswith(b"%PDF"):
        return False
    with _PDFIUM_LOCK:
        try:
            document = pdfium.PdfDocument(data)
        except Exception:
            return False          # the normal path reports the bad file
        try:
            pages = len(document)
            if pages > MAX_PDF_PAGES:
                return True
            if pages <= MAX_OCR_PAGES:
                return False
            scanned = 0
            for index in range(pages):
                page = document[index]
                try:
                    text_page = page.get_textpage()
                    try:
                        if len(text_page.get_text_bounded().strip()) < 20:
                            scanned += 1
                    finally:
                        text_page.close()
                finally:
                    page.close()
                if scanned > MAX_OCR_PAGES:
                    return True
            return False
        finally:
            document.close()


def _require_tesseract() -> None:
    command = pytesseract.pytesseract.tesseract_cmd
    if not shutil.which(command):
        raise HTTPException(
            status_code=503,
            detail="OCR is unavailable. Install the Tesseract OCR engine and English language data, then restart the API.",
        )


def _prepare_for_ocr(image: Image.Image) -> Image.Image:
    """Grayscale and stretch contrast before OCR.

    Sharpening and upscaling were measured (synthetic scans and public phone photos,
    2026-11-29): both lowered accuracy on clean scans and did not help the photos,
    so they are deliberately not applied.
    """
    return ImageOps.autocontrast(ImageOps.grayscale(image.convert("RGB")))

_BUDGET_MESSAGE = ("Reading this file took longer than the {s:g}-second limit. Try a clearer scan, "
                   "a smaller image, or fewer pages. No pages were charged.")


class _OcrInfo:
    """What happened while reading one upload (kept per worker thread, reset per upload)."""

    def __init__(self) -> None:
        self.budget_hit = False      # the time budget ran out or cut a reading pass short
        self.scale = 1.0             # smallest downscale factor applied to an image
        self.small_text = False      # median OCR word height below the legibility threshold
        self.confidence = None       # lowest mean OCR word confidence (0-100) among pages read by OCR
        self.word_conf: dict[str, float] = {}   # token -> lowest OCR confidence it was read with
        self.readings: dict[str, dict[str, float]] = {}
        self.page_texts: list[str] | None = None   # text of each PDF page, for finding invoice boundaries
        self.failed_pages: set[int] = set()        # 1-based scanned pages that ran out of time (not read)
        self.page_problems: dict[int, str] = {}     # 1-based page -> why it could not be drawn (not read)
        self.budget_seconds: float | None = None   # this upload's time budget (more for multi-page scans)


def _budget_seconds() -> float:
    info = getattr(_OCR_DEADLINE, "info", None)
    return getattr(info, "budget_seconds", None) or OCR_REQUEST_BUDGET_SECONDS


def _ocr_info() -> _OcrInfo:
    info = getattr(_OCR_DEADLINE, "info", None)
    if info is None:
        info = _OCR_DEADLINE.info = _OcrInfo()
    return info


def _budget_exhausted() -> HTTPException:
    _ocr_info().budget_hit = True
    return HTTPException(status_code=408, detail=_BUDGET_MESSAGE.format(s=_budget_seconds()))


def _ocr_remaining() -> float | None:
    at = getattr(_OCR_DEADLINE, "at", None)
    return None if at is None else at - time.monotonic()


def _ocr_timeout() -> float:
    """Seconds this Tesseract call may use: the per-call cap, but never past the upload's budget."""
    remaining = _ocr_remaining()
    if remaining is None:
        return float(OCR_TIMEOUT_SECONDS)
    if remaining <= 0.5:
        raise _budget_exhausted()
    return max(1.0, min(float(OCR_TIMEOUT_SECONDS), remaining))


def _token_key(token: str) -> str:
    return re.sub(r"[^0-9a-z]", "", token.lower())


OCR_FIELD_MIN_CONFIDENCE = float(os.getenv("OCR_FIELD_MIN_CONFIDENCE", "70"))


def _low_confidence_fields(result: dict[str, Any], word_conf: dict[str, float]) -> list[str]:
    """Key fields whose words were read by OCR with low confidence (any word under the threshold)."""
    if not word_conf:
        return []
    fields = result.get("fields") or {}
    low = []
    for name in ("supplier_name", "invoice_number", "total", "subtotal", "tax"):
        value = fields.get(name)
        if value is None:
            continue
        if name in ("total", "subtotal", "tax"):
            digits = re.sub(r"\D", "", str(value)).lstrip("0")
            confs = [c for k, c in word_conf.items() if digits and re.sub(r"\D", "", k).lstrip("0") == digits]
        else:
            confs = [word_conf[k] for k in (_token_key(t) for t in str(value).split()) if k in word_conf]
        if confs and min(confs) < OCR_FIELD_MIN_CONFIDENCE:
            low.append(name)
    return low


def _header_box_rescue(image: Image.Image, text: str) -> str:
    """Add the invoice number and date from a boxed header when the reading missed them.
    Only what is missing is added, as labelled lines; the reading itself is unchanged."""
    if not HEADER_BOX_RESCUE:
        return text
    remaining = _ocr_remaining()
    if remaining is not None and remaining < 6:
        return text
    fields = (extract_invoice_fields(text).get("fields") or {})
    number, date = fields.get("invoice_number"), fields.get("invoice_date")
    has_number = bool(number and re.search(r"\d", str(number)))
    if has_number and date:
        return text
    from app import header_box
    try:
        box = header_box.read(image, timeout=min(_ocr_timeout(), 20.0))
    except RuntimeError:
        return text                      # out of time: keep the first reading
    except Exception:                    # never let the extra look fail the page
        logger.exception("header_box_rescue_failed")
        return text
    if not box:
        return text
    extra = header_box.as_lines(header_box.HeaderBox(None if has_number else box.number, None if date else box.date))
    if not extra:
        return text
    logger.info("header_box_rescue number=%s date=%s", bool(box.number and not has_number), bool(box.date and not date))
    return extra + "\n" + text


# Set while reading a photo uploaded as an image file (not a page inside a PDF).
_PHOTO_UPLOAD: contextvars.ContextVar[bool] = contextvars.ContextVar("photo_upload", default=False)


def _reading_score(text: str) -> float:
    """How complete and self-consistent a reading is (the photo rescue's measure)."""
    score, _total = consistency(text)
    return score + header_fields(text)


def _sure_words(info, text: str) -> int:
    """Words in a reading that the OCR engine is confident about (3+ letters or digits)."""
    confs = info.readings.get(text) or {}
    return sum(1 for key, conf in confs.items() if conf >= 70 and sum(ch.isalnum() for ch in key) >= 3)


def _original_reads_better(info, prepared_text: str, original_text: str) -> bool:
    """Keep the photo as taken only when its reading is clearly better than the cleaned-up one:
    more complete and consistent, or (when that is a tie) clearly more words read with confidence
    (a wrongly turned crop reads as noise)."""
    prepared_score, original_score = _reading_score(prepared_text), _reading_score(original_text)
    if original_score != prepared_score:
        return original_score > prepared_score
    prepared_sure, original_sure = _sure_words(info, prepared_text), _sure_words(info, original_text)
    return original_sure > max(1.3 * prepared_sure, prepared_sure + 3)


def _reread_receipt_items(image: Image.Image, text: str, layout: tuple[list, int] | None) -> str:
    """A receipt whose item lines did not add up: re-read that area (app/receipt_zone.py). Never
    fails the page and never runs into the time budget: the text is returned as it was.
    ``layout`` is (words, height of the image they were read from) of the reading ``text`` came from."""
    if not RECEIPT_ITEM_REREAD or layout is None:
        return text
    remaining = _ocr_remaining()
    if remaining is not None and remaining < 12:
        return text
    words, height = layout

    def read_words(version: Image.Image, config: str) -> list:
        left = _ocr_remaining()
        if left is not None and left < 6:
            raise RuntimeError("no time left for another item reading")
        return words_from_image(version, lang=OCR_LANGUAGES, timeout=min(8.0, left - 4) if left else 8.0, config=config)

    try:
        better = reread_items(image, [copy.copy(w) for w in words], height / max(1, image.height), text, read_words)
    except Exception:
        logger.exception("receipt item re-read failed")
        better = None
    if better:
        logger.info("receipt_items_reread")
        return better
    return text


def _ocr_image(image: Image.Image) -> str:
    _require_tesseract()
    image = ImageOps.exif_transpose(image)
    if image.width <= 0 or image.height <= 0 or image.width * image.height > MAX_IMAGE_PIXELS:
        raise HTTPException(status_code=413, detail="Image dimensions are too large.")
    info = _ocr_info()
    as_taken = None          # the photo as uploaded, when a cleaned-up copy is read first
    if PHOTO_PREP and _PHOTO_UPLOAD.get():
        # Only photos uploaded as images: pages inside a PDF (scanner apps, CamScanner) are already
        # cropped and straight, and are read exactly as before.
        found = prepare_photo(image)
        if found.cropped:
            logger.info("photo_prepared angle=%.1f turned=%s", found.angle, found.turned)
            as_taken, image = image, found.image

    def fit(picture: Image.Image) -> Image.Image:
        if picture.width * picture.height <= OCR_MAX_PIXELS:
            return picture
        scale = (OCR_MAX_PIXELS / (picture.width * picture.height)) ** 0.5
        info.scale = min(info.scale, scale)
        return picture.resize((max(1, int(picture.width * scale)), max(1, int(picture.height * scale))), Image.LANCZOS)

    image = fit(image)
    try:
        prepared = _prepare_for_ocr(image)
        first_pass = True
        layouts: dict[str, tuple[list, int]] = {}

        def read(version: Image.Image) -> tuple[str, float]:
            # Layout-aware reading: word positions decide columns and table rows.
            nonlocal first_pass
            logger.info("ocr_pass remaining_budget_s=%s", None if _ocr_remaining() is None else round(_ocr_remaining(), 1))
            try:
                words = words_from_image(version, lang=OCR_LANGUAGES, timeout=_ocr_timeout())
            except RuntimeError as exc:
                if "timeout" in str(exc).lower():
                    info.budget_hit = True   # recorded even if a rescue pass swallows the error
                raise
            if first_pass:
                first_pass = False
                confs0 = [w.conf for w in words if w.conf >= 0 and w.text.strip()]
                if confs0:
                    mean0 = sum(confs0) / len(confs0)
                    info.confidence = mean0 if info.confidence is None else min(info.confidence, mean0)
                heights = sorted(w.height for w in words if w.text.strip())
                if heights and heights[len(heights) // 2] < OCR_MIN_TEXT_HEIGHT_PX:
                    info.small_text = True
            confs = [w.conf for w in words if w.conf >= 0]
            text_out = reconstruct(words)
            token_conf: dict[str, float] = {}
            for w in words:
                key = _token_key(w.text)
                if key and w.conf >= 0:
                    token_conf[key] = min(token_conf.get(key, 100.0), w.conf)
            info.readings[text_out] = token_conf
            layouts[text_out] = (words, version.height)
            return text_out, (sum(confs) / len(confs) if confs else 0.0)

        text, conf = read(prepared)
        if as_taken is not None and not is_complete(text):
            remaining = _ocr_remaining()
            if remaining is None or remaining > 10:
                # The cleaned-up photo did not give a complete reading: also read the photo as it
                # was taken (exactly as before this step existed) and keep the better reading.
                hit_before = info.budget_hit
                try:
                    original = fit(as_taken)
                    original_prepared = _prepare_for_ocr(original)
                    other_text, other_conf = read(original_prepared)
                except (RuntimeError, HTTPException):
                    other_text = None          # ran out of time: keep the cleaned-up reading
                    info.budget_hit = hit_before
                if other_text is not None and _original_reads_better(info, text, other_text):
                    logger.info("photo_prepared_not_used")
                    image, prepared, text, conf = original, original_prepared, other_text, other_conf
        remaining = _ocr_remaining()
        if PHOTO_RESCUE and not is_complete(text):
            if remaining is None or remaining > 8:
                # Hard photo (shadows, stamps, small text): try cleaned-up versions and keep
                # the most self-consistent reading, within what is left of the time budget.
                # Clean documents never reach this.
                text, _version = best_reading(image, text, read, conf)
            else:
                # The reading is doubtful and there is no time left to improve it.
                info.budget_hit = True
        if text.strip():
            for key, conf in (info.readings.get(text) or {}).items():
                info.word_conf[key] = min(info.word_conf.get(key, 100.0), conf)
            found = layouts.get(text)
            text = _header_box_rescue(image, text)
            return _reread_receipt_items(image, text, found)
        return pytesseract.image_to_string(
            prepared, lang=OCR_LANGUAGES, config="--psm 6", timeout=_ocr_timeout()
        )
    except pytesseract.TesseractNotFoundError:
        _require_tesseract()
        raise
    except RuntimeError as exc:
        # pytesseract uses RuntimeError for timeouts; do not mislabel unrelated
        # image/OCR failures as a timeout.
        if "timeout" in str(exc).lower():
            raise _budget_exhausted() from exc
        logger.exception("OCR engine failed for an image.")
        raise HTTPException(status_code=500, detail="OCR processing failed.") from exc


def _scan_scale(page, width: float, height: float) -> float:
    """Render a scanned page at the resolution it was scanned at (at least 144 dpi, at most 300 dpi).

    Phone scans (CamScanner etc.) are stored at about 200-250 dpi; rendering them at 144 dpi threw
    away a third of the detail on small receipt print (owner test, 2026-12-02).
    """
    fits = (MAX_PDF_PAGE_PIXELS / max(1.0, width * height)) ** 0.5 * 0.999
    scale, native = 2.0, 0.0
    try:
        for obj in page.get_objects(filter=[pdfium_c.FPDF_PAGEOBJ_IMAGE], max_depth=1):
            px_w, _px_h = obj.get_px_size()
            left, _bottom, right, _top = obj.get_bounds()
            if right - left > 1:
                native = max(native, px_w / (right - left))
    except Exception:  # an unusual image object must never fail the upload: keep the old scale
        return min(2.0, fits)
    if fits >= 2.0:  # a normal page: unchanged
        return min(max(2.0, min(max(scale, native), PDF_SCAN_MAX_SCALE)), fits)
    # Pages stored at 72 dpi (pixels saved as points, common for phone and receipt scans) are
    # several feet tall. Render them at the size they were scanned at, never enlarged: enlarging
    # adds no detail, only memory (11 such pages at the pixel limit ran the server out of memory).
    return min(fits, max(native, 1.0)) if native else fits


def _page_text_layer(page) -> str:
    """The page's own text (layout-aware), or "" when it is an image-only (scanned) page.
    The caller holds _PDFIUM_LOCK."""
    text_page = page.get_textpage()
    try:
        page_text = text_page.get_text_bounded().strip()
        if len(page_text) >= 20:
            layout_text = reconstruct(words_from_pdf_page(text_page, page.get_size()[1]))
            page_text = layout_text.strip() or page_text
    finally:
        text_page.close()
    return page_text if len(page_text) >= 20 else ""


def _render_scan(page) -> Image.Image:
    """A scanned page as a grayscale image for OCR (independent of PDFium's buffer).
    The caller holds _PDFIUM_LOCK."""
    width, height = page.get_size()
    # Only absurd page sizes are refused (a page that would have to shrink below a quarter of
    # 72 dpi to fit); larger-than-usual scans are rendered smaller by _scan_scale.
    if (MAX_PDF_PAGE_PIXELS / max(1.0, width * height)) ** 0.5 < 0.25:
        raise HTTPException(status_code=413, detail="A PDF page is too large to rasterise safely.")
    _require_tesseract()
    bitmap = page.render(scale=_scan_scale(page, width, height))
    try:
        if bitmap.width * bitmap.height > MAX_PDF_PAGE_PIXELS:
            raise HTTPException(status_code=413, detail="A PDF page exceeds the OCR pixel limit.")
        view = bitmap.to_pil()
        try:
            # Own copy in grayscale: independent of PDFium's buffer, a third of the memory.
            return view.convert("L")
        finally:
            view.close()
    finally:
        # The rendered bitmap owns the backing buffer; close it
        # only after the PIL view has been released.
        if hasattr(bitmap, "warn_on_close"):
            bitmap.warn_on_close = False
        bitmap.close()


def _extract_pdf(data: bytes) -> tuple[str, bool, int]:
    """Text layer per page; image-only (scanned) pages are rendered one at a time (inside the PDFium
    lock) and OCR'd outside it, so memory holds one scanned page at a time however long the file is.

    A scanned page that cannot be drawn or read is skipped: its number and the reason are recorded
    (info.page_problems), it is not charged, and the other pages are still read.
    """
    info = _ocr_info()
    with _PDFIUM_LOCK:
        try:
            document = pdfium.PdfDocument(data)
        except Exception as exc:
            raise HTTPException(status_code=400, detail="The uploaded PDF is invalid or unreadable.") from exc
    try:
        with _PDFIUM_LOCK:
            page_count = len(document)
            if page_count > MAX_PDF_PAGES:
                raise HTTPException(status_code=413, detail=(
                    f"PDF exceeds the {MAX_PDF_PAGES}-page limit. Send it to {JOBS_API_HINT} "
                    "to read it in the background."))
            chunks: list[str | None] = []      # None = a scanned page, read below
            for page_index in range(page_count):
                page = document[page_index]
                try:
                    page_text = _page_text_layer(page)
                finally:
                    page.close()
                chunks.append(page_text or None)
            scans = sum(1 for c in chunks if c is None)
            if scans > MAX_OCR_PAGES:
                raise HTTPException(
                    status_code=413,
                    detail=(f"PDF exceeds the {MAX_OCR_PAGES}-page OCR limit: it has more than "
                            f"{MAX_OCR_PAGES} scanned (image-only) pages. Text PDFs can have up to "
                            f"{MAX_PDF_PAGES} pages. Split the file and try again, or send it to "
                            f"{JOBS_API_HINT} to read it in the background. No pages were charged."),
                )
        used_ocr = scans > 0
        whole_at = getattr(_OCR_DEADLINE, "at", None)
        if whole_at is not None and scans > 1:
            extra = min(OCR_SECONDS_PER_EXTRA_PAGE * (scans - 1),
                        max(0.0, OCR_MAX_REQUEST_BUDGET_SECONDS - OCR_REQUEST_BUDGET_SECONDS))
            whole_at += extra
            info.budget_seconds = OCR_REQUEST_BUDGET_SECONDS + extra
        left = scans
        for number, chunk in enumerate(chunks, start=1):
            if chunk is not None:
                continue
            _report_progress(stage="reading", done=scans - left, total=scans)
            image = None
            try:
                with _PDFIUM_LOCK:
                    page = document[number - 1]
                    try:
                        image = _render_scan(page)
                    finally:
                        page.close()
            except HTTPException as exc:
                if exc.status_code != 413 or scans == 1:
                    raise
                _page_problem(info, number, "the page is far larger than a normal page, so it could not be drawn")
            except RuntimeError as exc:
                if "tesseract" in str(exc).lower() or scans == 1:
                    raise
                logger.warning("pdf_page_render_failed page=%s reason=%s", number, type(exc).__name__)
                _page_problem(info, number, "the page could not be drawn (it may be damaged)")
            except Exception as exc:  # one damaged page must not fail the whole file
                if scans == 1:
                    raise HTTPException(status_code=400, detail="The uploaded PDF is invalid or unreadable.") from exc
                logger.warning("pdf_page_render_failed page=%s reason=%s", number, type(exc).__name__)
                _page_problem(info, number, "the page could not be drawn (it may be damaged)")
            if image is None:
                chunks[number - 1] = ""
                left -= 1
                continue
            try:
                if whole_at is None or scans == 1:
                    _OCR_DEADLINE.at = whole_at
                    chunks[number - 1] = _ocr_image(image)
                    continue
                # Fair share of what is left, so each later page still gets its turn.
                now = time.monotonic()
                _OCR_DEADLINE.at = min(whole_at, now + max(0.0, whole_at - now) / left)
                try:
                    chunks[number - 1] = _ocr_image(image)
                except HTTPException as exc:
                    if exc.status_code != 408:
                        raise
                    # This page ran out of its time: it is reported as not readable (and not charged),
                    # the other pages are still read.
                    info.failed_pages.add(number)
                    chunks[number - 1] = ""
                finally:
                    _OCR_DEADLINE.at = whole_at
            finally:
                left -= 1
                image.close()
        texts = [c or "" for c in chunks]
        _report_progress(stage="reading", done=scans, total=scans)
        info.page_texts = list(texts)
        return "\n".join(texts), used_ocr, page_count
    finally:
        with _PDFIUM_LOCK:
            document.close()


# Live progress of a website upload ("Reading page 3 of 11"). The website sets a small dict here
# before reading; it reaches the reading thread because contextvars are copied into the threadpool.
UPLOAD_PROGRESS: "contextvars.ContextVar[dict[str, Any] | None]" = contextvars.ContextVar("upload_progress", default=None)


def _report_progress(**values: Any) -> None:
    progress = UPLOAD_PROGRESS.get()
    if progress is not None:
        progress.update(values, at=time.time())


def _page_problem(info: "_OcrInfo", number: int, reason: str) -> None:
    """A scanned page that could not be read: skipped, named in the result, not charged."""
    info.failed_pages.add(number)
    info.page_problems[number] = reason


def _process_file_with_info(data: bytes, suffix: str, filename: str) -> tuple[str, bool, int, str, _OcrInfo]:
    """Read one upload within its wall-clock budget (all pages and OCR passes together)."""
    _OCR_DEADLINE.at = time.monotonic() + OCR_REQUEST_BUDGET_SECONDS
    info = _OCR_DEADLINE.info = _OcrInfo()
    try:
        return (*_process_file_inner(data, suffix, filename), info)
    finally:
        _OCR_DEADLINE.at = None
        _OCR_DEADLINE.info = None


def _process_file(data: bytes, suffix: str, filename: str) -> tuple[str, bool, int, str]:
    """Same as the API's reader, without the reading details (used by scripts and benchmarks)."""
    return _process_file_with_info(data, suffix, filename)[:4]


PARTIAL_WARNING = ("Reading stopped at the time limit; the result may be incomplete. "
                   "No pages were charged for this file.")


def _details_found(result: dict[str, Any]) -> int:
    """Invoice details read from an OCR'd page: supplier, number, date, amounts or line items.

    A currency on its own is not enough: a stray "$" in a noisy scan made an unreadable page
    count as an invoice (QA sample Q21, found 2026-12-03)."""
    fields = result.get("fields") or {}
    found = sum(v is not None for k, v in fields.items() if k != "currency")
    return found + len(result.get("line_items") or [])


def _fields_found(result: dict[str, Any]) -> int:
    meta = result.get("extraction_metadata") or {}
    if isinstance(meta.get("fields_found"), int):
        found = meta["fields_found"]
    else:
        found = sum(v is not None for v in (result.get("fields") or {}).values())
    return found + len(result.get("line_items") or [])


def _add_warning(result: dict[str, Any], message: str, field: str = "document") -> None:
    if isinstance(result.get("warnings"), list):
        result["warnings"].append(message)
    if isinstance(result.get("issues"), list):
        result["issues"].append({"severity": "warning", "field": field, "message": message})


def _reading_score(text: str) -> tuple[float, bool]:
    """(how good a photo reading is, whether it fully adds up): the key fields found, subtotal plus
    tax equal to the total, the items adding up to the subtotal, and few fields left to check."""
    from decimal import Decimal, InvalidOperation
    from app.web import _web_result
    try:
        r = _web_result(text)
    except Exception:
        return float("-inf"), False
    f = r.get("fields") or {}

    def num(name: str) -> Decimal | None:
        try:
            return Decimal(str(f[name])) if f.get(name) not in (None, "") else None
        except InvalidOperation:
            return None

    score = 0.0
    date_ok = bool(f.get("invoice_date")) and int(str(f["invoice_date"])[:4]) >= datetime.now(timezone.utc).year - 5
    supplier_ok = bool(f.get("supplier_name"))
    sure = supplier_ok and "supplier_name" not in (r.get("fields_needing_review") or [])
    score += date_ok + 0.5 * supplier_ok + 0.5 * sure + (num("total") is not None)
    sub, tax, total = num("subtotal"), num("tax") or Decimal(0), num("total")
    sums = sub is not None and total is not None and sub + tax == total
    items = r.get("line_items") or []
    items_ok = bool(items) and sub is not None and \
        sum(Decimal(str(i.get("line_total") or 0)) for i in items) == sub
    score += 2 * sums + 2 * items_ok - 0.5 * len(r.get("fields_needing_review") or [])
    return score, bool(date_ok and supplier_ok and sums and items_ok)


def _second_read(image: Image.Image, text: str) -> str:
    """Read a receipt photo once more at another size when its numbers do not add up, and keep the
    better reading. The same photo read at a different size gives slightly different misreads: one
    size got one receipt right, another size the next. Never fails the upload: if time runs short
    or anything goes wrong, the first reading is kept as it was."""
    first, adds_up = _reading_score(text)
    if adds_up:
        return text
    info = _ocr_info()
    saved = dict(vars(info))
    long_side = max(image.width, image.height)
    # A large phone photo is read smaller, a small one larger (within the pixel limit).
    target = 2000 if long_side > 2600 else min(int(long_side * 1.6), 4000)
    remaining = _ocr_remaining()
    if abs(target - long_side) < 300 or (remaining is not None and remaining < 20):
        return text
    scale = target / long_side
    try:
        other = ImageOps.exif_transpose(image).convert("RGB")
        other = other.resize((max(1, int(other.width * scale)), max(1, int(other.height * scale))), Image.LANCZOS)
        again = _ocr_image(other)
    except Exception:   # time ran short, or the second reading failed: keep the first
        logger.info("photo_second_read_skipped")
        vars(info).clear()
        vars(info).update(saved)
        return text
    # Use both readings: the store name and date sit at the top of a receipt, the prices below. Try
    # each reading whole and the top of one with the prices of the other, and keep whichever adds
    # up best (ties go to the first reading).
    top_a, body_a = _split_header(text)
    top_b, body_b = _split_header(again)
    best, best_score = text, first
    for candidate in (again, top_a + body_b, top_b + body_a):
        score, _ = _reading_score(candidate)
        if score > best_score:
            best, best_score = candidate, score
    logger.info("photo_second_read first=%.1f best=%.1f long_side=%d target=%d", first, best_score, long_side, target)
    if best is text:
        vars(info).clear()
        vars(info).update(saved)
    return best


_MONEY_LINE = re.compile(r"\d[.,]\s?\d{2}\b")


def _split_header(text: str) -> tuple[str, str]:
    """(the receipt's top, the rest): the top is everything before the first line with a money
    amount on it (store name, address, date and time lines without prices)."""
    lines = text.splitlines(keepends=True)
    cut = next((i for i, ln in enumerate(lines) if _MONEY_LINE.search(ln)), len(lines))
    return "".join(lines[:cut]), "".join(lines[cut:])


def _process_file_inner(data: bytes, suffix: str, filename: str) -> tuple[str, bool, int, str]:
    if suffix == ".pdf":
        if not data.startswith(b"%PDF"):
            raise HTTPException(status_code=400, detail="The file does not appear to be a valid PDF.")
        text, ocr_used, page_count = _extract_pdf(data)
        return text, ocr_used, page_count, "pdf"

    try:
        with warnings.catch_warnings():
            warnings.simplefilter("error", Image.DecompressionBombWarning)
            image = Image.open(io.BytesIO(data))
            if image.width <= 0 or image.height <= 0 or image.width * image.height > MAX_IMAGE_PIXELS:
                raise HTTPException(status_code=413, detail="Image dimensions are too large.")
            image.verify()
        with warnings.catch_warnings():
            warnings.simplefilter("error", Image.DecompressionBombWarning)
            image = Image.open(io.BytesIO(data))
            if image.width * image.height > MAX_IMAGE_PIXELS:
                raise HTTPException(status_code=413, detail="Image dimensions are too large.")
            token = _PHOTO_UPLOAD.set(True)
            try:
                text = _ocr_image(image)
                if PHOTO_SECOND_READ:
                    text = _second_read(image, text)
            finally:
                _PHOTO_UPLOAD.reset(token)
    except HTTPException:
        raise
    except (UnidentifiedImageError, OSError, Image.DecompressionBombError, Image.DecompressionBombWarning) as exc:
        raise HTTPException(status_code=400, detail="The uploaded image is invalid, unsafe, or unreadable.") from exc
    return text, True, 1, "image"


def _find_invoices(page_texts: list[str] | None, failed: set[int] | None = None) -> Split:
    """Where each invoice starts in a PDF (QA addendum 9). Images and 1-page files: one invoice.

    A scanned page that could not be read in time is its own entry (reported as not readable),
    never silently merged into the invoice before it."""
    if not page_texts or len(page_texts) < 2:
        return Split([(1, 1)])
    split = split_pages(page_texts, extract_invoice_fields)
    if failed and not split.uncertain:
        ranges: list[tuple[int, int]] = []
        for start, end in split.ranges:
            run = start
            for page in range(start, end + 1):
                if page in failed:
                    if run < page:
                        ranges.append((run, page - 1))
                    ranges.append((page, page))
                    run = page + 1
            if run <= end:
                ranges.append((run, end))
        split = Split(ranges, split.uncertain, split.reasons)
    return split


def _unreadable_detail(info: _OcrInfo) -> str:
    detail = ("Text was read, but no invoice details (supplier, number, date or amounts) were found. "
              "Try a clearer scan or higher-resolution photo. No pages were charged.")
    if info.scale < 1 or info.small_text:
        detail = ("The text in this image is too small to read reliably"
                  + (f" after it was reduced to {round(info.scale * 100)}% to fit the processing limit" if info.scale < 1 else "")
                  + ". Send a tighter crop or a scan of one page at 200-300 dpi. No pages were charged.")
    return detail


def _check_readable(result: dict[str, Any], ocr_used: bool, info: _OcrInfo) -> None:
    """Never "200 with nothing": an OCR reading with no invoice details is refused, not billed."""
    if ocr_used and not _details_found(result):
        if info.budget_hit:
            raise HTTPException(status_code=408, detail=_BUDGET_MESSAGE.format(s=_budget_seconds()))
        raise HTTPException(status_code=422, detail=_unreadable_detail(info))


def _finish_result(result: dict[str, Any], ocr_used: bool, info: _OcrInfo) -> None:
    """Reading-quality warnings that apply to one extracted invoice."""
    if ocr_used and (info.scale < 0.8 or info.small_text):
        _add_warning(result, "The text in this image is very small"
                     + (f" (the image was reduced to {round(info.scale * 100)}% to fit the processing limit)" if info.scale < 0.8 else "")
                     + "; some details may be missing or misread. Check them against the original.")
    low = [f for f in _low_confidence_fields(result, info.word_conf) if f not in (result.get("fields_needing_review") or [])]
    if ocr_used and low:
        result["fields_needing_review"] = sorted(set(result.get("fields_needing_review") or []) | set(low))
        if "review_required" in result:
            result["review_required"] = True
        _add_warning(result, "Some values were hard to read in the image (" + ", ".join(low)
                     + "); check them against the original.")


def _skipped_page_warnings(result: dict[str, Any], info: "_OcrInfo") -> None:
    """Name every page that was skipped, and why, so the customer knows exactly which page to fix."""
    if info.failed_pages and not isinstance(result.get("warnings"), list):
        result["warnings"] = []
    for number in sorted(info.failed_pages):
        reason = info.page_problems.get(number, "reading it took longer than its share of the time limit")
        if any(str(w).startswith(f"Page {number} could not be read") for w in result.get("warnings") or []):
            continue   # already named (a file with several invoices lists each unreadable page itself)
        _add_warning(result, f"Page {number} could not be read: {reason}. The other pages were read. "
                             f"Page {number} was not charged; upload it again on its own or as a clearer scan.")
    if info.failed_pages:
        result["pages_not_read"] = sorted(info.failed_pages)
        if "review_required" in result:
            result["review_required"] = True


def _pages_label(start: int, end: int) -> str:
    return f"page {start}" if start == end else f"pages {start}-{end}"


def _same_shop(a: Any, b: Any) -> bool:
    """ "Moonlite Diner FI" and "Moonlite Diner FtL": OCR noise at the end, same shop."""
    wa = re.findall(r"[a-z0-9&']+", str(a or "").lower())
    wb = re.findall(r"[a-z0-9&']+", str(b or "").lower())
    return bool(wa and wb and wa[:2] == wb[:2])


def _mark_possible_duplicates(invoices: list[dict[str, Any]]) -> None:
    """Two pages in a row from the same shop with the same total are usually one purchase scanned
    twice (an itemised bill and its card slip). Both are kept, never merged or dropped, but the
    second is flagged so the expense is not counted twice by mistake."""
    for before, after in zip(invoices, invoices[1:]):
        if before["status"] != "ok" or after["status"] != "ok":
            continue
        fb, fa = before.get("fields") or {}, after.get("fields") or {}
        if not fa.get("total") or fa.get("total") != fb.get("total"):
            continue
        one_unnamed = not fa.get("supplier_name") or not fb.get("supplier_name")
        same_day = bool(fa.get("invoice_date") and fa.get("invoice_date") == fb.get("invoice_date"))
        if not (_same_shop(fa.get("supplier_name"), fb.get("supplier_name")) or (one_unnamed and same_day)):
            continue
        if fa.get("invoice_number") and fb.get("invoice_number") and fa["invoice_number"] != fb["invoice_number"]:
            continue    # two numbered invoices that happen to have the same amount
        page = _pages_label(before["page_start"], before["page_end"])
        message = (f"This looks like the same purchase as {page} (same shop and the same total, "
                   f"{fa['total']}" + (", same date" if same_day else "") + "), for example an itemised bill and its card slip. If it is, delete one "
                   "of them so the expense is not counted twice.")
        after["possible_duplicate_of_page"] = before["page_start"]
        if not isinstance(after.get("warnings"), list):
            after["warnings"] = []
        _add_warning(after, message)
        after["review_required"] = True


def _bundle_result(split: Split, page_texts: list[str], text: str, extractor, ocr_used: bool,
                   info: _OcrInfo) -> tuple[dict[str, Any], int]:
    """One file, several invoices. Returns (response, pages not billed).

    The top-level fields stay those of the first invoice, so existing integrations keep
    working; every invoice (the first included) is listed in ``invoices``.
    """
    if split.uncertain:
        result = extractor(text)
        _check_readable(result, ocr_used, info)
        _finish_result(result, ocr_used, info)
        result["multiple_invoices_detected"] = True
        result["invoice_split"] = "uncertain"
        _add_warning(result, "This file may contain more than one invoice ("
                     + "; ".join(split.reasons) + "). It was not split automatically; the fields below may "
                     "mix two invoices. Check the file, and upload each invoice separately if needed.")
        if "review_required" in result:
            result["review_required"] = True
        return result, 0
    invoices: list[dict[str, Any]] = []
    unreadable = 0
    for index, (start, end) in enumerate(split.ranges, start=1):
        part = extractor("\n".join(page_texts[start - 1:end]))
        entry: dict[str, Any] = {"index": index, "page_start": start, "page_end": end, "pages": end - start + 1}
        if ocr_used and not _details_found(part):
            unreadable += end - start + 1
            timed_out = any(p in info.failed_pages for p in range(start, end + 1))
            problem = next((info.page_problems[p] for p in range(start, end + 1) if p in info.page_problems), None)
            entry.update({"status": "unreadable", "error": (
                _pages_label(start, end).capitalize() + " could not be read: " + problem + ". Not charged." if problem else
                "Reading " + _pages_label(start, end) + " took longer than its share of the time limit, so it was "
                "not read. Upload it again on its own. Not charged." if timed_out else
                "No invoice details could be read on " + _pages_label(start, end) + ". These pages were not charged.")})
        else:
            _finish_result(part, ocr_used, info)
            entry.update({"status": "ok", **part})
        invoices.append(entry)
    _mark_possible_duplicates(invoices)
    readable = [e for e in invoices if e["status"] == "ok"]
    if not readable:
        if info.budget_hit:
            raise HTTPException(status_code=408, detail=_BUDGET_MESSAGE.format(s=_budget_seconds()))
        raise HTTPException(status_code=422, detail=_unreadable_detail(info))
    first = readable[0]
    result = {k: v for k, v in first.items() if k not in ("index", "page_start", "page_end", "pages", "status")}
    for key in ("warnings", "issues", "fields_needing_review"):
        if isinstance(result.get(key), list):
            result[key] = list(result[key])
    where = ", ".join(_pages_label(e["page_start"], e["page_end"]) for e in invoices)
    _add_warning(result, f"This file contains {len(invoices)} invoices ({where}). The fields at the top are "
                         f"for the first invoice ({_pages_label(first['page_start'], first['page_end'])}); "
                         "every invoice is listed in 'invoices'.")
    for e in invoices:
        if e["status"] == "unreadable":
            _add_warning(result, e["error"])
    if "review_required" in result:
        result["review_required"] = True
    result["multiple_invoices_detected"] = True
    result["invoice_count"] = len(invoices)
    result["invoices"] = invoices
    return result, unreadable


_INLINE_SCRIPT = re.compile(rb"<script(?![^>]*\bsrc=)[^>]*>(.*?)</script>", re.S | re.I)


def _inline_script_hashes(html: bytes) -> list[str]:
    return sorted({base64.b64encode(hashlib.sha256(m).digest()).decode() for m in _INLINE_SCRIPT.findall(html)})


def is_page_html(response) -> bool:
    return response.headers.get("content-type", "").startswith("text/html")


@app.middleware("http")
async def add_security_headers(request: Request, call_next):
    started = time.monotonic()
    request_id = secrets.token_hex(8)
    try:
        response = await call_next(request)
    except Exception:
        logger.exception("request_failed request_id=%s method=%s path=%s", request_id, request.method, request.url.path)
        raise
    duration_ms = round((time.monotonic() - started) * 1000, 2)
    response.headers["X-Request-ID"] = request_id
    logger.info(
        "request_complete request_id=%s method=%s path=%s status=%s duration_ms=%s",
        request_id, request.method, request.url.path, response.status_code, duration_ms,
    )
    response.headers.setdefault("X-Content-Type-Options", "nosniff")
    response.headers.setdefault("X-Frame-Options", "DENY")
    response.headers.setdefault("Referrer-Policy", "strict-origin-when-cross-origin")
    response.headers.setdefault("Permissions-Policy", "camera=(), microphone=(), geolocation=()")
    is_page = response.headers.get("content-type", "").startswith("text/html")
    from app.site import head_tags, noindex_path
    if noindex_path(request.url.path):
        # Private, sign-in and coming-soon addresses stay out of search (Search Console 2026-12-16).
        response.headers.setdefault("X-Robots-Tag", "noindex")
    elif is_page_html(response) and request.method == "GET" and response.status_code == 200 \
            and owner_stats.TRACKED.match(request.url.path):
        # Tell search engines the main address is ramvora.io, not the Render address, so the
        # two copies of each page don't compete in Google.
        from app.site import public_base_url
        path = request.url.path.rstrip("/") or "/"
        response.headers.setdefault("Link", f'<{public_base_url()}{path}>; rel="canonical"')
    if owner_stats.should_count(request, response.status_code, response.headers.get("content-type", "")):
        await run_in_threadpool(owner_stats.record_page_view, request)  # never raises
    if is_page:
        # Pages change with every deploy (wording, scripts): the browser must check for a new
        # copy each time instead of showing an old one from its cache.
        response.headers.setdefault("Cache-Control", "no-cache")
    # Website pages get a strict policy. The interactive reference (Swagger/ReDoc)
    # loads its scripts from a CDN, so it keeps FastAPI's defaults.
    if is_page and request.url.path not in ("/docs/reference", "/docs/redoc") \
            and "content-security-policy" not in response.headers:
        # Only the exact inline scripts on this page may run: each is allowed by its SHA-256
        # hash, so an injected <script> or onclick= handler is blocked.
        body = b"".join([chunk async for chunk in response.body_iterator])
        if request.method == "GET" and response.status_code == 200 and b"<head>" in body[:2000] \
                and b'name="robots"' not in body[:4000] \
                and (noindex_path(request.url.path) or owner_stats.TRACKED.match(request.url.path)):
            # The same in the page itself: a canonical address, or noindex (Search Console 2026-12-16).
            body = body.replace(b"</head>", head_tags(request.url.path).encode() + b"</head>", 1)
        hashes = " ".join(f"'sha256-{h}'" for h in _inline_script_hashes(body))
        headers = {k: v for k, v in response.headers.items() if k.lower() != "content-length"}
        response = Response(content=body, status_code=response.status_code, headers=headers,
                            media_type=response.media_type)
        response.headers["Content-Security-Policy"] = (
            f"default-src 'self'; script-src 'self' {hashes}; style-src 'self' 'unsafe-inline'; "
            "img-src 'self' data:; connect-src 'self'; frame-ancestors 'none'; base-uri 'self'; object-src 'none'"
        ).replace("  ", " ")
    if request.url.scheme == "https":
        response.headers.setdefault("Strict-Transport-Security", "max-age=31536000; includeSubDomains")
    return response


@app.get("/v1/usage", tags=[ACCOUNT_TAG])
def usage(key_record: dict[str, Any] = Depends(require_api_key)) -> dict[str, Any]:
    return key_usage(key_record["id"], quota_for(key_record, default_product().id))


@app.get("/health")
async def health(response: Response) -> dict[str, Any]:
    """Ready only when the database accepts writes and the OCR engine is installed."""
    # Never served from a browser or proxy cache: it must show the version running right now.
    response.headers["Cache-Control"] = "no-store"
    if not database_health_check():
        raise HTTPException(status_code=503, detail="Database is unavailable.")
    if not shutil.which(pytesseract.pytesseract.tesseract_cmd):
        raise HTTPException(status_code=503, detail="OCR engine is unavailable.")
    return {"status": "ok", "service": "ramvora-api", **_build_info()}


@lru_cache(maxsize=1)
def _build_info() -> dict[str, str | None]:
    """Which code is running: the git commit (from Render or the image) and the image build time."""
    info: dict[str, Any] = {}
    try:
        info = json.loads((Path(__file__).resolve().parent.parent / "BUILD_INFO.json").read_text())
    except (OSError, ValueError):
        pass
    commit = (os.getenv("RENDER_GIT_COMMIT") or info.get("commit") or "").strip() or None
    return {"version": app.version, "commit": commit[:12] if commit else None,
            "built_at": info.get("built_at") or None}


HEIF_SUFFIXES = (".heic", ".heif")


def _heic_to_jpeg(data: bytes) -> bytes:
    """An iPhone photo (HEIC/HEIF) as a JPEG, turned the way it was taken. Raises on a bad file."""
    import pillow_heif
    pillow_heif.register_heif_opener()
    with Image.open(io.BytesIO(data)) as image:
        image = ImageOps.exif_transpose(image).convert("RGB")
        out = io.BytesIO()
        image.save(out, format="JPEG", quality=92)
    return out.getvalue()


async def convert_heic_upload(file: UploadFile) -> None:
    """iPhone photos are HEIC files. Turn one into a JPEG as it arrives, so every later step (reading,
    the kept original, the preview in any browser) handles it like any other photo. Other files are
    left alone."""
    name = Path(file.filename or "upload").name
    if Path(name).suffix.lower() not in HEIF_SUFFIXES:
        return
    data = await file.read(MAX_UPLOAD_BYTES + 1)
    if len(data) > MAX_UPLOAD_BYTES:
        raise HTTPException(status_code=413, detail="File exceeds the configured upload limit.")
    if not data:
        raise HTTPException(status_code=400, detail="The uploaded file is empty.")
    try:
        jpeg = await run_in_threadpool(_heic_to_jpeg, data)
    except Exception as exc:
        logger.info("heic_convert_failed")
        raise HTTPException(status_code=415, detail=(
            "This iPhone photo (HEIC) could not be opened. Save it as a JPG and upload it again.")) from exc
    file.file = io.BytesIO(jpeg)
    file.filename = Path(name).stem + ".jpg"
    file.size = len(jpeg)


async def _extract_upload(file: UploadFile, key_record: dict[str, Any], extractor,
                          product_id: str | None = None, folder_id: str | None = None) -> dict[str, Any]:
    """Shared upload pipeline: validate, bill by page, OCR/parse off the event loop, extract.

    Rate-limit every attempt, but only reserve billable page units after the
    upload is validated and its page count is known. Usage is released on failure.
    """
    _record_request(key_record, product_id)
    await convert_heic_upload(file)
    filename = Path(file.filename or "upload").name
    suffix = Path(filename).suffix.lower()
    allowed = {".pdf", ".png", ".jpg", ".jpeg", ".webp", ".tif", ".tiff", ".bmp"}
    if suffix not in allowed:
        raise HTTPException(status_code=415, detail="Upload a PDF, PNG, JPG, WEBP, TIFF, BMP, or HEIC file.")
    data = await file.read(MAX_UPLOAD_BYTES + 1)
    if len(data) > MAX_UPLOAD_BYTES:
        raise HTTPException(status_code=413, detail="File exceeds the configured upload limit.")
    if not data:
        raise HTTPException(status_code=400, detail="The uploaded file is empty.")

    page_units = await run_in_threadpool(_preflight_page_count, data, suffix)
    reservation_id = _reserve_page_usage(key_record, page_units, product_id)
    try:
        # All PDF parsing, image decoding and OCR run off the ASGI event loop.
        # Wait asynchronously for a file slot so queued uploads do not consume
        # worker threads or starve synchronous endpoints.
        key_id = int(key_record["id"])
        if _FILE_JOBS_BY_KEY.get(key_id, 0) >= MAX_FILE_JOBS_PER_KEY:
            raise HTTPException(status_code=429, detail=(
                "Another file from this account is still being processed. Send files one at a time."))
        _FILE_JOBS_BY_KEY[key_id] = _FILE_JOBS_BY_KEY.get(key_id, 0) + 1
        try:
            try:
                await asyncio.wait_for(_FILE_PROCESSING_SEMAPHORE.acquire(), timeout=FILE_QUEUE_WAIT_SECONDS)
            except asyncio.TimeoutError:
                raise HTTPException(status_code=503, headers={"Retry-After": "15"}, detail=(
                    "RAMVORA is busy reading other files. Please retry in about 15 seconds. No pages were charged."))
            _report_progress(stage="reading")
            try:
                text, ocr_used, page_count, source_type, info = await run_in_threadpool(
                    _process_file_with_info, data, suffix, filename
                )
            finally:
                _FILE_PROCESSING_SEMAPHORE.release()
        finally:
            _FILE_JOBS_BY_KEY[key_id] -= 1
            if _FILE_JOBS_BY_KEY[key_id] <= 0:
                _FILE_JOBS_BY_KEY.pop(key_id, None)
        if not text.strip():
            if info.budget_hit:
                raise HTTPException(status_code=408, detail=_BUDGET_MESSAGE.format(s=_budget_seconds()))
            raise HTTPException(status_code=422, detail="No readable text was found. Try a clearer scan or higher-resolution photo.")
        split = await run_in_threadpool(_find_invoices, info.page_texts, info.failed_pages)
        if not split.multiple:
            result = await run_in_threadpool(extractor, text)
            _check_readable(result, ocr_used, info)
            _finish_result(result, ocr_used, info)
            unreadable_pages = len(info.failed_pages)   # skipped pages are never charged
        else:
            result, unreadable_pages = await run_in_threadpool(
                _bundle_result, split, info.page_texts, text, extractor, ocr_used, info)
        _skipped_page_warnings(result, info)
        charged = page_count - unreadable_pages
        if unreadable_pages:
            release_usage_units(key_record["id"], reservation_id, unreadable_pages)
        if info.budget_hit:
            # Kept on purpose because some details were found, but marked and not billed.
            _add_warning(result, PARTIAL_WARNING)
            result.setdefault("extraction_metadata", {})["status"] = "partial"
            if "review_required" in result:
                result["review_required"] = True
            release_usage_reservation(key_record["id"], reservation_id)
            charged = 0
        result["source"] = {"type": source_type, "filename": filename, "ocr_used": ocr_used,
                            "pages": page_count, "pages_charged": charged}
        # Suggested US tax category (owner-approved 2026-12-02); never fails an upload.
        try:
            categorise(result, int(key_record["id"]), folder_id)
        except Exception:
            logger.exception("tax_category_failed")
        return result
    except Exception:
        release_usage_reservation(key_record["id"], reservation_id)
        raise


def _commercial_invoice_result(text: str) -> dict[str, Any]:
    result = extract_commercial_invoice(text)
    max_items = int(os.getenv("MAX_LINE_ITEMS", "500"))
    if len(result["line_items"]) > max_items:
        result["line_items"] = result["line_items"][:max_items]
        result["line_items_truncated"] = True
        result["issues"].append({"severity": "warning", "field": "line_items",
                                 "message": f"Only the first {max_items} line items are returned."})
        result["fields_needing_review"] = sorted(set(result["fields_needing_review"]) | {"line_items"})
    result["extraction_metadata"]["status"] = "beta"
    return result


# --------------------------------------------------------------------------- platform: products and account

@app.get("/v1/products", tags=[ACCOUNT_TAG])
def list_products() -> dict[str, Any]:
    """Public product catalogue (from the registry). Hidden products are never listed."""
    return {"products": [p.public_dict() for p in visible_products()]}


@app.get("/v1/account", tags=[ACCOUNT_TAG])
def account(key_record: dict[str, Any] = Depends(require_billing_key)) -> dict[str, Any]:
    """Everything the dashboard shows: your products, plans, usage per product, scopes, products to add."""
    owned = customer_products(key_record)
    start, end = usage_window(int(key_record["id"]))
    calls = requests_by_product(int(key_record["id"]))
    products = []
    for product in visible_products():
        if product.id not in owned or not product.api_enabled:
            continue
        ent = owned[product.id]
        used = key_usage(int(key_record["id"]), quota_for(key_record, product.id), product.id)
        products.append({
            "id": product.id, "name": product.name, "status": product.status, "plan": ent.get("plan"),
            "usage": used, "requests_last_hour": calls.get(product.id, 0),
            "scopes": sorted(set(product.scopes) & key_scopes(key_record)),
        })
    available = [p.public_dict() for p in visible_products() if p.purchasable and p.id not in owned]
    # Live or beta products without self-serve plans yet: shown in the dashboard as "request access".
    others = [p.public_dict() for p in visible_products()
              if p.api_enabled and not p.purchasable and p.id not in owned]
    return {
        "account": {"label": key_record.get("label"), "subscription_status": key_record.get("subscription_status"),
                    "has_subscription": bool(key_record.get("subscription_id")),
                    "billing_period": {"start": start, "end": end}},
        "scopes": sorted(key_scopes(key_record)),
        "products": products,
        "available_products": available,
        "other_products": others,
        "usage_history": usage_history(int(key_record["id"])),
    }


@app.post("/v1/billing/add-product", tags=[ACCOUNT_TAG])
def billing_add_product(body: AddProductRequest,
                        key_record: dict[str, Any] = Depends(require_api_key)) -> dict[str, str]:
    """Add another product to your subscription (one bill). Access starts when Stripe confirms."""
    try:
        return add_product_to_subscription(key_record, body.product, body.plan)
    except ValueError as exc:
        raise ApiError(409, "conflict", str(exc), body.product) from exc
    except LookupError as exc:
        raise ApiError(409, "no_subscription", str(exc), body.product) from exc
    except RuntimeError as exc:
        logger.error("add_product_unavailable reason=%s", exc)
        raise ApiError(503, "unavailable", "Adding products is temporarily unavailable.", body.product) from exc
    except Exception as exc:
        raise ApiError(502, "upstream_error", "Unable to update the Stripe subscription.", body.product) from exc


@app.post("/v1/waitlist", tags=[ACCOUNT_TAG])
def join_waitlist(body: WaitlistRequest, http_request: Request) -> dict[str, str]:
    """Join the waitlist for a coming-soon product. Only coming-soon products accept sign-ups."""
    product = get_product(body.product)
    if product is None or product.status != "coming_soon":
        raise ApiError(404, "not_found", "That product has no waitlist.", body.product)
    _throttle_public_request(http_request, "waitlist", 10, 3600)
    added = add_to_waitlist(product.id, body.email)
    return {"status": "added" if added else "already_on_list", "product": product.id,
            "message": f"Thanks. We'll email you when {product.name} is available."}


mount_products(app)
from app.products.statements_api import router as statements_api_router  # noqa: E402
app.include_router(statements_api_router)

from app.web import router as web_router  # noqa: E402  (standalone web app, session sign-in)
app.include_router(web_router)
from app.site import router as site_router  # noqa: E402  (pages read the registry)
app.include_router(site_router)

