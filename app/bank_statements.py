"""Bank statement reader (owner request 2026-12-05; switched off unless BANK_STATEMENTS=on).

Separate from the invoice reader: nothing here changes how invoices are read. Free tools only
(the PDF's own text, or Tesseract for scanned pages); no AI service.

How a statement is read
-----------------------
1. Words with their positions come from each page (the PDF's own text, or OCR).
2. Words are grouped into visual lines. A transaction line starts with a date and has at
   least one amount; text-only lines just below it continue its description.
3. Money in or money out is decided, in this order of trust:
   - the running balance: the change from the previous balance gives the direction;
   - the column the amount sits under (Debit / Withdrawals / Money out ... vs Credit /
     Deposits / Money in ...);
   - a CR / DR mark, a minus sign or brackets.
4. Everything is checked: each row against the running balance, and the opening balance
   plus all money in minus all money out against the closing balance. Anything that does
   not add up is flagged for the customer to check; nothing is invented.
"""
from __future__ import annotations

import os
import re
from dataclasses import dataclass, field
from datetime import date
from decimal import Decimal, InvalidOperation
from typing import Any

from app.layout import Line, Word, group_lines

MAX_TRANSACTIONS = 3000  # the review screen sends rows back; keeps the request under 1 MB


def enabled() -> bool:
    return os.getenv("BANK_STATEMENTS", "").strip().lower() in ("1", "on", "true", "yes")


# --------------------------------------------------------------------------- amounts

_AMOUNT = re.compile(
    r"^(?P<lead>[-(])?(?:US\$|TT\$|J\$|EC\$|BDS\$|BZ\$|CI\$|\$|USD|TTD|JMD|XCD|BBD|BSD|KYD|BZD|CAD|EUR|GBP)?"
    r"(?P<lead2>-)?(?P<num>\d{1,3}(?:,\d{3})+|\d+)\.(?P<dec>\d{2})(?P<trail>\)|-|\+|CR|DR|Cr|Dr)?$")
_MARK = re.compile(r"^(CR|DR|Cr|Dr|C|D)$")


@dataclass
class Amount:
    value: Decimal          # always positive
    sign: int | None        # +1 / -1 when the token itself says so, else None
    x: float                # centre of the amount on the line
    right: float
    mark: str | None = None  # "minus" (minus sign or brackets), "cr", "dr", "plus" or None


def _amount(word: Word, nxt: Word | None) -> Amount | None:
    m = _AMOUNT.match(word.text.replace("O", "0") if any(c.isdigit() for c in word.text) else word.text)
    if not m:
        return None
    try:
        value = Decimal(m["num"].replace(",", "") + "." + m["dec"])
    except InvalidOperation:
        return None
    sign = mark = None
    trail = (m["trail"] or "").upper()
    if m["lead"] or m["lead2"] or trail in (")", "-"):
        sign, mark = -1, "minus"
    elif trail == "CR":
        sign, mark = 1, "cr"
    elif trail == "+":
        sign, mark = 1, "plus"
    elif trail == "DR":
        sign, mark = -1, "dr"
    if sign is None and nxt is not None and _MARK.match(nxt.text):
        credit = nxt.text.upper().startswith("C")
        sign, mark = (1, "cr") if credit else (-1, "dr")
    return Amount(value, sign, (word.left + word.right) / 2, word.right, mark)


# --------------------------------------------------------------------------- dates

_MONTHS = {m: i for i, m in enumerate(
    ["jan", "feb", "mar", "apr", "may", "jun", "jul", "aug", "sep", "oct", "nov", "dec"], start=1)}
_MON = r"(?:jan|feb|mar|apr|may|jun|jul|aug|sept?|oct|nov|dec)[a-z]*\.?"
_DATE_PATTERNS = [
    ("ymd", re.compile(r"^(\d{4})[-/.](\d{1,2})[-/.](\d{1,2})\b")),
    ("num3", re.compile(r"^(\d{1,2})[-/.](\d{1,2})[-/.](\d{4}|\d{2})\b")),
    ("d_mon_y", re.compile(rf"^(\d{{1,2}})[ \-/]?({_MON})[ \-/,]*(\d{{4}}|\d{{2}})?\b", re.I)),
    ("mon_d_y", re.compile(rf"^({_MON})[ \-/]?(\d{{1,2}})(?:st|nd|rd|th)?,?(?:[ \-/]+(\d{{4}}))?\b", re.I)),
    ("num2", re.compile(r"^(\d{1,2})[-/.](\d{1,2})\b(?![-/.]\d)")),
]


