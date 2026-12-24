"""Standalone web app: accounts, invoices, shared subscription, privacy rules."""
from __future__ import annotations

import io
import re
import sqlite3
from datetime import datetime, timedelta, timezone
from types import SimpleNamespace

import pytest
from cryptography.fernet import Fernet
from fastapi.testclient import TestClient
from reportlab.pdfgen import canvas

import app.web as web
from app.main import app
from app.security import _connect, create_api_key

PASSWORD = "correct horse battery"
INVOICE = ["Acme Supplies LLC", "Invoice No: INV-1001", "Date: 2026-03-15", "Qty Description Unit Price Amount",
           "2 Olive oil 41.25 82.50", "3 Paper towels 5.00 15.00", "1 Dish soap 2.50 2.50",
           "Subtotal: 100.00", "Sales Tax: 8.25", "Total Due: USD 108.25"]


def pdf_bytes(lines=INVOICE):
    buf = io.BytesIO()
    c = canvas.Canvas(buf)
    for i, line in enumerate(lines):
        c.drawString(50, 760 - 20 * i, line)
    c.save()
    return buf.getvalue()


@pytest.fixture
def env(tmp_path, monkeypatch):
    monkeypatch.setenv("DATABASE_PATH", str(tmp_path / "web.db"))
    monkeypatch.setenv("RESULTS_ENCRYPTION_KEY", Fernet.generate_key().decode())
    mails = []
    monkeypatch.setattr(web, "send_verification_email", lambda to, link: mails.append(("verify", to, link)))
    monkeypatch.setattr(web, "send_password_reset_email", lambda to, link: mails.append(("reset", to, link)))
    with TestClient(app) as client:
        yield SimpleNamespace(client=client, mails=mails)


def token_from(mails, kind, to):
    link = [m for m in mails if m[0] == kind and m[1] == to][-1][2]
    return re.search(r"token=([\w-]+)", link).group(1)


def register(env, email="owner@acme.test", password=PASSWORD):
    """Sign up + verify; returns a client-like helper with CSRF header set."""
    c = TestClient(app)
    assert c.post("/web/api/signup", json={"email": email, "password": password}).status_code == 200
    r = c.post("/web/api/verify", json={"token": token_from(env.mails, "verify", email)})
    assert r.status_code == 200, r.text
    c.headers["X-CSRF-Token"] = r.json()["csrf"]
    return c


def upload(c, lines=INVOICE, name="acme.pdf"):
    return c.post("/web/api/invoices", files={"file": (name, pdf_bytes(lines), "application/pdf")})


# ----------------------------------------------------------------- accounts

def test_signup_verify_and_free_plan(env):
    c = register(env)
    me = c.get("/web/api/me").json()
    assert me["user"]["email"] == "owner@acme.test" and me["user"]["email_verified"] is True
    assert me["account"]["plan"]["id"] == "free"
    assert me["usage"]["monthly_limit"] == 200 and me["usage"]["used"] == 0 and me["usage"]["resets_at"]
    assert [p["id"] for p in me["plans"]] == ["free", "starter", "professional", "business"]
    assert [p["price_usd_month"] for p in me["plans"]] == [0, 19, 49, 149]


def test_session_cookie_is_httponly_and_lax(env):
    c = TestClient(app)
    c.post("/web/api/signup", json={"email": "a@b.test", "password": PASSWORD})
    r = c.post("/web/api/verify", json={"token": token_from(env.mails, "verify", "a@b.test")})
    cookie = r.headers["set-cookie"].lower()
    assert "rv_session=" in cookie and "httponly" in cookie and "samesite=lax" in cookie


def test_unverified_cannot_sign_in_and_duplicate_signup_is_silent(env):
    c = env.client
    c.post("/web/api/signup", json={"email": "x@y.test", "password": PASSWORD})
    r = c.post("/web/api/signup", json={"email": "x@y.test", "password": "another long password"})
    assert r.status_code == 200 and r.json()["status"] == "check_email"   # no account enumeration
    r = c.post("/web/api/login", json={"email": "x@y.test", "password": PASSWORD})
    assert r.status_code == 403 and r.json()["error"]["code"] == "email_unverified"
    with _connect() as conn:
        assert conn.execute("SELECT COUNT(*) n FROM users").fetchone()["n"] == 1


def test_weak_password_rejected(env):
    r = env.client.post("/web/api/signup", json={"email": "w@w.test", "password": "short"})
    assert r.status_code == 422 and r.json()["error"]["code"] == "weak_password"


