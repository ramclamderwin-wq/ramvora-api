"""Re-read the item lines of a till receipt when the first reading did not add up.

Phone photos and scans of receipts often read the header and totals well while the item
lines in between come out garbled: faint thermal print, a crumpled middle, a slight tilt.
One OCR reading of the whole page then shows no items (owner test, December 2026:
Northgate Market and Walgreens receipts in a scanned PDF).

This module reads only the area between the shop header and the Subtotal line again, in
several cleaned-up versions, and lines the readings up by their position on the page. For
each printed line it keeps the price most readings agree on. When a choice of those prices
adds up exactly to the subtotal printed on the receipt, that choice is used; otherwise the
prices several readings agree on are used and the receipt reader flags what is missing.

Nothing is invented: every price comes from at least two readings of the page, and the
result replaces the first reading's item lines only when the receipt's other details (shop,
date, number, subtotal, tax, total) read exactly the same afterwards and the items add up
better than before.
"""
from __future__ import annotations

import re
from decimal import Decimal
from statistics import median
from typing import Callable

from PIL import Image, ImageOps

from app.layout import Word, group_lines
from app.photo import drop_red, flatten_lighting
from app import receipts as R

# A price at the end of a line, read with stray spaces ("$1. 75F") or a comma for the point.
_PRICE_END = re.compile(r"(?<![\d.,])(?:\$?\s?(\d{1,4})\s?[.,]\s?|\$\s?(\d{1,3})\s)(\d{2})"
                        r"\s*(?:[A-Za-z]{1,2}\b)?\W{0,6}(?:\s\S)?\W{0,3}$")
_BARCODE = re.compile(r"\d{8,14}")
# Lines about an item that are not one, however garbled the rest is ("RETURN Vat 10.30").
_INFO = re.compile(r"\breturn\s+v|\bsavings?\b|\bregular\b|\byou\s+sav", re.I)
_SAVED = re.compile(r"\bsavings?\b|\bregular\b|\byou\s+sav|\breg\.?\s+price", re.I)
# "2 @ 3.50", "2 AT 1 FOR 0.98", "1.48 lb @ 1.99/lb": a unit price under an item, not an item.
_UNIT_PRICE = re.compile(r"@|\bat\s+\d+\s+for\b|/\s*(?:lb|kg|ea|oz)\b", re.I)
MAX_CLUSTERS = 40
TEXT_HEIGHT = 32


def _gray(image: Image.Image) -> Image.Image:
    return ImageOps.autocontrast(ImageOps.grayscale(image.convert("RGB")))


def _x2(image: Image.Image) -> Image.Image:
    return image.resize((image.width * 2, image.height * 2), Image.LANCZOS)


# (name, make image, extra Tesseract settings). Sauvola is Tesseract's local threshold: faint
# print next to dark areas survives it where one threshold for the whole crop loses it.
VERSIONS: list[tuple[str, Callable[[Image.Image], Image.Image], str]] = [
    ("gray", _gray, ""),
    ("gray_x2", lambda im: _x2(_gray(im)), ""),
    ("even", lambda im: flatten_lighting(ImageOps.grayscale(im.convert("RGB"))), ""),
    ("even_x2", lambda im: _x2(flatten_lighting(ImageOps.grayscale(im.convert("RGB")))), ""),
    ("no_red_x2", lambda im: _x2(drop_red(im)), ""),
    ("local", _gray, "-c thresholding_method=2"),
]


def _line_words(line) -> list[Word]:
    return [w for s in line.segments for w in s.words]


def _slope(lines: list[list[Word]], width: float) -> float:
    """How much the printed lines rise or fall per pixel across (a tilted photo or scan)."""
    slopes = []
    for words in lines:
        if len(words) < 2:
            continue
        xs = [(w.left + w.right) / 2 for w in words]
        ys = [(w.top + w.bottom) / 2 for w in words]
        if max(xs) - min(xs) < 0.3 * width:
            continue
        mx, my = sum(xs) / len(xs), sum(ys) / len(ys)
        var = sum((x - mx) ** 2 for x in xs)
        slopes.append(sum((x - mx) * (y - my) for x, y in zip(xs, ys)) / var)
    return median(slopes) if slopes else 0.0


def _line_box(words: list[Word], text: str, slope: float, middle: float) -> tuple[float, float, str, float]:
    """(height on the page at the middle of the receipt, text height, text, mean confidence)."""
    cy = median((w.top + w.bottom) / 2 - slope * ((w.left + w.right) / 2 - middle) for w in words)
    height = median(w.bottom - w.top for w in words)
    confs = [w.conf for w in words if w.conf >= 0]
    return cy, height, text, (sum(confs) / len(confs) if confs else 0.0)


