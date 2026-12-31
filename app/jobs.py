"""Large files read in the background (owner request 2026-12-03).

A customer can send one big scanned PDF (up to ``MAX_JOB_PAGES`` pages / ``MAX_JOB_UPLOAD_BYTES``)
instead of splitting it by hand. The file is stored encrypted, and a background worker reads
it a few pages at a time:

* Every page is read on its own (scans at their own resolution, with their own time limit).
  A page that cannot be read in time is reported as not readable and is not charged.
* As pages come in, the file is cut into invoices the same way as a normal upload (receipts
  one per page, multi-page invoices kept together). An invoice is saved as soon as the next
  one has clearly started, so results appear while the rest is still being read.
* Normal uploads always come first: the worker pauses while one is being read, and several
  background files take turns (a few pages each), so one huge file cannot block the others.
* Progress is stored after every page. If the server restarts, the file continues where it
  stopped. The stored file and page texts are deleted when the file is finished or cancelled.
* Billing: all pages are reserved when the file is accepted, so it never stops halfway for
  lack of pages; pages that cannot be read, and pages left after a cancel, are given back.

Nothing here changes the existing upload endpoints: files within their limits are read
exactly as before.
"""
from __future__ import annotations

import io
import logging
import os
import shutil
import struct
import threading
import time
import uuid
from datetime import datetime, timedelta, timezone
from typing import Any, BinaryIO, Callable

from app.security import _connect

logger = logging.getLogger("invoice_api")

MAX_JOB_PAGES = int(os.getenv("MAX_JOB_PAGES", "5000"))  # owner 2026-12-08: was 500
MAX_JOB_UPLOAD_BYTES = int(os.getenv("MAX_JOB_UPLOAD_BYTES", str(200 * 1024 * 1024)))
MAX_ACTIVE_JOBS_PER_ACCOUNT = int(os.getenv("MAX_ACTIVE_JOBS_PER_ACCOUNT", "3"))
JOB_PAGE_SECONDS = float(os.getenv("JOB_PAGE_SECONDS", "90"))       # time limit for one page
JOB_SLICE_PAGES = int(os.getenv("JOB_SLICE_PAGES", "5"))            # pages per turn before another file
JOB_LEASE_SECONDS = int(os.getenv("JOB_LEASE_SECONDS", "180"))      # a worker that dies loses its file after this
JOB_RESULT_DAYS = int(os.getenv("JOB_RESULT_DAYS", "7"))            # finished API results kept this long
JOBS_MIN_FREE_MB = int(os.getenv("JOBS_MIN_FREE_MB", "300"))        # never fill the disk
JOB_POLL_SECONDS = float(os.getenv("JOB_POLL_SECONDS", "3"))
_CHUNK = 1024 * 1024                                                # encrypted in 1 MiB pieces
ACTIVE = ("queued", "running")


class JobError(Exception):
    def __init__(self, status: int, code: str, message: str):
        super().__init__(message)
        self.status, self.code, self.message = status, code, message


def _now() -> datetime:
    return datetime.now(timezone.utc)


def _iso(dt: datetime | None = None) -> str:
    return (dt or _now()).isoformat()


# --------------------------------------------------------------------------- encrypted file storage

def jobs_dir() -> str:
    from app.security import _db_path
    return os.getenv("JOBS_DIR") or os.path.join(os.path.dirname(os.path.abspath(_db_path())), "jobs")


def _job_path(job_id: str) -> str:
    if not job_id or not all(c in "0123456789abcdef" for c in job_id):
        raise ValueError("bad job id")
    return os.path.join(jobs_dir(), job_id + ".enc")


def _fernet():
    from app.invoice_store import _originals_fernet
    return _originals_fernet()


def _free_bytes(folder: str) -> int:
    return shutil.disk_usage(folder).free


