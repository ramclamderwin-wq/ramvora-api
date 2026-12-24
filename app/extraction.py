from __future__ import annotations

import os
import re
from datetime import date, datetime
from decimal import Decimal, InvalidOperation
from typing import Any

_CURRENCY_CODES = {
    "USD", "BZD", "EUR", "GBP", "CAD", "AUD", "NZD", "MXN", "JPY",
    "CHF", "INR", "SGD", "HKD", "BRL", "COP", "GTQ", "HNL", "CRC",
    "PAB", "DOP", "JMD", "TTD",
    # Three-decimal currencies (1 dinar = 1,000 fils/millimes): amounts keep 3 decimals.
    "KWD", "BHD", "OMR", "JOD", "TND",
    # Southern/eastern/western Africa and others seen on trade invoices.
    "ZAR", "NAD", "ZMW", "BWP", "KES", "NGN", "GHS", "MUR", "UGX", "TZS", "MZN", "AED", "SAR", "QAR", "CNY",
    "SEK", "NOK", "DKK", "PLN", "CZK", "HUF", "TRY", "ILS", "THB", "MYR", "IDR", "PHP", "KRW", "TWD", "VND", "PEN",
    "CLP", "ARS", "UYU",
}
# Local currency symbols written before an amount ("N$ 498.00", "R 5 081,30", "K 1,250.00").
# A money amount: has cents ("1 234,50", "24471.14") - so SKUs and sizes ("80R22.5") never count.
_MONEY_AFTER = r"\s?[(-]?\d[\d,. ']*[.,]\d{2}(?!\d)"
_LOCAL_SYMBOLS = [(re.compile(r"(?<![A-Za-z0-9/.])N\$" + _MONEY_AFTER), "NAD"),
                  (re.compile(r"(?<![A-Za-z0-9/.$])R" + _MONEY_AFTER), "ZAR"),
                  (re.compile(r"(?<![A-Za-z0-9/.])K" + _MONEY_AFTER), "ZMW"),
                  (re.compile(r"(?<![A-Za-z0-9/.])KSh" + _MONEY_AFTER), "KES"),
                  (re.compile(r"(?<![A-Za-z])US\$" + _MONEY_AFTER), "USD"),
                  (re.compile(r"₦\s?\d"), "NGN"), (re.compile(r"(?<![A-Za-z])GH₵|₵\s?\d"), "GHS")]
# Tax line labels by language: EN sales tax/tax/GST/VAT/HST/PST, ES/PT/IT IVA/impuesto,
# DE MwSt/USt/Mehrwertsteuer/Umsatzsteuer, FR TVA/TPS/TVQ/TVH, NL BTW, IN CGST/SGST/IGST.
TAX_LABELS = (r"(?:tax\s*[:.\-]?\s*(?:vat|gst|hst|iva|sales\s+tax)|sales\s+tax|tax|gst|hst|pst|qst|vat|iva|impuestos|impuesto|"
              r"mwst\.?|ust\.?|mehrwertsteuer|umsatzsteuer|tva|tps|tvq|tvh|btw|[cis]gst)")
THREE_DECIMAL_CURRENCIES = {"KWD", "BHD", "OMR", "JOD", "TND"}
_CODES = "|".join(sorted(_CURRENCY_CODES - {"BZD"})) + "|BZD"
_CURRENCY_SYMBOLS = {"BZ$": "BZD", "$": None, "€": "EUR", "£": "GBP"}
# Numeric tokens are intentionally strict: malformed OCR such as 1O5.00
# must fail as a whole rather than silently becoming 1.00.
_AMOUNT_TOKEN = re.compile(
    # "-$242.49" / "($242.49)": a credit memo's minus or bracket printed before the dollar sign.
    r"(?<![A-Za-z0-9.,])(?:[-(](?=[$€£]))?(?:BZ\$\s*|(?:" + _CODES + r")\s*|N\$\s*|US\$\s*|R\s?(?=[(-]?\d)|K\s?(?=[(-]?\d)|[$€£]\s*)?"
    # Groups: 1,234 / 1.234 / 1 234 / 1'234 (Swiss) / 1,23,456 (Indian lakh)
    r"\(?-?(?:\d{1,3}(?:[,. '\u2019]\d{3})+|\d{1,2}(?:,\d{2})+,\d{3}|\d+)(?:[,.]\d{1,2})?-?\)?"
    r"(?![A-Za-z0-9%])(?!(?:[.,]\d))",
    re.IGNORECASE,
)
_DATE_TOKEN = re.compile(
    r"(\d{4}[-/]\d{1,2}[-/]\d{1,2}|"
    r"\d{1,2}[-/.]\d{1,2}[-/.]\d{2,4}|"
    r"[A-Za-z]{3,9}\s+\d{1,2},?\s+\d{4}|"
    r"\d{1,2}\s+[A-Za-z]{3,9}\.?\s+\d{4}|"
    r"\d{1,2}-[A-Za-z]{3,9}-\d{2,4}|"
    r"\d{1,2}\s+de\s+[A-Za-záéíóúñ]+\s+de\s+\d{4})",
    re.IGNORECASE,
)


def _clean_text(value: str) -> str:
    value = value.replace("\x00", " ").replace("\u00a0", " ")
    # Thin, narrow no-break and figure spaces are thousands separators in many locales.
    value = re.sub(r"[\u2009\u202f\u2007]", " ", value)
    value = re.sub(r"[ \t]+", " ", value)
    value = re.sub(r"\n{3,}", "\n\n", value)
    return value.strip()


def _clean_keep_columns(value: str) -> str:
    """Like _clean_text but keeps wide gaps (3+ spaces = a new column in layout text)."""
    value = value.replace("\x00", " ").replace("\u00a0", " ").replace("\t", "   ")
    value = re.sub(r"[\u2009\u202f\u2007]", " ", value)
    value = re.sub(r"(?<! ) {2}(?! )", " ", value)        # a double space is not a column gap
    value = re.sub(r"\n{3,}", "\n\n", value)
    return value.strip()


def _normalise_amount(value: str | None) -> str | None:
    if not value:
        return None
    original = value.strip()
    negative = original.startswith("(") and original.endswith(")")
    value = original.strip("()").strip()
    if re.match(r"^-\s*[$€£]", value):       # "-$242.49"
        negative = True
        value = value[1:].lstrip()
    # SAP and many ERPs print credits with a trailing minus: "50.00-" is -50.00.
    if value.endswith("-") and not value.startswith("-"):
        negative = True
        value = value[:-1].rstrip()
    prefix = re.match(r"^(?:BZ\$|(?:" + _CODES + r")|[$€£])", value, flags=re.I)
    three_dp_currency = bool(prefix) and prefix.group(0).upper() in THREE_DECIMAL_CURRENCIES
    value = re.sub(r"^(?:BZ\$|N\$|US\$|(?:" + _CODES + r")|[$€£])\s*", "", value, flags=re.I)
    value = re.sub(r"^[RK]\s?(?=[(-]?\d)", "", value)        # rand / kwacha: "R24 471.14"
    if value.startswith("(") and value.endswith(")"):
        negative = True
        value = value[1:-1].strip()
    if value.startswith("-"):
        negative = True
        value = value[1:].strip()
    value = value.replace(" ", "").replace("'", "").replace("\u2019", "")
    if not re.fullmatch(r"-?\d[\d.,]*", value):
        return None

    places = Decimal("0.01")
    if "," in value and "." in value:
        decimal_sep = "," if value.rfind(",") > value.rfind(".") else "."
        if len(value.rsplit(decimal_sep, 1)[-1]) == 3:
            places = Decimal("0.001")   # 12,345.678: three decimals are never rounded away
        value = value.replace("." if decimal_sep == "," else ",", "").replace(",", ".")
    elif "," in value:
        tail = value.rsplit(",", 1)[-1]
        if len(tail) in (1, 2):
            value = value.replace(",", ".")
        elif len(tail) == 3 and three_dp_currency and value.count(",") == 1:
            value = value.replace(",", "."); places = Decimal("0.001")
        elif len(tail) == 3:
            value = value.replace(",", "")
        else:
            return None
    elif "." in value:
        tail = value.rsplit(".", 1)[-1]
        if len(tail) == 3 and three_dp_currency and value.count(".") == 1:
            places = Decimal("0.001")       # KWD 1.250 is one dinar 250 fils
        elif len(tail) == 3:
            value = value.replace(".", "")
        elif len(tail) not in (1, 2):
            return None

    try:
        amount = Decimal(value)
        if negative:
            amount = -abs(amount)
        return str(amount.quantize(places))
    except (InvalidOperation, ValueError):
        return None


def _amounts_in_line(line: str) -> list[str]:
    # Strip sentence punctuation without changing decimal separators.
    line = line.rstrip(" \t.,;:")
    # Percentages are not amounts. A tax line may contain both a rate and
    # the monetary tax amount; preserve only currency/amount tokens.
    candidates: list[str] = []
    for match in _AMOUNT_TOKEN.finditer(line):
        token = match.group(0).strip()
        end = match.end()
        if end < len(line) and line[end:end + 1] == "%":
            continue
        if not any(ch.isdigit() for ch in token):
            continue
        candidates.append(token)
    return candidates


def _label_amount(text: str, labels: str, *, allow_next_line: bool = True) -> str | None:
    # Require an actual separator followed by a numeric/currency token.
    # This prevents "Total Tax" and "Tax ID" from being mistaken for
    # monetary labels just because they begin with "Total" or "Tax".
    label_re = re.compile(
        rf"^\s*(?:{labels})(?![A-Za-z0-9])\s*(?:[:.]?\s*\((?:[^\n)]*%|[\d.,:\s]{{1,8}})\))?\s*(?:(?:[:;?#]|-(?![\d$€£(]))\s*|\s+)"
        rf"(?=(?:BZ\$|{_CODES})\s*(?:N\$|US\$|R|K|[$€£])?\s*[(+-]?\d|(?:N\$\s?|US\$\s?|R\s?|K\s?)[(-]?\d|[(€£$-]|\d)"
        rf"((?:.*?))\s*$", re.I
    )
    lines = text.splitlines()
    for index, line in enumerate(lines):
        match = label_re.match(line)
        if not match:
            continue
        value_part = match.group(1)
        amounts = _amounts_in_line(value_part)
        # "TOTAL (2 items) 20,000": a bare 1-2 digit count before a real money amount
        # (one with a separator) is a quantity, not the value.
        while len(amounts) >= 2 and re.fullmatch(r"[(\[]?\d{1,2}[)\]]?", amounts[0]) and \
                re.search(r"\d[.,]\d", amounts[1]):
            amounts = amounts[1:]
        # "TOTAL (Qty 2.00) 60,000": a number right after a quantity word is a count.
        if len(amounts) >= 2 and re.match(r"^\W*(?:qty|quantity|items?|pcs|units?)\b", value_part, re.I):
            amounts = amounts[1:]
        if amounts:
            # The first token belongs to the labelled field. Later tokens
            # may be "Paid", "Balance", or another amount on the same line.
            return _normalise_amount(amounts[0])
        if allow_next_line and index + 1 < len(lines):
            amounts = _amounts_in_line(lines[index + 1])
            if amounts:
                return _normalise_amount(amounts[0])
    return None


