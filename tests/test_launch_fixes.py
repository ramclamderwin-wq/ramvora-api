"""Fix note before the first outside testers (2026-12-13).

1. The Free plan is 200 pages a month, and the website shows the plan's real number.
2. Docs and examples use https://ramvora.io, not the staging onrender.com address.
3. The home page is HTML unless JSON is clearly asked for, and every page carries link-preview tags.
"""
from __future__ import annotations

import io
from pathlib import Path

import pytest
from fastapi.testclient import TestClient
from PIL import Image

from app.main import app

ROOT = Path(__file__).resolve().parents[1]


@pytest.fixture
def client(tmp_path, monkeypatch):
    monkeypatch.setenv("DATABASE_PATH", str(tmp_path / "l.db"))
    monkeypatch.delenv("PLAN_FREE_MONTHLY_LIMIT", raising=False)
    monkeypatch.delenv("APP_BASE_URL", raising=False)
    with TestClient(app) as c:
        yield c


def test_the_free_plan_is_200_pages_everywhere(client):
    from app.products import get_product
    product = get_product("invoices")
    assert product.free_plan.quota == 200 and product.free_quota_per_month == 200
    for path in ("/", "/signup"):
        text = client.get(path).text
        assert "200" in text and "Free to start: 20 " not in text, path


def test_the_website_follows_the_plan_setting_on_render(client, monkeypatch):
    monkeypatch.setenv("PLAN_FREE_MONTHLY_LIMIT", "350")
    assert "Free to start: 350 pages a month" in client.get("/").text
    assert "Free to start: 350 invoice pages a month" in client.get("/signup").text


def test_docs_and_examples_use_the_public_address():
    for path in ("app/content/docs/platform.md", "app/content/docs/invoices.md", "app/products/products.yaml"):
        text = (ROOT / path).read_text()
        assert "onrender.com" not in text, path
    assert "https://ramvora.io" in (ROOT / "app/content/docs/platform.md").read_text()


@pytest.mark.parametrize("accept", [None, "*/*", "text/html,application/xhtml+xml,*/*;q=0.8"])
def test_the_home_page_is_html_unless_json_is_asked_for(client, accept):
    headers = {"accept": accept} if accept is not None else {}
    r = client.get("/", headers=headers)
    assert r.status_code == 200 and r.headers["content-type"].startswith("text/html")


def test_scripts_that_ask_for_json_still_get_it(client):
    for r in (client.get("/", headers={"accept": "application/json"}), client.get("/?format=json")):
        assert r.headers["content-type"].startswith("application/json") and r.json()["health"] == "/health"
    assert client.get("/health").json()["status"] == "ok"


def test_pages_carry_link_preview_tags(client, monkeypatch):
    html = client.get("/").text
    for tag in ('property="og:title"', 'property="og:description"', 'property="og:type" content="website"',
                'property="og:image" content="https://ramvora.io/og-image.png"',
                'name="twitter:card" content="summary_large_image"'):
        assert tag in html, tag
    monkeypatch.setenv("APP_BASE_URL", "https://example.test/")
    assert 'content="https://example.test/og-image.png"' in client.get("/pricing").text


def test_the_preview_image_is_a_1200_by_630_png(client):
    r = client.get("/og-image.png")
    assert r.status_code == 200 and r.headers["content-type"] == "image/png"
    assert Image.open(io.BytesIO(r.content)).size == (1200, 630)


# Nice to have from the same note.

def test_a_sample_invoice_can_be_tried_from_the_upload_page(client):
    r = client.get("/sample-invoice.pdf")
    assert r.status_code == 200 and r.headers["content-type"] == "application/pdf" and r.content.startswith(b"%PDF")
    assert r.content == (ROOT / "demo/invoices/demo-001-en-standard.pdf").read_bytes()   # the made-up demo invoice
    html = (ROOT / "app/static/app.html").read_text()
    assert '"Try a sample invoice"' in html and 'fetch("/sample-invoice.pdf"' in html


def test_the_app_header_has_a_send_feedback_link():
    html = (ROOT / "app/static/app.html").read_text()
    assert 'id="feedback" href="mailto:support@ramvora.io?subject=RAMVORA%20feedback">Send feedback</a>' in html


def test_the_home_page_names_quickbooks_only_when_that_export_is_on(client, monkeypatch):
    monkeypatch.delenv("QUICKBOOKS_EXPORT", raising=False)
    monkeypatch.delenv("APPFOLIO_EXPORT", raising=False)
    assert "QuickBooks" not in client.get("/").text
    monkeypatch.setenv("QUICKBOOKS_EXPORT", "on")
    assert "Export to QuickBooks and AppFolio (beta) or CSV." in client.get("/").text


def test_the_supplier_tick_box_keeps_the_customers_choice_and_feedback_shows_once(client):
    """Chrome check 2026-12-14: an unticked "Use for future invoices" came back ticked after saving, and
    "Send feedback" showed twice on a wide screen (top bar and side menu)."""
    html = client.get("/app").text
    assert "checked: REMEMBER_SUPPLIER[key] ?? true" in html and "REMEMBER_SUPPLIER[key] = remember.checked" in html
    assert ".side .foot a.feedback{display:none}" in html
    assert "@media(max-width:560px){#feedback{display:none}.side .foot a.feedback{display:inline}}" in html


# ---- readiness review 2026-12-14 -------------------------------------------------------------

def test_a_public_sample_shows_the_invoice_and_what_was_really_read(client):
    page = client.get("/sample")
    assert page.status_code == 200
    html = page.text
    assert "DBT-2026-0412" in html and "Demo Bright Tools" in html and "Cordless drill 18V" in html
    assert "3,067.00" in html or "3067.00" in html
    assert 'src="/sample-invoice.png"' in html and client.get("/sample-invoice.png").headers["content-type"] == "image/png"
    assert 'href="/sample"' in client.get("/", headers={"accept": "text/html"}).text
    assert 'href="/sample"' in client.get("/products/invoices").text


def test_a_paid_plan_button_shows_the_plan_at_signup(client):
    html = client.get("/signup", params={"plan": "starter"}).text
    assert "You chose Starter: $19/month" in html and "Stripe checkout" in html
    plain = client.get("/signup").text
    assert "You chose" not in plain and "No card needed" in plain
    assert "You chose" not in client.get("/signup", params={"plan": "<script>"}).text


def test_coming_soon_docs_are_marked_as_a_preview(client):
    assert "Preview: not available yet" in client.get("/docs/price-watch").text
    assert "Preview: not available yet" not in client.get("/docs/invoices").text


def test_one_clear_sign_in_path(client):
    home = client.get("/", headers={"accept": "text/html"}).text
    assert "API key dashboard</a>" not in home and '<a href="/login">Sign in</a>' in home
    old = client.get("/dashboard")
    assert old.status_code == 200 and "sign in to your RAMVORA account" in old.text   # old keys still work there
    docs = client.get("/docs").text
    assert "Get an API key" in docs and "Developer API" in docs


def test_legal_pages_are_no_longer_placeholders(client):
    # The 2026-12-14 readiness review replaced the "being finalized" stubs with real pages.
    for name in ("terms", "privacy"):
        text = client.get(f"/legal/{name}").text
        assert "being finalized" not in text and "finalised" not in text