def store_file(job_id: str, source: BinaryIO, limit: int = MAX_JOB_UPLOAD_BYTES) -> int:
    """Encrypt ``source`` to disk piece by piece (never the whole file in memory). Returns bytes stored.

    Each 1 MiB piece is its own encrypted token, prefixed by its length, so the reader can
    decrypt only the pieces PDFium asks for."""
    folder = jobs_dir()
    os.makedirs(folder, mode=0o700, exist_ok=True)
    fernet = _fernet()
    path = _job_path(job_id)
    tmp = path + ".tmp"
    total = 0
    min_free = JOBS_MIN_FREE_MB * 1024 * 1024
    try:
        with open(tmp, "wb") as out:
            while True:
                piece = source.read(_CHUNK)
                if not piece:
                    break
                total += len(piece)
                if total > limit:
                    raise JobError(413, "file_too_large",
                                   f"This file is larger than {limit // (1024 * 1024)} MB. Split it and try again.")
                token = fernet.encrypt(piece)
                if _free_bytes(folder) - len(token) < min_free:
                    raise JobError(503, "storage_full", "RAMVORA cannot take very large files right now. "
                                   "Please try again later, or split the file. Nothing was charged.")
                out.write(struct.pack(">I", len(token)))
                out.write(token)
        if total == 0:
            raise JobError(400, "empty_file", "The uploaded file is empty.")
        os.replace(tmp, path)
        return total
    except BaseException:
        try:
            os.remove(tmp)
        except OSError:
            pass
        raise


class EncryptedReader(io.RawIOBase):
    """Read-only, seekable view of a stored job file, decrypting 1 MiB pieces on demand
    (PDFium reads only the parts of the PDF it needs)."""

    def __init__(self, path: str):
        super().__init__()
        self._fh = open(path, "rb")
        self._fernet = _fernet()
        self._index: list[tuple[int, int]] = []   # (offset of token, token length)
        self._sizes: list[int] = []
        offset = 0
        while True:
            head = self._fh.read(4)
            if len(head) < 4:
                break
            (n,) = struct.unpack(">I", head)
            self._index.append((offset + 4, n))
            offset += 4 + n
            self._fh.seek(offset)
        # Every piece is exactly _CHUNK bytes except the last one.
        last = self._piece(len(self._index) - 1) if self._index else b""
        self._length = max(0, len(self._index) - 1) * _CHUNK + len(last)
        self._pos = 0

    _cache: dict[int, bytes]

    def _piece(self, k: int) -> bytes:
        cache = self.__dict__.setdefault("_cache", {})
        if k not in cache:
            off, n = self._index[k]
            self._fh.seek(off)
            if len(cache) >= 4:
                cache.pop(next(iter(cache)))
            cache[k] = self._fernet.decrypt(self._fh.read(n))
        return cache[k]

    def readable(self) -> bool:
        return True

    def seekable(self) -> bool:
        return True

    def tell(self) -> int:
        return self._pos

    def seek(self, offset: int, whence: int = io.SEEK_SET) -> int:
        base = {io.SEEK_SET: 0, io.SEEK_CUR: self._pos, io.SEEK_END: self._length}[whence]
        self._pos = max(0, base + offset)
        return self._pos

    def readinto(self, buffer) -> int:
        view = memoryview(buffer).cast("B")
        done = 0
        while done < len(view) and self._pos < self._length:
            k, inner = divmod(self._pos, _CHUNK)
            piece = self._piece(k)
            take = min(len(view) - done, len(piece) - inner)
            view[done:done + take] = piece[inner:inner + take]
            done += take
            self._pos += take
        return done

    def close(self) -> None:
        try:
            self._fh.close()
        finally:
            super().close()


def remove_job_files(job_ids) -> int:
    removed = 0
    for job_id in job_ids:
        for path in (_job_path(job_id), _job_path(job_id) + ".tmp"):
            try:
                os.remove(path)
                removed += 1
            except (OSError, ValueError):
                pass
    return removed


# --------------------------------------------------------------------------- database helpers