# Lenient labels for photographed receipts, where OCR garbles letters
# ("SUBTTL", "SUB [UT", "Tota!", "otal") and leaves junk words before the amount.
# Used only when the strict labels above found nothing; results are flagged.
_LOOSE_SUBTOTAL = re.compile(r"^\W{0,3}sub\s*[-\[(]?\s*(?:t\w{0,5}|\[\w{1,3})\b", re.I)
_LOOSE_TOTAL = re.compile(r"^\W{0,3}(?:grand\s+)?(?:[t7][o0]ta[l1i!|]|[o0]tal)(?=\W|\s|$)", re.I)
# "Total Bottle Deposit $0.10", "Total Coupons", "Total Savings": part of the receipt, not the amount paid.
_NOT_A_MONEY_TOTAL = re.compile(r"\b(?:items?|qty|quantity|pcs|disc\w*|tax|vat|weight|count|tms|itens|deposits?|"
                                r"coupons?|savings?|crv)\b", re.I)


def _loose_amount(text: str, label: re.Pattern, *, skip: re.Pattern | None = None,
                  largest: bool = False) -> str | None:
    for line in text.splitlines():
        match = label.match(line)
        if not match:
            continue
        rest = line[match.end():]
        if skip is not None and skip.search(rest[:20]):
            continue
        rest = re.sub(r"(\d)[.,] (\d{3})\b", r"\1.\2", rest)  # OCR "28. 182" -> "28.182"
        amounts = [a for a in _amounts_in_line(rest) if sum(ch.isdigit() for ch in a) >= 2]
        values = [v for v in (_normalise_amount(a) for a in amounts) if v is not None]
        if values:
            # Receipts right-align the money column: the last amount is the value. On a
            # total line, stray counts ("TOTAL qty 2.00 60,000") are smaller, so take the largest.
            return max(values, key=lambda v: Decimal(v)) if largest else values[-1]
    return None


_SPACED_INT = re.compile(r"(?<![\d.,])\d{1,3}(?: \d{3})+(?![\d]|[.,]\d)")
_SPACED_LABELS = {
    "total": re.compile(r"^\s*(?:grand\s+)?total\b(?!\s+(?:tax|vat|gst|iva)\b)", re.I),
    "subtotal": re.compile(r"^\s*sub[\s_\-]*total\b", re.I),
    "tax": re.compile(r"^\s*(?:sales\s+)?(?:tax|vat|gst|hst|pst|iva|mwst|ust|tva|tps|tvq|btw)(?![A-Za-z])"
                      r"(?!\.?\s*(?:-?\s*id|no\b|nr\b|number|reg|registration|#|code|point|invoice|exempt))", re.I),
}


_TRUNC_AFTER = re.compile(r"^[#_'\u2019\u00b7.,\-][0-9]")
_TRUNC_BEFORE = re.compile(r"[0-9][#_'\u2019\u00b7]$")
_LONE_GROUP = re.compile(r"^(?:[A-Z]{3}\s*|[$€£]\s*)?\d{1,3}[.,]\d{3}$", re.I)


def _amount_shape_fields(text: str) -> tuple[set[str], set[str]]:
    """(cut_off, ambiguous) field names, from the labelled total/subtotal/tax lines.

    cut_off: the matched number touches more digits through a character we can't read
    as part of a number ("1#234.50", "12'34.50"), so the value may be truncated.
    ambiguous: one separator followed by exactly three digits ("1.250"), which is a
    thousands group in most invoices but a decimal in some.
    """
    cut, ambiguous = set(), set()
    for line in text.splitlines():
        for name, label in _SPACED_LABELS.items():
            m = label.match(line)
            if not m:
                continue
            rest = line[m.end():]
            for tok in _AMOUNT_TOKEN.finditer(rest):
                if not any(ch.isdigit() for ch in tok.group(0)):
                    continue
                if _TRUNC_AFTER.match(rest[tok.end():tok.end() + 2]) or _TRUNC_BEFORE.search(rest[max(0, tok.start() - 2):tok.start()]):
                    cut.add(name)
                if _LONE_GROUP.match(tok.group(0).strip()):
                    ambiguous.add(name)
    return cut, ambiguous


def _spaced_amount_fields(text: str) -> set[str]:
    """Fields whose labelled line holds a space-grouped number without decimals ("100 200").

    Such text is either a thousands group or two separate numbers; it is never guessed silently.
    """
    out = set()
    for line in text.splitlines():
        for name, label in _SPACED_LABELS.items():
            if label.match(line) and _SPACED_INT.search(line[label.match(line).end():]):
                out.add(name)
    return out


def _normalise_date(raw: str | None) -> str | None:
    return _normalise_date_with_inference(raw)[0]


def _normalise_date_with_inference(raw: str | None, order: str | None = None) -> tuple[str | None, bool]:
    """Return (iso_date, inferred). ``inferred`` is True when an ambiguous numeric
    date such as 05/11/2021 was resolved using AMBIGUOUS_DATE_ORDER (default MDY,
    the US convention; set it to DMY, or empty to leave such dates unresolved)."""
    iso = _normalise_date_strict(raw)
    if iso or not raw:
        return iso, False
    numeric = re.fullmatch(r"(\d{1,2})[-/.](\d{1,2})[-/.](\d{2,4})", raw.strip())
    order = (order or os.getenv("AMBIGUOUS_DATE_ORDER", "MDY")).strip().upper()
    if not numeric or order not in ("MDY", "DMY"):
        return None, False
    first, second, year = map(int, numeric.groups())
    if year < 100:
        year += 2000 if year < 70 else 1900
    month, day = (first, second) if order == "MDY" else (second, first)
    try:
        return date(year, month, day).isoformat(), True
    except ValueError:
        return None, False


def _normalise_date_strict(raw: str | None) -> str | None:
    if not raw:
        return None
    value = raw.strip().replace(",", "")
    formats = ("%Y-%m-%d", "%Y/%m/%d", "%d %b %Y", "%d %B %Y",
               "%b %d %Y", "%B %d %Y", "%d-%b-%Y", "%d-%B-%Y", "%d-%b-%y")
    for fmt in formats:
        try:
            return datetime.strptime(value, fmt).date().isoformat()
        except ValueError:
            pass
    spanish = re.fullmatch(r"(\d{1,2})\s+de\s+([A-Za-záéíóúñ]+)\s+de\s+(\d{4})", value, re.I)
    spanish_short = re.fullmatch(r"(\d{1,2})\s+(?:de\s+)?([A-Za-záéíóúñ]{3,4})\.?\s+(?:de\s+)?(\d{4})", value, re.I)
    if spanish:
        day, month_name, year = spanish.groups()
        spanish_months = {
            "enero": 1, "febrero": 2, "marzo": 3, "abril": 4,
            "mayo": 5, "junio": 6, "julio": 7, "agosto": 8,
            "septiembre": 9, "setiembre": 9, "octubre": 10,
            "noviembre": 11, "diciembre": 12,
            "ene": 1, "enero": 1, "feb": 2, "febrero": 2,
            "mar": 3, "marzo": 3, "abr": 4, "abril": 4,
            "may": 5, "mayo": 5, "jun": 6, "junio": 6,
            "jul": 7, "julio": 7, "ago": 8, "agosto": 8,
            "sep": 9, "sept": 9, "set": 9, "oct": 10,
            "nov": 11, "dic": 12,
        }
        month = spanish_months.get(month_name.lower())
        if month:
            try:
                return date(int(year), month, int(day)).isoformat()
            except ValueError:
                return None
    if spanish_short:
        day, month_name, year = spanish_short.groups()
        spanish_months = {
            "ene": 1, "feb": 2, "mar": 3, "abr": 4, "may": 5, "jun": 6,
            "jul": 7, "ago": 8, "sep": 9, "sept": 9, "set": 9,
            "oct": 10, "nov": 11, "dic": 12,
        }
        month = spanish_months.get(month_name.lower())
        if month:
            try:
                return date(int(year), month, int(day)).isoformat()
            except ValueError:
                return None
    numeric = re.fullmatch(r"(\d{1,2})[-/.](\d{1,2})[-/.](\d{2,4})", value)
    if numeric:
        first, second, year = map(int, numeric.groups())
        if year < 100:
            year += 2000 if year < 70 else 1900
        # Resolve only when one component cannot be a month. Ambiguous
        # values such as 01/02/2026 are deliberately not guessed.
        if first > 12 >= second:
            day, month = first, second
        elif second > 12 >= first:
            month, day = first, second
        else:
            return None
        try:
            return date(year, month, day).isoformat()
        except ValueError:
            return None
    return None


def _total_line_breakdown(text: str) -> tuple[str, str, str] | None:
    for line in text.splitlines():
        if not re.match(r"^\s*(?:grand\s+)?total\b(?!\s+(?:tax|vat|gst|iva)\b)", line, re.I):
            continue
        amounts = [_normalise_amount(a) for a in _amounts_in_line(line)]
        amounts = [a for a in amounts if a is not None]
        if len(amounts) >= 3:
            net, vat, gross = (Decimal(a) for a in amounts[-3:])
            if net > 0 and vat >= 0 and abs(net + vat - gross) <= Decimal("0.02"):
                return amounts[-3], amounts[-2], amounts[-1]
    return None


_DATE_LABEL = re.compile(
    r"^\s*(?:(?:tax\s+)?invoice\s+date|date\s+of\s+(?:invoice|issue|supply)|issue\s+date|date\s+issued|issued\s+on|"
    r"(?:credit|debit)(?:\s+note)?\s+date|document\s+date|statement\s+date|tax\s+point(?:\s+date)?|"
    r"fecha\s+de\s+(?:factura|emisi[oó]n)|rechnungsdatum|belegdatum|date\s+de\s+(?:la\s+)?facture|data\s+(?:da\s+)?fatura|"
    r"date|dated|datum|fecha|data|[bo]?ate(?=\s*:)|dete(?=\s*:)|dale(?=\s*:))\b\s*[:#\-.]?", re.I)
