"""Saved invoice results for the web app (approved policy, 2026-11-30).

- The extracted RESULT is saved, and (owner decision, 2026-11-30) the ORIGINAL uploaded
  file too, so customers can look at it again next to the result. Originals are
  encrypted with their own key (HKDF label "ramvora:originals:v1"), stored as files
  under ORIGINALS_DIR (next to the database by default), and deleted together with
  their result: by the customer, with the account, or at the retention date. API
  uploads (/v1/...) are never saved; only uploads made in the web app are.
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
import logging
import os
import re
import shutil
import uuid
from datetime import datetime, timedelta, timezone
from decimal import Decimal, InvalidOperation
from typing import Any, Iterable

from cryptography.fernet import Fernet, InvalidToken

from app.security import _connect

logger = logging.getLogger(__name__)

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


def _originals_fernet() -> Fernet:
    """Key for original files, independent of the results key (same secret, different HKDF label)."""
    own = os.getenv("RESULTS_ENCRYPTION_KEY", "").strip()
    if own:
        return Fernet(_derive(own, b"ramvora:originals:custom:v1"))
    base = os.getenv("API_KEY_ENCRYPTION_KEY", "").strip()
    if base:
        return Fernet(_derive(base, b"ramvora:originals:v1"))
    raise StorageNotConfigured("Original files cannot be stored encrypted.")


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


FIELD_NAMES = {"supplier_name": "Supplier", "invoice_number": "Invoice number", "invoice_date": "Invoice date",
               "currency": "Currency", "subtotal": "Subtotal", "tax": "Tax", "discount": "Discount",
               "shipping": "Shipping", "insurance": "Insurance", "fees": "Fees", "tip": "Tip", "total": "Total",
               "customer_name": "Customer", "line_items": "Line items"}


def review_reasons(result: dict[str, Any]) -> list[str]:
    """Why an invoice needs checking, in a few plain words each, for the invoice list
    (review 2026-12-21: "Line items are USD 24.00 less than the subtotal", not just "4 to check")."""
    from decimal import Decimal as D, InvalidOperation as Bad
    f = result.get("fields") or {}
    review = list(result.get("fields_needing_review") or [])
    if not review:
        return []

    def num(v: Any) -> Any:
        try:
            return D(str(v)) if v not in (None, "") else None
        except (Bad, ValueError):
            return None
    cur = f.get("currency") or ""

    def money(d: Any) -> str:
        return f"{cur + ' ' if cur else ''}{abs(d):,.2f}"
    out, covered = [], set()
    sub, tot, lines = num(f.get("subtotal")), num(f.get("total")), num(result.get("line_items_total"))
    if "line_items" in review and sub is not None and lines is not None and lines != sub:
        out.append(f"Line items are {money(lines - sub)} {'less' if lines < sub else 'more'} than the subtotal")
        covered.add("line_items")
    if "total" in review and sub is not None and tot is not None:
        parts = [k for k in ("tax", "shipping", "insurance", "fees", "tip") if num(f.get(k))]
        expected = sub - abs(num(f.get("discount")) or 0) + sum((num(f.get(k)) for k in parts), D(0))
        if expected != tot:
            words = "subtotal" + "".join(f" + {k}" for k in parts) + (" − discount" if num(f.get("discount")) else "")
            out.append(f"The total is {money(tot - expected)} {'less' if tot < expected else 'more'} than {words}")
            covered.add("total")
    for k in review:
        if k in covered:
            continue
        name = FIELD_NAMES.get(k, k.replace("_", " ").capitalize())
        if k == "line_items":
            out.append("Some line items need checking")
        elif not f.get(k):
            out.append(f"No {name.lower()} found")
        else:
            out.append(f"{name} may be wrong")
    return out[:4]


MAX_HISTORY = 100
MAX_NOTE = 1000


def _log(summary: dict[str, Any], text: str, when: str | None = None) -> None:
    """One line in the invoice's history ("Total changed from 778.32 to 754.32")."""
    history = summary.setdefault("history", [])
    history.append([when or _now().isoformat(), text[:300]])
    del history[:-MAX_HISTORY]


def record_event(account_id: int, ids: Iterable[str], text: str) -> None:
    """Add the same line to the history of several finished invoices (a download, for example).
    Never fails the action it records."""
    ids = list(dict.fromkeys(i for i in ids if isinstance(i, str)))[:500]
    if not ids:
        return
    try:
        marks = ",".join("?" for _ in ids)
        when = _now().isoformat()
        with _connect() as conn:
            rows = conn.execute(f"SELECT id, summary_enc FROM invoice_documents WHERE account_id=? AND status='done' "
                                f"AND id IN ({marks})", (account_id, *ids)).fetchall()
            updates = []
            for row in rows:
                summary = _dec(row["summary_enc"]) or {}
                _log(summary, text, when)
                updates.append((_enc(summary), row["id"], account_id))
            conn.executemany("UPDATE invoice_documents SET summary_enc=? WHERE id=? AND account_id=?", updates)
    except Exception:
        logger.exception("history_not_recorded")


def document_history(view: dict[str, Any], summary: dict[str, Any]) -> list[dict[str, str]]:
    """What happened to this invoice, oldest first. The first two lines come from the record itself,
    so invoices saved before the history existed have them too."""
    out = [{"at": view["created_at"], "text": "Uploaded" + (f" ({view['filename']})" if view.get("filename") else "")}]
    if view.get("status") == "failed":
        out.append({"at": view.get("completed_at") or view["created_at"],
                    "text": "Could not be read" + (f": {view['error']}" if view.get("error") else "")})
    elif view.get("status") == "done":
        n = summary.get("flagged_at_read")
        out.append({"at": view.get("completed_at") or view["created_at"],
                    "text": "Read by RAMVORA" + ("" if n is None else
                                                 f": {n} value{'' if n == 1 else 's'} to check" if n else ": nothing flagged")})
    out += [{"at": at, "text": text} for at, text in summary.get("history") or []]
    return out


def summarise(result: dict[str, Any], filename: str) -> dict[str, Any]:
    f = result.get("fields") or {}
    return {
        "reasons": review_reasons(result),
        "flagged_at_read": len(result.get("fields_needing_review") or []),
        "filename": filename,
        "supplier_name": f.get("supplier_name"), "invoice_number": f.get("invoice_number"),
        "invoice_date": f.get("invoice_date"), "currency": f.get("currency"),
        "subtotal": f.get("subtotal"), "tax": f.get("tax"), "total": f.get("total"),
        "needs_review": list(result.get("fields_needing_review") or []),
        "warnings": len(result.get("warnings") or []),
        "line_items": len(result.get("line_items") or []),
        "document_type": (result.get("extraction_metadata") or {}).get("document_type", "invoice"),
        "source_type": (result.get("source") or {}).get("type"),
        "tax_category": (result.get("tax_category") or {}).get("category"),
        "tax_category_status": (result.get("tax_category") or {}).get("status"),
        **({"direction": "sent", "customer_name": f.get("customer_name")} if result.get("direction") == "sent" else {}),
        **({k: result["_bundle"][k] for k in ("page_start", "page_end", "file_pages", "index", "count")}
           if isinstance(result.get("_bundle"), dict) else {}),
    }


# --------------------------------------------------------------------------- write

def start_document(account_id: int, user_id: int | None, source: str, filename: str,
                   folder_id: str | None = None) -> str:
    """Create a 'processing' record before work starts, so the customer sees its status.
    ``folder_id`` must already be checked as this account's (see ``get_folder``)."""
    _fernet()  # refuse early if results cannot be stored encrypted
    doc_id = uuid.uuid4().hex
    now = _now()
    with _connect() as conn:
        conn.execute(
            """INSERT INTO invoice_documents(id,account_id,user_id,source,status,created_at,expires_at,summary_enc,folder_id)
               VALUES (?,?,?,?, 'processing', ?, ?, ?, ?)""",
            (doc_id, account_id, user_id, source, now.isoformat(),
             (now + timedelta(days=retention_days())).isoformat(), _enc({"filename": filename}), folder_id))
    return doc_id


def complete_document(doc_id: str, result: dict[str, Any], filename: str, pages: int) -> None:
    summary = summarise(result, filename)
    result = {k: v for k, v in result.items() if k != "_bundle"}
    with _connect() as conn:
        conn.execute(
            """UPDATE invoice_documents SET status='done', completed_at=?, pages=?, review_count=?,
               summary_enc=?, result_enc=? WHERE id=?""",
            (_now().isoformat(), pages, len(summary["needs_review"]), _enc(summary), _enc(result), doc_id))