def test_wrong_password_lockout(env):
    register(env, "lock@me.test")
    c = TestClient(app)
    for _ in range(9):
        assert c.post("/web/api/login", json={"email": "lock@me.test", "password": "wrong password 1"}).status_code == 401
    r = c.post("/web/api/login", json={"email": "lock@me.test", "password": "wrong password 1"})
    assert r.status_code == 423
    assert c.post("/web/api/login", json={"email": "lock@me.test", "password": PASSWORD}).status_code == 423


def test_password_reset_flow_signs_out_old_sessions(env):
    old = register(env, "reset@me.test")
    c = TestClient(app)
    c.post("/web/api/password/forgot", json={"email": "reset@me.test"})
    token = token_from(env.mails, "reset", "reset@me.test")
    assert c.post("/web/api/password/reset", json={"token": token, "password": "brand new password 2"}).status_code == 200
    assert c.post("/web/api/password/reset", json={"token": token, "password": "brand new password 3"}).status_code == 400  # single use
    assert old.get("/web/api/me").status_code == 401                     # old session signed out
    assert c.post("/web/api/login", json={"email": "reset@me.test", "password": PASSWORD}).status_code == 401
    assert c.post("/web/api/login", json={"email": "reset@me.test", "password": "brand new password 2"}).status_code == 200


def test_csrf_header_required_for_changes(env):
    c = register(env)
    del c.headers["X-CSRF-Token"]
    r = upload(c)
    assert r.status_code == 403 and r.json()["error"]["code"] == "csrf_failed"


def test_existing_paid_api_customer_is_linked_not_duplicated(env):
    key, meta = create_api_key("paid@legacy.test", 1000)
    with _connect() as conn:
        conn.execute("UPDATE api_keys SET stripe_customer_id='cus_legacy', plan='starter' WHERE id=?", (meta["id"],))
    c = register(env, "paid@legacy.test")
    me = c.get("/web/api/me").json()
    assert me["account"]["plan"]["id"] == "starter" and me["usage"]["monthly_limit"] == 1000
    # the customer's existing API key keeps working
    r = env.client.post("/v1/invoices/extract-text", json={"text": "\n".join(INVOICE)}, headers={"Authorization": f"Bearer {key}"})
    assert r.status_code == 200
    assert c.get("/web/api/me").json()["usage"]["used"] == 1        # API usage shows in the web app


# ----------------------------------------------------------------- invoices

def test_upload_results_history_and_encryption(env):
    c = register(env)
    r = upload(c)
    assert r.status_code == 200, r.text
    doc = r.json()
    f = doc["result"]["fields"]
    assert (f["supplier_name"], f["invoice_number"], f["total"]) == ("Acme Supplies LLC", "INV-1001", "108.25")
    assert len(doc["result"]["line_items"]) == 3 and doc["status"] == "done" and doc["pages"] == 1
    assert doc["expires_at"][:10] == (datetime.now(timezone.utc) + timedelta(days=90)).date().isoformat()
    with _connect() as conn:
        row = dict(conn.execute("SELECT * FROM invoice_documents").fetchone())
    raw = " ".join(str(v) for v in row.values())
    assert "Acme" not in raw and "INV-1001" not in raw and "108.25" not in raw   # encrypted at rest
    listing = c.get("/web/api/invoices", params={"q": "acme"}).json()
    assert listing["total"] == 1 and listing["items"][0]["supplier_name"] == "Acme Supplies LLC"
    assert c.get("/web/api/invoices", params={"q": "nothing-like-this"}).json()["total"] == 0
    assert c.get("/web/api/me").json()["usage"]["used"] == 1


def test_filters_downloads_exports_and_delete(env):
    c = register(env)
    a = upload(c).json()
    b = upload(c, ["Beta Parts Inc", "Invoice No: B-7", "Date: 2026-04-01", "Total: EUR 50.00"], "beta.pdf").json()
    assert c.get("/web/api/invoices", params={"currency": "EUR"}).json()["total"] == 1
    assert c.get("/web/api/invoices", params={"date_from": "2026-03-20"}).json()["items"][0]["id"] == b["id"]
    one = c.get(f"/web/api/invoices/{a['id']}/download", params={"format": "csv"})
    assert one.status_code == 200 and "attachment" in one.headers["content-disposition"] and "Acme Supplies LLC" in one.text
    items = c.get(f"/web/api/invoices/{a['id']}/download", params={"format": "items_csv"}).text
    assert items.count("\n") == 4                                                     # header + 3 line items
    exp = c.post("/web/api/invoices/export", json={"ids": [a["id"], b["id"]], "format": "json"})
    assert exp.json()["count"] == 2
    assert c.post("/web/api/invoices/delete", json={"ids": [a["id"]]}).json()["deleted"] == 1
    assert c.get(f"/web/api/invoices/{a['id']}").status_code == 404
    assert c.post("/web/api/invoices/delete", json={"all": True}).json()["deleted"] == 1


