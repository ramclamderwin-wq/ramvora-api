"""SEO and GEO plan (owner, 2026-12-28): unique titles and descriptions, clear headings, structured data
that matches the real plans, an FAQ and a page for accountants, and wording that never claims a direct
QuickBooks connection or invents ratings."""
from __future__ import annotations

import json
import re

import pytest
from fastapi.testclient import TestClient

from app.main import app

PUBLIC = ["/", "/products/invoices", "/bank-statements", "/pricing", "/sample", "/docs", "/docs/invoices",
          "/docs/bank-statements", "/faq", "/for-accountants-bookkeepers", "/legal/terms", "/legal/privacy"]
HTML = {"accept": "text/html"}


@pytest.fixture
def client(tmp_path, monkeypatch):
    monkeypatch.setenv("DATABASE_PATH", str(tmp_path / "s.db"))
    monkeypatch.setenv("BANK_STATEMENTS", "on")
    monkeypatch.setenv("QUICKBOOKS_EXPORT", "on")
    for name in ("PLAN_FREE_MONTHLY_LIMIT", "PLAN_STARTER_MONTHLY_LIMIT", "PLAN_PROFESSIONAL_MONTHLY_LIMIT",
                 "PLAN_BUSINESS_MONTHLY_LIMIT", "SENTRY_DSN", "RAMVORA_AI_ENABLED"):
        monkeypatch.delenv(name, raising=False)
    with TestClient(app) as c:
        yield c


def _ld(text: str) -> list[dict]:
    return [json.loads(m) for m in re.findall(r'<script type="application/ld\+json">(.*?)</script>', text, re.S)]


def test_every_public_page_has_its_own_title_description_and_one_h1(client):
    titles, descriptions = set(), set()
    for path in PUBLIC:
        r = client.get(path, headers=HTML)
        assert r.status_code == 200, path
        title = re.search(r"<title>(.*?)</title>", r.text).group(1).replace("&amp;", "&")
        desc = re.search(r'<meta name="description" content="([^"]*)"', r.text).group(1).replace("&amp;", "&")
        assert len(title) <= 60 and len(desc) <= 160, (path, title, len(desc))
        assert len(re.findall(r"<h1[\s>]", r.text)) == 1, path
        assert 'rel="canonical"' in r.text, path
        titles.add(title)
        descriptions.add(desc)
    assert len(titles) == len(PUBLIC) and len(descriptions) == len(PUBLIC)


def test_new_pages_are_in_the_sitemap_and_linked_from_every_page(client):
    sitemap = client.get("/sitemap.xml").text
    for path in ("/faq", "/for-accountants-bookkeepers"):
        assert f"https://ramvora.io{path}<" in sitemap
        assert f'href="{path}"' in client.get("/pricing", headers=HTML).text     # footer link


def test_home_explains_what_ramvora_does_and_links_the_main_pages(client):
    html = client.get("/", headers=HTML).text
    assert "<h1>Invoice, receipt and bank statement data extraction</h1>" in html
    assert "credit card statements" in html
    for href in ("/products/invoices", "/bank-statements", "/sample", "/pricing", "/for-accountants-bookkeepers",
                 "/faq", "/docs"):
        assert f'href="{href}"' in html
    assert "API files are never stored" not in html      # the background endpoint keeps results for 7 days


def test_structured_data_uses_the_real_plans_and_no_invented_ratings(client):
    from app.products import get_product
    html = client.get("/", headers=HTML).text
    (data,) = _ld(html)
    software = next(n for n in data["@graph"] if n["@type"] == "SoftwareApplication")
    plans = get_product("invoices").plans
    assert [(o["name"], o["price"]) for o in software["offers"]] == [
        (p.name, "0" if p.is_free else f"{p.price_usd_month:g}") for p in plans]
    text = json.dumps(data)
    assert '"aggregateRating"' not in text and '"review"' not in text and '"Review"' not in text


def test_faq_page_and_its_structured_data_say_the_same_and_stay_true(client):
    html = client.get("/faq", headers=HTML).text
    (data,) = _ld(html)
    assert data["@type"] == "FAQPage"
    answers = {q["name"]: q["acceptedAnswer"]["text"] for q in data["mainEntity"]}
    for question, answer in answers.items():
        assert question.replace("'", "&#x27;") in html or question in html
    qb = answers["Does RAMVORA connect directly to QuickBooks?"]
    assert qb.startswith("No.") and "import" in qb
    assert not any("Price Watch" in a for a in answers.values())     # waitlist only: never offered as available
    assert "Anthropic" not in answers["Are my documents used to train AI?"]    # AI reader off in this test


def test_faq_names_the_ai_provider_when_the_ai_reader_is_on(client, monkeypatch):
    monkeypatch.setenv("RAMVORA_AI_ENABLED", "true")
    monkeypatch.setenv("ANTHROPIC_API_KEY", "not-a-real-key")
    (data,) = _ld(client.get("/faq", headers=HTML).text)
    answer = next(q for q in data["mainEntity"] if q["name"] == "Are my documents used to train AI?")
    assert "Anthropic" in answer["acceptedAnswer"]["text"]


def test_no_page_claims_a_direct_quickbooks_connection(client):
    for path in PUBLIC:
        text = re.sub(r"<[^>]+>", " ", client.get(path, headers=HTML).text).lower()
        assert not re.search(r"(?<!not )(?<!n't )(?<!does ramvora )connects? (?:directly )?(?:to|with) (?:your )?quickbooks", text), path
        assert "quickbooks integration" not in text, path


def test_home_still_answers_json_for_scripts(client):
    assert set(client.get("/", headers={"accept": "application/json"}).json()) >= {"name", "version", "products"}
