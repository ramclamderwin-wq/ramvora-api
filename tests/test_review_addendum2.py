"""Review addendum 2 (re-check of a29f1e4): regression tests. Each failed on a29f1e4."""
from __future__ import annotations

import io
import time

import pytest
from fastapi.testclient import TestClient
from PIL import Image

from app.layout import Word


def _png(w=600, h=400):
    buf = io.BytesIO(); Image.new("L", (w, h), 255).save(buf, "PNG"); return buf.getvalue()


def words(lines, height=20):
    out = []
    for i, line in enumerate(lines):
        x = 10
        for token in line.split():
            out.append(Word(token, x, 10 + i * 40, x + 12 * len(token), 10 + i * 40 + height, (1, i), 90.0))
            x += 12 * len(token) + 12
    return out


GARBAGE = ["00001 12 10.00 120.00", "00002 12 10.00 120.00"]
PARTIAL = ["Acme Supplies LLC", "Invoice No: INV-77", "Widget part description goods"]
GOOD = ["Acme Supplies LLC", "Invoice No: INV-1001", "Date: 2026-03-15", "Subtotal: 100.00",
        "Sales Tax: 8.25", "Total Due: USD 108.25"]


@pytest.fixture
def api(tmp_path, monkeypatch):
    monkeypatch.setenv("DATABASE_PATH", str(tmp_path / "a2.db"))
    import app.main as main
    from app.security import create_api_key
    monkeypatch.setattr(main, "_require_tesseract", lambda: None)
    with TestClient(main.app) as c:
        key, _ = create_api_key("a2", 50)
        h = {"Authorization": f"Bearer {key}"}
        upload = lambda img=None: c.post("/v1/extract-file", headers=h, files={"file": ("a.png", img or _png(), "image/png")})
        used = lambda: c.get("/v1/usage", headers=h).json()["used"]
        yield main, upload, used


def test_budget_gone_before_a_doubtful_reading_could_be_improved_is_408_not_billed(api, monkeypatch):
    main, upload, used = api
    monkeypatch.setattr(main, "OCR_REQUEST_BUDGET_SECONDS", 3.0)

    def slow(image, *, lang="eng", timeout=60, min_conf=0.0):
        time.sleep(1.2); return words(GARBAGE)
    monkeypatch.setattr(main, "words_from_image", slow)
    r = upload()
    assert r.status_code == 408 and "No pages were charged" in r.json()["error"]["message"]
    assert used() == 0


def test_timeout_swallowed_by_a_rescue_pass_is_408_not_billed(api, monkeypatch):
    main, upload, used = api
    monkeypatch.setattr(main, "OCR_REQUEST_BUDGET_SECONDS", 20.0)
    calls = []

    def first_fast_then_timeout(image, *, lang="eng", timeout=60, min_conf=0.0):
        calls.append(timeout)
        if len(calls) == 1:
            return words(GARBAGE)
        raise RuntimeError("Tesseract process timeout")
    monkeypatch.setattr(main, "words_from_image", first_fast_then_timeout)
    r = upload()
    assert len(calls) > 1, "the rescue passes should have run"
    assert r.status_code == 408 and used() == 0


def test_partial_reading_is_kept_marked_and_not_billed(api, monkeypatch):
    main, upload, used = api
    monkeypatch.setattr(main, "OCR_REQUEST_BUDGET_SECONDS", 3.0)

    def slow(image, *, lang="eng", timeout=60, min_conf=0.0):
        time.sleep(1.2); return words(PARTIAL)
    monkeypatch.setattr(main, "words_from_image", slow)
    r = upload()
    body = r.json()
    assert r.status_code == 200, body
    assert body["fields"]["invoice_number"] == "INV-77"
    assert body["extraction_metadata"]["status"] == "partial"
    assert any("Reading stopped at the time limit" in w for w in body["warnings"])
    assert body["source"]["pages_charged"] == 0 and used() == 0


def test_never_200_with_nothing_even_within_the_budget(api, monkeypatch):
    main, upload, used = api
    monkeypatch.setattr(main, "words_from_image", lambda image, **k: words(GARBAGE))
    r = upload()
    assert r.status_code == 422 and "no invoice details" in r.json()["error"]["message"]
    assert used() == 0


def test_tiny_text_after_downscaling_is_explained(api, monkeypatch):
    main, upload, used = api
    monkeypatch.setattr(main, "OCR_MAX_PIXELS", 100_000)   # force a strong downscale of a 600x400 image... and then some
    monkeypatch.setattr(main, "words_from_image", lambda image, **k: words(GOOD, height=6))
    r = upload(_png(1200, 800))
    body = r.json()
    assert r.status_code == 200 and body["fields"]["total"] == "108.25"
    assert any("very small" in w and "reduced to" in w for w in body["warnings"])
    assert body["source"]["pages_charged"] == 1 and used() == 1


