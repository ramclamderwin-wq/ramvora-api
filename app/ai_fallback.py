"""Second reader for the website: Claude reads an invoice the free reader got wrong.

The free reader (OCR plus rules) always runs first. Only when its result does not hold
together (no line items, lines that do not add up to the totals, lines it could not read
cleanly, or no total/supplier) is that invoice's file, or its own pages of a larger file,
sent to the Claude API (app/ai_extraction.py). Claude's answer is checked the same way and
merged in; the customer is told which fields came from it.

Switched OFF unless the owner sets RAMVORA_AI_ENABLED=true and ANTHROPIC_API_KEY on the
server. Any AI problem (no key, timeout, refusal, bad answer, daily spend cap reached)
leaves the free reader's result exactly as it was; an upload never fails because of it.
"""
from __future__ import annotations

import io
import logging
import os
import re
import threading
import time
from decimal import Decimal, InvalidOperation
from typing import Any, Callable

from app.ai_extraction import DEFAULT_MODEL, ClaudeExtractionEngine, ai_enabled

logger = logging.getLogger("ramvora.ai_fallback")

AMOUNTS = ("subtotal", "tax", "discount", "shipping", "total")
TEXTS = ("supplier_name", "invoice_number", "invoice_date", "currency")
LABELS = {"supplier_name": "supplier", "invoice_number": "invoice number", "invoice_date": "invoice date",
          "currency": "currency", "subtotal": "subtotal", "tax": "tax", "discount": "discount",
          "shipping": "shipping", "total": "total"}
# commercial_invoice.v1 names -> website field names
_AI_NAMES = {"seller": "supplier_name", "freight": "shipping"}

_spend_lock = threading.Lock()
_spend = {"day": "", "usd": 0.0}
_client_lock = threading.Lock()
_client: Any = None


def enabled() -> bool:
    return ai_enabled() and bool(os.getenv("ANTHROPIC_API_KEY", "").strip())


def _max_pages() -> int:
    try:
        return max(1, int(os.getenv("RAMVORA_AI_MAX_PAGES", "10")))
    except ValueError:
        return 10


def _daily_limit() -> float:
    try:
        return float(os.getenv("RAMVORA_AI_DAILY_LIMIT_USD", "10"))
    except ValueError:
        return 10.0


def _today() -> str:
    return time.strftime("%Y-%m-%d", time.gmtime())


def _under_daily_limit() -> bool:
    with _spend_lock:
        if _spend["day"] != _today():
            _spend.update(day=_today(), usd=0.0)
        return _spend["usd"] < _daily_limit()


def _add_spend(usd: float) -> None:
    with _spend_lock:
        if _spend["day"] != _today():
            _spend.update(day=_today(), usd=0.0)
        _spend["usd"] += usd


def _default_client() -> Any:
    global _client
    with _client_lock:
        if _client is None:
            import anthropic
            _client = anthropic.Anthropic(timeout=float(os.getenv("RAMVORA_AI_TIMEOUT_SECONDS", "180")), max_retries=1)
        return _client


def _dec(value: Any) -> Decimal | None:
    if value in (None, ""):
        return None
    try:
        return Decimal(str(value).replace(",", "").strip())
    except (InvalidOperation, ValueError):
        return None


def _lines_add_up(items: list[dict[str, Any]], fields: dict[str, Any]) -> bool:
    totals = [_dec(i.get("line_total")) for i in items]
    if not totals or any(t is None for t in totals):
        return False
    lines = sum(totals, Decimal(0))
    sub, tax, total = _dec(fields.get("subtotal")), _dec(fields.get("tax")), _dec(fields.get("total"))
    ship, disc = _dec(fields.get("shipping")) or Decimal(0), abs(_dec(fields.get("discount")) or Decimal(0))
    tolerance = Decimal("0.05")
    targets = [sub]
    if sub is not None and disc:
        targets.append(sub - disc)        # item prices printed after their savings
    if total is not None:
        t = tax or Decimal(0)
        targets += [total, total - t, total - t - ship, total - t - ship + disc, total - t + disc]
        # Bag fee, service fee, insurance or tip on top of the items (owner request 2026-12-24).
        extra = sum((_dec(fields.get(k)) or Decimal(0) for k in ("fees", "insurance", "tip")), Decimal(0))
        if extra:
            targets += [total - t - ship - extra, total - t - ship - extra + disc]
    return any(target is not None and abs(lines - target) <= tolerance for target in targets)


