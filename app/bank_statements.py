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
from typing import Any, Callable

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

_OPENING = re.compile(r"\b(opening|beginning|previous|starting|start)\s+(statement\s+)?balance\b|\bbalance\s+(brought|b/?f|forward|bfwd)\b"
                      r"|\bbrought\s+forward\b|\bbal(ance)?\s+fwd\b", re.I)
_CLOSING = re.compile(r"\b(closing|ending|new|final|end)\s+balance\b|\bbalance\s+(carried|c/?f)\b|\bcarried\s+forward\b", re.I)
_OUT_HEAD = re.compile(r"^(debits?|withdrawals?|money\s*out|paid\s*out|payments?|charges?|dr|debit\s*amount|amount\s*debited|cheques?)$", re.I)
_IN_HEAD = re.compile(r"^(credits?|deposits?|money\s*in|paid\s*in|receipts?|cr|credit\s*amount|amount\s*credited|lodgements?)$", re.I)
_REF_HEAD = re.compile(r"^(ref\.?|reference|ref\.?\s*no\.?)$", re.I)
# A printed totals line under the table ("TOTAL MOVEMENTS  90,870.90  88,493.80"): money out and in.
_TOTALS_LABEL = re.compile(r"^(totals?|total\s+(movements?|transactions|debits\s*(and|&|/)\s*credits))\s*:?$", re.I)
# A row number printed before the date ("12  15/05/2026 ...").
_ROW_NO = re.compile(r"^\d{1,5}\.?$")
# Section titles of statements that list money in and money out in separate sections, each with
# one "Amount" column and no running balance ("DEPOSITS AND ADDITIONS", "CHECKS PAID",
# "ATM & DEBIT CARD WITHDRAWALS", "ELECTRONIC WITHDRAWALS", "FEES"). Matched on the whole line.
_SECTION_IN = re.compile(r"^(deposits?(\s*(and|&|/)\s*(additions|other\s+credits|credits))?|additions|credits|other\s+credits"
                         r"|electronic\s+(deposits|credits)|incoming\s+(transfers|wires)|money\s+in|paid\s+in"
                         r"|interest\s+(paid|earned)|refunds?)$", re.I)
_SECTION_OUT = re.compile(r"^(checks?\s+paid|cheques?\s+paid|checks?|withdrawals?(\s*(and|&|/)\s*(other\s+)?(debits|subtractions))?"
                          r"|(electronic|other|atm|card|atm\s*(&|and)\s*debit\s+card|debit\s+card|online)\s+withdrawals"
                          r"|(debit\s+)?card\s+purchases|other\s+debits|debits|subtractions|money\s+out|paid\s+out"
                          r"|fees(\s*(and|&)\s*(other\s+)?charges)?|service\s+(fees|charges)|bank\s+fees|outgoing\s+(transfers|wires))$", re.I)
# Card statements (bookkeeper review 2026-12-22): payments and credits listed in their own section,
# printed without a minus. Only used on card statements; the next card section title ends it.
_CARD_PAY_SECTION = re.compile(r"^payments?(\s*,?\s*(and|&)\s*(other\s+)?credits)?(\s*,?\s*(and|&)\s*adjustments)?$"
                               r"|^payments?,\s*credits\s*(and|&)\s*adjustments$|^(other\s+)?credits\s*(and|&)\s*payments$", re.I)
_CARD_OUT_SECTION = re.compile(r"^(purchases(\s*,?\s*(and|&)\s*(adjustments|other\s+(charges|debits)))?|transactions|new\s+charges"
                               r"|interest\s+charged|interest\s+charge(\s+on\s+purchases)?|fees(\s+charged)?|cash\s+advances?)$", re.I)
_SECTION_NOISE = re.compile(r"\*?\s*(start|end)\s*\*|\(?\s*continued\s*\)?|:$", re.I)


_MARKER = re.compile(r"^\*\s*start\s*\*\s*(.+)$", re.I)


