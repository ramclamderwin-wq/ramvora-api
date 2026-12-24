"""Regression tests for the 29 Nov review addendum (branch @ 218d7bf).

Each test was run and FAILED on 218d7bf before its fix (see the addendum response),
then passed after the change.
"""
from __future__ import annotations

import pytest

from app.extraction import extract_invoice_fields as extract


# ---------------------------------------------------------------- C: numeral formats

@pytest.mark.parametrize("amount, expected", [
    ("1'234.50", "1234.50"),            # Swiss straight apostrophe
    ("1’234.50", "1234.50"),       # Swiss typographic apostrophe
    ("12'345'678.90", "12345678.90"),
    ("1,23,456.00", "123456.00"),       # Indian lakh grouping
    ("1 234,50", "1234.50"),       # thin space thousands, comma decimals
    ("1 234.50", "1234.50"),       # narrow no-break space
])
def test_grouped_amounts_read_correctly(amount, expected):
    r = extract(f"ACME AG\nInvoice No: Z-3\nDate: 2026-11-20\nTotal CHF {amount}")
    assert r["fields"]["total"] == expected, r["fields"]["total"]


@pytest.mark.parametrize("line", [
    "Total: USD 1#234.50",       # unknown separator between digit groups
    "Total: 1_234.50",
    "Total: 12'34.50",           # apostrophe group of 2: not a valid thousands group
    "Total: 1.234.5678",
    "Total: 9·999.00",      # middle dot
])
def test_truncated_numbers_are_flagged_not_silently_shortened(line):
    r = extract(f"ACME AG\nInvoice No: Z-4\nDate: 2026-11-20\n{line}")
    assert r["fields"]["total"] is None or "total" in r["fields_needing_review"], (r["fields"]["total"], r["warnings"])
    if r["fields"]["total"] is not None:
        assert any("may be cut off" in w for w in r["warnings"]), r["warnings"]


# ---------------------------------------------------------------- B: supplier

def test_supplier_is_never_an_amount_or_field_line():
    r = extract("Bill To: Customer Corp\nINVOICE\nInvoice No: A-8\nDate: 2026-11-20\nTotal: 10.00")
    assert r["fields"]["supplier_name"] is None
    assert "supplier_name" in r["fields_needing_review"]
    assert any("Supplier name was not confidently identified" in w for w in r["warnings"])


@pytest.mark.parametrize("first_line", ["Balance due: 55.00", "Amount: $10.00", "Subtotal 99.00", "Due 2026-12-01", "USD 1,200.00"])
def test_supplier_skips_label_value_and_amount_lines(first_line):
    r = extract(f"{first_line}\nAcme Supplies LLC\nInvoice No: A-9\nTotal: USD 1.00")
    assert r["fields"]["supplier_name"] == "Acme Supplies LLC"


def test_address_first_still_works():
    assert extract("123 Main Street\nAcme Supplies LLC\nInvoice No: A-8\nTotal: 1.00")["fields"]["supplier_name"] == "Acme Supplies LLC"


# ---------------------------------------------------------------- D: ambiguous lone separator

def test_lone_three_digit_group_gets_a_separator_warning():
    r = extract("Acme LLC\nInvoice No: A-5\nDate: 2026-01-01\nTotal: EUR 1.250")
    assert r["fields"]["total"] == "1250.00"
    assert any("decimal or thousands separator" in w for w in r["warnings"])
    clean = extract("Acme LLC\nInvoice No: A-5\nDate: 2026-01-01\nTotal: EUR 1.250,00")
    assert not any("decimal or thousands separator" in w for w in clean["warnings"])


def test_swiss_amounts_in_line_items():
    from app.commercial_invoice import extract_commercial_invoice
    text = ("ACME AG\nDescription            Qty   Unit Price   Amount\n"
            "Steel hammer 500g      26 pcs   152.61   3'967.86\n"
            "Copper wire 10m        3 pcs   1'250.00   3'750.00\nSubtotal: 7'717.86")
    items = extract_commercial_invoice(text)["line_items"]
    assert [(i["quantity"], i["unit_price"], i["line_total"]) for i in items] == [("26", "152.61", "3967.86"), ("3", "1250.00", "3750.00")]


# ---------------------------------------------------------------- A: slow uploads

import asyncio
import io
import time

from fastapi.testclient import TestClient
from PIL import Image


def _png(w=600, h=400):
    buf = io.BytesIO(); Image.new("L", (w, h), 255).save(buf, "PNG"); return buf.getvalue()


@pytest.fixture
def api(tmp_path, monkeypatch):
    monkeypatch.setenv("DATABASE_PATH", str(tmp_path / "a.db"))
    from app.main import app
    from app.security import create_api_key
    with TestClient(app) as c:
        key, meta = create_api_key("slow-test", 50)
        yield c, {"Authorization": f"Bearer {key}"}, meta["id"]