def _total_below_an_item(items: list[dict[str, Any]], fields: dict[str, Any]) -> bool:
    total = _dec(fields.get("total"))
    biggest = max((_dec(i.get("line_total")) or Decimal(0) for i in items), default=Decimal(0))
    return total is not None and total >= 0 and biggest > total


def problems(result: dict[str, Any]) -> list[str]:
    """Why the free reader's result does not hold together (empty list: it does)."""
    fields = result.get("fields") or {}
    items = result.get("line_items") or []
    reasons: list[str] = []
    if not items:
        reasons.append("no line items were found")
    elif not _lines_add_up(items, fields):
        reasons.append("the line items did not add up to the invoice totals")
    elif _total_below_an_item(items, fields):
        # "Total Bottle Deposit $0.10" read as the total, with the two $0.05 deposit lines "adding up":
        # a total smaller than one item bought can't be right.
        reasons.append("the total is smaller than one of the line items")
    elif os.getenv("RAMVORA_AI_RECHECK_FLAGGED_LINES", "").strip().lower() == "true" and (
            result.get("line_item_issues") or any(i.get("fields_needing_review") for i in items)):
        # Off by default: when the lines already add up, a flagged detail (a unit, a unit price)
        # is cheaper for the customer to confirm with one click than to send to the AI.
        reasons.append("some line items could not be read cleanly")
    for name in ("total", "supplier_name"):
        if not fields.get(name):
            reasons.append(f"the {LABELS[name]} was not found")
    return reasons


def _to_web(ai: dict[str, Any]) -> tuple[dict[str, Any], list[dict[str, Any]], set[str]]:
    seller = ai.get("seller") or {}
    fields = {"supplier_name": seller.get("name") if isinstance(seller, dict) else None,
              "invoice_number": ai.get("invoice_number"), "invoice_date": ai.get("invoice_date"),
              "currency": ai.get("currency"), "subtotal": ai.get("subtotal"), "tax": ai.get("tax"),
              "discount": ai.get("discount"), "shipping": ai.get("freight"), "tip": ai.get("tip"),
              "total": ai.get("total")}
    unsure = {_AI_NAMES.get(n, n) for n in (ai.get("fields_needing_review") or [])}
    return fields, [dict(i) for i in (ai.get("line_items") or [])], unsure


def _flag(result: dict[str, Any], name: str) -> None:
    result["fields_needing_review"] = sorted(set(result.get("fields_needing_review") or []) | {name})


def _warn(result: dict[str, Any], message: str) -> None:
    result.setdefault("warnings", [])
    if message not in result["warnings"]:
        result["warnings"].append(message)


_NOT_PRINTED_ON_RECEIPTS = {"quantity", "unit_price", "sku", "unit_of_measure"}


def _adds_up_exactly(items: list[dict[str, Any]], fields: dict[str, Any]) -> bool:
    """The lines add up to the total to the cent, directly or as subtotal + tax (+ shipping - discount)."""
    lines = sum((_dec(i.get("line_total")) or Decimal(0) for i in items), Decimal(0))
    total, sub = _dec(fields.get("total")), _dec(fields.get("subtotal"))
    if total is None:
        return False
    tax = _dec(fields.get("tax")) or Decimal(0)
    ship = _dec(fields.get("shipping")) or Decimal(0)
    disc = abs(_dec(fields.get("discount")) or Decimal(0))
    cent = Decimal("0.01")
    if abs(lines - total) <= cent:
        return True
    base = sub if sub is not None else lines
    return abs(lines - base) <= cent and abs(base + tax + ship - disc - total) <= cent


def _same(name: str, a: Any, b: Any) -> bool:
    if b in (None, ""):
        return False
    if name in AMOUNTS:
        return _dec(a) is not None and _dec(a) == _dec(b)
    norm = lambda v: re.sub(r"[^a-z0-9]", "", str(v).lower())
    return norm(a) == norm(b)