def _section_of(text: str) -> str | None:
    """'in' / 'out' when the line is a section title of a sectioned statement, else None."""
    # Some banks print a hidden marker where each section starts ("*start*atmdebitwithdrawal").
    marker = _MARKER.match(text.strip())
    if marker:
        word = re.sub(r"[^a-z]", "", marker.group(1).lower())
        if re.search(r"withdraw|checkspaid|debit|fee|charge", word):
            return "out"
        if re.search(r"deposit|addition|credit", word):
            return "in"
    norm = re.sub(r"\s+", " ", _SECTION_NOISE.sub(" ", text)).strip(" *-–:")
    # Small stray numbers printed on the title's line ("ATM & DEBIT CARD WITHDRAWALS  2 6 5").
    norm = re.sub(r"(\s+\d{1,3})+$", "", norm)
    if not norm or len(norm) > 48:
        return None
    if _SECTION_IN.match(norm):
        return "in"
    if _SECTION_OUT.match(norm):
        return "out"
    return None


def _section_key(text: str) -> str | None:
    """Which section a title, hidden marker or summary label names ("ATM & DEBIT CARD WITHDRAWALS",
    "*start*atmdebitwithdrawal" and "ATM & Debit Card Withdrawals 64" are all "card"). None if not a title."""
    direction = _section_of(text)
    if direction is None:
        return None
    letters = re.sub(r"[^a-z]", "", _SECTION_NOISE.sub(" ", text.lower()))
    if direction == "out":
        for key, pattern in (("checks", r"check|cheque"), ("card", r"atm|card"), ("fees", r"fee|charge"),
                             ("electronic", r"electronic|online"), ("other_out", r"other")):
            if re.search(pattern, letters):
                return key
        return "withdrawals"
    for key, pattern in (("electronic_in", r"electronic"), ("interest", r"interest"), ("refunds", r"refund")):
        if re.search(pattern, letters):
            return key
    return "deposits"


_BAL_HEAD = re.compile(r"^(balance|running\s*balance|ledger\s*balance|available\s*balance)$", re.I)
_PERIOD = re.compile(r"(?:statement\s+)?(?:period|from|for)\b[^\n]{0,40}", re.I)
_CODES = ("USD", "TTD", "JMD", "XCD", "BBD", "BSD", "KYD", "BZD", "CAD", "EUR", "GBP", "DOP", "GYD", "BMD", "AWG", "ANG", "HTG", "SRD")
_SYMBOL_CODES = {"TT$": "TTD", "J$": "JMD", "EC$": "XCD", "BDS$": "BBD", "BZ$": "BZD", "CI$": "KYD", "US$": "USD"}
# A table of end-of-day balances (US banks print one after the transactions). Its rows have dates and
# amounts but are not transactions.
_BAL_TABLE = re.compile(r"^(daily\s+)?(ending\s+|ledger\s+|closing\s+|collected\s+)?balances?\s+(summary|by\s+date)\b"
                        r"|^daily\s+(ending\s+|ledger\s+|closing\s+|account\s+)?balances?\b", re.I)
_TABLE_WORDS = re.compile(r"^(date|dates|ending|balance|balances|amount|ledger|daily|\$|-|–|\(\$\)|\(\$\)|\$\)|\(\$)$", re.I)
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
    bottom: float | None = None     # lower edge of the row's last line: only text right below continues it
    cols: "Columns | None" = None   # the column headers in force where the row was printed
    money_out: Decimal | None = None
    money_in: Decimal | None = None
    balance: Decimal | None = None
    notes: list[str] = field(default_factory=list)
    section: str | None = None      # "in" / "out": the statement section the row was printed under
    section_key: str | None = None  # which section ("card", "deposits", ...), to check against the summary


@dataclass
class Columns:
    out_x: float | None = None
    in_x: float | None = None
    bal_x: float | None = None
    ref_x: float | None = None      # left edge of a "Reference" column: its numbers are not description
    date_x: float | None = None     # centre of a "Date" column that is not the first one (TD: after the amounts)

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
        # A heading of a few words in its own block ("Cheques & Debits ($)"): the column is under the
        # whole heading, not under its first word.
        block = line.segments[seg].words
        if 1 < len(block) <= 4:
            centre = (block[0].left + block[-1].right) / 2
        # "CHEQUE/DEBIT", "Deposits & Credits": every part names the same direction.
        parts = [t for t in re.split(r"\s*[/&]\s*", text) if t]
        if len(parts) > 1 and " " not in text and not _OUT_HEAD.match(text) and not _IN_HEAD.match(text):
            outs = any(_OUT_HEAD.match(t) for t in parts)
            ins = any(_IN_HEAD.match(t) for t in parts)
            if outs != ins:
                text = parts[0] if (_OUT_HEAD.match(parts[0]) if outs else _IN_HEAD.match(parts[0])) else \
                    next(t for t in parts if (_OUT_HEAD if outs else _IN_HEAD).match(t))
        if _OUT_HEAD.match(text) and cols.out_x is None:
            cols.out_x, segs["out"] = centre, seg
        elif _IN_HEAD.match(text) and cols.in_x is None:
            cols.in_x, segs["in"] = centre, seg
        elif _BAL_HEAD.match(text) and cols.bal_x is None:
            cols.bal_x, segs["bal"] = centre, seg
        elif _REF_HEAD.match(text) and cols.ref_x is None:
            cols.ref_x = left          # reference numbers are printed from here up to the amount columns
        elif re.fullmatch(r"date|posting\s+date|trans(action)?\s+date", text, re.I) and cols.date_x is None and seg > 0:
            cols.date_x = centre       # a Date column after the description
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
            # A minus printed apart from the amount ("- $3,846.20"): the amount is negative.
            if a.sign is None and i > 0 and words[i - 1].text in ("-", "\u2212", "\u2013") \
                    and w.left - words[i - 1].right < 3 * max(1.0, w.bottom - w.top):
                a.sign, a.mark = -1, "minus"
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


