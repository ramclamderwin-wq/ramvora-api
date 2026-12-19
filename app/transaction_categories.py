"""Suggested categories for bank and credit card transactions (owner request 2026-12-08).

Same idea as invoices (app/categories.py): every transaction gets a SUGGESTED category, never tax
advice. Rules only, no AI and no cost per page. The customer can change any of them; a change is
remembered for that payee (in that folder) and used on the next statement.

A bank statement also holds money that is not a business expense, so on top of the invoice
categories (IRS Schedule C expense lines) there are a few that only make sense here: income,
interest earned, refunds, transfers between your own accounts, owner draws and contributions,
loan payments, bank fees, interest paid and wages.

Status values (same as invoices):
  suggested      - a clear match (a known payee, or words like "TRANSFER TO SAVINGS")
  check          - some evidence, but the customer should confirm
  uncategorised  - nothing points to a category; never guessed
  remembered     - the customer chose this category for this payee before
  customer_set   - the customer set it on this row

Payee memory stores only a keyed hash of the cleaned-up description, never the text itself.
"""
from __future__ import annotations

import re
from dataclasses import dataclass
from typing import Any

from app import categories as invoice_categories

DISCLAIMER = invoice_categories.DISCLAIMER
STATUSES = ("suggested", "check", "uncategorised", "remembered", "customer_set")


@dataclass(frozen=True)
class TxCategory:
    id: str
    name: str
    line: str            # Schedule C line, or "-" when it is not a Schedule C expense
    group: str           # "expense" (deductible business costs) or "other" (not an expense)
    note: str | None = None


_EXTRA = (
    TxCategory("bank_fees", "Bank fees", "27b", "expense", "Reported under Other expenses (line 27b)."),
    TxCategory("interest_expense", "Interest paid (business loans and cards)", "16b", "expense"),
    TxCategory("wages", "Wages (employees)", "26", "expense"),
    TxCategory("income", "Income / sales", "1", "other", "Money your business earned (Schedule C line 1)."),
    TxCategory("interest_income", "Interest earned", "-", "other", "Bank interest is usually reported on Schedule B, not C."),
    TxCategory("refund", "Refund or return", "-", "other", "Money back from a supplier: it lowers that expense."),
    TxCategory("transfer", "Transfer between your accounts", "-", "other",
               "Not income or an expense: money moved between your own accounts (including paying a credit card)."),
    TxCategory("owner_draw", "Owner draw / personal", "-", "other", "Money taken out for yourself: not deductible."),
    TxCategory("owner_contribution", "Owner money in (not income)", "-", "other",
               "Money you put into the business yourself: not income."),
    TxCategory("loan", "Loan payment or loan money", "-", "other",
               "The loan itself is not income or an expense; the interest part may be deductible."),
)
_EXPENSES = tuple(TxCategory(c.id, c.name, c.line, "expense", c.note) for c in invoice_categories.CATEGORIES)
UNCATEGORISED = TxCategory("uncategorised", "Uncategorised", "-", "other")
ALL: tuple[TxCategory, ...] = (*_EXPENSES, *_EXTRA[:3], *_EXTRA[3:], UNCATEGORISED)
BY_ID = {c.id: c for c in ALL}


def catalogue() -> list[dict[str, str]]:
    """The list for the website's dropdowns: expenses first, then money that is not an expense."""
    return [{"id": c.id, "name": c.name, "schedule_c_line": c.line, "group": c.group} for c in ALL]


# --------------------------------------------------------------------------- rules

def _rx(*patterns: str) -> re.Pattern:
    return re.compile("|".join(f"(?:{p})" for p in patterns), re.I)