def add_bundle_document(first_id: str, result: dict[str, Any] | None, filename: str, pages: int,
                        bundle: dict[str, Any], error: str | None = None) -> str:
    """Another invoice from the same uploaded file as ``first_id`` (QA addendum 9).

    It gets its own row (own fields, own review flags, own delete button) and shares the
    first row's stored original file instead of a second copy.
    """
    with _connect() as conn:
        first = conn.execute("SELECT account_id,user_id,source,created_at,expires_at,folder_id FROM invoice_documents WHERE id=?",
                             (first_id,)).fetchone()
    doc_id = uuid.uuid4().hex
    now = _now().isoformat()
    if result is None:
        summary = {"filename": filename, **{k: bundle[k] for k in ("page_start", "page_end", "file_pages", "index", "count")}}
        with _connect() as conn:
            conn.execute(
                """INSERT INTO invoice_documents(id,account_id,user_id,source,status,pages,created_at,completed_at,
                   expires_at,summary_enc,error,original_of,folder_id) VALUES (?,?,?,?, 'failed', ?, ?, ?, ?, ?, ?, ?, ?)""",
                (doc_id, first["account_id"], first["user_id"], first["source"], pages, first["created_at"], now,
                 first["expires_at"], _enc(summary), (error or "Processing failed.")[:300], first_id, first["folder_id"]))
        return doc_id
    result = {**result, "_bundle": bundle}
    summary = summarise(result, filename)
    result.pop("_bundle")
    with _connect() as conn:
        conn.execute(
            """INSERT INTO invoice_documents(id,account_id,user_id,source,status,pages,review_count,created_at,
               completed_at,expires_at,summary_enc,result_enc,original_of,folder_id) VALUES (?,?,?,?, 'done', ?,?,?,?,?,?,?,?,?)""",
            (doc_id, first["account_id"], first["user_id"], first["source"], pages, len(summary["needs_review"]),
             first["created_at"], now, first["expires_at"], _enc(summary), _enc(result), first_id, first["folder_id"]))
    return doc_id


def add_job_document(job, result: dict[str, Any] | None, filename: str, pages: int,
                     bundle: dict[str, Any], error: str | None = None) -> str:
    """One invoice found in a large file read in the background (app/jobs.py).
    It keeps only its own pages as its original, so it is a row of its own (no original_of)."""
    doc_id = uuid.uuid4().hex
    now = _now()
    expires = (now + timedelta(days=retention_days())).isoformat()
    if result is None:
        summary = {"filename": filename, **bundle}
        with _connect() as conn:
            conn.execute(
                """INSERT INTO invoice_documents(id,account_id,user_id,source,status,pages,created_at,completed_at,
                   expires_at,summary_enc,error,folder_id,job_id) VALUES (?,?,?, 'web', 'failed', ?,?,?,?,?,?,?,?)""",
                (doc_id, job["account_id"], job["user_id"], pages, now.isoformat(), now.isoformat(), expires,
                 _enc(summary), (error or "Processing failed.")[:300], job["folder_id"], job["id"]))
        return doc_id
    summary = {**summarise({**result, "_bundle": bundle}, filename), "original_first": bundle.get("original_first")}
    with _connect() as conn:
        conn.execute(
            """INSERT INTO invoice_documents(id,account_id,user_id,source,status,pages,review_count,created_at,
               completed_at,expires_at,summary_enc,result_enc,folder_id,job_id) VALUES (?,?,?, 'web', 'done', ?,?,?,?,?,?,?,?,?)""",
            (doc_id, job["account_id"], job["user_id"], pages, len(summary["needs_review"]), now.isoformat(),
             now.isoformat(), expires, _enc(summary), _enc(result), job["folder_id"], job["id"]))
    return doc_id


def set_job_count(job_id: str) -> None:
    """When a large file is finished, every invoice from it learns how many there were in all."""
    with _connect() as conn:
        rows = conn.execute("SELECT id, summary_enc FROM invoice_documents WHERE job_id=?", (job_id,)).fetchall()
        for row in rows:
            summary = _dec(row["summary_enc"]) or {}
            summary["count"] = len(rows)
            conn.execute("UPDATE invoice_documents SET summary_enc=? WHERE id=?", (_enc(summary), row["id"]))


def fail_document(doc_id: str, message: str) -> None:
    with _connect() as conn:
        conn.execute("UPDATE invoice_documents SET status='failed', completed_at=?, error=? WHERE id=?",
                     (_now().isoformat(), message[:300], doc_id))


# --------------------------------------------------------------------------- folders
# One person can keep invoices for several clients apart. Names are encrypted at rest
# (they are often client names). Deleting a folder never deletes invoices: they become Unfiled.

MAX_FOLDERS = 200
# What a folder may hold. "both" (stored as NULL) is every folder made before 2026-12-08.
FOLDER_KINDS = ("both", "invoices", "statements")
MAX_FOLDER_NAME = 60
MAX_FOLDER_DEPTH = 3          # a folder, a folder inside it, and one more level


class FolderError(ValueError):
    """A plain message the customer sees."""


def _clean_folder_name(name: Any) -> str:
    text = " ".join(str(name or "").split())
    if not text:
        raise FolderError("Give the folder a name.")
    if len(text) > MAX_FOLDER_NAME:
        raise FolderError(f"Folder names can be up to {MAX_FOLDER_NAME} characters.")
    if text.lower() == "unfiled":
        raise FolderError("\"Unfiled\" is reserved for invoices in no folder. Pick another name.")
    return text


def list_folders(account_id: int) -> list[dict[str, Any]]:
    """This account's folders, A to Z, each with how many saved invoices ("count") and saved bank
    statements ("statements") it holds, and what it may hold ("kind")."""
    now = _now().isoformat()
    with _connect() as conn:
        rows = conn.execute("SELECT id, name_enc, created_at, kind, parent_id FROM folders WHERE account_id=?",
                            (account_id,)).fetchall()
        counts = {r["folder_id"]: r["n"] for r in conn.execute(
            "SELECT folder_id, COUNT(*) AS n FROM invoice_documents WHERE account_id=? AND expires_at>? "
            "GROUP BY folder_id", (account_id, now))}
        statements = {r["folder_id"]: r["n"] for r in conn.execute(
            "SELECT folder_id, COUNT(*) AS n FROM bank_statements WHERE account_id=? AND expires_at>? "
            "GROUP BY folder_id", (account_id, now))}
    out = [{"id": r["id"], "name": (_dec(r["name_enc"]) or {}).get("name") or "Folder",
            "created_at": r["created_at"], "count": counts.get(r["id"], 0),
            "statements": statements.get(r["id"], 0), "kind": r["kind"] or "both",
            "parent_id": r["parent_id"]} for r in rows]
    return _with_paths(out)


def _with_paths(folders: list[dict[str, Any]]) -> list[dict[str, Any]]:
    """Adds "path" ("Client A / 2025 / Receipts"), "depth" (0 = top level) and "children" (ids of the
    folders directly inside), and orders folders as a tree: each one followed by those inside it, A to Z.
    A parent that no longer exists makes the folder top level, so nothing is ever hidden."""
    by_id = {f["id"]: f for f in folders}
    for f in folders:
        if f["parent_id"] not in by_id:
            f["parent_id"] = None
        f["children"] = []
    for f in folders:
        if f["parent_id"]:
            by_id[f["parent_id"]]["children"].append(f["id"])
    out: list[dict[str, Any]] = []
    seen: set[str] = set()

    def walk(items: list[dict[str, Any]], path: str, depth: int) -> None:
        for f in sorted(items, key=lambda x: x["name"].lower()):
            if f["id"] in seen:
                continue
            seen.add(f["id"])
            f["path"], f["depth"] = (f"{path} / {f['name']}" if path else f["name"]), depth
            f["children"] = sorted(f["children"], key=lambda i: by_id[i]["name"].lower())
            out.append(f)
            walk([by_id[i] for i in f["children"]], f["path"], depth + 1)

    walk([f for f in folders if not f["parent_id"]], "", 0)
    walk([f for f in folders if f["id"] not in seen], "", 0)   # a loop of parents can never hide a folder
    return out


