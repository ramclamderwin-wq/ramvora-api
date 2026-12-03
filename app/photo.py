"""Photo rescue: extra OCR passes for hard phone photos (standalone; no external AI).

A single OCR pass fails on many real photos: uneven lighting and shadows, red
stamps or logos printed over the text, small text in a large frame. When the
first pass does not produce a believable result, this module re-reads the photo
with a few cleaned-up versions and keeps the reading that is most *internally
consistent*. It never uses ground truth, and never combines words from
different passes: the chosen text is exactly what OCR read from one version.

Consistency checks (all from the document itself):
- subtotal - discount + shipping + tax = total
- cash/tendered - change = total
- several versions agree on the same total
- average OCR confidence (tie-breaker)

Clean documents are unaffected: if the first pass already reconciles, no extra
pass runs.
"""
from __future__ import annotations

import re
from decimal import Decimal, InvalidOperation
from typing import Callable

from PIL import Image, ImageChops, ImageFilter, ImageOps

from app.extraction import _amounts_in_line, _normalise_amount, extract_invoice_fields

# ----------------------------------------------------------------- image versions


def flatten_lighting(gray: Image.Image) -> Image.Image:
    """Even out shadows: estimate the paper's brightness and keep only the ink."""
    small = gray.resize((max(1, gray.width // 4), max(1, gray.height // 4)))
    # Max filter removes dark text; blur smooths the paper estimate. (A max+min
    # "closing" tracks gradients more exactly but read fewer real receipts.)
    background = small.filter(ImageFilter.MaxFilter(9)).filter(ImageFilter.GaussianBlur(6)).resize(gray.size)
    ink = ImageChops.subtract(background, gray)
    return ImageOps.autocontrast(ImageOps.invert(ink), cutoff=1)


def drop_red(image: Image.Image) -> Image.Image:
    """Lightest channel per pixel: red/colour stamps turn white, black text stays black."""
    r, g, b = image.convert("RGB").split()
    return ImageOps.autocontrast(ImageChops.lighter(ImageChops.lighter(r, g), b))


def _enlarge(image: Image.Image) -> Image.Image:
    return image.resize((image.width * 2, image.height * 2), Image.LANCZOS) if max(image.size) < 2000 else image


def _sharpen(image: Image.Image) -> Image.Image:
    return image.filter(ImageFilter.UnsharpMask(radius=2, percent=150, threshold=3))


def _gray(image: Image.Image) -> Image.Image:
    return ImageOps.autocontrast(ImageOps.grayscale(image.convert("RGB")))


VERSIONS: list[tuple[str, Callable[[Image.Image], Image.Image]]] = [
    ("even_lighting", lambda im: flatten_lighting(ImageOps.grayscale(im.convert("RGB")))),
    ("no_red_enlarged", lambda im: _enlarge(drop_red(im))),
    ("enlarged_sharpened", lambda im: _sharpen(_enlarge(_gray(im)))),
]

# ----------------------------------------------------------------- scoring

_CASH = re.compile(r"^\W{0,3}(?:cash|tunai|tendered|paid|card\s+payment|amount\s+paid)\b", re.I)
_ANY_TOTAL = re.compile(r"^\W{0,3}(?:grand\s+)?(?:[t7][o0]ta[l1i!|]|[o0]tal)\b", re.I)
_ANY_SUBTOTAL = re.compile(r"^\W{0,3}sub\s*[-\[(]?\s*t\w{0,5}\b", re.I)
_CHANGE = re.compile(r"^\W{0,3}(?:change(?:\s+due)?|kembali\w*)\b", re.I)


def _dec(value) -> Decimal | None:
    try:
        return Decimal(str(value)) if value not in (None, "") else None
    except (InvalidOperation, ValueError):
        return None


def _line_amount(text: str, label: re.Pattern) -> Decimal | None:
    for line in text.splitlines():
        match = label.match(line)
        if match:
            values = [_dec(_normalise_amount(a)) for a in _amounts_in_line(line[match.end():])]
            values = [v for v in values if v is not None]
            if values:
                return max(values)
    return None


def consistency(text: str, result: dict | None = None) -> tuple[float, Decimal | None]:
    """Score how believable a reading is, using only the document itself."""
    result = result or extract_invoice_fields(text)
    f = result["fields"]
    total, subtotal = _dec(f["total"]), _dec(f["subtotal"])
    score = 0.0
    money = [v for v in (_line_amount(text, rx) for rx in (_CASH, _ANY_TOTAL, _ANY_SUBTOTAL)) if v is not None]
    if total is not None and money and total < max(money) / 10:
        return -1.0, total  # e.g. a stray "2" read as the total next to "20,000"
    if total is not None and total > 0:
        score += 3
        if subtotal is not None:
            score += 1
            expected = subtotal - abs(_dec(f["discount"]) or 0) + (_dec(f["shipping"]) or 0) + (_dec(f["tax"]) or 0)
            if abs(expected - total) <= Decimal("0.02"):
                score += 4
            elif total < subtotal - abs(_dec(f["discount"]) or 0) - Decimal("0.02"):
                score -= 1
        cash, change = _line_amount(text, _CASH), _line_amount(text, _CHANGE)
        if cash is not None and change is not None and abs(cash - change - total) <= Decimal("0.02"):
            score += 3
        elif cash is not None and change is None and abs(cash - total) <= Decimal("0.02"):
            score += 1
    return score, total


def is_believable(text: str) -> bool:
    """True when the reading already reconciles (no extra passes needed)."""
    return consistency(text)[0] >= 6


def header_fields(text: str) -> int:
    """How many of supplier, invoice number and date a reading found (0-3). A shadow over the top of
    a photo can wipe out the header while the totals still add up (QA package Q10)."""
    try:
        f = extract_invoice_fields(text).get("fields") or {}
    except Exception:
        return 0
    return sum(1 for k in ("supplier_name", "invoice_number", "invoice_date") if f.get(k))


def is_complete(text: str) -> bool:
    """Believable totals AND at least two header fields: no rescue pass needed."""
    return is_believable(text) and header_fields(text) >= 2


def best_reading(image: Image.Image, first_text: str, read: Callable[[Image.Image], tuple[str, float]],
                 first_conf: float = 0.0) -> tuple[str, str]:
    """Return (text, version_name). ``read`` OCRs an image -> (text, mean confidence)."""
    candidates = [("standard", first_text, first_conf)]
    for name, make in VERSIONS:
        try:
            text, conf = read(make(image))
        except Exception:  # a failed extra pass must never break the request
            continue
        candidates.append((name, text, conf))
        if is_complete(text):
            break
    scored = []
    for name, text, conf in candidates:
        score, total = consistency(text)
        # A reading that also found the header (supplier, number, date) is preferred.
        scored.append([score + header_fields(text), total, conf, name, text])
    # Agreement: a total read the same way from different versions is more trustworthy.
    for item in scored:
        if item[1] is not None:
            agree = sum(1 for other in scored if other is not item and other[1] == item[1])
            item[0] += 2 * min(agree, 2)
    scored.sort(key=lambda x: (x[0], x[3] == "standard", x[2]), reverse=True)
    best = scored[0]
    return best[4], best[3]