# Each rule: (applies to "out", "in" or "both", pattern, category, status, reason). First match wins.
_RULES: tuple[tuple[str, re.Pattern, str, str, str], ...] = (
    # Fees first: "WIRE TRANSFER FEE" is a fee, not a transfer.
    ("out", _rx(r"service (?:charge|fee)", r"monthly (?:maintenance |service )?fee", r"maintenance fee",
                r"overdraft", r"\bnsf\b", r"returned item fee", r"wire (?:transfer )?fee", r"\batm fee\b",
                r"foreign (?:transaction|exchange) fee", r"\bbank fee", r"annual (?:membership )?fee", r"late (?:payment )?fee",
                r"stop payment fee", r"paper statement fee",
                r"\b(?:trf|transfer|ach|wire|ift)\s+char(?:ge)?s?\b", r"payment commission"),
     "bank_fees", "suggested", "A fee charged by the bank or card company."),
    # Credit card payments and transfers move money between the customer's own accounts.
    ("out", _rx(r"payment to (?:credit )?card", r"credit card (?:payment|pmt|autopay)", r"card ending \d+",
                r"cardmember serv", r"amex e-?payment", r"american express ach", r"discover e-?payment",
                r"capital one .*(?:pmt|payment|crcardpmt)", r"chase credit crd", r"citi card online", r"crcardpmt",
                r"applecard gsbank"),
     "transfer", "suggested", "Paying a credit card moves money between your own accounts."),
    ("in", _rx(r"payment.{0,20}thank you", r"autopay payment", r"payment received", r"online payment,? thank"),
     "transfer", "suggested", "A payment to this card from your bank account: a transfer, not income."),
    ("both", _rx(r"\b(?:to|from) (?:savings|checking|share|money market)\b", r"\bsavings (?:transfer|xfer)\b",
                 r"\b(?:transfer|xfer)\b.{0,30}\b(?:acct|account|x+\d+|\*+\d+)\b", r"\bonline (?:banking )?transfer\b",
                 r"\binternal transfer\b"),
     "transfer", "suggested", "Looks like money moved between your own accounts."),
    ("in", _rx(r"\bwire\b", r"\bincoming wire\b"), "income", "check",
     "A wire received. If it is a payment from a customer it is income; confirm it."),
    # Sales paid out by payment companies ("STRIPE TRANSFER" is a payout, not your own transfer).
    ("in", _rx(r"\bstripe\b", r"\bsquare\b", r"\bsq \*", r"shopify", r"paypal transfer", r"\betsy\b",
               r"amazon (?:payments|mktplace|marketplace)", r"\bpayout\b", r"\bclover\b", r"\btoast\b",
               r"\bintuit (?:payments|deposit)\b", r"merchant (?:deposit|settlement|bankcard)", r"\bbankcard\b"),
     "income", "suggested", "A payout from a payment company: usually your sales."),
    ("both", _rx(r"\btransfer\b", r"\bxfer\b"),
     "transfer", "check", "A transfer. If it is between your own accounts it is not income or an expense; confirm it."),
    # Interest and fees.
    ("in", _rx(r"\binterest\b", r"\bint pd\b", r"\bdividend\b"), "interest_income", "suggested",
     "Interest paid to you by the bank."),
    ("out", _rx(r"interest charge", r"finance charge", r"purchase interest", r"interest on purchases"),
     "interest_expense", "suggested", "Interest charged on the card or loan."),
    # Loans.
    ("both", _rx(r"loan (?:payment|pmt|pymt)", r"\bloan\b", r"\bsba\b", r"line of credit", r"\bmortgage\b", r"\bheloc\b"),
     "loan", "check", "Looks like a loan. The interest part may be deductible: ask your accountant."),
    # Payroll.
    ("out", _rx(r"\badp\b", r"\bgusto\b", r"paychex", r"payroll", r"\bquickbooks payroll\b", r"intuit payroll"),
     "wages", "suggested", "A payroll service: wages paid to employees."),
    ("in", _rx(r"payroll", r"\bsalary\b", r"direct dep", r"\bpaycheck\b"),
     "owner_contribution", "check",
     "Looks like a paycheck. That is usually personal money put into the account, not business income."),
    # Taxes paid to the IRS or a state.
    ("out", _rx(r"\birs\b", r"usataxpymt", r"\beftps\b", r"treas tax", r"franchise tax bd", r"dept of revenue",
                r"department of revenue", r"tax pymt", r"state tax"),
     "taxes_licenses", "check",
     "A tax payment. Business and payroll taxes are deductible; income tax is not (use Owner draw for that)."),
    # Cash taken out.
    ("out", _rx(r"\batm\b", r"cash withdrawal", r"withdrawal at branch", r"counter withdrawal"),
     "owner_draw", "check", "Cash taken out: an owner draw unless it was spent on the business."),
    # Money back from a seller.
    ("in", _rx(r"\brefund\b", r"\breturn\b", r"\breversal\b", r"credit adj", r"\bcashback\b", r"cash back",
               r"\brebate\b", r"chargeback", r"merchandise credit", r"purchase return"),
     "refund", "check", "Money back from a seller. It lowers what you spent with them."),
    ("in", _rx(r"\bdeposit\b", r"\bzelle\b", r"\b(?:ach|ift|eft)\s+inc\b", r"\bvenmo\b", r"cash app", r"\bach credit\b", r"\binvoice\b",
               r"\bremote deposit\b", r"\bedi pymnts?\b"),
     "income", "check", "Money received. If it is a payment from a customer it is income; confirm it."),
    # Checks and person-to-person payments out: who was paid is not on the statement.
    ("out", _rx(r"^\s*(?:check|chk|cheque)\b", r"\bcheck\s*#?\s*\d+", r"\bcheque\b"),
     "uncategorised", "uncategorised", "A check: choose the category by who it was paid to."),
)

