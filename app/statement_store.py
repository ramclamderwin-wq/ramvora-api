"""Saved bank statements, filed in the customer's folders (owner request 2026-12-08).

Same rules as saved invoices (app/invoice_store.py):
- the statement (every transaction) is encrypted with RESULTS_ENCRYPTION_KEY before it is stored;
- every record belongs to one account, and every read, change and delete is filtered by it;
- records are deleted automatically after RESULTS_RETENTION_DAYS (90 by default), with the account,
  or whenever the customer deletes them;
- folders are the invoice folders: one folder per client holds both. Deleting a folder never deletes
  a statement; it moves to Unfiled.
The PDF itself is not kept, only what was read from it (and the customer's corrections).
Only used while BANK_STATEMENTS=on.
"""
from __future__ import annotations

import uuid
from datetime import timedelta
from decimal import Decimal, InvalidOperation
from typing import Any, Iterable

from app.invoice_store import (MAX_LIST, FolderError, _dec, _enc, _now, folder_accepts, get_folder,
                               list_folders, retention_days)
from app.security import _connect

_SUMMARY_KEYS = ("filename", "document_type", "currency", "period_start", "period_end", "opening_balance",
                 "closing_balance", "total_money_in", "total_money_out", "transaction_count", "flagged_count")


def _money(v: Any) -> Decimal:
    try:
        return Decimal(str(v)) if v not in (None, "") else Decimal("0")
    except InvalidOperation:
        return Decimal("0")


_UNSURE = ("check", "uncategorised")


def categories_to_check(statement: dict[str, Any]) -> int:
    """Rows whose category is only a guess (or missing): the list shows them, even when the totals
    add up, so the customer knows to look (owner request 2026-12-16)."""
    return sum(1 for r in statement.get("transactions") or [] if r.get("category_status") in _UNSURE)


def _summary(statement: dict[str, Any]) -> dict[str, Any]:
    summary = {k: statement.get(k) for k in _SUMMARY_KEYS}
    summary["balance_matches"] = (statement.get("check") or {}).get("balance_matches")
    summary["categories_to_check"] = categories_to_check(statement)
    return summary


def _recheck(statement: dict[str, Any]) -> None:
    """Totals, the balance check and the count of rows to look at, from the rows as they are now
    (after the customer's corrections). Card statements: previous + out - in = new."""
    rows = statement.get("transactions") or []
    tin = sum((_money(r.get("money_in")) for r in rows), Decimal("0"))
    tout = sum((_money(r.get("money_out")) for r in rows), Decimal("0"))
    statement["total_money_in"], statement["total_money_out"] = f"{tin:.2f}", f"{tout:.2f}"
    statement["transaction_count"] = len(rows)
    statement["flagged_count"] = sum(1 for r in rows if r.get("needs_review"))
    opening, closing = statement.get("opening_balance"), statement.get("closing_balance")
    if opening is None or closing is None:
        from app.bank_statements import printed_totals_check
        statement["check"] = (printed_totals_check(tout, tin, statement.get("printed_totals"))
                              or {"balance_matches": None, "difference": None})
        return
    card = statement.get("document_type") == "credit_card_statement"
    diff = (_money(opening) + (tout - tin if card else tin - tout)) - _money(closing)
    statement["check"] = {"balance_matches": diff == 0, "difference": f"{diff:.2f}"}


def check_folder(account_id: int, folder_id: str) -> dict[str, Any]:
    folder = get_folder(account_id, folder_id)
    if not folder:
        raise FolderError("That folder was not found. It may have been deleted.")
    if not folder_accepts(folder, "statements"):
        raise FolderError(f"\"{folder['name']}\" is for invoices only.")
    return folder


def folder_statements(account_id: int, folder: str, cap: int = 2000) -> list[dict[str, Any]]:
    """Every saved statement in a folder ("unfiled" = in no folder), oldest first, for a folder export."""
    sql = "SELECT result_enc FROM bank_statements WHERE account_id=? AND expires_at>?"
    args: list[Any] = [account_id, _now().isoformat()]
    if folder == "unfiled":
        sql += " AND folder_id IS NULL"
    else:
        sql += " AND folder_id=?"
        args.append(folder)
    with _connect() as conn:
        rows = conn.execute(sql + " ORDER BY created_at, id LIMIT ?", (*args, cap)).fetchall()
    from app import transaction_categories
    out = [_dec(r["result_enc"]) or {} for r in rows]
    for st in out:   # statements saved before categories existed
        transaction_categories.categorise(st, account_id, None if folder == "unfiled" else folder, only_missing=True)
    return out