def test_accounts_are_isolated(env):
    alice, bob = register(env, "alice@a.test"), register(env, "bob@b.test")
    doc = upload(alice).json()
    assert bob.get(f"/web/api/invoices/{doc['id']}").status_code == 404
    assert bob.get(f"/web/api/invoices/{doc['id']}/download").status_code == 404
    assert bob.post("/web/api/invoices/export", json={"ids": [doc["id"]], "format": "csv"}).status_code == 404
    assert bob.post("/web/api/invoices/delete", json={"ids": [doc["id"]]}).json()["deleted"] == 0
    assert bob.get("/web/api/invoices").json()["total"] == 0
    assert alice.get(f"/web/api/invoices/{doc['id']}").status_code == 200


def test_retention_purge_removes_expired_results(env):
    from app.invoice_store import purge_expired
    c = register(env)
    doc = upload(c).json()
    with _connect() as conn:
        conn.execute("UPDATE invoice_documents SET expires_at=?", ((datetime.now(timezone.utc) - timedelta(minutes=1)).isoformat(),))
    assert c.get("/web/api/invoices").json()["total"] == 0          # hidden as soon as it expires
    assert purge_expired()["results"] == 1
    assert c.get(f"/web/api/invoices/{doc['id']}").status_code == 404


def test_results_key_is_derived_from_the_existing_secret_when_not_set(monkeypatch):
    from app import invoice_store
    base = Fernet.generate_key().decode()
    monkeypatch.delenv("RESULTS_ENCRYPTION_KEY", raising=False)
    monkeypatch.setenv("API_KEY_ENCRYPTION_KEY", base)
    token = invoice_store._enc({"a": 1})
    assert invoice_store._dec(token) == {"a": 1}
    try:  # the API-key secret itself cannot open saved results: keys are independent
        Fernet(base.encode()).decrypt(token.encode())
        opened = True
    except Exception:
        opened = False
    assert opened is False
    monkeypatch.setenv("RESULTS_ENCRYPTION_KEY", "x" * 40)   # any strong secret works as an override
    assert invoice_store._dec(invoice_store._enc({"b": 2})) == {"b": 2}


def test_uploads_refused_without_encryption_key(env, monkeypatch):
    c = register(env)
    monkeypatch.delenv("RESULTS_ENCRYPTION_KEY")
    monkeypatch.delenv("API_KEY_ENCRYPTION_KEY", raising=False)
    r = upload(c)
    assert r.status_code == 503
    with _connect() as conn:
        assert conn.execute("SELECT COUNT(*) n FROM invoice_documents").fetchone()["n"] == 0


def test_csv_export_blocks_formula_injection(env):
    from app.invoice_store import export_csv
    out = export_csv([{"filename": "=HYPERLINK(\"x\")", "result": {"fields": {"supplier_name": "@SUM(A1)", "total": "-5.00"}}}])
    assert "'=HYPERLINK" in out and "'@SUM" in out and ",-5.00," in out


# ----------------------------------------------------------------- one subscription, combined usage

def test_combined_usage_and_free_limit_across_web_and_api(env):
    c = register(env)
    key = c.post("/web/api/developer/key").json()["api_key"]
    with _connect() as conn:
        conn.execute("UPDATE api_keys SET monthly_limit=3")
    assert upload(c).status_code == 200                                                       # web: 1
    h = {"Authorization": f"Bearer {key}"}
    assert env.client.post("/v1/invoices/extract-text", json={"text": "x invoice"}, headers=h).status_code == 200  # api: 2
    assert upload(c).status_code == 200                                                       # web: 3
    r = upload(c)
    assert r.status_code == 429 and r.json()["error"]["code"] == "quota_exceeded" and "Upgrade" in r.json()["error"]["message"]
    r = env.client.post("/v1/invoices/extract-text", json={"text": "x invoice"}, headers=h)
    assert r.status_code == 429                                                               # API can't bypass the limit
    usage = c.get("/web/api/me").json()["usage"]
    assert (usage["used"], usage["remaining"]) == (3, 0)
    assert c.get("/web/api/invoices").json()["total"] == 2                                    # refused upload not saved