def _enc(obj: Any) -> str:
    from app.invoice_store import _enc as enc
    return enc(obj)


def _dec(token: str | None) -> Any:
    from app.invoice_store import _dec as dec
    return dec(token)


def _row(job_id: str):
    with _connect() as conn:
        return conn.execute("SELECT * FROM background_jobs WHERE id=?", (job_id,)).fetchone()


def _update(job_id: str, **values: Any) -> None:
    values["updated_at"] = _iso()
    cols = ", ".join(f"{k}=?" for k in values)
    with _connect() as conn:
        conn.execute(f"UPDATE background_jobs SET {cols} WHERE id=?", (*values.values(), job_id))


def view(row, *, with_results: bool = False) -> dict[str, Any]:
    """What the customer sees about one background file."""
    remaining = max(0, row["pages_total"] - row["pages_read"])
    out: dict[str, Any] = {
        "id": row["id"], "status": row["status"], "filename": _dec(row["filename_enc"]),
        "pages_total": row["pages_total"], "pages_read": row["pages_read"],
        "invoices_found": row["invoices"], "unreadable": row["unreadable"],
        "pages_charged": row["pages_charged"], "folder_id": row["folder_id"],
        "created_at": row["created_at"], "finished_at": row["finished_at"], "error": row["error"],
        # A rough guide only (about 7 s a scanned page on the current server).
        "estimated_seconds_left": int(remaining * float(os.getenv("JOB_SECONDS_PER_PAGE_ESTIMATE", "8")))
        if row["status"] in ACTIVE else 0,
    }
    if with_results:
        with _connect() as conn:
            rows = conn.execute("SELECT * FROM background_job_results WHERE job_id=? ORDER BY idx",
                                (row["id"],)).fetchall()
        items = []
        for r in rows:
            entry: dict[str, Any] = {"index": r["idx"], "page_start": r["page_start"], "page_end": r["page_end"],
                                     "pages": r["page_end"] - r["page_start"] + 1, "status": r["status"]}
            if r["doc_id"]:
                entry["invoice_id"] = r["doc_id"]
            if r["status"] == "ok" and r["result_enc"]:
                entry.update(_dec(r["result_enc"]) or {})
            if r["error"]:
                entry["error"] = r["error"]
            items.append(entry)
        out["invoices"] = items
    return out


def get_job(account_id: int, job_id: str) -> dict[str, Any] | None:
    with _connect() as conn:
        row = conn.execute("SELECT * FROM background_jobs WHERE id=? AND account_id=?", (job_id, account_id)).fetchone()
    return row


def list_jobs(account_id: int, limit: int = 20) -> list[dict[str, Any]]:
    with _connect() as conn:
        rows = conn.execute("SELECT * FROM background_jobs WHERE account_id=? ORDER BY created_at DESC LIMIT ?",
                            (account_id, limit)).fetchall()
    return [view(r) for r in rows]


# --------------------------------------------------------------------------- accepting a file

def count_pages(job_id: str) -> int:
    import pypdfium2 as pdfium
    from app.main import _PDFIUM_LOCK
    reader = EncryptedReader(_job_path(job_id))
    try:
        head = reader.read(5)
        reader.seek(0)
        if head[:4] != b"%PDF":
            raise JobError(400, "invalid_file", "The file does not appear to be a valid PDF.")
        with _PDFIUM_LOCK:
            try:
                document = pdfium.PdfDocument(reader)
            except Exception as exc:
                raise JobError(400, "invalid_file", "The uploaded PDF is invalid or unreadable.") from exc
            try:
                return len(document)
            finally:
                document.close()
    finally:
        reader.close()


