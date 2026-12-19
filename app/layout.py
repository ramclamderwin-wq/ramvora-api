"""Layout-aware text reconstruction (standalone; no external AI).

Plain OCR / PDF text is read line by line across the whole page. That merges
side-by-side blocks ("Seller:  Client:" becomes one line, then the two company
names become one line) and splits table rows whose descriptions wrap onto
several lines. Both break rule-based extraction.

This module works from word *positions* instead:

1. ``words_from_image`` / ``words_from_pdf_page`` return words with boxes.
2. ``group_lines`` clusters words into visual lines and splits each line into
   *segments* wherever there is a wide horizontal gap (a column boundary).
3. ``party_blocks`` finds labelled side-by-side blocks (Seller/Client,
   Bill From/Bill To, Vendor/Customer, Exporter/Consignee...) and reads each
   column top to bottom, so the value under "Seller:" is the seller.
4. ``merge_wrapped_rows`` joins table continuation lines (text only in the
   description column, nothing in the numeric columns) onto the row above.
5. ``reconstruct`` returns text that the existing rule engine understands:
   one ``Label: value`` line per party block, followed by the page lines with
   wrapped rows merged.

Nothing is invented: every output word comes from the page. Positions are only
used to decide reading order and grouping.
"""
from __future__ import annotations

import re
from dataclasses import dataclass, field
from statistics import median


@dataclass
class Word:
    text: str
    left: float
    top: float
    right: float
    bottom: float
    line_key: tuple | None = None  # OCR engine's own line id (handles skewed photos)
    conf: float = -1.0             # OCR confidence 0-100 (-1 = unknown, e.g. PDF text)

    @property
    def height(self) -> float:
        return max(1.0, self.bottom - self.top)

    @property
    def cy(self) -> float:
        return (self.top + self.bottom) / 2


@dataclass
class Segment:
    words: list[Word] = field(default_factory=list)

    @property
    def left(self) -> float:
        return min(w.left for w in self.words)

    @property
    def right(self) -> float:
        return max(w.right for w in self.words)

    @property
    def text(self) -> str:
        return " ".join(w.text for w in self.words)


@dataclass
class Line:
    segments: list[Segment]

    @property
    def top(self) -> float:
        return min(w.top for s in self.segments for w in s.words)

    @property
    def text(self) -> str:
        return "   ".join(s.text for s in self.segments)


# --------------------------------------------------------------------------- words

def words_from_image(image, *, lang: str = "eng", timeout: int = 60, min_conf: float = 0.0,
                     config: str = "") -> list[Word]:
    """OCR an image and return words with pixel boxes (top-left origin)."""
    import pytesseract
    data = pytesseract.image_to_data(image, lang=lang, config=f"--psm 6 {config}".strip(),
                                     output_type=pytesseract.Output.DICT, timeout=timeout)
    words: list[Word] = []
    for i, text in enumerate(data["text"]):
        text = (text or "").strip()
        if not text:
            continue
        try:
            conf = float(data["conf"][i])
        except (TypeError, ValueError):
            conf = -1.0
        if conf < min_conf and conf != -1.0:
            continue
        left, top = float(data["left"][i]), float(data["top"][i])
        key = (data["block_num"][i], data["par_num"][i], data["line_num"][i])
        words.append(Word(text, left, top, left + float(data["width"][i]), top + float(data["height"][i]), key, conf))
    return words


def words_from_pdf_page(text_page, page_height: float) -> list[Word]:
    """Words with boxes from a pypdfium2 text page (converted to top-left origin)."""
    words: list[Word] = []
    current: list[tuple[str, tuple[float, float, float, float]]] = []

    def flush() -> None:
        if current:
            text = "".join(c for c, _ in current)
            boxes = [b for _, b in current]
            words.append(Word(text, min(b[0] for b in boxes), page_height - max(b[3] for b in boxes),
                              max(b[2] for b in boxes), page_height - min(b[1] for b in boxes)))
            current.clear()

    count = text_page.count_chars()
    for index in range(count):
        char = text_page.get_text_range(index, 1)
        if not char or char.isspace():
            flush()
            continue
        left, bottom, right, top = text_page.get_charbox(index)
        if current:
            prev = current[-1][1]
            gap = left - prev[2]
            height = max(1.0, prev[3] - prev[1], top - bottom)
            # PDFs usually encode spaces explicitly; only a clear jump (wider than a
            # normal space relative to font height) or a new baseline starts a new word.
            # Width-based tests break on narrow glyphs such as "-" and ".".
            if gap > 0.6 * height or abs(bottom - prev[1]) > 0.6 * height:
                flush()
        current.append((char, (left, bottom, right, top)))
    flush()
    return words


# --------------------------------------------------------------------------- lines

def group_lines(words: list[Word], *, gap_factor: float = 2.2) -> list[Line]:
    """Cluster words into visual lines, then split lines into column segments."""
    if not words:
        return []
    typical_h = median(w.height for w in words)
    rows: list[list[Word]] = []
    if all(w.line_key is not None for w in words):
        # Trust the OCR engine's line ids: it follows tilted lines on photos,
        # where a fixed y-band would split "SUBTOTAL ... 11,000" in two.
        by_key: dict[tuple, list[Word]] = {}
        for word in words:
            by_key.setdefault(word.line_key, []).append(word)
        rows = sorted(by_key.values(), key=lambda r: min(w.top for w in r))
    else:
        for word in sorted(words, key=lambda w: (w.cy, w.left)):
            if rows and abs(word.cy - median(x.cy for x in rows[-1])) <= 0.55 * typical_h:
                rows[-1].append(word)
            else:
                rows.append([word])
    lines: list[Line] = []
    for row in rows:
        row.sort(key=lambda w: w.left)
        char_w = median((w.right - w.left) / max(1, len(w.text)) for w in row)
        segments = [Segment([row[0]])]
        for word in row[1:]:
            gap = word.left - segments[-1].words[-1].right
            if gap > gap_factor * max(char_w, 0.35 * typical_h) * 1.5:
                segments.append(Segment([word]))
            else:
                segments[-1].words.append(word)
        lines.append(Line(segments))
    return lines