def _descendants(account_id: int, folder_id: str) -> list[str]:
    """Ids of every folder inside this one, at any depth (not the folder itself)."""
    by_id = {f["id"]: f for f in list_folders(account_id)}
    out: list[str] = []
    todo = list((by_id.get(folder_id) or {}).get("children") or [])
    while todo:
        i = todo.pop(0)
        if i in out:
            continue
        out.append(i)
        todo.extend(by_id[i]["children"])
    return out


def folder_accepts(folder: dict[str, Any] | None, what: str) -> bool:
    """Whether a folder may hold "invoices" or "statements"."""
    return folder is not None and folder.get("kind", "both") in ("both", what)


def _check_kind(kind: Any) -> str:
    if kind not in FOLDER_KINDS:
        raise FolderError("Choose what the folder is for: invoices and statements, invoices only, or statements only.")
    return kind


def set_folder_kind(account_id: int, folder_id: str, kind: Any) -> dict[str, Any] | None:
    """Change what a folder may hold. Refused while it holds something the new kind would not allow,
    so nothing is ever hidden or moved without the customer doing it."""
    kind = _check_kind(kind)
    folder = get_folder(account_id, folder_id)
    if not folder:
        return None
    if kind == "invoices" and folder["statements"]:
        raise FolderError(f"\"{folder['name']}\" holds {folder['statements']} bank statement(s). Move them to another "
                          "folder first, or keep it for invoices and statements.")
    if kind == "statements" and folder["count"]:
        raise FolderError(f"\"{folder['name']}\" holds {folder['count']} invoice(s). Move them to another "
                          "folder first, or keep it for invoices and statements.")
    with _connect() as conn:
        conn.execute("UPDATE folders SET kind=? WHERE id=? AND account_id=?",
                     (None if kind == "both" else kind, folder_id, account_id))
    return get_folder(account_id, folder_id)


def _unfiled_count(account_id: int) -> int:
    with _connect() as conn:
        return int(conn.execute("SELECT COUNT(*) FROM invoice_documents WHERE account_id=? AND expires_at>? "
                                "AND folder_id IS NULL", (account_id, _now().isoformat())).fetchone()[0])


def get_folder(account_id: int, folder_id: str | None) -> dict[str, Any] | None:
    if not folder_id:
        return None
    return next((f for f in list_folders(account_id) if f["id"] == folder_id), None)


def _check_unique(account_id: int, name: str, except_id: str | None = None, parent_id: str | None = None) -> None:
    """Two folders side by side can't share a name; the same name inside different folders is fine
    (e.g. "2025" inside each client's folder)."""
    for f in list_folders(account_id):
        if f["id"] != except_id and f["parent_id"] == parent_id and f["name"].lower() == name.lower():
            where = f" inside \"{get_folder(account_id, parent_id)['path']}\"" if parent_id else ""
            raise FolderError(f"You already have a folder called \"{f['name']}\"{where}.")


def create_folder(account_id: int, name: Any, kind: Any = "both", parent_id: str | None = None) -> dict[str, Any]:
    _fernet()
    kind = _check_kind(kind)
    clean = _clean_folder_name(name)
    parent_id = parent_id or None
    if parent_id is not None:
        parent = get_folder(account_id, parent_id)
        if not parent:
            raise FolderError("The folder to put it in was not found. It may have been deleted.")
        if parent["depth"] + 1 >= MAX_FOLDER_DEPTH:
            raise FolderError(f"Folders can go {MAX_FOLDER_DEPTH} levels deep. \"{parent['path']}\" is already at the "
                              "last level.")
    if len(list_folders(account_id)) >= MAX_FOLDERS:
        raise FolderError(f"You can have up to {MAX_FOLDERS} folders.")
    _check_unique(account_id, clean, parent_id=parent_id)
    folder_id = uuid.uuid4().hex
    now = _now().isoformat()
    with _connect() as conn:
        conn.execute("INSERT INTO folders(id, account_id, name_enc, created_at, kind, parent_id) VALUES (?,?,?,?,?,?)",
                     (folder_id, account_id, _enc({"name": clean}), now, None if kind == "both" else kind, parent_id))
    return get_folder(account_id, folder_id) or {"id": folder_id, "name": clean, "created_at": now, "count": 0,
                                                 "statements": 0, "kind": kind, "parent_id": parent_id}


def rename_folder(account_id: int, folder_id: str, name: Any) -> dict[str, Any] | None:
    clean = _clean_folder_name(name)
    folder = get_folder(account_id, folder_id)
    if not folder:
        return None
    _check_unique(account_id, clean, except_id=folder_id, parent_id=folder["parent_id"])
    with _connect() as conn:
        conn.execute("UPDATE folders SET name_enc=? WHERE id=? AND account_id=?",
                     (_enc({"name": clean}), folder_id, account_id))
    return get_folder(account_id, folder_id)


def move_folder(account_id: int, folder_id: str, parent_id: str | None) -> dict[str, Any] | None:
    """Put a folder (with everything inside it) inside another folder, or back at the top level (None)."""
    folder = get_folder(account_id, folder_id)
    if not folder:
        return None
    parent_id = parent_id or None
    if parent_id == folder["parent_id"]:
        return folder
    inside = _descendants(account_id, folder_id)
    if parent_id is not None:
        parent = get_folder(account_id, parent_id)
        if not parent:
            raise FolderError("The folder to put it in was not found. It may have been deleted.")
        if parent_id == folder_id or parent_id in inside:
            raise FolderError(f"\"{folder['name']}\" can't go inside itself or a folder inside it.")
        by_id = {f["id"]: f for f in list_folders(account_id)}
        levels = 1 + max([by_id[i]["depth"] - folder["depth"] for i in inside] or [0])
        if parent["depth"] + 1 + levels > MAX_FOLDER_DEPTH:
            raise FolderError(f"Folders can go {MAX_FOLDER_DEPTH} levels deep, so \"{folder['name']}\" "
                              f"can't go inside \"{parent['path']}\".")
    _check_unique(account_id, folder["name"], except_id=folder_id, parent_id=parent_id)
    with _connect() as conn:
        conn.execute("UPDATE folders SET parent_id=? WHERE id=? AND account_id=?", (parent_id, folder_id, account_id))
    return get_folder(account_id, folder_id)


def delete_folder(account_id: int, folder_id: str) -> int | None:
    """Remove the folder; its invoices move to Unfiled (never deleted). Folders inside it are kept and
    move up one level. Returns how many invoices moved."""
    folder = get_folder(account_id, folder_id)
    if not folder:
        return None
    from app.categories import forget_folder
    with _connect() as conn:
        conn.execute("UPDATE folders SET parent_id=? WHERE account_id=? AND parent_id=?",
                     (folder["parent_id"], account_id, folder_id))
        moved = conn.execute("UPDATE invoice_documents SET folder_id=NULL WHERE account_id=? AND folder_id=?",
                             (account_id, folder_id)).rowcount
        # Saved bank statements in the folder are kept too.
        conn.execute("UPDATE bank_statements SET folder_id=NULL WHERE account_id=? AND folder_id=?",
                     (account_id, folder_id))
        conn.execute("DELETE FROM folders WHERE id=? AND account_id=?", (folder_id, account_id))
    forget_folder(account_id, folder_id)
    return int(moved)


def delete_folder_and_contents(account_id: int, folder_id: str) -> dict[str, int] | None:
    """Remove the folder AND the folders inside it, and permanently delete every saved invoice and bank
    statement in all of them (with their stored original files). Returns how many of each were deleted."""
    if not get_folder(account_id, folder_id):
        return None
    from app import statement_store
    folders = [folder_id, *_descendants(account_id, folder_id)]
    marks = ",".join("?" for _ in folders)
    with _connect() as conn:
        doc_ids = [r["id"] for r in conn.execute(
            f"SELECT id FROM invoice_documents WHERE account_id=? AND folder_id IN ({marks})", (account_id, *folders))]
        st_ids = [r["id"] for r in conn.execute(
            f"SELECT id FROM bank_statements WHERE account_id=? AND folder_id IN ({marks})", (account_id, *folders))]
    invoices = sum(delete_documents(account_id, doc_ids[i:i + MAX_LIST]) for i in range(0, len(doc_ids), MAX_LIST))
    statements = sum(statement_store.delete(account_id, st_ids[i:i + 200]) for i in range(0, len(st_ids), 200))
    for fid in reversed(folders):          # deepest first, so nothing is moved up on the way
        delete_folder(account_id, fid)
    return {"invoices": invoices, "statements": statements}