def save(account_id: int, user_id: int | None, statement: dict[str, Any], folder_id: str | None) -> dict[str, Any]:
    """Store a statement that was just read. ``folder_id`` must already be checked (``get_folder``)."""
    now = _now()
    sid = uuid.uuid4().hex
    expires = (now + timedelta(days=retention_days())).isoformat()
    with _connect() as conn:
        conn.execute("""INSERT INTO bank_statements(id, account_id, user_id, folder_id, created_at, updated_at,
                        expires_at, summary_enc, result_enc) VALUES (?,?,?,?,?,?,?,?,?)""",
                     (sid, account_id, user_id, folder_id, now.isoformat(), now.isoformat(), expires,
                      _enc(_summary(statement)), _enc(statement)))
    return {"id": sid, "folder_id": folder_id, "created_at": now.isoformat(), "expires_at": expires}


def _view(row, names: dict[str, str]) -> dict[str, Any]:
    summary = _dec(row["summary_enc"]) or {}
    return {"id": row["id"], "folder_id": row["folder_id"],
            "folder_name": names.get(row["folder_id"]) if row["folder_id"] else None,
            "created_at": row["created_at"], "updated_at": row["updated_at"], "expires_at": row["expires_at"],
            **{k: summary.get(k) for k in (*_SUMMARY_KEYS, "balance_matches", "categories_to_check")}}


def _names(account_id: int) -> dict[str, str]:
    return {f["id"]: f["path"] for f in list_folders(account_id)}


def list_statements(account_id: int, *, folder: str = "", limit: int = 50, offset: int = 0) -> dict[str, Any]:
    """Newest first. ``folder``: "" = all, "unfiled" = in no folder, otherwise a folder id."""
    sql = "SELECT * FROM bank_statements WHERE account_id=? AND expires_at>?"
    args: list[Any] = [account_id, _now().isoformat()]
    if folder == "unfiled":
        sql += " AND folder_id IS NULL"
    elif folder:
        sql += " AND folder_id=?"
        args.append(folder)
    with _connect() as conn:
        rows = conn.execute(sql + " ORDER BY created_at DESC", args).fetchall()
    names = _names(account_id)
    limit = max(1, min(MAX_LIST, limit))
    page = rows[offset: offset + limit]
    items = [_view(r, names) for r in page]
    for row, item in zip(page, items):
        if item.get("categories_to_check") is None:
            item["categories_to_check"] = _backfill_count(account_id, row)
    return {"total": len(rows), "items": items}


def _backfill_count(account_id: int, row) -> int:
    """A statement saved before the list showed category checks: counted once, from its rows with the
    same suggestions it gets when opened, and kept in its summary (nothing else changes)."""
    from app import transaction_categories
    statement = _dec(row["result_enc"]) or {}
    transaction_categories.categorise(statement, account_id, row["folder_id"], only_missing=True)
    summary = _dec(row["summary_enc"]) or {}
    summary["categories_to_check"] = count = categories_to_check(statement)
    with _connect() as conn:
        conn.execute("UPDATE bank_statements SET summary_enc=? WHERE id=? AND account_id=?",
                     (_enc(summary), row["id"], account_id))
    return count


def get_statement(account_id: int, sid: str) -> dict[str, Any] | None:
    with _connect() as conn:
        row = conn.execute("SELECT * FROM bank_statements WHERE id=? AND account_id=? AND expires_at>?",
                           (sid, account_id, _now().isoformat())).fetchone()
    if not row:
        return None
    view = _view(row, _names(account_id))
    view["statement"] = _dec(row["result_enc"]) or {}
    # Statements saved before categories existed get suggestions when they are opened.
    from app import transaction_categories
    transaction_categories.categorise(view["statement"], account_id, row["folder_id"], only_missing=True)
    return view