def _same_text(a: Any, b: Any) -> bool:
    """The same name or number, ignoring case, punctuation and a store number added by one reader
    ("Panda Express" and "Panda Express #0618")."""
    if b in (None, ""):
        return False
    x, y = (re.sub(r"[^a-z0-9]", "", str(v).lower()) for v in (a, b))
    if not x or not y:
        return False
    short, long_ = sorted((x, y), key=len)
    return x == y or (len(short) >= 5 and long_.startswith(short) and long_[len(short):].isdigit())


def _amounts_add_up(fields: dict[str, Any]) -> bool:
    """Subtotal - discount + shipping + tax (+ tip) equals the total, to the cent."""
    sub, total = _dec(fields.get("subtotal")), _dec(fields.get("total"))
    if sub is None or total is None:
        return False
    rest = sum(((_dec(fields.get(n)) or Decimal(0)) for n in ("tax", "shipping", "insurance", "fees", "tip")), Decimal(0))
    return abs(sub - abs(_dec(fields.get("discount")) or Decimal(0)) + rest - total) <= Decimal("0.01")


def merge(result: dict[str, Any], ai: dict[str, Any], reasons: list[str], model: str | None) -> bool:
    """Merge Claude's reading into the website result. Returns True if anything changed."""
    ai_fields, ai_lines, unsure = _to_web(ai)
    fields = result.setdefault("fields", {})
    first = dict(fields)          # the free reader's values, before anything is filled in
    # Receipts rarely print a quantity or unit price per item, so those missing do not make Claude's
    # lines untrusted; every line needs a readable amount and together they must add up (owner's
    # Trader Joe's photo, 2026-12-23: 13 lines adding up to 26.79 were ignored for that reason).
    priced = [i for i in ai_lines if _dec(i.get("line_total")) is not None]
    if priced and len(priced) < len(ai_lines) and _lines_add_up(priced, ai_fields):
        # Unpriced lines inside a combo or meal ("Orange Chicken" under "Plate") add nothing: shown at 0.00.
        for i in ai_lines:
            if _dec(i.get("line_total")) is None:
                i["line_total"] = "0.00"
                i["fields_needing_review"] = [f for f in (i.get("fields_needing_review") or []) if f != "line_total"]
    trusted = bool(ai_lines) and all(_dec(i.get("line_total")) is not None
                                     and "line_total" not in (i.get("fields_needing_review") or [])
                                     for i in ai_lines) and _lines_add_up(ai_lines, ai_fields)
    exact = trusted and _adds_up_exactly(ai_lines, ai_fields)
    changed: list[str] = []
    review = set(result.get("fields_needing_review") or [])
    doubted = set(review)        # fields the free reader itself was unsure of
    if trusted:
        for i in ai_lines:
            i["fields_needing_review"] = [f for f in (i.get("fields_needing_review") or []) if f not in _NOT_PRINTED_ON_RECEIPTS]
        result["line_items"] = ai_lines
        result["line_items_total"] = f"{sum((_dec(i['line_total']) for i in ai_lines), Decimal(0)):.2f}"
        result["line_item_issues"] = []
        review.discard("line_items")
        changed.append("line items")
        tipped = (_dec(ai_fields.get("tip")) or Decimal(0)) > 0
        for name in AMOUNTS:
            new, old = ai_fields.get(name), fields.get(name)
            if new in (None, "") or (_dec(new) is not None and _dec(new) == _dec(old)):
                continue
            if name == "total" and tipped:
                continue        # a total with a tip is only taken when subtotal + tax + tip adds up (below)
            if old not in (None, "") and not (exact and name not in unsure):
                _warn(result, f"The {LABELS[name]} was first read as {old}; the AI reader read {new}, "
                              "which matches the line items. Check it against the invoice.")
                review.add(name)
            else:
                if old not in (None, ""):
                    _warn(result, f"The {LABELS[name]} was first read as {old}; the AI reader read {new}, and the "
                                  f"{len(ai_lines)} line items add up to it exactly.")
                review.discard(name)
            fields[name] = new
            changed.append(LABELS[name])
    elif ai_lines and (not result.get("line_items") or "line_items" in doubted):
        # Claude's lines replace the free reader's when it found none or flagged its own.
        result["line_items"] = ai_lines
        result["line_items_total"] = None
        review.add("line_items")
        changed.append("line items")
        _warn(result, "The AI reader found these line items, but they do not add up to the invoice total. "
                      "Check them against the invoice.")
    for name in TEXTS + (() if trusted else AMOUNTS):
        new, old = ai_fields.get(name), fields.get(name)
        if new in (None, ""):
            continue
        if old not in (None, ""):
            # A value the free reader found is kept, unless it doubted it itself and Claude read
            # something else with confidence (owner's Marshalls photo, 2026-12-23: supplier
            # "BSITE FOR CO" from "SEE WEBSITE FOR COMPLETE RULES" was kept over Claude's "Marshalls").
            # Amounts too (owner, 2026-12-23: "I will get charged and the results are wrong"): a paid
            # AI reading must not be thrown away where the free reader doubted itself. Still flagged.
            if name not in doubted or name in unsure or _same(name, new, old) or (name in TEXTS and _same_text(new, old)):
                continue
            if name == "total" and (_dec(ai_fields.get("tip")) or Decimal(0)) > 0:
                continue        # a total with a tip only via the subtotal + tax + tip check below
            _warn(result, f"The {LABELS[name]} was first read as {old}; the AI reader read {new}.")
        fields[name] = new
        changed.append(LABELS[name])
        if name in unsure or not trusted:
            review.add(name)
        else:
            review.discard(name)
    if _take_tip_total(fields, ai_fields, review, result):
        changed.append("tip and total")
    # Two readers agreeing is a confirmation, whether or not anything else changed (owner's Panda
    # Express receipt, 2026-12-24: Claude read the same supplier, number and amounts, but nothing
    # changed, so every flag stayed). Amounts only when they also add up.
    confirmed = [name for name in TEXTS if name in review and name not in unsure
                 and ai_fields.get(name) not in (None, "") and _same_text(ai_fields.get(name), first.get(name))]
    if _amounts_add_up(fields):
        confirmed += [name for name in AMOUNTS if name in review and name not in unsure
                      and ai_fields.get(name) not in (None, "") and _same(name, ai_fields.get(name), fields.get(name))
                      and _same(name, fields.get(name), first.get(name))]
    if confirmed:
        review.difference_update(confirmed)
        changed.append("confirmed " + ", ".join(LABELS[n] for n in confirmed))
    if changed and trusted:
        # A receipt with no invoice number: Claude looked and none is printed.
        if ai_fields.get("invoice_number") in (None, "") and fields.get("invoice_number") in (None, ""):
            review.discard("invoice_number")
    if not changed:
        return False
    result["fields_needing_review"] = sorted(review)
    if "review_required" in result:
        result["review_required"] = bool(review)
    _warn(result, "Read again by the AI reader because " + " and ".join(reasons) + ". It supplied: "
                  + ", ".join(dict.fromkeys(changed)) + ".")
    meta = result.setdefault("extraction_metadata", {})
    meta["method"] = str(meta.get("method") or "rule_based_text_extraction") + "+ai_reader"
    meta["ai_reader"] = {"model": model, "reason": reasons, "line_items_checked": trusted}
    return True


