"""Large files read in the background (owner request 2026-12-03).

"I want to be able to upload large scanned PDF files like this with any amount, and you
automatically break it down in the background." Every test here failed before: a PDF over
15 scanned pages (or 50 pages) was refused and there was no background reading at all.
"""
from __future__ import annotations

import itertools
import os
import sqlite3

import pytest

from app import jobs
from tests.test_qa_addendum9 import api, used  # noqa: F401 (fixture)
from tests.test_receipt_scans import FUEL_STOP, HANDWRITTEN, NO_NUMBER, TAX_NOTE, _scan_pdf
from tests.test_web_app import env, register  # noqa: F401 (fixture)

RECEIPTS = [FUEL_STOP, TAX_NOTE, NO_NUMBER]


@pytest.fixture(autouse=True)
def storage_key(monkeypatch):
    monkeypatch.setenv("RESULTS_ENCRYPTION_KEY", "test-results-key-" + "x" * 32)


@pytest.fixture
def ocr(monkeypatch):
    """Fake page reader: page n of every file reads as texts[n-1] (in the order pages are read)."""
    import app.main as main
    monkeypatch.setattr(main, "_require_tesseract", lambda: None)
    state = {"texts": itertools.cycle(RECEIPTS)}

    def fake(image, *a, **k):
        value = next(state["texts"])
        if isinstance(value, Exception):
            raise value
        return value
    monkeypatch.setattr(main, "_ocr_image", fake)
    return state


def big(n):
    return _scan_pdf(n, size=(200, 280))


def send_job(c, headers, data, name="stack.pdf"):
    return c.post("/v1/invoices/jobs", headers=headers, files={"file": (name, data, "application/pdf")})


def test_a_40_page_scan_is_accepted_and_read_in_the_background(api, ocr):
    _m, c, h, key = api
    r = send_job(c, h, big(40))
    assert r.status_code == 202, r.text
    job = r.json()
    assert job["status"] == "queued" and job["pages_total"] == 40 and job["status_url"].endswith(job["id"])
    assert used(key) == 40                      # reserved up front: it never stops halfway for lack of pages
    jobs.run_until_idle()
    done = c.get(job["status_url"], headers=h).json()
    assert done["status"] == "done" and done["pages_read"] == 40
    assert done["invoices_found"] == 40 and len(done["invoices"]) == 40   # one receipt per page
    first = done["invoices"][0]
    assert first["status"] == "ok" and first["fields"]["invoice_number"] == "39056"
    assert first["page_start"] == first["page_end"] == 1
    assert used(key) == 40


def test_the_normal_upload_still_refuses_it_and_points_to_background_reading(api, ocr):
    _m, c, h, key = api
    r = c.post("/v1/extract-file", headers=h, files={"file": ("stack.pdf", big(16), "application/pdf")})
    assert r.status_code == 413 and "POST /v1/invoices/jobs" in r.text and "No pages were charged" in r.text
    assert used(key) == 0


def test_unreadable_pages_are_their_own_entry_and_given_back(api, ocr):
    _m, c, h, key = api
    from fastapi import HTTPException
    ocr["texts"] = iter([FUEL_STOP, HANDWRITTEN, TAX_NOTE, HTTPException(408, "slow"), NO_NUMBER] + RECEIPTS * 10)
    job = send_job(c, h, big(20)).json()
    jobs.run_until_idle()
    done = c.get(job["status_url"], headers=h).json()
    statuses = [(e["page_start"], e["status"]) for e in done["invoices"][:5]]
    assert statuses == [(1, "ok"), (2, "unreadable"), (3, "ok"), (4, "unreadable"), (5, "ok")]
    assert "Not charged" in done["invoices"][1]["error"] and "took too long" in done["invoices"][3]["error"]
    assert done["unreadable"] == 2 and done["pages_charged"] == 18 and used(key) == 18