@dataclass
class RawDate:
    kind: str
    a: int                  # first number (or day for named months)
    b: int                  # second number (or month for named months)
    year: int | None
    text: str


def _parse_date_start(text: str) -> RawDate | None:
    for kind, rx in _DATE_PATTERNS:
        m = rx.match(text)
        if not m:
            continue
        g = m.groups()
        try:
            if kind == "ymd":
                return RawDate("named", int(g[2]), int(g[1]), int(g[0]), m.group(0))
            if kind == "num3":
                return RawDate("num", int(g[0]), int(g[1]), _year(g[2]), m.group(0))
            if kind == "num2":
                return RawDate("num", int(g[0]), int(g[1]), None, m.group(0))
            if kind == "d_mon_y":
                return RawDate("named", int(g[0]), _MONTHS[g[1][:3].lower()], _year(g[2]) if g[2] else None, m.group(0))
            if kind == "mon_d_y":
                return RawDate("named", int(g[1]), _MONTHS[g[0][:3].lower()], _year(g[2]) if g[2] else None, m.group(0))
        except (KeyError, ValueError):
            return None
    return None


def _year(text: str) -> int:
    y = int(text)
    return y + 2000 if y < 100 else y


def _valid(day: int, month: int) -> bool:
    return 1 <= month <= 12 and 1 <= day <= 31


# --------------------------------------------------------------------------- labels

_OPENING = re.compile(r"\b(opening|beginning|previous|starting|start)\s+balance\b|\bbalance\s+(brought|b/?f|forward|bfwd)\b"
                      r"|\bbrought\s+forward\b|\bbal(ance)?\s+fwd\b", re.I)
_CLOSING = re.compile(r"\b(closing|ending|new|final|end)\s+balance\b|\bbalance\s+(carried|c/?f)\b|\bcarried\s+forward\b", re.I)
_OUT_HEAD = re.compile(r"^(debits?|withdrawals?|money\s*out|paid\s*out|payments?|charges?|dr|debit\s*amount|amount\s*debited|cheques?)$", re.I)
_IN_HEAD = re.compile(r"^(credits?|deposits?|money\s*in|paid\s*in|receipts?|cr|credit\s*amount|amount\s*credited|lodgements?)$", re.I)
_BAL_HEAD = re.compile(r"^(balance|running\s*balance|ledger\s*balance|available\s*balance)$", re.I)
_PERIOD = re.compile(r"(?:statement\s+)?(?:period|from|for)\b[^\n]{0,40}", re.I)
_CODES = ("USD", "TTD", "JMD", "XCD", "BBD", "BSD", "KYD", "BZD", "CAD", "EUR", "GBP", "DOP", "GYD", "BMD", "AWG", "ANG", "HTG", "SRD")
_SYMBOL_CODES = {"TT$": "TTD", "J$": "JMD", "EC$": "XCD", "BDS$": "BBD", "BZ$": "BZD", "CI$": "KYD", "US$": "USD"}
# A table of end-of-day balances (US banks print one after the transactions). Its rows have dates and
# amounts but are not transactions.
_BAL_TABLE = re.compile(r"^(daily\s+)?(ending\s+|ledger\s+|closing\s+|collected\s+)?balances?\s+(summary|by\s+date)\b"
                        r"|^daily\s+(ending\s+|ledger\s+|closing\s+|account\s+)?balances?\b", re.I)
_TABLE_WORDS = re.compile(r"^(date|dates|ending|balance|balances|amount|ledger|daily|\$|-|–)$", re.I)
_PERIOD_LABEL = re.compile(r"\bstatement\s+(period|dates?)\b|\bbilling\s+(period|cycle)\b|\bperiod\s+(covered|ending)\b"
                           r"|\bfor\s+the\s+period\b|\bstatement\s+(closing|ending)\s+date\b", re.I)