def _side_by_side(words: list[Word], rd: RawDate, amounts: list[tuple[int, Amount]]):
    """Split a line holding two transactions side by side ("09/14/26 3318 -950.00   09/20/26 3319 -120.00",
    checks in two columns) into its parts: [(date, words, amounts), ...]. None for an ordinary line."""
    starts = [0]
    for k in range(1, len(words)):
        if k - 1 not in {i for i, _ in amounts}:
            continue                        # a second transaction starts right after an amount
        rd2 = _parse_date_start(" ".join(w.text for w in words[k:k + 3]))
        if rd2 and rd2.kind == rd.kind and any(i >= k + len(rd2.text.split()) for i, _ in amounts):
            starts.append(k)
    if len(starts) < 2:
        return None
    parts = []
    for a, b in zip(starts, starts[1:] + [len(words)]):
        chunk = words[a:b]
        rd_c = _parse_date_start(" ".join(w.text for w in chunk[:3]))
        found = _amounts_on(chunk)
        if not rd_c or not found:
            return None
        # A chunk with a description (check number, payee) is a transaction; date + amount alone is a balance.
        if not any(not _amount(w, None) for w in chunk[len(rd_c.text.split()):found[0][0]]):
            return None
        parts.append((rd_c, chunk, found))
    return parts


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
    openings: list[tuple[int, Decimal]] = []     # every opening balance, with the row it comes before
    closings: list[Decimal] = []
    cols = Columns()
    currency_votes: dict[str, int] = {}
    full_dates: list[RawDate] = []
    period_labelled: list[RawDate] = []     # dates near a "Statement period" label
    period_ranges: list[RawDate] = []       # dates in a "date – date" range
    period_closing: list[RawDate] = []      # dates on the closing balance line ("Ending balance on ...")
    all_text: list[str] = []
    warnings: list[str] = []
    printed: tuple[Decimal, Decimal] | None = None   # money out, money in from a printed totals line
    section: str | None = None      # direction of the section being read (sectioned statements)
    in_bal_table = False            # inside a table of daily balances (it can run onto the next page)
    section_key: str | None = None
    # The statement's own summary ("Deposits and Additions  23  29,404.94"): key -> label, amount, count.
    summary_lines: dict[str, dict[str, Any]] = {}

    def description(words_after: list[Word], cols: Columns) -> tuple[str, float, float, list[Word]]:
        dw = list(words_after)
        # A second date (value date / posting date) right after the first is not description.
        second = _parse_date_start(" ".join(w.text for w in dw[:3])) if dw else None
        if second:
            dw = dw[len(second.text.split()):]
        dw = [w for w in dw if w.text not in ("$",)
              and not (cols.ref_x is not None and w.text.isdigit()
                       and cols.ref_x - 2 <= (w.left + w.right) / 2 < min(x for x in (cols.out_x, cols.in_x, 1e9) if x is not None) - 20)]
        left = dw[0].left if dw else (words_after[0].left if words_after else 0.0)
        right = dw[-1].right if dw else left
        return " ".join(w.text for w in dw).strip(), left, max(right, left + 1), dw

    for page_no, lines in enumerate(pages, start=1):
        last_row: Row | None = None
        pending_row: tuple[RawDate, list[Word]] | None = None   # a dated line whose amounts wrapped below
        period_window = 0
        pending_closing: float | None = None
        for line in lines:
            words = _line_words(line)
            if not words:
                continue
            # A row number before the date ("7  15/05/2026 ..."): read the row from the date.
            if (len(words) > 2 and _ROW_NO.match(words[0].text)
                    and not _parse_date_start(" ".join(w.text for w in words[:4]))):
                after = _parse_date_start(" ".join(w.text for w in words[1:5]))
                if after and after.year:
                    words = words[1:]
            # The date printed in its own column after the description and amounts ("DESCRIPTION
            # CHEQUE/DEBIT DEPOSIT/CREDIT DATE BALANCE"): read the row as if the date came first.
            if cols.date_x is not None and len(words) > 1 and not _parse_date_start(" ".join(w.text for w in words[:3])):
                for k in range(1, len(words)):
                    if abs((words[k].left + words[k].right) / 2 - cols.date_x) < 30:
                        moved = _parse_date_start(" ".join(w.text for w in words[k:k + 3]))
                        if moved:
                            n = len(moved.text.split())
                            words = words[k:k + n] + words[:k] + words[k + n:]
                        break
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
            # A section title ("DEPOSITS AND ADDITIONS", "ELECTRONIC WITHDRAWALS") sets money in / out for
            # the rows under it, across pages, until the next title.
            if not amounts and not _parse_date_start(text):
                found_section = _section_of(text)
                card_title = re.sub(r"\s+", " ", _SECTION_NOISE.sub(" ", text)).strip(" *-–:")
                titled = True
                if section in (None, "pay_in", "card_out") and _CARD_PAY_SECTION.match(card_title):
                    section, section_key = "pay_in", None
                elif section in ("pay_in", "card_out") and (_CARD_OUT_SECTION.match(card_title) or found_section):
                    section, section_key = (found_section, _section_key(text)) if found_section else ("card_out", None)
                elif found_section:
                    section = found_section
                    section_key = _section_key(text)
                else:
                    titled = False
                if titled:
                    in_bal_table = False
                    last_row = None
                    continue
            elif section == "pay_in" and re.match(r"total\b", text, re.I):
                section = None                 # "Total payments and other credits ...": the section ends
            # A summary line: a section's name, maybe how many transactions, and its total. No date.
            if amounts and not _parse_date_start(text) and not _NOT_A_ROW.search(text):
                last_i, last_a = amounts[-1]
                label_words = [w.text for w in words[:last_i] if w.text != "$"]
                count = None
                while label_words and re.fullmatch(r"\d{1,4}", label_words[-1]):
                    count = int(label_words.pop())
                label = " ".join(label_words)
                key = _section_key(label) if label and not re.match(r"total\b", label, re.I) else None
                if key and key not in summary_lines and len(amounts) - (1 if count is not None and any(
                        a.value == count for _, a in amounts[:-1]) else 0) <= 1:
                    summary_lines[key] = {"label": re.sub(r"\s+", " ", label).strip(), "amount": last_a.value, "count": count}
                    last_row = None
                    continue
            # "Checks paid" rows start with the check number: "1043  ^  01/05  500.00".
            if section == "out" and len(words) > 2 and re.fullmatch(r"\d{3,7}\*?", words[0].text) \
                    and not _parse_date_start(text):
                k = 1 + (1 if words[1].text in ("^", "*", "#") else 0)
                after = _parse_date_start(" ".join(w.text for w in words[k:k + 4]))
                if after and _amounts_on(words):
                    number = words[0].text.rstrip("*")
                    rest = words[k:]
                    n = len(after.text.split())
                    words = rest[:n] + [Word(f"Check #{number}", rest[n].left if len(rest) > n else rest[0].left, rest[0].top, rest[n].left + 1 if len(rest) > n else rest[0].right, rest[0].bottom)] + rest[n:]
                    text = " ".join(w.text for w in words)
                    amounts = _amounts_on(words)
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
                # The page's own heading, or the table's column names, on a page the table runs onto.
                if not amounts and not _parse_date_start(text):
                    continue
                in_bal_table = False
            # The amounts of a long row printed on the line below it (only a reference number before them).
            if pending_row is not None:
                p_rd, p_words = pending_row
                pending_row = None
                if (amounts and not _parse_date_start(text) and not _NOT_A_ROW.search(text)
                        and all(w.text.isdigit() for w in words[:amounts[0][0]])):
                    desc, left, right, _ = description(p_words, cols)
                    last_row = Row(p_rd, desc, [a for _, a in amounts], page_no, left, right, cols=cols,
                                   bottom=max(w.bottom for w in words), section=section,
                                   section_key=section_key)
                    rows.append(last_row)
                    continue
            # Printed totals ("TOTAL MOVEMENTS  90,870.90  88,493.80") let the reading be checked when
            # the statement has no opening or closing balance.
            if (len(amounts) == 2 and cols.out_x is not None and cols.in_x is not None
                    and _TOTALS_LABEL.match(" ".join(w.text for w in words[:amounts[0][0]]))):
                a, b = amounts[0][1], amounts[1][1]
                out_a, in_a = (a, b) if abs(a.x - cols.out_x) <= abs(b.x - cols.out_x) else (b, a)
                printed = (out_a.value, in_a.value)
                last_row = None
                continue
            rd = _parse_date_start(text)
            if rd and rd.year:
                full_dates.append(rd)
            label_text = text
            if _OPENING.search(label_text) and amounts:
                if opening is None:
                    opening = _signed(amounts[-1][1])
                openings.append((len(rows), _signed(amounts[-1][1])))
                last_row = None
                continue
            if _CLOSING.search(label_text):
                period_closing.extend(dated)
                if amounts:
                    closing = _signed(amounts[-1][1])
                    closings.append(closing)
                else:
                    pending_closing = words[0].left
                last_row = None
                continue
            # A row with no date right under another row, in a table with money columns: the same day
            # (some banks print the date only on the first transaction of each day).
            if (not rd and amounts and cols.known() and last_row is not None and last_row.page == page_no
                    and not _NOT_A_ROW.search(text) and last_row.bottom is not None
                    and min(w.top for w in words) - last_row.bottom < 1.6 * max(w.bottom - w.top for w in words)
                    and any(_amount(w, None) is None and not w.text.isdigit() for w in words[:amounts[0][0]])):
                first_col = min(x for x in (cols.out_x, cols.in_x, cols.bal_x) if x is not None)
                if all(a.right > first_col - 45 for _, a in amounts) or len(amounts) > 1:
                    kept = [(i, a) for i, a in amounts if a.right > first_col - 45] or amounts
                    desc, left, right, _ = description(words[:kept[0][0]], cols)
                    last_row = Row(last_row.raw_date, desc, [a for _, a in kept], page_no, left, right, cols=cols,
                                   bottom=max(w.bottom for w in words), section=section, section_key=section_key)
                    rows.append(last_row)
                    continue
            if rd and amounts and not _NOT_A_ROW.search(text):
                if not _parse_date_start(" ".join(w.text for w in words[len(rd.text.split()):][:3])) \
                        and len(on_line) >= 2 and _only_dates_and_amounts(words) and len(amounts) >= 2 \
                        and not any(_amount(w, None) is None and not w.text.isdigit()
                                    for w in words[len(rd.text.split()):amounts[0][0]]):
                    # Daily balances printed side by side ("09/01 21,818.27  09/05 22,856.76"): not transactions.
                    if not _side_by_side(words, rd, amounts):
                        last_row = None
                        continue
                # Two transactions printed side by side ("09/14/26 3318 -950.00   09/20/26 3319 -120.00").
                parts = _side_by_side(words, rd, amounts) or [(rd, words, amounts)]
                for rd_p, words_p, amounts_p in parts:
                    # A sectioned statement has one Amount column and no running balance: the amount is the
                    # last one on the line, and an amount before it belongs to the description
                    # ("Overdraft Fee For A $1,932.56 Item ... $34.00": the fee is 34.00).
                    if section and not cols.known() and len(amounts_p) > 1:
                        amounts_p = amounts_p[-1:]
                    # With money columns, an amount printed well left of them is part of the description
                    # ("Overdraft Fee For A $628.35 Item" in the description column, 34.00 under Debits).
                    if cols.known() and len(amounts_p) > 1:
                        first_col = min(x for x in (cols.out_x, cols.in_x, cols.bal_x) if x is not None)
                        in_cols = [(i, a) for i, a in amounts_p if a.right > first_col - 45]
                        if in_cols and len(in_cols) < len(amounts_p):
                            amounts_p = in_cols
                    # Description: words after the date and before the first amount.
                    desc, left, right, desc_words = description(words_p[len(rd_p.text.split()):amounts_p[0][0]], cols)
                    if not desc and len(on_line) >= 2 and _only_dates_and_amounts(words_p) and len(parts) == 1:
                        last_row = None            # a stray balance-by-date line, not a transaction
                        break
                    if not desc_words:
                        left = right = words_p[0].right
                        right = left + 1
                    last_row = Row(rd_p, desc, [a for _, a in amounts_p], page_no, left, right, cols=cols,
                                   bottom=max(w.bottom for w in words_p), section=section,
                                   section_key=section_key)
                    rows.append(last_row)
                if len(parts) > 1:
                    last_row = None
                continue
            # A dated row with no amounts under Debit / Credit headers: its amounts may be on the next line.
            if rd and rd.year and not amounts and cols.known() and not _NOT_A_ROW.search(text):
                pending_row = (rd, words[len(rd.text.split()):])
            # A text-only line under a transaction continues its description.
            if (last_row is not None and not amounts and not rd and last_row.lines < 3
                    and not _NOT_A_ROW.search(text) and words[0].left >= last_row.desc_left - 8
                    and (min(a.x for a in last_row.amounts) > words[-1].right)
                    and (last_row.bottom is None
                         or min(w.top for w in words) - last_row.bottom < 1.6 * max(w.bottom - w.top for w in words))):
                last_row.description = (last_row.description + " " + text).strip()
                last_row.lines += 1
                last_row.bottom = max(w.bottom for w in words)
                continue
            last_row = None
    currency = max(currency_votes, key=currency_votes.get) if currency_votes else None
    card = _is_card(all_text)
    order = _date_order([r.raw_date for r in rows] + full_dates)
    if order == "ambiguous":
        warnings.append("The dates on this statement could be read day-first or month-first; they were read "
                        "day-first. Check a few dates against the statement.")
    year_hint = _year_hint(full_dates, order)
    period_found = period_labelled or period_ranges or period_closing
    period_order = order
    if not any(d.kind == "num" for d in [r.raw_date for r in rows] + full_dates):
        # Rows dated "DEC 03" say nothing about day/month order: the period's own dates do
        # ("STATEMENT DATE 12/31/2025" is month-first). Without this, 12/01/2025 was read as
        # 12 January and every December row landed a year early (bookkeeper review 2026-12-22).
        period_order = _date_order(period_found)
        period_order = order if period_order == "ambiguous" else period_order
    period = _period(period_found, period_order)
    for r in rows:
        _assign(r, r.cols or Columns(), card)
    # One signed "Amount" column: when some amounts carry a minus (or brackets / DR) and others do
    # not, the unsigned ones are money in. (Card statements already read unsigned amounts as charges.)
    if not card and any(a.sign == -1 for r in rows for a in r.amounts):
        for r in rows:
            if "direction guessed" in r.notes and r.balance is None:
                r.money_in, r.money_out = r.money_out, None
                r.notes.remove("direction guessed")
    # Several accounts on one statement (a credit union's savings and checking): each has its own
    # opening and ending balance, and its own running balance (bookkeeper review 2026-12-22).
    starts = {}
    for at, value in openings:
        starts.setdefault(at, value)
    several = (len(starts) > 1 and len(set(closings)) > 1 and len(set(closings)) == len(starts)
               and len(set(starts.values())) == len(starts))
    _apply_balances(rows, opening, card, starts if several else None)
    if several:
        opening, closing = sum(starts.values(), Decimal("0")), sum(set(closings), Decimal("0"))
        warnings.append(f"This statement has {len(starts)} accounts. Their transactions are listed together, and the "
                        "opening and closing balances shown are the accounts added up. To import into QuickBooks, "
                        "upload each account's pages separately or check which account each row belongs to.")
    section_checks = _section_checks(rows, summary_lines, opening, closing, warnings) if not card else []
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
    result = _summarise(txs, opening, closing, currency, order, warnings, card, period, printed)
    result["section_checks"] = section_checks
    return result


