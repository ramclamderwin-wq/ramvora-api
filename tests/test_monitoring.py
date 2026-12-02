"""Launch checklist item 6: Sentry error reports, off unless SENTRY_DSN is set, never carrying
invoice data."""
from __future__ import annotations

from app import monitoring


def test_off_without_a_dsn(monkeypatch):
    monkeypatch.delenv("SENTRY_DSN", raising=False)
    assert monitoring.init_monitoring() is False


def test_error_reports_carry_no_customer_data():
    event = {
        "request": {"method": "POST", "url": "https://x/web/api/invoices?token=abc", "data": "INVOICE Acme 4111 1111 1111 1111",
                    "cookies": {"session": "s"}, "headers": {"Authorization": "Bearer iia_test_x"}, "env": {"REMOTE_ADDR": "1.2.3.4"}},
        "user": {"ip_address": "1.2.3.4", "email": "a@b.c"},
        "breadcrumbs": {"values": [{"message": "supplier Acme total 1,234.56"}]},
        "exception": {"values": [{"value": "bad amount 4111 1111 1111 1111 on invoice",
                                  "stacktrace": {"frames": [{"function": "f", "vars": {"text": "INVOICE Acme"}}]}}]},
    }
    out = monitoring.scrub_event(event)
    assert out["request"] == {"method": "POST", "url": "https://x/web/api/invoices"}
    assert "user" not in out and "breadcrumbs" not in out
    assert "4111" not in out["exception"]["values"][0]["value"]
    assert "vars" not in out["exception"]["values"][0]["stacktrace"]["frames"][0]


def test_init_with_a_dsn_uses_privacy_settings(monkeypatch):
    seen = {}
    import sentry_sdk
    monkeypatch.setattr(sentry_sdk, "init", lambda **kw: seen.update(kw))
    sent = []
    monkeypatch.setattr(sentry_sdk, "capture_message", lambda msg, level=None: sent.append(msg) or "e1")
    monkeypatch.setattr(sentry_sdk, "flush", lambda timeout=None: None)
    monkeypatch.setenv("SENTRY_DSN", "https://key@o0.ingest.sentry.io/0")
    assert monitoring.init_monitoring() is True
    assert seen["send_default_pii"] is False and seen["include_local_variables"] is False
    assert seen["max_breadcrumbs"] == 0 and seen["traces_sample_rate"] == 0.0 and seen["send_client_reports"] is False and seen["before_send"] is monitoring.scrub_event
    assert sent == ["RAMVORA monitoring connected (staging)"]