_NOT_INVOICE_DATE = re.compile(r"due|vencimiento|f[äa]llig|[ée]ch[ée]ance|delivery|ship|order|period|from|to\b|until|valid",
                               re.I)
_NUMERIC_DATE = re.compile(r"(?<!\d)(\d{1,2})[-/.](\d{1,2})[-/.](\d{2,4})(?!\d)")
_TERMS_DAYS = re.compile(r"\b(?:net|terms?:?\s*net|within|payable\s+in|due\s+in)\s*(\d{1,3})\b|\b(\d{1,3})\s+days\b", re.I)


def _order_hint(text: str) -> tuple[str | None, bool]:
    """(order, strong): day-first or month-first from evidence on this document. strong=True
    only when another date on it is unambiguous; language/country clues are weak evidence."""
    mdy = dmy = 0
    for a, b, _y in _NUMERIC_DATE.findall(text):
        a, b = int(a), int(b)
        if a > 12 >= b:
            dmy += 3            # another date on this document is unambiguously day-first
        elif b > 12 >= a:
            mdy += 3
    strong = mdy != dmy
    if strong:
        return ("MDY" if mdy > dmy else "DMY"), True
    if re.search(r"\b(?:fecha|datum|rechnung|facture|fattura|fatura|mwst|ust|tva|iva|btw)\b", text, re.I):
        dmy += 2
    if re.search(r",\s*[A-Z]{2}\s+\d{5}(?:-\d{4})?\b|\bEIN\b|\bSales\s+Tax\b", text):
        mdy += 2                # US address (", TX 78759"), US tax wording
    if re.search(r"[£€]|\b(?:GBP|EUR|ZAR|NAD|ZMW|BWP|KES|NGN|GHS|AUD|NZD|INR|SGD|HKD|CHF|AED|SAR|KWD|BHD|OMR|JOD|TND)\b"
                 r"|\bVAT\b|\(Pty\)|\b[A-Z]{1,2}\d[A-Z\d]?\s*\d[A-Z]{2}\b|\bABN\b|\bGST\s+Reg", text):
        dmy += 2
    if mdy == dmy:
        return None, False
    return ("MDY" if mdy > dmy else "DMY"), False


def _resolve_numeric(raw: str, hint: str | None, text: str, strong: bool = False) -> tuple[str | None, bool]:
    """(iso, guessed) for a dd/mm vs mm/dd date; guessed=True when no evidence settled it."""
    m = re.fullmatch(r"(\d{1,2})[-/.](\d{1,2})[-/.](\d{2,4})", raw.strip())
    if not m:
        return None, False
    a, b, y = map(int, m.groups())
    if y < 100:
        y += 2000 if y < 70 else 1900

    def make(month: int, day: int) -> date | None:
        try:
            return date(y, month, day)
        except ValueError:
            return None
    as_mdy, as_dmy = make(a, b), make(b, a)
    if as_mdy and not as_dmy:
        return as_mdy.isoformat(), False
    if as_dmy and not as_mdy:
        return as_dmy.isoformat(), False
    if not as_mdy:
        return None, False
    if as_mdy == as_dmy:
        return as_mdy.isoformat(), False
    # Due date minus payment terms settles it ("Due Date 09/12/2025", "Net 30" -> 9 Nov).
    terms = _TERMS_DAYS.search(text)
    due_line = re.search(r"(?:due\s+date|payment\s+due|fecha\s+de\s+vencimiento|f[äa]llig\w*)\b[^\n]*?"
                         r"(\d{1,2}[-/.]\d{1,2}[-/.]\d{2,4})", text, re.I)
    if terms and due_line:
        days = int(terms.group(1) or terms.group(2))
        dm = re.fullmatch(r"(\d{1,2})[-/.](\d{1,2})[-/.](\d{2,4})", due_line.group(1))
        da, db, dy = map(int, dm.groups())
        dy += 2000 if dy < 100 and dy < 70 else (1900 if dy < 100 else 0)
        for order, inv in (("MDY", as_mdy), ("DMY", as_dmy)):
            try:
                due = date(dy, da, db) if order == "MDY" else date(dy, db, da)
            except ValueError:
                continue
            if (due - inv).days == days:
                return inv.isoformat(), False
    if hint in ("MDY", "DMY"):
        return (as_mdy if hint == "MDY" else as_dmy).isoformat(), not strong
    configured = os.getenv("AMBIGUOUS_DATE_ORDER", "MDY").strip().upper()
    if configured not in ("MDY", "DMY"):
        return None, True
    return (as_mdy if configured == "MDY" else as_dmy).isoformat(), True


def _invoice_date(text: str) -> tuple[str | None, bool, bool]:
    """Return (iso_date, label_found, guessed). Labels may sit in any column of a line."""
    hint, strong = _order_hint(text)
    found_label = False
    all_lines = text.splitlines()
    for line_no, line in enumerate(all_lines):
        segs = re.split(r"\s{3,}", line.strip())
        for idx, seg in enumerate(segs):
            m = _DATE_LABEL.match(seg)
            if not m or _NOT_INVOICE_DATE.search(seg[:m.end() + 2]):
                continue
            value = seg[m.end():]
            if not value.strip(" :#-.") and idx + 1 < len(segs) and _DATE_TOKEN.search(segs[idx + 1]):
                value = segs[idx + 1]          # "Date :   03/14/2024": the value is in the next column
            elif not value.strip(" :#-.") and line_no + 1 < len(all_lines):
                # (Also when the next column is another label: "Invoice Number   Invoice Date   Due Date"
                # over "0412-002281734   02/01/2022   02/21/2022", bookkeeper review 2026-12-22.)
                # "Billed to     Date of issue" over "Riverside Group     Oct 19, 2025": the value is
                # under the label, in the same column of the next line.
                below = re.split(r"\s{3,}", all_lines[line_no + 1].strip())
                if len(below) == len(segs):
                    value = below[idx]
            token = _DATE_TOKEN.search(value)
            if not token:
                continue
            found_label = True
            raw = token.group(1)
            iso = _normalise_date_strict(raw)
            if iso:
                return iso, True, False
            seg_hint = hint
            if not strong and re.match(r"^\s*(?:fecha|datum|rechnungsdatum|date\s+de|data)\b", seg, re.I):
                seg_hint = "DMY"
            iso, guessed = _resolve_numeric(raw, seg_hint, text, strong)
            if iso or guessed:
                return iso, True, guessed
    # Online orders print only the order date ("Order Placed: October 19, 2025"); used when no
    # invoice date is printed at all.
    if not found_label:
        m = re.search(r"^\s*(?:order\s+placed|order\s+date|date\s+ordered)\s*[:#\-.]?\s*(.+)$", text, re.I | re.M)
        token = _DATE_TOKEN.search(m.group(1)) if m else None
        if token:
            iso = _normalise_date_strict(token.group(1))
            if iso:
                return iso, True, False
    return None, found_label, False


_NUMBER_LABEL_ONLY = re.compile(r"^(?:tax\s+)?invoice\s*(?:number|no\.?|n[o°º]\.?|#|num)\s*[:#.]?$", re.I)
_NUMBER_VALUE = re.compile(r"^#?\s*((?=[A-Z0-9./_-]*\d)[A-Z0-9][A-Z0-9./_-]{1,})$", re.I)


def _number_below_label(column_text: str) -> str | None:
    """A row of labels over a row of values ("Account Number   Invoice Number   Invoice Date" over
    "3-0412-0098812   0412-002281734   02/01/2022"): the invoice number is the value in the same
    column. Only when both rows have the same number of columns (bookkeeper review 2026-12-22)."""
    rows = [line.strip() for line in column_text.splitlines() if line.strip()]
    for i, line in enumerate(rows[:-1]):
        segs = re.split(r"\s{3,}", line)
        hit = next((k for k, seg in enumerate(segs) if _NUMBER_LABEL_ONLY.match(seg.strip())), None)
        if hit is None:
            continue
        below = re.split(r"\s{3,}", rows[i + 1])
        if len(below) == len(segs):
            m = _NUMBER_VALUE.match(below[hit].strip())
            if m and not _DATE_TOKEN.fullmatch(below[hit].strip()):
                return m.group(1)
    return None


def _date_order(label_line: str) -> str | None:
    """Spanish-labelled dates (Fecha...) are day-first; otherwise the configured default."""
    if os.getenv("AMBIGUOUS_DATE_ORDER", "MDY").strip() == "":
        return ""
    return "DMY" if re.match(r"^\s*fecha\b", label_line, re.I) else None


def _first_match(patterns: list[str], text: str) -> str | None:
    for pattern in patterns:
        match = re.search(pattern, text, flags=re.IGNORECASE | re.MULTILINE)
        if match:
            return match.group(1).strip(" \t:#")
    return None


_SUPPLIER_LABEL = re.compile(
    r"^\s*(?:seller|supplier|vendor|exporter|shipper|sold\s+by|from|issued\s+by|"
    r"vendedor|proveedor|exportador|emisor|remitente)\s*[:\-]\s*(.+)$", re.I
)
_PARTY_LABEL = re.compile(
    r"^\s*(?:buyer|importer|consignee|bill(?:ed)?\s+to|sold\s+to|ship\s+to|customer|notify|"
    r"comprador|importador|consignatario|cliente)\b", re.I
)


_LEGAL_SUFFIXES = {"llc": "LLC", "ltd": "Ltd", "inc": "Inc", "sl": "SL", "sa": "SA", "srl": "SRL",
                   "gmbh": "GmbH", "bv": "BV", "plc": "PLC", "llp": "LLP", "lp": "LP", "ag": "AG",
                   "sas": "SAS", "spa": "SpA", "corp": "Corp", "co": "Co", "pte": "Pte", "pty": "Pty"}


def _fix_legal_suffix(name: str | None) -> str | None:
    """OCR often garbles letter case in company endings ("Olive Oil sL"). Restore the
    standard form for a known ending when its case is mixed in a way no company uses."""
    if not name:
        return name
    parts = name.rsplit(" ", 1)
    if len(parts) == 2:
        core = parts[1].rstrip(".,")
        canon = _LEGAL_SUFFIXES.get(core.lower())
        if canon and core not in (canon, canon.upper(), canon.lower(), canon.title()):
            return f"{parts[0]} {canon}{parts[1][len(core):]}"
    return name


