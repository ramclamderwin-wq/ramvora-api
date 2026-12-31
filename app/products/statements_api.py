"""Bank statements in the API (readiness review 2026-12-14: "If statements only work inside the app,
expose and document the endpoint too").

``POST /v1/statements/extract-file`` reads a bank or credit card statement PDF with the same reader
as the web app (app.bank_statements) and returns every transaction, checked against the balances.

* Same API key, same ``invoices:write`` scope and the same monthly pages as RAMVORA Invoices:
  every statement page counts as one page. Pages are given back when nothing could be read.
* Like every API upload, the file and the result are processed in memory and **not stored**.
* Read on RAMVORA's own servers only; statements are never sent to an AI service.
* Switched off (404) unless BANK_STATEMENTS=on, like the web app's statements.
"""
from __future__ import annotations

import asyncio
import logging
import os
from typing import Any

from fastapi import APIRouter, Depends, File, HTTPException, UploadFile
from fastapi.concurrency import run_in_threadpool

from app.platform import ApiError, product_access

PRODUCT_ID = "invoices"          # statements share the Invoices plan, scope and allowance
TAG = "RAMVORA Bank Statements"
logger = logging.getLogger("invoice_api")
router = APIRouter(tags=[TAG])
_write = product_access(PRODUCT_ID, "invoices:write")


async def extract_statement(file: UploadFile = File(...), key_record: dict[str, Any] = Depends(_write)) -> dict[str, Any]:
    """Read a bank or credit card statement PDF: every transaction (date, description, money out,
    money in, balance), the opening and closing balance, and whether they add up.

    Each PDF page counts as one page from your RAMVORA Invoices allowance. Nothing is stored.
    Check rows with ``needs_review: true`` (and the whole statement when ``review_required`` is true)
    against the original before you rely on them.
    """
    from app import bank_statements, main as core, transaction_categories
    from app.layout import words_from_image
    from app.security import release_usage_reservation
    if not bank_statements.enabled():
        raise ApiError(404, "not_found", "Bank statements are not available.", PRODUCT_ID)
    core._record_request(key_record, PRODUCT_ID)
    filename = os.path.basename(file.filename or "statement.pdf")[:200]
    if not filename.lower().endswith(".pdf"):
        raise ApiError(415, "unsupported_file", "Send the bank statement as a PDF.", PRODUCT_ID)
    data = await file.read(core.MAX_UPLOAD_BYTES + 1)
    if len(data) > core.MAX_UPLOAD_BYTES:
        raise ApiError(413, "file_too_large", f"This file is larger than {core.MAX_UPLOAD_BYTES // (1024 * 1024)} MB. "
                                              "Split it and send the parts.", PRODUCT_ID)
    if not data:
        raise ApiError(400, "invalid_request", "The uploaded file is empty.", PRODUCT_ID)
    pages = await run_in_threadpool(core._preflight_page_count, data, ".pdf")
    reservation = core._reserve_page_usage(key_record, pages, PRODUCT_ID)
    try:
        try:
            await asyncio.wait_for(core._FILE_PROCESSING_SEMAPHORE.acquire(), timeout=core.FILE_QUEUE_WAIT_SECONDS)
        except asyncio.TimeoutError:
            raise ApiError(503, "busy", "RAMVORA is busy reading other files. Please retry in about 15 seconds. "
                                        "No pages were charged.", PRODUCT_ID, headers={"Retry-After": "15"})
        try:
            statement, _pages, ocr_used = await run_in_threadpool(
                bank_statements.read_pdf, data, max_pages=core.MAX_PDF_PAGES, max_scanned=core.MAX_OCR_PAGES,
                lock=core._PDFIUM_LOCK, render_scan=core._render_scan, ocr_words=words_from_image)
        except ValueError as exc:
            raise ApiError(413, "too_many_pages", f"{exc} No pages were charged.", PRODUCT_ID) from exc
        except HTTPException as exc:
            raise ApiError(exc.status_code, "unreadable", str(exc.detail), PRODUCT_ID) from exc
        finally:
            core._FILE_PROCESSING_SEMAPHORE.release()
        if not statement["transactions"]:
            raise ApiError(422, "no_transactions", "No transactions were found in this file. It may not be a bank "
                                                   "statement, or its layout is not supported yet. No pages were charged.",
                           PRODUCT_ID)
    except Exception:
        release_usage_reservation(key_record["id"], reservation)
        raise
    try:
        transaction_categories.categorise(statement, int(key_record["id"]))
    except Exception:   # a category suggestion never fails the request
        logger.exception("statement_category_failed")
    check = statement.get("check") or {}
    statement["review_required"] = bool(statement.get("flagged_count")) or not check.get("balance_matches", False)
    statement["source"] = {"type": "pdf", "filename": filename, "ocr_used": bool(ocr_used),
                           "pages": pages, "pages_charged": pages, "stored": False}
    return statement


router.post("/v1/statements/extract-file", summary="Read a bank statement PDF (transactions and balance check)")(extract_statement)