def create_job(key_record: dict[str, Any], source: BinaryIO, filename: str, *, kind: str,
               product_id: str, user_id: int | None = None, folder_id: str | None = None,
               currency: str | None = None, direction: str | None = None) -> dict[str, Any]:
    """Store the file, check it, reserve its pages and queue it. Raises JobError (nothing charged)."""
    from app.invoice_store import _fernet as results_fernet
    from app.main import _reserve_page_usage
    from app.platform import quota_for
    from app.security import key_usage
    from fastapi import HTTPException

    from app.invoice_store import StorageNotConfigured
    account_id = int(key_record["id"])
    try:
        results_fernet()  # refuse early if results and files cannot be stored encrypted
        _fernet()
    except StorageNotConfigured as exc:
        logger.error("results_storage_unconfigured")
        raise JobError(503, "unavailable", "Background reading is temporarily unavailable. Please try again later.") from exc
    with _connect() as conn:
        active = conn.execute("SELECT COUNT(*) AS n FROM background_jobs WHERE account_id=? AND status IN ('queued','running')",
                              (account_id,)).fetchone()["n"]
    if active >= MAX_ACTIVE_JOBS_PER_ACCOUNT:
        raise JobError(429, "too_many_jobs", f"You already have {active} large files being read. "
                       "Wait for one to finish (or cancel it), then send the next one.")
    job_id = uuid.uuid4().hex
    size = store_file(job_id, source)
    try:
        pages = count_pages(job_id)
        if pages > MAX_JOB_PAGES:
            raise JobError(413, "too_many_pages", f"This PDF has {pages} pages; files read in the background can have "
                           f"up to {MAX_JOB_PAGES}. Split it into smaller files and try again. Nothing was charged.")
        try:
            reservation = _reserve_page_usage(key_record, pages, product_id)
        except HTTPException as exc:
            usage = key_usage(account_id, quota_for(key_record, product_id), product_id)
            left = int(usage.get("remaining", 0))
            raise JobError(429, "quota_exceeded", f"This file has {pages} pages but you have {left} pages left this "
                           "month. Upgrade your plan, or send a smaller file. Nothing was charged.") from exc
        now = _now()
        expires = now + timedelta(days=JOB_RESULT_DAYS + 30)  # pushed back again when it finishes
        with _connect() as conn:
            conn.execute(
                """INSERT INTO background_jobs(id,account_id,user_id,source,product_id,folder_id,status,filename_enc,
                   file_bytes,pages_total,reservation_id,created_at,updated_at,expires_at,currency,direction)
                   VALUES (?,?,?,?,?,?, 'queued', ?,?,?,?,?,?,?,?,?)""",
                (job_id, account_id, user_id, kind, product_id, folder_id, _enc(os.path.basename(filename)[:200] or "upload.pdf"),
                 size, pages, reservation, _iso(now), _iso(now), _iso(expires), currency, direction))
    except BaseException:
        remove_job_files([job_id])
        raise
    logger.info("job_queued id=%s pages=%s bytes=%s source=%s", job_id, pages, size, kind)
    wake()
    return view(_row(job_id))


def cancel_job(account_id: int, job_id: str) -> dict[str, Any] | None:
    row = get_job(account_id, job_id)
    if row is None:
        return None
    if row["status"] == "queued":
        _finish(row, "cancelled")
    elif row["status"] == "running":
        _update(job_id, cancel_requested=1)   # the worker stops after the page it is on
    return view(_row(job_id))


# --------------------------------------------------------------------------- the worker

_WAKE = threading.Event()
_STOP = threading.Event()
_THREAD: threading.Thread | None = None


def wake() -> None:
    _WAKE.set()


def start_worker() -> None:
    """One background thread per process. Several processes are safe: files are claimed with a lease."""
    global _THREAD
    if os.getenv("JOBS_WORKER", "on").strip().lower() in ("0", "off", "false", "no"):
        return
    if _THREAD and _THREAD.is_alive():
        return
    _STOP.clear()
    _THREAD = threading.Thread(target=_worker_loop, name="ramvora-jobs", daemon=True)
    _THREAD.start()


def stop_worker() -> None:
    _STOP.set()
    _WAKE.set()