def test_developer_key_create_and_disable(env):
    c = register(env)
    dev = c.get("/web/api/developer").json()
    assert dev["has_key"] is False and dev["scopes"] == ["invoices:read", "invoices:write"]
    key = c.post("/web/api/developer/key").json()["api_key"]
    assert c.get("/web/api/developer").json()["has_key"] is True
    h = {"Authorization": f"Bearer {key}"}
    assert env.client.get("/v1/usage", headers=h).status_code == 200
    c.post("/web/api/developer/key/disable")
    assert env.client.get("/v1/usage", headers=h).status_code == 401
    assert c.get("/web/api/me").status_code == 200                                            # account still works
    # revoking through the API on a web account disables only the key
    key2 = c.post("/web/api/developer/key").json()["api_key"]
    env.client.post("/v1/keys/revoke", headers={"Authorization": f"Bearer {key2}"})
    assert upload(c).status_code == 200


# ----------------------------------------------------------------- billing

class FakeStripe:
    def __init__(self):
        self.calls = []
        outer = self

        class Svc:
            def __init__(self, name):
                self.name = name

            def create(self, params=None):
                outer.calls.append((self.name, "create", params))
                if self.name == "schedules":
                    return {"id": "sub_sched_1", "phases": [{"start_date": 1764547200}]}
                return SimpleNamespace(url="https://checkout.stripe.test/s", id="cs_1")

            def retrieve(self, rid):
                outer.calls.append((self.name, "retrieve", rid))
                if self.name == "schedules":
                    return outer.schedule
                return outer.subscription

            def update(self, rid, params=None):
                outer.calls.append((self.name, "update", params))
                return {}

            def release(self, rid, params=None):
                outer.calls.append((self.name, "release", rid))
                return {}

            def list(self, params=None):
                outer.calls.append((self.name, "list", params))
                return {"data": [{"number": "INV-1", "status": "paid", "amount_paid": 1900, "currency": "usd"}]}

        self.v1 = SimpleNamespace(checkout=SimpleNamespace(sessions=Svc("checkout")), subscriptions=Svc("subscriptions"),
                                  invoices=Svc("invoices"), subscription_schedules=Svc("schedules"))
        self.subscription = {"status": "active", "items": {"data": [{"id": "si_1", "price": {"id": "price_starter"}}]},
                             "current_period_start": 1764547200, "current_period_end": 1767225600}


@pytest.fixture
def stripe_env(env, monkeypatch):
    import app.billing as billing
    fake = FakeStripe()
    monkeypatch.setattr(billing, "_configure", lambda: fake)
    for plan, price in (("STARTER", "price_starter"), ("PROFESSIONAL", "price_pro"), ("BUSINESS", "price_biz")):
        monkeypatch.setenv(f"STRIPE_PRICE_{plan}", price)
    env.fake = fake
    return env


def test_checkout_links_subscription_to_the_account_and_cancel_returns_to_free(stripe_env):
    from app.billing import _link_account_checkout
    from app.security import apply_stripe_subscription_event, get_account
    c = register(stripe_env)
    r = c.post("/web/api/billing/checkout", json={"plan": "starter"})
    assert r.status_code == 200 and r.json()["checkout_url"].startswith("https://checkout.stripe.test")
    params = [x for x in stripe_env.fake.calls if x[0] == "checkout"][-1][2]
    account_id = int(params["metadata"]["account_id"])
    assert params["client_reference_id"] == str(account_id) and params["line_items"][0]["price"] == "price_starter"
    # Stripe confirms payment -> webhook links the plan to the same account (no new customer record)
    session = {"status": "complete", "mode": "subscription", "payment_status": "paid", "subscription": "sub_1",
               "customer": "cus_1", "metadata": params["metadata"]}
    assert _link_account_checkout(session, params["metadata"]) == "email_delivered"
    acc = get_account(account_id)
    assert (acc["plan"], acc["monthly_limit"], acc["subscription_id"]) == ("starter", 1000, "sub_1")
    assert c.get("/web/api/me").json()["usage"]["monthly_limit"] == 1000
    with _connect() as conn:
        assert conn.execute("SELECT COUNT(*) n FROM api_keys").fetchone()["n"] == 1
    # cancellation -> back to Free (account keeps working)
    apply_stripe_subscription_event("evt_cancel", 9999999999, "customer.subscription.deleted", "sub_1", "canceled", None, "cus_1")
    acc = get_account(account_id)
    assert (acc["plan"], acc["monthly_limit"], acc["active"]) == ("free", 200, 1)
    assert upload(c).status_code == 200