def _price(text: str) -> Decimal | None:
    """The price a line ends with, if it can be an item line."""
    if R._NOT_ITEM.search(text) or R._ITEM_STOP.search(text) or R._DATE_LIKE.search(text) or _UNIT_PRICE.search(text):
        return None
    m = _PRICE_END.search(text)
    if m:
        return Decimal(f"{m.group(1) or m.group(2)}.{m.group(3)}")
    m = R._BARCODE_PRICE.search(text)
    return Decimal(f"{m.group(1)}.{m.group(2)}") if m else None


def _with_price(text: str, price: Decimal) -> str:
    """The line with its price written plainly ("$1. 75F" -> "1.75 F", "A 5 99" -> "A 5.99")."""
    m = _PRICE_END.search(text) or R._BARCODE_PRICE.search(text)
    return f"{text[:m.start()].rstrip(' $')}   {price:.2f}"


def _is_price_line(text: str) -> bool:
    return bool(R._ITEM_PRICE.search(text) or R._BARCODE_PRICE.search(text) or R._CUT_PRICE.search(text))


def item_zone(words: list[Word], scale: float) -> tuple[int, int, str, str] | None:
    """(top, bottom, first line, stop line) of the item lines, in the page image's pixels."""
    lines = group_lines(words)
    stop = next((i for i, ln in enumerate(lines) if R._ITEM_STOP.search(ln.text)), None)
    if not stop:
        return None
    first = next((i for i, ln in enumerate(lines[:stop]) if _is_price_line(ln.text)), None)
    if first is None:
        return None
    start = max(0, first - 3)
    top = min(w.top for s in lines[start].segments for w in s.words)
    bottom = min(w.top for s in lines[stop].segments for w in s.words)
    if bottom - top < 20 * scale:
        return None
    return int(top / scale), int(bottom / scale), lines[start].text, lines[stop].text


def _clusters(readings: list[list[tuple[float, float, str, float]]]) -> list[dict]:
    """Line up the readings' lines by height on the page: one cluster per printed line."""
    heights = [h for lines in readings for _, h, _, _ in lines]
    if not heights:
        return []
    band = 0.55 * median(heights)
    rows = sorted(((cy, v, text, conf) for v, lines in enumerate(readings) for cy, _, text, conf in lines),
                  key=lambda r: r[0])
    clusters: list[dict] = []
    for cy, v, text, conf in rows:
        if clusters and cy - clusters[-1]["cy"] <= band:
            clusters[-1]["lines"].append((v, text, conf))
        else:
            clusters.append({"cy": cy, "lines": [(v, text, conf)]})
    readers = len(readings)
    clusters = [c for c in clusters if len({v for v, _, _ in c["lines"]}) >= min(2, readers)]   # seen by one reading: noise
    for cluster in clusters:
        votes: dict[Decimal, set[int]] = {}
        cluster["not_item"] = any(R._NOT_ITEM.search(text) or _INFO.search(text) for _, text, _ in cluster["lines"])
        if cluster["not_item"]:
            cluster["votes"] = {}      # "REGULAR PRICE 13.49", "SAVINGS 6.75": any reading saying so settles it
            continue
        for v, text, _ in cluster["lines"]:
            price = _price(text)
            if price is not None and price > 0:
                votes.setdefault(price, set()).add(v)
        cluster["votes"] = {p: len(vs) for p, vs in votes.items()}
    for i, cluster in enumerate(clusters):
        # A price that the "SAVINGS 6.75" line next to it shows is that line's, read twice.
        for other in clusters[max(0, i - 1):i + 2]:
            if other is not cluster and any(_SAVED.search(text) for _, text, _ in other["lines"]):
                shown = {a for _, text, _ in other["lines"] for a in R._amounts(text)}
                cluster["votes"] = {p: n for p, n in cluster["votes"].items() if p not in shown}
    return clusters


def _exact_choice(clusters: list[dict], target: Decimal) -> list[tuple[Decimal, ...]] | None:
    """One choice of prices per cluster (none, one, or two for lines a reading merged) whose sum is
    exactly the target, preferring the prices most readings agree on. Prices need two readings."""
    goal = int(target * 100)
    options: list[list[tuple[tuple[Decimal, ...], int]]] = []
    for cluster in clusters:
        votes = cluster["votes"]
        # Prices two readings agree on; a price only one reading made out counts where no other was read.
        floor = 2 if any(n >= 2 for n in votes.values()) else 1
        sure = sorted((p for p, n in votes.items() if n >= floor), key=lambda p: -votes[p])[:4]
        opts: list[tuple[tuple[Decimal, ...], int]] = [((), 0)]
        for i, p in enumerate(sure):
            opts.append(((p,), cluster["votes"][p]))
            for q in sure[i + 1:]:
                opts.append(((p, q), cluster["votes"][p] + cluster["votes"][q]))
        options.append(opts)
    states: dict[int, tuple[int, list[tuple[Decimal, ...]]]] = {0: (0, [])}
    for opts in options:
        nxt: dict[int, tuple[int, list[tuple[Decimal, ...]]]] = {}
        for cents, (score, picks) in states.items():
            for prices, gain in opts:
                c = cents + int(sum(prices) * 100)
                if c > goal:
                    continue
                cand = (score + gain, picks + [prices])
                if c not in nxt or cand[0] > nxt[c][0]:
                    nxt[c] = cand
        states = nxt
        if len(states) > 200000:
            return None
    found = states.get(goal)
    return found[1] if found and any(found[1]) else None