def move_documents(account_id: int, ids: Iterable[str], folder_id: str | None) -> int:
    """Put these saved invoices in a folder (None = Unfiled). Invoices from one uploaded file
    move together, so a bundle is never split across folders."""
    if folder_id is not None:
        folder = get_folder(account_id, folder_id)
        if not folder:
            raise FolderError("That folder was not found. It may have been deleted.")
        if not folder_accepts(folder, "invoices"):
            raise FolderError(f"\"{folder['name']}\" is for bank statements only.")
    ids = [i for i in ids if isinstance(i, str)][:MAX_LIST]
    if not ids:
        return 0
    marks = ",".join("?" for _ in ids)
    with _connect() as conn:
        groups = {_file_id(r) for r in conn.execute(
            f"SELECT id, original_of FROM invoice_documents WHERE account_id=? AND id IN ({marks})", (account_id, *ids))}
        if not groups:
            return 0
        gm = ",".join("?" for _ in groups)
        cur = conn.execute(
            f"UPDATE invoice_documents SET folder_id=? WHERE account_id=? AND COALESCE(original_of, id) IN ({gm})",
            (folder_id, account_id, *groups))
    return int(cur.rowcount)


def _with_folder_names(account_id: int, docs: list[dict[str, Any]]) -> list[dict[str, Any]]:
    if any(d.get("folder_id") for d in docs):
        names = {f["id"]: f["path"] for f in list_folders(account_id)}
    else:
        names = {}
    for d in docs:
        d["folder_name"] = names.get(d.get("folder_id")) if d.get("folder_id") else None
    return docs


# --------------------------------------------------------------------------- read

def _tidy_name(name: Any) -> Any:
    """Invoices read before the extraction fix can hold "Co. , Ltd."; show them as "Co., Ltd."."""
    if not isinstance(name, str):
        return name
    return re.sub(r"\s+([,;])", r"\1", name)


def _tidy_result(result: Any) -> Any:
    if isinstance(result, dict) and isinstance(result.get("fields"), dict) and result["fields"].get("supplier_name"):
        result["fields"]["supplier_name"] = _tidy_name(result["fields"]["supplier_name"])
    return result


def _row_view(row) -> dict[str, Any]:
    summary = _dec(row["summary_enc"]) or {}
    if summary.get("supplier_name"):
        summary["supplier_name"] = _tidy_name(summary["supplier_name"])
    return {
        "id": row["id"], "status": row["status"], "source": row["source"], "pages": row["pages"],
        "review_count": row["review_count"], "created_at": row["created_at"],
        "completed_at": row["completed_at"], "expires_at": row["expires_at"], "error": row["error"],
        # Only offer the original if its file is really there: originals are not in backups,
        # so after a restore the database still lists files the disk no longer has.
        "original": ({"type": row["original_type"], "bytes": row["original_bytes"]}
                     if "original_type" in row.keys() and row["original_type"]
                     and os.path.exists(_original_path(_file_id(row))) else None),
        # Several invoices in one uploaded file: where this one is, and how many there were.
        "page_start": summary.get("page_start"), "page_end": summary.get("page_end"),
        "file_pages": summary.get("file_pages"), "bundle_index": summary.get("index"),
        "bundle_count": summary.get("count"),
        "original_first": summary.get("original_first"),
        "job_id": row["job_id"] if "job_id" in row.keys() else None,
        "tax_category": summary.get("tax_category"), "tax_category_status": summary.get("tax_category_status"),
        "edited": summary.get("edited") or [],
        "direction": summary.get("direction") or "received", "customer_name": summary.get("customer_name"),
        "not_duplicate": bool(summary.get("not_duplicate")),
        "reasons": summary.get("reasons"), "note": summary.get("note"),
        "folder_id": row["folder_id"] if "folder_id" in row.keys() else None,
        **{k: summary.get(k) for k in ("filename", "supplier_name", "invoice_number", "invoice_date",
                                        "currency", "total", "subtotal", "tax", "needs_review",
                                        "warnings", "line_items", "document_type", "source_type")},
    }


# The longest a website upload can take: the largest reading budget (10 minutes) plus waiting
# for a turn. A row still 'processing' after this was interrupted (a restart, a dropped upload).
STALE_PROCESSING_MINUTES = 20


def _fail_stale(conn: Any, account_id: int | None = None) -> None:
    """A crash or an interrupted upload must not leave a record stuck at 'processing' forever."""
    stale = (_now() - timedelta(minutes=STALE_PROCESSING_MINUTES)).isoformat()
    sql = "UPDATE invoice_documents SET status='failed', error='Processing did not finish.' WHERE status='processing' AND created_at<?"
    if account_id is None:
        conn.execute(sql, (stale,))
    else:
        conn.execute(sql + " AND account_id=?", (stale, account_id))


# --------------------------------------------------------------------------- possible duplicates
# Accounting review 2026-12-21: the same bill uploaded twice gets paid twice. A later invoice that
# matches an earlier one is marked as a possible duplicate; the customer decides ("Not a duplicate"
# is remembered). Nothing is merged or deleted automatically.

def _norm(text: Any) -> str:
    return re.sub(r"[^0-9a-z]", "", str(text or "").lower())


def _amount(text: Any) -> str:
    try:
        return str(Decimal(str(text)).quantize(Decimal("0.01")))
    except (InvalidOperation, ValueError, TypeError):
        return ""


def _same_bill(a: dict[str, Any], b: dict[str, Any]) -> bool:
    """Same invoice number and total (and the same supplier when both name one), or, for receipts
    without a number, the same supplier, date and total."""
    if (a.get("direction") or "received") != (b.get("direction") or "received"):
        return False
    total = _amount(a.get("total"))
    if not total or total != _amount(b.get("total")):
        return False
    sa, sb = _norm(a.get("supplier_name")), _norm(b.get("supplier_name"))
    na, nb = _norm(a.get("invoice_number")), _norm(b.get("invoice_number"))
    if na or nb:
        return na == nb and len(na) >= 2 and (not sa or not sb or sa == sb)
    return bool(sa) and sa == sb and bool(a.get("invoice_date")) and a.get("invoice_date") == b.get("invoice_date")


def _mark_duplicates(items: list[dict[str, Any]]) -> None:
    """Adds ``possible_duplicate_of`` ({id, created_at, filename}) to each later copy, oldest first wins."""
    done = sorted((d for d in items if d.get("status") == "done"), key=lambda d: d["created_at"])
    seen: list[dict[str, Any]] = []
    for d in done:
        d["possible_duplicate_of"] = None
        if not d.get("not_duplicate"):
            first = next((e for e in seen if _same_bill(e, d)), None)
            if first:
                d["possible_duplicate_of"] = {"id": first["id"], "created_at": first["created_at"],
                                              "filename": first.get("filename")}
        seen.append(d)


def list_documents(account_id: int, *, q: str = "", status: str = "", review: str = "", currency: str = "",
                   date_from: str = "", date_to: str = "", folder: str = "", job: str = "", limit: int = 50,
                   offset: int = 0) -> dict[str, Any]:
    """Newest first. Filters run on the decrypted summaries of this account only.
    ``folder``: "" = all, "unfiled" = in no folder, otherwise a folder id."""
    items, filtered = _listing(account_id, q=q, status=status, review=review, currency=currency,
                               date_from=date_from, date_to=date_to, folder=folder, job=job)
    limit = max(1, min(MAX_LIST, limit))
    return {"total": len(filtered), "items": filtered[offset: offset + limit],
            "currencies": sorted({d["currency"] for d in items if d.get("currency")}),
            # Shown as buttons above the list, across every folder.
            "needs_checking": sum(1 for d in items if d["review_count"] and d["status"] == "done"),
            "possible_duplicates": sum(1 for d in items if d.get("possible_duplicate_of"))}


def neighbours(account_id: int, doc_id: str, **filters: str) -> dict[str, Any]:
    """The invoices before and after this one in the list the customer came from (same folder, search
    and filters, same order), counting only finished ones, which can be opened. For the "Previous" /
    "Next" buttons on the invoice page (owner request 2026-12-22: go through a folder's receipts
    without going back to the list each time)."""
    _, filtered = _listing(account_id, **{k: v for k, v in filters.items() if v})
    ids = [d["id"] for d in filtered if d["status"] == "done"]
    if doc_id not in ids:
        return {"position": None, "total": len(ids), "previous": None, "next": None}
    i = ids.index(doc_id)
    return {"position": i + 1, "total": len(ids), "previous": ids[i - 1] if i else None,
            "next": ids[i + 1] if i + 1 < len(ids) else None}


