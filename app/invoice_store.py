"""Saved invoice results for the web app (approved policy, 2026-11-30).

- Only the extracted RESULT is saved. The uploaded file is never written to disk: it
  is processed in memory and discarded when the request ends.
- Every saved result is encrypted (Fernet: AES-128-CBC + HMAC) with
  RESULTS_ENCRYPTION_KEY, a key kept apart from the database. Search fields are
  encrypted too; searching decrypts only the signed-in account's own records.
- Every record belongs to exactly one account; every read, export and delete is
  filtered by that account. Another account's record id simply returns "not found".
- Records are deleted automatically 90 days after processing (RESULTS_RETENTION_DAYS),
  and customers can delete any record, or all of them, at any time.
"""
from __future__ import annotations

import base64
import csv
import io
import json
import os
import uuid
from datetime import datetime, timedelta, timezone
from typing import Any, Iterable

from cryptography.fernet import Fernet, InvalidToken

from app.security import _connect

RETENTION_DAYS_DEFAULT = 90
MAX_LIST = 200


class StorageNotConfigured(RuntimeError):
    pass


def retention_days() -> int:
    try:
        return max(1, int(os.getenv("RESULTS_RETENTION_DAYS", str(RETENTION_DAYS_DEFAULT))))
    except ValueError:
        return RETENTION_DAYS_DEFAULT


def _derive(secret: str, label: bytes) -> bytes:
    """A separate 256-bit key for saved results, derived with HKDF-SHA256 (domain-separated)."""
    from cryptography.hazmat.primitives import hashes
    from cryptography.hazmat.primitives.kdf.hkdf import HKDF
    raw = HKDF(algorithm=hashes.SHA256(), length=32, salt=None, info=label).derive(secret.encode("utf-8"))
    return base64.urlsafe_b64encode(raw)


def _fernet() -> Fernet:
    """Key for saved results.

    RESULTS_ENCRYPTION_KEY if set (any strong secret; a Fernet key is used as-is).
    Otherwise derived from API_KEY_ENCRYPTION_KEY with HKDF and a label unique to saved
    results, so the two keys are independent and no extra secret has to be handled.
    """
    own = os.getenv("RESULTS_ENCRYPTION_KEY", "").strip()
    if own:
        try:
            return Fernet(own.encode("ascii"))
        except (ValueError, TypeError):
            if len(own) < 32:
                raise StorageNotConfigured("RESULTS_ENCRYPTION_KEY must be at least 32 characters.")
            return Fernet(_derive(own, b"ramvora:saved-results:custom:v1"))
    base = os.getenv("API_KEY_ENCRYPTION_KEY", "").strip()
    if len(base) >= 32:
        return Fernet(_derive(base, b"ramvora:saved-results:v1"))
    raise StorageNotConfigured("Saving results is not configured (RESULTS_ENCRYPTION_KEY or API_KEY_ENCRYPTION_KEY).")


def storage_ready() -> bool:
    try:
        _fernet()
        return True
    except StorageNotConfigured:
        return False


def _enc(obj: Any) -> str:
    return _fernet().encrypt(json.dumps(obj, separators=(",", ":"), default=str).encode("utf-8")).decode("ascii")


def _dec(token: str | None) -> Any:
    if not token:
        return None
    try:
        return json.loads(_fernet().decrypt(token.encode("ascii")))
    except (InvalidToken, ValueError):
        return None


def _now() -> datetime:
    return datetime.now(timezone.utc)


def summarise(result: dict[str, Any], filename: str) -> dict[str, Any]:
    f = result.get("fields") or {}
    return {
        "filename": filename,
        "supplier_name": f.get("supplier_name"), "invoice_number": f.get("invoice_number"),
        "invoice_date": f.get("invoice_date"), "currency": f.get("currency"),
        "subtotal": f.get("subtotal"), "tax": f.get("tax"), "total": f.get("total"),
        "needs_review": list(result.get("fields_needing_review") or []),
        "warnings": len(result.get("warnings") or []),
        "line_items": len(result.get("line_items") or []),
        "document_type": (result.get("extraction_metadata") or {}).get("document_type", "invoice"),
        "source_type": (result.get("source") or {}).get("type"),
    }


# --------------------------------------------------------------------------- write