def test_change_plan_updates_the_existing_subscription(stripe_env):
    from app.security import attach_subscription_to_account
    c = register(stripe_env)
    with _connect() as conn:
        account_id = conn.execute("SELECT account_id FROM users").fetchone()["account_id"]
    attach_subscription_to_account(account_id, "starter", "cus_1", "sub_1", 1000, None, None)
    r = c.post("/web/api/billing/change-plan", json={"plan": "professional"})
    assert r.status_code == 200 and r.json()["action"] == "updated"
    price_change = [x for x in stripe_env.fake.calls if x[1] == "update" and "items" in (x[2] or {})][-1][2]
    # Owner decision 2026-12-01: an upgrade charges the difference now, and only applies once paid.
    assert price_change["items"] == [{"id": "si_1", "price": "price_pro"}]
    assert price_change["proration_behavior"] == "always_invoice" and price_change["payment_behavior"] == "pending_if_incomplete"
    assert "charged" in r.json()["message"]
    assert c.post("/web/api/billing/change-plan", json={"plan": "free"}).json()["action"] == "portal"
    assert c.post("/web/api/billing/checkout", json={"plan": "business"}).status_code == 409   # already subscribed
    hist = c.get("/web/api/billing/history").json()["invoices"]
    assert hist[0]["number"] == "INV-1" and hist[0]["currency"] == "USD"


def test_account_deletion_removes_everything(env):
    c = register(env, "gone@away.test")
    upload(c)
    r = c.post("/web/api/account/delete", json={"password": PASSWORD, "confirm": "DELETE"})
    assert r.status_code == 200 and r.json()["status"] == "deleted"
    with _connect() as conn:
        for table in ("users", "invoice_documents", "sessions", "api_keys"):
            assert conn.execute(f"SELECT COUNT(*) n FROM {table}").fetchone()["n"] == 0, table
    assert TestClient(app).post("/web/api/login", json={"email": "gone@away.test", "password": PASSWORD}).status_code == 401


def test_pages_load_and_security_headers(env):
    for path in ("/signup", "/login", "/verify", "/forgot-password", "/reset-password", "/app"):
        r = env.client.get(path, headers={"Accept": "text/html"})
        assert r.status_code == 200, path
        assert "default-src 'self'" in r.headers["content-security-policy"], path
        assert r.headers.get("cache-control") == "no-store", path
    assert 'href="/signup"' in env.client.get("/", headers={"Accept": "text/html"}).text
    pricing = env.client.get("/pricing").text
    assert "Free" in pricing and 'href="/signup?plan=business"' in pricing and "$149" in pricing


def test_web_routes_are_not_in_the_public_api_reference(env):
    paths = env.client.get("/openapi.json").json()["paths"]
    assert not any(p.startswith("/web/") for p in paths)


def test_independent_review_extraction_probes_now_answer_or_warn():
    """Section 3 probes of the 29 Nov independent review: right value, or an explicit flag."""
    from app.extraction import extract_invoice_fields as e
    r = e("Acme Supplies LLC\nInvoice No: A-1\nWidget 2 Total 20.00\nWidget 3 Total 30.00\nTotal Due: 50.00")
    assert r["fields"]["total"] == "50.00"
    r = e("Acme Supplies LLC\nInvoice No: A-2\nSubtotal\nTax\nTotal\n100.00\n8.00\n108.00")
    assert r["fields"]["total"] is None and "total" in r["fields_needing_review"]
    assert e("Acme LLC\nInvoice No: A-3\nTotal 108 00")["fields"]["total"] == "108.00"
    r = e("Acme LLC\nInvoice No: A-4\nTotal: 100 200 units")
    assert "total" in r["fields_needing_review"] and any("spaces inside" in w for w in r["warnings"])
    assert e("Acme LLC\nInvoice No: A-5\nTotal: EUR 1.250")["fields"]["total"] == "1250.00"
    assert e("Acme LLC\nInvoice No: A-6\nDue Date: 2026-04-30\nInvoice Date: 2026-03-31\nTotal: USD 1.00")["fields"]["invoice_date"] == "2026-03-31"
    assert e("Bill To: Harborview Bistro\nAcme Supplies LLC\nInvoice No: A-7\nTotal: 1.00")["fields"]["supplier_name"] == "Acme Supplies LLC"
    assert e("123 Main Street\nAcme Supplies LLC\nInvoice No: A-8\nTotal: 1.00")["fields"]["supplier_name"] == "Acme Supplies LLC"
    r = e("Distribuidora del Caribe S.A.\nFactura No: F-889\nFecha: 12/03/2026\nIVA: 62.50\nTotal: 562.50")
    assert (r["fields"]["invoice_number"], r["fields"]["invoice_date"], r["fields"]["tax"]) == ("F-889", "2026-03-12", "62.50")
    assert "invoice_date" in r["fields_needing_review"]
    r = e("Acme LLC\nInvoice No: A-9\nDate: 03/04/2026\nTotal: USD 1.00")
    assert "invoice_date" in r["fields_needing_review"]
    r = e("Acme Supplies LLC\nCredit Note No: CN-12\nDate: 2026-03-15\nTotal: -50.00")
    assert r["fields"]["invoice_number"] == "CN-12" and r["extraction_metadata"]["document_type"] == "credit_note"