def _worker_loop() -> None:
    while not _STOP.is_set():
        try:
            worked = run_once()
        except Exception:
            logger.exception("job_worker_error")
            worked = False
        if not worked:
            _WAKE.wait(JOB_POLL_SECONDS)
            _WAKE.clear()


def _claim() -> Any:
    """The file that waited longest since its last turn (round robin), or one whose worker died."""
    now = _iso()
    lease = _iso(_now() + timedelta(seconds=JOB_LEASE_SECONDS))
    with _connect() as conn:
        conn.execute("BEGIN IMMEDIATE")
        row = conn.execute(
            "SELECT * FROM background_jobs WHERE status='queued' OR (status='running' AND (lease_until IS NULL OR lease_until<?)) "
            "ORDER BY updated_at LIMIT 1", (now,)).fetchone()
        if row is None:
            return None
        conn.execute("UPDATE background_jobs SET status='running', lease_until=?, updated_at=?, "
                     "started_at=COALESCE(started_at, ?) WHERE id=?", (lease, now, now, row["id"]))
    return _row(row["id"])


def _foreground_busy() -> bool:
    from app import main
    return bool(main._FILE_JOBS_BY_KEY)


def run_once(max_pages: int | None = None, *, wait_for_foreground: bool = True) -> bool:
    """Give one file its turn (a few pages). Returns False when there was nothing to do."""
    row = _claim()
    if row is None:
        return False
    try:
        _work(row, max_pages or JOB_SLICE_PAGES, wait_for_foreground)
    except Exception as exc:  # never leave a file stuck: report it, keep what was finished
        logger.exception("job_failed id=%s", row["id"])
        fresh = _row(row["id"])
        if fresh is not None and fresh["status"] in ACTIVE:
            _finish(fresh, "failed", error="Reading this file stopped because of an internal error. "
                    "Invoices already found are kept; pages not read were not charged.")
        del exc
    return True


def run_until_idle(limit: int = 10_000) -> None:
    """Process every queued file now (tests and scripts)."""
    for _ in range(limit):
        if not run_once(wait_for_foreground=False):
            return


def _read_page(document, index: int) -> tuple[str, bool, bool]:
    """(text, scanned, failed) for one page, with its own time limit."""
    from fastapi import HTTPException
    from app import main
    image = None
    with main._PDFIUM_LOCK:
        page = document[index]
        try:
            text = main._page_text_layer(page)
            if not text:
                try:
                    image = main._render_scan(page)
                except HTTPException:
                    return "", True, True     # a page too large to read safely
        finally:
            page.close()
    if image is None:
        return text, False, False
    main._OCR_DEADLINE.at = time.monotonic() + JOB_PAGE_SECONDS
    main._OCR_DEADLINE.info = main._OcrInfo()
    try:
        return main._ocr_image(image), True, False
    except HTTPException as exc:
        if exc.status_code in (408, 413, 500):
            return "", True, True
        raise
    finally:
        main._OCR_DEADLINE.at = None
        main._OCR_DEADLINE.info = None
        image.close()