def test_results_appear_while_the_rest_is_still_being_read(api, ocr):
    _m, c, h, _key = api
    job = send_job(c, h, big(20)).json()
    assert jobs.run_once(max_pages=4, wait_for_foreground=False)
    mid = c.get(job["status_url"], headers=h).json()
    assert mid["status"] == "queued" and mid["pages_read"] == 4
    assert len(mid["invoices"]) == 3            # the 4th may still continue on page 5
    jobs.run_until_idle()
    assert len(c.get(job["status_url"], headers=h).json()["invoices"]) == 20


def test_cutting_in_turns_gives_the_same_invoices_as_reading_the_file_at_once():
    """Multi-page invoices across a turn boundary stay in one piece."""
    from app.bundles import split_pages
    from app.extraction import extract_invoice_fields
    from tests.test_qa_addendum9 import A, B
    a, b = "\n".join(A), "\n".join(B)
    texts = [a, "Item continued (continued)\nMore lines here 10.00", b, FUEL_STOP, "(continued) page", TAX_NOTE]
    whole = split_pages(texts, extract_invoice_fields).ranges
    # restart at each boundary of the whole-file split: the rest is cut the same way
    for start, _end in whole:
        rest = split_pages(texts[start - 1:], extract_invoice_fields).ranges
        assert [(x + start - 1, y + start - 1) for x, y in rest] == [r for r in whole if r[0] >= start]


def test_a_restart_mid_file_carries_on_where_it_stopped(api, ocr):
    _m, c, h, _key = api
    job = send_job(c, h, big(12)).json()
    jobs.run_once(max_pages=5, wait_for_foreground=False)
    with sqlite3.connect(os.environ["DATABASE_PATH"]) as conn:   # the server died while reading it
        conn.execute("UPDATE background_jobs SET status='running', lease_until='2000-01-01T00:00:00+00:00' WHERE id=?",
                     (job["id"],))
    jobs.run_until_idle()
    done = c.get(job["status_url"], headers=h).json()
    assert done["status"] == "done" and done["pages_read"] == 12 and len(done["invoices"]) == 12
    assert [e["page_start"] for e in done["invoices"]] == list(range(1, 13))   # nothing read twice or lost


def test_cancel_keeps_what_was_found_and_gives_back_the_rest(api, ocr):
    _m, c, h, key = api
    job = send_job(c, h, big(30)).json()
    jobs.run_once(max_pages=6, wait_for_foreground=False)
    r = c.delete(job["status_url"], headers=h)
    assert r.status_code == 200 and r.json()["status"] == "cancelled"
    done = c.get(job["status_url"], headers=h).json()
    assert done["status"] == "cancelled" and len(done["invoices"]) == 5
    assert used(key) == 5
    assert not os.path.exists(jobs._job_path(job["id"]))


def test_not_enough_pages_left_is_refused_before_anything_is_read(tmp_path, monkeypatch, ocr):
    monkeypatch.setenv("DATABASE_PATH", str(tmp_path / "q.db"))
    from fastapi.testclient import TestClient
    import app.main as main
    from app.security import create_api_key, key_usage
    with TestClient(main.app) as c:
        key, meta = create_api_key("small", 10)
        r = send_job(c, {"Authorization": f"Bearer {key}"}, big(25))
        assert r.status_code == 429 and "25 pages" in r.text and "10 pages left" in r.text
        assert key_usage(meta["id"], 10)["used"] == 0
    assert not os.listdir(jobs.jobs_dir())


def test_page_and_size_limits(api, ocr, monkeypatch):
    _m, c, h, key = api
    monkeypatch.setattr(jobs, "MAX_JOB_PAGES", 30)
    r = send_job(c, h, big(31))
    assert r.status_code == 413 and "up to 30" in r.text and used(key) == 0
    assert c.post("/v1/invoices/jobs", headers=h, files={"file": ("a.png", b"x", "image/png")}).status_code == 415
    assert c.post("/v1/invoices/jobs", headers=h, files={"file": ("a.pdf", b"hello", "application/pdf")}).status_code == 400
    assert not os.listdir(jobs.jobs_dir())


