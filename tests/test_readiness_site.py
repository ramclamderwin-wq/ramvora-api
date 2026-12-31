"""Readiness review 2026-12-14 (second round).

1. Bank statements appear on the public site (home, menu, product page, pricing, docs, sample)
   while the reader is switched on, and nowhere while it is off. The statements API
   endpoint is shown and documented (tests/test_statements_api.py).
2. Real Terms and Privacy pages, with the sub-processor list built from what is switched on.
3. The public sample shows a bank statement too, read by the real reader.
7. Prices on the website, in the Terms and in checkout all come from the one plan table.
"""
from __future__ import annotations

import re

import pytest
from fastapi.testclient import TestClient

from app.main import app


@pytest.fixture
def client(tmp_path, monkeypatch):
    monkeypatch.setenv("DATABASE_PATH", str(tmp_path / "r.db"))
    monkeypatch.setenv("BANK_STATEMENTS", "on")
    for name in ("PLAN_FREE_MONTHLY_LIMIT", "PLAN_STARTER_MONTHLY_LIMIT", "PLAN_PROFESSIONAL_MONTHLY_LIMIT",
                 "PLAN_BUSINESS_MONTHLY_LIMIT", "SENTRY_DSN", "RAMVORA_AI_ENABLED"):
        monkeypatch.delenv(name, raising=False)
    with TestClient(app) as c:
        yield c


def html(client, path):
    r = client.get(path, headers={"accept": "text/html"})
    assert r.status_code == 200, path
    return r.text


# ------------------------------------------------------------------ 1. bank statements on the site

def test_home_says_invoices_and_bank_statements(client):
    home = html(client, "/")
    assert "<h1>Invoice, receipt and bank statement data extraction</h1>" in home   # SEO plan 2026-12-28
    assert 'href="/bank-statements"' in home            # menu and product grid
    assert "<title>RAMVORA | Invoice, Receipt &amp; Bank Statement Data Extraction</title>" in home


def test_every_page_menu_lists_bank_statements(client):
    for path in ("/pricing", "/docs", "/products/invoices", "/sample", "/legal/terms"):
        assert "RAMVORA Bank Statements" in html(client, path), path


def test_bank_statements_page_shows_the_api(client):
    text = html(client, "/bank-statements")
    assert "Turn bank statements into clean transaction lists." in text
    assert "POST /v1/statements/extract-file" in text and "no API endpoint" not in text
    assert "never sent to an AI service" in text
    assert "/signup?plan=starter" in text and "Same allowance" not in text


def test_pricing_and_docs_mention_statements(client):
    assert "Invoices, receipts and bank statements share one page allowance" in html(client, "/pricing")
    docs = html(client, "/docs/bank-statements")
    assert "curl -X POST https://ramvora.io/v1/statements/extract-file" in docs and "QuickBooks Desktop (IIF)" in docs
    assert "no API endpoint" not in docs
    assert 'href="/docs/bank-statements"' in html(client, "/docs/invoices")
    assert 'href="/docs/bank-statements"' in html(client, "/docs") and "no API endpoint" not in html(client, "/docs")


def test_nothing_about_statements_while_the_reader_is_off(client, monkeypatch):
    monkeypatch.setenv("BANK_STATEMENTS", "off")
    for path in ("/", "/pricing", "/products/invoices", "/sample"):
        assert "/bank-statements" not in html(client, path), path
    assert client.get("/bank-statements", headers={"accept": "text/html"}).status_code == 404
    assert client.get("/docs/bank-statements", headers={"accept": "text/html"}).status_code == 404


# ------------------------------------------------------------------ 2. Terms and Privacy

def test_terms_cover_what_the_review_asked_for(client):
    text = html(client, "/legal/terms")
    for words in ("Cancel any time", "Refunds", "Limitation of liability", "State of Wyoming", "Bank statements",
                  "There are no overage charges", "72 hours", "delete your account"):
        assert words in text, words
    article = text.split('<article class="card prose legal">', 1)[1].split("</article>", 1)[0]
    words_only = re.sub(r"<[^>]+>", "", article)
    assert "[" not in words_only and "{{" not in words_only and "DRAFT" not in words_only   # no draft placeholders left


