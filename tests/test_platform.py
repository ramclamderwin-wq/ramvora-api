"""Multi-product platform: the section 6 checklist, as automated tests.

The registry (app/products/products.yaml) is the only thing that changes between
these scenarios. Status switches use PRODUCT_STATUS_OVERRIDES, which the registry
reads on every request (the same mechanism staging can use).
"""
from __future__ import annotations

import io
import sqlite3
from types import SimpleNamespace

import pytest
from fastapi.testclient import TestClient

import app.products as registry
from app.main import app
from app.security import (
    create_api_key, customer_products, init_db, key_scopes, key_usage, reserve_usage, set_entitlement,
)

HTML = {"Accept": "text/html"}


@pytest.fixture
def client(tmp_path, monkeypatch):
    monkeypatch.setenv("DATABASE_PATH", str(tmp_path / "platform.db"))
    monkeypatch.delenv("PRODUCT_STATUS_OVERRIDES", raising=False)
    with TestClient(app) as c:
        yield c


def auth(key):
    return {"Authorization": f"Bearer {key}"}


def legacy_key(limit=100):
    key, _ = create_api_key("existing@customer.com", limit)  # no scopes: like every key made before today
    return key


INVOICE_TEXT = {"text": "Acme Supplies LLC\nInvoice No: INV-1001\nDate: 2026-03-15\nSubtotal: $100.00\nSales Tax: $8.25\nTotal Due: USD 108.25"}


# ----------------------------------------------------------------- 1. coming soon appears correctly

def test_coming_soon_product_is_listed_with_waitlist_but_not_purchasable(client):
    home = client.get("/", headers=HTML).text
    assert "RAMVORA Price Watch" in home and "Coming soon" in home          # home grid
    assert 'href="/products/price-watch"' in home                          # Products menu (every page)
    page = client.get("/products/price-watch").text
    assert 'data-waitlist="price-watch"' in page and 'data-checkout="price-watch"' not in page
    pricing = client.get("/pricing").text
    assert 'href="/signup?plan=starter"' in pricing                        # live product purchasable (via an account)
    assert 'data-checkout="price-watch"' not in pricing                    # coming soon: not purchasable
    assert "not yet available to buy" in pricing.lower()
    catalog = {p["id"]: p for p in client.get("/v1/products").json()["products"]}
    assert catalog["price-watch"]["status"] == "coming_soon" and catalog["price-watch"]["purchasable"] is False


def test_waitlist_accepts_coming_soon_only(client):
    r = client.post("/v1/waitlist", json={"product": "price-watch", "email": "chef@bistro.com"})
    assert r.status_code == 200 and r.json()["status"] == "added"
    assert client.post("/v1/waitlist", json={"product": "price-watch", "email": "CHEF@bistro.com"}).json()["status"] == "already_on_list"
    r = client.post("/v1/waitlist", json={"product": "invoices", "email": "a@b.com"})
    assert r.status_code == 404 and r.json()["error"]["code"] == "not_found"


# ----------------------------------------------------------------- 2. registry-only status switches

def test_hidden_removes_the_product_everywhere(client, monkeypatch):
    monkeypatch.setenv("PRODUCT_STATUS_OVERRIDES", "price-watch=hidden")
    for path in ("/", "/pricing", "/docs", "/products/invoices", "/docs/invoices"):
        assert "Price Watch" not in client.get(path, headers=HTML).text, path
    assert client.get("/products/price-watch").status_code == 404
    assert client.get("/docs/price-watch").status_code == 404
    assert "price-watch" not in [p["id"] for p in client.get("/v1/products").json()["products"]]
    key = legacy_key()
    r = client.get("/v1/price-watch/alerts", headers=auth(key))
    assert r.status_code == 404 and r.json()["error"]["product"] == "price-watch"
    assert client.post("/v1/waitlist", json={"product": "price-watch", "email": "a@b.com"}).status_code == 404


def test_beta_shows_the_product_in_the_dashboard(client, monkeypatch):
    key = legacy_key()
    before = client.get("/v1/account", headers=auth(key)).json()
    assert "price-watch" not in [p["id"] for p in before["other_products"] + before["available_products"]]
    monkeypatch.setenv("PRODUCT_STATUS_OVERRIDES", "price-watch=beta")
    after = client.get("/v1/account", headers=auth(key)).json()
    assert "price-watch" in [p["id"] for p in after["other_products"]]
    assert "Beta" in client.get("/", headers=HTML).text


# ----------------------------------------------------------------- 3. nothing existing breaks