def _section_checks(rows: list[Row], summary: dict[str, dict[str, Any]], opening: Decimal | None,
                    closing: Decimal | None, warnings: list[str]) -> list[dict[str, Any]]:
    """Compare each section's rows with the statement's own summary on page 1. When the totals do not
    add up, this says which section is off, and the rows of that section are highlighted."""
    keyed = [r for r in rows if r.section_key]
    if len(summary) < 2 or not keyed:
        return []
    read: dict[str, tuple[Decimal, int]] = {}
    for r in keyed:
        amount = r.money_out if r.money_out is not None else (r.money_in or Decimal("0"))
        total, n = read.get(r.section_key, (Decimal("0"), 0))
        read[r.section_key] = (total + amount, n + 1)
    checks = []
    for key, printed in summary.items():
        total, n = read.get(key, (Decimal("0"), 0))
        ok = total == printed["amount"] and (printed["count"] is None or printed["count"] == n)
        checks.append({"section": key, "label": printed["label"], "printed": _fmt(printed["amount"]),
                       "printed_count": printed["count"], "read": _fmt(total), "read_count": n, "matches": ok})
    # Rows in a section the summary does not list at all.
    for key, (total, n) in read.items():
        if key not in summary:
            checks.append({"section": key, "label": key.replace("_", " ").capitalize(), "printed": None,
                           "printed_count": None, "read": _fmt(total), "read_count": n, "matches": None})
    tin = sum((r.money_in or Decimal("0") for r in rows), Decimal("0"))
    tout = sum((r.money_out or Decimal("0") for r in rows), Decimal("0"))
    totals_off = opening is not None and closing is not None and opening + tin - tout != closing
    for c in checks:
        if c["matches"] is False:
            counts = (f" ({c['printed_count']} transactions)" if c["printed_count"] is not None else "")
            if c["read_count"]:
                warnings.append(f"{c['label']}: the statement's summary says {Decimal(c['printed']):,.2f}{counts}, but RAMVORA "
                                f"read {Decimal(c['read']):,.2f} ({c['read_count']} transactions). Check the rows in that section.")
            else:
                warnings.append(f"{c['label']}: the statement's summary says {Decimal(c['printed']):,.2f}{counts}, but RAMVORA "
                                "did not find this section. Its transactions were probably put in another section.")
            if totals_off:
                for r in keyed:
                    if r.section_key == c["section"] and "its section does not match the statement's summary" not in r.notes:
                        r.notes.append("its section does not match the statement's summary")
    return checks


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
    elif (len(amts) == 1 and cols.bal_x is not None and (cols.out_x is not None or cols.in_x is not None)
          and abs(amts[0].x - cols.bal_x) < min(abs(amts[0].x - x) for x in (cols.out_x, cols.in_x) if x is not None)
          and abs(amts[0].x - cols.bal_x) < 40):
        # Only the running balance was readable ("INTEREST PAID  1:37  5,616.12" on a scan): it is the
        # balance, not a deposit; the amount is worked out from it below (bookkeeper review 2026-12-22).
        r.balance = _signed(amts[0])
        amts = []
    if not amts:
        r.notes.append("no amount found")
        return
    if len(amts) > 1 and any(a.value for a in amts):
        amts = [a for a in amts if a.value] or amts      # "0.00" printed in the empty Debit or Credit column
    if len(amts) > 1:
        r.notes.append("more than one amount on the line")
    a = amts[0]
    if card and r.section == "pay_in" and a.mark is None and a.sign is None:
        r.money_in = a.value           # listed under "Payments and Other Credits" without a minus
        return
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
    if r.section in ("in", "out") and not card:
        # A sectioned statement: the section title says which way the money went.
        (r.__setattr__("money_in", a.value) if r.section == "in" else r.__setattr__("money_out", a.value))
        return
    r.money_out = a.value          # provisional; the balance check decides
    if not card:                   # an unmarked amount on a card statement is a charge
        r.notes.append("direction guessed")