def test_three_files_at_a_time_per_account(api, ocr):
    _m, c, h, _key = api
    for _ in range(3):
        assert send_job(c, h, big(16)).status_code == 202
    r = send_job(c, h, big(16))
    assert r.status_code == 429 and "Wait for one to finish" in r.text


def test_files_take_turns(api, ocr):
    _m, c, h, _key = api
    a = send_job(c, h, big(20)).json()
    b = send_job(c, h, big(20)).json()
    jobs.run_once(wait_for_foreground=False)
    jobs.run_once(wait_for_foreground=False)
    ra, rb = (c.get(x["status_url"], headers=h).json() for x in (a, b))
    assert ra["pages_read"] == jobs.JOB_SLICE_PAGES and rb["pages_read"] == jobs.JOB_SLICE_PAGES


def test_normal_uploads_come_first(monkeypatch):
    import app.main as main
    checks = []
    monkeypatch.setattr(main, "_FILE_JOBS_BY_KEY", {7: 1})

    def fake_sleep(s):
        checks.append(s)
        main._FILE_JOBS_BY_KEY.clear()          # the normal upload finished
    monkeypatch.setattr(jobs.time, "sleep", fake_sleep)
    assert jobs._foreground_busy()
    # the wait loop used before every page
    waited = 0.0
    while jobs._foreground_busy() and waited < 300:
        jobs.time.sleep(0.5)
        waited += 0.5
    assert checks == [0.5] and not jobs._foreground_busy()


def test_stored_file_and_page_texts_are_encrypted_and_removed_when_done(api, ocr):
    _m, c, h, _key = api
    job = send_job(c, h, big(16)).json()
    with open(jobs._job_path(job["id"]), "rb") as fh:
        stored = fh.read()
    assert b"%PDF" not in stored
    jobs.run_once(max_pages=3, wait_for_foreground=False)
    with sqlite3.connect(os.environ["DATABASE_PATH"]) as conn:
        texts = [t for (t,) in conn.execute("SELECT text_enc FROM background_job_pages")]
        names = [n for (n,) in conn.execute("SELECT filename_enc FROM background_jobs")]
    assert texts and all("39056" not in t and "Northway" not in t for t in texts)
    assert names and "stack" not in names[0]
    jobs.run_until_idle()
    assert not os.path.exists(jobs._job_path(job["id"]))
    with sqlite3.connect(os.environ["DATABASE_PATH"]) as conn:
        assert conn.execute("SELECT COUNT(*) FROM background_job_pages").fetchone()[0] == 0


def test_another_account_cannot_see_or_cancel_it(api, ocr):
    _m, c, h, _key = api
    from app.security import create_api_key
    job = send_job(c, h, big(16)).json()
    other, _ = create_api_key("other", 500)
    oh = {"Authorization": f"Bearer {other}"}
    assert c.get(job["status_url"], headers=oh).status_code == 404
    assert c.delete(job["status_url"], headers=oh).status_code == 404
    assert c.get("/v1/invoices/jobs", headers=oh).json()["items"] == []


def test_a_long_text_pdf_over_50_pages_works_too(api, ocr):
    from reportlab.pdfgen import canvas
    import io
    _m, c, h, key = api
    buf = io.BytesIO()
    cv = canvas.Canvas(buf)
    for n in range(60):
        cv.drawString(72, 720, f"ACME Supplies Ltd   Invoice No: T-{n:04d}   Date: 2026-04-01")
        cv.drawString(72, 700, f"Total: {100 + n}.00 USD")
        cv.showPage()
    cv.save()
    job = send_job(c, h, buf.getvalue()).json()
    jobs.run_until_idle()
    done = c.get(job["status_url"], headers=h).json()
    assert done["status"] == "done" and done["invoices_found"] == 60 and used(key) == 60