def _listing(account_id: int, *, q: str = "", status: str = "", review: str = "", currency: str = "",
             date_from: str = "", date_to: str = "", folder: str = "", job: str = "") -> tuple[list, list]:
    """(every document, the ones the filters keep), in list order."""
    with _connect() as conn:
        _fail_stale(conn, account_id)     # shown as failed (and selectable) at once, not after the hourly sweep
        rows = conn.execute(
            "SELECT * FROM invoice_documents WHERE account_id=? AND expires_at>? ORDER BY created_at DESC",
            (account_id, _now().isoformat())).fetchall()
    items = _with_folder_names(account_id, [_row_view(r) for r in rows])
    # Newest upload first, but the invoices of one file in page order (page 1 first), so the list
    # reads in the same direction as "Next" on the invoice page. A large file's invoices are saved
    # one by one, which used to put its last page at the top.
    newest: dict[str, str] = {}
    for r, d in zip(rows, items):
        key = d.get("job_id") or _file_id(r)
        d["_file_key"] = key
        newest[key] = max(newest.get(key, ""), d["created_at"])
    items.sort(key=lambda d: (d["page_start"] if d.get("page_start") is not None else 0, d.get("bundle_index") or 0))
    items.sort(key=lambda d: (newest[d["_file_key"]], d["_file_key"]), reverse=True)
    for d in items:
        d.pop("_file_key")
    _mark_duplicates(items)
    needle = q.strip().lower()

    def keep(d: dict[str, Any]) -> bool:
        if job and d.get("job_id") != job:
            return False
        if folder == "unfiled" and d["folder_id"]:
            return False
        if folder and folder != "unfiled" and d["folder_id"] != folder:
            return False
        if status and d["status"] != status:
            return False
        if review == "flagged" and not d["review_count"]:
            return False
        if review == "clear" and (d["review_count"] or d["status"] != "done"):
            return False
        if review == "duplicate" and not d.get("possible_duplicate_of"):
            return False
        if currency and (d.get("currency") or "").upper() != currency.upper():
            return False
        day = d.get("invoice_date") or d["created_at"][:10]
        if date_from and day < date_from:
            return False
        if date_to and day > date_to:
            return False
        if needle:
            hay = " ".join(str(d.get(k) or "") for k in ("supplier_name", "invoice_number", "filename", "total",
                                                          "folder_name", "note")).lower()
            if needle not in hay:
                return False
        return True

    return items, [d for d in items if keep(d)]


def get_document(account_id: int, doc_id: str) -> dict[str, Any] | None:
    with _connect() as conn:
        row = conn.execute("SELECT * FROM invoice_documents WHERE id=? AND account_id=? AND expires_at>?",
                           (doc_id, account_id, _now().isoformat())).fetchone()
    if not row:
        return None
    view = _with_folder_names(account_id, [_row_view(row)])[0]
    view["result"] = _tidy_result(_dec(row["result_enc"]))
    view["history"] = document_history(view, _dec(row["summary_enc"]) or {})
    view["can_retry"] = (view["status"] == "failed" and bool(view.get("original"))
                         and (view.get("bundle_count") or 1) <= 1 and not view.get("job_id"))
    view["possible_duplicate_of"] = _duplicate_of(account_id, view)
    view["file_invoices"] = (_file_invoices(account_id, row)
                             if (view.get("bundle_count") or 0) > 1 or (view.get("job_id") and view.get("original_first"))
                             else [])
    return view


def _duplicate_of(account_id: int, view: dict[str, Any]) -> dict[str, Any] | None:
    if view.get("status") != "done" or view.get("not_duplicate"):
        return None
    with _connect() as conn:
        rows = conn.execute(
            "SELECT * FROM invoice_documents WHERE account_id=? AND status='done' AND expires_at>? AND created_at<=? AND id<>?",
            (account_id, _now().isoformat(), view["created_at"], view["id"])).fetchall()
    older = sorted((_row_view(r) for r in rows), key=lambda d: d["created_at"])
    first = next((d for d in older if _same_bill(d, view)), None)
    return {"id": first["id"], "created_at": first["created_at"], "filename": first.get("filename")} if first else None


def _file_invoices(account_id: int, row) -> list[dict[str, Any]]:
    """Where each invoice of the same uploaded file sits, in page order, so the website can switch
    to the right result when the customer pages through the original."""
    job_id = row["job_id"] if "job_id" in row.keys() else None
    with _connect() as conn:
        if job_id and (_dec(row["summary_enc"]) or {}).get("original_first"):
            # A large file read in the background: each invoice keeps its own pages; neighbours share the job.
            rows = conn.execute("SELECT * FROM invoice_documents WHERE account_id=? AND job_id=? AND expires_at>?",
                                (account_id, job_id, _now().isoformat())).fetchall()
        else:
            rows = conn.execute(
                "SELECT * FROM invoice_documents WHERE account_id=? AND COALESCE(original_of, id)=? AND expires_at>?",
                (account_id, _file_id(row), _now().isoformat())).fetchall()
    spots = []
    for r in rows:
        v = _row_view(r)
        if v.get("page_start") is None:
            continue
        spots.append({"id": v["id"], "status": v["status"], "page_start": v["page_start"],
                      "page_end": v.get("page_end") or v["page_start"], "index": v.get("bundle_index")})
    return sorted(spots, key=lambda s: (s["page_start"], s["index"] or 0))


EDITABLE_FIELDS = ("supplier_name", "invoice_number", "invoice_date", "currency", "subtotal", "tax",
                   "discount", "shipping", "insurance", "tip", "total", "customer_name")
_AMOUNT_FIELDS = {"subtotal", "tax", "discount", "shipping", "insurance", "fees", "tip", "total"}
EDITABLE_LINE_FIELDS = ("description", "quantity", "unit_price", "line_total")


def _clean_value(name: str, value: Any) -> str | None:
    """Validate one corrected value. Empty means 'not on the invoice'. Raises ValueError with a
    plain message the customer sees."""
    if value is None or (isinstance(value, str) and not value.strip()):
        return None
    text = str(value).strip()
    if name in _AMOUNT_FIELDS or name in ("quantity", "unit_price", "line_total"):
        from decimal import Decimal, InvalidOperation
        import re
        cleaned = re.sub(r"^(-?)\s*(?:US\$|N\$|\$|€|£|R)\s*", r"\1", text).replace(",", "").replace(" ", "")
        try:
            number = Decimal(cleaned)
        except InvalidOperation:
            raise ValueError(f"{name.replace('_', ' ').capitalize()} must be a number, for example 1234.56.")
        if abs(number) >= Decimal("1e12"):
            raise ValueError(f"{name.replace('_', ' ').capitalize()} is too large.")
        return str(number) if name == "quantity" else str(number.quantize(Decimal("0.01")))
    if name == "invoice_date":
        try:
            return datetime.strptime(text, "%Y-%m-%d").date().isoformat()
        except ValueError:
            raise ValueError("Invoice date must be a real date in the form YYYY-MM-DD.")
    if name == "currency":
        if not (len(text) == 3 and text.isalpha()):
            raise ValueError("Currency must be a 3-letter code, for example USD or ZAR.")
        return text.upper()
    if len(text) > 300:
        raise ValueError(f"{name.replace('_', ' ').capitalize()} is too long (300 characters at most).")
    return text