@pytest.mark.parametrize("path", ["/v1/extract-text", "/v1/invoices/extract-text"])
def test_existing_key_works_on_old_and_new_paths(client, path):
    key = legacy_key()
    r = client.post(path, json=INVOICE_TEXT, headers=auth(key))
    assert r.status_code == 200
    assert r.json()["fields"]["total"] == "108.25"


def test_old_and_new_commercial_invoice_paths_match(client):
    key = legacy_key()
    text = {"text": "Seller: Acme LLC\nQty Description Unit Price Amount\n2 Widget 5.00 10.00\nTotal: USD 10.00"}
    old = client.post("/v1/commercial-invoice/extract-text", json=text, headers=auth(key)).json()
    new = client.post("/v1/invoices/commercial-invoice/extract-text", json=text, headers=auth(key)).json()
    assert old["line_items"] == new["line_items"] and old["line_items"]


def test_existing_usage_endpoint_is_unchanged(client):
    key = legacy_key(10)
    client.post("/v1/extract-text", json=INVOICE_TEXT, headers=auth(key))
    assert client.get("/v1/usage", headers=auth(key)).json() == {"used": 1, "monthly_limit": 10, "remaining": 9, "unit": "pages"}


def test_errors_keep_detail_and_add_shared_error_object(client):
    r = client.post("/v1/extract-text", json=INVOICE_TEXT)
    body = r.json()
    assert r.status_code == 401
    assert body["detail"] == "A valid Bearer API key is required."                 # old clients
    assert body["error"] == {"code": "unauthorized", "message": body["detail"], "product": "invoices"}
    r = client.post("/v1/invoices/extract-text", json={}, headers=auth(legacy_key()))
    assert r.status_code == 422 and r.json()["error"]["code"] == "invalid_request"
    assert isinstance(r.json()["detail"], list)                                     # FastAPI's field list kept


def test_new_upload_path_gets_the_upload_size_limit(client):
    from reportlab.pdfgen import canvas
    buf = io.BytesIO()
    pdf = canvas.Canvas(buf)
    for i, line in enumerate(INVOICE_TEXT["text"].splitlines()):
        pdf.drawString(50, 750 - 20 * i, line)
    pdf.drawString(50, 400, "x" * 10)
    pdf.save()
    data = buf.getvalue() + b"%" + b"0" * (1_200_000)  # > 1 MB JSON limit, < 15 MB upload limit
    r = client.post("/v1/invoices/extract-file", headers=auth(legacy_key()),
                    files={"file": ("big.pdf", data, "application/pdf")})
    assert r.status_code == 200, r.text
    assert r.json()["fields"]["total"] == "108.25"


def test_root_still_returns_json_for_scripts_and_html_for_browsers(client):
    assert client.get("/", headers={"accept": "application/json"}).json()["health"] == "/health"
    assert client.get("/", headers=HTML).headers["content-type"].startswith("text/html")


def test_v2_database_upgrades_in_place(tmp_path, monkeypatch):
    """A database from before the platform keeps every key and usage row."""
    db = tmp_path / "old.db"
    monkeypatch.setenv("DATABASE_PATH", str(db))
    conn = sqlite3.connect(db)
    conn.executescript("""
        CREATE TABLE api_keys (id INTEGER PRIMARY KEY AUTOINCREMENT, label TEXT NOT NULL,
          key_hash TEXT NOT NULL UNIQUE, monthly_limit INTEGER NOT NULL, active INTEGER NOT NULL DEFAULT 1,
          created_at TEXT NOT NULL);
        CREATE TABLE api_usage (id INTEGER PRIMARY KEY AUTOINCREMENT, api_key_id INTEGER NOT NULL, used_at TEXT NOT NULL);
        CREATE TABLE api_request_events (id INTEGER PRIMARY KEY AUTOINCREMENT, api_key_id INTEGER NOT NULL, created_at TEXT NOT NULL);
    """)
    from app.security import hash_key
    from datetime import datetime, timezone
    now = datetime.now(timezone.utc).isoformat()
    conn.execute("INSERT INTO api_keys(label,key_hash,monthly_limit,created_at) VALUES ('old',?,50,?)",
                 (hash_key("iia_live_oldkey"), now))
    conn.execute("INSERT INTO api_usage(api_key_id,used_at) VALUES (1,?)", (now,))
    conn.commit(); conn.close()
    init_db()
    assert key_usage(1, 50) == {"used": 1, "monthly_limit": 50, "remaining": 49, "unit": "pages"}
    with TestClient(app) as c:
        account = c.get("/v1/account", headers=auth("iia_live_oldkey")).json()
    assert account["scopes"] == ["invoices:read", "invoices:write"]
    assert account["products"][0]["usage"]["used"] == 1


