"""Bugs from the end-to-end test report of 2026-12-14 (ramvora-test-bugs-2026-12-14.pdf).

1. Signing up again with an email that already has an account emails a sign-in link
   instead of leaving the person waiting for a confirmation that never comes.
2. Key prefix explained; statements shown as covered by invoices:write; the "last hour"
   counter only counts the last hour and says it includes website uploads.
3. Insurance is returned as its own field; "Co. , Ltd." is tidied; optional charges that
   are simply absent are not shown as "Not found"; a suggested tax category is mentioned
   in the banner.
4. Invoice history shows the real deletion date.
5. Moving between app pages clears the old page at once.
"""
from __future__ import annotations

import csv
import io
from datetime import datetime, timedelta, timezone
from pathlib import Path
from types import SimpleNamespace

import pytest
from cryptography.fernet import Fernet
from fastapi.testclient import TestClient

import app.web as web
from app.main import app
from app.security import _connect
from tests.test_web_app import PASSWORD, register, upload

ROOT = Path(__file__).resolve().parents[1]
APP_HTML = (ROOT / "app/static/app.html").read_text()


@pytest.fixture
def env(tmp_path, monkeypatch):
    monkeypatch.setenv("DATABASE_PATH", str(tmp_path / "bugs.db"))
    monkeypatch.setenv("RESULTS_ENCRYPTION_KEY", Fernet.generate_key().decode())
    monkeypatch.setenv("BANK_STATEMENTS", "on")
    mails = []
    monkeypatch.setattr(web, "send_verification_email", lambda to, link: mails.append(("verify", to, link)))
    monkeypatch.setattr(web, "send_password_reset_email", lambda to, link: mails.append(("reset", to, link)))
    monkeypatch.setattr(web, "send_existing_account_email",
                        lambda to, login, reset: mails.append(("exists", to, login, reset)))
    with TestClient(app) as client:
        yield SimpleNamespace(client=client, mails=mails)


# ------------------------------------------------------------------ 1. signup with an existing email

def test_signup_with_a_verified_email_sends_a_sign_in_link(env):
    register(env, "owner@acme.test")
    new = env.client.post("/web/api/signup", json={"email": "new@acme.test", "password": PASSWORD}).json()
    again = env.client.post("/web/api/signup", json={"email": "owner@acme.test", "password": "another long password"}).json()
    assert again == new                                   # same answer: nobody learns the account exists
    exists = [m for m in env.mails if m[0] == "exists"]
    assert len(exists) == 1 and exists[0][1] == "owner@acme.test"
    assert exists[0][2].endswith("/login") and exists[0][3].endswith("/forgot-password")
    assert not [m for m in env.mails if m[0] == "verify" and m[1] == "owner@acme.test"][1:]   # no new confirm link
    # the password of the existing account did not change
    assert env.client.post("/web/api/login", json={"email": "owner@acme.test", "password": PASSWORD}).status_code == 200


def test_sign_in_reminder_is_capped_per_address(env):
    register(env, "owner@acme.test")
    for _ in range(6):
        env.client.post("/web/api/signup", json={"email": "owner@acme.test", "password": "another long password"})
    assert len([m for m in env.mails if m[0] == "exists"]) == 3


def test_unverified_duplicate_still_gets_the_confirmation_link(env):
    env.client.post("/web/api/signup", json={"email": "x@y.test", "password": PASSWORD})
    env.client.post("/web/api/signup", json={"email": "x@y.test", "password": PASSWORD})
    assert len([m for m in env.mails if m[0] == "verify"]) == 2
    assert not [m for m in env.mails if m[0] == "exists"]


def test_signup_page_explains_both_cases(env):
    page = env.client.get("/signup", headers={"accept": "text/html"}).text
    assert "Already have an account with this email? We sent a link to sign in instead." in page
    assert 'href="/forgot-password"' in page
    resend = env.client.post("/web/api/resend-verification", json={"email": "x@y.test"}).json()
    assert "sign in" not in resend["message"]             # resend only ever sends confirmation links


# ------------------------------------------------------------------ 2. keys, scopes, request counter

def test_web_account_key_can_read_statements(env):
    c = register(env)
    key = c.post("/web/api/developer/key").json()["api_key"]
    assert "invoices:write" in c.get("/web/api/developer").json()["scopes"]
    pdf = (ROOT / "app/static/sample-bank-statement.pdf").read_bytes()
    r = env.client.post("/v1/statements/extract-file", headers={"Authorization": f"Bearer {key}"},
                        files={"file": ("s.pdf", pdf, "application/pdf")})
    assert r.status_code == 200, r.text
    assert r.json()["transaction_count"] == 7


