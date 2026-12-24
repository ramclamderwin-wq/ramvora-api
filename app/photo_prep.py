"""Get a phone photo of a receipt ready for OCR (Pillow only; no OpenCV on the server).

A phone photo is the receipt lying on a table, filling part of the frame, tilted, sometimes
turned sideways. OCR on the whole frame is slow (a textured table gives the OCR engine thousands
of false "letters"; one clear 7-megapixel photo took over two minutes) and reads the receipt
worse. Like a scanner app, this module:

1. finds the paper: the large bright area against a darker background;
2. cuts the photo down to it and paints the background around it white;
3. measures the tilt (text lines line up best at the right angle) and straightens it;
4. turns it upright when the text runs sideways or upside down.

It changes nothing when it cannot clearly find a receipt on a background (a scan, a screenshot,
a PDF page, a photo filled edge to edge by the paper), so documents that already read well are
untouched.
"""
from __future__ import annotations

import logging
from dataclasses import dataclass, field

from PIL import Image, ImageChops, ImageDraw, ImageFilter, ImageOps

logger = logging.getLogger(__name__)

_WORK = 400                # side of the small copy used for measuring (pixels)
MIN_PAPER = 0.06           # the paper must cover at least this share of the frame ...
MAX_PAPER = 0.85           # ... and leave a clear background around it


@dataclass
class Prepared:
    image: Image.Image
    cropped: bool = False
    angle: float = 0.0          # degrees turned to straighten small tilts
    turned: int = 0             # 0, 90, 180 or 270: sideways / upside-down correction
    notes: list[str] = field(default_factory=list)


def _otsu(hist: list[int]) -> int:
    total = sum(hist)
    sum_all = sum(i * h for i, h in enumerate(hist))
    w_b = sum_b = 0
    best, threshold = -1.0, 128
    for i, h in enumerate(hist):
        w_b += h
        if w_b == 0:
            continue
        w_f = total - w_b
        if w_f == 0:
            break
        sum_b += i * h
        m_b, m_f = sum_b / w_b, (sum_all - sum_b) / w_f
        between = w_b * w_f * (m_b - m_f) ** 2
        if between > best:
            best, threshold = between, i
    return threshold


def _components(mask: Image.Image) -> list[tuple[int, tuple[int, int, int, int], list[int]]]:
    """Connected bright areas of a small 0/255 mask: (pixel count, bbox, pixel indexes)."""
    w, h = mask.size
    data = bytearray(mask.tobytes())
    out = []
    for start in range(w * h):
        if data[start] != 255:
            continue
        data[start] = 1
        stack, pixels = [start], []
        x0 = y0 = 10 ** 9
        x1 = y1 = -1
        while stack:
            p = stack.pop()
            pixels.append(p)
            y, x = divmod(p, w)
            x0, x1, y0, y1 = min(x0, x), max(x1, x), min(y0, y), max(y1, y)
            for q in (p - 1 if x else -1, p + 1 if x + 1 < w else -1, p - w, p + w):
                if 0 <= q < w * h and data[q] == 255:
                    data[q] = 1
                    stack.append(q)
        out.append((len(pixels), (x0, y0, x1 + 1, y1 + 1), pixels))
    return out


def _sobel(small: Image.Image) -> list[int]:
    """|gx| + |gy| per pixel (clipped), from two 3x3 kernels."""
    gx = small.filter(ImageFilter.Kernel((3, 3), [-1, 0, 1, -2, 0, 2, -1, 0, 1], 1, 128))
    gy = small.filter(ImageFilter.Kernel((3, 3), [-1, -2, -1, 0, 0, 0, 1, 2, 1], 1, 128))
    return [abs(a - 128) + abs(b - 128) for a, b in zip(gx.tobytes(), gy.tobytes())]