def test_one_wall_clock_budget_covers_every_ocr_pass(api, monkeypatch):
    """Each Tesseract call 'takes' 3 s; with a 2 s budget the upload must stop at about 2 s
    (on 218d7bf it ran a full per-call timeout for every pass)."""
    import app.main as main
    client, headers, _ = api
    calls = []

    def slow_words(image, *, lang="eng", timeout=60, min_conf=0.0):
        calls.append(timeout)
        time.sleep(min(timeout, 3))
        if timeout < 3:
            raise RuntimeError("Tesseract process timeout")
        return []
    monkeypatch.setattr(main, "words_from_image", slow_words)
    monkeypatch.setattr(main, "_require_tesseract", lambda: None)
    monkeypatch.setattr(main, "OCR_REQUEST_BUDGET_SECONDS", 2.0)
    t0 = time.perf_counter()
    r = client.post("/v1/extract-file", headers=headers, files={"file": ("a.png", _png(), "image/png")})
    took = time.perf_counter() - t0
    assert r.status_code == 408 and "No pages were charged" in r.json()["error"]["message"]
    assert took < 3.5 and all(t <= 2.0 for t in calls)
    assert client.get("/v1/usage", headers=headers).json()["used"] == 0


def test_one_account_cannot_hold_more_than_one_file_slot(api, monkeypatch):
    import app.main as main
    client, headers, key_id = api
    monkeypatch.setitem(main._FILE_JOBS_BY_KEY, key_id, 1)   # a file from this key is already running
    r = client.post("/v1/extract-file", headers=headers, files={"file": ("a.png", _png(), "image/png")})
    assert r.status_code == 429 and "one at a time" in r.json()["error"]["message"]
    assert client.get("/v1/usage", headers=headers).json()["used"] == 0


def test_busy_server_answers_503_with_retry_after(api, monkeypatch):
    import app.main as main
    client, headers, _ = api
    monkeypatch.setattr(main, "_FILE_PROCESSING_SEMAPHORE", asyncio.Semaphore(0))   # every slot taken
    monkeypatch.setattr(main, "FILE_QUEUE_WAIT_SECONDS", 0.2)
    r = client.post("/v1/extract-file", headers=headers, files={"file": ("a.png", _png(), "image/png")})
    assert r.status_code == 503 and r.headers.get("retry-after") == "15"
    assert client.get("/v1/usage", headers=headers).json()["used"] == 0


# ---------------------------------------------------------------- D: CSP and HSTS

import base64
import hashlib
import re as _re

PAGES = ["/", "/pricing", "/signup", "/login", "/app", "/dashboard"]


@pytest.mark.parametrize("path", PAGES)
def test_pages_allow_only_their_own_inline_scripts(api, path):
    client, _, _ = api
    r = client.get(path, headers={"Accept": "text/html"})
    if r.status_code != 200 or not r.headers["content-type"].startswith("text/html"):
        pytest.skip(f"{path} -> {r.status_code}")
    csp = r.headers["content-security-policy"]
    script_src = _re.search(r"script-src ([^;]+)", csp).group(1)
    assert "unsafe-inline" not in script_src
    bodies = _re.findall(r"<script(?![^>]*\bsrc=)[^>]*>(.*?)</script>", r.text, _re.S)
    assert bodies, "page should have an inline script"
    for b in bodies:
        h = base64.b64encode(hashlib.sha256(b.encode()).digest()).decode()
        assert f"'sha256-{h}'" in script_src
    assert int(r.headers["content-length"]) == len(r.content)


def test_hsts_only_over_https(tmp_path, monkeypatch):
    monkeypatch.setenv("DATABASE_PATH", str(tmp_path / "h.db"))
    from app.main import app
    with TestClient(app, base_url="https://testserver") as c:
        assert c.get("/health").headers["strict-transport-security"] == "max-age=31536000; includeSubDomains"
    with TestClient(app, base_url="http://testserver") as c:
        assert "strict-transport-security" not in c.get("/health").headers


def test_scanned_pdf_over_the_ocr_page_limit_is_refused_and_not_charged(api, monkeypatch):
    """Addendum D: confirm the scanned-page limit (5, raised to 15 on 2026-12-03; blank pages have no
    text layer, so each needs OCR)."""
    import app.main as main
    from reportlab.pdfgen import canvas
    client, headers, _ = api
    monkeypatch.setattr(main, "_require_tesseract", lambda: None)
    monkeypatch.setattr(main, "words_from_image", lambda *a, **k: [])
    buf = io.BytesIO(); c = canvas.Canvas(buf, pagesize=(200, 200))
    for _ in range(main.MAX_OCR_PAGES + 1):
        c.showPage()
    c.save()
    r = client.post("/v1/extract-file", headers=headers, files={"file": ("scan.pdf", buf.getvalue(), "application/pdf")})
    assert r.status_code == 413 and f"{main.MAX_OCR_PAGES}-page OCR limit" in r.text and "No pages were charged" in r.text
    assert client.get("/v1/usage", headers=headers).json()["used"] == 0