def test_developer_page_says_statements_are_covered_and_what_the_counter_counts():
    assert "invoices:write also covers bank statements (POST /v1/statements/extract-file)." in APP_HTML
    assert "API calls (last hour)" not in APP_HTML
    assert "Website uploads and API calls together" in APP_HTML


def test_key_prefix_is_explained_in_the_docs():
    docs = (ROOT / "app/content/docs/platform.md").read_text()
    assert "Keys start with `iia_live_`" in docs and "ran in Stripe test mode start\nwith `iia_test_`" in docs
    assert "`invoices:write` also lets a key call `POST /v1/statements/extract-file`" in docs


def test_last_hour_counter_ignores_older_requests(env):
    c = register(env)
    with _connect() as conn:
        account_id = int(conn.execute("SELECT account_id FROM users WHERE email=?", ("owner@acme.test",)).fetchone()[0])
    old = (datetime.now(timezone.utc) - timedelta(hours=5)).isoformat()
    with _connect() as conn:
        for _ in range(6):
            conn.execute("INSERT INTO api_request_events(api_key_id,created_at,product_id) VALUES (?,?,?)",
                         (account_id, old, "invoices"))
    assert sum(c.get("/web/api/developer").json()["requests_last_hour"].values()) == 0
    upload(c)
    assert sum(c.get("/web/api/developer").json()["requests_last_hour"].values()) == 1


# ------------------------------------------------------------------ 3. invoice breakdown

def _sample_result():
    from app import main as core
    text, *_ = core._process_file((ROOT / "app/static/sample-invoice.pdf").read_bytes(), ".pdf", "sample.pdf")
    return web._web_result(text)


def test_sample_invoice_returns_insurance_so_the_breakdown_adds_up():
    f = _sample_result()["fields"]
    assert (f["subtotal"], f["shipping"], f["insurance"], f["total"]) == ("2862.00", "180.00", "25.00", "3067.00")
    from decimal import Decimal
    assert Decimal(f["subtotal"]) + Decimal(f["shipping"]) + Decimal(f["insurance"]) == Decimal(f["total"])


def test_supplier_name_has_no_space_before_the_comma():
    assert _sample_result()["fields"]["supplier_name"] == "Demo Bright Tools Co., Ltd."
    from app.extraction import _tidy_punctuation
    assert _tidy_punctuation("A , B ; C") == "A, B; C" and _tidy_punctuation(None) is None


def test_csv_adds_shipping_and_insurance_only_when_an_invoice_has_them(env):
    from app import invoice_store
    plain = {"result": {"fields": {"total": "10.00"}}}
    charged = {"result": {"fields": {"total": "3067.00", "shipping": "180.00", "insurance": "25.00"}}}
    header = next(csv.reader(io.StringIO(invoice_store.export_csv([plain]))))
    assert "insurance" not in header and "shipping" not in header                 # old files unchanged
    rows = list(csv.reader(io.StringIO(invoice_store.export_csv([plain, charged]))))
    assert rows[0][-2:] == ["shipping", "insurance"] and rows[2][-2:] == ["180.00", "25.00"]
    assert rows[0][:len(header)] == header                                         # columns only added at the end


def test_insurance_can_be_corrected_like_other_amounts():
    from app import invoice_store
    assert "insurance" in invoice_store.EDITABLE_FIELDS
    assert invoice_store._clean_value("insurance", "$25") == "25.00"


def test_app_screen_shows_insurance_and_consistent_flags():
    assert '["insurance", "Insurance"]' in APP_HTML
    assert '"None on invoice"' in APP_HTML                       # absent tax/discount is not "Not found"
    assert "One thing to confirm: the tax category below is a suggestion." in APP_HTML


# ------------------------------------------------------------------ 4 and 5. history dates, page switching

def test_history_lists_show_the_deletion_date_not_a_fixed_countdown():
    assert '"in " + daysLeft(d.expires_at) + " days")' not in APP_HTML
    assert APP_HTML.count('title: "in " + daysLeft(d.expires_at) + " days"}, day(d.expires_at))') == 2


