"""Owner decisions of 2026-12-02: backups kept at most 90 days; uploads up to 25 MB and 50 PDF
pages (scanned pages: 15 since 2026-12-03). Each test failed before (12-month backups, 15 MB, 20 pages)."""
from __future__ import annotations

import io
import os
from datetime import datetime, timedelta, timezone

from reportlab.pdfgen import canvas

from app import backup
from tests.test_qa_addendum9 import api, invoice, pdf, send  # noqa: F401 (fixture)


def test_no_server_backup_older_than_90_days_survives(tmp_path):
    now = datetime(2026, 12, 2, 3, 0, tzinfo=timezone.utc)
    for days in (0, 1, 2, 10, 40, 80, 89, 95, 150, 300):
        stamp = (now - timedelta(days=days)).strftime("%Y%m%dT%H%M%S%fZ")
        (tmp_path / f"ramvora-{stamp}.sqlite3.gz.enc").write_bytes(b"x")
    removed = backup.prune_backups(tmp_path, now=now)
    kept_ages = sorted((now - backup._backup_time(p)).days for p in tmp_path.glob("ramvora-*.enc"))
    assert max(kept_ages) <= 90 and 0 in kept_ages
    assert len(removed) >= 3   # 95, 150 and 300 days old are gone


def test_the_newest_backup_is_kept_even_if_old(tmp_path):
    now = datetime(2026, 12, 2, tzinfo=timezone.utc)
    stamp = (now - timedelta(days=200)).strftime("%Y%m%dT%H%M%S%fZ")
    (tmp_path / f"ramvora-{stamp}.sqlite3.gz.enc").write_bytes(b"x")
    assert backup.prune_backups(tmp_path, now=now) == []


def test_fifty_page_text_pdf_is_accepted_and_51_refused(api):
    main, c, h, _ = api
    assert main.MAX_PDF_PAGES == 50 and main.MAX_OCR_PAGES == 15
    page = invoice("Acme Supplies LLC", "INV-9", "2026-03-15", "10.00", "1.50", "11.50", "USD")
    first, rest = page, [["Acme Supplies LLC   INVOICE INV-9 (continued)", f"Line {n}   1   1.00", f"Page {n + 2} of 50"] for n in range(49)]
    r = send(c, h, pdf(first, *rest))
    assert r.status_code == 200, r.text
    assert r.json()["source"]["pages"] == 50 and "invoices" not in r.json()
    assert send(c, h, pdf(first, *rest, rest[0])).status_code == 413


def test_upload_size_limit_is_25_mb(api):
    main, c, h, _ = api
    assert main.MAX_UPLOAD_BYTES == 25 * 1024 * 1024
    big = b"%PDF-1.4\n" + b"0" * (25 * 1024 * 1024 + 10)
    r = c.post("/v1/extract-file", headers=h, files={"file": ("big.pdf", big, "application/pdf")})
    assert r.status_code == 413


def test_upload_box_says_many_files_and_the_new_limits():
    html = open(os.path.join(os.path.dirname(__file__), "..", "app", "static", "app.html")).read()
    assert "Drop as many invoices and receipts as you like" in html and "up to 25 MB each" in html and "up to 50 pages per PDF" in html
