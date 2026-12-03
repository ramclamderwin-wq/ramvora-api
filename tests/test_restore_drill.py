"""Disaster-recovery drill (staging step 3, 1 Dec 2026): a web customer with saved invoices
loses the whole server disk; the encrypted backup is restored onto a fresh disk and the
customer signs in and finds everything a backup is meant to hold.

Original upload files are deliberately NOT in backups (PRIVACY_DRAFT: a deleted file cannot
come back from a backup), so after a restore the results are there and the original
download/preview says plainly that the file is gone instead of failing."""
from __future__ import annotations

import os
import shutil

from cryptography.fernet import Fernet
from fastapi.testclient import TestClient

from app import backup, invoice_store
from app.main import app
from tests.test_web_app import PASSWORD, env, register, upload  # noqa: F401 (fixture)


def test_full_disk_loss_restore_drill(env, tmp_path, monkeypatch):
    monkeypatch.setenv("BACKUP_ENCRYPTION_KEY", Fernet.generate_key().decode())
    monkeypatch.setenv("BACKUP_DIR", str(tmp_path / "offsite"))
    c = register(env)
    doc = upload(c).json()
    before_list = c.get("/web/api/invoices").json()
    before_doc = c.get(f"/web/api/invoices/{doc['id']}").json()
    before_me = c.get("/web/api/me").json()
    assert before_doc["original"]

    result = backup.run_backup()                      # the scheduled job
    live_db = os.environ["DATABASE_PATH"]
    # Disaster: the whole disk is gone (database, WAL files, originals).
    for suffix in ("", "-wal", "-shm"):
        if os.path.exists(live_db + suffix):
            os.remove(live_db + suffix)
    shutil.rmtree(invoice_store.originals_dir(), ignore_errors=True)

    # Restore from the off-site copy onto a fresh, empty disk.
    backup.restore_backup(result.path, live_db)

    fresh = TestClient(app)
    r = fresh.post("/web/api/login", json={"email": "owner@acme.test", "password": PASSWORD})
    assert r.status_code == 200, r.text
    fresh.headers["X-CSRF-Token"] = r.json()["csrf"]
    me = fresh.get("/web/api/me").json()
    assert me["account"]["plan"] == before_me["account"]["plan"]
    assert me["usage"]["used"] == before_me["usage"]["used"] == 1
    strip = lambda listing: [{k: v for k, v in d.items() if k != "original"} for d in listing["items"]]
    after_list = fresh.get("/web/api/invoices").json()
    assert strip(after_list) == strip(before_list) and after_list["total"] == before_list["total"] == 1
    after_doc = fresh.get(f"/web/api/invoices/{doc['id']}").json()
    # Encrypted results decrypt after the restore, identical to before.
    for k in ("result", "supplier_name", "invoice_number", "invoice_date", "total", "currency"):
        assert after_doc[k] == before_doc[k], k
    assert after_doc["result"]
    # Originals are not in backups: the app says so instead of offering a broken file.
    assert after_doc["original"] is None
    gone = fresh.get(f"/web/api/invoices/{doc['id']}/original")
    assert gone.status_code == 404
    # New uploads work on the restored server.
    assert upload(fresh).status_code == 200