def test_switching_pages_clears_the_old_page_and_ignores_stale_loads():
    assert 'if (hash !== ROUTE_HASH) $("view").replaceChildren(' in APP_HTML
    assert "if (seq !== ROUTE_SEQ) return;" in APP_HTML


def test_public_sample_page_shows_the_insurance_line(env):
    page = env.client.get("/sample", headers={"accept": "text/html"}).text
    assert '<th scope="row">Insurance</th><td>25.00' in page
    assert "Demo Bright Tools Co., Ltd." in page and "Co. , Ltd." not in page


def test_api_reference_has_an_authorize_button_for_the_key(env):
    spec = env.client.get("/openapi.json").json()
    assert spec["components"]["securitySchemes"]["ApiKey"] == {**spec["components"]["securitySchemes"]["ApiKey"],
                                                              "type": "http", "scheme": "bearer"}
    assert spec["paths"]["/v1/usage"]["get"]["security"] == [{"ApiKey": []}]
    assert spec["paths"]["/v1/statements/extract-file"]["post"]["security"] == [{"ApiKey": []}]
    assert all("security" not in op for path, ops in spec["paths"].items() if not path.startswith("/v1/") for op in ops.values())
    assert not [p for p in spec["paths"] if p.startswith("/web/")]       # app-only routes stay hidden


# ------------------------------------------------------------------ second Claude in Chrome report (2026-12-14)

def test_health_is_never_cached(env):
    r = env.client.get("/health")
    assert r.status_code == 200 and r.headers["cache-control"] == "no-store"


def test_paying_starts_a_new_month_and_paid_upgrades_keep_the_pages_used(env):
    """Free counts by calendar month. Paying for Starter starts a new paid month on the day of payment
    (Stripe charges a full month from then), so pages used on Free are not counted again. Moving between
    paid plans keeps the same Stripe month, so pages already used stay counted."""
    from app.security import create_api_key, key_usage, reserve_usage
    _, rec = create_api_key("period@example.test", 200)
    key_id = int(rec["id"])
    for _ in range(3):
        reserve_usage(key_id, 200, 60, count_request=False)
    assert key_usage(key_id, 200)["used"] == 3                                   # Free, calendar month
    paid_from = datetime.now(timezone.utc) + timedelta(seconds=1)              # payment after the uploads
    with _connect() as conn:
        conn.execute("UPDATE api_keys SET current_period_start=?, current_period_end=?, monthly_limit=1000 WHERE id=?",
                     (paid_from.isoformat(), (paid_from + timedelta(days=31)).isoformat(), key_id))
    assert key_usage(key_id, 1000)["used"] == 0                                  # new paid month
    with _connect() as conn:                                                   # later, in that paid month
        conn.execute("UPDATE api_keys SET current_period_start=? WHERE id=?",
                     ((datetime.now(timezone.utc) - timedelta(days=1)).isoformat(), key_id))
    reserve_usage(key_id, 1000, 60, count_request=False)
    with _connect() as conn:                                                   # upgrade Starter -> Business
        conn.execute("UPDATE api_keys SET monthly_limit=20000, plan='business' WHERE id=?", (key_id,))
    assert key_usage(key_id, 20000)["used"] == 4                                 # same month: still counted


def test_plan_page_explains_when_a_paid_month_starts():
    assert "Moving from Free to a paid plan starts a new monthly period on the day you pay" in APP_HTML


# ------------------------------------------------------------------ retest of 2026-12-14 (ramvora-retest-2026-12-14.pdf)

def test_invoices_saved_before_the_fix_show_the_tidy_supplier_name(env):
    """Results stored before the extraction fix still hold "Co. , Ltd."; they are tidied when read."""
    from app import invoice_store
    c = register(env)
    assert upload(c).status_code == 200
    with _connect() as conn:
        row = conn.execute("SELECT id, summary_enc, result_enc FROM invoice_documents ORDER BY created_at DESC").fetchone()
        summary, result = invoice_store._dec(row["summary_enc"]), invoice_store._dec(row["result_enc"])
        summary["supplier_name"] = "Old Supplier Co. , Ltd."
        result["fields"]["supplier_name"] = "Old Supplier Co. , Ltd."
        conn.execute("UPDATE invoice_documents SET summary_enc=?, result_enc=? WHERE id=?",
                     (invoice_store._enc(summary), invoice_store._enc(result), row["id"]))
        doc_id = row["id"]
    detail = c.get(f"/web/api/invoices/{doc_id}").json()
    assert detail["supplier_name"] == "Old Supplier Co., Ltd."
    assert detail["result"]["fields"]["supplier_name"] == "Old Supplier Co., Ltd."
    listed = c.get("/web/api/invoices").json()
    assert "Old Supplier Co., Ltd." in [d["supplier_name"] for d in listed["items"]]
    assert invoice_store._tidy_name("A , B") == "A, B" and invoice_store._tidy_name(None) is None