_RANGE_SEP = re.compile(r"^(–|—|-|to|through|thru|until)$", re.I)
# Credit card statements: the balance is money owed, purchases raise it and payments lower it.
_CARD_SIGNS = (re.compile(r"minimum\s+(payment|amount)\b", re.I),
               re.compile(r"(total\s+)?(credit\s+limit|available\s+credit|credit\s+line)\b", re.I),
               re.compile(r"(new|statement)\s+balance\b", re.I))
_NOT_A_ROW = re.compile(r"\b(total|subtotal|page\s+\d|statement\s+(date|period)|account\s+(number|no)|"
                        r"interest\s+rate|summary)\b", re.I)


# --------------------------------------------------------------------------- reading

@dataclass
class Row:
    raw_date: RawDate
    description: str
    amounts: list[Amount]
    page: int
    desc_left: float
    desc_right: float
    lines: int = 1
    cols: "Columns | None" = None   # the column headers in force where the row was printed
    money_out: Decimal | None = None
    money_in: Decimal | None = None
    balance: Decimal | None = None
    notes: list[str] = field(default_factory=list)


@dataclass
class Columns:
    out_x: float | None = None
    in_x: float | None = None
    bal_x: float | None = None

    def known(self) -> bool:
        return self.out_x is not None or self.in_x is not None or self.bal_x is not None


def _header_columns(line: Line) -> Columns | None:
    # Column headers are short labels spread across the line, not sentences in the small print.
    if any(len(seg.words) > 4 for seg in line.segments) or sum(len(seg.words) for seg in line.segments) > 14:
        return None
    cols = Columns()
    words = [w for s in line.segments for w in s.words]
    seg_of = [k for k, s in enumerate(line.segments) for _ in s.words]
    texts = [w.text.strip(":") for w in words]
    # Join two-word headers ("Money out", "Paid in", "Running balance").
    spans = []
    for i, w in enumerate(words):
        spans.append((texts[i], w.left, w.right, seg_of[i]))
        if i + 1 < len(words):
            spans.append((texts[i] + " " + texts[i + 1], w.left, words[i + 1].right, seg_of[i]))
    segs = {}
    for text, left, right, seg in spans:
        centre = (left + right) / 2
        if _OUT_HEAD.match(text) and cols.out_x is None:
            cols.out_x, segs["out"] = centre, seg
        elif _IN_HEAD.match(text) and cols.in_x is None:
            cols.in_x, segs["in"] = centre, seg
        elif _BAL_HEAD.match(text) and cols.bal_x is None:
            cols.bal_x, segs["bal"] = centre, seg
    # Each header heads its own column: "Payments and credits" in one block is a section title.
    found = len(set(segs.values()))
    return cols if found >= 2 and (cols.out_x is not None or cols.in_x is not None) else None


def _line_words(line: Line) -> list[Word]:
    return [w for s in line.segments for w in s.words]


def _amounts_on(words: list[Word]) -> list[tuple[int, Amount]]:
    found = []
    for i, w in enumerate(words):
        a = _amount(w, words[i + 1] if i + 1 < len(words) else None)
        if a:
            found.append((i, a))
    return found


def _dates_in(words: list[Word]) -> list[RawDate]:
    """Every date written anywhere on a line (a yearless date followed by a range mark and a dated
    one, as in "Apr 2 – May 1, 2026", takes that year)."""
    found: list[RawDate] = []
    i = 0
    while i < len(words):
        rd = _parse_date_start(" ".join(w.text for w in words[i:i + 4]))
        if rd and rd.kind == "num" and rd.year is None:
            rd = None                      # "1/2" on its own is too often not a date
        if rd:
            found.append(rd)
            i += max(1, len(rd.text.split()))
            continue
        i += 1
    for j in range(len(found) - 1):
        if found[j].year is None and found[j + 1].year:
            found[j] = RawDate(found[j].kind, found[j].a, found[j].b, found[j + 1].year, found[j].text)
    return found


def _only_dates_and_amounts(words: list[Word]) -> bool:
    i = 0
    while i < len(words):
        rd = _parse_date_start(" ".join(w.text for w in words[i:i + 3]))
        if rd:
            i += max(1, len(rd.text.split()))
            continue
        if _amount(words[i], None) or _TABLE_WORDS.match(words[i].text) or words[i].text.isdigit():
            i += 1
            continue
        return False
    return True


