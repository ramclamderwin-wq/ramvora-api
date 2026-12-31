"""QA report v2, section 7: two customers uploading PDFs at once crashed the whole server
(PDFium is not thread-safe: "free(): unaligned chunk detected", general protection fault).

The stress runs in a child process so that a crash fails this test instead of killing pytest.
"""
from __future__ import annotations

import subprocess
import sys
import textwrap
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]

STRESS = textwrap.dedent(r"""
    import io, concurrent.futures as cf
    from reportlab.pdfgen import canvas
    import app.main as main

    def pdf(pages, lines):
        buf = io.BytesIO(); c = canvas.Canvas(buf)
        for p in range(pages):
            for i in range(lines):
                c.drawString(40, 800 - i * 14, f"Acme Supplies LLC  Invoice No: INV-{p}-{i}  Widget {i}  Total: USD {i}.50")
            c.showPage()
        c.save(); return buf.getvalue()

    docs = [pdf(1, 10), pdf(3, 40), pdf(8, 55), pdf(2, 5), pdf(5, 30)]
    demo = sorted((main.Path(main.__file__).resolve().parents[1] / "demo" / "invoices").glob("*.pdf"))
    docs += [p.read_bytes() for p in demo]

    def work(i):
        data = docs[i % len(docs)]
        n = main._preflight_page_count(data, ".pdf")
        text, ocr, pages = main._extract_pdf(data)
        assert pages == n and text
        return pages

    with cf.ThreadPoolExecutor(8) as ex:
        total = sum(ex.map(work, range(400)))
    print("OK", total)
""")


def test_parallel_pdf_reading_does_not_crash_the_process():
    proc = subprocess.run([sys.executable, "-c", STRESS], cwd=ROOT, capture_output=True, text=True, timeout=300)
    assert proc.returncode == 0, f"exit {proc.returncode}\n{proc.stdout[-500:]}\n{proc.stderr[-1500:]}"
    assert proc.stdout.startswith("OK")