def start_document(account_id: int, user_id: int | None, source: str, filename: str) -> str:
    """Create a 'processing' record before work starts, so the customer sees its status."""
    _fernet()  # refuse early if results cannot be stored encrypted
    doc_id = uuid.uuid4().hex
    now = _now()
    with _connect() as conn:
        conn.execute(
            """INSERT INTO invoice_documents(id,account_id,user_id,source,status,created_at,expires_at,summary_enc)
               VALUES (?,?,?,?, 'processing', ?, ?, ?)""",
            (doc_id, account_id, user_id, source, now.isoformat(),
             (now + timedelta(days=retention_days())).isoformat(), _enc({"filename": filename})))
    return doc_id


def complete_document(doc_id: str, result: dict[str, Any], filename: str, pages: int) -> None:
    summary = summarise(result, filename)
    with _connect() as conn:
        conn.execute(
            """UPDATE invoice_documents SET status='done', completed_at=?, pages=?, review_count=?,
               summary_enc=?, result_enc=? WHERE id=?""",
            (_now().isoformat(), pages, len(summary["needs_review"]), _enc(summary), _enc(result), doc_id))


def fail_document(doc_id: str, message: str) -> None:
    with _connect() as conn:
        conn.execute("UPDATE invoice_documents SET status='failed', completed_at=?, error=? WHERE id=?",
                     (_now().isoformat(), message[:300], doc_id))


# --------------------------------------------------------------------------- read

def _row_view(row) -> dict[str, Any]:
    summary = _dec(row["summary_enc"]) or {}
    return {
        "id": row["id"], "status": row["status"], "source": row["source"], "pages": row["pages"],
        "review_count": row["review_count"], "created_at": row["created_at"],
        "completed_at": row["completed_at"], "expires_at": row["expires_at"], "error": row["error"],
        **{k: summary.get(k) for k in ("filename", "supplier_name", "invoice_number", "invoice_date",
                                        "currency", "total", "subtotal", "tax", "needs_review",
                                        "warnings", "line_items", "document_type", "source_type")},
    }


def list_documents(account_id: int, *, q: str = "", status: str = "", review: str = "", currency: str = "",
                   date_from: str = "", date_to: str = "", limit: int = 50, offset: int = 0) -> dict[str, Any]:
    """Newest first. Filters run on the decrypted summaries of this account only."""
    with _connect() as conn:
        rows = conn.execute(
            "SELECT * FROM invoice_documents WHERE account_id=? AND expires_at>? ORDER BY created_at DESC",
            (account_id, _now().isoformat())).fetchall()
    items = [_row_view(r) for r in rows]
    needle = q.strip().lower()

    def keep(d: dict[str, Any]) -> bool:
        if status and d["status"] != status:
            return False
        if review == "flagged" and not d["review_count"]:
            return False
        if review == "clear" and (d["review_count"] or d["status"] != "done"):
            return False
        if currency and (d.get("currency") or "").upper() != currency.upper():
            return False
        day = d.get("invoice_date") or d["created_at"][:10]
        if date_from and day < date_from:
            return False
        if date_to and day > date_to:
            return False
        if needle:
            hay = " ".join(str(d.get(k) or "") for k in ("supplier_name", "invoice_number", "filename", "total")).lower()
            if needle not in hay:
                return False
        return True

    filtered = [d for d in items if keep(d)]
    limit = max(1, min(MAX_LIST, limit))
    return {"total": len(filtered), "items": filtered[offset: offset + limit],
            "currencies": sorted({d["currency"] for d in items if d.get("currency")})}


def get_document(account_id: int, doc_id: str) -> dict[str, Any] | None:
    with _connect() as conn:
        row = conn.execute("SELECT * FROM invoice_documents WHERE id=? AND account_id=? AND expires_at>?",
                           (doc_id, account_id, _now().isoformat())).fetchone()
    if not row:
        return None
    view = _row_view(row)
    view["result"] = _dec(row["result_enc"])
    return view


def get_documents(account_id: int, ids: Iterable[str]) -> list[dict[str, Any]]:
    out = []
    for doc_id in list(dict.fromkeys(ids))[:MAX_LIST]:
        doc = get_document(account_id, doc_id)
        if doc and doc["status"] == "done":
            out.append(doc)
    return out


# --------------------------------------------------------------------------- delete and retention