# Extra words for expense lines that bank descriptions use (invoices rarely do).
_STATEMENT_HINTS = {
    "utilities": _rx(r"\bpower\b(?!\s*tools?)", r"\benergy\b", r"\belectric\b", r"\bwater (?:co|dept|utility|bill)\b",
                     r"\bgas co\b", r"\bwireless\b", r"\bcable\b", r"\btelecom\b"),
    "office_expense": _rx(r"office supply", r"\bups store\b", r"\bfedex office\b"),
    "software_subscriptions": _rx(r"\bapple\.com/bill\b", r"\bgoogle \*", r"\bsubscr", r"\bsaas\b"),
    "meals": _rx(r"\bcoffee\b", r"\bburger\b", r"\bdeli\b", r"\btaqueria\b", r"\bkitchen\b", r"mcdonald", r"dunkin"),
    "travel": _rx(r"\bairbnb\b", r"\bair lines?\b", r"\bairways\b", r"\binn\b", r"\bsuites\b"),
}


_NOISE = {"pos", "debit", "credit", "card", "purchase", "visa", "mastercard", "mc", "ach", "online", "mobile",
          "banking", "payment", "pmt", "pymt", "recurring", "autopay", "web", "ppd", "ccd", "id", "ref", "on", "at",
          "des", "indn", "withdrawal", "deposit", "electronic", "instant", "from", "to", "ending", "the", "for",
          "checkcard", "check", "sq", "tst", "pp", "inc", "llc", "co", "ltd", "corp", "dbt", "crd", "purch", "trans"}


def payee(description: str | None) -> str:
    """The description with dates, numbers, card endings and banking words taken out:
    "Debit Purchase - VISA On 121826 CORNER CAFE #42" -> "corner cafe"."""
    text = (description or "").lower()
    text = re.sub(r"\S*\d\S*", " ", text)            # anything holding a digit: dates, refs, card numbers
    text = re.sub(r"[^a-z& ]", " ", text)
    words = [w for w in text.split() if w not in _NOISE and len(w) > 1]
    return " ".join(words[:5])


def _direction(row: dict[str, Any]) -> str:
    return "in" if row.get("money_in") not in (None, "", "0", "0.00") and not row.get("money_out") else "out"


def suggest(row: dict[str, Any]) -> tuple[str, str, str]:
    """(category id, status, reason) for one transaction, from its description and direction."""
    desc = str(row.get("description") or "")
    direction = _direction(row)
    for applies, pattern, cat, status, reason in _RULES:
        if applies in (direction, "both") and pattern.search(desc):
            return cat, status, reason
    if direction == "in":
        return "uncategorised", "uncategorised", "Money received: choose what it was."
    # Money out: the invoice rules. A known business name is strong; a word in the description is weaker.
    name = payee(desc) or desc
    by_name = [c for c in invoice_categories.CATEGORIES
               if any(p.search(desc) or p.search(name) for p in invoice_categories._COMPILED[c.id][0])]
    if len(by_name) == 1:
        return by_name[0].id, "suggested", f"The payee looks like {by_name[0].name.lower()}."
    found = invoice_categories.suggest_line(desc)
    if found:
        return found[0].id, "check", f"Some words point to {found[0].name.lower()} (\"{found[1][0]}\"). Confirm it."
    hinted = [cid for cid, pattern in _STATEMENT_HINTS.items() if pattern.search(desc)]
    if len(hinted) == 1:
        return hinted[0], "check", f"Some words point to {BY_ID[hinted[0]].name.lower()}. Confirm it."
    return "uncategorised", "uncategorised", "Nothing in the description clearly points to a category."


# --------------------------------------------------------------------------- payee memory

def payee_key(row: dict[str, Any]) -> str | None:
    """Keyed hash of direction + cleaned description, in its own namespace ("t:") next to the
    invoice supplier memory. None when there is too little text to recognise the payee again."""
    name = payee(row.get("description"))
    if not name:   # only banking words ("Payment To Credit Card ending 1111"): use them if there are enough
        words = re.sub(r"[^a-z& ]", " ", re.sub(r"\S*\d\S*", " ", str(row.get("description") or "").lower())).split()
        name = " ".join(words[:6]) if len(words) >= 2 else ""
    base = invoice_categories.supplier_key(name) if len(name) >= 3 else None
    return f"t:{_direction(row)}:{base}" if base else None


def _scoped(key: str | None, folder_id: str | None) -> str | None:
    return invoice_categories._scoped(key, folder_id)


