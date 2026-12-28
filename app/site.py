"""RAMVORA website: every page is generated from the product registry.

No product name is written in this file. Home grid, Products menu, product pages,
pricing, docs navigation and the dashboard all read app/products/products.yaml.
Pages are server-rendered HTML (no build step); user text is always escaped.
"""
from __future__ import annotations

import html
import json
import os
import re
from functools import lru_cache
from pathlib import Path
from typing import Any

from fastapi import APIRouter, Request
from fastapi.responses import FileResponse, HTMLResponse, JSONResponse

from app.markdown_lite import render as render_markdown
from app.products import Product, all_products, get_product, visible_products

router = APIRouter(include_in_schema=False)
_CONTENT = Path(__file__).parent / "content" / "docs"
_STATIC = Path(__file__).parent / "static"
SUPPORT_EMAIL = "support@ramvora.io"

WORDMARK = """<svg class="wordmark" viewBox="-4 -5 321 50" role="img" aria-label="RAMVORA"><title>RAMVORA</title><defs><clipPath id="rv-cap-dash"><rect x="-10" y="0" width="333" height="40"/></clipPath></defs><g fill="none" stroke="#FFFFFF" stroke-width="5" stroke-linejoin="miter" stroke-miterlimit="10"><path clip-path="url(#rv-cap-dash)" d="M2.5,45V2.5H17A9.5,9.5 0 0 1 17,21.5H2.5M14,21.5L34.32432432432432,45 M43.5625,45L61.0,-1.2L78.4375,45 M90.5,45V-2L108.0,25L125.5,-2V45 M138.5625,-5L156.0,41.2L173.4375,-5 M237.5,45V2.5H252A9.5,9.5 0 0 1 252,21.5H237.5M249,21.5L269.3243243243243,45 M278.5625,45L296.0,-1.2L313.4375,45"/><path d="M204.0,1.9A18.5,18.1 0 1 0 204.01,1.9Z"/></g></svg>"""
FAVICON = "data:image/svg+xml,%3Csvg%20xmlns%3D%22http://www.w3.org/2000/svg%22%20viewBox%3D%220%200%2064%2064%22%20role%3D%22img%22%20aria-label%3D%22RAMVORA%22%3E%3Ctitle%3ERAMVORA%3C/title%3E%3Cdefs%3E%3CclipPath%20id%3D%22rv-mark%22%3E%3Crect%20x%3D%220%22%20y%3D%2215.5%22%20width%3D%2264%22%20height%3D%2230.5%22/%3E%3C/clipPath%3E%3C/defs%3E%3Crect%20width%3D%2264%22%20height%3D%2264%22%20rx%3D%2214%22%20fill%3D%22%230B1220%22/%3E%3Cpath%20clip-path%3D%22url%28%23rv-mark%29%22%20d%3D%22M21%2C50V18H34A7%2C7%200%200%201%2034%2C32H21M30%2C32L44.6%2C50%22%20fill%3D%22none%22%20stroke%3D%22%23FFFFFF%22%20stroke-width%3D%225%22%20stroke-linejoin%3D%22miter%22/%3E%3Crect%20x%3D%2244%22%20y%3D%2214%22%20width%3D%226%22%20height%3D%226%22%20fill%3D%22%232F5BFF%22/%3E%3C/svg%3E"

# Icon names a registry entry may use (design assets, not product names).
ICONS = {
    "receipt": '<path d="M6 3h12v18l-3-2-3 2-3-2-3 2z"/><path d="M9 8h6M9 12h6M9 16h4"/>',
    "trending-up": '<path d="M3 17l6-6 4 4 8-8"/><path d="M15 7h6v6"/>',
    "folder": '<path d="M3 6h6l2 2h10v11H3z"/>',
    "book": '<path d="M5 4h11a3 3 0 0 1 3 3v13H8a3 3 0 0 1-3-3z"/><path d="M5 17a3 3 0 0 1 3-3h11"/>',
    "bank": '<path d="M3 10l9-6 9 6"/><path d="M5 10v8M9 10v8M15 10v8M19 10v8M3 20h18"/>',
    "box": '<path d="M3 7l9-4 9 4v10l-9 4-9-4z"/><path d="M3 7l9 4 9-4M12 11v10"/>',
}
STATUS_LABEL = {"beta": "Beta", "coming_soon": "Coming soon", "live": ""}

CSS = """
:root{--ink:#0B1220;--slate:#1B2533;--steel:#5E6B7D;--mist:#F4F6F9;--line:#E3E7EE;--white:#fff;
--accent:#2F5BFF;--accent-ink:#1E40D8;--gold:#C8A55A;--ok:#137A4B;--warn:#9A5B00;
--sans:Inter,"SF Pro Display","Segoe UI Variable","Segoe UI",-apple-system,system-ui,Roboto,Arial,sans-serif;
--mono:ui-monospace,"SF Mono",Menlo,Consolas,monospace}
*{box-sizing:border-box}html{-webkit-text-size-adjust:100%}
body{margin:0;font-family:var(--sans);color:var(--slate);background:var(--mist);-webkit-font-smoothing:antialiased;line-height:1.55}
a{color:var(--accent-ink)}img,svg{max-width:100%}
.inner{max-width:1080px;margin:0 auto;padding:0 20px}
.topbar{background:var(--ink);color:#fff;position:relative;z-index:5}
.topbar .inner{display:flex;align-items:center;justify-content:space-between;gap:16px;min-height:64px}
.brand{display:flex;align-items:center}.wordmark{height:20px;width:auto;display:block}
.nav{display:flex;align-items:center;gap:4px;flex-wrap:nowrap}
.nav a,.nav summary{color:#C9D2DE;text-decoration:none;font-size:14px;font-weight:550;padding:8px 10px;border-radius:8px;cursor:pointer;list-style:none;white-space:nowrap}
.nav a:hover,.nav summary:hover,.nav a[aria-current=page]{color:#fff;background:#ffffff14}
.nav summary::-webkit-details-marker{display:none}
.nav details{position:relative}
.menu{position:absolute;right:0;top:44px;background:#fff;border:1px solid var(--line);border-radius:12px;box-shadow:0 18px 40px #0b122026;padding:8px;min-width:280px}
.menu a{display:flex;gap:12px;align-items:flex-start;color:var(--slate);padding:10px;border-radius:8px;white-space:normal}
.menu a:hover{background:var(--mist);color:var(--ink)}
.menu small{display:block;color:var(--steel);font-size:12.5px;font-weight:400}
.nav .cta{background:var(--accent);color:#fff}.nav .cta:hover{background:var(--accent-ink)}
.hero{background:var(--ink);color:#fff;padding:56px 0 64px}
.eyebrow{font-size:12px;font-weight:650;letter-spacing:.2em;text-transform:uppercase;color:var(--gold);margin:0 0 12px}
.hero h1{font-size:44px;line-height:1.08;letter-spacing:-.025em;margin:0 0 14px;max-width:760px}
.hero p.lead{color:#C3CBD7;font-size:18px;max-width:640px;margin:0}
.hero p.lead a{color:#fff;font-weight:600}
.hero .actions{margin-top:26px;display:flex;gap:10px;flex-wrap:wrap}
.hero .signin-line{margin:16px 0 0;color:#C3CBD7;font-size:15px}.hero .signin-line a{color:#fff;font-weight:600}
.btn{display:inline-block;font:inherit;font-size:15px;font-weight:600;border-radius:10px;padding:11px 18px;border:1px solid transparent;cursor:pointer;text-decoration:none;background:var(--ink);color:#fff}
.btn.primary{background:var(--accent)}.btn.primary:hover{background:var(--accent-ink)}
.btn.ghost{background:transparent;color:#fff;border-color:#ffffff40}.btn.ghost:hover{background:#ffffff14}
.btn.light{background:#fff;color:var(--ink);border-color:var(--line)}.btn.light:hover{background:var(--mist)}
.btn:disabled{opacity:.55;cursor:default}
main{padding:40px 0 56px}
.section-title{font-size:13px;font-weight:650;letter-spacing:.14em;text-transform:uppercase;color:var(--steel);margin:0 0 14px}
h2{font-size:26px;letter-spacing:-.015em;color:var(--ink);margin:0 0 8px}
.grid{display:grid;grid-template-columns:repeat(auto-fill,minmax(300px,1fr));gap:16px}
.card{background:#fff;border:1px solid var(--line);border-radius:14px;padding:24px;box-shadow:0 1px 2px #0b12200a}
.product-card{display:flex;flex-direction:column;gap:10px;text-decoration:none;color:inherit;transition:border-color .15s,box-shadow .15s}
a.product-card:hover{border-color:#B9C6FF;box-shadow:0 10px 30px #2f5bff14}
.product-card h3{font-size:19px;margin:0;color:var(--ink);display:flex;gap:8px;align-items:center;flex-wrap:wrap}
.product-card p{margin:0;color:var(--steel)}
.product-card .more{margin-top:auto;font-weight:600;color:var(--accent-ink);font-size:14px}
.icon{width:40px;height:40px;border-radius:10px;background:#EEF2FF;display:grid;place-items:center;flex:none}
.icon svg{width:22px;height:22px;stroke:var(--accent);fill:none;stroke-width:1.8;stroke-linecap:round;stroke-linejoin:round}
.badge{font-size:11.5px;font-weight:650;letter-spacing:.04em;padding:3px 8px;border-radius:999px;background:#FFF4DE;color:var(--warn);white-space:nowrap}
.badge.beta{background:#EAF0FF;color:var(--accent-ink)}
.muted{color:var(--steel)}
.split{display:grid;grid-template-columns:minmax(0,1.25fr) minmax(0,1fr);gap:24px;align-items:start}.split>*,.docs>*{min-width:0}.stack{display:grid;gap:16px;grid-template-columns:minmax(0,1fr)}
ul.ticks{list-style:none;padding:0;margin:12px 0 0}ul.ticks li{padding-left:26px;position:relative;margin:8px 0}
ul.ticks li:before{content:"";position:absolute;left:4px;top:7px;width:10px;height:6px;border-left:2px solid var(--ok);border-bottom:2px solid var(--ok);transform:rotate(-45deg)}
pre{background:var(--ink);color:#DCE3EE;font-family:var(--mono);font-size:13px;padding:16px;border-radius:10px;overflow:auto;margin:10px 0;white-space:pre}
code{font-family:var(--mono);font-size:.92em;background:#EEF1F6;padding:1px 5px;border-radius:5px}pre code{background:none;padding:0}
.plans{display:grid;grid-template-columns:repeat(auto-fit,minmax(200px,1fr));gap:12px;margin-top:14px}
.plan{border:1px solid var(--line);border-radius:12px;padding:18px;background:var(--mist)}
.plan .price{font-size:28px;font-weight:700;color:var(--ink);letter-spacing:-.02em}.plan .price small{font-size:14px;color:var(--steel);font-weight:500}
.plan .btn{width:100%;margin-top:12px}
form.inline{display:flex;gap:10px;flex-wrap:wrap;margin-top:12px}
input,select,textarea{font:inherit;font-size:15px;border-radius:10px;padding:11px 13px;border:1px solid #CDD4DE;background:#fff;color:var(--slate);min-width:0}
form.inline input{flex:1 1 220px}
.status{margin-top:10px;font-size:14px;color:var(--steel);min-height:1.2em}
.docs{display:grid;grid-template-columns:230px minmax(0,1fr);gap:28px;align-items:start}
.docs nav{position:sticky;top:16px;font-size:14px}
.docs nav a{display:block;padding:6px 10px;border-radius:8px;text-decoration:none;color:var(--slate)}
.docs nav a:hover,.docs nav a[aria-current=page]{background:#fff;color:var(--ink)}
.docs nav .group{font-size:11.5px;letter-spacing:.14em;text-transform:uppercase;color:var(--steel);margin:16px 10px 6px}
.prose h2{font-size:24px;margin:28px 0 8px}.prose h2:first-child{margin-top:0}.prose h3{font-size:18px;margin:22px 0 6px;color:var(--ink)}
.prose p,.prose li{max-width:72ch}
.table{overflow-x:auto}table{border-collapse:collapse;width:100%;font-size:14px;margin:10px 0;background:#fff}
th,td{border:1px solid var(--line);padding:8px 10px;text-align:left;vertical-align:top}th{background:var(--mist)}
.note{border-left:3px solid var(--gold);background:#FFFBF1;padding:10px 14px;border-radius:0 8px 8px 0;margin:12px 0}
.endpoint{display:flex;gap:10px;align-items:baseline;border-bottom:1px solid var(--line);padding:9px 0;flex-wrap:wrap}
.method{font-family:var(--mono);font-size:12px;font-weight:700;padding:2px 7px;border-radius:6px;background:#EAF0FF;color:var(--accent-ink)}
.method.get{background:#E6F6EE;color:var(--ok)}
footer{border-top:1px solid var(--line);background:#fff}
footer .inner{display:flex;justify-content:space-between;gap:20px;flex-wrap:wrap;padding:26px 20px;font-size:14px;color:var(--steel)}
footer a{color:var(--steel);margin-right:14px}
@media (max-width:820px){.split,.docs{grid-template-columns:1fr}.docs nav{position:static}.hero h1{font-size:32px}.hero{padding:40px 0 44px}}
@media (max-width:560px){.nav a.hide-sm{display:none}.nav a,.nav summary{padding:7px 7px;font-size:13.5px}.wordmark{height:16px}.menu{position:fixed;left:16px;right:16px;top:60px;min-width:0}}
"""