def _apply_balances(rows: list[Row], opening: Decimal | None, card: bool = False,
                    starts: dict[int, Decimal] | None = None) -> None:
    """Use the running balance to set (or confirm) money in / out, and flag rows that disagree.
    ``starts``: row index -> opening balance, when several accounts are on one statement."""
    prev = opening
    for index, r in enumerate(rows):
        if starts and index in starts:
            prev = starts[index]
        amount = r.money_out if r.money_out is not None else r.money_in
        if amount is None and r.balance is not None and prev is not None and r.balance != prev \
                and "no amount found" in r.notes:
            # The amount could not be read but the running balance could: the change in balance is the
            # amount. Flagged, so the customer checks it against the statement.
            delta = r.balance - prev
            if (delta < 0) != card:
                r.money_out = abs(delta)
            else:
                r.money_in = abs(delta)
            r.notes.remove("no amount found")
            r.notes.append("amount worked out from the running balance; check it")
            prev = r.balance
            continue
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
    text = re.sub(r"^\d{4,8}(?=[A-Za-z])", "", text.strip())   # a bank's transaction code glued on ("404167IFT OUT")
    return re.sub(r"\s+", " ", text.replace("''", "'")).strip()[:300]


def printed_totals_check(total_out: Decimal, total_in: Decimal, printed: dict[str, Any] | None) -> dict[str, Any] | None:
    """Compare money out / in with the totals printed on the statement (used when it has no balances)."""
    if not printed:
        return None
    d_out = total_out - Decimal(str(printed["money_out"]))
    d_in = total_in - Decimal(str(printed["money_in"]))
    return {"balance_matches": d_out == 0 and d_in == 0, "difference": f"{abs(d_out) + abs(d_in):.2f}",
            "basis": "printed_totals", "money_out_difference": f"{d_out:.2f}", "money_in_difference": f"{d_in:.2f}"}