def edit_document(account_id: int, doc_id: str, fields: dict[str, Any] | None = None,
                  line_items: list[dict[str, Any]] | None = None, checked: list[str] | None = None,
                  unchecked: list[str] | None = None, not_duplicate: bool | None = None,
                  note: str | None = None) -> dict[str, Any] | None:
    """The customer corrects extracted values. The first reading of every changed value is kept
    (result.edits) so nothing is lost; a corrected field no longer needs review; summaries and
    exports use the corrected values."""
    with _connect() as conn:
        row = conn.execute("SELECT * FROM invoice_documents WHERE id=? AND account_id=? AND status='done' AND expires_at>?",
                           (doc_id, account_id, _now().isoformat())).fetchone()
    if not row:
        return None
    result, summary = _dec(row["result_enc"]) or {}, _dec(row["summary_enc"]) or {}
    current = result.setdefault("fields", {})
    edits = result.setdefault("edits", {})
    review = set(result.get("fields_needing_review") or [])
    when = _now().isoformat()
    events: list[str] = []
    name_of = lambda k: FIELD_NAMES.get(k, k.replace("_", " ").capitalize())
    shown = lambda v: "empty" if v in (None, "") else str(v)
    for name, value in (fields or {}).items():
        if name not in EDITABLE_FIELDS:
            raise ValueError(f"{name} cannot be edited.")
        new = _clean_value(name, value)
        old = current.get(name)
        if new == old:
            continue
        first = edits.get(name, {}).get("original", old)
        edits[name] = {"original": first, "value": new, "edited_at": when}
        events.append(f"{name_of(name)} changed from {shown(old)} to {shown(new)}")
        current[name] = new
        review.discard(name)
    # The customer looked at a flagged value and says it is right (it turns green), or takes that back.
    marks = result.setdefault("checked_fields", {})
    for name in checked or []:
        # The list as a whole (line items don't add up to the subtotal) can be checked once no single
        # line is flagged; a flagged line is still checked on its own row.
        if name == "line_items" and any(i.get("fields_needing_review") for i in result.get("line_items") or []):
            raise ValueError("Mark line items as checked one line at a time.")
        if name in review:
            marks[name] = {"checked_at": when}
            review.discard(name)
            events.append(f"{name_of(name)} marked as checked")
    for name in unchecked or []:
        if marks.pop(name, None) is not None:
            review.add(name)
            events.append(f"{name_of(name)} marked to check again")
    if not marks:
        result.pop("checked_fields", None)
    lines = result.get("line_items") or []
    for change in line_items or []:
        target = next((i for i in lines if i.get("line_no") == change.get("line_no")), None)
        if target is None:
            raise ValueError("That line was not found on this invoice.")
        if change.get("remove"):
            # A line that is not an item ("2022" read as an amount): taken off the invoice. It is kept
            # in removed_lines, so nothing read is lost (bookkeeper review 2026-12-22).
            lines.remove(target)
            result.setdefault("removed_lines", []).append({**target, "removed_at": when})
            events.append(f"Line {target.get('line_no')} removed ({target.get('description') or 'no description'}, "
                          f"{shown(target.get('line_total'))})")
            continue
        for name in EDITABLE_LINE_FIELDS:
            if name not in change:
                continue
            new = _clean_value(name, change[name])
            if new == target.get(name):
                continue
            line_edits = target.setdefault("edits", {})
            first = line_edits.get(name, {}).get("original", target.get(name))
            line_edits[name] = {"original": first, "value": new, "edited_at": when}
            events.append(f"Line {target.get('line_no')} {name.replace('_', ' ')} changed from {shown(target.get(name))} to {shown(new)}")
            target[name] = new
            target["fields_needing_review"] = [f for f in (target.get("fields_needing_review") or []) if f != name]
        # The customer looked at the line and says it is right ("Check" -> "Checked"), or takes that back.
        if change.get("checked") is True and target.get("fields_needing_review"):
            target["checked"] = {"fields": list(target["fields_needing_review"]), "checked_at": when}
            target["fields_needing_review"] = []
            events.append(f"Line {target.get('line_no')} marked as checked")
        elif change.get("checked") is False and target.get("checked"):
            target["fields_needing_review"] = sorted(set(target.get("fields_needing_review") or [])
                                                     | set(target.pop("checked").get("fields") or []))
            events.append(f"Line {target.get('line_no')} marked to check again")
    if line_items:
        result["line_items"] = lines
        totals = [_line_amount(i.get("line_total")) for i in lines]
        if "line_items_total" in result or lines:
            result["line_items_total"] = (f"{sum(t for t in totals if t is not None):.2f}"
                                          if lines and all(t is not None for t in totals) else None)
        summary["line_items"] = len(lines)
    # Cleared by working on the lines themselves, not as a side effect of correcting another value
    # (review 2026-12-21: the invoice list said "4 to check" while the page listed 3).
    if line_items and lines and not any(i.get("fields_needing_review") for i in lines):
        review.discard("line_items")
    elif any(change.get("checked") is False for change in line_items or []) and any(i.get("fields_needing_review") for i in lines):
        review.add("line_items")
    result["fields_needing_review"] = sorted(review)
    if "review_required" in result:
        result["review_required"] = bool(review)
    for key in ("supplier_name", "invoice_number", "invoice_date", "currency", "subtotal", "tax", "total"):
        summary[key] = current.get(key)
    if result.get("direction") == "sent":
        summary["customer_name"] = current.get("customer_name")
    summary["needs_review"] = sorted(review)
    summary["edited"] = sorted(edits) + (["line_items"] if any(i.get("edits") for i in lines) else [])
    if not_duplicate is not None and bool(not_duplicate) != bool(summary.get("not_duplicate")):
        summary["not_duplicate"] = bool(not_duplicate)   # "Not a duplicate" on a possible duplicate, or taken back
        events.append("Marked as not a duplicate" if not_duplicate else "Duplicate warning turned back on")
    if note is not None:
        text = note.strip()
        if len(text) > MAX_NOTE:
            raise ValueError(f"A note can be up to {MAX_NOTE} characters.")
        if text != (summary.get("note") or ""):
            events.append("Note removed" if not text else "Note changed" if summary.get("note") else "Note added")
            if text:
                summary["note"] = text
            else:
                summary.pop("note", None)
    summary["reasons"] = review_reasons(result)
    for text in events:
        _log(summary, text, when)
    with _connect() as conn:
        conn.execute("UPDATE invoice_documents SET summary_enc=?, result_enc=?, review_count=? WHERE id=? AND account_id=?",
                     (_enc(summary), _enc(result), len(review), doc_id, account_id))
    return get_document(account_id, doc_id)


def set_tax_category(account_id: int, doc_id: str, category_id: str, line_no: int | None = None,
                     all_lines: bool = False) -> dict[str, Any] | None:
    """The customer sets the category of an invoice (or of one line). Returns the updated document."""
    from app import custom_categories as cc
    from app.categories import BY_ID, DISCLAIMER, custom_block
    cat = BY_ID.get(category_id)
    own = None if cat else cc.get(account_id, category_id)
    if cat is None and own is None:
        raise ValueError("Unknown category.")
    with _connect() as conn:
        row = conn.execute("SELECT * FROM invoice_documents WHERE id=? AND account_id=? AND status='done' AND expires_at>?",
                           (doc_id, account_id, _now().isoformat())).fetchone()
    if not row:
        return None
    result, summary = _dec(row["result_enc"]) or {}, _dec(row["summary_enc"]) or {}
    lines = result.get("line_items") or []
    cid, cname, cline = (cat.id, cat.name, cat.line) if cat else (own["id"], own["name"], own["schedule_c_line"])
    if line_no is None:
        if cat:
            block = {"category": cat.id, "name": cat.name, "schedule_c_line": cat.line, "status": "customer_set",
                     "reason": "You set this category.", "disclaimer": DISCLAIMER}
            if cat.note:
                block["note"] = cat.note
        else:
            block = custom_block(own, "customer_set", "You set this category.")
        result["tax_category"] = block
        # Lines change only when the customer asks for it ("Apply to all lines"). Owner request
        # 2026-12-14: changing the invoice's category must not change the lines by itself.
        if all_lines:
            for item in lines:
                item["tax_category"] = {"category": cid, "schedule_c_line": cline, "status": "from_invoice",
                                        **({"name": cname} if own else {})}
        summary["tax_category"], summary["tax_category_status"] = cid, "customer_set"
        _log(summary, f"Tax category set to {cname}" + (" (all lines too)" if all_lines else ""))
    else:
        target = next((i for i in lines if i.get("line_no") == line_no), None)
        if target is None:
            raise ValueError("That line was not found on this invoice.")
        target["tax_category"] = {"category": cid, "schedule_c_line": cline, "status": "customer_set",
                                  **({"name": cname} if own else {})}
        _log(summary, f"Line {line_no} tax category set to {cname}")
        _invoice_from_lines(account_id, result, summary, lines)
    with _connect() as conn:
        conn.execute("UPDATE invoice_documents SET summary_enc=?, result_enc=? WHERE id=? AND account_id=?",
                     (_enc(summary), _enc(result), doc_id, account_id))
    # Choosing a line's category means the customer has gone through that line: its "Check" becomes
    # "Checked", the same as clicking it (owner request 2026-12-22; still undone by clicking it).
    # "Apply to all lines" does this for every line. Lines with nothing flagged are left alone.
    touched = lines if (line_no is None and all_lines) else [i for i in lines if line_no is not None and i.get("line_no") == line_no]
    flagged = [{"line_no": i.get("line_no"), "checked": True} for i in touched if i.get("fields_needing_review")]
    if flagged:
        edit_document(account_id, doc_id, line_items=flagged)
    return get_document(account_id, doc_id)