def esc(value: Any) -> str:
    return html.escape("" if value is None else str(value))


def statements_on() -> bool:
    """Bank statements are only advertised while the reader is switched on (BANK_STATEMENTS=on)."""
    from app import bank_statements
    return bank_statements.enabled()


STATEMENTS_NAME = "RAMVORA Bank Statements"
STATEMENTS_TAGLINE = "Turn bank statements into clean transaction lists."


def statements_card() -> str:
    return (f'<a class="card product-card" href="/bank-statements">{icon("bank")}'
            f'<h3>{STATEMENTS_NAME}</h3><p>{STATEMENTS_TAGLINE}</p><span class="more">Learn more &rarr;</span></a>')


def icon(name: str) -> str:
    return f'<span class="icon"><svg viewBox="0 0 24 24" aria-hidden="true">{ICONS.get(name, ICONS["box"])}</svg></span>'


def badge(product: Product) -> str:
    label = STATUS_LABEL.get(product.status, "")
    return f'<span class="badge {esc(product.status)}">{esc(label)}</span>' if label else ""


PREVIEW_DESCRIPTION = ("Read invoices and bank statements in seconds. Clean data back, anything uncertain "
                       "flagged for a person to check.")


def public_base_url() -> str:
    """The public site address for absolute links (APP_BASE_URL, else https://ramvora.io)."""
    value = os.getenv("APP_BASE_URL", "").strip().rstrip("/")
    return value if value.startswith(("https://", "http://")) else "https://ramvora.io"


def _preview_tags(title: str, description: str) -> str:
    """Open Graph and Twitter card tags, so a shared link previews cleanly (LinkedIn, Slack, X)."""
    base = public_base_url()
    text = description if description != title else PREVIEW_DESCRIPTION
    return (f'<meta property="og:type" content="website"><meta property="og:site_name" content="RAMVORA">'
            f'<meta property="og:title" content="{esc(title)}"><meta property="og:description" content="{esc(text)}">'
            f'<meta property="og:image" content="{base}/og-image.png"><meta property="og:image:width" content="1200">'
            f'<meta property="og:image:height" content="630"><meta property="og:image:alt" content="RAMVORA: invoices and bank statements, read for you">'
            f'<meta name="twitter:card" content="summary_large_image"><meta name="twitter:title" content="{esc(title)}">'
            f'<meta name="twitter:description" content="{esc(text)}"><meta name="twitter:image" content="{base}/og-image.png">'
            + _search_verification_tag())


def _search_verification_tag() -> str:
    """Google Search Console ownership check, when GOOGLE_SITE_VERIFICATION is set (the code from
    the "HTML tag" method; not a secret). Lets the owner verify without touching DNS."""
    code = "".join(ch for ch in os.getenv("GOOGLE_SITE_VERIFICATION", "") if ch.isalnum() or ch in "-_")[:100]
    return f'<meta name="google-site-verification" content="{code}">' if code else ""


# Pages search engines should list. The signed-in app, owner page and API are left out.
def public_paths() -> list[str]:
    paths = ["/", "/pricing", "/sample", "/for-accountants-bookkeepers", "/faq", "/docs", "/signup",
             "/legal/terms", "/legal/privacy"]
    if statements_on():
        paths.insert(2, "/bank-statements")
    paths += [f"/products/{p.id}" for p in visible_products() if p.status == "live"]   # not waitlist ones
    paths += [f"/docs/{p.docs_slug}" for p in visible_products() if p.status == "live" and p.docs_slug]
    if statements_on():
        paths.append("/docs/bank-statements")
    return list(dict.fromkeys(paths))


# Search Console 2026-12-16 ("Duplicate without user-selected canonical" on /login, /app listed although
# blocked): sign-in, the signed-in app, the API and coming-soon products are kept out of search with
# noindex (robots.txt alone stops crawling, not listing, and Google can't see a noindex it may not crawl).
_NOINDEX = re.compile(r"^/(?:login|forgot-password|verify|reset-password|app|dashboard|owner|docs/oauth2-redirect|docs/reference|docs/redoc|openapi\.json"
                      r"|sample-invoice\.(?:pdf|png)|sample-bank-statement\.(?:pdf|png))/?$|^/(?:web/api|v1|admin)/")


def noindex_path(path: str) -> bool:
    if _NOINDEX.search(path):
        return True
    for p in visible_products():                         # a waitlist product must not look live in search
        if p.status != "live" and path.rstrip("/") in (f"/products/{p.id}", f"/docs/{p.docs_slug}"):
            return True
    return False


def head_tags(path: str) -> str:
    """Tags added to a page's <head>: noindex for private or coming-soon pages, else its one canonical address."""
    if noindex_path(path):
        return '<meta name="robots" content="noindex">'
    clean = path.rstrip("/") or "/"          # the same form as sitemap.xml: https://ramvora.io/ and https://ramvora.io/pricing
    return f'<link rel="canonical" href="{esc(public_base_url() + clean)}">'


@router.get("/robots.txt", include_in_schema=False)
def robots_txt():
    from fastapi.responses import PlainTextResponse
    body = ("User-agent: *\nAllow: /\nDisallow: /owner\nDisallow: /web/api/\nDisallow: /v1/\n"
            "Disallow: /dashboard\nDisallow: /verify\nDisallow: /reset-password\n"
            f"\nSitemap: {public_base_url()}/sitemap.xml\n")
    return PlainTextResponse(body, headers={"Cache-Control": "public, max-age=300"})   # changes reach crawlers quickly


@router.get("/sitemap.xml", include_in_schema=False)
def sitemap_xml():
    from fastapi.responses import Response
    base = public_base_url()
    urls = "".join(f"<url><loc>{html.escape(base + p)}</loc></url>" for p in public_paths())
    xml = f'<?xml version="1.0" encoding="UTF-8"?><urlset xmlns="http://www.sitemaps.org/schemas/sitemap/0.9">{urls}</urlset>'
    return Response(xml, media_type="application/xml", headers={"Cache-Control": "public, max-age=300"})


@router.get("/sample-invoice.pdf", include_in_schema=False)
def sample_invoice():
    """A made-up invoice (demo/invoices/demo-001) for the app's "Try a sample invoice" button."""
    return FileResponse(Path(__file__).parent / "static" / "sample-invoice.pdf", media_type="application/pdf",
                        headers={"Cache-Control": "public, max-age=86400"})


@router.get("/sample-invoice.png", include_in_schema=False)
def sample_invoice_image():
    response = FileResponse(Path(__file__).parent / "static" / "sample-invoice.png", media_type="image/png")
    response.headers["Cache-Control"] = "public, max-age=86400"
    return response


@lru_cache(maxsize=1)
def _sample_result() -> dict[str, Any]:
    """What RAMVORA reads from the made-up sample invoice, worked out by the real reader (not typed in)."""
    import pypdfium2 as pdfium
    from app.web import _web_result
    doc = pdfium.PdfDocument(str(Path(__file__).parent / "static" / "sample-invoice.pdf"))
    try:
        text = "\n".join(doc[i].get_textpage().get_text_range() for i in range(len(doc)))
    finally:
        doc.close()
    result = _web_result(text)
    result.pop("bill_to", None)
    return result


@router.get("/sample-bank-statement.pdf", include_in_schema=False)
def sample_statement_pdf():
    return FileResponse(_STATIC / "sample-bank-statement.pdf", media_type="application/pdf",
                        filename="sample-bank-statement.pdf")


@router.get("/sample-bank-statement.png", include_in_schema=False)
def sample_statement_image():
    response = FileResponse(_STATIC / "sample-bank-statement.png", media_type="image/png")
    response.headers["Cache-Control"] = "public, max-age=86400"
    return response


@lru_cache(maxsize=1)
def _sample_statement() -> dict[str, Any]:
    """What RAMVORA reads from the made-up sample statement, by the real statement reader (not typed in)."""
    from app import bank_statements, main as core
    from app.layout import words_from_image
    statement, _pages, _ocr = bank_statements.read_pdf(
        (_STATIC / "sample-bank-statement.pdf").read_bytes(), max_pages=5, max_scanned=0,
        lock=core._PDFIUM_LOCK, render_scan=core._render_scan, ocr_words=words_from_image)
    return statement