def _is_card(segments: list[str]) -> bool:
    """Card statements print "Minimum payment", "Credit limit" and "New balance" as labels. Only text
    that starts a block counts, so a bank's small print about credit limits does not."""
    return all(any(rx.match(t.strip(" ·•*:")) for t in segments) for rx in _CARD_SIGNS)


def read_lines(pages: list[list[Line]]) -> dict[str, Any]:
    """Read transactions from the lines of each page. Returns the statement as plain data."""
    rows: list[Row] = []
    opening = closing = None
    cols = Columns()
    currency_votes: dict[str, int] = {}
    full_dates: list[RawDate] = []
    period_labelled: list[RawDate] = []     # dates near a "Statement period" label
    period_ranges: list[RawDate] = []       # dates in a "date – date" range
    period_closing: list[RawDate] = []      # dates on the closing balance line ("Ending balance on ...")
    all_text: list[str] = []
    warnings: list[str] = []
    for page_no, lines in enumerate(pages, start=1):
        last_row: Row | None = None
        in_bal_table = False
        period_window = 0
        pending_closing: float | None = None
        for line in lines:
            words = _line_words(line)
            if not words:
                continue
            text = " ".join(w.text for w in words)
            all_text.extend(seg.text for seg in line.segments)
            for code in _CODES:
                if re.search(rf"\b{code}\b", text):
                    currency_votes[code] = currency_votes.get(code, 0) + 1
            for sym, code in _SYMBOL_CODES.items():
                if sym in text:
                    currency_votes[code] = currency_votes.get(code, 0) + 1
            # Statement period: dates on a "Statement period" line and the few lines under it.
            on_line = _dates_in(words)
            dated = [d for d in on_line if d.year]
            if _PERIOD_LABEL.search(text):
                period_window = 8
            if period_window:
                period_labelled.extend(dated)
                period_window = 0 if len(period_labelled) >= 2 else period_window - 1
            if len(dated) >= 2 or (len(on_line) >= 2 and dated):
                for k in range(len(words)):
                    if _RANGE_SEP.match(words[k].text):
                        period_ranges.extend(on_line[:2])
                        break
            amounts = _amounts_on(words)
            # A closing balance label whose amount sits on the next line ("New balance as of ..." / "$2,172.44").
            if pending_closing is not None:
                if amounts and amounts[0][0] == 0 and abs(words[0].left - pending_closing) < 40:
                    closing = _signed(amounts[0][1])
                pending_closing = None
            # A column header has no amounts and does not start with a date ("Dec 23 Mobile Banking
            # Payment To Credit Card ... 150.00-" names "Payment" and "Credit" but is a transaction).
            head = None if amounts or _parse_date_start(text) else _header_columns(line)
            if head:
                cols = head
                last_row = None
                in_bal_table = False
                continue
            if _BAL_TABLE.search(text):
                in_bal_table = True
                last_row = None
                continue
            if in_bal_table:
                if _only_dates_and_amounts(words):
                    continue
                in_bal_table = False
            rd = _parse_date_start(text)
            if rd and rd.year:
                full_dates.append(rd)
            label_text = text
            if _OPENING.search(label_text) and amounts:
                if opening is None:
                    opening = _signed(amounts[-1][1])
                last_row = None
                continue
            if _CLOSING.search(label_text):
                period_closing.extend(dated)
                if amounts:
                    closing = _signed(amounts[-1][1])
                else:
                    pending_closing = words[0].left
                last_row = None
                continue
            if rd and amounts and not _NOT_A_ROW.search(text):
                # Description: words after the date and before the first amount.
                n_date_words = len(rd.text.split())
                first_amt = amounts[0][0]
                desc_words = words[n_date_words:first_amt]
                # A second date (value date / posting date) right after the first is not description.
                if desc_words and _parse_date_start(" ".join(w.text for w in desc_words[:3])):
                    second = _parse_date_start(" ".join(w.text for w in desc_words[:3]))
                    desc_words = desc_words[len(second.text.split()):]
                desc_words = [w for w in desc_words if w.text not in ("$",)]
                desc = " ".join(w.text for w in desc_words).strip()
                if not desc and len(on_line) >= 2 and _only_dates_and_amounts(words):
                    last_row = None            # a stray balance-by-date line, not a transaction
                    continue
                left = desc_words[0].left if desc_words else words[0].right
                right = desc_words[-1].right if desc_words else left
                last_row = Row(rd, desc, [a for _, a in amounts], page_no, left, max(right, left + 1), cols=cols)
                rows.append(last_row)
                continue
            # A text-only line under a transaction continues its description.
            if (last_row is not None and not amounts and not rd and last_row.lines < 3
                    and not _NOT_A_ROW.search(text) and words[0].left >= last_row.desc_left - 8
                    and (min(a.x for a in last_row.amounts) > words[-1].right)):
                last_row.description = (last_row.description + " " + text).strip()
                last_row.lines += 1
                continue
            last_row = None
    currency = max(currency_votes, key=currency_votes.get) if currency_votes else None
    card = _is_card(all_text)
    order = _date_order([r.raw_date for r in rows] + full_dates)
    if order == "ambiguous":
        warnings.append("The dates on this statement could be read day-first or month-first; they were read "
                        "day-first. Check a few dates against the statement.")
    year_hint = _year_hint(full_dates, order)
    period = _period(period_labelled or period_ranges or period_closing, order)
    for r in rows:
        _assign(r, r.cols or Columns(), card)
    # One signed "Amount" column: when some amounts carry a minus (or brackets / DR) and others do
    # not, the unsigned ones are money in. (Card statements already read unsigned amounts as charges.)
    if not card and any(a.sign == -1 for r in rows for a in r.amounts):
        for r in rows:
            if "direction guessed" in r.notes and r.balance is None:
                r.money_in, r.money_out = r.money_out, None
                r.notes.remove("direction guessed")
    _apply_balances(rows, opening, card)
    txs = []
    prev_day: date | None = None
    for r in rows:
        day = _to_date(r.raw_date, order, year_hint, prev_day, period[1] if period else None)
        if day is None:
            r.notes.append("date could not be read")
        else:
            prev_day = day
        txs.append({
            "date": day.isoformat() if day else None,
            "description": _clean_desc(r.description),
            "money_out": _fmt(r.money_out), "money_in": _fmt(r.money_in), "balance": _fmt(r.balance),
            "page": r.page, "needs_review": bool(r.notes), "notes": r.notes,
        })
    if len(txs) > MAX_TRANSACTIONS:
        txs = txs[:MAX_TRANSACTIONS]
        warnings.append(f"Only the first {MAX_TRANSACTIONS} transactions were read.")
    if card:
        warnings.append("This looks like a credit card statement: money out is purchases and charges, money in "
                        "is payments and refunds. The balance is the amount owed.")
    return _summarise(txs, opening, closing, currency, order, warnings, card, period)