def test_database_uses_wal_and_old_usage_rows_are_purged(env):
    from app.invoice_store import purge_expired
    with _connect() as conn:
        assert conn.execute("PRAGMA journal_mode").fetchone()[0].lower() == "wal"
        key, meta = create_api_key("old", 10)
        conn.execute("INSERT INTO api_usage(api_key_id,used_at,product_id) VALUES (?,?, 'invoices')",
                     (meta["id"], (datetime.now(timezone.utc) - timedelta(days=500)).isoformat()))
    purge_expired()
    with _connect() as conn:
        assert conn.execute("SELECT COUNT(*) n FROM api_usage").fetchone()["n"] == 0



def test_downgrade_waits_for_the_end_of_the_paid_month(stripe_env):
    from app.security import attach_subscription_to_account, get_account
    c = register(stripe_env)
    with _connect() as conn:
        account_id = conn.execute("SELECT account_id FROM users").fetchone()["account_id"]
    attach_subscription_to_account(account_id, "professional", "cus_1", "sub_1", 5000, None, None)
    stripe_env.fake.subscription = {"status": "active", "items": {"data": [{"id": "si_1", "price": {"id": "price_pro"},
                                    "current_period_end": 1767225600}]}, "current_period_start": 1764547200}
    r = c.post("/web/api/billing/change-plan", json={"plan": "starter"})
    assert r.status_code == 200 and r.json()["action"] == "scheduled" and "no refund" in r.json()["message"]
    calls = stripe_env.fake.calls
    assert not [x for x in calls if x[0] == "subscriptions" and x[1] == "update"]       # price not changed now
    phases = [x for x in calls if x[0] == "schedules" and x[1] == "update"][-1][2]["phases"]
    assert phases[0]["items"][0]["price"] == "price_pro" and phases[0]["end_date"] == 1767225600
    assert phases[1]["items"][0]["price"] == "price_starter" and phases[1]["proration_behavior"] == "none"
    assert get_account(account_id)["monthly_limit"] == 5000                                # allowance kept until then


def test_upgrading_replaces_a_pending_downgrade(stripe_env):
    from app.security import attach_subscription_to_account
    c = register(stripe_env)
    with _connect() as conn:
        account_id = conn.execute("SELECT account_id FROM users").fetchone()["account_id"]
    attach_subscription_to_account(account_id, "starter", "cus_1", "sub_1", 1000, None, None)
    stripe_env.fake.subscription = dict(stripe_env.fake.subscription, schedule="sub_sched_9")
    assert c.post("/web/api/billing/change-plan", json={"plan": "business"}).json()["action"] == "updated"
    assert ("schedules", "release", "sub_sched_9") in stripe_env.fake.calls


def test_repeated_plan_change_is_not_sent_to_stripe_twice(stripe_env):
    """Staging, 1 Dec 2026: an upgrade request arrived twice 0.6 s apart (double-click)."""
    from app.security import attach_subscription_to_account
    c = register(stripe_env)
    with _connect() as conn:
        account_id = conn.execute("SELECT account_id FROM users").fetchone()["account_id"]
    attach_subscription_to_account(account_id, "professional", "cus_1", "sub_1", 5000, None, None)
    # Stripe already moved to Business; our record still says Professional until the webhook lands.
    stripe_env.fake.subscription = {"status": "active", "items": {"data": [{"id": "si_1", "price": {"id": "price_biz"}}]}}
    r = c.post("/web/api/billing/change-plan", json={"plan": "business"})
    assert r.status_code == 200 and "already" in r.json()["message"]
    assert not [x for x in stripe_env.fake.calls if x[1] in ("update",) and x[0] == "subscriptions"]



