"""Error monitoring with Sentry (launch checklist item 6). Off unless SENTRY_DSN is set.

Privacy (invoices are customers' business data):
- no request bodies, cookies, query strings or headers are sent; no IP addresses or user data
  (send_default_pii=False);
- breadcrumbs (log lines) are dropped, so nothing printed during processing leaves the server;
- exception messages that may quote invoice text are kept short and scrubbed of long numbers;
- no performance tracing (traces_sample_rate=0).
"""
from __future__ import annotations

import logging
import os
import re
from typing import Any

logger = logging.getLogger("invoice_api")
_LONG_NUMBER = re.compile(r"\d[\d ,.\-]{5,}\d")


def scrub_event(event: dict[str, Any], hint: dict[str, Any] | None = None) -> dict[str, Any] | None:
    """Remove anything that could carry customer data before an error report leaves the server."""
    request = event.get("request")
    if isinstance(request, dict):
        event["request"] = {k: request[k] for k in ("method", "url") if k in request}
        if "url" in event["request"]:
            event["request"]["url"] = str(event["request"]["url"]).split("?", 1)[0]
    event.pop("user", None)
    event.pop("breadcrumbs", None)
    for exc in ((event.get("exception") or {}).get("values") or []):
        if isinstance(exc.get("value"), str):
            exc["value"] = _LONG_NUMBER.sub("[number]", exc["value"])[:300]
        for frame in ((exc.get("stacktrace") or {}).get("frames") or []):
            frame.pop("vars", None)   # local variables could hold invoice text
    if isinstance(event.get("logentry"), dict) and isinstance(event["logentry"].get("message"), str):
        event["logentry"]["message"] = _LONG_NUMBER.sub("[number]", event["logentry"]["message"])[:300]
    return event


def init_monitoring() -> bool:
    """Start Sentry when SENTRY_DSN is configured. Never fails the app."""
    dsn = os.getenv("SENTRY_DSN", "").strip()
    if not dsn:
        logger.warning("monitoring_off reason=no_sentry_dsn")
        return False
    try:
        import sentry_sdk
        sentry_sdk.init(
            dsn=dsn,
            environment=os.getenv("SENTRY_ENVIRONMENT", "staging"),
            release=os.getenv("RENDER_GIT_COMMIT", "")[:12] or None,
            send_default_pii=False,
            include_local_variables=False,
            max_breadcrumbs=0,
            traces_sample_rate=0.0,
            send_client_reports=False,   # not even counts of discarded performance data
            before_send=scrub_event,
        )
        # One harmless message per start, so the owner can see in Sentry that reports arrive.
        event_id = sentry_sdk.capture_message(
            f"RAMVORA monitoring connected ({os.getenv('SENTRY_ENVIRONMENT', 'staging')})", level="info")
        sentry_sdk.flush(timeout=5)
        host = dsn.rsplit("@", 1)[-1].split("/", 1)[0]
        logger.warning("monitoring_on environment=%s sentry_host=%s test_event=%s", os.getenv("SENTRY_ENVIRONMENT", "staging"),
                       host, event_id or "not_sent")
        return True
    except Exception:  # monitoring must never stop RAMVORA from starting
        logger.exception("monitoring_init_failed")
        return False
