"""iPhone photos are HEIC files. A tester's receipt photo was refused ("Upload a PDF, PNG, JPG,
WEBP, TIFF, or BMP file", 2026-12-17). A HEIC upload is now turned into a JPEG as it arrives and
read like any other photo; the kept original is that JPEG, so every browser can show it."""
from __future__ import annotations

import io
from pathlib import Path

import pillow_heif
from PIL import Image

from tests.test_api import _auth_headers, client  # noqa: F401 (fixture)
from tests.test_web_app import env, register  # noqa: F401 (fixture)

TEXT = """ACME IMAGE SUPPLIES
Invoice No: HEIC-7
Date: 2026-11-20
Currency: USD
Subtotal: 20.00
Tax: 1.60
Total: 21.60"""


def heic_bytes(size=(320, 160)) -> bytes:
    pillow_heif.register_heif_opener()
    out = io.BytesIO()
    Image.new("RGB", size, "white").save(out, format="HEIF")
    return out.getvalue()


def test_the_api_reads_an_iphone_heic_photo(client, monkeypatch):  # noqa: F811
    seen = []
    monkeypatch.setattr("app.main._ocr_image", lambda image: seen.append(image.size) or TEXT)
    r = client.post("/v1/extract-file", headers=_auth_headers("heic"),
                    files={"file": ("IMG_6184.HEIC", heic_bytes(), "image/heic")})
    assert r.status_code == 200, r.text
    body = r.json()
    assert body["fields"]["invoice_number"] == "HEIC-7" and body["fields"]["total"] == "21.60"
    assert body["source"]["type"] == "image"
    assert seen and seen[0] == (320, 160)


def test_the_website_reads_a_heic_photo_and_keeps_it_as_a_jpeg(env, monkeypatch):  # noqa: F811
    monkeypatch.setattr("app.main._ocr_image", lambda image: TEXT)
    c = register(env)
    r = c.post("/web/api/invoices", files={"file": ("IMG_6184.heic", heic_bytes(), "image/heic")})
    assert r.status_code == 200, r.text
    doc = r.json()
    assert doc["status"] == "done" and doc["total"] == "21.60"
    assert doc["original"]["type"] == "image/jpeg"
    original = c.get(f"/web/api/invoices/{doc['id']}/original")
    assert original.status_code == 200 and original.content[:3] == b"\xff\xd8\xff"     # a JPEG
    assert c.get(f"/web/api/invoices/{doc['id']}/preview").status_code == 200


def test_a_broken_heic_file_gets_a_clear_message(client):  # noqa: F811
    r = client.post("/v1/extract-file", headers=_auth_headers("heic-bad"),
                    files={"file": ("IMG_1.heic", b"not really a photo", "image/heic")})
    assert r.status_code == 415
    assert "HEIC" in r.json()["detail"] or "HEIC" in r.text


def test_the_upload_box_offers_heic_files():
    page = Path("app/static/app.html").read_text()
    assert ".heic,.heif" in page and "HEIC (iPhone)" in page