def _take_tip_total(fields: dict[str, Any], ai: dict[str, Any], review: set[str], result: dict[str, Any]) -> bool:
    """Use Claude's tip and total when they add up exactly with the subtotal and tax on the result.

    A restaurant receipt prints Amount (food + tax), Tip and Total; the free reader can take the
    amount before the tip as the total. Only changed when subtotal + tax + tip (+ shipping -
    discount) equals Claude's total to the cent and the subtotal and tax agree with the result.
    """
    tip, total = _dec(ai.get("tip")), _dec(ai.get("total"))
    sub, tax = _dec(fields.get("subtotal")), _dec(fields.get("tax"))
    if tip is None or tip <= 0 or total is None or sub is None:
        return False
    if _dec(ai.get("subtotal")) not in (None, sub) or _dec(ai.get("tax")) not in (None, tax):
        return False
    ship = _dec(fields.get("shipping")) or Decimal(0)
    disc = abs(_dec(fields.get("discount")) or Decimal(0))
    if abs(sub + (tax or Decimal(0)) + ship - disc + tip - total) > Decimal("0.01"):
        return False
    old = fields.get("total")
    if _dec(fields.get("tip")) == tip and _dec(old) == total:
        return False
    fields["tip"], fields["total"] = f"{tip:.2f}", f"{total:.2f}"
    review.discard("total")
    review.discard("tip")
    if old not in (None, "") and _dec(old) != total:
        _warn(result, f"The total was first read as {old}, the amount before the tip. The AI reader found a "
                      f"tip of {tip:.2f}, and subtotal + tax + tip = {total:.2f}, so the total is {total:.2f}.")
    return True


