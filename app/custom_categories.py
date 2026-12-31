"""Categories a customer adds themselves (owner request 2026-12-08: "an area for the customer to enter
their own category, and an option to save it for future use").

* A customer category has a name and the tax line it counts toward: a Schedule C line (a business
  expense; "27a" = other expenses by default) or "-" (not an expense, e.g. "Loan to my brother").
* "Save for future use" puts it in the category menus for invoices and bank statements. Not saved, it
  only names the rows it was chosen for. Removing a saved category hides it from the menus; rows that
  already use it keep their name.
* Ids look like "u_" + 16 hex characters, so they never clash with the built-in ids. Names are
  encrypted like the rest of the customer's data. Each account sees only its own.
"""
from __future__ import annotations

import re
import uuid
from datetime import datetime, timezone
from typing import Any

from app.security import _connect

MAX_PER_ACCOUNT = 200
NAME_MAX = 60
PREFIX = "u_"
# Tax lines a customer category can count toward (the same lines the built-in categories use).
LINES = ("8", "9", "10", "11", "13", "15", "16b", "17", "18", "20a", "20b", "21", "22", "23", "24a", "24b",
         "25", "26", "27a", "27b", "Part III (36)", "-")
_ID = re.compile(r"^u_[0-9a-f]{16}$")


class CustomCategoryError(ValueError):
    pass


def is_custom(category_id: Any) -> bool:
    return isinstance(category_id, str) and bool(_ID.match(category_id))


def _clean_name(name: str) -> str:
    text = re.sub(r"\s+", " ", str(name or "")).strip()
    text = "".join(ch for ch in text if ch.isprintable())
    return text[:NAME_MAX]


def _view(row) -> dict[str, Any]:
    from app.invoice_store import _dec
    line = row["schedule_c_line"]
    return {"id": row["id"], "name": _dec(row["name_enc"]) or "Your category", "schedule_c_line": line,
            "group": "expense" if line != "-" else "other", "saved": bool(row["saved"]), "custom": True}


def all_for(account_id: int | None) -> dict[str, dict[str, Any]]:
    """Every category this account has added (saved or not), by id."""
    if account_id is None:
        return {}
    with _connect() as conn:
        rows = conn.execute("SELECT * FROM custom_categories WHERE account_id=? ORDER BY created_at",
                            (int(account_id),)).fetchall()
    return {r["id"]: _view(r) for r in rows}


def catalogue(account_id: int | None) -> list[dict[str, Any]]:
    return list(all_for(account_id).values())


def get(account_id: int | None, category_id: str) -> dict[str, Any] | None:
    if account_id is None or not is_custom(category_id):
        return None
    with _connect() as conn:
        row = conn.execute("SELECT * FROM custom_categories WHERE id=? AND account_id=?",
                           (category_id, int(account_id))).fetchone()
    return _view(row) if row else None


def create(account_id: int, name: str, schedule_c_line: str = "27a", saved: bool = True) -> dict[str, Any]:
    from app.invoice_store import _dec, _enc
    clean = _clean_name(name)
    if len(clean) < 2:
        raise CustomCategoryError("Give the category a name (at least 2 characters).")
    if schedule_c_line not in LINES:
        raise CustomCategoryError("Pick the tax line this category counts toward.")
    with _connect() as conn:
        rows = conn.execute("SELECT * FROM custom_categories WHERE account_id=?", (int(account_id),)).fetchall()
        for r in rows:              # the same name again: use the existing one (and save it if asked)
            if (_dec(r["name_enc"]) or "").casefold() == clean.casefold() and r["schedule_c_line"] == schedule_c_line:
                if saved and not r["saved"]:
                    conn.execute("UPDATE custom_categories SET saved=1 WHERE id=?", (r["id"],))
                return {**_view(r), "saved": bool(saved or r["saved"])}
        if sum(1 for r in rows if r["saved"]) >= MAX_PER_ACCOUNT and saved:
            raise CustomCategoryError(f"You can save up to {MAX_PER_ACCOUNT} categories. Remove one you no longer use.")
        cid = PREFIX + uuid.uuid4().hex[:16]
        conn.execute("INSERT INTO custom_categories(id,account_id,name_enc,kind,schedule_c_line,saved,created_at) "
                     "VALUES (?,?,?,?,?,?,?)",
                     (cid, int(account_id), _enc(clean), "expense" if schedule_c_line != "-" else "other",
                      schedule_c_line, 1 if saved else 0, datetime.now(timezone.utc).isoformat()))
        row = conn.execute("SELECT * FROM custom_categories WHERE id=?", (cid,)).fetchone()
    return _view(row)


def set_saved(account_id: int, category_id: str, saved: bool) -> dict[str, Any] | None:
    """Show or hide a category in the menus. Rows that use it keep it either way."""
    if not is_custom(category_id):
        return None
    with _connect() as conn:
        cur = conn.execute("UPDATE custom_categories SET saved=? WHERE id=? AND account_id=?",
                           (1 if saved else 0, category_id, int(account_id)))
    return get(account_id, category_id) if cur.rowcount else None


def describe(category_id: Any, custom: dict[str, dict[str, Any]] | None) -> dict[str, Any] | None:
    """Name, tax line and group of a customer category, from an account's ``all_for`` map."""
    if not custom or not is_custom(category_id):
        return None
    return custom.get(category_id)