def test_tiny_unreadable_text_says_why_instead_of_silent_nulls(api, monkeypatch):
    main, upload, used = api
    monkeypatch.setattr(main, "OCR_MAX_PIXELS", 100_000)
    monkeypatch.setattr(main, "words_from_image", lambda image, **k: words(GARBAGE, height=5))
    r = upload(_png(1200, 800))
    assert r.status_code == 422 and "too small to read" in r.json()["error"]["message"]
    assert used() == 0


def test_normal_clean_reading_is_billed_once_with_no_extra_warning(api, monkeypatch):
    main, upload, used = api
    monkeypatch.setattr(main, "words_from_image", lambda image, **k: words(GOOD))
    r = upload()
    body = r.json()
    assert r.status_code == 200 and body["fields"]["total"] == "108.25"
    assert not any("time limit" in w or "very small" in w for w in body["warnings"])
    assert body["source"]["pages_charged"] == 1 and used() == 1


# ---------------------------------------------------------------- E: extraction probes

from app.extraction import extract_invoice_fields as extract


@pytest.mark.parametrize("amount", ["50.00-", "50,00-", "(50.00)", "-50.00"])
def test_credit_amounts_with_a_trailing_minus_are_negative(amount):
    f = extract(f"Acme LLC\nCredit note No: CN-1\nTotal: {amount}")["fields"]
    assert f["total"] == "-50.00"


def test_a_hyphen_between_numbers_is_not_a_trailing_minus():
    f = extract("Acme LLC\nInvoice No: R-1\nTotal: 50.00 - paid in full")["fields"]
    assert f["total"] == "50.00"


@pytest.mark.parametrize("text,total,currency", [
    ("Total: KWD 12,345.678", "12345.678", "KWD"),
    ("Total: BHD 1,234.500", "1234.500", "BHD"),
    ("Total: KWD 1.250", "1.250", "KWD"),
    ("Currency: OMR\nTotal: 12.345", "12.345", "OMR"),
    ("Total: JOD 7.125", "7.125", "JOD"),
    ("Total: TND 2,500.000", "2500.000", "TND"),
])
def test_three_decimal_currencies_keep_three_decimals(text, total, currency):
    r = extract("Gulf Trading Co\nInvoice No: K-1\n" + text)
    assert (r["fields"]["total"], r["fields"]["currency"]) == (total, currency)
    assert not any("separator" in w for w in r["warnings"])


def test_two_decimal_currency_ambiguity_still_warns():
    r = extract("Euro GmbH\nInvoice No: E-3\nTotal: EUR 1.250")
    assert r["fields"]["total"] == "1250.00" and any("separator" in w for w in r["warnings"])


@pytest.mark.parametrize("label,cur", [
    ("MwSt", "CHF"), ("MwSt.", "CHF"), ("MwSt 8.1%", "CHF"), ("USt 19%:", "EUR"), ("Mehrwertsteuer", "EUR"),
    ("Umsatzsteuer", "EUR"), ("TVA 20%:", "EUR"), ("BTW 21%:", "EUR"), ("TPS 5%:", "CAD"), ("TVQ", "CAD"),
    ("HST 13%:", "CAD"), ("IVA 16%:", "MXN"), ("VAT", "GBP"), ("GST", "AUD"), ("Sales Tax", "USD"),
])
def test_tax_labels_by_language(label, cur):
    r = extract(f"Muster AG\nInvoice No: T-1\nSubtotal {cur} 1'142.59\n{label} {cur} 91.41\nTotal {cur} 1'234.00")
    f = r["fields"]
    assert (f["subtotal"], f["tax"], f["total"]) == ("1142.59", "91.41", "1234.00")
    assert not any("plus tax" in w for w in r["warnings"])


def test_ocr_letter_o_in_a_total_is_not_guessed():
    r = extract("Acme LLC\nInvoice No: U-1\nTotal: USD 1234.5O")
    assert r["fields"]["total"] is None


# ---------------------------------------------------------------- build identifier

def test_health_reports_which_build_is_running(tmp_path, monkeypatch):
    monkeypatch.setenv("DATABASE_PATH", str(tmp_path / "h.db"))
    monkeypatch.setenv("RENDER_GIT_COMMIT", "0123456789abcdef0123")
    import app.main as main
    main._build_info.cache_clear()
    with TestClient(main.app) as c:
        body = c.get("/health").json()
    main._build_info.cache_clear()
    assert body["status"] == "ok" and body["commit"] == "0123456789ab" and body["version"] == main.app.version
    assert "built_at" in body