def _sample_statement_html() -> str:
    if not statements_on():
        return ""
    st = _sample_statement()
    rows = "".join(
        f'<tr{" style=background:#FFF8EA" if t.get("needs_review") else ""}><td>{esc(t.get("date"))}</td><td>{esc(t.get("description"))}</td>'
        f'<td style="text-align:right">{esc(t.get("money_out") or "")}</td><td style="text-align:right">{esc(t.get("money_in") or "")}</td>'
        f'<td style="text-align:right">{esc(t.get("balance") or "")}</td></tr>' for t in st.get("transactions") or [])
    ok = bool((st.get("check") or {}).get("balance_matches")) and not any(t.get("needs_review") for t in st.get("transactions") or [])
    verdict = ("Every row matches the running balance, and the opening balance plus money in minus money out equals the "
               "closing balance." if ok else "Some rows did not add up and are highlighted for you to check.")
    raw = json.dumps({k: st.get(k) for k in ("currency", "opening_balance", "closing_balance", "total_money_in", "total_money_out", "transaction_count", "check", "transactions") if k in st}, indent=2, default=str)
    return f"""<section id="statement"><div class="inner split" style="padding-top:8px">
<div class="stack"><div class="card"><h2>A sample bank statement</h2>
<img src="/sample-bank-statement.png" alt="Example bank statement from the made-up Demo Sample Bank, used to show RAMVORA transaction extraction" loading="lazy" style="width:100%;height:auto;border:1px solid var(--line,#dde2ea);border-radius:8px">
<p class="muted" style="margin:10px 0 0"><a href="/sample-bank-statement.pdf">Download the sample statement PDF</a></p></div></div>
<div class="stack"><div class="card" style="overflow:auto"><h2>What RAMVORA read</h2>
<table style="width:100%;border-collapse:collapse"><thead><tr><th>Date</th><th>Description</th><th>Money out</th><th>Money in</th><th>Balance</th></tr></thead>
<tbody>{rows}</tbody></table>
<p class="muted" style="margin:10px 0 0">Opening balance {esc(st.get("opening_balance"))} + money in {esc(st.get("total_money_in"))} &minus; money out {esc(st.get("total_money_out"))} = closing balance {esc(st.get("closing_balance"))}.</p>
<p class="muted" style="margin:10px 0 0"><strong style="color:var({"--ok" if ok else "--warn"})">{"✓ Totals check out." if ok else "Please check."}</strong> {verdict}
In the app you can then confirm categories and download it for Excel or QuickBooks.</p></div>
<div class="card"><details><summary><strong>The same result as data (JSON)</strong></summary><pre>{esc(raw)}</pre></details>
<p class="muted" style="margin:10px 0 0">Developers get this from <code>POST /v1/statements/extract-file</code>. <a href="/docs/bank-statements">See the API docs</a>.</p></div></div>
</div></section>"""


def _try_free_bar() -> str:
    return (f'<div class="inner"><div class="card" style="display:flex;flex-wrap:wrap;gap:12px;align-items:center;justify-content:space-between">'
            f'<span>Try it on your own documents: {free_pages():,} pages a month free, no card needed.</span>'
            f'<a class="btn primary" href="/signup">Start free</a></div></div>')


_UNSURE_LABELS = [("supplier_name", "Supplier"), ("invoice_number", "Invoice number"), ("invoice_date", "Invoice date"),
                  ("currency", "Currency"), ("subtotal", "Subtotal"), ("tax", "Tax"), ("total", "Total")]


@lru_cache(maxsize=1)
def _sample_unsure() -> tuple[str, dict[str, Any]]:
    """Website review 2026-12-21: show what happens when a document doesn't add up. A made-up invoice
    whose printed total has two digits swapped, read by the real reader (not typed in)."""
    from app.web import _web_result
    text = (Path(__file__).parent / "content" / "samples" / "unsure-invoice.txt").read_text()
    result = _web_result(text)
    result.pop("bill_to", None)
    return text, result


def _sample_unsure_html() -> str:
    text, r = _sample_unsure()
    f = r.get("fields") or {}
    flagged = set(r.get("fields_needing_review") or [])
    rows = "".join(f'<tr{" style=background:#FFF8EA" if k in flagged else ""}><th scope="row">{label}</th><td>{esc(f.get(k) or "")}'
                   f'{" <strong>(please check)</strong>" if k in flagged else ""}</td></tr>' for k, label in _UNSURE_LABELS)
    warnings = "".join(f"<li>{esc(w)}</li>" for w in r.get("warnings") or [])
    return f"""<section id="unsure"><div class="inner split" style="padding-top:8px">
<div class="stack"><div class="card"><h2>When RAMVORA is unsure</h2>
<p class="muted">Another made-up invoice. Look at the bottom: the printed total doesn&rsquo;t match the subtotal plus tax.</p>
<pre style="white-space:pre;overflow:auto">{esc(text.strip())}</pre></div></div>
<div class="stack"><div class="card"><h2>What RAMVORA read</h2><table class="kv-table" style="width:100%;border-collapse:collapse">{rows}</table>
{f'<p class="muted" style="margin:10px 0 4px"><strong style="color:var(--warn)">Please check.</strong></p><ul class="muted" style="margin:0">{warnings}</ul>' if warnings else ""}
<p class="muted" style="margin:10px 0 0">RAMVORA copies what is printed and doesn&rsquo;t change it. Here $116.50 + $9.32 = $125.82, but the invoice says
$152.82, so the amounts are flagged. <strong>What you do next:</strong> compare with the paper invoice. Here the lines add up to $116.50, so the total
was most likely printed with two digits swapped. Ask the supplier for a corrected invoice before paying, then fix
the value on the result page.</p></div></div>
</div></section>"""


@router.get("/sample")
def sample_page():
    """A public demo (readiness review 2026-12-14): the sample invoice next to its full results, no account."""
    r = _sample_result()
    f = r.get("fields") or {}
    labels = [("supplier_name", "Supplier"), ("invoice_number", "Invoice number"), ("invoice_date", "Invoice date"),
              ("currency", "Currency"), ("subtotal", "Subtotal"), ("tax", "Tax"), ("discount", "Discount"),
              ("shipping", "Shipping"), ("insurance", "Insurance"), ("total", "Total")]
    flagged = set(r.get("fields_needing_review") or [])
    rows = "".join(f'<tr><th scope="row">{label}</th><td>{esc(f.get(k)) if f.get(k) not in (None, "") else "<span class=muted>Not on the invoice</span>"}'
                   f'{" <strong>(please check)</strong>" if k in flagged else ""}</td></tr>' for k, label in labels)
    items = "".join(f'<tr><td>{esc(i.get("description"))}</td><td>{esc(i.get("quantity"))} {esc(i.get("unit_of_measure") or "")}</td>'
                    f'<td>{esc(i.get("unit_price"))}</td><td>{esc(i.get("line_total"))}</td></tr>' for i in r.get("line_items") or [])
    raw = json.dumps({k: r.get(k) for k in ("fields", "line_items", "line_items_total", "warnings", "fields_needing_review",
                                             "review_required") if k in r}, indent=2)
    body = f"""<section class="hero"><div class="inner">
<p class="eyebrow">Sample</p><h1>See how RAMVORA extracts and checks financial documents</h1>
<p class="lead">{"These are a made-up invoice and a made-up bank statement, and the results RAMVORA&rsquo;s readers really produced from them, with no editing: invoice fields, line items, transactions, the balance check, and the amounts flagged for a person to check. They are fictional demonstration documents, not customer records. No account needed." if statements_on() else "This is a made-up invoice and the result RAMVORA&rsquo;s reader really produced from it, with no editing. It is a fictional demonstration document, not a customer record."}
Try your own invoices free: {free_pages():,} pages a month, no card needed.</p>
<div class="actions"><a class="btn primary" href="/signup">Start free</a><a class="btn ghost" href="/sample-invoice.pdf">Download the sample invoice PDF</a>{'<a class="btn ghost" href="#statement">Jump to the bank statement</a>' if statements_on() else ''}</div>
</div></section>
<main><div class="inner split">
<div class="stack"><div class="card"><h2>The invoice</h2>
<img src="/sample-invoice.png" alt="Example invoice from the made-up company Demo Bright Tools Co., Ltd., used to show RAMVORA invoice data extraction" style="width:100%;height:auto;border:1px solid var(--line,#dde2ea);border-radius:8px"></div></div>
<div class="stack"><div class="card"><h2>What RAMVORA read</h2><table class="kv-table" style="width:100%;border-collapse:collapse">{rows}</table></div>
<div class="card" style="overflow:auto"><h2>Line items</h2><table style="width:100%;border-collapse:collapse">
<thead><tr><th>Description</th><th>Qty</th><th>Unit price</th><th>Amount</th></tr></thead><tbody>{items}</tbody></table>
<p class="muted" style="margin:10px 0 0">Lines add up to {esc(r.get("line_items_total"))}. Anything RAMVORA is unsure of is flagged for you to check, never guessed.</p></div>
<div class="card"><details><summary><strong>The same result as data (JSON)</strong></summary><pre>{esc(raw)}</pre></details>
<p class="muted" style="margin:10px 0 0">Developers get this from the API. <a href="/docs/invoices">See the API docs</a>.</p></div></div>
</div>{_try_free_bar()}{_sample_unsure_html()}{_sample_statement_html()}{_try_free_bar() if statements_on() else ""}</main>"""
    return page("Invoice and Bank Statement Extraction Examples | RAMVORA", body,
                description="Sample RAMVORA results from a made-up invoice and bank statement: structured fields, line "
                            "items, transactions and review flags.")


@router.get("/og-image.png", include_in_schema=False)
def og_image():
    response = FileResponse(Path(__file__).parent / "static" / "og-image.png", media_type="image/png")
    response.headers["Cache-Control"] = "public, max-age=86400"
    return response