def test_the_store_can_be_read_back_exactly():
    import io
    from app.security import init_db
    init_db()
    data = os.urandom(3 * jobs._CHUNK + 12345)
    jobs.store_file("ab" * 16, io.BytesIO(data))
    reader = jobs.EncryptedReader(jobs._job_path("ab" * 16))
    assert reader.seek(0, io.SEEK_END) == len(data)
    for pos, n in ((0, 10), (jobs._CHUNK - 5, 20), (2 * jobs._CHUNK + 7, jobs._CHUNK + 100), (len(data) - 3, 50)):
        reader.seek(pos)
        assert reader.read(n) == data[pos:pos + n]
    reader.close()


# ---- website ------------------------------------------------------------------------------------------

def web_upload(c, data, path="/web/api/invoices", folder_id=None, name="stack.pdf"):
    return c.post(path, files={"file": (name, data, "application/pdf")},
                  data={"folder_id": folder_id} if folder_id else {})


def test_website_upload_of_a_big_scan_switches_to_background_reading(env, ocr):
    c = register(env)
    fo = c.post("/web/api/folders", json={"name": "Client A"}).json()
    r = web_upload(c, big(18), folder_id=fo["id"])
    assert r.status_code == 200, r.text
    job = r.json()["job"]
    assert job["status"] == "queued" and job["pages_total"] == 18
    assert c.get("/web/api/jobs").json()["items"][0]["id"] == job["id"]
    jobs.run_until_idle()
    rows = c.get("/web/api/invoices", params={"job": job["id"], "limit": 100}).json()
    assert rows["total"] == 18 and all(d["folder_id"] == fo["id"] for d in rows["items"])
    d = c.get(f"/web/api/invoices/{rows['items'][0]['id']}").json()   # page 1 is listed first
    assert d["page_start"] == 1 and d["bundle_count"] == 18 and d["original"]["type"] == "application/pdf"
    prev = c.get(f"/web/api/invoices/{d['id']}/preview?page=1")
    assert prev.status_code == 200 and prev.headers["x-page-count"] == "1"   # its own page only
    assert c.get("/web/api/jobs").json()["items"][0]["status"] == "done"


def test_a_large_files_invoices_are_listed_in_page_order(env, ocr):
    # Owner report 2026-12-12: "when i click the next arrow ... to me its going backwards". The list
    # showed a large file's last page at the top, while Next on the invoice page goes to the next
    # page of the file. Now a file's invoices are listed page 1 first, the newest upload still on top.
    c = register(env)
    job = web_upload(c, big(18)).json()["job"]
    jobs.run_until_idle()
    later = web_upload(c, big(1), name="later.pdf")
    assert later.status_code == 200, later.text
    items = c.get("/web/api/invoices", params={"limit": 100}).json()["items"]
    assert items[0]["filename"] == "later.pdf"                 # the newest upload stays on top
    assert [d["job_id"] for d in items[1:]] == [job["id"]] * 18
    assert [d["page_start"] for d in items[1:]] == list(range(1, 19))
    one = c.get(f"/web/api/invoices/{items[1]['id']}").json()
    assert [s["id"] for s in one["file_invoices"]] == [d["id"] for d in items[1:]]   # "Next" walks down the list


def test_website_small_files_are_unchanged(env, ocr):
    c = register(env)
    r = web_upload(c, big(3))
    assert r.status_code == 200 and "job" not in r.json() and r.json()["bundle"]


def test_website_large_file_route_and_cancel(env, ocr):
    c = register(env)
    job = web_upload(c, big(10), path="/web/api/jobs").json()["job"]
    r = c.post(f"/web/api/jobs/{job['id']}/cancel")
    assert r.status_code == 200 and r.json()["job"]["status"] == "cancelled"
    other = register(env, "other@corp.test")
    assert other.post(f"/web/api/jobs/{job['id']}/cancel").status_code == 404