def test_billing_page_shows_a_scheduled_downgrade_and_it_can_be_cancelled(stripe_env):
    """Staging, 1 Dec 2026: after 'Switch' to Starter the page showed nothing, so the owner clicked twice."""
    from app.security import attach_subscription_to_account
    c = register(stripe_env)
    with _connect() as conn:
        account_id = conn.execute("SELECT account_id FROM users").fetchone()["account_id"]
    attach_subscription_to_account(account_id, "business", "cus_1", "sub_1", 20000, None, None)
    stripe_env.fake.subscription = {"status": "active", "schedule": "sub_sched_1",
                                    "items": {"data": [{"id": "si_1", "price": {"id": "price_biz"}}]}}
    stripe_env.fake.schedule = {"phases": [{"start_date": 1700000000, "items": [{"price": "price_biz"}]},
                                           {"start_date": 4102444800, "items": [{"price": "price_starter"}]}]}
    sc = c.get("/web/api/billing/history").json()["scheduled_change"]
    assert sc == {"plan": "starter", "plan_name": "Starter", "effective_at": "2100-01-01"}
    r = c.post("/web/api/billing/keep-plan")
    assert r.status_code == 200 and r.json()["action"] == "kept"
    assert ("schedules", "release", "sub_sched_1") in stripe_env.fake.calls


def test_billing_page_shows_a_pending_cancellation_and_it_can_be_undone(stripe_env):
    from app.security import attach_subscription_to_account
    c = register(stripe_env)
    with _connect() as conn:
        account_id = conn.execute("SELECT account_id FROM users").fetchone()["account_id"]
    attach_subscription_to_account(account_id, "business", "cus_1", "sub_1", 20000, None, None)
    stripe_env.fake.subscription = {"status": "active", "cancel_at_period_end": True,
                                    "items": {"data": [{"id": "si_1", "price": {"id": "price_biz"}, "current_period_end": 4102444800}]}}
    sc = c.get("/web/api/billing/history").json()["scheduled_change"]
    assert sc["plan"] == "free" and sc["kind"] == "cancel" and sc["effective_at"] == "2100-01-01"
    assert c.post("/web/api/billing/keep-plan").json()["action"] == "kept"
    assert ("subscriptions", "update", {"cancel_at_period_end": False}) in stripe_env.fake.calls


# ----------------------------------------------------------------- "Check" on a line (owner request 2026-12-11:
# "i can click on the check so that it turns green and doesnt look like it needs to be checked")

def _flagged_line_doc(c):
    lines = ["Acme Supplies LLC", "Invoice No: INV-1001", "Date: 2026-03-15", "Qty Description Unit Price Amount",
             "2 Olive oil 41.25 99.00", "1 Dish soap 1.00 1.00", "Subtotal: 100.00", "Sales Tax: 8.25", "Total Due: USD 108.25"]
    d = upload(c, lines=lines).json()
    items = d["result"]["line_items"]
    assert items[0]["fields_needing_review"]                      # 2 x 41.25 is not 99.00: flagged
    return d


def test_a_flagged_line_can_be_marked_as_checked_and_undone(env):
    c = register(env)
    d = _flagged_line_doc(c)
    before = c.get("/web/api/invoices").json()["items"][0]["needs_review"]
    r = c.post(f"/web/api/invoices/{d['id']}/edit", json={"line_items": [{"line_no": 1, "checked": True}]})
    assert r.status_code == 200, r.text
    line = r.json()["result"]["line_items"][0]
    assert line["fields_needing_review"] == [] and line["checked"]["fields"] and line["checked"]["checked_at"]
    assert line["line_total"] == d["result"]["line_items"][0]["line_total"]          # values unchanged
    after = c.get("/web/api/invoices").json()["items"][0]["needs_review"]
    if not any(i["fields_needing_review"] for i in r.json()["result"]["line_items"]):
        assert "line_items" not in after
    # Undo: it needs checking again, as before.
    r = c.post(f"/web/api/invoices/{d['id']}/edit", json={"line_items": [{"line_no": 1, "checked": False}]})
    line = r.json()["result"]["line_items"][0]
    assert line["fields_needing_review"] == d["result"]["line_items"][0]["fields_needing_review"] and "checked" not in line
    assert c.get("/web/api/invoices").json()["items"][0]["needs_review"] == before
    # Another account cannot mark it.
    other = register(env, "other@corp.test")
    assert other.post(f"/web/api/invoices/{d['id']}/edit", json={"line_items": [{"line_no": 1, "checked": True}]}).status_code == 404