def test_app_never_says_the_amounts_add_up_when_the_rows_dont():
    """An invoice whose shown rows don't reach the total gets an "Other charges" row and a warning
    banner naming the difference, instead of "The amounts add up" / "Nothing was flagged"."""
    assert 'Other charges (not itemised)' in APP_HTML
    assert 'amt("subtotal") - Math.abs(amt("discount")) + amt("tax") + amt("shipping") + amt("insurance")' in APP_HTML
    assert "Math.abs(otherCharges) >= 0.01 ? null : !catsOff() && ((r.tax_category" in APP_HTML      # no "add up" claim then
    assert "of other charges. " in APP_HTML


def test_developer_page_shows_a_masked_key(env):
    from app.security import key_hint
    c = register(env)
    assert c.get("/web/api/developer").json()["key_hint"] is None                    # no key yet
    made = c.post("/web/api/developer/key").json()
    raw = made["api_key"]
    assert made["key_hint"] == key_hint(raw) and made["key_hint"].endswith(raw[-4:])
    assert made["key_hint"].startswith(("iia_live_…", "iia_test_…")) and len(made["key_hint"]) == len("iia_live_…") + 4
    assert c.get("/web/api/developer").json()["key_hint"] == made["key_hint"]
    again = c.post("/web/api/developer/key").json()                                   # new key: new ending
    assert c.get("/web/api/developer").json()["key_hint"] == key_hint(again["api_key"])
    c.post("/web/api/developer/key/disable")
    assert c.get("/web/api/developer").json()["key_hint"] is None
    assert 'h("dt", {}, "Key"), h("dd", {}, keyHint)' in APP_HTML
    assert "Made before we showed key endings" in APP_HTML                            # older keys: honest fallback


def test_key_hint_never_reveals_the_key():
    from app.security import key_hint
    raw = "iia_live_" + "x" * 39 + "WXYZ"
    assert key_hint(raw) == "iia_live_…WXYZ" and raw not in key_hint(raw)


def test_public_header_remembers_a_signed_in_visitor(env):
    home = env.client.get("/", headers={"accept": "text/html"}).text
    assert 'localStorage.getItem("rv_in")==="1"' in home and "navIn(true)" in home
    assert 'localStorage.removeItem("rv_in")' in home                                  # signed out: back to "Sign in"
    assert 'localStorage.removeItem("rv_in")' in APP_HTML                              # sign-out clears it
    assert 'CSRF = ME.csrf; try { localStorage.setItem("rv_in", "1"); }' in APP_HTML   # signing in sets it


# ------------------------------------------------------------------ scanned pages stored at 72 dpi (owner test, 2026-12-14)

def _big_scan_pdf(points_per_pixel: float = 1.0) -> bytes:
    """The sample invoice scanned at 300 dpi but saved the way some scanner apps do: one PDF point
    per pixel, so the page is about 34 x 49 inches."""
    import pypdfium2 as pdfium
    img = pdfium.PdfDocument(str(ROOT / "app/static/sample-invoice.pdf"))[0].render(scale=300 / 72).to_pil().convert("L")
    buf = io.BytesIO()
    img.save(buf, format="PDF", resolution=72 / points_per_pixel)
    return buf.getvalue()


def test_oversized_scanned_page_is_read_instead_of_refused():
    from app import main as core
    import pypdfium2 as pdfium
    data = _big_scan_pdf()
    w, h = pdfium.PdfDocument(data)[0].get_size()
    assert w * 2 * h * 2 > core.MAX_PDF_PAGE_PIXELS                   # used to fail: "too large to rasterise"
    f = web._web_result(core._process_file(data, ".pdf", "scan.pdf")[0])["fields"]
    assert (f["invoice_number"], f["total"]) == ("DBT-2026-0412", "3067.00")


