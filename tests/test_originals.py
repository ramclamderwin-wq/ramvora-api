"""Owner decision 2026-11-30: web-app uploads keep the original file (encrypted) so customers
can look at it again next to the result; it is deleted with the result."""
from __future__ import annotations

import io
import os
import sqlite3
from datetime import datetime, timedelta, timezone

from PIL import Image

from app import invoice_store
from app.security import _connect
from tests.test_web_app import PASSWORD, env, pdf_bytes, register, upload  # noqa: F401 (fixture)


def files_on_disk():
    folder = invoice_store.originals_dir()
    return sorted(os.listdir(folder)) if os.path.isdir(folder) else []


def test_original_is_kept_encrypted_and_only_its_owner_can_see_it(env):
    c = register(env)
    sent = pdf_bytes()
    doc = c.post("/web/api/invoices", files={"file": ("acme.pdf", sent, "application/pdf")}).json()
    assert doc["original"] == {"type": "application/pdf", "bytes": len(sent)}
    # On disk it is ciphertext: neither the PDF header nor the supplier name is readable.
    stored = open(os.path.join(invoice_store.originals_dir(), doc["id"] + ".bin"), "rb").read()
    assert b"%PDF" not in stored and b"Acme" not in stored
    # The owner gets back the exact bytes and a page picture.
    r = c.get(f"/web/api/invoices/{doc['id']}/original")
    assert r.status_code == 200 and r.content == sent and r.headers["content-type"] == "application/pdf"
    assert "attachment" in r.headers["content-disposition"]
    p = c.get(f"/web/api/invoices/{doc['id']}/preview")
    assert p.status_code == 200 and p.headers["content-type"] == "image/jpeg" and p.headers["x-page-count"] == "1"
    assert Image.open(io.BytesIO(p.content)).size[0] > 500
    # Another account (and a signed-out visitor) gets nothing.
    other = register(env, "other@corp.test")
    assert other.get(f"/web/api/invoices/{doc['id']}/original").status_code == 404
    assert other.get(f"/web/api/invoices/{doc['id']}/preview").status_code == 404
    from fastapi.testclient import TestClient
    from app.main import app
    assert TestClient(app).get(f"/web/api/invoices/{doc['id']}/original").status_code == 401


def test_photo_preview_and_download(env):
    c = register(env)
    buf = io.BytesIO()
    img = Image.new("RGB", (900, 600), "white")
    from PIL import ImageDraw, ImageFont
    d = ImageDraw.Draw(img); f = ImageFont.truetype("/usr/share/fonts/truetype/dejavu/DejaVuSans.ttf", 30)
    for i, t in enumerate(["Acme Supplies LLC", "Invoice No: INV-77", "Date: 2026-03-15", "Total Due: USD 108.25"]):
        d.text((40, 40 + i * 60), t, font=f, fill="black")
    img.save(buf, "JPEG")
    r = c.post("/web/api/invoices", files={"file": ("photo.jpg", buf.getvalue(), "image/jpeg")})
    assert r.status_code == 200, r.text
    doc = r.json()
    assert doc["original"]["type"] == "image/jpeg"
    assert c.get(f"/web/api/invoices/{doc['id']}/original").content == buf.getvalue()
    assert c.get(f"/web/api/invoices/{doc['id']}/preview").headers["content-type"] == "image/jpeg"
    assert c.get(f"/web/api/invoices/{doc['id']}/preview", params={"page": 2}).status_code == 404


def test_deleting_a_result_deletes_its_original(env):
    c = register(env)
    a, b = upload(c).json(), upload(c, name="second.pdf").json()
    assert files_on_disk() == sorted([a["id"] + ".bin", b["id"] + ".bin"])
    assert c.post("/web/api/invoices/delete", json={"ids": [a["id"]]}).json()["deleted"] == 1
    assert files_on_disk() == [b["id"] + ".bin"]
    c.post("/web/api/invoices/delete", json={"all": True})
    assert files_on_disk() == []


def test_deleting_the_account_deletes_every_original(env):
    c = register(env, "gone@away.test")
    upload(c); upload(c)
    assert len(files_on_disk()) == 2
    assert c.post("/web/api/account/delete", json={"password": PASSWORD, "confirm": "DELETE"}).status_code == 200
    assert files_on_disk() == []


def test_originals_expire_with_their_result_and_orphans_are_swept(env):
    c = register(env)
    doc = upload(c).json()
    keep = upload(c, name="keep.pdf").json()
    past = (datetime.now(timezone.utc) - timedelta(days=1)).isoformat()
    with _connect() as conn:
        conn.execute("UPDATE invoice_documents SET expires_at=? WHERE id=?", (past, doc["id"]))
    # Past its date it is refused at once, before the clean-up has run.
    assert c.get(f"/web/api/invoices/{doc['id']}/original").status_code == 404
    open(os.path.join(invoice_store.originals_dir(), "ab" * 16 + ".bin"), "wb").write(b"left behind")
    out = invoice_store.purge_expired()
    assert out["original_files"] == 2
    assert files_on_disk() == [keep["id"] + ".bin"]