def test_deleting_the_account_removes_background_files(env, ocr):
    from tests.test_web_app import PASSWORD
    c = register(env)
    job = web_upload(c, big(18)).json()["job"]
    assert os.path.exists(jobs._job_path(job["id"]))
    assert c.post("/web/api/account/delete", json={"password": PASSWORD, "confirm": "DELETE"}).status_code == 200
    assert not os.path.exists(jobs._job_path(job["id"]))
    with sqlite3.connect(os.environ["DATABASE_PATH"]) as conn:
        assert conn.execute("SELECT COUNT(*) FROM background_jobs").fetchone()[0] == 0


def test_large_bodies_are_allowed_only_on_the_background_routes():
    import app.main as main
    assert main._is_job_upload_path("/v1/invoices/jobs") and main._is_job_upload_path("/web/api/jobs")
    assert not main._is_job_upload_path("/v1/extract-file") and not main._is_job_upload_path("/web/api/invoices")


# --- Recheck 17 findings -----------------------------------------------------------

def _capture_done_email(monkeypatch, env):
    import app.accounts as accounts_mod
    import app.email_delivery as email_mod
    for name in ("APP_BASE_URL", "PUBLIC_BASE_URL", "RENDER_EXTERNAL_URL"):
        monkeypatch.delenv(name, raising=False)
    monkeypatch.setenv("RESEND_API_KEY", "re_test")
    monkeypatch.setenv("FROM_EMAIL", "no-reply@example.test")
    for k, v in env.items():
        monkeypatch.setenv(k, v)
    monkeypatch.setattr(accounts_mod, "get_user", lambda uid: {"email": "a@example.test", "email_verified_at": "x"})
    sent = []
    monkeypatch.setattr(email_mod, "send_email", lambda *a, **k: sent.append(a))
    jobs._email_done({"user_id": 1, "invoices": 17, "unreadable": 1, "pages_total": 18})
    assert len(sent) == 1
    return sent[0]


def test_done_email_link_includes_the_site_address(monkeypatch):
    # Staging sent href="/app#invoices", which does nothing when clicked in an inbox.
    _to, _subject, text, _title, body = _capture_done_email(monkeypatch, {"RENDER_EXTERNAL_URL": "https://ramvora.example.test"})
    assert 'href="https://ramvora.example.test/app#invoices"' in body
    assert "https://ramvora.example.test/app#invoices" in text
    assert "page group" not in text


def test_done_email_without_a_known_address_has_no_broken_link(monkeypatch):
    _to, _subject, text, _title, body = _capture_done_email(monkeypatch, {})
    assert 'href="/' not in body and "href" not in body
    assert "Sign in to RAMVORA" in text


def test_upload_page_does_not_keep_saying_reading_after_a_file_ends():
    # The upload list line is never updated, so it must not claim the file is still being read,
    # and the "pages left" figure is refreshed when a background file finishes or is stopped.
    from pathlib import Path
    html = (Path(__file__).resolve().parents[1] / "app" / "static" / "app.html").read_text()
    assert "`Reading in the background ·" not in html
    start = html.index("async function refreshJobs()")
    assert "loadMe()" in html[start:html.index("function jobsCard()")]



def test_the_progress_line_shows_only_while_a_file_is_read():
    # Owner request 2026-12-11: "i just dont want to see the upload blue line ... i dont want anything
    # to be deleted". Finished files keep their card, numbers and "Show these invoices"; no bar.
    from pathlib import Path
    html = (Path(__file__).resolve().parents[1] / "app" / "static" / "app.html").read_text()
    assert 'active ? h("div", {class: "meter", style: "flex-basis:100%"}' in html
    # Owner request 2026-12-15: finished uploads should not pile up in "Large files". Only files being
    # read, plus ones finished in the last 10 minutes (each with "Hide"). Nothing is deleted: the
    # invoices stay in "Invoices & receipts".
    assert "const recent = data.items.filter(fresh).slice(0, 8);" in html and "rv-hidden-jobs" in html