# ----------------------------------------------------------------- 4. scopes

def test_invoices_only_key_is_refused_by_price_watch_with_clear_403(client):
    key, _ = create_api_key("integration", 100, scopes=["invoices:read", "invoices:write"])
    r = client.get("/v1/price-watch/alerts", headers=auth(key))
    assert r.status_code == 403
    err = r.json()["error"]
    assert err["code"] == "insufficient_scope" and err["product"] == "price-watch"
    assert "price-watch:read" in err["message"]
    assert client.post("/v1/invoices/extract-text", json=INVOICE_TEXT, headers=auth(key)).status_code == 200


def test_price_watch_scope_reaches_the_501_stub(client):
    key, _ = create_api_key("tester", 100, scopes=["price-watch:read"])
    r = client.get("/v1/price-watch/alerts", headers=auth(key))
    assert r.status_code == 501 and r.json()["error"]["code"] == "not_implemented"
    # ...and that key cannot use invoices
    r = client.post("/v1/invoices/extract-text", json=INVOICE_TEXT, headers=auth(key))
    assert r.status_code == 403 and r.json()["error"]["code"] == "insufficient_scope"


def test_unknown_scope_is_rejected():
    with pytest.raises(ValueError):
        create_api_key("x", 10, scopes=["payroll:write"])


def test_existing_keys_gain_a_product_scope_when_the_product_is_added(client, monkeypatch):
    key = legacy_key()
    from app.security import get_key_record
    record = get_key_record(key)
    monkeypatch.setenv("PRODUCT_STATUS_OVERRIDES", "price-watch=beta")
    assert "price-watch:read" not in key_scopes(record)
    set_entitlement(record["id"], "price-watch", "starter", 200)
    assert "price-watch:read" in key_scopes(record)


# ----------------------------------------------------------------- 5. usage per product

def test_usage_is_recorded_and_limited_per_product(client):
    key = legacy_key(5)
    client.post("/v1/invoices/extract-text", json=INVOICE_TEXT, headers=auth(key))
    client.post("/v1/extract-text", json=INVOICE_TEXT, headers=auth(key))
    import app.security as sec
    with sec._connect() as conn:
        rows = conn.execute("SELECT product_id, COUNT(*) n FROM api_usage GROUP BY product_id").fetchall()
        events = conn.execute("SELECT product_id, COUNT(*) n FROM api_request_events GROUP BY product_id").fetchall()
    assert [(r["product_id"], r["n"]) for r in rows] == [("invoices", 2)]
    assert [(r["product_id"], r["n"]) for r in events] == [("invoices", 2)]
    # Another product's usage never eats into the invoices allowance.
    from app.security import get_key_record
    record = get_key_record(key)
    reserve_usage(record["id"], 100, 60, units=10, product_id="price-watch", count_request=False)
    assert key_usage(record["id"], 5)["used"] == 2
    assert key_usage(record["id"], 100, "price-watch")["used"] == 10
    history = client.get("/v1/account", headers=auth(key)).json()["usage_history"]
    assert {(h["product_id"], h["used"]) for h in history} == {("invoices", 2), ("price-watch", 10)}


# ----------------------------------------------------------------- adding a product needs only the registry

EXTRA = """
- id: receipts
  name: RAMVORA Receipts
  tagline: Organise every receipt automatically.
  summary: Snap a receipt, get it filed.
  status: beta
  api_prefix: /v1/receipts
  docs_slug: receipts
  icon: folder
  scopes: [receipts:read, receipts:write]
  usage_unit: receipts
  plans:
    - id: solo
      name: Solo
      price_usd_month: 9
      monthly_quota: 300
      stripe_price_env: STRIPE_PRICE_RECEIPTS_SOLO
"""


@pytest.fixture
def extra_product(tmp_path, monkeypatch):
    path = tmp_path / "products.yaml"
    path.write_text(registry.REGISTRY_PATH.read_text() + EXTRA)
    monkeypatch.setattr(registry, "REGISTRY_PATH", path)
    registry._load.cache_clear()
    yield
    registry._load.cache_clear()


def test_new_registry_entry_appears_on_every_page_without_code_changes(client, extra_product):
    for path in ("/", "/pricing", "/docs", "/products/invoices"):
        assert "RAMVORA Receipts" in client.get(path, headers=HTML).text, path
    assert 'href="/signup?plan=solo"' in client.get("/products/receipts").text
    assert client.get("/docs/receipts").status_code == 200
    key = legacy_key()
    account = client.get("/v1/account", headers=auth(key)).json()
    assert [p["id"] for p in account["available_products"]] == ["receipts"]