_LOGO_MARKS = re.compile(r"^(?:[^\w\s]{1,3}\s+)(?:\d{1,2}\s+)?(?=[A-Z][a-z])")


def _supplier(lines: list[str]) -> str | None:
    name = _supplier_raw(lines)
    if name:
        # A logo read as text before the name ("& 7 Summit Ridge Waste Services"): a name never
        # starts with a lone symbol, so the symbol (and a route number after it) is dropped.
        name = _LOGO_MARKS.sub("", name) or name
    return _fix_legal_suffix(name)


# "Make all checks payable to Riverbend Repair Shop. Thank you ..." names who is paid: the supplier.
_PAYABLE_TO = re.compile(
    r"\b(?:make\s+(?:all\s+)?(?:checks?|cheques?)(?:\s+(?:and|&)\s+money\s+orders?)?\s+payable\s+to|"
    r"(?:checks?|cheques?)\s+(?:should\s+be\s+|are\s+to\s+be\s+)?(?:made\s+)?payable\s+to|"
    r"pay\s+to\s+the\s+order\s+of)\s*:?\s*([^\n!]{2,80})", re.I)
_PAYEE_END = re.compile(r"\.(?:\s|$)|\s{2,}|\s+(?:thank|thanks)\b|,\s", re.I)
_ABBREV_END = re.compile(r"\b(?:inc|ltd|llc|co|corp|[A-Z])$", re.I)
_FINANCE_PAYEE = re.compile(r"\b(?:finance|financial|capital|funding|factor(?:s|ing)?|bank)\b", re.I)


def _payee(text: str) -> str | None:
    """The name after "make checks payable to", when it reads as a name (not a finance company
    the invoice was sold to)."""
    m = _PAYABLE_TO.search(text)
    if not m:
        return None
    value, pos = m.group(1), 0
    while True:
        end = _PAYEE_END.search(value, pos)
        if end and end.group(0).startswith(".") and _ABBREV_END.search(value[:end.start()]):
            pos = end.start() + 1              # "Acme Inc. Thank you": the period belongs to "Inc."
            continue
        break
    value = value[:end.start()] if end else value
    value = value.strip(" :;-\"'")
    if not value or _FINANCE_PAYEE.search(value) or len(value) > 60:
        return None
    if not (_looks_like_a_name(value) or (_COMPANY_END.search(value) and _plausible_text(value))):
        return None
    return value


# "123 Main Street", "45 Harbor Way, Suite 200": an address line, never a company name.
_ADDRESS_LINE = re.compile(
    r"^\s*(?:\d+[A-Za-z]?\s+[\w .'-]*\b(?:street|st|avenue|ave|road|rd|boulevard|blvd|drive|dr|lane|ln|way|"
    r"court|ct|place|pl|highway|hwy|parkway|pkwy|plaza|suite|ste|floor|fl|circle|cir|terrace|ter)\b\.?|"
    r"p\.?\s*o\.?\s*box\b)", re.I)


# Lines that are field labels or amounts ("Total: 10.00", "Balance due 55.00", "USD 1,200.00"),
# never a supplier name.
_NOT_A_NAME = re.compile(
    r"^\s*(?:total|sub\s*total|subtotal|tax|vat|gst|iva|date|due|amount|balance|ship|bill|invoice|paid|payment|"
    r"qty|quantity|price|discount|shipping|freight|terms|po\b|order)\b"
    r"|^[^:\n]{1,30}:\s*\S"
    r"|(?:[$€£]|\b[A-Z]{3}\b)\s*\d"
    r"|\d[.,]\d{2}\b", re.I)


_DOC_TITLE = re.compile(
    r"\b(?:tax\s+invoice|commercial\s+invoice|proforma\s+invoice|pro\s*forma|invoice|credit\s+note|credit\s+memo|"
    r"debit\s+note|statement(?:\s+of\s+account)?|receipt|factura|facture|rechnung|gutschrift|nota\s+de\s+cr[eé]dito|"
    r"avoir|fattura|original|copy|duplicate)\b", re.I)
_COMPANY_END = re.compile(
    r"(?:\b(?:llc|l\.l\.c\.|ltd\.?|limited|inc\.?|incorporated|corp\.?|corporation|co\.?|company|plc|llp|lp|"
    r"gmbh(?:\s*&\s*co\.?\s*kg)?|kg|ag|ug|e\.?k\.?|sarl|s\.a\.r\.l\.|sas|sa|s\.a\.|sl|s\.l\.|srl|s\.r\.l\.|spa|s\.p\.a\.|"
    r"bv|b\.v\.|nv|n\.v\.|oy|ab|as|a/s|aps|pte\.?(?:\s+ltd\.?)?|pty\.?(?:\s+ltd\.?)?|\(pty\)\s*ltd\.?|cc|"
    r"s\.?\s*de\s+r\.?\s*l\.?|s\.?a\.?\s*de\s+c\.?v\.?|ltda\.?|eirl|sac|bhd|sdn\.?\s*bhd\.?|kk|trading|enterprises|group)\s*\.?)$",
    re.I)
_POSTCODE_CITY = re.compile(
    r"^(?:\d{4,6}\s+[A-Za-zÀ-ÿ' .-]+|[A-Za-zÀ-ÿ' .-]+,\s*[A-Z]{2}\s+\d{5}(?:-\d{4})?|"
    r"[A-Za-zÀ-ÿ' .-]+,?\s+\d{4,6}|[A-Z]{1,2}\d[A-Z\d]?\s*\d[A-Z]{2})"
    r"(?:,?\s+(?:[A-Z]{2,3}|USA|United\s+States|United\s+Kingdom|Canada|Germany|France|Spain|Italy|"
    r"South\s+Africa|Namibia|Australia|India))?$")
_CONTACT = re.compile(r"@|https?://|www\.|\b(?:tel|phone|fax|mobile|cell|email|e-mail)\b|\+\d|\(\d{2,4}\)\s*\d", re.I)
_ID_LINE = re.compile(r"\b(?:vat|gst|tax|ust|abn|ein|tin|nif|cif|rfc|siret|kvk|reg|registration|company)\b.{0,15}(?:no|nr|number|id|#|:)",
                      re.I)


def _segments(line: str) -> list[str]:
    """Columns of a layout line (3+ spaces apart), each with doubled text collapsed
    ("Acme Ltd Acme Ltd" -> "Acme Ltd": bold PDF text is often stored twice)."""
    out = []
    for seg in re.split(r"\s{3,}", line.strip()):
        seg = seg.strip(" |\t")
        words = seg.split()
        half = len(words) // 2
        if len(words) % 2 == 0 and half and words[:half] == words[half:]:
            seg = " ".join(words[:half])
        if seg:
            out.append(seg)
    return out


# Addresses without a house number, common in the Caribbean and Central America:
# "Big Creek Road, Independence Village", "Stann Creek District".
_PLACE_LINE = re.compile(
    r"\b(?:street|avenue|road|highway|boulevard|lane|drive)\b\.?\s*,|\b(?:village|district|parish)\b", re.I)


def _looks_like_address_or_contact(seg: str) -> bool:
    return bool(_ADDRESS_LINE.match(seg) or _POSTCODE_CITY.match(seg) or _CONTACT.search(seg)
                or _ID_LINE.search(seg) or re.match(r"^\d", seg) or _PLACE_LINE.search(seg))


_NAME_JOINERS = {"and", "of", "de", "the", "du", "des", "la", "le", "y", "et", "und", "for", "&", "van", "von", "da", "di"}


# One capitalised word ending in .com ("Cartwell.com"): a brand, not a web address line.
_BRAND_DOMAIN = re.compile(r"^[A-Z][A-Za-z0-9-]{2,30}\.com$")


def _looks_like_a_name(cand: str) -> bool:
    """A company or person name: capitalised words, no digits or codes, no web/e-mail text,
    not a fragment ('EN Y', 'DO At'), not form labels ('BILL_TO'), not OCR noise ('YA 4 ¡PJ')."""
    if _BRAND_DOMAIN.match(cand):
        return True       # "Cartwell.com": an online shop's brand, written as its web address
    if re.search(r"_|@|www\.?|\.(?:com|org|net|io|co)\b|\b(?:ID|GSTIN|VAT|TIN|EIN|ABN)\b", cand, re.I):
        return False
    if not _plausible_text(cand):
        return False
    # ID-like codes ("5898-554", "O4AROPO98743125", "6Y9M7d-435"); a plain number in a name is fine.
    if re.search(r"\d{3,}[-/]\d|\b(?=\w*\d)(?=\w*[A-Za-z])\w{6,}\b", cand):
        return False
    if re.search(r"[^\w\s&.,'’()\-À-ÿ]", cand):
        return False
    words = [w.strip(".,'’()-") for w in cand.split()]
    alpha = [w for w in words if w and w.lower() not in _NAME_JOINERS and not w.isdigit()]
    if not alpha or sum(len(w) for w in alpha) < 6:
        return False
    lower = [i for i, w in enumerate(alpha) if not w[0].isupper()]
    # A short lowercase last word after capitalised ones is an OCR-garbled ending ("Supplies ple");
    # in a firm-style name ("X, Y and Z") one OCR-garbled word is tolerated ("king, Richards and Roy",
    # "Duran, Morgan andl Lopez").
    firm_style = "," in cand and re.search(r"\ban[dl]\w?\b|&", cand, re.I) is not None
    ok_ending = lower == [len(alpha) - 1] and len(alpha) >= 3 and len(alpha[-1]) <= 3
    ok_firm = firm_style and len(lower) == 1 and len(alpha) - 1 >= 2
    if lower and not (ok_ending or ok_firm):
        return False
    if sum(len(w) for w in alpha) / len(alpha) < 3:
        return False
    if len(alpha) == 1 and alpha[0].isupper() and len(alpha[0]) <= 4:
        return False
    return True


def _plausible_text(cand: str) -> bool:
    """Never web/e-mail text, ID codes or OCR noise, and at least one real word of 3+ letters
    before any company ending - even when the candidate ends like a company."""
    if re.search(r"@|www\.?|\.(?:com|org|net|io)\b|\b(?:ID|GSTIN)\b|\d{3,}[-/]\d", cand, re.I) \
            and not _BRAND_DOMAIN.match(cand):
        return False
    # address pieces ("... Apt. 384", "Springfield, MD 2... US") and a cut-off title ("COMMERCIAL INV")
    if re.search(r"\b(?:apt|suite|unit|ste)\.?\s*\d|,\s*[A-Z]{2}\b[^,]*\bUS$|\bINV\b", cand):
        return False
    if re.search(r"[^\w\s&.,'’()\-À-ÿ]", cand):
        return False
    core = _COMPANY_END.sub("", cand).strip(" ,.")
    words = [w for w in re.findall(r"[A-Za-zÀ-ÿ]+", core) if w.lower() not in _NAME_JOINERS]
    return any(len(w) >= 3 and w[0].isupper() for w in words) and sum(w[0].isupper() for w in words) * 2 >= len(words)