def test_api_uploads_never_keep_files(env, monkeypatch):
    from app.security import create_api_key
    key, _ = create_api_key("api-only", 50)
    r = env.client.post("/v1/extract-file", headers={"Authorization": f"Bearer {key}"},
                        files={"file": ("a.pdf", pdf_bytes(), "application/pdf")})
    assert r.status_code == 200 and files_on_disk() == []


def test_multi_page_pdf_preview_pages(env):
    import io as _io
    from reportlab.pdfgen import canvas
    buf = _io.BytesIO(); cv = canvas.Canvas(buf)
    for page in range(3):
        cv.drawString(50, 760, "Acme Supplies LLC"); cv.drawString(50, 740, "Invoice No: INV-7")  # one 3-page invoice (different numbers = 3 invoices, addendum 9)
        cv.drawString(50, 720, "Total Due: USD 10.00"); cv.showPage()
    cv.save()
    c = register(env)
    doc = c.post("/web/api/invoices", files={"file": ("three.pdf", buf.getvalue(), "application/pdf")}).json()
    assert doc["pages"] == 3
    for page in (1, 2, 3):
        r = c.get(f"/web/api/invoices/{doc['id']}/preview", params={"page": page})
        assert r.status_code == 200 and r.headers["x-page-count"] == "3"
    assert c.get(f"/web/api/invoices/{doc['id']}/preview", params={"page": 4}).status_code == 404


def test_full_disk_or_switch_off_never_fails_the_upload(env, monkeypatch):
    c = register(env)
    monkeypatch.setenv("ORIGINALS_MIN_FREE_MB", str(10 ** 9))       # pretend the disk is full
    r = upload(c)
    assert r.status_code == 200 and r.json()["original"] is None and files_on_disk() == []
    monkeypatch.setenv("ORIGINALS_MIN_FREE_MB", "0")
    monkeypatch.setenv("KEEP_ORIGINAL_FILES", "0")
    r = upload(c)
    assert r.status_code == 200 and r.json()["original"] is None
    assert c.get(f"/web/api/invoices/{r.json()['id']}/preview").status_code == 404


def test_older_database_gains_the_new_columns(tmp_path, monkeypatch):
    db = tmp_path / "old.db"
    with sqlite3.connect(db) as conn:
        conn.execute("""CREATE TABLE invoice_documents (id TEXT PRIMARY KEY, account_id INTEGER NOT NULL, user_id INTEGER,
            source TEXT NOT NULL, status TEXT NOT NULL, pages INTEGER NOT NULL DEFAULT 0, review_count INTEGER NOT NULL DEFAULT 0,
            created_at TEXT NOT NULL, completed_at TEXT, expires_at TEXT NOT NULL, summary_enc TEXT, result_enc TEXT, error TEXT)""")
        conn.execute("INSERT INTO invoice_documents(id,account_id,source,status,created_at,expires_at) VALUES ('x',1,'web','done','t','t')")
    monkeypatch.setenv("DATABASE_PATH", str(db))
    from app.security import init_db
    init_db()
    with sqlite3.connect(db) as conn:
        cols = {r[1] for r in conn.execute("PRAGMA table_info(invoice_documents)")}
        assert {"original_type", "original_bytes"} <= cols
        assert conn.execute("SELECT COUNT(*) FROM invoice_documents").fetchone()[0] == 1


def test_pages_and_previews_are_never_served_from_a_stale_cache(env):
    """QA addendum 3: after a deploy browsers showed the old /app (old privacy text), and a
    preview stayed viewable from the browser cache after signing out."""
    from fastapi.testclient import TestClient
    from app.main import app
    anon = TestClient(app)
    for path in ("/app", "/", "/pricing", "/signup", "/login"):
        r = anon.get(path, headers={"Accept": "text/html"})
        assert r.status_code == 200 and "no-cache" in r.headers["cache-control"] or "no-store" in r.headers["cache-control"], path
    c = register(env)
    doc = upload(c).json()
    assert "no-store" in c.get(f"/web/api/invoices/{doc['id']}/preview").headers["cache-control"]


def test_back_button_never_shows_an_old_snapshot_of_the_app(env):
    """Staging test 2026-12-01: after the Stripe portal, the browser's Back button restored an
    hour-old snapshot of /app (plan "Professional" while Stripe had Business). The page must
    reload itself when it is restored from the back/forward cache."""
    from fastapi.testclient import TestClient
    from app.main import app
    html = TestClient(app).get("/app", headers={"Accept": "text/html"}).text
    assert 'addEventListener("pageshow"' in html and "e.persisted" in html and "location.reload()" in html
