"""Website review 2026-12-21 (Manus AI): safe wording and page fixes.

1. One wording of how pages are counted and reset, everywhere (the review found four versions).
2. AppFolio export labelled beta on the home page and explained in the docs.
3. "How it works" on the home page; coming-soon products below the live ones.
4. A note beside the signup form saying what you get and what happens next.
5. The sitemap lists the product docs pages.
6. The sample page shows a made-up invoice that doesn't add up, read by the real reader, and
   repeats the "Start free" button.
"""
from __future__ import annotations

from pathlib import Path

import pytest
from fastapi.testclient import TestClient

from app.main import app

ROOT = Path(__file__).resolve().parents[1]


@pytest.fixture
def client(tmp_path, monkeypatch):
    monkeypatch.setenv("DATABASE_PATH", str(tmp_path / "w.db"))
    monkeypatch.setenv("BANK_STATEMENTS", "on")
    for name in ("PLAN_FREE_MONTHLY_LIMIT", "SENTRY_DSN", "RAMVORA_AI_ENABLED"):
        monkeypatch.delenv(name, raising=False)
    with TestClient(app) as c:
        yield c


def html(client, path):
    r = client.get(path, headers={"accept": "text/html"})
    assert r.status_code == 200
    return r.text


CONTRADICTIONS = ("Each product has its own allowance", "Each product has its own monthly plan",
                  "each product on your plan has its own allowance", "reset each billing period")


def test_one_allowance_wording_on_pricing_docs_and_dashboard(client):
    pricing = html(client, "/pricing")
    assert "Free accounts reset on the 1st of each month (00:00 UTC). Paid plans reset each month on your billing date." in pricing
    assert "a 12-page bank statement and 40 one-page invoices use 52 pages" in pricing
    platform = (ROOT / "app/content/docs/platform.md").read_text()
    assert "Free accounts reset on the 1st of each month (00:00 UTC); paid plans reset each month on" in platform
    dashboard = (ROOT / "app/static/dashboard.html").read_text()
    for text in (pricing, platform, dashboard, html(client, "/docs")):
        for bad in CONTRADICTIONS:
            assert bad not in text, bad


def test_appfolio_is_labelled_beta_and_documented(client, monkeypatch):
    monkeypatch.setenv("QUICKBOOKS_EXPORT", "on")
    assert "Export to QuickBooks and AppFolio (beta) or CSV." in html(client, "/")
    docs = html(client, "/docs/invoices")
    assert "AppFolio (beta)" in docs and "best guess" in docs


def test_home_shows_how_it_works_before_products_and_coming_soon_last(client):
    page = html(client, "/")
    how, products, trust = page.index("How it works"), page.index(">Products<"), page.index("Your documents stay yours")
    assert how < products < trust
    if "On the way" in page:
        assert page.index("On the way") > trust
    assert "Coming next" not in page


def test_signup_says_what_happens_next(client):
    page = html(client, "/signup")
    assert 'id="what-next"' in page and "No card needed" in page and 'href="/sample"' in page


def test_sitemap_lists_docs_pages_but_not_the_reference(client):
    xml = client.get("/sitemap.xml").text
    assert "/docs/invoices</loc>" in xml and "/docs/bank-statements</loc>" in xml
    assert "/docs/reference" not in xml


def test_sample_page_shows_an_unsure_invoice_read_by_the_real_reader(client):
    page = html(client, "/sample")
    assert 'id="unsure"' in page and "When RAMVORA is unsure" in page
    section = page[page.index('id="unsure"'):page.index('id="statement"')]
    assert "152.82" in section and "(please check)" in section
    assert "does not equal the extracted total" in section       # the reader's own warning, not typed in
    assert page.count('href="/signup">Start free</a>') >= 3


def test_terms_say_paid_plans_reset_on_the_billing_date(client):
    terms = html(client, "/legal/terms")
    assert "On the Free plan, your allowance resets at the start of each calendar month (00:00 UTC)." in terms
    assert "On a paid plan, it resets each month on your subscription&#x27;s billing date." in terms or \
           "On a paid plan, it resets each month on your subscription's billing date." in terms or \
           "On a paid plan, it resets each month on your subscription&rsquo;s billing date." in terms
    assert "Allowances reset at the start of each calendar month" not in terms
    assert "December 21, 2026" in terms
    assert "December 15, 2026" in html(client, "/legal/privacy")   # privacy did not change


def test_header_buttons_never_wrap_on_a_phone():
    # Outside review 2026-12-21: "on a phone the Start free button in the header wraps onto two lines".
    import re
    from app import site
    css = site.__dict__.get("CSS") or open(site.__file__).read()
    rule = re.search(r"\.nav a,\.nav summary\{[^}]*\}", css).group(0)
    assert "white-space:nowrap" in rule
    assert re.search(r"\.menu a\{[^}]*white-space:normal", css)       # the drop-down descriptions still wrap