def test_scan_scale_fits_the_pixel_limit_and_normal_pages_are_unchanged():
    from app import main as core
    import pypdfium2 as pdfium
    big = pdfium.PdfDocument(_big_scan_pdf())[0]
    w, h = big.get_size()
    s = core._scan_scale(big, w, h)
    assert s < 2.0 and (w * s) * (h * s) <= core.MAX_PDF_PAGE_PIXELS
    normal = pdfium.PdfDocument(_big_scan_pdf(points_per_pixel=72 / 300))[0]   # same scan as a normal A4 page
    nw, nh = normal.get_size()
    assert round(nw) == 595 and core._scan_scale(normal, nw, nh) == pytest.approx(300 / 72, rel=0.01)


def test_absurd_page_sizes_are_still_refused():
    from app import main as core
    from fastapi import HTTPException

    class Page:
        def get_size(self):
            return (20000.0, 20000.0)
    with pytest.raises(HTTPException) as exc:
        core._render_scan(Page())
    assert exc.value.status_code == 413


# ------------------------------------------------------------------ uploads never fail the whole file (owner, 2026-12-14)

def _two_scanned_pages(second_blank: bool = False) -> bytes:
    """Two image-only pages: the sample invoice, then the sample again (or a blank page)."""
    import pypdfium2 as pdfium
    from PIL import Image
    img = pdfium.PdfDocument(str(ROOT / "app/static/sample-invoice.pdf"))[0].render(scale=200 / 72).to_pil().convert("L")
    second = Image.new("L", img.size, 255) if second_blank else img.copy()
    buf = io.BytesIO()
    img.save(buf, format="PDF", resolution=200, save_all=True, append_images=[second])
    return buf.getvalue()


def _page_two_too_large(monkeypatch):
    from fastapi import HTTPException
    from app import main as core
    real, calls = core._render_scan, []

    def flaky(page):
        calls.append(1)
        if len(calls) == 2:
            raise HTTPException(status_code=413, detail="A PDF page is too large to rasterise safely.")
        return real(page)
    monkeypatch.setattr(core, "_render_scan", flaky)


def test_skipped_pages_are_named_once_with_the_reason():
    from app import main as core
    info = core._OcrInfo()
    info.failed_pages = {2, 4}
    info.page_problems = {2: "the page could not be drawn (it may be damaged)"}
    result = {"fields": {}}
    core._skipped_page_warnings(result, info)
    assert result["warnings"][0].startswith("Page 2 could not be read: the page could not be drawn (it may be damaged).")
    assert result["warnings"][1].startswith("Page 4 could not be read: reading it took longer")
    assert result["pages_not_read"] == [2, 4]
    core._skipped_page_warnings(result, info)
    assert len(result["warnings"]) == 2                                           # never listed twice


def test_a_blank_unreadable_page_gets_its_own_failed_row_and_the_rest_is_saved(env, monkeypatch):
    _page_two_too_large(monkeypatch)
    c = register(env)
    r = c.post("/web/api/invoices", files={"file": ("two.pdf", _two_scanned_pages(second_blank=True), "application/pdf")})
    assert r.status_code == 200, r.text
    doc = r.json()
    assert doc["total"] == "3067.00"                                              # page 1 was still read
    assert [b["status"] for b in doc["bundle"]] == ["done", "failed"]
    assert doc["bundle"][1]["error"].startswith("Page 2 could not be read: the page is far larger than a normal page")
    assert c.get("/web/api/me").json()["usage"]["used"] == 1                     # page 2 not charged


def test_several_invoices_with_a_page_that_cannot_be_drawn_marks_only_that_page(env, monkeypatch):
    _page_two_too_large(monkeypatch)
    c = register(env)
    r = c.post("/web/api/invoices", files={"file": ("two.pdf", _two_scanned_pages(), "application/pdf")})
    assert r.status_code == 200, r.text
    bundle = r.json()["bundle"]
    assert [b["status"] for b in bundle] == ["done", "failed"]
    assert bundle[1]["error"].startswith("Page 2 could not be read: the page is far larger than a normal page")
    assert c.get("/web/api/me").json()["usage"]["used"] == 1


def test_pages_are_read_one_at_a_time():
    """Memory holds one scanned page at a time: each page is drawn, read and closed before the next."""
    import inspect
    from app import main as core
    src = inspect.getsource(core._extract_pdf)
    assert "image.close()" in src and "pages.append(_render_scan(page))" not in src


# ------------------------------------------------------------------ delete a folder with its files (owner, 2026-12-14)