# --------------------------------------------------------------------------- party blocks

_PARTY_LABEL = re.compile(
    r"^(seller|supplier|vendor|exporter|shipper|sold\s+by|bill(?:ed)?\s+from|from|issued\s+by|"
    r"buyer|client|customer|importer|consignee|bill(?:ed)?\s+to|sold\s+to|ship\s+to|"
    r"vendedor|proveedor|comprador|cliente)\s*:?\s*$", re.I)
_STOP_LINE = re.compile(r"^(items?|description|no\.?|qty|quantity|summary|total|subtotal|invoice|date)\b", re.I)


_TABLE_ROW = re.compile(r"\d[.,]\d{2}\D{0,3}\s+\S*\s*\d[\d,]*[.,]\d{2}")
_DATE_ONLY = re.compile(r"^[:;.\s]*\d{1,2}[/.-]\d{1,2}[/.-]\d{2,4}\s*$")


def party_blocks(lines: list[Line], *, max_rows: int = 6) -> list[tuple[str, list[str]]]:
    """Return (label, value_lines) for labelled blocks, reading each column downwards."""
    blocks: list[tuple[str, list[str]]] = []
    for index, line in enumerate(lines):
        labels = [s for s in line.segments if _PARTY_LABEL.match(s.text)]
        if not labels:
            continue
        # Column boundaries: each label owns the x-range up to the next label.
        labels.sort(key=lambda s: s.left)
        for position, label in enumerate(labels):
            start = label.left - 0.5 * (label.right - label.left)
            end = labels[position + 1].left - 1 if position + 1 < len(labels) else float("inf")
            values: list[str] = []
            for below in lines[index + 1: index + 1 + max_rows]:
                if any(_PARTY_LABEL.match(s.text) for s in below.segments):
                    break
                parts = [s.text for s in below.segments if start <= s.left < end]
                if not parts:
                    if values:
                        break
                    continue
                text = " ".join(parts).strip()
                if _STOP_LINE.match(text) or _TABLE_ROW.search(text) or _DATE_ONLY.match(text):
                    break          # the block ended: a table row ("... 600.00 600.00T") or a date box below it
                values.append(text)
            name = re.sub(r"\s*:\s*$", "", label.text).strip()
            if values:
                blocks.append((name, values))
    return blocks


# --------------------------------------------------------------------------- wrapped rows

_NUMBER = re.compile(r"\d[\d.,]*")


def merge_wrapped_rows(lines: list[Line]) -> list[str]:
    """Join table continuation lines onto the row above.

    Inside a table (after a header with Qty/Price/Amount-like words), a line whose
    text sits only in the leftmost (description) column and contains no amount
    in the numeric columns is a wrapped description: it is appended to the
    previous row instead of being parsed as a row of its own.
    """
    out: list[str] = []
    in_table = False
    desc_right = None
    for line in lines:
        text = line.text
        lower = text.lower()
        if re.search(r"\b(qty|quantity|unit\s*price|net\s*price|price|amount|total)\b", lower) and \
                re.search(r"\b(description|item|product|goods)\b", lower):
            in_table = True
            # The description column ends where the next header column starts.
            heads = sorted(line.segments, key=lambda s: s.left)
            desc_right = heads[1].left if len(heads) > 1 else None
            out.append(text)
            continue
        if in_table and re.match(r"^\s*(summary|sub\s*total|subtotal|total|tax|vat|notes?)\b", lower):
            in_table = False
        if in_table and out and desc_right is not None:
            beyond = [s for s in line.segments if s.left >= desc_right - 5]
            numeric_beyond = any(_NUMBER.search(s.text) for s in beyond)
            starts_with_index = re.match(r"^\s*\d+[.)]?\s", text)
            if not numeric_beyond and not starts_with_index:
                # Insert the continuation right after the previous row's description.
                prev = out[-1]
                out[-1] = _append_description(prev, text.strip())
                continue
        out.append(text)
    return out


def _append_description(row: str, continuation: str) -> str:
    parts = row.split("   ")
    if len(parts) >= 2:
        # parts[0] may be the row number; the description is the first non-numeric part.
        for i, part in enumerate(parts):
            if not re.fullmatch(r"\s*\d+[.)]?\s*", part):
                parts[i] = f"{part} {continuation}"
                return "   ".join(parts)
    return f"{row} {continuation}"


# --------------------------------------------------------------------------- reconstruct

def reconstruct(words: list[Word]) -> str:
    """Layout-aware text: party blocks first (as Label: value), then merged lines."""
    lines = group_lines(words)
    if not lines:
        return ""
    header: list[str] = []
    for label, values in party_blocks(lines):
        header.append(f"{label.title()}: {values[0]}")
        for extra in values[1:]:
            header.append(f"  {extra}")
    body = merge_wrapped_rows(lines)
    return "\n".join(header + ([""] if header else []) + body)