def _period(found: list[RawDate], order: str) -> tuple[date | None, date] | None:
    days = []
    for rd in found:
        if rd.year is None:
            continue
        day, month = (rd.b, rd.a) if rd.kind == "num" and order == "mdy" else (rd.a, rd.b)
        try:
            days.append(date(rd.year, month, day))
        except ValueError:
            continue
    if not days:
        return None
    days = days[:2]
    return (min(days) if len(days) > 1 else None, max(days))


def _signed(a: Amount) -> Decimal:
    return -a.value if a.sign == -1 else a.value


def _assign(r: Row, cols: Columns, card: bool = False) -> None:
    """First guess from columns and marks; the running balance may correct it later."""
    amts = list(r.amounts)
    if cols.bal_x is not None and len(amts) >= 2:
        bal = min(amts, key=lambda a: abs(a.x - cols.bal_x))
        if abs(bal.x - cols.bal_x) < abs(bal.x - (cols.out_x or -1e9)) and abs(bal.x - cols.bal_x) < abs(bal.x - (cols.in_x or -1e9)):
            r.balance = _signed(bal)
            amts.remove(bal)
    elif len(amts) >= 2 and cols.bal_x is None and not cols.known():
        # No header: the last amount on a line with two or more is the running balance.
        r.balance = _signed(amts[-1])
        amts = amts[:-1]
    if not amts:
        r.notes.append("no amount found")
        return
    if len(amts) > 1:
        r.notes.append("more than one amount on the line")
    a = amts[0]
    if card and a.mark is not None:
        # On a card statement a minus, brackets or CR is a payment or refund; DR or + is a charge.
        if a.mark in ("minus", "cr"):
            r.money_in = a.value
        else:
            r.money_out = a.value
        return
    if a.sign is not None:
        (r.__setattr__("money_in", a.value) if a.sign > 0 else r.__setattr__("money_out", a.value))
        return
    if cols.out_x is not None or cols.in_x is not None:
        d_out = abs(a.x - cols.out_x) if cols.out_x is not None else 1e9
        d_in = abs(a.x - cols.in_x) if cols.in_x is not None else 1e9
        if d_out < d_in:
            r.money_out = a.value
        else:
            r.money_in = a.value
        return
    r.money_out = a.value          # provisional; the balance check decides
    if not card:                   # an unmarked amount on a card statement is a charge
        r.notes.append("direction guessed")