def _supplier_raw(lines: list[str]) -> str | None:
    # 1. An explicitly labelled supplier ("Seller: X", "Vendedor: X") wins, label removed.
    for index, line in enumerate(lines[:15]):
        labelled = _SUPPLIER_LABEL.match(line)
        if labelled and re.match(r"\s*sold\s+by", line, re.I) and index and re.match(r"\s*\d+\s+of\s*:", lines[index - 1]):
            continue    # online order: "2 of: Mouse" / "Sold by: X" names one item's seller, not the shop
        if labelled:
            value = _segments(labelled.group(1))[0] if _segments(labelled.group(1)) else ""
            # Two-column layouts OCR as "Seller: Client:"; the value is a label, not a name.
            if value and not _PARTY_LABEL.match(value) and not re.fullmatch(r"[\w .]{1,20}:", value):
                return value[:160]
            return None

    # 2. The buyer's block ("Bill To:", "Ship To:", "Customer:" ... and the lines under it)
    #    is never the supplier: remember its names and skip its column.
    buyer_names: set[str] = set()
    buyer_rows: dict[int, int] = {}          # line index -> how many leading segments belong to the buyer
    for i, line in enumerate(lines[:30]):
        segs = _segments(line)
        for j, seg in enumerate(segs):
            m = _PARTY_LABEL.match(seg)
            if not m:
                continue
            rest = re.sub(r"^[\s:;.\-]+", "", seg[m.end():]).strip()
            if rest:
                buyer_names.add(rest.lower())
            buyer_rows[i] = max(buyer_rows.get(i, 0), j + 1)
            # the next lines of the same block (until a line that is clearly something else)
            after_city = False
            for k in range(i + 1, min(i + 5, len(lines))):
                nxt = _segments(lines[k])
                if not nxt or _DOC_TITLE.search(nxt[0]) or _SUPPLIER_LABEL.match(nxt[0]):
                    break
                if after_city and not (_ID_LINE.search(nxt[0]) or _CONTACT.search(nxt[0])):
                    break                      # an address block ends with its city/postcode line
                after_city = after_city or bool(_POSTCODE_CITY.match(nxt[0]))
                name_line = not rest and k == i + 1 and not _looks_like_address_or_contact(nxt[0])
                if name_line:
                    buyer_names.add(nxt[0].lower())
                elif not _looks_like_address_or_contact(nxt[0]) and (
                        not re.fullmatch(r"[A-Za-zÀ-ÿ'.-]+(?: [A-Za-zÀ-ÿ'.-]+)?", nxt[0]) or _COMPANY_END.search(nxt[0])):
                    break                      # not the buyer's address (or city) any more
                buyer_rows[k] = max(buyer_rows.get(k, 0), 1)
                if _ID_LINE.search(nxt[0]):
                    break

    # 3. Score every remaining segment near the top: the letterhead company name wins.
    # OCR often puts a space beside the "@" ("office @clearwater.example").
    domains = {re.sub(r"[^a-z0-9]", "", d.lower()) for d in re.findall(r"[\w.+-]+ ?@ ?([\w-]+)\.", "\n".join(lines[:30]))}
    best: tuple[float, str] | None = None
    first_seen = False
    for i, line in enumerate(lines[:25]):
        segs = _segments(line)
        for j, seg in enumerate(segs):
            if j < buyer_rows.get(i, 0):
                continue
            cand = _DOC_TITLE.sub(" ", seg)
            cand = re.sub(r"\s+", " ", cand).strip(" -|:,.#")
            if len(cand) < 3 or cand.lower() in buyer_names:
                continue
            # A field label left over after removing the document title ("Invoice number INV/72-06/714"
            # -> "number INV/72-06/714") or anything carrying an invoice-number-like code is not a name.
            if re.match(r"^(?:number|no\b|nr\b|n[o°º]\b|#|num\b|ref|reference|date|dated)", cand, re.I) or \
                    re.search(r"\b[A-Z]{2,5}[-/]?\d[\w/-]{3,}\b", cand) and not _COMPANY_END.search(cand):
                continue
            if (_PARTY_LABEL.match(cand) or _NOT_A_NAME.search(cand) or _looks_like_address_or_contact(cand)
                    or not re.search(r"[A-Za-zÀ-ÿ]{2}", cand) or len(cand.split()) > 9):
                continue
            alpha = [w for w in cand.split() if re.match(r"[A-Za-zÀ-ÿ]", w)
                     and w.lower() not in ("and", "of", "de", "the", "du", "des", "la", "le", "y", "et", "und", "for")]
            if alpha and sum(w[0].islower() for w in alpha) * 2 > len(alpha):
                continue                       # a sentence, not a name
            score = 0.0
            if not first_seen:
                score += 2.5                   # the first name-like line outside the buyer block: letterhead position
                first_seen = True
            if _COMPANY_END.search(cand):
                score += 6
            words = cand.split()
            if len(words) >= 2:
                score += 1
            squashed = re.sub(r"[^a-z0-9]", "", cand.lower())
            if any(len(d) >= 4 and (d[:6] in squashed or squashed[:6] in d) for d in domains):
                score += 4
            nxt = _segments(lines[i + 1]) if i + 1 < len(lines) else []
            if any(_ADDRESS_LINE.match(n) or re.match(r"^\d+\s+\w", n) for n in nxt[:2]):
                score += 2                     # a street address right under it: a letterhead
            if seg != cand:
                score += 1                     # shares its line with the document title
            strong = bool(_COMPANY_END.search(cand)) or score >= 6
            if not strong and not _looks_like_a_name(cand):
                continue                       # only position speaks for it, and it doesn't read as a name
            if strong and not _plausible_text(cand):
                continue                       # a company ending can't rescue noise ("¿AS", "sft oc ES AG")
            score -= 0.15 * i
            if cand.isupper() and len(words) == 1 and len(cand) <= 4:
                score -= 3                     # logo initials such as "NW"
            if best is None or score > best[0]:
                best = (score, cand)
    if best and best[0] >= 2.5:
        return best[1][:160]
    return None


def _currency_on_line(line: str) -> str | None:
    """Currency printed on one line: a code, a local symbol (N$, R, K ...), € or £."""
    m = re.search(r"(?<![A-Za-z])(" + "|".join(sorted(_CURRENCY_CODES)) + r")(?![A-Za-z])", line)
    if m:
        return m.group(1)
    for pattern, code in _LOCAL_SYMBOLS:
        if pattern.search(line):
            return code
    if "€" in line:
        return "EUR"
    if "£" in line:
        return "GBP"
    return None


_FX_RATE = re.compile(r"\b1\s*([A-Z]{3})\s*=\s*([A-Z]{0,3}\s*)?(\d+(?:[.,]\d+)?)\s*([A-Z]{3})?\b")


def _convert_foreign_subtotal(text: str, subtotal: str | None, tax: str | None, total: str | None,
                              currency: str | None) -> tuple[str, str] | None:
    """Dual-currency invoice (QA package Q07): the subtotal line is in one currency and the total
    payable in another, with the exchange rate printed. If subtotal (+ tax) x rate equals the total
    to within 0.5%, report the subtotal in the total's currency. Otherwise do nothing (the
    arithmetic check then flags it, as before)."""
    if subtotal is None or total is None or currency is None:
        return None
    sub_line = next((ln for ln in text.splitlines()
                     if re.search(r"sub[\s_\-]*total", ln, re.I)
                     and subtotal in [_normalise_amount(a) for a in _amounts_in_line(ln)]), None)
    sub_cur = _currency_on_line(sub_line) if sub_line else None
    if not sub_cur or sub_cur == currency:
        return None
    for m in _FX_RATE.finditer(text):
        base, rate_txt, quote = m.group(1), m.group(3), (m.group(4) or (m.group(2) or "").strip() or None)
        try:
            rate = Decimal(rate_txt.replace(",", "."))
        except InvalidOperation:
            continue
        if rate <= 0:
            continue
        if base == sub_cur and quote == currency:
            factor = rate
        elif base == currency and quote == sub_cur:
            factor = 1 / rate
        else:
            continue
        converted = (Decimal(subtotal) * factor).quantize(Decimal("0.01"))
        converted_total = converted + Decimal(tax or "0") * factor
        if abs(converted_total - Decimal(total)) <= abs(Decimal(total)) * Decimal("0.005"):
            return (str(converted), f"The subtotal was printed in {sub_cur} ({subtotal}); it was converted to {currency} "
                    f"{converted} at the exchange rate printed on the invoice (1 {base} = {rate_txt} {quote}) so it "
                    f"matches the total. Check it.")
    return None


_DECIMAL_FIELD_LABELS = {
    # Not a count or part-total: "TOTAL NUMBER OF ITEMS SOLD = 7", "Total Savings", "Total Bottle Deposit".
    "total": re.compile(r"^\s*(?:grand\s+)?total\b(?!\s+(?:tax|vat|gst|iva|in\s+words|number|no\.?\s+of|items?|"
                        r"qty|quantity|units?|savings?|coupons?|discounts?|(?:bottle\s+|can\s+)?deposits?|crv|points))", re.I),
    "subtotal": re.compile(r"^\s*sub[\s_\-]*total\b", re.I),
    "tax": re.compile(r"^\s*(?:sales\s+)?(?:tax|vat|gst)(?![A-Za-z])(?!\.?\s*(?:-?\s*id|no\b|number|reg|invoice))", re.I),
    "discount": re.compile(r"^\s*(?:less\s+)?discount\b", re.I),
}


def _no_decimal_amount_fields(segment_text: str) -> list[str]:
    """Money fields printed as whole numbers ('148', '17200 $') on a document whose other amounts
    carry decimals: the decimal point may have been lost by OCR."""
    lines = segment_text.splitlines()
    with_decimals = sum(1 for l in lines for t in _amounts_in_line(l) if re.search(r"[.,]\d{2}\b", t))
    if with_decimals < 1:
        return []
    out = []
    for name, label in _DECIMAL_FIELD_LABELS.items():
        for line in lines:
            m = label.match(line)
            if not m:
                continue
            rest = re.sub(r"\([^)]*%?\)", " ", line[m.end():])
            toks = [t for t in _amounts_in_line(rest) if any(ch.isdigit() for ch in t)]
            if toks and not re.search(r"[.,]\d{1,2}\b", toks[-1]):
                out.append(name)
            break
    return out