def test_privacy_covers_statements_retention_subprocessors_and_security(client):
    text = html(client, "/legal/privacy")
    for words in ("Bank statements", "We never ask for your bank log-in",
                  "Statements are never sent to an AI provider", "deleted automatically 90 days", "Service providers (sub-processors)",
                  "Render", "Stripe", "Resend", "Cloudflare", "How long we keep information", "Security",
                  "do not use customer documents to train AI models"):
        assert words in text, words
    assert "{{" not in text and "No document is sent to an AI provider" in text
    assert "Anthropic" not in text and "Sentry" not in text     # not switched on, so not listed


def test_privacy_lists_providers_only_when_switched_on(client, monkeypatch):
    monkeypatch.setenv("SENTRY_DSN", "https://example.invalid/1")
    monkeypatch.setenv("RAMVORA_AI_ENABLED", "true")
    monkeypatch.setenv("ANTHROPIC_API_KEY", "test-not-a-key")
    text = html(client, "/legal/privacy")
    assert "| Sentry" not in text and "<td>Sentry</td>" in text
    assert "<td>Anthropic</td>" in text and "Bank statements are never sent" in text


def test_signup_still_links_the_real_pages(client):
    text = html(client, "/signup")
    assert 'href="/legal/terms"' in text and 'href="/legal/privacy"' in text


# ------------------------------------------------------------------ 3. sample statement

def test_sample_shows_a_statement_read_by_the_real_reader(client):
    text = html(client, "/sample")
    assert 'id="statement"' in text and "/sample-bank-statement.png" in text
    assert "POS PURCHASE OFFICE SUPPLY CO" in text and "Totals check out" in text
    assert "closing balance 4473.25" in text
    assert client.get("/sample-bank-statement.pdf").headers["content-type"] == "application/pdf"
    assert client.get("/sample-bank-statement.png").headers["content-type"] == "image/png"


# ------------------------------------------------------------------ 7. one price table

def test_one_price_table_everywhere(client):
    from app.products import get_product
    plans = get_product("invoices").plans
    assert [(p.name, p.price_usd_month, p.quota) for p in plans] == [
        ("Free", 0, 200), ("Starter", 19, 1000), ("Professional", 49, 5000), ("Business", 149, 20000)]
    pricing, terms, statements = html(client, "/pricing"), html(client, "/legal/terms"), html(client, "/bank-statements")
    for p in plans:
        if not p.is_free:
            assert f"${p.price_usd_month:g}" in pricing and f"US${p.price_usd_month:g} a month for {p.quota:,} pages" in terms
            assert f"${p.price_usd_month:g}" in statements
        assert f"{p.quota:,} pages per month" in pricing
    for old in ("2,000 pages", "$0.05", "Pro $49"):
        for text in (pricing, terms, statements, html(client, "/"), html(client, "/docs")):
            assert old not in text


def test_docs_renderer_links_email_but_not_scripts():
    from app.markdown_lite import render
    out, _ = render("[mail](mailto:support@ramvora.io) and [bad](javascript:alert(1))")
    assert '<a href="mailto:support@ramvora.io">mail</a>' in out and "javascript:" not in out.split("bad")[0] and 'href="javascript' not in out


def test_legal_pages_match_the_audit_of_how_ramvora_really_stores_things(client):
    # Audit 2026-12-14: the API's background endpoint does keep files while reading and results for 7 days.
    from app import jobs
    assert jobs.JOB_RESULT_DAYS == 7
    privacy, terms = html(client, "/legal/privacy"), html(client, "/legal/terms")
    for text in (privacy, terms):
        assert "/v1/invoices/jobs" in text and "7 days" in text
    assert "IP address" in privacy and "Made daily and kept at most 90 days" in privacy and "under 18" in privacy
    assert "at least 18" in terms and "we refund the unused part" in terms and "build a competing" in terms


# ------------------------------------------------------------------ live check by Claude in Chrome (2026-12-14)

def test_sample_totals_line_is_green(client):
    """The live check found "✓ Totals check out." in grey; it must be shown in the success colour."""
    page = html(client, "/sample")
    assert re.search(r'<strong style="color:var\(--ok\)">✓ Totals check out\.</strong>', page)


def test_pricing_does_not_contradict_the_shared_allowance(client, monkeypatch):
    """The live check found "Each product has its own allowance" next to "statements share the invoice allowance"."""
    page = html(client, "/pricing")
    assert "Each product has its own allowance" not in page
    assert "Invoices, receipts and bank statements share one page allowance" in page
    monkeypatch.setenv("BANK_STATEMENTS", "off")
    page = html(client, "/pricing")
    assert "Each product has its own allowance" not in page   # website review 2026-12-21: one wording
    assert "page allowance is shared by the website and the API" in page
    assert "share one page allowance" not in page