def page(title: str, body: str, *, active: str = "", description: str = "", script: str = "",
         head: str = "") -> HTMLResponse:
    menu = "".join(
        f'<a href="/products/{esc(p.id)}">{icon(p.icon)}<span><strong>{esc(p.name)}</strong> {badge(p)}'
        f'<small>{esc(p.tagline)}</small></span></a>' for p in visible_products())
    if statements_on():
        first, _, rest = menu.partition("</a>")
        menu = (f'{first}</a><a href="/bank-statements">{icon("bank")}<span><strong>{STATEMENTS_NAME}</strong>'
                f'<small>{STATEMENTS_TAGLINE}</small></span></a>{rest}')
    def nav(href: str, label: str, key: str, extra: str = "", ident: str = "") -> str:
        current = ' aria-current="page"' if active == key else ""
        attr = f' id="{ident}"' if ident else ""
        return f'<a href="{href}"{current} class="{extra}"{attr}>{label}</a>'
    doc = f"""<!doctype html><html lang="en"><head><meta charset="utf-8">
<meta name="viewport" content="width=device-width,initial-scale=1">
<title>{esc(title)}</title><meta name="description" content="{esc(description or title)}">
{_preview_tags(title, description or title)}
<link rel="icon" href="{FAVICON}"><style>{CSS}</style>{head}</head><body>
<header class="topbar"><div class="inner">
<a class="brand" href="/" aria-label="RAMVORA home">{WORDMARK}</a>
<nav class="nav" aria-label="Main">
<details><summary>Products &#9662;</summary><div class="menu">{menu}</div></details>
{nav("/pricing", "Pricing", "pricing", "hide-sm")}{nav("/docs", "Docs", "docs", "hide-sm")}
{nav("/login", "Sign in", "login", "", "nav-signin")}{nav("/signup", "Start free", "signup", "cta", "nav-start")}
</nav></div></header>
{body}
<footer><div class="inner"><span>&copy; Divine Group Holdings LLC &middot; RAMVORA &middot; Built for what&rsquo;s next.</span>
<span><a href="/pricing">Pricing</a><a href="/docs">Docs</a><a href="/sample">Sample</a><a href="/faq">FAQ</a><a href="/for-accountants-bookkeepers">For accountants</a><a href="/login">Sign in</a><a href="/legal/terms">Terms</a><a href="/legal/privacy">Privacy</a><a href="mailto:{SUPPORT_EMAIL}">{SUPPORT_EMAIL}</a></span>
</div></footer>
<script>{FORMS_JS}{script}</script></body></html>"""
    return HTMLResponse(doc)


# Shared form behaviour: checkout ("Get API key") and waitlist forms.
FORMS_JS = r"""
function navIn(on){const a=document.getElementById("nav-signin"),b=document.getElementById("nav-start");if(a)a.style.display=on?"none":"";if(b){b.href=on?"/app":"/signup";b.textContent=on?"Open my dashboard":"Start free"}}
try{if(localStorage.getItem("rv_in")==="1")navIn(true)}catch(e){}
fetch("/web/api/me",{credentials:"same-origin"}).then(r=>{if(r.status!==200&&r.status!==401)return;const on=r.ok;try{on?localStorage.setItem("rv_in","1"):localStorage.removeItem("rv_in")}catch(e){}navIn(on)}).catch(()=>{});
async function post(path,body){const r=await fetch(path,{method:"POST",headers:{"Content-Type":"application/json"},body:JSON.stringify(body)});const d=await r.json().catch(()=>({}));if(!r.ok)throw new Error((d.error&&d.error.message)||"Something went wrong. Please try again.");return d}
document.querySelectorAll("form[data-checkout]").forEach(f=>f.addEventListener("submit",async e=>{e.preventDefault();const s=f.querySelector(".status"),email=f.email.value.trim(),plan=(e.submitter&&e.submitter.value)||f.dataset.plan;if(!email){s.textContent="Enter your email address first.";return}s.textContent="Opening secure Stripe Checkout…";try{const d=await post("/v1/billing/checkout",{plan,email,product:f.dataset.checkout});location.href=d.checkout_url}catch(err){s.textContent=err.message}}));
document.querySelectorAll("form[data-waitlist]").forEach(f=>f.addEventListener("submit",async e=>{e.preventDefault();const s=f.querySelector(".status");try{const d=await post("/v1/waitlist",{product:f.dataset.waitlist,email:f.email.value.trim()});s.textContent=d.message;f.reset()}catch(err){s.textContent=err.message}}));
"""


def product_card(product: Product) -> str:
    action = "Join the waitlist" if product.status == "coming_soon" else "Learn more"
    return (f'<a class="card product-card" href="/products/{esc(product.id)}">{icon(product.icon)}'
            f'<h3>{esc(product.name)} {badge(product)}</h3><p>{esc(product.tagline)}</p>'
            f'<span class="more">{action} &rarr;</span></a>')


def plans_html(product: Product, *, with_form: bool = True) -> str:
    """Plan cards. Every plan starts with a RAMVORA account (one account covers the web app and the API)."""
    if not product.purchasable:
        return ""
    cards = []
    for p in product.plans:
        price = "Free" if p.is_free else f"${p.price_usd_month:g}"
        per = "" if p.is_free else "<small>/month</small>"
        href = "/signup" if p.is_free else f"/signup?plan={esc(p.id)}"
        label = "Start free" if p.is_free else f"Choose {esc(p.name)}"
        cards.append(f'<div class="plan"><strong>{esc(p.name)}</strong><div class="price">{price}{per}</div>'
                     f'<div class="muted">{p.quota:,} {esc(product.usage_unit)} per month</div>'
                     + (f'<a class="btn primary" href="{href}" style="display:block;text-align:center;margin-top:12px">{label}</a>' if with_form else "")
                     + "</div>")
    both = " Invoice pages and bank statement pages come out of the same allowance." if statements_on() else ""
    note = ('<p class="muted" style="margin:12px 0 0;font-size:14px">One subscription covers the RAMVORA web app '
            f'and the API, with one shared monthly allowance.{both} No overage charges.</p>') if with_form else ""
    return f'<div class="plans">{"".join(cards)}</div>{note}'


def waitlist_form(product: Product) -> str:
    return (f'<form class="inline" data-waitlist="{esc(product.id)}"><input name="email" type="email" required '
            f'autocomplete="email" placeholder="you@company.com" aria-label="Email address">'
            f'<button class="btn primary">Join the waitlist</button><div class="status" role="status" '
            f'style="flex-basis:100%"></div></form>')


# --------------------------------------------------------------------------- pages

def free_pages() -> int:
    """The Free plan's monthly pages, as the plan really allows (PLAN_FREE_MONTHLY_LIMIT on Render,
    else products.yaml), so the website never promises a different number."""
    product = get_product("invoices")
    plan = product.free_plan if product else None
    return plan.quota if plan else 0


def _exports_line() -> str:
    """Name the exports that are switched on, so the home page only promises what works."""
    from app import appfolio, quickbooks
    # AppFolio is labelled beta (website review 2026-12-21): its layout is a best guess, as AppFolio
    # does not publish its bill import template.
    names = [n for n, on in (("QuickBooks", quickbooks.enabled()), ("AppFolio (beta)", appfolio.enabled())) if on]
    return f"Export to {' and '.join(names)} or CSV. " if names else ""


def _wants_html(request: Request) -> bool:
    """HTML unless JSON is clearly asked for (Accept: application/json without text/html, or
    ?format=json). Browsers, link previews (LinkedIn, Slack) and plain curl get the web page;
    uptime checks use /health."""
    if request.query_params.get("format") == "json":
        return False
    accept = request.headers.get("accept", "").lower()
    return "text/html" in accept or "application/json" not in accept


@router.get("/")
def home(request: Request):
    if not _wants_html(request):
        # The same JSON as before, for scripts that ask for it.
        from app.main import APP_NAME, APP_TAGLINE, APP_VERSION
        return JSONResponse({"name": APP_NAME, "version": APP_VERSION, "tagline": APP_TAGLINE,
                             "dashboard": "/dashboard", "docs": "/docs", "health": "/health",
                             "products": [p.id for p in visible_products()]})
    products = visible_products()
    available = [p for p in products if p.status != "coming_soon"]
    upcoming = [p for p in products if p.status == "coming_soon"]
    body = f"""<section class="hero"><div class="inner">
<p class="eyebrow">RAMVORA platform</p>
{_home_heading()} {_exports_line()}Free to start: {free_pages():,} pages a month, no card needed.</p>
<div class="actions"><a class="btn primary" href="/signup">Start free</a><a class="btn ghost" href="/sample">See a sample</a><a class="btn ghost" href="/pricing">See plans</a><a class="btn ghost" href="/docs">Developer docs</a></div>
<p class="signin-line">Already have an account? <a href="/login">Sign in</a></p>
</div></section>
<main><div class="inner">
{_how_it_works()}
{_home_statements_section()}
{_home_explore()}
<h2 class="section-title" style="margin-top:34px">Products</h2>
<div class="grid">{"".join(product_card(p) for p in available)}{statements_card() if statements_on() else ""}</div>
<div class="grid" style="margin-top:34px">
<div class="card"><h3 style="margin:0 0 6px;color:var(--ink)">One key for everything</h3><p class="muted" style="margin:0">Your API key works across every product on your account. Add a product and the same key can use it.</p></div>
<div class="card"><h3 style="margin:0 0 6px;color:var(--ink)">Nothing invented</h3><p class="muted" style="margin:0">Every value comes from the document. Anything guessed, missing or inconsistent is flagged for review.</p></div>
<div class="card"><h3 style="margin:0 0 6px;color:var(--ink)">Your documents stay yours</h3><p class="muted" style="margin:0">Invoices{" and bank statements" if statements_on() else ""} you upload in the app are saved encrypted for 90 days so you can look at them again, then deleted. Files sent to the API are not stored (the background endpoint for large files keeps results for 7 days). Never used for training, never sold.</p></div>
</div>
{f'<h2 class="section-title" style="margin-top:34px">On the way</h2><div class="grid">{"".join(product_card(p) for p in upcoming)}</div>' if upcoming else ""}
</div></main>"""
    return page(HOME_TITLE if statements_on() else "RAMVORA: APIs that read business documents",
                body, active="home", description=_home_description() if statements_on() else
                "RAMVORA APIs turn invoices and other business documents into clean, structured data.",
                head=_jsonld(_site_schema()))


HOME_TITLE = "RAMVORA | Invoice, Receipt & Bank Statement Data Extraction"


def _quickbooks_on() -> bool:
    from app import quickbooks
    return quickbooks.enabled()


def _exports_words() -> str:
    """Plain words for the downloads that are really switched on."""
    return "CSV or QuickBooks-ready files" if _quickbooks_on() else "CSV files"


def _home_description() -> str:
    return (f"Extract data from invoices, receipts and bank and card statements. Review flagged values, export "
            f"{_exports_words()}. Free for {free_pages():,} pages a month.")


def _home_statements_section() -> str:
    if not statements_on():
        return ""
    return (f'<h2 class="section-title" style="margin-top:34px">Bank and credit card statements</h2>'
            f'<div class="card"><h3 style="margin:0 0 6px;color:var(--ink)">Extract data from bank and credit card statements</h3>'
            f'<p class="muted" style="margin:0">Turn bank and credit card statement PDFs into a list of transactions: '
            f'date, description, money in, money out and running balance. RAMVORA checks every row against the balances '
            f'and highlights anything that needs review. Export {_exports_words()}. '
            f'<a href="/bank-statements">How statement extraction works</a>.</p></div>')