def _apply_balances(rows: list[Row], opening: Decimal | None, card: bool = False) -> None:
    """Use the running balance to set (or confirm) money in / out, and flag rows that disagree."""
    prev = opening
    for r in rows:
        amount = r.money_out if r.money_out is not None else r.money_in
        if r.balance is not None and prev is not None and amount is not None:
            delta = r.balance - prev
            if abs(delta) == amount:
                if (delta < 0) != card:     # a card balance is money owed: it goes up with charges
                    r.money_out, r.money_in = amount, None
                else:
                    r.money_out, r.money_in = None, amount
                if "direction guessed" in r.notes:
                    r.notes.remove("direction guessed")
            else:
                r.notes.append("does not match the running balance")
        if r.balance is not None:
            prev = r.balance
        elif prev is not None and amount is not None:
            change = (r.money_in or 0) - (r.money_out or 0)
            prev = prev - change if card else prev + change


def _date_order(dates: list[RawDate]) -> str:
    nums = [d for d in dates if d.kind == "num"]
    if not nums:
        return "dmy"
    if any(d.a > 12 for d in nums) and not any(d.b > 12 for d in nums):
        return "dmy"
    if any(d.b > 12 for d in nums) and not any(d.a > 12 for d in nums):
        return "mdy"
    if all(d.a == d.b or (d.a <= 12 and d.b <= 12) for d in nums):
        # Both readings possible: pick the one that keeps dates in order, else day first.
        def ordered(first_is_day: bool) -> bool:
            seq = [(d.b, d.a) if first_is_day else (d.a, d.b) for d in nums]
            return all(seq[i] <= seq[i + 1] for i in range(len(seq) - 1))
        md, dm = ordered(False), ordered(True)
        if dm and not md:
            return "dmy"
        if md and not dm:
            return "mdy"
        return "ambiguous" if len({(d.a, d.b) for d in nums}) > 1 and any(d.a != d.b for d in nums) else "dmy"
    return "dmy"


def _year_hint(full: list[RawDate], order: str) -> int | None:
    years = [d.year for d in full if d.year]
    return max(set(years), key=years.count) if years else None


def _to_date(rd: RawDate, order: str, year_hint: int | None, prev: date | None,
             period_end: date | None = None) -> date | None:
    if rd.kind == "num":
        day, month = (rd.b, rd.a) if order == "mdy" else (rd.a, rd.b)
    else:
        day, month = rd.a, rd.b
    if not _valid(day, month):
        return None
    if rd.year is None and period_end is not None:
        # The statement period settles the year, even when sections are not in date order
        # (deposits first, then card purchases ...): a date after the period end is last year's.
        for year in (period_end.year, period_end.year - 1):
            try:
                result = date(year, month, day)
            except ValueError:
                continue
            if (result - period_end).days <= 31:
                return result
        return None
    year = rd.year or (prev.year if prev else None) or year_hint or date.today().year
    try:
        result = date(year, month, day)
    except ValueError:
        return None
    if rd.year is None and prev is not None and result < prev and (prev - result).days > 180:
        try:
            result = date(year + 1, month, day)      # December -> January on one statement
        except ValueError:
            return None
    return result


def _clean_desc(text: str) -> str:
    return re.sub(r"\s+", " ", text).strip()[:300]


def _fmt(x: Decimal | None) -> str | None:
    return None if x is None else f"{x:.2f}"