def _fmt(x: Decimal | None) -> str | None:
    return None if x is None else f"{x:.2f}"


def _summarise(txs: list[dict[str, Any]], opening: Decimal | None, closing: Decimal | None, currency: str | None,
               order: str, warnings: list[str], card: bool = False,
               period: tuple[date | None, date] | None = None,
               printed: tuple[Decimal, Decimal] | None = None) -> dict[str, Any]:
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
    elif printed is not None:
        check = printed_totals_check(total_out, total_in, {"money_out": printed[0], "money_in": printed[1]})
        if not check["balance_matches"]:
            warnings.append(f"Money out and money in are off by {check['difference']} from the totals printed on the "
                            "statement. Some transactions may be missing or misread; check the flagged rows.")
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
        "check": check,
        "printed_totals": ({"money_out": _fmt(printed[0]), "money_in": _fmt(printed[1])} if printed else None),
        "date_order": "mdy" if order == "mdy" else "dmy",
        "transactions": txs, "warnings": warnings,
        "period_start": (period[0].isoformat() if period and period[0] else min(days) if days else None),
        "period_end": (period[1].isoformat() if period else max(days) if days else None),
    }


# --------------------------------------------------------------------------- files

class StatementCancelled(Exception):
    """The customer stopped a statement that was being read in the background."""