def _home_explore() -> str:
    links = [("/products/invoices", "Invoice and receipt extraction", "Supplier, dates, invoice number, tax, totals and line items.")]
    if statements_on():
        links.append(("/bank-statements", "Bank and credit card statements", "Every transaction, checked against the balances."))
    links += [("/for-accountants-bookkeepers", "For accountants and bookkeepers", "Folders for each client, review, then export."),
              ("/sample", "Sample results", "A made-up invoice and statement, and what RAMVORA read from them."),
              ("/pricing", "Pricing", f"Free for {free_pages():,} pages a month; paid plans from there."),
              ("/faq", "Questions and answers", "What RAMVORA reads, exports, stores and costs."),
              ("/docs", "API documentation", "Send documents from your own software.")]
    cards = "".join(f'<a class="card product-card" href="{h}"><h3>{t}</h3><p>{d}</p><span class="more">Open &rarr;</span></a>'
                    for h, t, d in links)
    return f'<h2 class="section-title" style="margin-top:34px">Explore RAMVORA</h2><div class="grid">{cards}</div>'


def _jsonld(data: dict) -> str:
    """Structured data for search engines and AI assistants. "</" is escaped so text can't end the tag."""
    return ('<script type="application/ld+json">' + json.dumps(data, ensure_ascii=False).replace("</", "<\\/")
            + "</script>")


def _site_schema() -> dict:
    """Who runs RAMVORA and what it is, with the plans as they really are (products.yaml, Render's
    PLAN_FREE_MONTHLY_LIMIT): no ratings or reviews, as there are none to show."""
    base = public_base_url()
    product = get_product("invoices")
    offers = []
    for plan in (product.plans if product else []):
        offers.append({"@type": "Offer", "name": plan.name, "price": "0" if plan.is_free else f"{plan.price_usd_month:g}",
                       "priceCurrency": "USD", "url": f"{base}/pricing",
                       "description": f"{plan.quota:,} pages per month" + ("" if plan.is_free else ", billed monthly")})
    what = ("invoices, receipts, bank statements and credit card statements" if statements_on() else "invoices and receipts")
    return {"@context": "https://schema.org", "@graph": [
        {"@type": "Organization", "@id": f"{base}/#organization", "name": "RAMVORA", "url": f"{base}/",
         "legalName": "Divine Group Holdings LLC", "email": SUPPORT_EMAIL, "logo": f"{base}/og-image.png"},
        {"@type": "WebSite", "@id": f"{base}/#website", "name": "RAMVORA", "url": f"{base}/",
         "publisher": {"@id": f"{base}/#organization"}},
        {"@type": "SoftwareApplication", "@id": f"{base}/#software", "name": "RAMVORA", "url": f"{base}/",
         "applicationCategory": "BusinessApplication", "operatingSystem": "Web",
         "description": (f"Financial document processing software that extracts structured data from {what}, "
                         "and flags information that needs review. Available as a web app and an API."),
         "publisher": {"@id": f"{base}/#organization"}, "offers": offers},
    ]}


def _how_it_works() -> str:
    """Website review 2026-12-21: show what happens after "Start free" before anyone signs up."""
    what = "invoices, receipts or bank statements" if statements_on() else "invoices or receipts"
    steps = (
        ("1. Upload", f"Create a free account ({free_pages():,} pages a month, no card needed) and drop in PDFs or "
                      f"photos of {what}. RAMVORA reads every page and checks the numbers add up."),
        ("2. Check the flags", "Anything RAMVORA is unsure of, or that does not add up, is highlighted. Fix it in place."),
        ("3. Export", "Download CSV, or files for your accounting software. Your results stay in your account for 90 days."),
    )
    cards = "".join(f'<div class="card"><h3 style="margin:0 0 6px;color:var(--ink)">{t}</h3><p class="muted" style="margin:0">{d}</p></div>'
                    for t, d in steps)
    return (f'<h2 class="section-title">How it works</h2><div class="grid">{cards}</div>'
            '<p class="muted" style="margin:10px 0 0">Building it into your own software? '
            '<a href="/docs">Use the API</a>: the same account and the same pages.</p>')


def allowance_rules() -> str:
    """The one wording of how pages are counted and reset (website review 2026-12-21 found four
    different versions). Matches security._usage_window: a paid plan's window is its Stripe billing
    period; free accounts (and accounts back on Free) use the calendar month in UTC."""
    shared = ("Invoices, receipts and bank statements share one page allowance, used by both the website "
              "and the API." if statements_on() else "Your page allowance is shared by the website and the API.")
    return (f"{shared} Free accounts reset on the 1st of each month (00:00 UTC). Paid plans reset each month "
            "on your billing date. Unused pages don&rsquo;t roll over.")


def _home_heading() -> str:
    if statements_on():
        return ("<h1>Invoice, receipt and bank statement data extraction</h1>\n<p class=\"lead\">RAMVORA helps small "
                "businesses, accountants, bookkeepers and freelancers turn invoices, receipts, bank statements and credit "
                "card statements into structured financial data. Upload PDFs, scans or photos and review anything that "
                "needs checking. Developers can connect their own software with the <a href=\"/docs\">RAMVORA API</a>.")
    return ("<h1>APIs that read business documents for you.</h1>\n<p class=\"lead\">Upload an invoice in your browser, or "
            "send it from your own software. Get clean data back,\nwith anything uncertain flagged for a person to check.")


@router.get("/products/{product_id}")
def product_page(product_id: str):
    product = get_product(product_id)
    if product is None or not product.visible:
        return not_found()
    if product.status == "coming_soon":
        action = (f'<div class="card"><h2>Be first to know</h2><p class="muted">{esc(product.name)} is not '
                  f'available yet. Leave your email and we&rsquo;ll tell you when it opens. No account needed.</p>'
                  f'{waitlist_form(product)}</div>')
    else:
        action = (f'<div class="card" id="get-key"><h2>Start using {esc(product.name)}</h2><p class="muted">Create a free '
                  f'account and upload invoices in your browser, or connect your software with an API key. Upgrade any time; '
                  f'payments are handled by Stripe.</p>{plans_html(product)}</div>')
    example = ""
    if product.example_request:
        example = (f'<div class="card"><h2>Example</h2><p class="muted">Request</p><pre>{esc(product.example_request.strip())}</pre>'
                   + (f'<p class="muted">Response (shortened)</p><pre>{esc(product.example_response.strip())}</pre>'
                      if product.example_response else "") + "</div>")
    features = "".join(f"<li>{esc(f)}</li>" for f in product.features)
    body = f"""<section class="hero"><div class="inner">
<p class="eyebrow">{esc(product.name)} {badge(product)}</p>
<h1>{esc(product.tagline)}</h1><p class="lead">{esc(product.summary)}</p>
<div class="actions">{'<a class="btn primary" href="/signup">Start free</a><a class="btn ghost" href="/sample">See a sample</a>' if product.purchasable else ''}
<a class="btn ghost" href="/docs/{esc(product.docs_slug)}">Documentation</a></div>
</div></section>
<main><div class="inner split">
<div class="stack"><div class="card"><h2>What it does</h2><ul class="ticks">{features}</ul></div>{example}</div>
<div class="stack">{action}
{_statements_aside(product)}<div class="card"><h2>Part of RAMVORA</h2><p class="muted" style="margin:0">Same account, same API key and one bill as every
other RAMVORA product. <a href="/docs">How keys and billing work</a>.</p></div></div>
</div></main>"""
    if product.id == "invoices":
        return page("Invoice Data Extraction Software | RAMVORA", body,
                    description="Extract supplier, invoice number, dates, tax, totals and line items from invoices and "
                                "receipts. Review flagged values and export structured data.")
    return page(f"{product.name}: {product.tagline}", body, description=_short(product.summary))


def _statements_aside(product: Product) -> str:
    if product.id != "invoices" or not statements_on():
        return ""
    return ('<div class="card"><h2>Bank statements too</h2><p class="muted" style="margin:0">The same account and the same pages '
            'also read bank statements: every transaction, checked against the balances. '
            '<a href="/bank-statements">See RAMVORA Bank Statements</a>.</p></div>')


@router.get("/bank-statements")
def statements_page():
    """Bank statements on the public site (readiness review 2026-12-14). Web app only: there is no
    /v1 statements endpoint yet, and the page says so rather than promising one."""
    if not statements_on():
        return not_found()
    product = get_product("invoices")
    features = "".join(f"<li>{f}</li>" for f in (
        "Every transaction: date, description, money out, money in and running balance",
        "Checked twice: each row against the running balance, and opening balance + money in &minus; money out against the closing balance",
        "Anything that does not add up is highlighted for you to check; nothing is invented",
        "Suggested categories you can confirm or change; RAMVORA remembers your choices",
        "Download for Excel (CSV), QuickBooks Online (CSV) or QuickBooks Desktop (IIF)",
        "Statement PDFs from your bank work best; scanned statements are read too, less reliably",
        "Folders keep each client&rsquo;s statements apart; export a whole folder at once",
        "Also available through the API: <code>POST /v1/statements/extract-file</code>",
    ))
    body = f"""<section class="hero"><div class="inner">
<p class="eyebrow">{STATEMENTS_NAME}</p>
<h1>{STATEMENTS_TAGLINE}</h1>
<p class="lead">Upload a bank or credit card statement PDF. RAMVORA lists every transaction, checks the totals against the opening and
closing balance, and gives you files for Excel and QuickBooks. Free to start: {free_pages():,} pages a month, no card needed.</p>
<div class="actions"><a class="btn primary" href="/signup">Start free</a><a class="btn ghost" href="/sample#statement">See a sample statement</a>
<a class="btn ghost" href="/docs/bank-statements">How it works</a></div>
</div></section>
<main><div class="inner split">
<div class="stack"><div class="card"><h2>What it does</h2><ul class="ticks">{features}</ul></div>
<div class="card"><h2>Your statements stay private</h2><ul class="ticks">
<li>We never ask for your bank log-in and never connect to your bank.</li>
<li>Read on RAMVORA&rsquo;s own servers. Statements are never sent to an AI service.</li>
<li>In the web app: saved encrypted, visible only to your account, deleted after 90 days or whenever you choose. Through the API: not stored at all.</li>
<li>Never used for training, never sold. <a href="/legal/privacy#2-bank-statements">Read the Privacy Policy</a>.</li></ul></div></div>
<div class="stack"><div class="card" id="get-key"><h2>Included in every plan</h2><p class="muted">Bank statements use the same
account and the same monthly pages as invoices: each statement page counts as one page.</p>{plans_html(product) if product else ""}</div>
<div class="card"><h2>For developers</h2><p class="muted">Send a statement PDF from your own software with the same API key
you use for invoices. Nothing is stored.</p><pre>curl -X POST https://ramvora.io/v1/statements/extract-file \
  -H "Authorization: Bearer $RAMVORA_KEY" \
  -F "file=@statement.pdf"</pre><p class="muted" style="margin:0"><a href="/docs/bank-statements">API docs</a></p></div></div>
</div></main>"""
    return page("Bank & Credit Card Statement Extraction | RAMVORA", body,
                description=f"Extract transactions from bank and credit card statement PDFs. Check balances, review "
                            f"flagged entries and export {_exports_words()}.")


