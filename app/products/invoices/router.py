"""RAMVORA Invoices: invoice and line-item extraction.

Mounted at the registry ``api_prefix`` (/v1/invoices). The original paths
(/v1/extract-text, /v1/extract-file, /v1/extract-pdf, /v1/commercial-invoice/*)
are kept on ``legacy_router`` and run exactly the same handlers, so existing
integrations keep working unchanged.

The document pipeline (upload limits, page billing, PDF text, OCR, photo rescue)
is a shared service in app.main; this module only defines the product's routes.
"""
from __future__ import annotations

from typing import Any

from fastapi import APIRouter, Depends, File, UploadFile
from pydantic import BaseModel, Field

from app.platform import product_access

PRODUCT_ID = "invoices"
router = APIRouter()
legacy_router = APIRouter()
_write = product_access(PRODUCT_ID, "invoices:write")
_read = product_access(PRODUCT_ID, "invoices:read")


class TextRequest(BaseModel):
    text: str = Field(min_length=1, max_length=200_000)


def _core():
    from app import main  # shared pipeline; imported lazily to avoid an import cycle
    return main


# --------------------------------------------------------------------------- handlers

def extract_text(request: TextRequest, key_record: dict[str, Any] = Depends(_write)) -> dict[str, Any]:
    """Extract invoice header fields (supplier, number, date, currency, totals) from pasted text."""
    core = _core()
    core._record_request(key_record, PRODUCT_ID)
    core._reserve_page_usage(key_record, 1, PRODUCT_ID)
    result = core.extract_invoice_fields(request.text)
    result["source"] = {"type": "text", "ocr_used": False}
    core.categorise(result, int(key_record["id"]))
    return result


async def extract_file(file: UploadFile = File(...), key_record: dict[str, Any] = Depends(_write)) -> dict[str, Any]:
    """Extract invoice header fields from a PDF (text or scanned) or an image. Billed per page."""
    core = _core()
    return await core._extract_upload(file, key_record, core.extract_invoice_fields, PRODUCT_ID)


def commercial_invoice_text(request: TextRequest, key_record: dict[str, Any] = Depends(_write)) -> dict[str, Any]:
    """BETA: seller, buyer, trade terms and line items (schema commercial_invoice.v1) from text.

    Values are never invented; HS codes are copied only when printed; every result needs review.
    """
    core = _core()
    core._record_request(key_record, PRODUCT_ID)
    core._reserve_page_usage(key_record, 1, PRODUCT_ID)
    result = core._commercial_invoice_result(request.text)
    result["source"] = {"type": "text", "ocr_used": False}
    core.categorise(result, int(key_record["id"]))
    return result


async def commercial_invoice_file(file: UploadFile = File(...), key_record: dict[str, Any] = Depends(_write)) -> dict[str, Any]:
    """BETA: commercial_invoice.v1 extraction (including line items) from a PDF or image.

    Same upload limits, page billing and OCR as extract-file.
    """
    core = _core()
    return await core._extract_upload(file, key_record, core._commercial_invoice_result, PRODUCT_ID)


def usage(key_record: dict[str, Any] = Depends(_read)) -> dict[str, Any]:
    """Pages used this billing period for RAMVORA Invoices."""
    from app.platform import quota_for
    from app.security import key_usage
    return key_usage(key_record["id"], quota_for(key_record, PRODUCT_ID), PRODUCT_ID)


# --------------------------------------------------------------------------- routes

router.post("/extract-text", summary="Extract invoice fields from text")(extract_text)
router.post("/extract-file", summary="Extract invoice fields from a PDF or image")(extract_file)
router.post("/commercial-invoice/extract-text", summary="Line items and trade terms from text (beta)")(commercial_invoice_text)
router.post("/commercial-invoice/extract-file", summary="Line items and trade terms from a PDF or image (beta)")(commercial_invoice_file)
router.get("/usage", summary="Invoices usage this billing period")(usage)

# Original paths, unchanged for existing integrations (marked deprecated in the reference).
legacy_router.post("/v1/extract-text", deprecated=True, summary="Legacy path of /v1/invoices/extract-text")(extract_text)
legacy_router.post("/v1/extract-file", deprecated=True, summary="Legacy path of /v1/invoices/extract-file")(extract_file)
legacy_router.post("/v1/commercial-invoice/extract-text", deprecated=True,
                   summary="Legacy path of /v1/invoices/commercial-invoice/extract-text")(commercial_invoice_text)
legacy_router.post("/v1/commercial-invoice/extract-file", deprecated=True,
                   summary="Legacy path of /v1/invoices/commercial-invoice/extract-file")(commercial_invoice_file)
legacy_router.post("/v1/extract-pdf", include_in_schema=False)(extract_file)