_US_STATES = ("AL|AK|AZ|AR|CA|CO|CT|DE|DC|FL|GA|HI|ID|IL|IN|IA|KS|KY|LA|ME|MD|MA|MI|MN|MS|MO|MT|NE|NV|NH|NJ|"
              "NM|NY|NC|ND|OH|OK|OR|PA|RI|SC|SD|TN|TX|UT|VT|VA|WA|WV|WI|WY")

def _stray_symbol(symbol: str, amount_context: str, text: str) -> bool:
    """A lone euro or pound sign that OCR made out of something else (Recheck 20): on a receipt
    full of '$' amounts, "Tax £2.35" is a misread '$'; in a product name ("GV 101N 50€") or a
    code line it is no money sign at all. Such a sign does not decide the currency."""
    sym = re.escape(symbol)
    money = len(re.findall(sym + r"\s?\d[\d,.']*[.,]\d|\d[.,]\d{2}\s?" + sym, amount_context))
    dollars = len(re.findall(r"\$\s?\d[\d,]*\.\d{2}", amount_context))
    lines = sum(1 for line in text.splitlines() if symbol in line)
    if money == 0:
        return lines <= 1
    return money == 1 and lines <= 1 and dollars >= 3

_US_ADDRESS = re.compile(r"\b(?:" + _US_STATES + r")\s+\d{5}(?:-\d{4})?\b|\bUnited States\b|\bU\.?S\.?A\.?\b")
# Payment programs that exist only in the US (food stamps): a receipt that shows them is in US dollars.
_US_ONLY_PAYMENT = re.compile(r"\b(?:EBT|SNAP|WIC)\b")
# Another dollar country on the page (e.g. a Canadian supplier billing a US customer): '$' stays flagged.
_OTHER_DOLLAR_COUNTRY = re.compile(r"\b[A-Z]\d[A-Z]\s?\d[A-Z]\d\b|\b(?:Canada|Australia|New Zealand|Singapore|Hong Kong|"
                                   r"Mexico|Jamaica|Bahamas|Barbados|Trinidad|Belize|Guyana|Taiwan)\b", re.I)
_STATEMENT_TITLE = re.compile(r"^(?:customer\s+)?(?:statement(?:\s+of\s+account)?|account\s+statement)$", re.I)
_INVOICE_TITLE = re.compile(r"^(?:tax\s+)?invoice$|^credit\s+(?:note|memo)$", re.I)


def _is_statement(column_text: str) -> bool:
    """A document titled STATEMENT (a heading on its own, or a column of its own) and not INVOICE."""
    segments = [seg.strip() for line in column_text.splitlines() for seg in re.split(r"\s{3,}", line) if seg.strip()]
    # An invoice title is a heading in capitals ("TAX INVOICE"); a statement's table rows start with "Invoice".
    return (any(_STATEMENT_TITLE.match(seg) for seg in segments)
            and not any(_INVOICE_TITLE.match(seg) and seg.isupper() for seg in segments))


_TAX_LINE = re.compile(r"(?<![a-z])" + TAX_LABELS + r"(?![a-z])", re.I)
_RATE = re.compile(r"(?<![\d.,])(\d{1,2}(?:[.,]\d{1,3})?)\s*%")
_NOT_A_RATE_CHECK = re.compile(r"withholding|\bwht\b|retenci|retained|exempt|included|incl\.?|inclusive", re.I)


_PART_TAXED = re.compile(r"%\s*on\b|\bon\s+(?:fees|services|taxable)|\btaxable\b", re.I)


def _stated_tax_rates(segment_text: str) -> list[Decimal]:
    """Rates printed on tax lines ("VAT 15%", "Sales Tax (8.25%)"). Empty when the check must not
    judge: withholding/exempt/'VAT included' lines, tax on part of the invoice only ("VAT 15% on
    fees", a taxable amount), or other rates elsewhere (per-line VAT columns such as 0% lines)."""
    rates, other = [], set()
    for line in segment_text.splitlines():
        found = [Decimal(m.group(1).replace(",", ".")) for m in _RATE.finditer(line)]
        if not _TAX_LINE.search(line):
            other.update(found)
            continue
        if _NOT_A_RATE_CHECK.search(line) or (found and _PART_TAXED.search(line)):
            return []
        rates.extend(found)
    if rates and other - set(rates):
        return []   # another rate appears on the invoice (line-level VAT, a discount %): not judged
    return rates


def _tax_rate_mismatch(segment_text: str, subtotal: str | None, tax: str | None, total: str | None,
                       discount: str | None, shipping: str | None) -> str | None:
    """QA package Q18 (rule written from invoice logic, not fitted to the file): the tax amount must
    match the rate printed next to it. Any plausible taxable base counts (subtotal, less discount,
    plus shipping, or a tax-inclusive total); rounding up to 1% (min 0.05) is allowed."""
    if subtotal is None or tax is None:
        return None
    rates = sorted(set(_stated_tax_rates(segment_text)))
    if len(rates) != 1:
        return None   # no rate, or several different rates: not judged
    rate = rates[0]
    if rate > 30:
        return None
    try:
        sub, tx = abs(Decimal(subtotal)), Decimal(tax)   # credit notes carry negative amounts
        disc, ship = Decimal(discount or "0"), Decimal(shipping or "0")
        tot = abs(Decimal(total)) if total else None
    except InvalidOperation:
        return None
    bases = {sub, sub - abs(disc), sub + ship, sub - abs(disc) + ship}
    # Receipts mark untaxed items with "N" after the price ("85-GOURMET FOOD 026546399 $3.99 N"):
    # the tax is then on the other items only (Marshalls photo, 2026-12-22: 10.25% of 21.96 = 2.25).
    untaxed = [Decimal(m.group(1).replace(",", ".")) for m in
               re.finditer(r"(\d{1,5}[.,]\d{2})\s*N\s*$", segment_text, re.M)]
    if untaxed and sum(untaxed) < sub:
        bases.add(sub - sum(untaxed))
    expected = [b * rate / 100 for b in bases if b > 0]
    if tot is not None and tot > 0:
        expected.append(tot - tot / (1 + rate / 100))   # prices that already include the tax
    tolerance = max(Decimal("0.05"), abs(tx) * Decimal("0.01"))
    if rate == 0:
        return None if abs(tx) <= Decimal("0.05") else (
            f"The tax line says 0% but shows {tax}; check the tax rate and amount on the invoice.")
    if any(abs(abs(tx) - e) <= tolerance for e in expected):
        return None
    if expected and abs(tx) < max(expected) and re.search(r"\d[.,]\d{2}\s+[A-Z]{1,2}\s*$", segment_text, re.M):
        # Items marked with a tax code after the price ("$12.49 T", "$1.58 F"): only some are taxed,
        # so a tax below the full rate on the subtotal is normal (owner request 2026-12-24). Above it is not.
        return None
    rate_txt = format(rate.normalize(), "f")
    return (f"The tax ({tax}) does not match the {rate_txt}% rate printed on the invoice: {rate_txt}% of the "
            f"subtotal ({subtotal}) would be about {(sub * rate / 100).quantize(Decimal('0.01'))}. "
            "Check the tax rate and amount.")


def _worded_code(text: str) -> "re.Match[str] | None":
    """A currency code printed away from any amount ("Prices in USD", "All amounts in CAD"). Only
    from a line that reads as words: OCR noise from a barcode or QR code ("HULU ULE DOP AAN") can
    spell a code by chance (Marshalls photo, 2026-12-22)."""
    code_re = re.compile(r"\b(" + "|".join(sorted(_CURRENCY_CODES)) + r")\b")
    for line in text.splitlines():
        m = code_re.search(line)
        if not m:
            continue
        rest = code_re.sub(" ", line).strip(" :.-")
        if (not rest or re.search(r"[a-z]{3,}", rest)
                or re.search(r"\b(?:currency|prices?|amounts?|in|dollars?|total)\b", rest, re.I)):
            return m
    return None


def _tidy_punctuation(name: str | None) -> str | None:
    """Some PDFs put a space before a comma ("Co. , Ltd."); remove it."""
    if not name:
        return name
    return re.sub(r"\s+([,;])", r"\1", name)


