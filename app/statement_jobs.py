"""Long bank statements read in the background (owner request 2026-12-08: "accept any amount of
pages and show progress without stopping the customer").

A statement over the normal limits (more than ``MAX_PDF_PAGES`` pages, or more scanned pages than
``MAX_OCR_PAGES``) is no longer refused. The website gets a job id straight away and shows
"Reading page X of Y" while a background thread reads it one page at a time; the customer can keep
using the site, and the finished statement is saved in their folder like any other.

* One long statement is read at a time (others wait their turn), and the thread steps aside while a
  customer's normal upload is being read, so short files stay fast.
* Pages are checked against the plan when the file is accepted, and charged only when the statement
  is saved. If the server restarts halfway the job is lost, nothing is charged, and the page tells the
  customer to upload it again.
* Progress lives in memory (this service runs as one process). Finished jobs are forgotten after a day.
"""
from __future__ import annotations

import logging
import os
import threading
import time
import uuid
from datetime import datetime, timedelta, timezone
from typing import Any

logger = logging.getLogger("invoice_api")

MAX_STATEMENT_JOB_PAGES = int(os.getenv("MAX_STATEMENT_JOB_PAGES", "5000"))
MAX_STATEMENT_JOB_SCANNED = int(os.getenv("MAX_STATEMENT_JOB_SCANNED", "500"))
MAX_STATEMENT_JOB_BYTES = int(os.getenv("MAX_STATEMENT_JOB_BYTES", str(200 * 1024 * 1024)))
MAX_ACTIVE_PER_ACCOUNT = int(os.getenv("MAX_ACTIVE_STATEMENT_JOBS", "3"))
KEEP_FINISHED = timedelta(days=1)
ACTIVE = ("queued", "reading")

_JOBS: dict[str, dict[str, Any]] = {}
_LOCK = threading.Lock()
_ONE_AT_A_TIME = threading.Semaphore(1)


class StatementJobError(Exception):
    def __init__(self, status: int, code: str, message: str):
        super().__init__(message)
        self.status, self.code, self.message = status, code, message


def _now() -> datetime:
    return datetime.now(timezone.utc)


def view(job: dict[str, Any]) -> dict[str, Any]:
    return {k: job.get(k) for k in ("id", "filename", "folder_id", "status", "pages_total", "pages_done",
                                    "statement_id", "error", "created_at", "finished_at")}


def _forget_old() -> None:
    cutoff = (_now() - KEEP_FINISHED).isoformat()
    for jid in [j for j, job in _JOBS.items() if job["status"] not in ACTIVE and (job.get("finished_at") or "") < cutoff]:
        _JOBS.pop(jid, None)


def get(account_id: int, job_id: str) -> dict[str, Any] | None:
    with _LOCK:
        job = _JOBS.get(job_id)
        return view(job) if job and job["account_id"] == account_id else None


def list_for(account_id: int) -> list[dict[str, Any]]:
    with _LOCK:
        _forget_old()
        jobs = [view(j) for j in _JOBS.values() if j["account_id"] == account_id]
    return sorted(jobs, key=lambda j: j["created_at"], reverse=True)[:20]


def cancel(account_id: int, job_id: str) -> dict[str, Any] | None:
    with _LOCK:
        job = _JOBS.get(job_id)
        if not job or job["account_id"] != account_id:
            return None
        if job["status"] in ACTIVE:
            job["cancel"] = True
            if job["status"] == "queued":
                _finish(job, "cancelled", None)
        return view(job)


def _finish(job: dict[str, Any], status: str, error: str | None) -> None:
    job.update(status=status, error=error, finished_at=_now().isoformat())
    job["data"] = None                       # let the file go as soon as it is finished