def _folder_with_two_invoices(c):
    folder = c.post("/web/api/folders", json={"name": "Client A", "kind": "both"}).json()
    for name in ("a.pdf", "b.pdf"):
        r = c.post("/web/api/invoices", files={"file": (name, pdf_bytes_default(), "application/pdf")},
                   data={"folder_id": folder["id"]})
        assert r.status_code == 200, r.text
    return folder


def pdf_bytes_default():
    from tests.test_web_app import pdf_bytes
    return pdf_bytes()


def test_delete_folder_keeps_files_by_default(env):
    c = register(env)
    folder = _folder_with_two_invoices(c)
    r = c.post(f"/web/api/folders/{folder['id']}/delete").json()
    assert r["moved_to_unfiled"] == 2
    assert len(c.get("/web/api/invoices").json()["items"]) == 2


def test_delete_folder_and_its_files(env):
    c = register(env)
    keep = c.post("/web/api/invoices", files={"file": ("keep.pdf", pdf_bytes_default(), "application/pdf")})
    assert keep.status_code == 200
    folder = _folder_with_two_invoices(c)
    r = c.post(f"/web/api/folders/{folder['id']}/delete", json={"delete_contents": True}).json()
    assert r["deleted"] == {"invoices": 2, "statements": 0}
    left = c.get("/web/api/invoices").json()["items"]
    assert [d["filename"] for d in left] == ["keep.pdf"]                         # files outside the folder stay
    assert c.post(f"/web/api/folders/{folder['id']}/delete", json={"delete_contents": True}).status_code == 404


def test_app_offers_both_folder_delete_choices():
    assert '"Delete folder, keep files"' in APP_HTML and '"Delete folder and its files"' in APP_HTML
    assert "This can't be undone." in APP_HTML


def test_app_says_invoices_and_receipts():
    assert '["upload", "Upload invoices & receipts"], ["invoices", "Invoices & receipts"]' in APP_HTML
    assert "Drop as many invoices and receipts as you like" in APP_HTML


def test_bank_statements_have_their_own_upload_menu_item():
    """Owner request 2026-12-14: same two menu items as invoices, so customers know where to upload."""
    html = open("app/static/app.html").read()
    assert '["statement-upload", "Upload bank & card statements"], ["statements", "Bank & card statements"]' in html
    assert 'VIEWS["statement-upload"] = () => VIEWS.statements(undefined, "upload")' in html
    assert '"statement-upload": "Upload bank & card statements"' in html
    assert 'href: "#statement-upload"}, "Upload bank & card statements")' in html   # button on the saved list
    # Bookkeeper review 2026-12-22: credit card statements are read too, so the menu says so.
    assert '"Upload bank statements"' not in html and '"Bank statements"' not in html


def test_statement_upload_page_matches_the_invoice_upload_page():
    """Owner: 'we need the site to be uniformed'. Same drop box, sample button and info cards."""
    html = open("app/static/app.html").read()
    assert "Drop your bank and credit card statements here, or click to choose" in html
    assert '"Try a sample statement"' in html and "/sample-bank-statement.pdf" in html
    assert 'h("h2", {}, "Upload bank & card statements")' in html
    assert html.count('h("h2", {}, "What you get")') == 2 and html.count('h("h2", {}, "Always review")') == 2
    # The top button follows the section: statements pages upload statements.
    assert 'id="top-upload"' in html and '"Upload bank & card statements" : "Upload invoices & receipts"' in html


def test_failed_uploads_can_be_selected_and_deleted():
    """Owner report 2026-12-15: failed rows had no tick box and could not be opened, so they could not be deleted."""
    html = open("app/static/app.html").read()
    assert 'if (selectable && (d.status === "done" || d.status === "failed")) { box' in html
    assert 'Delete this failed upload' in html


def test_a_failed_upload_can_be_deleted(env):
    from PIL import Image
    c = register(env)
    blank = io.BytesIO(); Image.new("L", (800, 1000), 255).save(blank, "PNG")
    assert c.post("/web/api/invoices", files={"file": ("blank.png", blank.getvalue(), "image/png")}).status_code == 422
    failed = c.get("/web/api/invoices", params={"status": "failed"}).json()["items"]
    assert [d["filename"] for d in failed] == ["blank.png"]
    assert c.post("/web/api/invoices/delete", json={"ids": [failed[0]["id"]]}).json()["deleted"] == 1
    assert c.get("/web/api/invoices", params={"status": "failed"}).json()["items"] == []


