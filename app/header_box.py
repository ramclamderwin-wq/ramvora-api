"""Read the boxed "Date | Invoice #" header of a scanned invoice (owner report 2026-12-11).

Invoices made with QuickBooks and similar programs print the date and the invoice number in a small
ruled box at the top right. On a scan, the box lines (and a "PAID" stamp next to it) make the OCR
skip the values, so the invoice number and date are lost - and without numbers, a stack of
invoices scanned into one PDF cannot be split.

This runs only for a scanned page whose first reading has no invoice number or no date:

1. Lighten long straight lines (table rules) so the text inside the boxes reads cleanly.
2. Find the "Invoice #" label that sits in a row with a "Date" label (not the big "Tax Invoice"
   title) in the top part of the page.
3. Read just the small area under those labels and take the date and the number from it.

Pillow only (no numpy/OpenCV), so it runs on the server as it is.
"""
from __future__ import annotations

import re
from dataclasses import dataclass

import pytesseract
from PIL import Image, ImageChops, ImageFilter, ImageOps

_DATE = re.compile(r"(?<![\d/])(\d{1,2}[/.-]\d{1,2}[/.-](?:\d{4}|\d{2}))(?![\d/])")
_NUMBER = re.compile(r"(?<![\w/.-])([A-Z]{0,4}[-/]?\d[\w/-]{1,18})(?![\w/])", re.I)
_INV_LABEL = re.compile(r"^[\[|(_]*inv", re.I)
_DATE_LABEL = re.compile(r"^[\[|(_]*[dp]?a[it]?e", re.I)   # "Date", OCR'd as "pate", "Dae", "Daie", "ate]"


@dataclass
class HeaderBox:
    number: str | None
    date: str | None


def unrule(gray: Image.Image, k: int = 40) -> Image.Image:
    """The page with long horizontal and vertical lines lightened (text is kept)."""
    width, height = gray.size
    dark = gray.point(lambda p: 255 if p < 140 else 0)
    # Averaging over long windows keeps a ruled line bright and fades text to grey.
    horiz = dark.resize((max(1, width // k), height), Image.BOX).point(lambda p: 255 if p > 200 else 0)
    vert = dark.resize((width, max(1, height // k)), Image.BOX).point(lambda p: 255 if p > 200 else 0)
    mask = ImageChops.lighter(horiz.resize((width, height), Image.NEAREST), vert.resize((width, height), Image.NEAREST))
    mask = ImageChops.multiply(mask.filter(ImageFilter.MaxFilter(5)), dark)
    return ImageChops.lighter(gray, mask)


def _words(image: Image.Image, timeout: float) -> list[tuple[str, int, int, int, int]]:
    data = pytesseract.image_to_data(image, config="--psm 11", output_type=pytesseract.Output.DICT, timeout=timeout)
    return [(data["text"][i].strip(), data["left"][i], data["top"][i], data["width"][i], data["height"][i])
            for i in range(len(data["text"])) if data["text"][i].strip()]


def parse_values(text: str) -> HeaderBox:
    """The date and the invoice number from the text under the labels ("11/10/2026 | 6455")."""
    date = None
    m = _DATE.search(text)
    if m:
        date = m.group(1)
        text = text[:m.start()] + " " + text[m.end():]
    number = None
    for cand in _NUMBER.findall(text):
        if sum(ch.isdigit() for ch in cand) >= 3:
            number = cand
            break
    return HeaderBox(number, date)


def read(image: Image.Image, timeout: float = 20.0) -> HeaderBox | None:
    """Date and invoice number from the boxed header, or None when there is no such box."""
    gray = unrule(ImageOps.grayscale(image))
    width, height = gray.size
    top = gray.crop((0, 0, width, int(height * 0.32)))
    words = _words(top, timeout)
    if not words:
        return None
    heights = sorted(w[4] for w in words)
    typical = heights[len(heights) // 2]
    labels = []
    for w in words:
        if not _INV_LABEL.match(w[0]) or w[4] > typical * 2.2:     # the big "Tax Invoice" title is not the label
            continue
        dates = [d for d in words if d is not w and _DATE_LABEL.match(d[0]) and d[1] < w[1]
                 and abs(d[2] - w[2]) < max(w[4], d[4]) * 1.5 and w[1] - d[1] < w[4] * 25]
        labels.append((bool(dates), w, dates))
    if not labels:
        return None
    labels.sort(key=lambda x: not x[0])                             # a label next to "Date" first
    has_date, label, dates = labels[0]
    if not has_date and not re.search(r"#|no\b|num", label[0], re.I):
        return None
    left = min([d[1] for d in dates] + [label[1]]) - label[4] * (3 if dates else 12)
    right = min(width, label[1] + label[3] + label[4] * 6)
    y0, y1 = label[2] + label[4] * 1.6, label[2] + label[4] * 5
    if y1 - y0 < 8 or right - left < 20:
        return None
    crop = top.crop((max(0, int(left)), int(y0), int(right), min(top.height, int(y1))))
    crop = crop.resize((crop.width * 2, crop.height * 2), Image.LANCZOS)
    text = pytesseract.image_to_string(crop, config="--psm 6", timeout=timeout)
    found = parse_values(text)
    return found if (found.number or found.date) else None


def as_lines(box: HeaderBox) -> str:
    """Labelled lines the extractor reads like any printed "Invoice No:" / "Invoice Date:"."""
    out = []
    if box.number:
        out.append(f"Invoice No: {box.number}")
    if box.date:
        out.append(f"Invoice Date: {box.date}")
    return "\n".join(out)
