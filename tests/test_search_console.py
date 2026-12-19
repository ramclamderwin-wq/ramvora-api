"""Search Console findings 2026-12-16: 0 of 18 pages indexed; "Duplicate without user-selected canonical"
on /login; /app listed although robots.txt blocks it; Price Watch (waitlist only) in the sitemap; pages
without an H1 or with their title repeated as the description."""
from __future__ import annotations

import re

import pytest
from fastapi.testclient import TestClient

from app.main import app

PUBLIC = ["/", "/pricing", "/sample", "/docs", "/docs/invoices", "/signup", "/legal/terms", "/legal/privacy",
          "/products/invoices"]
PRIVATE = ["/login", "/app", "/forgot-password", "/products/price-watch", "/docs/price-watch"]


@pytest.fixture()
def c():
    return TestClient(app)


def tags(text):
    return re.findall(r'<link rel="canonical" href="([^"]+)">', text), re.findall(r'<meta name="robots" content="([^"]+)">', text)


@pytest.mark.parametrize("path", PUBLIC)
def test_public_pages_name_their_one_address_have_one_h1_and_their_own_description(c, path):
    r = c.get(path)
    canonical, robots = tags(r.text)
    assert canonical == ["https://ramvora.io" + path] and robots == [] and "x-robots-tag" not in r.headers
    assert len(re.findall(r"<h1[ >]", r.text)) == 1
    title = re.search(r"<title>(.*?)</title>", r.text).group(1)
    desc = re.search(r'<meta name="description" content="(.*?)"', r.text).group(1)
    assert desc.rstrip(".") != title and 50 <= len(desc) <= 170, (path, desc)


@pytest.mark.parametrize("path", PRIVATE)
def test_sign_in_app_and_coming_soon_pages_stay_out_of_search(c, path):
    r = c.get(path)
    canonical, robots = tags(r.text)
    assert r.status_code == 200 and r.headers["x-robots-tag"] == "noindex" and robots == ["noindex"] and canonical == []


def test_api_and_sample_files_are_noindex_and_sitemap_lists_only_live_pages(c):
    assert c.get("/web/api/me").headers["x-robots-tag"] == "noindex"
    assert c.get("/sample-bank-statement.pdf").headers["x-robots-tag"] == "noindex"
    site = c.get("/sitemap.xml").text
    assert "price-watch" not in site and "<loc>https://ramvora.io/</loc>" in site and "/products/invoices" in site
    robots = c.get("/robots.txt").text
    assert "Disallow: /app\n" not in robots and "Disallow: /web/api/" in robots   # so /app's noindex can be seen


def test_titles_are_unique_and_footer_links_pricing_and_docs(c):
    titles = [re.search(r"<title>(.*?)</title>", c.get(p).text).group(1) for p in PUBLIC]
    assert len(set(titles)) == len(titles)
    footer = re.search(r"<footer.*?</footer>", c.get("/").text, re.S).group(0)
    assert all(f'href="{h}"' in footer for h in ("/pricing", "/docs", "/legal/terms", "/legal/privacy"))


# Re-check 22 (Claude in Chrome, 2026-12-16): the generated API reference had no canonical, H1 or
# description; robots.txt and sitemap.xml were kept an hour by the browser; the QuickBooks window
# started on Desktop; "every invoice you have (69)" exported 68 (failed uploads are left out); and
# downloads only said "Export downloaded." for a moment.
def test_generated_api_reference_stays_out_of_search_and_crawl_files_refresh_quickly(c):
    for path in ("/docs/reference", "/docs/redoc", "/openapi.json"):
        assert c.get(path).headers["x-robots-tag"] == "noindex"
    for path in ("/robots.txt", "/sitemap.xml"):
        assert c.get(path).headers["cache-control"] == "public, max-age=300"


def test_quickbooks_starts_on_online_and_downloads_name_the_file():
    from pathlib import Path
    page = Path(__file__).resolve().parents[1].joinpath("app/static/app.html").read_text()
    assert '(saved.target || "online") === "online"' in page
    assert "Downloaded ${name}. It is in your Downloads folder." in page
    assert "every ${noun} you have, in one file" in page and "(failed uploads are left out)" in page
    assert "you have (${fmt(k)})" not in page
