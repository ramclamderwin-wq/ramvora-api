"""Long bank statements are read in the background with progress instead of being refused (owner
request 2026-12-08: "accept any amount of pages, show progress, don't stop the customer").
Made-up statements only."""
from __future__ import annotations

import io
import threading
from decimal import Decimal

import pytest
from reportlab.lib.pagesizes import letter
from reportlab.pdfgen import canvas

from app import bank_statements, statement_jobs
from app import main as core
from tests.test_saved_statements import on  # noqa: F401 (fixture)
from tests.test_web_app import env, register  # noqa: F401 (fixture)


def long_statement(pages: int, rows_per_page: int = 3, blank_last: bool = False) -> tuple[bytes, Decimal, int]:
    """A made-up statement with one header per page, a few rows each, and an ending balance."""
    buf = io.BytesIO(); c = canvas.Canvas(buf, pagesize=letter)
    bal = Decimal("1000.00"); n = 0
    for p in range(pages):
        c.setFont("Helvetica", 9)
        c.drawString(50, 750, "Example Bank  ·  Business Checking  ·  USD")
        for x, t in ((50, "Date"), (120, "Description"), (350, "Withdrawals"), (440, "Deposits"), (520, "Balance")):
            c.drawString(x, 720, t)
        y = 700
        if p == 0:
            c.drawString(120, y, "Beginning Balance"); c.drawRightString(560, y, f"{bal:,.2f}"); y -= 15
        if not (blank_last and p == pages - 1):
            for r in range(rows_per_page):
                amt = Decimal("10.00") + r
                bal -= amt; n += 1
                c.drawString(50, y, f"11/{(p % 28) + 1:02d}/2026"); c.drawString(120, y, f"CARD PURCHASE SHOP {p}-{r}")
                c.drawRightString(400, y, f"{amt:,.2f}"); c.drawRightString(560, y, f"{bal:,.2f}"); y -= 15
        if p == pages - 1:
            c.drawString(120, y - 5, "Ending Balance"); c.drawRightString(560, y - 5, f"{bal:,.2f}")
        c.drawString(50, 40, f"Page {p + 1} of {pages}")
        c.showPage()
    c.save()
    return buf.getvalue(), bal, n


def send(c, data, name="long.pdf", folder_id=""):
    return c.post("/web/api/statements/read", data={"folder_id": folder_id}, files={"file": (name, data, "application/pdf")})


@pytest.fixture
def roomy(on, monkeypatch):
    monkeypatch.setenv("PLAN_FREE_MONTHLY_LIMIT", "1000")
    return on


def used(c):
    return c.get("/web/api/me").json()["usage"]["used"]


def test_a_statement_over_the_page_limit_is_read_in_the_background_and_saved(roomy):
    c = register(roomy)
    data, closing, rows = long_statement(core.MAX_PDF_PAGES + 10)
    r = send(c, data)
    assert r.status_code == 200, r.text
    job = r.json()["job"]
    assert job["pages_total"] == core.MAX_PDF_PAGES + 10 and job["status"] in ("queued", "reading", "done")
    statement_jobs.wait_idle()
    done = c.get(f"/web/api/statements/jobs/{job['id']}").json()
    assert done["status"] == "done" and done["pages_done"] == done["pages_total"]
    st = c.get(f"/web/api/statements/{done['statement_id']}").json()["statement"]
    assert len(st["transactions"]) == rows and st["closing_balance"] == f"{closing:.2f}"
    assert st["check"]["balance_matches"] is True
    assert used(c) == core.MAX_PDF_PAGES + 10                      # charged once it was saved
    assert [j["id"] for j in c.get("/web/api/statements/jobs").json()["items"]] == [job["id"]]
    # Another account cannot see the job.
    other = register(roomy, email="other@acme.test")
    assert other.get(f"/web/api/statements/jobs/{job['id']}").status_code == 404
    assert other.get("/web/api/statements/jobs").json()["items"] == []


def test_short_statements_are_still_read_while_you_wait(roomy):
    c = register(roomy)
    data, _, rows = long_statement(3)
    st = send(c, data).json()
    assert "job" not in st and len(st["transactions"]) == rows


def test_not_enough_pages_left_is_refused_up_front_and_nothing_is_charged(on, monkeypatch):
    monkeypatch.setenv("PLAN_FREE_MONTHLY_LIMIT", "20")            # fewer pages left than the file has
    c = register(on)
    r = send(c, long_statement(core.MAX_PDF_PAGES + 1)[0])
    assert r.status_code == 429 and r.json()["error"]["code"] == "quota_exceeded"
    assert "No pages were charged" in r.json()["error"]["message"] and used(c) == 0


def test_a_file_with_no_transactions_fails_without_charging(roomy):
    c = register(roomy)
    buf = io.BytesIO(); cv = canvas.Canvas(buf, pagesize=letter)
    for p in range(core.MAX_PDF_PAGES + 2):
        cv.drawString(50, 700, f"Terms and conditions, page {p + 1}, nothing else here at all."); cv.showPage()
    cv.save()
    job = send(c, buf.getvalue()).json()["job"]
    statement_jobs.wait_idle()
    done = c.get(f"/web/api/statements/jobs/{job['id']}").json()
    assert done["status"] == "failed" and "No transactions" in done["error"] and used(c) == 0


def test_stopping_a_long_statement_charges_nothing(roomy, monkeypatch):
    c = register(roomy)
    gate = threading.Event()
    real = bank_statements.read_pdf

    def slow(*a, **kw):
        progress = kw["progress"]
        kw["progress"] = lambda d, t: (progress(d, t), gate.wait(5))
        return real(*a, **kw)
    monkeypatch.setattr(bank_statements, "read_pdf", slow)
    job = send(c, long_statement(core.MAX_PDF_PAGES + 5)[0]).json()["job"]
    stopped = c.post(f"/web/api/statements/jobs/{job['id']}/cancel").json()
    gate.set()
    statement_jobs.wait_idle()
    final = c.get(f"/web/api/statements/jobs/{job['id']}").json()
    assert stopped["id"] == job["id"] and final["status"] == "cancelled" and used(c) == 0
    assert c.get("/web/api/statements").json()["total"] == 0


def test_the_reader_reports_progress_page_by_page():
    data, _, _ = long_statement(4)
    seen = []
    bank_statements.read_pdf(data, max_pages=10, max_scanned=0, lock=threading.Lock(), render_scan=None,
                             ocr_words=None, progress=lambda d, t: seen.append((d, t)))
    assert seen == [(1, 4), (2, 4), (3, 4), (4, 4)]


def test_the_upload_page_shows_progress_instead_of_the_developer_message():
    page = open("app/static/app.html", encoding="utf-8").read()
    assert "x.upload.onprogress" in page and "Reading page ${fmt(j.pages_done)} of ${fmt(j.pages_total)}" in page
    assert 'apiUpload("/web/api/statements/read"' in page