def _summarise(txs: list[dict[str, Any]], opening: Decimal | None, closing: Decimal | None, currency: str | None,
               order: str, warnings: list[str], card: bool = False,
               period: tuple[date | None, date] | None = None) -> dict[str, Any]:
    total_in = sum((Decimal(t["money_in"]) for t in txs if t["money_in"]), Decimal("0.00"))
    total_out = sum((Decimal(t["money_out"]) for t in txs if t["money_out"]), Decimal("0.00"))
    if closing is None:
        balances = [t["balance"] for t in txs if t["balance"]]
        if balances:
            closing_from_rows = Decimal(balances[-1])
        else:
            closing_from_rows = None
    else:
        closing_from_rows = None
    check: dict[str, Any] = {"balance_matches": None, "difference": None}
    end = closing if closing is not None else closing_from_rows
    if opening is not None and end is not None:
        diff = (opening + total_out - total_in - end) if card else (opening + total_in - total_out - end)
        check = {"balance_matches": diff == 0, "difference": f"{diff:.2f}"}
        if diff != 0:
            sums = "plus money out minus money in" if card else "plus money in minus money out"
            warnings.append(f"Opening balance {sums} is off by {abs(diff):.2f} from the "
                            "closing balance. Some transactions may be missing or misread; check the flagged rows.")
    else:
        warnings.append("The opening or closing balance was not found, so the totals could not be checked. "
                        "Compare the totals with the statement.")
    flagged = sum(1 for t in txs if t["needs_review"])
    days = [t["date"] for t in txs if t["date"]]
    if not txs:
        warnings.append("No transactions were found on this statement.")
    return {
        "document_type": "credit_card_statement" if card else "bank_statement",
        "currency": currency,
        "opening_balance": _fmt(opening), "closing_balance": _fmt(closing if closing is not None else closing_from_rows),
        "closing_balance_source": "statement" if closing is not None else ("last row" if closing_from_rows is not None else None),
        "total_money_in": f"{total_in:.2f}", "total_money_out": f"{total_out:.2f}",
        "transaction_count": len(txs), "flagged_count": flagged,
        "check": check, "date_order": "mdy" if order == "mdy" else "dmy",
        "transactions": txs, "warnings": warnings,
        "period_start": (period[0].isoformat() if period and period[0] else min(days) if days else None),
        "period_end": (period[1].isoformat() if period else max(days) if days else None),
    }


# --------------------------------------------------------------------------- files

def read_pdf(data: bytes, *, max_pages: int, max_scanned: int, lock, render_scan, ocr_words) -> tuple[dict[str, Any], int, bool]:
    """Read a statement PDF. ``render_scan(page)`` and ``ocr_words(image)`` come from the main reader so
    scanned pages use the same limits. Returns (statement, pages, used_ocr)."""
    import pypdfium2 as pdfium
    from app.layout import words_from_pdf_page
    page_words: list[list[Word] | Any] = []
    with lock:
        doc = pdfium.PdfDocument(data)
        try:
            count = len(doc)
            if count > max_pages:
                raise ValueError(f"This statement has {count} pages; the limit is {max_pages}.")
            scanned = 0
            for i in range(count):
                page = doc[i]
                try:
                    tp = page.get_textpage()
                    try:
                        if len(tp.get_text_bounded().strip()) >= 20:
                            page_words.append(words_from_pdf_page(tp, page.get_size()[1]))
                            continue
                    finally:
                        tp.close()
                    scanned += 1
                    if scanned > max_scanned:
                        raise ValueError(f"This statement has more than {max_scanned} scanned pages. "
                                         "Split it and try again.")
                    page_words.append(render_scan(page))
                finally:
                    page.close()
        finally:
            doc.close()
    used_ocr = False
    pages: list[list[Line]] = []
    for item in page_words:
        if isinstance(item, list):
            pages.append(group_lines(item, gap_factor=1.2) if item else [])
        else:
            used_ocr = True
            try:
                pages.append(group_lines(ocr_words(item), gap_factor=1.2))
            finally:
                item.close()
    statement = read_lines(pages)
    statement["pages"] = len(pages)
    statement["ocr_used"] = used_ocr
    if used_ocr:
        statement["warnings"].append("Some pages were scanned images and were read by OCR; check the flagged rows "
                                     "and the totals against the statement.")
    return statement, len(pages), used_ocr
