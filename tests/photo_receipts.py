"""Turn a made-up receipt (tests/invoice_layouts.py) into what a phone photo of it looks like.

Pillow only, deterministic per seed. A photo is: the receipt lying on a darker table, filling part
of the frame, tilted, seen slightly at an angle (perspective), lit unevenly with a soft shadow,
faded thermal print, a little out of focus, saved as a JPEG. Levels:

    good      small tilt, soft light, sharp
    typical   4-8 degree tilt, a shadow across it, faded print, slight blur
    hard      up to 12 degrees, strong shadow, blur, WhatsApp-size image, heavy JPEG
    sideways  a typical photo turned 90 degrees with no rotation tag (phone held sideways)
"""
from __future__ import annotations

import io
import math
import random

import pypdfium2 as pdfium
from PIL import Image, ImageChops, ImageDraw, ImageFilter, ImageOps

LEVELS = ("good", "typical", "hard", "sideways")


def _solve(a: list[list[float]], b: list[float]) -> list[float]:
    """Gaussian elimination for the 8x8 perspective system."""
    n = len(b)
    m = [row[:] + [b[i]] for i, row in enumerate(a)]
    for col in range(n):
        piv = max(range(col, n), key=lambda r: abs(m[r][col]))
        m[col], m[piv] = m[piv], m[col]
        for r in range(n):
            if r != col and m[r][col]:
                f = m[r][col] / m[col][col]
                m[r] = [x - f * y for x, y in zip(m[r], m[col])]
    return [m[i][n] / m[i][i] for i in range(n)]


def _perspective_coeffs(dst, src):
    """Coefficients mapping output (dst) points back to input (src) points, as PIL expects."""
    a, b = [], []
    for (x, y), (u, v) in zip(dst, src):
        a.append([x, y, 1, 0, 0, 0, -u * x, -u * y]); b.append(u)
        a.append([0, 0, 0, x, y, 1, -v * x, -v * y]); b.append(v)
    return _solve(a, b)


def _render(pdf: bytes, dpi: int = 300) -> Image.Image:
    page = pdfium.PdfDocument(pdf)[0]
    return page.render(scale=dpi / 72).to_pil().convert("L")


def photo(pdf: bytes, level: str = "typical", seed: int = 0) -> bytes:
    rnd = random.Random(f"{level}-{seed}")
    hard = level == "hard"
    receipt = _render(pdf)
    # A till receipt is torn off below the last line: keep the printed part plus a margin.
    box = ImageOps.invert(receipt).getbbox()
    if box:
        receipt = receipt.crop((0, 0, receipt.width, min(receipt.height, box[3] + 90)))
    # Faded thermal print: ink is dark grey, not black; paper is off-white.
    ink = {"good": 40, "typical": 75, "hard": 95, "sideways": 70}[level]
    paper = rnd.randint(228, 246)
    receipt = receipt.point(lambda p: int(ink + (paper - ink) * p / 255))

    # Lay it on a table: the receipt fills 45-70% of the frame width.
    fill = rnd.uniform(0.45, 0.7) if level != "hard" else rnd.uniform(0.38, 0.5)
    fw = int(receipt.width / fill)
    fh = max(int(fw * 4 / 3), int(receipt.height * 1.12))
    table = rnd.choice([(92, 70, 52), (60, 60, 64), (150, 140, 120), (35, 38, 45)])
    frame = Image.new("RGB", (fw, fh), table)
    # A little texture on the table.
    nw, nh = fw // 8, fh // 8          # table grain, from the seeded generator so a photo is repeatable
    grain = bytes(max(0, min(255, int(rnd.gauss(128, 18)))) for _ in range(nw * nh))
    noise = Image.frombytes("L", (nw, nh), grain).resize((fw, fh)).convert("RGB")
    frame = ImageChops.add(frame, noise, scale=1.0, offset=-60)

    # Tilt and perspective: where the receipt's corners land in the frame.
    angle = {"good": rnd.uniform(-2.5, 2.5), "typical": rnd.choice([-1, 1]) * rnd.uniform(4, 8),
             "hard": rnd.choice([-1, 1]) * rnd.uniform(8, 12), "sideways": rnd.uniform(-5, 5)}[level]
    keystone = {"good": 0.01, "typical": 0.04, "hard": 0.07, "sideways": 0.03}[level]
    w, h = receipt.size
    cx, cy = fw / 2 + rnd.uniform(-0.05, 0.05) * fw, fh / 2 + rnd.uniform(-0.03, 0.03) * fh
    t = math.radians(angle)
    corners = []
    for (x, y) in ((-w / 2, -h / 2), (w / 2, -h / 2), (w / 2, h / 2), (-w / 2, h / 2)):
        # The top edge is further from the camera: slightly narrower (keystone).
        squeeze = 1 - keystone if y < 0 else 1 + keystone / 2
        x2 = x * squeeze
        corners.append((cx + x2 * math.cos(t) - y * math.sin(t), cy + x2 * math.sin(t) + y * math.cos(t)))
    src = [(0, 0), (w, 0), (w, h), (0, h)]
    coeffs = _perspective_coeffs(corners, src)
    warped = receipt.convert("RGB").transform((fw, fh), Image.PERSPECTIVE, coeffs, Image.BICUBIC)
    mask = Image.new("L", (w, h), 255).transform((fw, fh), Image.PERSPECTIVE, coeffs, Image.BICUBIC)
    frame.paste(warped, (0, 0), mask)

    # Uneven light: a gradient across the frame and a soft shadow (the phone or a hand).
    # A gradient in any direction, without the corners that rotating it would leave.
    light = Image.linear_gradient("L").rotate(rnd.uniform(0, 360), expand=True, resample=Image.BILINEAR)
    side = int(256 / 2 ** 0.5)
    left = (light.width - side) // 2
    light = light.crop((left, left, left + side, left + side)).resize((fw, fh), Image.BILINEAR)
    low = {"good": 200, "typical": 150, "hard": 105, "sideways": 150}[level]
    light = light.point(lambda p: int(low + (255 - low) * p / 255))
    if level != "good":
        shadow = Image.new("L", (fw, fh), 255)
        d = ImageDraw.Draw(shadow)
        sx, sy = rnd.uniform(0.1, 0.9) * fw, rnd.uniform(0.1, 0.9) * fh
        r = rnd.uniform(0.25, 0.45) * fw
        d.ellipse((sx - r, sy - r * 1.6, sx + r, sy + r * 1.6), fill=150 if level == "typical" else 115)
        shadow = shadow.filter(ImageFilter.GaussianBlur(fw / 18))
        light = ImageChops.multiply(light, shadow)
    frame = ImageChops.multiply(frame, Image.merge("RGB", (light, light, light)))
    # Warm indoor light.
    r_, g_, b_ = frame.split()
    frame = Image.merge("RGB", (r_, g_.point(lambda p: int(p * 0.97)), b_.point(lambda p: int(p * 0.9))))

    blur = {"good": 0.4, "typical": 1.0, "hard": 1.6, "sideways": 1.0}[level]
    frame = frame.filter(ImageFilter.GaussianBlur(blur))
    # Phone camera size, or a WhatsApp-compressed copy.
    target = 1600 if hard else rnd.choice([3024, 2268])
    scale = target / max(frame.size)
    frame = frame.resize((int(frame.width * scale), int(frame.height * scale)), Image.LANCZOS)
    if level == "sideways":
        frame = frame.rotate(rnd.choice([90, 270]), expand=True)
    out = io.BytesIO()
    frame.save(out, "JPEG", quality={"good": 90, "typical": 80, "hard": 62, "sideways": 80}[level])
    return out.getvalue()