def _lookup(account_id: int, keys: set[str]) -> dict[str, str]:
    if not keys:
        return {}
    from app.security import _connect
    marks = ",".join("?" for _ in keys)
    with _connect() as conn:
        rows = conn.execute(f"SELECT supplier_key, category_id FROM supplier_categories WHERE account_id=? "
                            f"AND supplier_key IN ({marks})", (int(account_id), *keys)).fetchall()
    from app import custom_categories as cc
    own = cc.all_for(account_id) if any(cc.is_custom(r["category_id"]) for r in rows) else {}
    return {r["supplier_key"]: r["category_id"] for r in rows if r["category_id"] in BY_ID or r["category_id"] in own}


def remember(account_id: int, row: dict[str, Any], category_id: str, folder_id: str | None = None) -> bool:
    from app import custom_categories as cc
    key = _scoped(payee_key(row), folder_id)
    if key is None or (category_id not in BY_ID and not cc.get(account_id, category_id)):
        return False
    from datetime import datetime, timezone
    from app.security import _connect
    with _connect() as conn:
        conn.execute("""INSERT INTO supplier_categories(account_id,supplier_key,category_id,updated_at) VALUES (?,?,?,?)
                        ON CONFLICT(account_id,supplier_key) DO UPDATE SET category_id=excluded.category_id,
                        updated_at=excluded.updated_at""",
                     (int(account_id), key, category_id, datetime.now(timezone.utc).isoformat()))
    return True


def _set(row: dict[str, Any], cat: str, status: str, reason: str) -> None:
    row["category"], row["category_status"], row["category_reason"] = cat, status, reason


def categorise(statement: dict[str, Any], account_id: int | None, folder_id: str | None = None, *,
               only_missing: bool = False) -> None:
    """Suggest a category for every transaction (in place). Remembered payees win over the rules.
    ``only_missing``: leave rows that already have a category alone (statements saved earlier)."""
    from app import custom_categories as cc
    own = cc.all_for(account_id) if only_missing and any(cc.is_custom(r.get("category"))
                                                          for r in statement.get("transactions") or []) else {}
    rows = [r for r in (statement.get("transactions") or [])
            if not (only_missing and (r.get("category") in BY_ID or r.get("category") in own))]
    keyed = {id(r): _scoped(payee_key(r), folder_id) for r in rows}
    memory = _lookup(account_id, {k for k in keyed.values() if k}) if account_id is not None else {}
    for r in rows:
        chosen = memory.get(keyed[id(r)] or "")
        if chosen:
            _set(r, chosen, "remembered", "You chose this category for this payee before.")
        else:
            _set(r, *suggest(r))


def clean(row: dict[str, Any], custom: dict[str, Any] | None = None) -> tuple[str, str, str]:
    """A row's category fields as sent back by the website, made safe: unknown ids and statuses
    fall back to the rules. ``custom``: the account's own categories, also accepted."""
    cat, status = row.get("category"), row.get("category_status")
    if (cat in BY_ID or cat in (custom or {})) and status in STATUSES:
        return cat, status, str(row.get("category_reason") or "")[:300]
    return suggest(row)


def apply_choice(statement: dict[str, Any], index: int, category_id: str) -> int:
    """The customer chose a category on one row: set it there, and on every other row of this
    statement with the same payee and direction that the customer has not set themselves.
    Returns how many other rows changed."""
    rows = statement.get("transactions") or []
    target = rows[index]
    _set(target, category_id, "customer_set", "You chose this category.")
    key = payee_key(target)
    changed = 0
    for i, r in enumerate(rows):
        if i != index and key and payee_key(r) == key and r.get("category_status") != "customer_set":
            if r.get("category") != category_id:
                changed += 1
            _set(r, category_id, "remembered", "You chose this category for this payee.")
    return changed


def totals(rows: list[dict[str, Any]], custom: dict[str, Any] | None = None) -> list[dict[str, Any]]:
    """Money out and money in per category, for the summary table and the spreadsheet."""
    from decimal import Decimal, InvalidOperation
    out: dict[str, dict[str, Any]] = {}
    custom = custom or {}
    for r in rows:
        cid = r.get("category") if (r.get("category") in BY_ID or r.get("category") in custom) else "uncategorised"
        name = custom[cid]["name"] if cid in custom else BY_ID[cid].name
        t = out.setdefault(cid, {"category": cid, "name": name, "money_out": Decimal(0),
                                 "money_in": Decimal(0), "count": 0})
        for k in ("money_out", "money_in"):
            try:
                t[k] += Decimal(str(r.get(k) or "0").replace(",", ""))
            except InvalidOperation:
                pass
        t["count"] += 1
    return [{**t, "money_out": f"{t['money_out']:.2f}", "money_in": f"{t['money_in']:.2f}"} for t in out.values()]