@router.get("/pricing")
def pricing():
    purchasable = [p for p in visible_products() if p.purchasable]
    upcoming = [p for p in visible_products() if p.status == "coming_soon"]
    blocks = "".join(
        f'<div class="card" style="margin-bottom:16px"><div style="display:flex;gap:12px;align-items:center">{icon(p.icon)}'
        f'<div><h2 style="margin:0">{esc("RAMVORA plans: invoices, receipts and bank statements" if statements_on() else p.name)} {badge(p)}</h2>'
        f'<p class="muted" style="margin:0">{esc("Every plan covers invoices, receipts and bank statements, on the website and the API." if statements_on() else p.tagline)}</p></div></div>'
        f'{plans_html(p)}</div>' for p in purchasable)
    soon = ""
    if upcoming:
        soon = ('<p class="section-title" style="margin-top:30px">Coming soon (not yet available to buy)</p><div class="grid">'
                + "".join(product_card(p) for p in upcoming) + "</div>")
    body = f"""<section class="hero"><div class="inner"><p class="eyebrow">Pricing</p>
<h1>One account. One bill. One page allowance for everything.</h1>
<p class="lead">{allowance_rules()}</p></div></section>
<main><div class="inner">{blocks}
<div class="card"><h2>How billing works</h2><ul class="ticks">
<li>Monthly plans, billed by Stripe. Cancel any time from the billing portal: your plan stays until the end of the month you&rsquo;ve paid for.</li>
<li>Moving from Free to a paid plan starts a new monthly period on the day you pay, with the full allowance. Upgrading between paid plans keeps the pages already used this period counted; Stripe charges only the price difference.</li>
<li>{allowance_rules()}</li>
<li>Every page of a PDF counts once, and a photo counts as one page. Pages that can&rsquo;t be read are not counted.</li>
{'<li>Example: a 12-page bank statement and 40 one-page invoices use 52 pages.</li>' if statements_on() else '<li>Example: 40 one-page invoices and one 12-page invoice use 52 pages.</li>'}
<li>No surprise overage charges: over the allowance, requests are paused until the next period or an upgrade.</li>
<li>If a payment fails, access continues for 72 hours while it is retried.</li>
<li>Prices in US dollars, excluding any applicable taxes.</li></ul></div>
<div class="card"><h2>Ready to try it?</h2><p class="muted">Start on Free: {free_pages():,} pages a month, no card needed. <a href="/sample">See a sample result first</a>, or read the <a href="/faq">questions and answers</a>.</p>
<a class="btn primary" href="/signup">Start free</a></div>{soon}
</div></main>"""
    return page("RAMVORA Pricing | Invoice and Statement Processing Plans", body, active="pricing",
                description=f"Compare RAMVORA plans for invoice, receipt and bank statement processing. Start free with "
                            f"{free_pages():,} pages a month or choose a plan for your business.")


# --------------------------------------------------------------------------- docs

@lru_cache(maxsize=32)
def _doc(name: str) -> tuple[str, list[tuple[int, str, str]]] | None:
    path = _CONTENT / f"{name}.md"
    if not path.is_file() or path.parent != _CONTENT:
        return None
    return render_markdown(path.read_text(encoding="utf-8"))


def _endpoints_for(product: Product) -> str:
    """Endpoint list generated from the OpenAPI schema (the product's tag), so docs build themselves."""
    from app.main import app
    rows = []
    for path, methods in app.openapi().get("paths", {}).items():
        for method, op in methods.items():
            if any(t.startswith(product.name) for t in op.get("tags", [])) and not op.get("deprecated"):
                rows.append(f'<div class="endpoint"><span class="method {method}">{method.upper()}</span>'
                            f'<code>{esc(path)}</code><span class="muted">{esc(op.get("summary", ""))}</span></div>')
    return "".join(rows)


def _endpoints_for_tag(tag: str) -> str:
    from app.main import app
    rows = []
    for path, methods in app.openapi().get("paths", {}).items():
        for method, op in methods.items():
            if tag in op.get("tags", []) and not op.get("deprecated"):
                rows.append(f'<div class="endpoint"><span class="method {method}">{method.upper()}</span>'
                            f'<code>{esc(path)}</code><span class="muted">{esc(op.get("summary", ""))}</span></div>')
    return "".join(rows)


def _docs_nav(current: str) -> str:
    def link(href: str, label: str, key: str, extra: str = "") -> str:
        cur = ' aria-current="page"' if key == current else ""
        return f'<a href="{href}"{cur}>{label}{extra}</a>'
    platform = _doc("platform")
    out = ['<div class="group">Platform</div>']
    for level, text, anchor in (platform[1] if platform else []):
        if level == 1:
            out.append(link(f"/docs#{anchor}", esc(text), "_"))
    out.append('<div class="group">Products</div>')
    for p in visible_products():
        out.append(link(f"/docs/{esc(p.docs_slug)}", esc(p.name), p.docs_slug, " " + badge(p)))
        if p.id == "invoices" and statements_on():
            out.append(link("/docs/bank-statements", "RAMVORA Bank Statements", "bank-statements"))
    out.append('<div class="group">Reference</div>')
    out.append(link("/docs/reference", "Interactive API reference", "reference"))
    return "".join(out)


@router.get("/docs")
def docs_home():
    doc = _doc("platform")
    body = f"""<main><div class="inner docs"><nav aria-label="Documentation">{_docs_nav("platform")}</nav>
<article class="card prose">{_h1(doc[0]) if doc else ""}</article></div></main>"""
    return page("RAMVORA API Documentation | Financial Document Extraction", body, active="docs",
                description="RAMVORA API documentation for invoice, receipt and bank statement extraction: "
                            "authentication, endpoints, data fields and your first request.")


@router.get("/docs/bank-statements")
def docs_statements():
    doc = _doc("bank-statements")
    if not statements_on() or doc is None:
        return not_found()
    body = f"""<main><div class="inner docs"><nav aria-label="Documentation">{_docs_nav("bank-statements")}</nav>
<article class="card prose">{_h1(doc[0])}<h2 id="all-endpoints">All endpoints (generated)</h2>{_endpoints_for_tag(STATEMENTS_NAME)}</article></div></main>"""
    return page("Bank Statement Extraction API Docs | RAMVORA", body, active="docs",
                description="RAMVORA Bank Statements API: send a statement PDF and get every transaction with its date "
                            "and amount, checked against the opening and closing balance.")


@router.get("/docs/{slug}")
def docs_product(slug: str):
    product = next((p for p in visible_products() if p.docs_slug == slug), None)
    doc = _doc(slug) if product else None
    if product is None:
        return not_found()
    generated = _endpoints_for(product)
    endpoints = (f'<h2 id="all-endpoints">All endpoints (generated)</h2>{generated}' if generated else "")
    content = doc[0] if doc else f"<h2>{esc(product.name)}</h2><p>{esc(product.summary)}</p>"
    if product.status == "coming_soon":
        # Readiness review 2026-12-14: these docs must not read as a product you can build on today.
        content = (f'<div class="card" role="note" style="background:#FFF8EA;border-color:#E9C46A;margin-bottom:16px">'
                   f'<strong>Preview: not available yet.</strong> {esc(product.name)} is coming soon. These pages show the '
                   f'planned API so you can see what is coming; calls return <code>501 not_implemented</code> until it opens. '
                   f'<a href="/products/{esc(product.id)}">Join the waitlist</a> to hear when it does.</div>') + content
        endpoints = endpoints.replace("All endpoints (generated)", "Planned endpoints (not available yet)")
    body = f"""<main><div class="inner docs"><nav aria-label="Documentation">{_docs_nav(slug)}</nav>
<article class="card prose">{_h1(content)}{endpoints}</article></div></main>"""
    about = (f"Planned API for {product.name}, which is coming soon and not available yet. Join the waitlist to hear when it opens."
             if product.status == "coming_soon" else f"{product.name} API: {product.summary}")
    if product.id == "invoices":
        return page("Invoice Extraction API Docs | RAMVORA", body, active="docs",
                    description="RAMVORA Invoices API: send an invoice or receipt PDF or photo and get the supplier, "
                                "dates, tax, totals and line items back as JSON.")
    return page(f"{product.name} docs", body, active="docs", description=_short(about, 155))


# --------------------------------------------------------------------------- dashboard and legal

@router.get("/dashboard")
def dashboard():
    return FileResponse(_STATIC / "dashboard.html")


_LEGAL = Path(__file__).parent / "content" / "legal"
LEGAL_UPDATED = "December 15, 2026"
# Terms 4.3 (allowance resets) corrected 2026-12-21 with the owner's approval: paid plans reset on the billing date.
LEGAL_UPDATED_BY_NAME = {"terms": "December 23, 2026"}


def _subprocessors_md() -> str:
    """The sub-processor table, built from what is really switched on (Sentry, the AI reader), so the
    Privacy Policy can't list a provider we don't use or miss one we do."""
    from app import ai_fallback
    rows = [
        ("Render", "Hosting, database and file storage", "All service data; documents and results are stored encrypted", "United States (Oregon)"),
        ("Stripe", "Checkout, subscriptions and payments", "Billing and payment details", "United States and other countries"),
        ("Resend", "Account emails (email confirmation, password reset)", "Your email address and the email", "United States"),
        ("Cloudflare", "Domain name, email to @ramvora.io addresses, encrypted backup storage (R2)", "Encrypted backups; emails sent to us", "United States and global network"),
    ]
    if os.getenv("SENTRY_DSN", "").strip():
        rows.append(("Sentry", "Error reports so we can fix problems", "Technical error details only; document contents, request bodies and user details are removed first", "United States"))
    if ai_fallback.enabled():
        rows.append(("Anthropic", "Second reading of invoice pages our own reader can't read cleanly", "Those invoice pages only; never bank statements. Not used for training", "United States"))
    return "\n".join(f"| {a} | {b} | {c} | {d} |" for a, b, c, d in rows)


def _ai_invoices_md() -> str:
    from app import ai_fallback
    if ai_fallback.enabled():
        return ("- **Second reading by AI (invoices in the web app and the API's background endpoint):** when our own reader "
                "cannot read an invoice page cleanly (for example the amounts do not add up or the total is missing), that page "
                "may be sent to Anthropic, our AI provider, for a second reading. Anthropic does not use it to train its models "
                "and keeps it only for the limited time its commercial terms allow. Bank statements are never sent.")
    return "- **No AI providers:** RAMVORA reads every document with its own software. No document is sent to an AI provider."