def read_pdf(data: bytes, *, max_pages: int, max_scanned: int, lock, render_scan, ocr_words,
             progress: Callable[[int, int], None] | None = None,
             cancelled: Callable[[], bool] | None = None) -> tuple[dict[str, Any], int, bool]:
    """Read a statement PDF. ``render_scan(page)`` and ``ocr_words(image)`` come from the main reader so
    scanned pages use the same limits. Returns (statement, pages, used_ocr).

    Pages are read one at a time: a scanned page is rendered, read by OCR and let go before the next,
    so a long statement does not hold every page image in memory. ``progress(done, total)`` is called
    after each page and ``cancelled()`` is checked before each (large files read in the background)."""
    import pypdfium2 as pdfium
    from app.layout import words_from_pdf_page
    used_ocr = False
    pages: list[list[Line]] = []
    with lock:
        doc = pdfium.PdfDocument(data)
        count = len(doc)
    try:
        if count > max_pages:
            raise ValueError(f"This statement has {count} pages; the limit is {max_pages}.")
        scanned = 0
        for i in range(count):
            if cancelled is not None and cancelled():
                raise StatementCancelled()
            image = None
            words: list[Word] | None = None
            with lock:
                page = doc[i]
                try:
                    tp = page.get_textpage()
                    try:
                        if len(tp.get_text_bounded().strip()) >= 20:
                            words = words_from_pdf_page(tp, page.get_size()[1])
                    finally:
                        tp.close()
                    if words is None:
                        scanned += 1
                        if scanned > max_scanned:
                            raise ValueError(f"This statement has more than {max_scanned} scanned pages. "
                                             "Split it and try again.")
                        image = render_scan(page)
                finally:
                    page.close()
            if image is not None:
                used_ocr = True
                try:
                    words = ocr_words(image)
                finally:
                    image.close()
            pages.append(group_lines(words, gap_factor=1.2) if words else [])
            if progress is not None:
                progress(i + 1, count)
    finally:
        with lock:
            doc.close()
    statement = read_lines(pages)
    statement["pages"] = len(pages)
    statement["ocr_used"] = used_ocr
    if used_ocr:
        statement["warnings"].append("Some pages were scanned images and were read by OCR; check the flagged rows "
                                     "and the totals against the statement.")
    return statement, len(pages), used_ocr