def delete_documents(account_id: int, ids: Iterable[str] | None = None) -> int:
    """Delete some (ids) or all (ids=None) of this account's saved results."""
    with _connect() as conn:
        if ids is None:
            cur = conn.execute("DELETE FROM invoice_documents WHERE account_id=?", (account_id,))
        else:
            ids = [i for i in ids if isinstance(i, str)][:MAX_LIST]
            if not ids:
                return 0
            marks = ",".join("?" for _ in ids)
            cur = conn.execute(f"DELETE FROM invoice_documents WHERE account_id=? AND id IN ({marks})", (account_id, *ids))
    return int(cur.rowcount)


def purge_expired() -> dict[str, int]:
    """Delete results past their retention date, plus expired sessions and email links."""
    now = _now().isoformat()
    with _connect() as conn:
        docs = conn.execute("DELETE FROM invoice_documents WHERE expires_at<=?", (now,)).rowcount
        sessions = conn.execute("DELETE FROM sessions WHERE expires_at<=?", (now,)).rowcount
        tokens = conn.execute("DELETE FROM email_tokens WHERE expires_at<=?", (now,)).rowcount
        # Raw usage rows are only needed for the current period and recent history:
        # keep 400 days so the table cannot grow forever.
        conn.execute("DELETE FROM api_usage WHERE used_at<?", ((_now() - timedelta(days=400)).isoformat(),))
        # A crash mid-processing must not leave a record stuck at 'processing' forever.
        stale = (_now() - timedelta(minutes=15)).isoformat()
        conn.execute("UPDATE invoice_documents SET status='failed', error='Processing did not finish.' "
                     "WHERE status='processing' AND created_at<?", (stale,))
    return {"results": int(docs), "sessions": int(sessions), "email_links": int(tokens)}


# --------------------------------------------------------------------------- export

_CSV_FIELDS = ["filename", "supplier_name", "invoice_number", "invoice_date", "currency", "subtotal", "tax",
               "total", "needs_review", "document_type", "processed_at", "delete_after", "id"]
_ITEM_FIELDS = ["invoice_id", "filename", "supplier_name", "invoice_number", "line_no", "description", "sku",
                "quantity", "unit_of_measure", "unit_price", "line_total", "needs_review"]


def _safe(value: Any) -> str:
    """Stop spreadsheet formula injection: text starting with = + - @ is prefixed with '."""
    text = "" if value is None else (", ".join(value) if isinstance(value, list) else str(value))
    if text and text[0] in "=+-@\t\r" and not _looks_numeric(text):
        return "'" + text
    return text


def _looks_numeric(text: str) -> bool:
    try:
        float(text)
        return True
    except ValueError:
        return False


def export_csv(docs: list[dict[str, Any]]) -> str:
    buf = io.StringIO()
    w = csv.writer(buf)
    w.writerow(_CSV_FIELDS)
    for d in docs:
        f = (d.get("result") or {}).get("fields") or {}
        w.writerow([_safe(v) for v in [d.get("filename"), f.get("supplier_name"), f.get("invoice_number"),
                    f.get("invoice_date"), f.get("currency"), f.get("subtotal"), f.get("tax"), f.get("total"),
                    d.get("needs_review") or [], d.get("document_type"), d.get("completed_at"), d.get("expires_at"), d.get("id")]])
    return buf.getvalue()


def export_items_csv(docs: list[dict[str, Any]]) -> str:
    buf = io.StringIO()
    w = csv.writer(buf)
    w.writerow(_ITEM_FIELDS)
    for d in docs:
        res = d.get("result") or {}
        f = res.get("fields") or {}
        for item in res.get("line_items") or []:
            w.writerow([_safe(v) for v in [d.get("id"), d.get("filename"), f.get("supplier_name"), f.get("invoice_number"),
                        item.get("line_no"), item.get("description"), item.get("sku"), item.get("quantity"),
                        item.get("unit_of_measure"), item.get("unit_price"), item.get("line_total"),
                        item.get("fields_needing_review") or []]])
    return buf.getvalue()


def export_json(docs: list[dict[str, Any]]) -> str:
    return json.dumps({"exported_at": _now().isoformat(), "count": len(docs), "invoices": [
        {"id": d["id"], "filename": d.get("filename"), "processed_at": d.get("completed_at"),
         "delete_after": d.get("expires_at"), "result": d.get("result")} for d in docs]}, indent=2, default=str)