def _edge_texture(small: Image.Image, ring: int) -> int:
    """Median fine-grain variation along the frame's edges: a table, a cloth or a floor has grain;
    a scan, a screenshot or a PDF page has plain paper or a plain background there."""
    w, h = small.size
    grain = ImageChops.difference(small, small.filter(ImageFilter.GaussianBlur(2))).tobytes()
    edge = sorted(grain[y * w + x] for y in range(h) for x in range(w)
                  if x < ring or y < ring or x >= w - ring or y >= h - ring)
    return edge[len(edge) // 2] if edge else 0


def _print_mask(gray: Image.Image, within: Image.Image | None = None) -> tuple[Image.Image, tuple[int, int, int, int]] | None:
    """Small mask of the printed area (255) and its bounding box in small-image pixels, or None.

    The receipt is found by its print: ink is a pixel clearly darker than its own surroundings
    (so a soft shadow does not count, and text inside a shadow still does). Nearby ink merges into
    blocks; the receipt is the block holding most of the ink. A table, a wall or a hand has
    almost none."""
    sharp = gray.copy()
    sharp.thumbnail((_WORK, _WORK))
    raw = sharp.filter(ImageFilter.GaussianBlur(0.7))
    w, h = raw.size
    area = w * h
    # Local paper brightness: the text lightened away.
    paper = raw.filter(ImageFilter.MaxFilter(5)).filter(ImageFilter.MinFilter(3)).filter(ImageFilter.GaussianBlur(1))
    # Compared as a share of the local brightness, so text inside a shadow still counts.
    ink_px = bytes(255 if a - b > max(10, 0.16 * a) else 0 for a, b in zip(paper.tobytes(), raw.tobytes()))
    if within is not None:
        # Only print on (or right next to) the paper already found: the table's grain cannot
        # join up with the receipt's text through the paper's edge.
        ink_px = ImageChops.darker(Image.frombytes("L", (w, h), ink_px), within.resize((w, h))).tobytes()
    total_ink = ink_px.count(255)
    if total_ink < 150:
        return None
    ink = Image.frombytes("L", (w, h), ink_px)
    blocks = ink.filter(ImageFilter.MaxFilter(9)).filter(ImageFilter.MinFilter(3))
    parts = _components(blocks)
    if not parts:
        return None
    ink_bytes = ink.tobytes()

    def ink_in(pixels: list[int]) -> int:
        return sum(1 for p in pixels if ink_bytes[p])

    def touches(box: tuple[int, int, int, int]) -> int:
        return (box[0] <= 1) + (box[1] <= 1) + (box[2] >= w - 1) + (box[3] >= h - 1)

    blocks_ink = []
    for count, box, pixels in parts:
        text = ink_in(pixels)
        # Wood grain or a patterned cloth spreads thin "ink" across the frame, out to its edges;
        # print is dense and sits on the paper.
        if touches(box) >= 2 and text < 0.2 * count:
            continue
        blocks_ink.append((text, count, box, pixels))
    if not blocks_ink:
        return None
    blocks_ink.sort(key=lambda x: -x[0])
    text, count, box, pixels = blocks_ink[0]
    chosen = [blocks_ink[0]]
    rest = blocks_ink[1:]
    near = 30
    grew = True
    while grew:                           # the other lines of the same receipt sit close by
        grew = False
        for item in list(rest):
            b = item[2]
            if (item[0] >= 0.1 * item[1] and b[0] <= box[2] + near and b[2] >= box[0] - near
                    and b[1] <= box[3] + near and b[3] >= box[1] - near):
                chosen.append(item)
                rest.remove(item)
                box = (min(box[0], b[0]), min(box[1], b[1]), max(box[2], b[2]), max(box[3], b[3]))
                grew = True
    # A right-hand price column often prints lighter than the item names (the light falls off
    # across the paper), so its blocks are thinner than the grain cut-off above. Kept when they sit
    # beside the receipt, level with lines already found, are not specks and do not touch the
    # frame's edge (where a table's grain is): otherwise the prices were painted over.
    for item in sorted(rest, key=lambda x: -x[1]):
        b = item[2]
        if (item[0] >= 0.04 * item[1] and item[1] >= max(100, area // 500) and not touches(b)
                and b[0] <= box[2] + near and b[2] >= box[0] - near
                and b[1] >= box[1] - 4 and b[3] <= box[3] + 4):
            chosen.append(item)
            box = (min(box[0], b[0]), min(box[1], b[1]), max(box[2], b[2]), max(box[3], b[3]))
    text = sum(item[0] for item in chosen)
    count = sum(item[1] for item in chosen)
    pixels = [p for item in chosen for p in item[3]]
    print_total = sum(item[0] for item in blocks_ink)
    if text < 0.6 * print_total:
        return None                       # print all over the frame: a document, not a receipt on a table
    bw, bh = box[2] - box[0], box[3] - box[1]
    if bw * bh > MAX_PAPER * area or count < 0.02 * area:
        return None                       # fills the frame already (a scan), or too small to be the receipt
    # Only a photo of paper on something darker: the frame's edges must be clearly darker than the
    # paper around the print. A scan, a screenshot or a page on a white scanner bed stays as it is.
    pb = paper.tobytes()
    inside = sorted(pb[y * w + x] for y in range(box[1], box[3], 3) for x in range(box[0], box[2], 3))
    ring = max(2, min(w, h) // 20)
    edge = sorted(pb[y * w + x] for y in range(h) for x in range(w)
                  if x < ring or y < ring or x >= w - ring or y >= h - ring)
    if within is None and (not inside or edge[len(edge) // 2] > 0.88 * inside[len(inside) * 9 // 10]) \
            and _edge_texture(sharp, ring) < 4:
        return None                       # ... or a textured surface (a table's grain) at the edges
    # The whole outline around all the print (its convex hull), with a margin: faint text in a
    # shadow between or beside the blocks that were found is kept, never painted over.
    rows: dict[int, list[int]] = {}
    for p in pixels:
        y, x = divmod(p, w)
        span = rows.setdefault(y, [x, x])
        span[0], span[1] = min(span[0], x), max(span[1], x)
    hull = _hull([(x0, y) for y, (x0, _x1) in rows.items()] + [(x1, y) for y, (_x0, x1) in rows.items()])
    clean = Image.new("L", (w, h), 0)
    ImageDraw.Draw(clean).polygon(hull, fill=255)
    # A margin around the print, so no letter at the edge of a block is cut.
    clean = clean.filter(ImageFilter.MaxFilter(11))
    return clean, clean.getbbox()


def _hull(points: list[tuple[int, int]]) -> list[tuple[int, int]]:
    """Convex hull of points (monotone chain), as a polygon."""
    pts = sorted(set(points))
    if len(pts) < 3:
        return pts * 2 if len(pts) == 1 else pts

    def cross(o, a, b):
        return (a[0] - o[0]) * (b[1] - o[1]) - (a[1] - o[1]) * (b[0] - o[0])

    lower: list[tuple[int, int]] = []
    upper: list[tuple[int, int]] = []
    for pt in pts:
        while len(lower) >= 2 and cross(lower[-2], lower[-1], pt) <= 0:
            lower.pop()
        lower.append(pt)
    for pt in reversed(pts):
        while len(upper) >= 2 and cross(upper[-2], upper[-1], pt) <= 0:
            upper.pop()
        upper.append(pt)
    return lower[:-1] + upper[:-1]


def _flood(seeds: list[int], px: list[int], grad: list[int], w: int, h: int, edge: float, floor: float) -> list[int]:
    seen = bytearray(w * h)
    stack = list(seeds)
    for p in stack:
        seen[p] = 1
    region = []
    while stack:
        p = stack.pop()
        region.append(p)
        y, x = divmod(p, w)
        for q in (p - 1 if x else -1, p + 1 if x + 1 < w else -1, p - w, p + w):
            if 0 <= q < w * h and not seen[q]:
                seen[q] = 1
                if grad[q] < edge and px[q] > floor:
                    stack.append(q)
    return region


def _bright_mask(gray: Image.Image) -> tuple[Image.Image, tuple[int, int, int, int]] | None:
    """Small mask of the paper (255) and its bounding box in small-image pixels, or None.

    Candidate areas are the brightest parts of the photo; each grows over everything that is not
    behind a sharp edge (a soft shadow does not stop it, the paper's own edge does). The paper is
    the candidate with the most printed text inside: a bright table corner has none."""
    raw = gray.copy()
    raw.thumbnail((_WORK, _WORK))
    raw = raw.filter(ImageFilter.GaussianBlur(0.7))
    # Lighten away the text (dark, thin), then smooth: the paper's own brightness.
    small = raw.filter(ImageFilter.MaxFilter(5)).filter(ImageFilter.MinFilter(3)).filter(ImageFilter.GaussianBlur(1))
    w, h = small.size
    area = w * h
    px = list(small.tobytes())
    ink = [1 if a - b > 22 else 0 for a, b in zip(px, raw.tobytes())]
    grad = _sobel(small)
    order = sorted(px)
    top = order[int(len(px) * 0.99)]
    surround = order[len(px) // 4]
    best = None
    tried: set[tuple[int, int, int, int]] = set()
    for share in (0.93, 0.85, 0.75):
        core = small.point(lambda p, t=int(top * share): 255 if p > t else 0).filter(ImageFilter.MinFilter(3))
        for count, box, pixels in sorted(_components(core), key=lambda c: -c[0])[:3]:
            if count < 0.005 * area or box in tried:
                continue
            tried.add(box)
            seed_mean = sum(px[p] for p in pixels) / count
            contrast = seed_mean - surround
            if contrast < 20:
                continue
            region = _flood(pixels, px, grad, w, h, max(16, contrast * 0.6), 0.3 * seed_mean)
            if not MIN_PAPER * area <= len(region) <= MAX_PAPER * area:
                continue
            text = sum(ink[p] for p in region)
            if text < 0.01 * len(region):
                continue                        # no print on it: a table or a wall, not a receipt
            if best is None or text > best[0]:
                best = (text, region)
    if best is None:
        return None
    clean = Image.new("L", small.size, 0)
    rows: dict[int, list[int]] = {}
    for p in best[1]:
        y, x = divmod(p, w)
        span = rows.setdefault(y, [x, x])
        span[0], span[1] = min(span[0], x), max(span[1], x)
    for y, (x0, x1) in rows.items():
        clean.paste(255, (x0, y, x1 + 1, y + 1))
    # The flood stops one pixel short of the edge: take that pixel back.
    # (and then trim a pixel all round, so no dark rim of table is left at the paper's edge).
    clean = clean.filter(ImageFilter.MaxFilter(3)).filter(ImageFilter.MinFilter(3))
    box = clean.getbbox()
    return (clean, box) if box else None


def _paper_mask(gray: Image.Image) -> tuple[Image.Image, tuple[int, int, int, int]] | None:
    """The receipt as the bright paper, kept only where there is print nearby.

    The bright area alone can spill onto a light table; print is looked for only on the paper
    found (so a table's grain cannot join up with it), and the paper far from any print is
    dropped. Where no bright paper stands out (a soft-edged receipt in a shadow, a dim photo), the
    block of print alone is used."""
    bright = _bright_mask(gray)
    if not bright:
        return _print_mask(gray)
    printed = _print_mask(gray, within=bright[0].filter(ImageFilter.MaxFilter(9)))
    if not printed:
        return bright
    both = ImageChops.darker(bright[0], printed[0].filter(ImageFilter.MaxFilter(15)))
    box = both.getbbox()
    return (both, box) if box else bright


def _line_score(small: Image.Image, angle: float) -> float:
    """How sharply text lines stand out at this rotation: variance of the row brightness."""
    turned = small.rotate(angle, resample=Image.BILINEAR, expand=False, fillcolor=255)
    rows = list(turned.resize((1, turned.height), Image.BOX).tobytes())
    mean = sum(rows) / len(rows)
    return sum((r - mean) ** 2 for r in rows) / len(rows)


def _ink(gray: Image.Image) -> Image.Image:
    """Dark text on white with the lighting evened out (shadows and paper edges removed)."""
    small = gray.copy()
    small.thumbnail((900, 900))
    background = small.filter(ImageFilter.MaxFilter(9)).filter(ImageFilter.GaussianBlur(4))
    ink = ImageChops.subtract(background, small)              # bright where text is
    return ImageOps.invert(ImageOps.autocontrast(ink, cutoff=1))


def _best_angle(ink: Image.Image) -> tuple[float, float]:
    """(score, tilt in degrees) at which the text lines stand out most, within 20 degrees."""
    score, angle = max((_line_score(ink, a / 2), a / 2) for a in range(-40, 41))
    return max((_line_score(ink, angle + d / 10), angle + d / 10) for d in range(-5, 6))


def _skew(gray: Image.Image) -> tuple[float, float, float]:
    """(tilt to undo as it lies, tilt to undo once turned a quarter, how much more the lines
    stand out turned than as it lies), measured on the ink only, on a square canvas so both
    directions are measured over the same length of line."""
    ink = _ink(gray)
    side = max(ink.size)
    square = Image.new("L", (side, side), 255)
    square.paste(ink, ((side - ink.width) // 2, (side - ink.height) // 2))
    upright_score, upright = _best_angle(square)
    across_score, across = _best_angle(square.transpose(Image.Transpose.ROTATE_90))
    return upright, across, across_score / max(upright_score, 1e-6)


def _good_words(image: Image.Image) -> int:
    """How many clear words a quick, small reading finds (letters and digits read with confidence)."""
    import pytesseract
    data = pytesseract.image_to_data(image, config="--psm 6", output_type=pytesseract.Output.DICT, timeout=6)
    return sum(1 for text, conf in zip(data["text"], data["conf"])
               if float(conf) >= 70 and sum(ch.isalnum() for ch in text) >= 3)


def _upside_down(image: Image.Image) -> bool:
    """Is the (upright or upside-down) receipt upside down?

    Tesseract's orientation check is used when it is sure of itself; on receipts it is often
    unsure and then wrong about as often as right, so an unsure answer is settled by reading a
    small copy both ways up and keeping the way that gives more clear words."""
    try:
        import pytesseract
        small = image.copy()
        small.thumbnail((1600, 1600))
        try:
            osd = pytesseract.image_to_osd(small, config="--psm 0 -c min_characters_to_try=10", timeout=8)
            fields = {k.strip(): v.strip() for k, v in (line.split(":", 1) for line in osd.splitlines() if ":" in line)}
            rotate = int(fields.get("Rotate", "0")) % 360
            if float(fields.get("Orientation confidence", "0")) >= 1.5 and rotate in (0, 180):
                return rotate == 180
        except Exception:  # orientation data missing, or too little text for it
            logger.info("photo_osd_unavailable")
        small.thumbnail((1100, 1100))
        upright = _good_words(small)
        flipped = _good_words(small.rotate(180))
        return flipped > max(upright * 1.3, upright + 3)
    except Exception:
        logger.info("photo_orientation_check_failed")
        return False


def _sideways(crop: Image.Image, upright: float, across: float, ratio: float, shape: float = 1.0) -> bool:
    """Does the text run up-down? Clear from the line measure alone when one direction stands
    out far more and the paper's shape does not say otherwise; otherwise settled by reading a
    small copy both ways and keeping the way that gives more clear words.

    `shape` is the paper's height over its width. A receipt is a long strip with its lines across
    it, so a tall strip is most likely upright and a wide one sideways. On a tall, narrow receipt
    the columns (prices on the right, a QR code) can stand out more than the lines themselves, and
    the line measure alone once turned a clean, upright receipt on its side."""
    disagrees = (ratio >= 2.0 and shape >= 1.5) or (ratio <= 0.5 and shape <= 1 / 1.5)
    if (ratio >= 2.0 or ratio <= 0.5) and not disagrees:
        return ratio >= 2.0
    try:
        small = crop.copy()
        small.thumbnail((1100, 1100))
        as_is = _good_words(small.rotate(upright, expand=True, fillcolor=255))
        turned = small.rotate(90, expand=True, fillcolor=255).rotate(across, expand=True, fillcolor=255)
        # Upside down after turning reads as badly as sideways, so try the other quarter too.
        turned_words = max(_good_words(turned), _good_words(turned.rotate(180)))
        return turned_words > max(as_is * 1.3, as_is + 3)
    except Exception:   # the quick reading failed or ran out of time (a busy server)
        logger.info("photo_sideways_check_failed")
        if disagrees:
            return shape < 1        # the paper's shape decides: a tall strip stays as it is
        if shape >= 1.3 and ratio < 2.5:
            return False            # a clearly tall paper with only a mild lean the other way
        return ratio > 1.3


def _box_area(box: tuple[int, int, int, int]) -> int:
    return max(0, box[2] - box[0]) * max(0, box[3] - box[1])


def _without_colour(rgb: Image.Image, gray: Image.Image, found):
    """A receipt held in a sunlit hand: the palm is as bright as the paper, so the paper found
    takes in the whole hand. Paper is nearly colourless and skin (or a wooden table) is not, so
    look again with strongly coloured areas counted as background, and use that only when it
    finds a clearly smaller paper that is still a real part of the picture (Whole Foods photo,
    2026-12-19). Otherwise the paper found before is kept."""
    try:
        colour = rgb.convert("HSV").getchannel("S").point(lambda p: 255 if p > 56 else 0)
        alt = _paper_mask(Image.composite(Image.new("L", gray.size, 0), gray, colour))
        if not alt or alt[0].size != found[0].size:
            return found
        frame = alt[0].width * alt[0].height
        a, f = alt[1], found[1]
        inside = (max(a[0], f[0]), max(a[1], f[1]), min(a[2], f[2]), min(a[3], f[3]))
        # Taking the hand away leaves the paper inside what was found before; a different area
        # (a receipt on a grey table, cast blue by the light) is never used instead.
        if _box_area(inside) < 0.9 * _box_area(a):
            return found
        if _box_area(a) < 0.7 * _box_area(f) and _box_area(a) >= 0.08 * frame:
            logger.info("photo_paper_without_colour")
            return alt
    except Exception:
        logger.exception("photo_colour_check_failed")
    return found


def _tighten(flat: Image.Image) -> Image.Image | None:
    """A receipt on a grainy table in a dark room: the paper found takes in a ring of table, and
    its grain confuses the check for which way the text runs (an upright receipt was turned on
    its side). With the light evened out the paper is plain white and the table speckled grey, so
    blurred they separate cleanly: an outline round the largest white area, or None when that
    takes away nothing much."""
    try:
        small = flat.resize((max(1, flat.width // 4), max(1, flat.height // 4)), Image.BILINEAR)
        small = small.filter(ImageFilter.GaussianBlur(3))
        threshold = _otsu(small.histogram())
        bw = small.point(lambda p: 255 if p > threshold else 0)
        bw = bw.filter(ImageFilter.MinFilter(5)).filter(ImageFilter.MaxFilter(5))
        found = _components(bw)
        if not found:
            return None
        count, _box, pixels = max(found, key=lambda c: c[0])
        area = small.width * small.height
        if count < 0.25 * area:
            return None
        outline = _hull([(p % small.width, p // small.width) for p in pixels])
        shape = Image.new("L", small.size, 0)
        ImageDraw.Draw(shape).polygon(outline, fill=255)
        if sum(1 for v in shape.tobytes() if v) > 0.9 * area:
            return None
        shape = shape.filter(ImageFilter.MaxFilter(3))      # a little margin round the paper
        return shape.resize(flat.size, Image.BILINEAR).point(lambda p: 255 if p > 64 else 0)
    except Exception:
        logger.exception("photo_tighten_failed")
        return None


def prepare_photo(image: Image.Image) -> Prepared:
    """Crop to the receipt, straighten it and turn it upright. Never raises; on any doubt the
    image is returned unchanged."""
    try:
        rgb = image.convert("RGB")
        gray = ImageOps.grayscale(rgb)
        found = _paper_mask(gray)
        if not found:
            return Prepared(image)
        found = _without_colour(rgb, gray, found)
        mask_small, box = found
        sx, sy = gray.width / mask_small.width, gray.height / mask_small.height
        pad = 6
        x0, y0 = max(0, int((box[0] - pad) * sx)), max(0, int((box[1] - pad) * sy))
        x1, y1 = min(gray.width, int((box[2] + pad) * sx)), min(gray.height, int((box[3] + pad) * sy))
        mask = mask_small.resize(gray.size, Image.BILINEAR)
        mask = mask.filter(ImageFilter.GaussianBlur(2)).point(lambda p: 255 if p > 64 else 0)
        # Like a scanner app: even out the light first, so the result is dark print on plain white
        # (a shadow left in makes the OCR engine see thousands of false shapes, and slowly), then
        # paint everything off the paper white.
        from app.photo import flatten_lighting
        flat = flatten_lighting(gray.crop((x0, y0, x1, y1)))
        crop = Image.new("L", flat.size, 255)
        keep = mask.crop((x0, y0, x1, y1))
        crop.paste(flat, (0, 0), keep)
        # Which way the text runs is judged on the paper alone (table grain left out); the copy
        # that is read keeps everything the paper mask found, exactly as before.
        judge = crop
        shape = (y1 - y0) / max(1, x1 - x0)
        tight = _tighten(flat)
        if tight is not None:
            outline = tight.getbbox()
            if outline:
                shape = (outline[3] - outline[1]) / max(1, outline[2] - outline[0])
            judge = Image.new("L", flat.size, 255)
            judge.paste(flat, (0, 0), ImageChops.multiply(keep, tight))
        prepared = Prepared(crop, cropped=True)
        upright, across, ratio = _skew(crop)
        if judge is not crop:
            ratio = _skew(judge)[2]      # only the which-way measure; the tilt comes from the whole crop
        if _sideways(judge, upright, across, ratio, shape):
            crop = crop.rotate(90, expand=True, fillcolor=255)
            angle = across
            prepared.turned = 90
        else:
            angle = upright
        if abs(angle) >= 0.7:
            crop = crop.rotate(angle, resample=Image.BICUBIC, expand=True, fillcolor=255)
            prepared.angle = angle
        if _upside_down(crop):
            crop = crop.rotate(180, expand=True)
            prepared.turned = (prepared.turned + 180) % 360
        prepared.image = crop
        prepared.notes.append(f"photo cropped to the receipt, tilt {angle:.1f} deg, turned {prepared.turned}")
        return prepared
    except Exception:
        logger.exception("photo_prepare_failed")
        return Prepared(image)