def _plans_md() -> str:
    product = get_product("invoices")
    out = []
    for p in (product.plans if product else []):
        price = "free" if p.is_free else f"US${p.price_usd_month:g} a month"
        out.append(f"- **{p.name}**: {price} for {p.quota:,} pages a month")
    return "\n".join(out)


def legal_markdown(name: str) -> str:
    text = (_LEGAL / f"{name}.md").read_text(encoding="utf-8")
    for key, value in (("UPDATED", LEGAL_UPDATED_BY_NAME.get(name, LEGAL_UPDATED)), ("EMAIL", SUPPORT_EMAIL), ("PLANS", _plans_md()),
                       ("SUBPROCESSORS", _subprocessors_md()), ("AI_INVOICES", _ai_invoices_md())):
        text = text.replace("{{" + key + "}}", value)
    return text


@router.get("/legal/{name}")
def legal(name: str):
    """Terms and Privacy (readiness review 2026-12-14: replaces the one-line placeholders)."""
    titles = {"terms": "Terms of Service", "privacy": "Privacy Policy"}
    if name not in titles:
        return not_found()
    html_doc, _ = render_markdown(legal_markdown(name))
    other = ("privacy", "Privacy Policy") if name == "terms" else ("terms", "Terms of Service")
    body = f"""<main><div class="inner" style="max-width:820px"><article class="card prose legal">{_h1(html_doc)}
<p class="muted" style="margin-top:24px">RAMVORA is run by Divine Group Holdings LLC, a Wyoming limited liability company.
See also our <a href="/legal/{other[0]}">{other[1]}</a>.</p></article></div></main>"""
    about = {"terms": "The RAMVORA Terms of Service: accounts and API keys, plans and usage, acceptable use, your "
                      "data, and checking results before you rely on them.",
             "privacy": "The RAMVORA Privacy Policy: what we collect, how documents are encrypted, stored and "
                        "deleted, the providers we use, and your rights."}
    return page(f"RAMVORA {titles[name]}", body, description=about[name])


# --------------------------------------------------------------------------- accountants, FAQ (SEO/GEO plan 2026-12-28)

@router.get("/for-accountants-bookkeepers")
def for_accountants():
    statements = ", bank and credit card statements" if statements_on() else ""
    tx = ", transaction descriptions and amounts" if statements_on() else ""
    qb = (" RAMVORA does not connect directly to QuickBooks: you download the file and import it yourself."
          if _quickbooks_on() else "")
    sections = [
        ("Manage documents for multiple clients", "Create folders and subfolders to keep each client&rsquo;s documents "
         "apart. Keep invoices and receipts by business or client, and export a whole folder at once."),
        ("Extract the important financial information", "RAMVORA reads the supplier or merchant name, invoice or "
         f"transaction date, invoice number, subtotal, tax, total and individual line items{tx}, where they are printed."),
        ("Review information before using it", "Values that are missing, uncertain or don&rsquo;t add up are highlighted. "
         "Check and correct them in place before you export."),
        ("Export to your accounting workflow", f"Download {_exports_words()} that you import into your accounting "
         f"software.{qb} Suggested tax categories (Schedule C lines) can be confirmed or changed."),
        ("One subscription for the website and the API", "Use the RAMVORA web app, or connect your own software with "
         "the API. Both use the same account and the same monthly page allowance."),
    ]
    cards = "".join(f'<div class="card"><h2>{t}</h2><p class="muted" style="margin:0">{d}</p></div>' for t, d in sections)
    body = f"""<section class="hero"><div class="inner"><p class="eyebrow">For accountants and bookkeepers</p>
<h1>Invoice and receipt processing software for accountants and bookkeepers</h1>
<p class="lead">RAMVORA helps accountants and bookkeepers organize and process their clients&rsquo; invoices, receipts{statements}.
Instead of typing every document in by hand, upload them and RAMVORA extracts the information into structured records.</p>
<div class="actions"><a class="btn primary" href="/signup">Start free</a><a class="btn ghost" href="/sample">See sample results</a><a class="btn ghost" href="/pricing">See plans</a></div>
</div></section>
<main><div class="inner"><div class="grid">{cards}</div>
<div class="card" style="margin-top:16px"><h2>Start free</h2><p class="muted">Start with {free_pages():,} pages a month at no cost,
no card needed. See the <a href="/pricing">pricing</a>, the <a href="/sample">sample results</a> and the
<a href="/faq">questions and answers</a> first.</p><a class="btn primary" href="/signup">Start free</a></div>
</div></main>"""
    return page("Invoice Processing for Accountants & Bookkeepers | RAMVORA", body,
                description="Process client invoices, receipts and statements with RAMVORA. Organize documents by "
                            f"client, review flagged data and export {_exports_words()}.")


def faq_entries() -> list[tuple[str, str]]:
    """Questions and answers in plain text, from what is really switched on (one source for the page and its
    FAQPage structured data). Every answer must stay true to the live product."""
    from app import ai_fallback
    product = get_product("invoices")
    plans = "; ".join(f"{p.name}: {'$0' if p.is_free else f'${p.price_usd_month:g}'} for {p.quota:,} pages a month"
                      for p in (product.plans if product else []))
    docs = ("invoices, receipts, bank statements and credit card statements" if statements_on() else "invoices and receipts")
    out = [
        ("What is RAMVORA?", f"RAMVORA is a financial document processing service that extracts structured data from {docs}. "
         "It is available as a web app and an API."),
        ("What types of documents can RAMVORA read?", "Invoices and receipts as PDFs, scans or photos"
         + (", and bank and credit card statement PDFs (statements from your bank work best; scanned statements are read "
            "less reliably)." if statements_on() else ".")),
        ("Can RAMVORA extract invoice line items?", "Yes. RAMVORA extracts line items, including descriptions, quantities, "
         "unit prices and line totals, where they are printed."),
        ("Does RAMVORA check invoice totals?", "Yes. It checks whether the amounts add up and flags anything missing, "
         "uncertain or inconsistent for a person to review. It does not change what is printed."),
        ("Does RAMVORA connect directly to QuickBooks?", "No. RAMVORA exports files that you import into QuickBooks yourself: "
         "a CSV for QuickBooks Online or an IIF file for QuickBooks Desktop. It does not connect to your QuickBooks account."
         if _quickbooks_on() else "No. RAMVORA exports CSV files; it does not connect to QuickBooks."),
        ("Can accountants use RAMVORA for multiple clients?", "Yes. The web app has folders and subfolders to keep "
         "documents apart by client or business, and a whole folder can be exported at once."),
        ("Does RAMVORA have an API?", "Yes. Developers can send supported documents to the RAMVORA API and get structured "
         "data back as JSON, with the same account and page allowance as the web app."),
        ("How much does RAMVORA cost?", f"{plans}. One subscription covers the web app and the API with one shared monthly "
         "page allowance. No overage charges."),
        ("Does RAMVORA store uploaded documents?", "Documents uploaded in the web app are saved encrypted for up to 90 days, "
         "and you can delete them earlier. Files sent to the standard API endpoints are not stored after the response. "
         "The API's background endpoint for large files deletes the file once it is read and keeps the result for 7 days."),
        ("Are my documents used to train AI?", "No. RAMVORA does not use customer documents to train AI models, and does "
         "not sell your data."
         + (" When RAMVORA's own reader can't read an invoice page cleanly, that page may be sent to Anthropic, its AI "
            "provider, for a second reading; Anthropic does not use it for training. Bank statements are never sent to an "
            "AI provider." if ai_fallback.enabled() else "")),
        ("Is RAMVORA accounting or tax software?", "RAMVORA extracts and organizes the information in financial documents "
         "and suggests categories. It is not a substitute for professional accounting or tax advice."),
    ]
    return out


@router.get("/faq")
def faq_page():
    entries = faq_entries()
    items = "".join(f'<div class="card"><h2>{esc(q)}</h2><p class="muted" style="margin:0">{esc(a)}</p></div>' for q, a in entries)
    schema = {"@context": "https://schema.org", "@type": "FAQPage", "mainEntity": [
        {"@type": "Question", "name": q, "acceptedAnswer": {"@type": "Answer", "text": a}} for q, a in entries]}
    body = f"""<section class="hero"><div class="inner"><p class="eyebrow">FAQ</p>
<h1>Frequently asked questions about RAMVORA</h1>
<p class="lead">What RAMVORA reads, what it exports, how your documents are stored and what it costs.
More detail in the <a href="/legal/privacy">Privacy Policy</a> and the <a href="/docs">documentation</a>.</p></div></section>
<main><div class="inner"><div class="stack">{items}</div>
<div class="card" style="margin-top:16px"><h2>Try it</h2><p class="muted">{free_pages():,} pages a month free, no card needed.
<a href="/sample">See sample results</a> or <a href="/pricing">compare plans</a>.</p><a class="btn primary" href="/signup">Start free</a></div>
</div></main>"""
    return page("RAMVORA FAQ | Invoice, Receipt and Statement Processing", body, head=_jsonld(schema),
                description="Answers about RAMVORA invoice extraction, receipt scanning, bank statements, the API, "
                            "pricing, QuickBooks exports and document security.")


def not_found() -> HTMLResponse:
    response = page("Not found · RAMVORA", '<main><div class="inner"><div class="card"><h2>Page not found</h2>'
                    '<p class="muted">That page does not exist. <a href="/">Go to the home page</a>.</p></div></div></main>')
    response.status_code = 404
    return response


# --------------------------------------------------------------------------- sign-in pages (standalone web app)

AUTH_CSS = """
.auth{min-height:calc(100vh - 160px);display:grid;place-items:center;padding:40px 0}
.auth .card{width:min(440px,100%);padding:30px}
.auth h1{font-size:26px;letter-spacing:-.02em;color:var(--ink);margin:0 0 6px}
.auth form{display:grid;gap:12px;margin-top:18px}
.auth label{display:grid;gap:6px;font-size:14px;font-weight:600;color:var(--ink)}
.auth input{width:100%}
.auth .btn{width:100%;text-align:center}
.auth .alt{font-size:14px;color:var(--steel);margin-top:14px;text-align:center}
.auth .msg{border-radius:10px;padding:10px 12px;font-size:14px;display:none}
.auth .msg.show{display:block}.auth .msg.ok{background:#E6F6EE;color:#137A4B}.auth .msg.err{background:#FDECEA;color:#B42318}
.auth .hint{font-size:12.5px;color:var(--steel);font-weight:400}
"""

AUTH_JS = r"""
const q=new URLSearchParams(location.search);
async function api(path,body){const r=await fetch(path,{method:"POST",credentials:"same-origin",headers:{"Content-Type":"application/json"},body:JSON.stringify(body)});const d=await r.json().catch(()=>({}));if(!r.ok){const e=new Error((d.error&&d.error.message)||"Something went wrong. Please try again.");e.code=d.error&&d.error.code;throw e}return d}
function show(el,text,ok){el.textContent=text;el.className="msg show "+(ok?"ok":"err")}
function busy(btn,on,label){btn.disabled=on;if(label)btn.textContent=label}
function remember(){try{const p=q.get("plan");if(p)localStorage.setItem("rv-plan",p)}catch(e){}}
"""