def _work(row, max_pages: int, wait_for_foreground: bool) -> None:
    import pypdfium2 as pdfium
    from app import main
    job_id = row["id"]
    start = row["pages_read"]
    if start < row["pages_total"]:
        reader = EncryptedReader(_job_path(job_id))
        try:
            with main._PDFIUM_LOCK:
                document = pdfium.PdfDocument(reader)
            try:
                for index in range(start, min(row["pages_total"], start + max_pages)):
                    fresh = _row(job_id)
                    if fresh is None or fresh["status"] not in ACTIVE:
                        return
                    if fresh["cancel_requested"]:
                        _finalize(fresh, final=True)
                        _finish(_row(job_id), "cancelled")
                        return
                    if wait_for_foreground:
                        waited = 0.0
                        while _foreground_busy() and waited < 300 and not _STOP.is_set():
                            time.sleep(0.5)    # normal uploads first
                            waited += 0.5
                    text, scanned, failed = _read_page(document, index)
                    with _connect() as conn:
                        conn.execute("INSERT OR REPLACE INTO background_job_pages(job_id,page_no,text_enc,scanned,failed) "
                                     "VALUES (?,?,?,?,?)", (job_id, index + 1, _enc(text), int(scanned), int(failed)))
                        conn.execute("UPDATE background_jobs SET pages_read=?, lease_until=? WHERE id=?",
                                     (index + 1, _iso(_now() + timedelta(seconds=JOB_LEASE_SECONDS)), job_id))
            finally:
                with main._PDFIUM_LOCK:
                    document.close()
        finally:
            reader.close()
    fresh = _row(job_id)
    done = fresh["pages_read"] >= fresh["pages_total"]
    _finalize(fresh, final=done)
    fresh = _row(job_id)
    if done:
        _finish(fresh, "done")
    elif fresh["status"] == "running":
        # Back in the queue: other files get their turn before this one continues.
        _update(job_id, status="queued", lease_until=None)


# --------------------------------------------------------------------------- results

def _extractor(kind: str) -> Callable[[str], dict[str, Any]]:
    if kind == "web":
        from app.web import _web_result
        return _web_result
    from app.extraction import extract_invoice_fields
    return extract_invoice_fields


def _finalize(row, *, final: bool) -> None:
    """Save every invoice whose end is known. Splitting restarts at the last saved boundary,
    which gives exactly the same cuts as splitting the whole file at once."""
    from app.bundles import split_pages
    from app.extraction import extract_invoice_fields
    job_id = row["id"]
    first = row["finalized_through"] + 1
    with _connect() as conn:
        pages = conn.execute("SELECT * FROM background_job_pages WHERE job_id=? AND page_no>=? ORDER BY page_no",
                             (job_id, first)).fetchall()
    if not pages:
        return
    texts = [_dec(p["text_enc"]) or "" for p in pages]
    failed = {p["page_no"] for p in pages if p["failed"]}
    split = split_pages(texts, extract_invoice_fields, keep_whole_when_unsure=False) if len(texts) > 1 else None
    ranges = [(first + a - 1, first + b - 1) for a, b in (split.ranges if split else [(1, 1)])]
    flagged = {first + p - 1 for p in (split.flag_pages if split else [])}
    # A page that could not be read is its own entry, never merged into its neighbours.
    pieces: list[tuple[int, int]] = []
    for a, b in ranges:
        run = a
        for p in range(a, b + 1):
            if p in failed:
                if run < p:
                    pieces.append((run, p - 1))
                pieces.append((p, p))
                run = p + 1
        if run <= b:
            pieces.append((run, b))
    if not final:
        pieces = pieces[:-1]   # the last invoice may continue on pages not read yet
    by_no = {p["page_no"]: p for p in pages}
    for a, b in pieces:
        _save_invoice(_row(job_id), a, b, [by_no[p] for p in range(a, b + 1)], flagged & set(range(a, b + 1)))