def save_rows(account_id: int, sid: str, rows: list[dict[str, Any]]) -> dict[str, Any] | None:
    """Keep the customer's corrections: the rows replace the stored ones and the totals are re-checked."""
    with _connect() as conn:
        row = conn.execute("SELECT result_enc FROM bank_statements WHERE id=? AND account_id=? AND expires_at>?",
                           (sid, account_id, _now().isoformat())).fetchone()
        if not row:
            return None
        statement = _dec(row["result_enc"]) or {}
        old = statement.get("transactions") or []
        from app import custom_categories as cc
        from app import transaction_categories as tc
        own = cc.all_for(account_id)
        statement["transactions"] = [{
            "date": r.get("date"), "description": r.get("description") or "",
            "money_out": r.get("money_out"), "money_in": r.get("money_in"), "balance": r.get("balance"),
            "page": (old[i].get("page") if i < len(old) else None),
            "needs_review": bool(r.get("needs_review")) and not r.get("checked"),
            **({"checked": True} if r.get("checked") else {}),
            # The reason stays with a checked row so "undo" can show it again.
            "notes": (old[i].get("notes") if i < len(old) and (r.get("needs_review") or r.get("checked")) else []) or [],
            **dict(zip(("category", "category_status", "category_reason"), tc.clean(r, own))),
        } for i, r in enumerate(rows)]
        _recheck(statement)
        conn.execute("UPDATE bank_statements SET result_enc=?, summary_enc=?, updated_at=? WHERE id=? AND account_id=?",
                     (_enc(statement), _enc(_summary(statement)), _now().isoformat(), sid, account_id))
    return get_statement(account_id, sid)


def set_category(account_id: int, sid: str, index: int, category_id: str, remember: bool = True) -> dict[str, Any] | None:
    """The customer chose a category for one row. Rows of this statement with the same payee follow,
    and (unless ``remember`` is false) the choice is remembered for that payee in this folder."""
    from app import custom_categories as cc
    from app import transaction_categories as tc
    if category_id not in tc.BY_ID and not cc.get(account_id, category_id):
        raise ValueError("Unknown category.")
    with _connect() as conn:
        row = conn.execute("SELECT result_enc, summary_enc, folder_id FROM bank_statements WHERE id=? AND account_id=? AND expires_at>?",
                           (sid, account_id, _now().isoformat())).fetchone()
        if not row:
            return None
        statement = _dec(row["result_enc"]) or {}
        tc.categorise(statement, account_id, row["folder_id"], only_missing=True)
        rows = statement.get("transactions") or []
        if not 0 <= index < len(rows):
            raise ValueError("That row does not exist.")
        changed = tc.apply_choice(statement, index, category_id)
        remembered = tc.remember(account_id, rows[index], category_id, row["folder_id"]) if remember else False
        summary = _dec(row["summary_enc"]) if "summary_enc" in row.keys() else None
        summary = {**(summary or _summary(statement)), "categories_to_check": categories_to_check(statement)}
        conn.execute("UPDATE bank_statements SET result_enc=?, summary_enc=?, updated_at=? WHERE id=? AND account_id=?",
                     (_enc(statement), _enc(summary), _now().isoformat(), sid, account_id))
    view = get_statement(account_id, sid)
    if view is not None:
        view["also_changed"], view["remembered"] = changed, remembered
    return view


def move(account_id: int, ids: Iterable[str], folder_id: str | None) -> int:
    if folder_id is not None:
        check_folder(account_id, folder_id)
    ids = [i for i in ids if isinstance(i, str)][:MAX_LIST]
    if not ids:
        return 0
    marks = ",".join("?" for _ in ids)
    with _connect() as conn:
        return int(conn.execute(f"UPDATE bank_statements SET folder_id=? WHERE account_id=? AND id IN ({marks})",
                                (folder_id, account_id, *ids)).rowcount)


def delete(account_id: int, ids: Iterable[str] | None = None) -> int:
    """Delete some (ids) or all (ids=None) of this account's saved statements."""
    with _connect() as conn:
        if ids is None:
            return int(conn.execute("DELETE FROM bank_statements WHERE account_id=?", (account_id,)).rowcount)
        ids = [i for i in ids if isinstance(i, str)][:MAX_LIST]
        if not ids:
            return 0
        marks = ",".join("?" for _ in ids)
        return int(conn.execute(f"DELETE FROM bank_statements WHERE account_id=? AND id IN ({marks})",
                                (account_id, *ids)).rowcount)


def folder_counts(account_id: int) -> tuple[dict[str, int], int]:
    """Saved statements per folder id, and how many are in no folder."""
    with _connect() as conn:
        rows = conn.execute("SELECT folder_id, COUNT(*) AS n FROM bank_statements WHERE account_id=? AND expires_at>? "
                            "GROUP BY folder_id", (account_id, _now().isoformat())).fetchall()
    counts = {r["folder_id"]: int(r["n"]) for r in rows}
    return {k: v for k, v in counts.items() if k}, counts.get(None, 0)