# ------------------------------------------------------------------ progress while a file is read (owner, 2026-12-15)

def test_upload_reports_which_page_is_being_read(env, monkeypatch):
    """The page shows 'Reading page 2 of 2': the reading thread updates the progress the page polls."""
    from app import main as core
    c = register(env)
    seen, real = [], core._ocr_image

    def watch(image):
        seen.append(dict(web._PROGRESS.get((1, "abcdefgh12"), {})))
        return real(image)
    monkeypatch.setattr(core, "_ocr_image", watch)
    r = c.post("/web/api/invoices", data={"progress_id": "abcdefgh12"},
               files={"file": ("two.pdf", _two_scanned_pages(), "application/pdf")})
    assert r.status_code == 200, r.text
    assert [(s.get("stage"), s.get("done"), s.get("total")) for s in seen] == [("reading", 0, 2), ("reading", 1, 2)]
    assert c.get("/web/api/progress/abcdefgh12").json() == {}       # cleared once the file is done


def test_progress_is_private_to_the_account(env):
    web._PROGRESS[(999, "abcdefgh12")] = {"stage": "reading", "done": 1, "total": 3}
    try:
        c = register(env)
        assert c.get("/web/api/progress/abcdefgh12").json() == {}
    finally:
        web._PROGRESS.pop((999, "abcdefgh12"), None)


def test_upload_without_a_progress_id_works_as_before(env):
    c = register(env)
    assert upload(c).status_code == 200 and web._PROGRESS == {}


def test_app_shows_a_progress_bar_and_a_short_large_files_list():
    html = (ROOT / "app/static/app.html").read_text()
    assert 'fd.append("progress_id", pid)' in html and '"/web/api/progress/" + pid' in html
    assert "Reading page ${p.done + 1} of ${p.total}" in html and '"Finishing up"' in html
    # A progress check still on its way when the upload ends must not turn "Done" back into "Reading"
    # (seen in a browser check: the row said "Reading… 120 s" after the file had finished).
    assert "if (stopped) return;" in html and html.count("stopped = true; clearTimeout(polling)") == 3
    # On a phone the row sits under the drop box: it is scrolled into view so the bar is seen.
    assert 'items[0].scrollIntoView({behavior: "smooth", block: "center"})' in html
    assert ".meter.busy span" in html                                   # moving bar while the total is unknown
    assert "Date.now() - Date.parse(j.finished_at) < 10 * 60 * 1000" in html   # finished files leave the list
    assert '"Hide")' in html
    assert '.top .long{display:none}.top .short{display:inline}' in html        # phone header fits


# Owner report 2026-12-15 (phone screenshot): a second file picked while the first was still being
# read failed with "Another file from this account is still being processed". The page now queues
# every upload one after another and asks /uploads/busy before sending, so it waits instead.
def test_the_page_can_ask_whether_a_file_is_being_read(env, monkeypatch):
    from app import main as core
    c = register(env)
    assert c.get("/web/api/uploads/busy").json() == {"busy": False}
    monkeypatch.setattr(core, "MAX_FILE_JOBS_PER_KEY", 0)       # as if a file were being read now
    assert c.get("/web/api/uploads/busy").json() == {"busy": True}
    refused = upload(c)
    assert refused.status_code == 429
    # The page recognises this refusal and sends the file again later instead of failing it.
    import re
    html = (ROOT / "app/static/app.html").read_text()
    pattern = re.search(r"const WAIT_AGAIN = /(.+?)/i;", html).group(1)
    assert re.search(pattern, refused.text, re.I)


def test_uploads_wait_their_turn_instead_of_failing():
    html = (ROOT / "app/static/app.html").read_text()
    assert "UPLOAD_CHAIN = UPLOAD_CHAIN.then(() => uploadOne(files[i], item, opts, batch))" in html
    assert 'await waitUntilFree(status, meter, prog);' in html and '"/web/api/uploads/busy"' in html
    assert "(err.status === 429 || err.status === 503) || !WAIT_AGAIN.test(err.message)" in html
    # Folder, currency and type are fixed when the files are picked, not when their turn comes.
    assert "const opts = {folder: UPLOAD_FOLDER, currency: UPLOAD_CURRENCY, direction: UPLOAD_DIRECTION};" in html
    assert 'if (opts.folder) fd.append("folder_id", opts.folder);' in html
    assert "Starts as soon as the file before it is done." in html