def _agreed_choice(clusters: list[dict], readings: int) -> list[tuple[Decimal, ...]]:
    """Without an exact match: the price two or more readings agree on. The receipt reader flags
    the items when they do not add up."""
    picks = []
    for cluster in clusters:
        votes = cluster["votes"]
        best = max(votes.items(), key=lambda kv: kv[1], default=None)
        if best and best[1] >= 2:
            picks.append((best[0],))
        else:
            picks.append(())
    return picks


def _emit(clusters: list[dict], picks: list[tuple[Decimal, ...]], keep_first: bool = True) -> list[str]:
    out: list[str] = []
    for cluster, prices in zip(clusters, picks):
        lines = cluster["lines"]
        if sum(bool(R._ITEM_STOP.search(text)) for _, text, _ in lines) * 2 > len(lines):
            break             # the Subtotal line: the receipt's own reading carries on from here
        if prices:
            for price in prices:
                having = [(text, conf) for _, text, conf in lines if _price(text) == price]
                # The reading of this line with the most letters before the price (the best name).
                text = max(having, key=lambda tc: (_words(tc[0]), tc[1]))[0]
                line = _with_price(_tidy(text), price)
                code = _BARCODE.search(line)
                if code and len(re.sub(r"[^A-Za-z]", "", line[:code.start()])) < 3:
                    line = line[code.start():]          # "mM 04155408754 A 14.99": margin marks, not a name
                out.append(line)
            continue
        priced = [text for _, text, _ in lines if _price(text) is not None]
        codes = [m.group(0) for _, text, _ in lines for m in [_BARCODE.search(text)] if m]
        named = sum(bool(re.search(r"(?<![A-Za-z0-9])[A-Za-z]{3,}(?![A-Za-z0-9])", text)) for _, text, _ in lines) * 2 > len(lines)
        if codes and not named and not cluster["not_item"] and not any(_UNIT_PRICE.search(t) for _, t, _ in lines):
            # The barcode line of an item whose price the readings could not agree on: the receipt
            # reader works it out from the subtotal if it is the only one, and flags it.
            out.append(max(codes, key=codes.count))
            continue
        if priced and not cluster["not_item"]:
            # A price only one reading saw is left out rather than guessed; the line's name stays.
            names = [line for line in lines if _price(line[1]) is None and _words(line[1])]
            if names:
                out.append(max(names, key=lambda l: (_words(l[1]), l[2]))[1])
            continue
        # Lines without a price are kept as the first reading had them (it read the rest of the
        # receipt), so the shop, date and other details read from them stay exactly the same.
        if cluster["not_item"]:          # "RETURN VALUE 0.99": a reading that says so
            lines = [line for line in lines if R._NOT_ITEM.search(line[1]) or _INFO.search(line[1])]
        own = [line for line in lines if line[0] == 0] if keep_first else []
        best = max(lines, key=lambda l: (_words(l[1]), l[2]))
        if own and _words(best[1]) < _words(max(own, key=lambda l: l[2])[1]) + 2:
            best = max(own, key=lambda l: l[2])
        out.append(best[1])
    return out


def _tidy(text: str) -> str:
    """Drop code fragments OCR left between the name and the price ("CHICKEN FEET 0020351 /O0RG00")."""
    m = _PRICE_END.search(text) or R._BARCODE_PRICE.search(text)
    head, tail = (text[:m.start()], text[m.start():]) if m else (text, "")
    if _BARCODE.search(head) and re.search(r"[A-Za-z]{3}", head[:_BARCODE.search(head).start()]):
        head = head[:_BARCODE.search(head).start()]                 # name, then its barcode: keep the name
    kept = [t for t in head.split() if not (sum(c.isdigit() for c in t) >= 4 and re.search(r"[A-Za-z]{3}", head))]
    return " ".join(kept) + "   " + tail if tail else " ".join(kept)


def _words(text: str) -> int:
    """Whole words in a reading of a line ("GOLD BOND HND CRM" beats "G0 VANLLA BRM 3")."""
    return len(re.findall(r"(?<![A-Za-z0-9])[A-Za-z]{3,}(?![A-Za-z0-9])", text))