def _save_invoice(row, start: int, end: int, pages: list, flagged: set[int]) -> None:
    from app import invoice_store, main
    from app.categories import categorise
    from app.security import release_usage_units
    job_id = row["id"]
    n = end - start + 1
    ocr_used = any(p["scanned"] for p in pages)
    text = "\n".join(_dec(p["text_enc"]) or "" for p in pages)
    part = _extractor(row["source"])(text) if text.strip() else {}
    filename = _dec(row["filename_enc"]) or "upload.pdf"
    unreadable = not text.strip() or (ocr_used and not main._details_found(part))
    idx = row["invoices"] + row["unreadable"] + 1
    error = None
    if unreadable:
        timed_out = any(p["failed"] for p in pages)
        error = ("Reading " + main._pages_label(start, end) + " took too long or the page was too large, so it was "
                 "not read. Not charged." if timed_out else
                 "No invoice details could be read on " + main._pages_label(start, end) + ". Not charged.")
        release_usage_units(row["account_id"], row["reservation_id"], n)
        result = None
    else:
        if flagged:
            main._add_warning(part, "The pages around " + ", ".join(f"page {p}" for p in sorted(flagged))
                              + " could belong to two invoices; check that this invoice is complete.")
            if "review_required" in part:
                part["review_required"] = True
        _ai_second_read(row, part, start, end)
        try:
            categorise(part, int(row["account_id"]), row["folder_id"])
        except Exception:
            logger.exception("tax_category_failed")
        chosen = row["currency"] if "currency" in row.keys() else None
        if chosen:
            from app import currency_choice
            currency_choice.apply(part, chosen)
        if ("direction" in row.keys()) and row["direction"]:
            from app import sales
            sales.apply(part, row["direction"])
        part["source"] = {"type": "pdf", "filename": filename, "ocr_used": ocr_used, "pages": n, "pages_charged": n,
                          "background_job": job_id, "page_start": start, "page_end": end,
                          "file_pages": row["pages_total"]}
        result = part
    doc_id = None
    if row["source"] == "web":
        bundle = {"page_start": start, "page_end": end, "file_pages": row["pages_total"], "index": idx,
                  "count": None, "original_first": start}
        doc_id = invoice_store.add_job_document(row, result, filename, n, bundle, error)
        try:
            _save_part_original(row, doc_id, start, end, filename)
        except Exception:  # keeping the original must never fail the reading
            logger.exception("original_not_kept reason=error")
    with _connect() as conn:
        conn.execute("INSERT OR REPLACE INTO background_job_results(job_id,idx,page_start,page_end,status,doc_id,result_enc,error) "
                     "VALUES (?,?,?,?,?,?,?,?)",
                     (job_id, idx, start, end, "unreadable" if unreadable else "ok", doc_id,
                      None if (unreadable or row["source"] == "web") else _enc(result), error))
        if unreadable:
            conn.execute("UPDATE background_jobs SET finalized_through=?, unreadable=unreadable+1, "
                         "pages_released=pages_released+?, updated_at=? WHERE id=?", (end, n, _iso(), job_id))
        else:
            conn.execute("UPDATE background_jobs SET finalized_through=?, invoices=invoices+1, "
                         "pages_charged=pages_charged+?, updated_at=? WHERE id=?", (end, n, _iso(), job_id))


def _part_pdf(row, start: int, end: int) -> bytes:
    """Pages start..end of the job's (encrypted) file, as a small PDF."""
    import pypdfium2 as pdfium
    from app import main
    reader = EncryptedReader(_job_path(row["id"]))
    try:
        with main._PDFIUM_LOCK:
            src = pdfium.PdfDocument(reader)
            out = pdfium.PdfDocument.new()
            try:
                out.import_pages(src, list(range(start - 1, end)))
                buf = io.BytesIO()
                out.save(buf)
            finally:
                out.close()
                src.close()
    finally:
        reader.close()
    return buf.getvalue()


def _ai_second_read(row, part: dict, start: int, end: int) -> None:
    """Claude re-reads this invoice's pages if the free reading does not add up (off by default)."""
    from app import ai_fallback
    if not ai_fallback.enabled() or not ai_fallback.problems(part):
        return
    try:
        ai_fallback.improve(part, _part_pdf(row, start, end), ".pdf", pages=end - start + 1)
    except Exception:
        logger.exception("ai_reader_failed")


def _save_part_original(row, doc_id: str, start: int, end: int, filename: str) -> None:
    """Each invoice keeps only its own pages as its original (small, quick to preview)."""
    from app import invoice_store
    if not invoice_store.keep_originals():
        return
    stem, _ext = os.path.splitext(filename)
    invoice_store.save_original(doc_id, _part_pdf(row, start, end), f"{stem}_p{start}-{end}.pdf")