def _short(text: str, limit: int = 160) -> str:
    """A description search results show in full: cut at a word, with an ellipsis, when longer than ``limit``."""
    return text if len(text) <= limit else text[:limit - 1].rsplit(" ", 1)[0].rstrip(",;:") + "…"


def _h1(content: str) -> str:
    """The page's first heading as its one <h1> (docs and legal pages are written starting at <h2>)."""
    return re.sub(r"<h2([^>]*)>(.*?)</h2>", r"<h1\1>\2</h1>", content, count=1, flags=re.S)


def _auth_page(title: str, body: str, script: str, description: str = "") -> HTMLResponse:
    html_body = f'<main><div class="inner auth"><div class="card">{body}</div></div></main>'
    response = page(f"{title} · RAMVORA", f"<style>{AUTH_CSS}</style>" + html_body, script=AUTH_JS + script,
                    description=description)
    response.headers["Cache-Control"] = "no-store"
    return response


def _chosen_plan_note(plan_id: str) -> str:
    """Readiness review 2026-12-14: a paid-plan button must show which plan was chosen and what happens next."""
    product = get_product("invoices")
    plan = next((p for p in (product.plans if product else []) if p.id == plan_id and not p.is_free), None)
    if plan is None:
        return f'<p class="muted">Free to start: {free_pages():,} invoice pages a month. No card needed.</p>'
    return (f'<div class="card" id="chosen-plan" style="background:#EEF3FF;border-color:#C9D6FF;padding:14px;margin:10px 0">'
            f'<strong>You chose {esc(plan.name)}: ${plan.price_usd_month:g}/month</strong> '
            f'<span class="muted">({plan.quota:,} pages a month, USD, cancel any time).</span><br>'
            f'<span class="small">Step 1: create your account and confirm your email. Step 2: your account shows a '
            f'<strong>Continue to payment</strong> button that opens secure Stripe checkout. Nothing is charged before checkout. <a href="/pricing">Change plan</a></span></div>')


def _signup_reassurance() -> str:
    """Website review 2026-12-21: what you get and what happens next, beside the signup form."""
    what = "invoices, receipts and bank statements" if statements_on() else "invoices and receipts"
    return (f'<div id="what-next" style="border-top:1px solid var(--line,#dde2ea);margin-top:16px;padding-top:12px">'
            f'<p class="small" style="margin:0 0 6px"><strong>What you get</strong></p>'
            f'<ul class="muted small" style="padding-left:18px;margin:0 0 8px">'
            f'<li>{free_pages():,} free pages a month. No card needed.</li>'
            f'<li>After you confirm your email, upload {what} and see the results straight away.</li>'
            f'<li>Anything unsure is flagged for you to check, never guessed.</li>'
            f'<li>Files you upload are kept encrypted for 90 days, then deleted. Never used for training.</li></ul>'
            f'<p class="small" style="margin:0">Not ready? <a href="/sample">See a sample result</a> first.</p></div>')


@router.get("/signup")
def signup_page(plan: str = ""):
    body = f"""<h1>Create your RAMVORA account</h1>
{_chosen_plan_note(plan[:40])}
<div class="msg" id="msg" role="status"></div>
<form id="f" novalidate>
<label>Work email<input id="email" name="email" type="email" autocomplete="email" required></label>
<label>Name <span class="hint">(optional)</span><input id="name" name="name" autocomplete="name" maxlength="100"></label>
<label>Password <span class="hint">At least 10 characters</span><input id="password" name="password" type="password" autocomplete="new-password" required minlength="10"></label>
<button class="btn primary" id="go">Create account</button>
</form>
<div id="sent" hidden><p>Check the inbox of <strong id="sent-to"></strong>.</p>
<ul class="muted" style="padding-left:18px;margin:8px 0 14px"><li>New email: we sent a link to confirm it and finish creating your account. It works for 24 hours.</li>
<li>Already have an account with this email? We sent a link to sign in instead. You can also <a href="/login">sign in now</a> or <a href="/forgot-password">reset your password</a>.</li></ul>
<button class="btn light" id="resend" type="button">Send the confirmation link again</button></div>
<p class="alt">Already have an account? <a href="/login">Sign in</a></p>
{_signup_reassurance()}
<p class="alt" style="font-size:12.5px">By creating an account you agree to the <a href="/legal/terms">Terms</a> and <a href="/legal/privacy">Privacy Policy</a>.</p>"""
    script = r"""remember();
const f=document.getElementById("f"),msg=document.getElementById("msg"),go=document.getElementById("go");
f.addEventListener("submit",async e=>{e.preventDefault();const email=f.email.value.trim();
 if(!email||!f.password.value){show(msg,"Enter your email and a password.",false);return}
 busy(go,true,"Creating account…");
 try{await api("/web/api/signup",{email,password:f.password.value,name:f.name.value.trim()||null});
  f.hidden=true;document.getElementById("sent-to").textContent=email;document.getElementById("sent").hidden=false;show(msg,"Check your inbox.",true)}
 catch(err){show(msg,err.message,false)}finally{busy(go,false,"Create account")}});
document.getElementById("resend").addEventListener("click",async()=>{try{await api("/web/api/resend-verification",{email:document.getElementById("sent-to").textContent});show(msg,"Sent again. Check your inbox and spam folder.",true)}catch(err){show(msg,err.message,false)}});"""
    return _auth_page("Create account", body, script,
                      "Create a free RAMVORA account to read invoices, receipts and bank statements in your browser, "
                      "and download the results as CSV or QuickBooks files.")


@router.get("/login")
def login_page():
    body = """<h1>Sign in</h1><p class="muted">Welcome back to RAMVORA.</p>
<div class="msg" id="msg" role="status"></div>
<form id="f" novalidate>
<label>Email<input id="email" name="email" type="email" autocomplete="email" required></label>
<label>Password<input id="password" name="password" type="password" autocomplete="current-password" required></label>
<button class="btn primary" id="go">Sign in</button>
</form>
<button class="btn light" id="resend" type="button" hidden style="margin-top:10px">Send the confirmation link again</button>
<p class="alt"><a href="/forgot-password">Forgot your password?</a></p>
<p class="alt">New to RAMVORA? <a href="/signup">Create a free account</a></p>"""
    script = r"""remember();
const f=document.getElementById("f"),msg=document.getElementById("msg"),go=document.getElementById("go"),rs=document.getElementById("resend");
if(q.get("reset")==="1")show(msg,"Password changed. Sign in with your new password.",true);
f.addEventListener("submit",async e=>{e.preventDefault();busy(go,true,"Signing in…");rs.hidden=true;
 try{await api("/web/api/login",{email:f.email.value.trim(),password:f.password.value});location.href="/app"}
 catch(err){show(msg,err.message,false);if(err.code==="email_unverified")rs.hidden=false}finally{busy(go,false,"Sign in")}});
rs.addEventListener("click",async()=>{try{await api("/web/api/resend-verification",{email:f.email.value.trim()});show(msg,"Sent. Check your inbox and spam folder.",true)}catch(err){show(msg,err.message,false)}});"""
    return _auth_page("Sign in", body, script, "Sign in to your RAMVORA account.")


@router.get("/verify")
def verify_page():
    body = """<h1>Confirming your email…</h1><div class="msg" id="msg" role="status"></div>
<p class="alt" id="next" hidden><a class="btn primary" href="/login">Go to sign in</a></p>"""
    script = r"""const token=q.get("token");history.replaceState(null,"","/verify");
const msg=document.getElementById("msg");
(async()=>{if(!token){show(msg,"This link is incomplete. Open the link from your email again.",false);document.getElementById("next").hidden=false;return}
 try{await api("/web/api/verify",{token});document.querySelector("h1").textContent="Email confirmed";show(msg,"Your account is ready. Opening your dashboard…",true);
  setTimeout(()=>location.href="/app",900)}
 catch(err){document.querySelector("h1").textContent="This link didn't work";show(msg,err.message,false);document.getElementById("next").hidden=false}})();"""
    return _auth_page("Confirm email", body, script)


@router.get("/forgot-password")
def forgot_page():
    body = """<h1>Reset your password</h1><p class="muted">Enter your email and we'll send a reset link. It works for 30 minutes.</p>
<div class="msg" id="msg" role="status"></div>
<form id="f" novalidate><label>Email<input id="email" name="email" type="email" autocomplete="email" required></label>
<button class="btn primary" id="go">Send reset link</button></form>
<p class="alt"><a href="/login">Back to sign in</a></p>"""
    script = r"""const f=document.getElementById("f"),msg=document.getElementById("msg"),go=document.getElementById("go");
f.addEventListener("submit",async e=>{e.preventDefault();busy(go,true,"Sending…");
 try{const d=await api("/web/api/password/forgot",{email:f.email.value.trim()});show(msg,d.message,true)}catch(err){show(msg,err.message,false)}finally{busy(go,false,"Send reset link")}});"""
    return _auth_page("Reset password", body, script)


@router.get("/reset-password")
def reset_page():
    body = """<h1>Choose a new password</h1><div class="msg" id="msg" role="status"></div>
<form id="f" novalidate><label>New password <span class="hint">At least 10 characters</span><input id="password" name="password" type="password" autocomplete="new-password" required minlength="10"></label>
<button class="btn primary" id="go">Save new password</button></form>
<p class="alt"><a href="/forgot-password">Need a new link?</a></p>"""
    script = r"""const token=q.get("token");history.replaceState(null,"","/reset-password");
const f=document.getElementById("f"),msg=document.getElementById("msg"),go=document.getElementById("go");
if(!token){show(msg,"This link is incomplete. Ask for a new reset link.",false);f.hidden=true}
f.addEventListener("submit",async e=>{e.preventDefault();busy(go,true,"Saving…");
 try{await api("/web/api/password/reset",{token,password:f.password.value});location.href="/login?reset=1"}catch(err){show(msg,err.message,false)}finally{busy(go,false,"Save new password")}});"""
    return _auth_page("New password", body, script)


@router.get("/app")
def customer_app():
    response = FileResponse(_STATIC / "app.html")
    response.headers["Cache-Control"] = "no-store"
    return response



@router.get("/owner")
def owner_page():
    """The owner's numbers page. The page itself holds no data: it loads /web/api/owner/summary,
    which answers only for the owner's login (OWNER_EMAILS)."""
    response = FileResponse(_STATIC / "owner.html")
    response.headers["Cache-Control"] = "no-store"
    response.headers["X-Robots-Tag"] = "noindex, nofollow"
    return response