def test_the_check_badge_is_a_button_on_the_invoice_page():
    from pathlib import Path
    html = (Path(__file__).resolve().parents[1] / "app" / "static" / "app.html").read_text()
    assert "function lineCheck(d, it)" in html and '"✓ Checked"' in html and "checked: !!flagged" in html


def test_checking_things_on_an_invoice_does_not_jump_to_the_top():
    # Owner report 2026-12-12: "after clicking check on items that needs to be check it scrolls to the
    # top of the page and i have to scroll down". The Check buttons re-drew the page with route(), which
    # always scrolled to the top. They now use refreshHere(), which keeps the current scroll position.
    import re
    from pathlib import Path
    html = (Path(__file__).resolve().parents[1] / "app" / "static" / "app.html").read_text()
    assert "async function refreshHere() { const y = window.scrollY; KEEP_SCROLL = true; await route(); window.scrollTo(0, y); }" in html
    for name in ("function lineCheck(d, it)", "const markField = (k, on)", "const save = async (value, allLines)"):
        start = html.index(name)
        body = html[start:start + 1500]
        call = re.search(r"\b(refreshHere|route)\(\)", body)
        assert call and call.group(1) == "refreshHere", name
    # Moving to another page still starts at the top.
    assert "if (!KEEP_SCROLL) window.scrollTo(0, 0);" in html

def test_the_logo_keeps_a_signed_in_person_in_the_dashboard(env):
    # Owner report 2026-12-12: "When i click on the ramvora logo on the site it signs me out". The
    # logo led to the public homepage, which only offered "Sign in". The session was never ended.
    from pathlib import Path
    html = (Path(__file__).resolve().parents[1] / "app" / "static" / "app.html").read_text()
    assert '<a class="brand" href="#overview"' in html
    c = register(env)
    home = c.get("/", headers={"accept": "text/html"}).text
    assert 'id="nav-signin"' in home and 'fetch("/web/api/me"' in home and "Open my dashboard" in home
    assert c.get("/web/api/me").status_code == 200        # visiting the homepage does not sign anyone out


def test_a_flagged_field_can_be_marked_as_checked_and_undone(env):
    # Owner request 2026-12-12: flagged names and invoice numbers had "no way to say it was checked and
    # it is correct for it to turn green".
    c = register(env)
    d = upload(c, lines=[l for l in INVOICE if not l.startswith("Invoice No")]).json()
    flagged = d["result"]["fields_needing_review"]
    name = next(k for k in flagged if k != "line_items")
    r = c.post(f"/web/api/invoices/{d['id']}/edit", json={"checked": [name]})
    assert r.status_code == 200, r.text
    res = r.json()["result"]
    assert name not in res["fields_needing_review"] and res["checked_fields"][name]["checked_at"]
    assert res["fields"] == d["result"]["fields"]                                   # values unchanged
    assert name not in c.get("/web/api/invoices").json()["items"][0]["needs_review"]
    # A value that was not flagged is not marked. (Line items: a flagged line is marked on its own row;
    # the list as a whole can be marked when no single line is flagged, see tests/test_review_workflow.py.)
    r = c.post(f"/web/api/invoices/{d['id']}/edit", json={"checked": ["total"]})
    assert "total" not in (r.json()["result"].get("checked_fields") or {})
    r = c.post(f"/web/api/invoices/{d['id']}/edit", json={"checked": ["line_items"]})
    assert r.status_code == 200 and "line_items" not in (r.json()["result"].get("checked_fields") or {})
    # Undo: it needs checking again.
    res = c.post(f"/web/api/invoices/{d['id']}/edit", json={"unchecked": [name]}).json()["result"]
    assert name in res["fields_needing_review"] and "checked_fields" not in res
    other = register(env, "other@corp.test")
    assert other.post(f"/web/api/invoices/{d['id']}/edit", json={"checked": [name]}).status_code == 404


def test_the_invoice_page_offers_mark_as_checked():
    from pathlib import Path
    html = (Path(__file__).resolve().parents[1] / "app" / "static" / "app.html").read_text()
    assert '"Mark as checked")' in html and "json: on ? {checked: [k]} : {unchecked: [k]}" in html


def test_the_tax_category_check_confirms_the_suggestion():
    from pathlib import Path
    html = (Path(__file__).resolve().parents[1] / "app" / "static" / "app.html").read_text()
    assert 'onclick: () => save(tc.category, false)' in html and '"Confirm this tax category"' in html
    assert 'tc.status === "customer_set" ? "ok"' in html