def test_add_product_creates_a_stripe_subscription_item(client, extra_product, monkeypatch):
    import stripe
    from app.security import _connect, get_key_record
    monkeypatch.setenv("STRIPE_SECRET_KEY", "sk_test_x")
    monkeypatch.setenv("STRIPE_PRICE_RECEIPTS_SOLO", "price_receipts_solo")
    created = {}

    class Items:
        @staticmethod
        def create(**params):
            created.update(params)
            return {"id": "si_new"}
    monkeypatch.setattr(stripe, "SubscriptionItem", Items, raising=False)
    import tests.conftest as cf
    original = stripe.StripeClient

    class Client(original):
        def __init__(self, secret, **kw):
            super().__init__(secret, **kw)
            self.v1.subscription_items = cf._Service(Items)
    monkeypatch.setattr(stripe, "StripeClient", Client)

    key = legacy_key()
    with _connect() as conn:
        conn.execute("UPDATE api_keys SET subscription_id='sub_1', stripe_customer_id='cus_1'")
    r = client.post("/v1/billing/add-product", json={"product": "receipts", "plan": "solo"}, headers=auth(key))
    assert r.status_code == 200, r.text
    assert r.json()["status"] == "pending_confirmation"
    assert created["subscription"] == "sub_1" and created["price"] == "price_receipts_solo"
    # Not active until Stripe confirms through the webhook:
    assert "receipts" not in customer_products(get_key_record(key))
    # Webhook sync: the subscription now has an invoices item and a receipts item.
    from app.billing import sync_product_entitlements
    monkeypatch.setenv("STRIPE_PRICE_STARTER", "price_starter")
    sub = {"items": {"data": [{"id": "si_inv", "price": {"id": "price_starter"}},
                              {"id": "si_new", "price": {"id": "price_receipts_solo"}}]}}
    assert sync_product_entitlements("cus_1", sub, "active") == ["receipts"]
    owned = customer_products(get_key_record(key))
    assert owned["receipts"]["monthly_limit"] == 300 and owned["invoices"]["monthly_limit"] == 100
    assert "receipts:write" in key_scopes(get_key_record(key))
    # Removing the item from the subscription ends the entitlement.
    sync_product_entitlements("cus_1", {"items": {"data": [{"id": "si_inv", "price": {"id": "price_starter"}}]}}, "active")
    assert "receipts" not in customer_products(get_key_record(key))
    # Adding a product already owned, or without a subscription, is refused clearly.
    r = client.post("/v1/billing/add-product", json={"product": "invoices", "plan": "starter"}, headers=auth(key))
    assert r.status_code == 409


def test_invoices_plan_still_resolves_when_subscription_has_other_products(monkeypatch, extra_product):
    from app.billing import _subscription_plan
    monkeypatch.setenv("STRIPE_PRICE_PROFESSIONAL", "price_pro")
    monkeypatch.setenv("STRIPE_PRICE_RECEIPTS_SOLO", "price_receipts_solo")
    sub = {"items": {"data": [{"price": {"id": "price_pro"}}, {"price": {"id": "price_receipts_solo"}}]}}
    assert _subscription_plan(sub) == "professional"


def test_new_accounts_start_with_the_signup_product(client):
    r = client.post("/v1/billing/checkout", json={"plan": "starter", "email": "a@b.com", "product": "price-watch"})
    assert r.status_code == 422 and "dashboard" in r.json()["error"]["message"]


def test_openapi_is_grouped_by_product(client):
    spec = client.get("/openapi.json").json()
    tags = [t["name"] for t in spec["tags"]]
    assert tags[0] == "Account & billing" and "RAMVORA Invoices" in tags and "RAMVORA Price Watch (coming soon)" in tags
    assert spec["paths"]["/v1/invoices/extract-text"]["post"]["tags"] == ["RAMVORA Invoices"]
    assert spec["paths"]["/v1/extract-text"]["post"].get("deprecated") is True
    assert client.get("/docs/reference").status_code == 200


def test_registry_rejects_bad_entries(tmp_path, monkeypatch):
    path = tmp_path / "bad.yaml"
    path.write_text("- id: x1\n  name: X\n  tagline: t\n  status: live\n  api_prefix: /v1/x\n  scopes: [other:read]\n")
    monkeypatch.setattr(registry, "REGISTRY_PATH", path)
    registry._load.cache_clear()
    try:
        with pytest.raises(ValueError):
            registry.all_products()
    finally:
        registry._load.cache_clear()