def start(*, account: dict[str, Any], user_id: int, data: bytes, filename: str, folder_id: str | None,
          pages: int, product_id: str) -> dict[str, Any]:
    """Accept a long statement. Raises StatementJobError when it cannot be accepted (nothing charged)."""
    from app import main as core
    from app.security import key_usage
    if len(data) > MAX_STATEMENT_JOB_BYTES:
        raise StatementJobError(413, "file_too_large", f"This file is larger than {MAX_STATEMENT_JOB_BYTES // (1024 * 1024)} MB. "
                                "Split it and try again. No pages were charged.")
    if pages > MAX_STATEMENT_JOB_PAGES:
        raise StatementJobError(413, "too_many_pages", f"This statement has {pages:,} pages; up to {MAX_STATEMENT_JOB_PAGES:,} "
                                "can be read at once. Split it and try again. No pages were charged.")
    left = int(key_usage(account["id"], core.quota_for(account, product_id), product_id).get("remaining", 0))
    if pages > left:
        raise StatementJobError(429, "quota_exceeded", f"This statement has {pages:,} pages but you have {left:,} pages left "
                                "this month. Upgrade your plan, or send a shorter file. No pages were charged.")
    with _LOCK:
        _forget_old()
        active = sum(1 for j in _JOBS.values() if j["account_id"] == account["id"] and j["status"] in ACTIVE)
        if active >= MAX_ACTIVE_PER_ACCOUNT:
            raise StatementJobError(429, "too_many_jobs", f"{active} long statements are already being read. Wait for one "
                                    "to finish, then send the next. No pages were charged.")
        job = {"id": uuid.uuid4().hex, "account_id": account["id"], "user_id": user_id, "account": dict(account),
               "product_id": product_id, "filename": filename, "folder_id": folder_id, "status": "queued",
               "pages_total": pages, "pages_done": 0, "statement_id": None, "error": None,
               "created_at": _now().isoformat(), "finished_at": None, "data": data, "cancel": False}
        _JOBS[job["id"]] = job
    threading.Thread(target=_run, args=(job,), name=f"statement-{job['id'][:8]}", daemon=True).start()
    return view(job)


def _yield_to_foreground() -> None:
    """Let a customer's normal upload go first (it is waiting for its answer)."""
    from app import main as core
    waited = 0.0
    while core._FILE_JOBS_BY_KEY and waited < 30:
        time.sleep(0.2)
        waited += 0.2


def _run(job: dict[str, Any]) -> None:
    from app import bank_statements, main as core, statement_store, transaction_categories
    from app.invoice_store import StorageNotConfigured
    from app.layout import words_from_image
    from app.security import release_usage_reservation
    with _ONE_AT_A_TIME:
        if job["cancel"] or job["status"] != "queued":
            return
        job["status"] = "reading"

        def progress(done: int, total: int) -> None:
            job["pages_done"], job["pages_total"] = done, total
            _yield_to_foreground()

        try:
            statement, pages, _ocr = bank_statements.read_pdf(
                job["data"], max_pages=MAX_STATEMENT_JOB_PAGES, max_scanned=MAX_STATEMENT_JOB_SCANNED,
                lock=core._PDFIUM_LOCK, render_scan=core._render_scan, ocr_words=words_from_image,
                progress=progress, cancelled=lambda: job["cancel"])
        except bank_statements.StatementCancelled:
            _finish(job, "cancelled", None)
            return
        except ValueError as exc:
            _finish(job, "failed", f"{exc} No pages were charged.")
            return
        except Exception:
            logger.exception("statement_job_failed")
            _finish(job, "failed", "This statement could not be read. No pages were charged.")
            return
        if not statement["transactions"]:
            _finish(job, "failed", "No transactions were found in this file. It may not be a bank statement, or its "
                                   "layout is not supported yet. No pages were charged.")
            return
        try:
            reservation = core._reserve_page_usage(job["account"], pages, job["product_id"])
        except Exception:
            _finish(job, "failed", f"You ran out of pages this month while this {pages:,}-page statement was being read. "
                                   "Upgrade your plan and upload it again. No pages were charged.")
            return
        try:
            statement["filename"] = job["filename"]
            statement["pages_charged"] = pages
            transaction_categories.categorise(statement, int(job["account_id"]), job["folder_id"])
            saved = statement_store.save(int(job["account_id"]), int(job["user_id"]), statement, job["folder_id"])
        except StorageNotConfigured:
            release_usage_reservation(job["account_id"], reservation)
            logger.error("results_storage_unconfigured")
            _finish(job, "failed", "This statement could not be saved right now. Please try again later. No pages were charged.")
            return
        except Exception:
            release_usage_reservation(job["account_id"], reservation)
            logger.exception("statement_job_save_failed")
            _finish(job, "failed", "This statement could not be saved. Please try again. No pages were charged.")
            return
        job["statement_id"] = saved["id"]
        _finish(job, "done", None)


def wait_idle(timeout: float = 30.0) -> None:
    """Tests: wait until no statement is being read."""
    end = time.time() + timeout
    while time.time() < end:
        with _LOCK:
            if not any(j["status"] in ACTIVE for j in _JOBS.values()):
                return
        time.sleep(0.05)