def reread_items(image: Image.Image, words: list[Word], scale: float, text: str,
                 read_words: Callable[[Image.Image, str], list[Word]]) -> str | None:
    """The page text with its item lines re-read, or None when that does not read better.

    ``words`` are the first reading's words, in an image ``scale`` times the size of ``image``.
    ``read_words(image, extra_config)`` OCRs an image (it may raise on a timeout)."""
    from app.extraction import extract_invoice_fields

    if not R.is_receipt(text):
        return None
    before = extract_invoice_fields(text)["fields"]
    target = R._to_dec(before.get("subtotal"))
    if target is None and R._to_dec(before.get("total")) is not None:
        target = R._to_dec(before["total"]) - (R._to_dec(before.get("tax")) or Decimal(0))
    if target is None or target <= 0:
        return None
    items, issues = R.receipt_items(text, before.get("subtotal"), before.get("total"), before.get("tax"), before.get("tip"))
    if items and not issues:
        return None                                   # the items already add up
    zone = item_zone(words, scale)
    if zone is None:
        return None
    top, bottom, first_line, stop_line = zone
    y0 = max(0, top - 4)
    crop = image.crop((0, y0, image.width, min(image.height, bottom + 2)))
    # The first reading of these lines takes part too: it read "REGULAR PRICE" where a cleaned-up
    # version may only make out the number.
    first = []
    for w in words:
        top_px, bottom_px = w.top / scale - y0, w.bottom / scale - y0
        if 0 <= top_px and bottom_px <= crop.height:
            first.append(Word(w.text, w.left / scale, top_px, w.right / scale, bottom_px, w.line_key, w.conf))
    readings = [[(_line_words(ln), ln.text) for ln in group_lines(first)]] if first else []
    # Tesseract reads best when capital letters are about 30 pixels high: bring the crop to that size.
    heights = [w.bottom - w.top for w in first if re.search(r"[A-Za-z0-9]{2}", w.text)]
    fit = min(1.5, max(0.4, TEXT_HEIGHT / median(heights))) if heights else 1.0
    base = crop.resize((max(1, round(crop.width * fit)), max(1, round(crop.height * fit))), Image.LANCZOS) \
        if abs(fit - 1) > 0.1 else crop
    for _name, make, config in VERSIONS:
        try:
            version = make(base)
            found = read_words(version, config)
        except Exception:      # a failed extra reading never breaks the page
            continue
        factor = version.height / crop.height
        for w in found:
            w.left, w.right, w.top, w.bottom = w.left / factor, w.right / factor, w.top / factor, w.bottom / factor
        readings.append([(_line_words(ln), ln.text) for ln in group_lines(found)])
    slope = _slope([words for lines in readings for words, _ in lines], crop.width)
    clusters = _clusters([[_line_box(words, text, slope, crop.width / 2) for words, text in lines]
                          for lines in readings])
    if not clusters or len(clusters) > MAX_CLUSTERS:
        return None
    picks = _exact_choice(clusters, target) or _agreed_choice(clusters, len(readings))

    lines = text.splitlines()
    stripped = [ln.strip() for ln in lines]
    try:
        start = stripped.index(first_line.strip())
        stop = stripped.index(stop_line.strip(), start)
    except ValueError:
        return None
    # The area read again starts a few lines above the first item. When it starts at the top of the
    # receipt, rewriting it can also change the shop's name: then the receipt's own lines are kept
    # down to its first price line and only the item lines from there on are rewritten (Re-check 21).
    head = next((i for i in range(start, stop) if _is_price_line(stripped[i])), None)
    first_picked = next((i for i, prices in enumerate(picks) if prices), None)
    attempts = [(False, False), (True, False)]
    if head is not None and head > start and first_picked is not None:
        attempts += [(False, True), (True, True)]

    def gap(found: list[dict]) -> Decimal:
        return abs(sum(Decimal(i["line_total"]) for i in found) - target) if found else target

    for keep_first, keep_head in attempts:
        # Clearer names from the other readings first; if that changes any other detail of the
        # receipt (a garbled name read as a currency code), the first reading's own lines.
        if keep_head:
            body = _emit(clusters[first_picked:], picks[first_picked:], keep_first)
            new_text = "\n".join(lines[:head] + body + lines[stop:])
        else:
            new_text = "\n".join(lines[:start] + _emit(clusters, picks, keep_first) + lines[stop:])
        after = extract_invoice_fields(new_text)["fields"]
        if not all(after.get(k) == before.get(k) for k in before):
            continue                                  # the re-read must not change any other detail
        new_items, new_issues = R.receipt_items(new_text, after.get("subtotal"), after.get("total"), after.get("tax"),
                                                after.get("tip"))
        if not new_items:
            continue
        if (not new_issues and (issues or not items)) or (len(new_items) >= len(items) and gap(new_items) < gap(items)):
            return new_text
    return None