def improve(result: dict[str, Any], data: bytes, suffix: str, *, pages: int | None = None, client: Any = None) -> bool:
    """If the free reader's result does not hold together, ask Claude. Never raises."""
    try:
        if client is None and not enabled():
            return False
        reasons = problems(result)
        if not reasons or not data:
            return False
        pages = pages or int((result.get("source") or {}).get("pages") or 1)
        if pages > _max_pages() or not _under_daily_limit():
            return False
        engine = ClaudeExtractionEngine(model=os.getenv("RAMVORA_AI_MODEL", DEFAULT_MODEL),
                                        client=client or _default_client())
        # The owner switching RAMVORA_AI_ENABLED on is the permission to send files to Anthropic;
        # the privacy policy must say so before real customers use it.
        out = engine.extract(data, suffix, data_sharing_confirmed=True)
        _add_spend(out.cost_usd)
        # Warning level: the server logs only warnings and above, and the owner needs to see every
        # paid call (its cost) and any error from the AI provider (go-live 2026-12-23).
        logger.warning("ai_reader called ok=%s seconds=%.1f cost_usd=%.4f model=%s error=%s",
                    out.result is not None, out.seconds, out.cost_usd, out.model, out.error)
        if out.result is None:
            return False
        return merge(result, out.result, reasons, out.model)
    except Exception:
        logger.exception("ai_reader_failed")
        return False


def pdf_pages(data: bytes, start: int, end: int) -> bytes:
    """Pages start..end (1-based) of a PDF, as a new PDF."""
    import pypdfium2 as pdfium
    from app import main
    with main._PDFIUM_LOCK:
        src = pdfium.PdfDocument(data)
        out = pdfium.PdfDocument.new()
        try:
            out.import_pages(src, list(range(start - 1, end)))
            buf = io.BytesIO()
            out.save(buf)
        finally:
            out.close()
            src.close()
    return buf.getvalue()


def improve_upload(result: dict[str, Any], data: bytes, filename: str, *, client: Any = None,
                   recategorise: Callable[[dict[str, Any]], None] | None = None) -> None:
    """Website upload: check the single invoice, or each invoice of a multi-invoice file."""
    if client is None and not enabled():
        return
    suffix = os.path.splitext(filename or "")[1].lower()
    invoices = result.get("invoices") if isinstance(result.get("invoices"), list) else []
    changed = False
    if len(invoices) > 1:
        if suffix != ".pdf":
            return
        from concurrent.futures import ThreadPoolExecutor

        def one(entry: dict[str, Any]) -> bool:
            if entry.get("status") != "ok" or not problems(entry):
                return False
            try:
                part = pdf_pages(data, int(entry["page_start"]), int(entry["page_end"]))
            except Exception:
                logger.exception("ai_reader_split_failed")
                return False
            return improve(entry, part, ".pdf", pages=int(entry.get("pages") or 1), client=client)
        with ThreadPoolExecutor(max_workers=4) as pool:
            changed = any(list(pool.map(one, invoices)))
    else:
        changed = improve(result, data, suffix, client=client)
    if changed and recategorise is not None:
        try:
            recategorise(result)
        except Exception:
            logger.exception("tax_category_failed")