def _finish(row, status: str, error: str | None = None) -> None:
    from app.security import release_usage_units
    job_id = row["id"]
    left = row["pages_total"] - row["pages_charged"] - row["pages_released"]
    if left > 0 and row["reservation_id"]:
        release_usage_units(row["account_id"], row["reservation_id"], left)
    now = _now()
    with _connect() as conn:
        conn.execute("UPDATE background_jobs SET status=?, error=COALESCE(?, error), finished_at=?, updated_at=?, "
                     "lease_until=NULL, pages_released=pages_released+?, expires_at=? WHERE id=?",
                     (status, error, _iso(now), _iso(now), max(0, left), _iso(now + timedelta(days=JOB_RESULT_DAYS)), job_id))
        conn.execute("DELETE FROM background_job_pages WHERE job_id=?", (job_id,))
    remove_job_files([job_id])
    from app.invoice_store import set_job_count
    set_job_count(job_id)
    logger.info("job_%s id=%s pages=%s invoices=%s", status, job_id, row["pages_total"], row["invoices"])
    if status == "done" and row["source"] == "web" and row["user_id"]:
        _email_done(_row(job_id))


def _public_base_url() -> str:
    """The site's public address, e.g. https://app.ramvora.io ("" if not known)."""
    for name in ("APP_BASE_URL", "PUBLIC_BASE_URL", "RENDER_EXTERNAL_URL"):
        value = os.getenv(name, "").strip().rstrip("/")
        if value.startswith(("https://", "http://")):
            return value
    return ""


def _email_done(row) -> None:
    """Tell the person their large file is ready (never fails the job)."""
    try:
        from app.accounts import get_user
        from app.email_delivery import send_email
        if not os.getenv("RESEND_API_KEY") or not os.getenv("FROM_EMAIL"):
            return
        user = get_user(int(row["user_id"]))
        if not user or not user.get("email_verified_at"):
            return
        # The worker has no web request to take the address from, so the link must come from
        # settings. A link without the site address does not work in an email, so leave it out.
        base = _public_base_url()
        found, bad = row["invoices"], row["unreadable"]
        line = (f"Your file of {row['pages_total']} pages has been read: {found} invoice(s) found"
                + (f", {bad} could not be read (not charged)" if bad else "") + ".")
        import html
        if base:
            link = f"{base}/app#invoices"
            text = line + f"\n\nSee the results: {link}"
            body = f"<p>{html.escape(line)}</p><p><a href=\"{html.escape(link, quote=True)}\">See the results</a></p>"
        else:
            text = line + "\n\nSign in to RAMVORA to see the results."
            body = f"<p>{html.escape(line)}</p><p>Sign in to RAMVORA to see the results.</p>"
        send_email(user["email"], "Your large file is ready", text, "Your large file is ready", body)
    except Exception:
        logger.exception("job_email_failed")


def purge() -> int:
    """Finished background files past their keep date, and stored files nobody points at."""
    now = _iso()
    with _connect() as conn:
        ids = [r["id"] for r in conn.execute(
            "SELECT id FROM background_jobs WHERE expires_at<=? AND status NOT IN ('queued','running')", (now,))]
        for job_id in ids:
            conn.execute("DELETE FROM background_job_pages WHERE job_id=?", (job_id,))
            conn.execute("DELETE FROM background_job_results WHERE job_id=?", (job_id,))
            conn.execute("DELETE FROM background_jobs WHERE id=?", (job_id,))
        live = {r["id"] for r in conn.execute("SELECT id FROM background_jobs WHERE status IN ('queued','running')")}
    stale = []
    folder = jobs_dir()
    if os.path.isdir(folder):
        for name in os.listdir(folder):
            job_id = name.split(".", 1)[0]
            try:
                young = time.time() - os.path.getmtime(os.path.join(folder, name)) < 3600
            except OSError:
                continue
            if job_id not in live and not young:   # a file still being uploaded has no row yet
                stale.append(job_id)
    remove_job_files(set(stale) | set(ids))
    return len(ids)