def extract_invoice_fields(raw_text: str) -> dict[str, Any]:
    text = _clean_text(raw_text)
    lines = [line.strip() for line in text.splitlines() if line.strip()]
    column_text = _clean_keep_columns(raw_text)
    column_lines = [line.strip() for line in column_text.splitlines() if line.strip()]

    # "No" must be a whole word: "INVOICE Northwind" is not "Invoice No: rthwind".
    _no = r"(?:number|nr\b|no\b|n[o°º]\b|#|num(?:ber)?\b)"
    # The number must contain a digit: "Invoice #" over a "Riverbend Repair Shop" line is not number "Riverbend".
    _value = r"[\s.:;?#\-]*((?=[A-Z0-9./_-]*\d)[A-Z0-9][A-Z0-9./_-]{1,})"
    is_credit = bool(re.search(r"\b(?:credit\s+(?:note|memo)|nota\s+de\s+cr[eé]dito|gutschrift|avoir)\b|\bNdC\b", text, re.I))
    credit_number = _first_match([
        r"\b(?:credit\s*(?:note|memo)\s*" + _no + r"|nota\s+de\s+cr[eé]dito\s*" + _no + r"?|ndc\s*" + _no +
        r"|cn\s*" + _no + r"|document\s*" + _no + r")" + _value,
    ], text) if is_credit else None
    invoice_number = credit_number or _first_match([
        r"\b(?:(?:tax\s+)?invoice\s*" + _no + r"|inv\s*" + _no + r"|factura\s*(?:" + _no + r"|n[uú]mero)|"
        r"n[uú]mero\s+de\s+factura|rechnungs(?:nummer|nr\.?)|facture\s*" + _no + r"|document\s*" + _no + r")" + _value,
    ], text) or _first_match([
        # Online orders print no invoice number: "Final Details for Order #112-3456789-0123456".
        r"\border\s*(?:#|number|no\.?)\s*:?\s*((?=[A-Z0-9-]*\d)[A-Z0-9][A-Z0-9-]{5,})",
    ], text)
    if invoice_number is None:
        invoice_number = _number_below_label(column_text)
    invoice_date, date_label_found, date_inferred = _invoice_date(column_text)
    supplier = _supplier(column_lines)
    payee = _payee(text)
    if payee:
        supplier = _fix_legal_suffix(payee)

    # Layout text puts columns side by side ("Total in words ...   SUB_TOTAL : 725.30 EUR"); a label
    # in a right-hand column is not at the start of its line. Each column on its own line:
    segment_text = "\n".join(seg.strip() for line in column_text.splitlines()
                              for seg in re.split(r"\s{3,}", line) if seg.strip())

    def _amount(labels: str) -> str | None:
        return _label_amount(text, labels) or _label_amount(segment_text, labels)

    subtotal = _amount(r"(?:sub[\s_\-]*total|sous[\s_\-]*total|zwischensumme|net\s+(?:amount|total)|"
                       # US shops and online orders: "MERCHANDISE SUBTOTAL", "Merchandise Total", "Item(s) Subtotal"
                       r"merchandise\s+(?:sub[\s_\-]*)?total|items?\s*(?:\(s\))?\s+sub[\s_\-]*total)")
    # Prefer a plain tax line; fall back to "Total Tax"/"Total VAT" only when no
    # plain line exists. (The total label never matches "Total Tax".)
    tax = _amount(TAX_LABELS) or _amount(r"(?:total\s+(?:tax|vat|gst|iva|tva|mwst|ust|btw)|(?:tax|vat|gst)\s+total)") \
        or _amount(r"estimated\s+(?:sales\s+)?tax(?:\s+to\s+be\s+collected)?") \
        or _amount(r"(?:state|county|city|local|municipal)\s+(?:sales\s+)?tax")      # "State Sales Tax 4%  $9.57"
    discount = _amount(r"(?:less\s+discount|discount|descuento|rebate)")
    shipping = _label_amount(
        text, r"(?:shipping(?:\s+(?:and|&)\s+handling)?|freight|delivery(?:\s+charge)?|handling|env[ií]o|flete)"
    )
    # Insurance is part of the invoice sum (e.g. CIF-style commercial invoices): it is returned
    # as its own field and included in the arithmetic check.
    insurance = _label_amount(text, r"(?:insurance|seguro)")
    # Fees outside the subtotal (bag fee, service fee, delivery fee, surcharge): used only when adding
    # one makes the receipt add up exactly (owner request 2026-12-24: a 10-cent bag fee left a
    # correct receipt flagged everywhere).
    fee_amount = _label_amount(text, r"(?:bag\s+(?:fee|charge)|carry\s*-?\s*out\s+bag(?:\s+(?:fee|charge))?|"
                                     r"service\s+(?:fee|charge)|delivery\s+fee|convenience\s+fee|processing\s+fee|"
                                     r"(?:fuel\s+|credit\s+card\s+)?surcharge|small\s+order\s+fee|regulatory\s+fee)")
    fees = None
    # The amount actually payable wins over other "Total ..." lines (e.g. a "TOTAL USD" line
    # on a dual-currency invoice); then a plain total; balance due last.
    total = _label_amount(
        text,
        r"(?:total\s+(?:invoice\s+)?amount\s+payable|(?:total\s+)?amount\s+payable|total\s+payable|"
        r"grand\s+total|invoice\s+total|total\s+(?:amount\s+)?due|amount\s+due|total\s+a\s+pagar|importe\s+total|"
        r"total\s+(?:credit|refund)|gesamtbetrag|rechnungsbetrag|total\s+ttc|net\s+[àa]\s+payer)",
    ) or _label_amount(text, r"(?:total)") or _label_amount(segment_text, r"(?:total)") \
        or _label_amount(text, r"(?:balance\s+due|balance\s+to\s+pay|total\s+purchase)")   # till receipts
    # Summary tables often print net, tax and gross on one "Total" line
    # ("Total $ 889,20 $ 88,92 $ 978,12"). Only when the last three amounts add up
    # (net + tax = gross) is that line read as subtotal, tax and total.
    breakdown = _total_line_breakdown(text)
    if breakdown:
        net, vat, gross = breakdown
        if total in (None, net):
            total = gross
            subtotal = subtotal or net
            tax = tax or vat

    loose_fields: set[str] = set()
    spaced_fields = _spaced_amount_fields(text)
    if subtotal is None:
        subtotal = _loose_amount(text, _LOOSE_SUBTOTAL)
        if subtotal is not None:
            loose_fields.add("subtotal")
    if total is None:
        total = _loose_amount(text, _LOOSE_TOTAL, skip=_NOT_A_MONEY_TOTAL, largest=True)
        if total is not None:
            loose_fields.add("total")

    # Till and fuel receipts (owner request 2026-12-02): shop from the header or logo, the
    # "INVOICE#" under the card lines, dates glued to ticket numbers, the total the receipt agrees on.
    from app.receipts import receipt_fix
    receipt = receipt_fix(text, lines, supplier=supplier, invoice_number=invoice_number, invoice_date=invoice_date,
                          subtotal=subtotal, tax=tax, total=total)
    if receipt:
        supplier, invoice_number, invoice_date = receipt.supplier, receipt.invoice_number, receipt.invoice_date
        subtotal, total, tax = receipt.subtotal, receipt.total, receipt.tax
        if receipt.discount and not discount:
            discount = receipt.discount
        if "total" in receipt.review:
            loose_fields.discard("total")
    tip = receipt.tip if receipt else None

    currency = None
    currency_inferred = False
    # Prefer an explicit code/symbol attached to a monetary amount over
    # incidental prose such as "Prices in USD" on a BZ$ invoice.
    amount_lines = [line for line in lines if _amounts_in_line(line)]
    amount_context = "\n".join(amount_lines)
    labelled_currency = re.search(
        r"^\s*(?:currency|moneda|devise|w[aä]hrung)\s*[:;?#\-.]?\s*(" + "|".join(sorted(_CURRENCY_CODES)) + r")\b",
        text, re.I | re.M)
    if labelled_currency:
        # A printed "Currency: CAD" line beats symbols, which OCR can invent ("1L" -> "1£").
        currency = labelled_currency.group(1).upper()
    elif re.search(r"\bBZ\$", amount_context, re.I):
        currency = "BZD"
    else:
        # A code glued to digits without cents is a product code ("COP120 Copy paper"), not money.
        attached = re.search(
            r"(?<![A-Za-z0-9])(" + "|".join(sorted(_CURRENCY_CODES)) + r")(?:\s+[(+-]?\d|\s*(?=[(+-]?\d[\d,. ']*[.,]\d{2}(?!\d)))",
            amount_context)
        local = next((code for pattern, code in _LOCAL_SYMBOLS if pattern.search(amount_context)), None)
        if attached:
            currency = attached.group(1).upper()
        elif local:
            currency = local
        elif "€" in amount_context and not _stray_symbol("€", amount_context, text):
            currency = "EUR"
        elif "£" in amount_context and not _stray_symbol("£", amount_context, text):
            currency = "GBP"
        else:
            # Codes are printed in capitals: case-sensitive, so "Copperline" or "cop" is never COP.
            currency_match = _worded_code(text)
            if currency_match:
                currency = currency_match.group(1).upper()
            elif "$" in amount_context:
                # A bare "$" does not prove which dollar. RAMVORA serves the US market, so
                # it is read as USD by default (DOLLAR_SIGN_CURRENCY, "" to disable) and the
                # field is always flagged for confirmation: an inference, never a silent guess.
                dollar_default = os.getenv("DOLLAR_SIGN_CURRENCY", "USD").strip().upper()
                if re.search(r"\+264|\.na\b|\bNamibia\b|\bWindhoek\b", text):
                    dollar_default = "NAD"      # a '$' on a Namibian invoice is the Namibian dollar
                if dollar_default:
                    currency = dollar_default
                    # Owner's decision (2026-12-23): a plain '$' counts as US dollars, without a
                    # review flag. It stays flagged only when the page shows another dollar
                    # country (a Canadian postcode, "Australia", ...) or another default is set.
                    currency_inferred = not (dollar_default == "USD" and not _OTHER_DOLLAR_COUNTRY.search(text))

    # The currency of the amount actually used as the total wins (dual-currency invoices:
    # "TOTAL USD US$ 179.62" ... "TOTAL INVOICE AMOUNT PAYABLE ZAR R 3 314,20").
    multi_currency = False
    if total is not None:
        seen = {c for c in re.findall(r"\b(" + "|".join(sorted(_CURRENCY_CODES)) + r")\b", amount_context)}
        seen |= {m.group(1) for m in [_worded_code(text)] if m}
        seen |= {code for pattern, code in _LOCAL_SYMBOLS if pattern.search(text)}
        seen |= {"EUR"} if "€" in text and not _stray_symbol("€", amount_context, text) else set()
        seen |= {"GBP"} if "£" in text and not _stray_symbol("£", amount_context, text) else set()
        multi_currency = len(seen) > 1
        for line in text.splitlines():
            if not re.search(r"\b(?:total|amount\s+(?:due|payable)|balance\s+due|payable)\b", line, re.I):
                continue
            if total not in [_normalise_amount(a) for a in _amounts_in_line(line)]:
                continue
            on_line = _currency_on_line(line)
            if on_line and on_line != currency:
                currency, currency_inferred = on_line, False
            break
    if not currency and total is not None and (_US_ADDRESS.search(text) or _US_ONLY_PAYMENT.search(text)) \
            and not _OTHER_DOLLAR_COUNTRY.search(text) \
            and os.getenv("DOLLAR_SIGN_CURRENCY", "USD").strip().upper() == "USD":
        # No currency printed at all (many receipts print bare numbers) and a US address: US dollars
        # (owner's decision 2026-12-23, alongside a plain '$' counting as USD).
        currency = "USD"
    converted = _convert_foreign_subtotal(text, subtotal, tax, total, currency) if multi_currency else None
    fx_note = None
    if converted:
        subtotal, fx_note = converted

    fields = {
        "supplier_name": _tidy_punctuation(supplier),
        "invoice_number": invoice_number,
        "invoice_date": invoice_date,
        "currency": currency,
        "subtotal": subtotal,
        "tax": tax,
        "discount": discount,
        "shipping": shipping,
        "insurance": insurance,
        "total": total,
    }
    if tip is not None:
        fields["tip"] = tip     # only on receipts with a tip, so other results keep their exact shape
    if currency in THREE_DECIMAL_CURRENCIES:
        # In dinar currencies "12.345" is twelve dinars 345 fils, not twelve thousand.
        for name in _amount_shape_fields(text)[1]:
            value = fields.get(name)
            if value is not None and len(value.rsplit(".", 1)[-1]) == 2:
                fields[name] = str((Decimal(value) / 1000).quantize(Decimal("0.001")))
        subtotal, tax, total = fields["subtotal"], fields["tax"], fields["total"]
    warnings: list[str] = []
    if fx_note:
        warnings.append(fx_note)
    if receipt:
        warnings.extend(receipt.notes)
    if not supplier:
        warnings.append("Supplier name was not confidently identified.")
    if not invoice_number:
        warnings.append("Invoice number was not confidently identified.")
    if not invoice_date:
        warnings.append("Invoice date was not confidently identified or was ambiguous; verify the original.")
    elif date_inferred:
        warnings.append(f"Invoice date {invoice_date} was read from an ambiguous numeric date (day and month "
                        "could be swapped) using clues on the document; confirm it on the invoice.")
    if not currency:
        warnings.append("Currency was not explicitly identified; verify it on the invoice.")
    elif currency_inferred:
        warnings.append(f"Currency {currency} was inferred from a '$' sign (no currency code printed); confirm it.")
    if not total:
        warnings.append("Invoice total was not confidently identified.")
    if re.search(r"\b(?:due\s+date|fecha\s+de\s+vencimiento)\b", text, re.I) and not date_label_found:
        warnings.append("Only a due date may be present; it was not used as the invoice date.")

    review_fields = {name for name in ("supplier_name", "invoice_number", "invoice_date", "currency", "total")
                     if fields[name] is None}
    if currency_inferred:
        review_fields.add("currency")
    if receipt:
        review_fields |= receipt.review
    if multi_currency:
        review_fields.add("currency")
        warnings.append(f"More than one currency appears on this document; {currency} was taken from the total. Confirm it.")
    if date_inferred:
        review_fields.add("invoice_date")
    if invoice_number and re.search(r"^[A-Za-z]{1,2}[01][-/._]|[A-Za-z][01][A-Za-z]|^[A-Za-z]{0,2}[IO]\d", invoice_number):
        # Letters next to 1/0 (or I/O next to digits) are the classic OCR confusions:
        # "CI-2025" vs "C1-2025". Never guessed; highlighted for the reviewer.
        review_fields.add("invoice_number")
        warnings.append(f"Invoice number {invoice_number} mixes letters with 1/0 or I/O, which OCR can "
                        "confuse; confirm each character.")
    cut_fields, ambiguous_fields = _amount_shape_fields(text)
    cut = [name for name in sorted(cut_fields) if fields.get(name) is not None]
    if cut:
        review_fields |= set(cut)
        warnings.append("An amount may be cut off (" + ", ".join(cut) + "): it contains a character that isn't "
                        "part of a normal number, so only part of it may have been read. Check it against the invoice.")
    ambiguous = [name for name in sorted(ambiguous_fields) if fields.get(name) is not None]
    if ambiguous and currency not in THREE_DECIMAL_CURRENCIES:
        warnings.append("Check the decimal or thousands separator (" + ", ".join(ambiguous) + "): a value like "
                        "'1.250' was read as one thousand two hundred fifty.")
    spaced = [name for name in spaced_fields if fields.get(name) is not None]
    if spaced:
        review_fields |= set(spaced)
        warnings.append("An amount had spaces inside it (" + ", ".join(sorted(spaced))
                        + "), for example '100 200'; it may be two numbers. Check it against the invoice.")
    if loose_fields:
        review_fields |= loose_fields
        warnings.append("Read from an unclear label (" + ", ".join(sorted(loose_fields))
                        + "), typical of photographed receipts; confirm against the original.")
    if subtotal is not None and total is not None and fee_amount is not None:
        without = (Decimal(subtotal) - abs(Decimal(discount or "0")) + Decimal(shipping or "0") + Decimal(insurance or "0")
                   + Decimal(tip or "0") + Decimal(tax or "0"))
        if abs(without - Decimal(total)) > Decimal("0.01") and abs(without + Decimal(fee_amount) - Decimal(total)) <= Decimal("0.01"):
            fees = fee_amount
            fields["fees"] = fees
    if subtotal is not None and total is not None:
        # Run the check even when no tax line was found (common on commercial
        # invoices: FOB + freight + insurance). A missing tax counts as zero, so an
        # unexplained difference is flagged for review rather than silently skipped.
        # Discounts are subtracted whether printed as "-100.00" or "100.00".
        def parts(sub, disc, tx):
            return (Decimal(sub) - abs(Decimal(disc or "0")) + Decimal(shipping or "0")
                    + Decimal(insurance or "0") + Decimal(tip or "0") + Decimal(fees or "0") + Decimal(tx or "0"))
        expected = parts(subtotal, discount, tax)
        if abs(expected - Decimal(total)) > Decimal("0.02"):
            # A misplaced or lost decimal point ("264,255.00" for 264.25, "148" for 14.80) gives a
            # value with the same digits as the amount that would make the invoice add up. Then the
            # consistent reading is used - and still flagged - instead of a total that is 10x-1000x off.
            def same_digits(a, b) -> bool:
                da = re.sub(r"\D", "", str(a)).strip("0")
                db = re.sub(r"\D", "", str(b)).strip("0")
                if not da or not db or Decimal(b) == 0 or Decimal(a) == Decimal(b):
                    return False
                ratio = abs(Decimal(a) / Decimal(b))
                # only an order-of-magnitude slip (10x, 100x, 1000x ...), never a near miss like 1150 vs 1100
                return (ratio >= Decimal("9.5") or ratio <= Decimal("0.105")) and (
                    da == db or da.startswith(db) or db.startswith(da))
            fixed = None
            if same_digits(total, expected) and expected > 0:
                fixed = ("total", total, str(expected.quantize(Decimal("0.01"))))
            elif expected > 0 and Decimal(total) / expected >= Decimal("9.5"):
                # "TOTAL : 264.25 $" OCR'd as "264.255" (the $ read as a 5) -> 264255.00. A decimal
                # reading within 2% of what the other amounts imply is used instead (flagged).
                for k in (1, 2, 3):
                    candidate = (Decimal(total) / (10 ** k)).quantize(Decimal("0.01"), rounding="ROUND_DOWN")
                    if abs(candidate - expected) <= expected * Decimal("0.02"):
                        fixed = ("total", total, str(candidate))
                        break
            elif discount is not None:
                implied = (Decimal(subtotal) + Decimal(shipping or "0") + Decimal(insurance or "0") + Decimal(tip or "0")
                           + Decimal(fees or "0")
                           + Decimal(tax or "0") - Decimal(total))
                if implied > 0 and same_digits(abs(Decimal(discount)), implied):
                    fixed = ("discount", discount, str(implied.quantize(Decimal("0.01"))))
            elif tax is not None:
                implied = Decimal(total) - parts(subtotal, discount, "0")
                if implied > 0 and same_digits(tax, implied):
                    fixed = ("tax", tax, str(implied.quantize(Decimal("0.01"))))
            if fixed:
                name, was, now = fixed
                fields[name] = now
                if name == "total":
                    total = now
                elif name == "discount":
                    discount = now
                else:
                    tax = now
                warnings.append(f"The {name} was read as {was}, which looks like a misread decimal point; {now} was used "
                                f"because it makes the invoice add up. Check it against the original.")
                review_fields.add(name)
                expected = parts(subtotal, discount, tax)
        if abs(expected - Decimal(total)) > Decimal("0.02"):
            warnings.append(
                "Subtotal plus tax (less discount, plus shipping and insurance) does not equal the extracted total; "
                "check discounts, shipping, fees, rounding, and the original invoice."
            )
            review_fields.update({"subtotal", "tax", "total"})

    rate_problem = _tax_rate_mismatch(segment_text, subtotal, tax, total, discount, shipping)
    if rate_problem:
        review_fields.add("tax")
        warnings.append(rate_problem)

    no_decimals = [name for name in _no_decimal_amount_fields(segment_text) if fields.get(name) is not None]
    if no_decimals:
        review_fields.update(no_decimals)
        warnings.append("An amount was printed without a decimal point while the other amounts have one ("
                        + ", ".join(no_decimals) + "); the decimal point may have been lost in reading. Check it.")

    if receipt and not invoice_number and total is not None and "total" not in review_fields:
        # Shop receipts rarely print an invoice number: a missing one on a receipt that adds up is
        # expected, not a reason to check it (owner request 2026-12-23).
        review_fields.discard("invoice_number")
        warnings[:] = [w for w in warnings if w != "Invoice number was not confidently identified."]

    document_type = "invoice"
    if _is_statement(column_text):
        # A statement of account lists invoices and a balance; it is not an invoice to post.
        document_type = "statement"
        # A statement has no invoice number and its "total" is a running balance, not a bill:
        # missing either is expected, not a reason to send it for review (recheck 11).
        if fields.get("invoice_number") is None:
            review_fields.discard("invoice_number")
        if fields.get("total") is None:
            review_fields.discard("total")
        warnings[:] = [w for w in warnings if w not in ("Invoice number was not confidently identified.",
                                                        "Invoice total was not confidently identified.")]
        warnings.append("This looks like a statement of account, not an invoice: the total is the account "
                        "balance, and the invoices it lists are not read one by one.")
    if re.search(r"\b(?:credit\s+(?:note|memo)|nota\s+de\s+cr[eé]dito)\b", text, re.I) or (
        total is not None and Decimal(total) < 0
    ):
        document_type = "credit_note"
        warnings.append("This looks like a credit note or refund; amounts may be negative. Verify before posting.")
        # Labelled credit_note; sent for review only when its total cannot be checked (no subtotal)
        # or does not add up (item 4d: clear, consistent credit notes were always flagged before).
        if subtotal is None:
            review_fields.add("total")

    # Confidence is intentionally unavailable until calibrated against a
    # representative, labelled invoice corpus. Do not fabricate a score.
    confidence = {key: None for key in fields}
    return {
        "fields": fields,
        "confidence": confidence,
        "confidence_type": "not_available_not_calibrated",
        "warnings": warnings,
        # True only when there is a concrete reason (a key field missing, guessed, ambiguous,
        # possibly cut off, or amounts that don't add up). Results should still be checked
        # against the original before they are relied on.
        "review_required": bool(review_fields),
        "fields_needing_review": sorted(review_fields),
        "extraction_metadata": {
            "method": "rule_based_text_extraction",
            "document_type": document_type,
            "fields_found": sum(value is not None for value in fields.values()),
            "fields_expected": len(fields),
        },
    }