def _line_amount(value: Any) -> Decimal | None:
    try:
        return Decimal(str(value).replace(",", "")) if value not in (None, "") else None
    except InvalidOperation:
        return None


def _invoice_from_lines(account_id: int, result: dict, summary: dict, lines: list[dict]) -> None:
    """Once the customer has set the category of every line one by one, the invoice's category follows
    and shows as set by them (owner request 2026-12-22). Lines with different categories: the invoice
    takes the one with the largest amount. Lines given the invoice's category ("Apply to all lines")
    leave the invoice as the customer set it. No supplier rule is saved from this."""
    from app import custom_categories as cc
    from app.categories import BY_ID, DISCLAIMER, custom_block
    cats = [(i.get("tax_category") or {}) for i in lines]
    if not lines or any(c.get("status") != "customer_set" for c in cats):
        return
    amounts: dict[str, Decimal] = {}
    for item, c in zip(lines, cats):
        try:
            amount = abs(Decimal(str(item.get("line_total") or 0)))
        except InvalidOperation:
            amount = Decimal(0)
        amounts[c["category"]] = amounts.get(c["category"], Decimal(0)) + amount
    chosen = max(amounts, key=lambda k: (amounts[k], k == cats[0]["category"]))
    mixed = len(amounts) > 1
    reason = ("You set a category on every line; the lines have different categories, so the invoice shows "
              "the one with the largest amount." if mixed else "You set this category on every line.")
    cat = BY_ID.get(chosen)
    if cat:
        block = {"category": cat.id, "name": cat.name, "schedule_c_line": cat.line, "status": "customer_set",
                 "reason": reason, "disclaimer": DISCLAIMER}
        if cat.note:
            block["note"] = cat.note
    else:
        own = cc.get(account_id, chosen)
        if own is None:
            return
        block = custom_block(own, "customer_set", reason)
    before = (result.get("tax_category") or {})
    result["tax_category"] = block
    summary["tax_category"], summary["tax_category_status"] = chosen, "customer_set"
    if (before.get("category"), before.get("status")) != (chosen, "customer_set"):
        _log(summary, f"Tax category set to {block.get('name') or chosen} (from the line categories)")


def bundle_documents(account_id: int, first_id: str) -> list[dict[str, Any]]:
    """All invoices saved from one uploaded file, in page order."""
    with _connect() as conn:
        rows = conn.execute("SELECT * FROM invoice_documents WHERE account_id=? AND (id=? OR original_of=?) "
                            "AND expires_at>?", (account_id, first_id, first_id, _now().isoformat())).fetchall()
    docs = _with_folder_names(account_id, [_row_view(r) for r in rows])
    return sorted(docs, key=lambda d: (d.get("page_start") or 0))


def folder_documents(account_id: int, folder: str, cap: int = 5000) -> list[dict[str, Any]]:
    """Every finished invoice in a folder ("unfiled" = in no folder, "all" = every one), oldest first, for a whole-folder export."""
    sql = "SELECT * FROM invoice_documents WHERE account_id=? AND expires_at>? AND status='done'"
    args: list[Any] = [account_id, _now().isoformat()]
    if folder == "all":
        pass                                  # every finished invoice of the account
    elif folder == "unfiled":
        sql += " AND folder_id IS NULL"
    else:
        sql += " AND folder_id=?"
        args.append(folder)
    with _connect() as conn:
        rows = conn.execute(sql + " ORDER BY created_at, id LIMIT ?", (*args, cap)).fetchall()
    docs = _with_folder_names(account_id, [_row_view(r) for r in rows])
    for d, r in zip(docs, rows):
        d["result"] = _tidy_result(_dec(r["result_enc"]))
    return docs


def set_direction(account_id: int, doc_id: str, direction: str | None) -> dict[str, Any] | None:
    """Switch one invoice between "bill I received" (None) and "invoice I sent" ("sent")."""
    from app import sales
    with _connect() as conn:
        row = conn.execute("SELECT * FROM invoice_documents WHERE id=? AND account_id=? AND status='done' AND expires_at>?",
                           (doc_id, account_id, _now().isoformat())).fetchone()
    if not row:
        return None
    result, old = _dec(row["result_enc"]) or {}, _dec(row["summary_enc"]) or {}
    if direction == sales.SENT:
        sales.apply(result, sales.SENT)
    else:
        sales.unapply(result)
        try:
            from app.categories import categorise
            categorise(result, account_id, row["folder_id"] if "folder_id" in row.keys() else None)
        except Exception:
            logger.exception("tax_category_failed")
    summary = summarise(result, old.get("filename") or "")
    for key in ("page_start", "page_end", "file_pages", "index", "count", "original_first", "edited",
                "note", "history", "not_duplicate", "flagged_at_read"):
        if key in old:
            summary[key] = old[key]
    if (old.get("direction") == sales.SENT) != (direction == sales.SENT):
        _log(summary, "Changed to an invoice I sent" if direction == sales.SENT else "Changed to a bill I received")
    with _connect() as conn:
        conn.execute("UPDATE invoice_documents SET summary_enc=?, result_enc=?, review_count=? WHERE id=? AND account_id=?",
                     (_enc(summary), _enc(result), len(summary["needs_review"]), doc_id, account_id))
    return get_document(account_id, doc_id)


def get_documents(account_id: int, ids: Iterable[str]) -> list[dict[str, Any]]:
    out = []
    for doc_id in list(dict.fromkeys(ids))[:MAX_LIST]:
        doc = get_document(account_id, doc_id)
        if doc and doc["status"] == "done":
            out.append(doc)
    return out


# --------------------------------------------------------------------------- original files

ORIGINAL_TYPES = {
    ".pdf": "application/pdf", ".png": "image/png", ".jpg": "image/jpeg", ".jpeg": "image/jpeg",
    ".webp": "image/webp", ".tif": "image/tiff", ".tiff": "image/tiff", ".bmp": "image/bmp",
}


def keep_originals() -> bool:
    return os.getenv("KEEP_ORIGINAL_FILES", "1").strip().lower() not in ("0", "false", "no", "off")


def originals_dir() -> str:
    from app.security import _db_path
    return os.getenv("ORIGINALS_DIR") or os.path.join(os.path.dirname(os.path.abspath(_db_path())), "originals")


def _file_id(row) -> str:
    """The row whose id names the stored original (itself, or the first invoice of its file)."""
    return (row["original_of"] if "original_of" in row.keys() and row["original_of"] else row["id"])


def _original_path(doc_id: str) -> str:
    if not doc_id or not all(c in "0123456789abcdef" for c in doc_id):
        raise ValueError("bad document id")
    return os.path.join(originals_dir(), doc_id + ".bin")


def save_original(doc_id: str, data: bytes, filename: str) -> str | None:
    """Encrypt and store the uploaded file. Returns None (and never fails the upload) when it
    is switched off, the type is unknown, or the disk is too full (ORIGINALS_MIN_FREE_MB)."""
    if not keep_originals() or not data:
        return None
    content_type = ORIGINAL_TYPES.get(os.path.splitext(filename)[1].lower())
    if not content_type:
        return None
    folder = originals_dir()
    os.makedirs(folder, mode=0o700, exist_ok=True)
    token = _originals_fernet().encrypt(data)
    min_free = int(os.getenv("ORIGINALS_MIN_FREE_MB", "200")) * 1024 * 1024
    if shutil.disk_usage(folder).free - len(token) < min_free:
        return "disk_full"
    path = _original_path(doc_id)
    tmp = path + ".tmp"
    with open(tmp, "wb") as fh:
        fh.write(token)
    os.replace(tmp, path)
    with _connect() as conn:
        conn.execute("UPDATE invoice_documents SET original_type=?, original_bytes=? WHERE id=? OR original_of=?",
                     (content_type, len(data), doc_id, doc_id))
    return "saved"


def load_original(account_id: int, doc_id: str) -> tuple[bytes, str, str] | None:
    """(data, content_type, filename) for this account's document, or None."""
    with _connect() as conn:
        row = conn.execute("SELECT id, original_of, original_type, summary_enc FROM invoice_documents "
                           "WHERE id=? AND account_id=? AND expires_at>?",
                           (doc_id, account_id, _now().isoformat())).fetchone()
    if not row or not row["original_type"]:
        return None
    try:
        with open(_original_path(_file_id(row)), "rb") as fh:
            data = _originals_fernet().decrypt(fh.read())
    except (OSError, ValueError, InvalidToken):
        return None
    filename = (_dec(row["summary_enc"]) or {}).get("filename") or "invoice"
    return data, row["original_type"], filename


def remove_original_files(doc_ids: Iterable[str]) -> int:
    removed = 0
    for doc_id in doc_ids:
        try:
            os.remove(_original_path(doc_id))
            removed += 1
        except (OSError, ValueError):
            pass
    return removed


def sweep_orphan_originals() -> int:
    """Delete stored originals whose result no longer exists (crash, account deletion, expiry)."""
    folder = originals_dir()
    if not os.path.isdir(folder):
        return 0
    with _connect() as conn:
        live = {_file_id(r) for r in conn.execute(
            "SELECT id, original_of FROM invoice_documents WHERE original_type IS NOT NULL")}
    stale = []
    for name in os.listdir(folder):
        doc_id = name.split(".", 1)[0]
        if doc_id not in live:
            stale.append(doc_id)
            if name.endswith(".tmp"):
                try:
                    os.remove(os.path.join(folder, name))
                except OSError:
                    pass
    return remove_original_files(stale)


# --------------------------------------------------------------------------- delete and retention

def _unneeded_files(conn, file_ids: set[str]) -> list[str]:
    """Of these stored originals, the ones no remaining row points at (safe to delete)."""
    if not file_ids:
        return []
    marks = ",".join("?" for _ in file_ids)
    still = {r["f"] for r in conn.execute(
        f"SELECT COALESCE(original_of, id) AS f FROM invoice_documents WHERE COALESCE(original_of, id) IN ({marks})",
        tuple(file_ids))}
    return sorted(file_ids - still)


def delete_documents(account_id: int, ids: Iterable[str] | None = None) -> int:
    """Delete some (ids) or all (ids=None) of this account's saved results."""
    with _connect() as conn:
        if ids is None:
            files = {_file_id(r) for r in conn.execute(
                "SELECT id, original_of FROM invoice_documents WHERE account_id=?", (account_id,))}
            cur = conn.execute("DELETE FROM invoice_documents WHERE account_id=?", (account_id,))
        else:
            ids = [i for i in ids if isinstance(i, str)][:MAX_LIST]
            if not ids:
                return 0
            marks = ",".join("?" for _ in ids)
            files = {_file_id(r) for r in conn.execute(
                f"SELECT id, original_of FROM invoice_documents WHERE account_id=? AND id IN ({marks})", (account_id, *ids))}
            cur = conn.execute(f"DELETE FROM invoice_documents WHERE account_id=? AND id IN ({marks})", (account_id, *ids))
        # One file can serve several invoices from the same upload: keep it while any of them remain.
        gone = _unneeded_files(conn, files)
    remove_original_files(gone)
    return int(cur.rowcount)


def purge_expired() -> dict[str, int]:
    """Delete results past their retention date, plus expired sessions and email links."""
    now = _now().isoformat()
    with _connect() as conn:
        expired_files = {_file_id(r) for r in conn.execute(
            "SELECT id, original_of FROM invoice_documents WHERE expires_at<=?", (now,))}
        docs = conn.execute("DELETE FROM invoice_documents WHERE expires_at<=?", (now,)).rowcount
        statements = conn.execute("DELETE FROM bank_statements WHERE expires_at<=?", (now,)).rowcount
        expired = _unneeded_files(conn, expired_files)
        sessions = conn.execute("DELETE FROM sessions WHERE expires_at<=?", (now,)).rowcount
        tokens = conn.execute("DELETE FROM email_tokens WHERE expires_at<=?", (now,)).rowcount
        # Raw usage rows are only needed for the current period and recent history:
        # keep 400 days so the table cannot grow forever.
        conn.execute("DELETE FROM api_usage WHERE used_at<?", ((_now() - timedelta(days=400)).isoformat(),))
        _fail_stale(conn)
    originals = remove_original_files(expired) + sweep_orphan_originals()
    return {"results": int(docs), "statements": int(statements), "sessions": int(sessions), "email_links": int(tokens), "original_files": originals}


# --------------------------------------------------------------------------- export

# New columns are added at the END so spreadsheets and imports built on the old layout keep working.
_CSV_FIELDS = ["filename", "supplier_name", "invoice_number", "invoice_date", "currency", "subtotal", "tax",
               "total", "needs_review", "document_type", "processed_at", "delete_after", "id",
               "tax_category", "schedule_c_line", "tax_category_status", "tax_category_note", "edited_fields",
               "folder"]
_ITEM_FIELDS = ["invoice_id", "filename", "supplier_name", "invoice_number", "line_no", "description", "sku",
                "quantity", "unit_of_measure", "unit_price", "line_total", "needs_review",
                "tax_category", "schedule_c_line", "tax_category_status", "folder"]
_CATEGORY_NOTE = "Suggested category, not tax advice. Confirm with your tax professional."


def _cat_name(category_id: str | None, own_name: str | None = None) -> str:
    """Built-in category name, or the name stored with one of the customer's own categories."""
    from app.categories import BY_ID
    if category_id in BY_ID:
        return BY_ID[category_id].name
    from app import custom_categories as cc
    return str(own_name or "") if cc.is_custom(category_id) else ""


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
    # Invoices the customer sent add two columns at the end; files without them are unchanged.
    sales = any((d.get("result") or {}).get("direction") == "sent" for d in docs)
    # Shipping and insurance columns are added at the very end, only when an invoice has one,
    # so the total can be reconciled; files without them keep their old columns.
    charges = any(((d.get("result") or {}).get("fields") or {}).get(k) for d in docs for k in ("shipping", "insurance"))
    tips = any(((d.get("result") or {}).get("fields") or {}).get("tip") for d in docs)
    fees = any(((d.get("result") or {}).get("fields") or {}).get("fees") for d in docs)
    w.writerow(_CSV_FIELDS + (["type", "customer_name"] if sales else []) + (["shipping", "insurance"] if charges else [])
               + (["tip"] if tips else []) + (["fees"] if fees else []))
    for d in docs:
        f = (d.get("result") or {}).get("fields") or {}
        tc = (d.get("result") or {}).get("tax_category") or {}
        sent = (d.get("result") or {}).get("direction") == "sent"
        w.writerow([_safe(v) for v in [d.get("filename"), f.get("supplier_name"), f.get("invoice_number"),
                    f.get("invoice_date"), f.get("currency"), f.get("subtotal"), f.get("tax"), f.get("total"),
                    d.get("needs_review") or [], d.get("document_type"), d.get("completed_at"), d.get("expires_at"), d.get("id"),
                    _cat_name(tc.get("category"), tc.get("name")), tc.get("schedule_c_line"), tc.get("status"),
                    _CATEGORY_NOTE if tc else "", d.get("edited") or [], d.get("folder_name")]
                    + ([("sent" if sent else "received"), f.get("customer_name") if sent else ""] if sales else [])
                    + ([f.get("shipping"), f.get("insurance")] if charges else [])
                    + ([f.get("tip")] if tips else []) + ([f.get("fees")] if fees else [])])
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
                        item.get("fields_needing_review") or [],
                        _cat_name((item.get("tax_category") or {}).get("category"), (item.get("tax_category") or {}).get("name")),
                        (item.get("tax_category") or {}).get("schedule_c_line"),
                        (item.get("tax_category") or {}).get("status"), d.get("folder_name")]])
    return buf.getvalue()


def export_json(docs: list[dict[str, Any]]) -> str:
    return json.dumps({"exported_at": _now().isoformat(), "count": len(docs), "invoices": [
        {"id": d["id"], "filename": d.get("filename"), "folder": d.get("folder_name"), "processed_at": d.get("completed_at"),
         "delete_after": d.get("expires_at"), "result": d.get("result")} for d in docs]}, indent=2, default=str)
