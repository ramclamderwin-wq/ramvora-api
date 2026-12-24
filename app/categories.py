"""Suggested US tax categories (IRS Schedule C expense lines). Owner-approved plan, 2026-12-02.

Every invoice (and each line item) gets a SUGGESTED category. It is never tax advice:
the customer accepts or changes it, and a change is remembered for that supplier in that
account. Rules only (supplier name and line descriptions), no AI and no cost per page.

Status values:
  suggested      - the rules agree on one category
  check          - some evidence, but mixed or weak: the customer should confirm
  uncategorised  - no evidence; never guessed
  remembered     - the customer chose this category for this supplier before
  customer_set   - the customer set it on this invoice

Supplier memory stores only a keyed hash (HMAC-SHA256) of the normalised supplier name,
never the name itself, keeping saved data encrypted or unreadable at rest.
"""
from __future__ import annotations

import base64
import hashlib
import hmac
import os
import re
from dataclasses import dataclass
from datetime import datetime, timezone
from decimal import Decimal, InvalidOperation
from typing import Any

DISCLAIMER = "Suggested category, not tax advice. Confirm with your tax professional."


@dataclass(frozen=True)
class Category:
    id: str
    name: str
    line: str                     # Schedule C line ("-" for Uncategorised)
    supplier: tuple[str, ...]     # patterns matched against the supplier name (strong evidence)
    words: tuple[str, ...]        # patterns matched against line descriptions and the document
    note: str | None = None


def _c(id, name, line, supplier=(), words=(), note=None) -> Category:
    return Category(id, name, line, tuple(supplier), tuple(words), note)


# Order matters only for ties; more specific phrases are listed in the categories that own them
# (e.g. "printer paper" -> Office expense, "printer" alone -> Equipment).
CATEGORIES: tuple[Category, ...] = (
    _c("advertising", "Advertising", "8",
       supplier=(r"google ads", r"facebook", r"meta platforms", r"linkedin", r"yelp", r"vistaprint", r"nextdoor"),
       words=(r"advertis\w*", r"\bads?\b", r"ad campaign", r"marketing", r"promotion\w*", r"flyers?", r"brochures?",
              r"billboard", r"sponsorship", r"business cards?", r"banner ads?")),
    _c("car_truck", "Car & truck (fuel, parking, tolls)", "9",
       supplier=(r"\bshell\b", r"chevron", r"exxon", r"\bmobil\b", r"\bbp\b", r"texaco", r"sunoco", r"valero",
                 r"marathon petroleum", r"speedway", r"citgo", r"\barco\b", r"\bwawa\b", r"sheetz", r"quiktrip",
                 r"circle k", r"pilot (?:travel|flying)", r"love'?s travel", r"parkmobile", r"spothero",
                 r"e-?z ?pass", r"sunpass", r"fastrak", r"jiffy lube", r"valvoline", r"pep boys", r"autozone"),
       words=(r"\bfuel\b", r"gasoline", r"unleaded", r"diesel", r"petrol", r"gas station", r"\bparking\b",
              r"\btolls?\b", r"car wash", r"oil change", r"\btyres?\b", r"\btires?\b", r"brake pads?", r"wiper",
              r"vehicle (?:service|repair|maintenance)", r"engine oil"),
       note="You choose standard mileage or actual car costs on your return; actual costs need records like these."),
    _c("commissions_fees", "Commissions & fees", "10",
       supplier=(r"\bstripe\b", r"paypal", r"\bsquare\b", r"\betsy\b", r"\bebay\b", r"shopify payments"),
       words=(r"commissions?", r"merchant fees?", r"processing fees?", r"transaction fees?", r"payment processing",
              r"bank (?:charges?|fees?)", r"wire fees?", r"platform fees?", r"seller fees?", r"referral fees?")),
    _c("contract_labor", "Contract labor", "11",
       words=(r"contract(?:or)? (?:labou?r|services|work)", r"subcontract\w*", r"freelance\w*", r"\blabou?r\b",
              r"installation services", r"\bconsulting\b", r"\bit support\b", r"managed services", r"design services", r"development services",
              r"hourly rate", r"\bhours?\b.*\brate\b")),
    _c("equipment", "Equipment (may need depreciation)", "13",
       supplier=(r"\bdell\b", r"lenovo", r"\bhp inc\b", r"b&h photo"),
       words=(r"laptops?", r"computers?", r"desktops?", r"\bmonitors?\b", r"(?<!paper )(?<!toner )\bprinters?\b(?! paper| ink| toner)",
              r"machinery", r"\bmachines?\b", r"equipment(?! (?:rental|hire|lease))", r"furniture", r"\bdesks?\b",
              r"office chairs?", r"forklifts?", r"generators?", r"cameras?", r"smartphones?", r"iphone", r"tablets?",
              r"power tools?", r"compressors?", r"servers?"),
       note="Equipment may have to be depreciated (Form 4562) instead of deducted at once. Check with your accountant."),
    _c("insurance", "Insurance (not health)", "15",
       supplier=(r"state farm", r"geico", r"progressive", r"allstate", r"hiscox", r"next insurance", r"the hartford",
                 r"travelers", r"nationwide", r"liberty mutual", r"insurance"),
       words=(r"insurance", r"\bpremiums?\b", r"liability (?:cover|policy|insurance)", r"\bpolicy (?:no|number|period)",
              r"e ?& ?o\b", r"errors and omissions", r"workers'? comp")),
    _c("legal_professional", "Legal & professional", "17",
       supplier=(r"\bllp\b", r"\bcpa\b", r"law (?:office|firm|group)", r"attorneys?", r"accounting", r"bookkeeping"),
       words=(r"legal (?:fees?|services|advice)", r"attorney", r"lawyer", r"accounting (?:fees?|services)",
              r"accountant", r"bookkeeping", r"tax (?:preparation|return|advice)", r"\baudit\b", r"notary",
              r"professional fees?")),
    _c("office_expense", "Office expense", "18",
       supplier=(r"\bstaples\b", r"office depot", r"officemax", r"\busps\b", r"stamps\.com", r"postal service"),
       words=(r"postage", r"\bstamps?\b", r"(?:printer|copy|a4|letter) paper", r"\btoner\b", r"ink cartridges?",
              r"\bpens?\b", r"envelopes?", r"folders?", r"staplers?", r"office supplies", r"notebooks?", r"binders?", r"whiteboards?",
              r"(?:dry.?erase )?markers?", r"legal pads?", r"sticky notes", r"paper clips")),
    _c("rent_equipment", "Rent: vehicles & equipment", "20a",
       supplier=(r"united rentals", r"sunbelt rentals", r"herc rentals"),
       words=(r"equipment (?:rental|hire|lease)", r"(?:vehicle|truck|van|car) lease", r"lease of (?:vehicle|equipment)",
              r"machine (?:rental|hire)", r"tool (?:rental|hire)")),
    _c("rent_property", "Rent: building & space", "20b",
       supplier=(r"wework", r"\bregus\b", r"properties", r"realty", r"property management", r"self storage",
                 r"public storage", r"extra space"),
       words=(r"\brent\b", r"office rent", r"monthly rent", r"warehouse rent", r"storage unit", r"\bsuite\b.*\blease\b",
              r"\blease (?:payment|charge)", r"co-?working", r"\bcam charges?\b")),
    _c("repairs_maintenance", "Repairs & maintenance", "21",
       words=(r"repairs?", r"maintenance", r"service call", r"servicing", r"plumbing", r"plumber", r"electrician",
              r"\bhvac\b", r"pest control", r"janitorial", r"cleaning (?:service|contract)", r"office cleaning", r"callout", r"call-out")),
    _c("supplies", "Supplies", "22",
       words=(r"supplies", r"materials", r"consumables", r"gloves", r"packaging", r"stretch wrap", r"strapping",
              r"\bbolts?\b", r"\bscrews?\b", r"\bhoses?\b", r"grinder discs?", r"filters?", r"\btape\b", r"\bboxes\b",
              r"cleaning (?:products|supplies)", r"safety boots", r"lamps?", r"batteries", r"ratchet straps?",
              r"pallets?", r"hardware", r"fasteners?", r"\bnuts\b")),
    _c("taxes_licenses", "Taxes & licenses", "23",
       words=(r"business licen[cs]e", r"(?<!software )licen[cs]e (?:fee|renewal)", r"\bpermits?\b",
              r"registration fees?", r"franchise tax", r"business tax", r"state fees?", r"filing fees?")),
    _c("travel", "Travel", "24a",
       supplier=(r"delta air", r"united airlines", r"american airlines", r"southwest", r"jetblue", r"alaska airlines",
                 r"spirit airlines", r"frontier airlines", r"marriott", r"hilton", r"hyatt", r"holiday inn",
                 r"best western", r"airbnb", r"expedia", r"booking\.com", r"\bhertz\b", r"\bavis\b",
                 r"enterprise rent", r"national car", r"\buber\b(?! eats)", r"\blyft\b", r"amtrak"),
       words=(r"airfare", r"\bflights?\b", r"airline", r"\bhotel\b", r"lodging", r"accommodation", r"\bmotel\b",
              r"car rental", r"rental car", r"\btaxi\b", r"rideshare", r"train (?:ticket|fare)", r"baggage")),
    _c("meals", "Meals", "24b",
       supplier=(r"starbucks", r"doordash", r"grubhub", r"uber eats", r"chipotle", r"panera", r"restaurant",
                 r"\bcafe\b", r"\bbistro\b", r"\bgrill\b", r"pizz", r"\bdiner\b", r"catering"),
       words=(r"\bmeals?\b", r"\blunch\b", r"\bdinner\b", r"\bbreakfast\b", r"catering", r"\bfood\b", r"beverages?",
              r"\bgratuity\b", r"\btip\b"),
       note="Business meals are generally only 50% deductible."),
    _c("utilities", "Utilities (incl. phone & internet)", "25",
       supplier=(r"verizon", r"at ?& ?t", r"t-?mobile", r"comcast", r"xfinity", r"spectrum", r"\bcox\b", r"duke energy",
                 r"pg ?& ?e", r"con ?edison", r"georgia power", r"xcel energy", r"electric (?:company|co\b|cooperative)",
                 r"water (?:district|department|utility)"),
       words=(r"electricity", r"electric (?:service|bill|usage)", r"\bkwh\b", r"water (?:service|bill|usage)", r"sewer",
              r"natural gas", r"gas (?:service|utility|bill)", r"internet", r"broadband", r"phone (?:service|bill|plan)",
              r"telephone", r"wireless (?:service|plan)", r"cell(?:ular)? (?:service|plan)", r"\butilit(?:y|ies)\b")),
    _c("software_subscriptions", "Software & subscriptions", "27b",
       supplier=(r"microsoft", r"adobe", r"google (?:workspace|cloud)", r"amazon web services", r"\baws\b", r"dropbox",
                 r"\bzoom\b", r"\bslack\b", r"atlassian", r"github", r"intuit", r"quickbooks", r"salesforce",
                 r"hubspot", r"godaddy", r"squarespace", r"\bwix\b", r"\bcanva\b", r"notion", r"openai", r"anthropic",
                 r"mailchimp", r"docusign"),
       words=(r"software", r"subscription", r"\bsaas\b", r"software licen[cs]e", r"\bcloud\b", r"hosting", r"domain",
              r"membership", r"\bdues\b", r"training", r"\bcourse\b", r"webinar", r"seats?\b.*\bmonth"),
       note="Reported under Other expenses (line 27b): list it in Part V of Schedule C (line 48)."),
    _c("inventory", "Inventory / goods for resale", "Part III (36)",
       words=(r"for resale", r"\bresale\b", r"wholesale", r"inventory", r"merchandise", r"raw materials?",
              r"stock (?:items?|purchase)")),
)
UNCATEGORISED = Category("uncategorised", "Uncategorised", "-", (), ())
# Invoices the customer SENT (app/sales.py): money coming in. Never suggested for a bill.
SALES_INCOME = Category("sales_income", "Sales income (invoices you sent)", "1", (), ())
BY_ID = {c.id: c for c in (*CATEGORIES, SALES_INCOME, UNCATEGORISED)}
_COMPILED = {c.id: ([re.compile(p, re.I) for p in c.supplier], [re.compile(p, re.I) for p in c.words]) for c in CATEGORIES}


def catalogue() -> list[dict[str, str]]:
    """The approved list, for dropdowns and docs."""
    return [{"id": c.id, "name": c.name, "schedule_c_line": c.line} for c in (*CATEGORIES, UNCATEGORISED)]


def _block(cat: Category, status: str, reason: str) -> dict[str, Any]:
    out = {"category": cat.id, "name": cat.name, "schedule_c_line": cat.line, "status": status, "reason": reason,
           "disclaimer": DISCLAIMER}
    if cat.note:
        out["note"] = cat.note
    return out


def _hits(text: str, patterns: list[re.Pattern]) -> list[str]:
    return [m.group(0) for p in patterns if (m := p.search(text))]


def suggest_line(description: str | None) -> tuple[Category, list[str]] | None:
    """The category a single line description points to, if exactly one does."""
    if not description:
        return None
    scored = []
    for cat in CATEGORIES:
        found = _hits(description, _COMPILED[cat.id][1])
        if found:
            scored.append((len(found), cat, found))
    if not scored:
        return None
    scored.sort(key=lambda s: -s[0])
    if len(scored) > 1 and scored[0][0] == scored[1][0]:
        return None   # two categories equally likely: not decided by this line
    return scored[0][1], scored[0][2]


def _money(value: Any) -> Decimal:
    try:
        return abs(Decimal(str(value)))
    except (InvalidOperation, ValueError, TypeError):
        return Decimal(0)


def custom_block(own: dict[str, Any], status: str, reason: str) -> dict[str, Any]:
    """An invoice-level block for one of the customer's own categories."""
    return {"category": own["id"], "name": own["name"], "schedule_c_line": own["schedule_c_line"], "status": status,
            "reason": reason, "disclaimer": DISCLAIMER, "custom": True}


def suggest(result: dict[str, Any], remembered: str | dict[str, Any] | None = None) -> dict[str, Any]:
    """Suggest the invoice's category and each line's. Changes ``result`` in place and returns
    the invoice-level block."""
    fields = result.get("fields") or {}
    lines = result.get("line_items") or []
    supplier = str(_supplier_of(result) or "")
    # Each line decides for itself when it can.
    weights: dict[str, Decimal] = {}
    for item in lines:
        found = suggest_line(item.get("description"))
        if found:
            cat, words = found
            item["tax_category"] = {"category": cat.id, "schedule_c_line": cat.line, "status": "suggested"}
            weights[cat.id] = weights.get(cat.id, Decimal(0)) + (_money(item.get("line_total")) or Decimal(1))
    if (result.get("extraction_metadata") or {}).get("document_type") == "statement":
        # A statement's total is an account balance, not a purchase (recheck 12): no category.
        block = _block(UNCATEGORISED, "not_applicable",
                       "This is a statement of account, not a purchase. Categorise the invoices it lists instead.")
        for item in lines:
            item["tax_category"] = {"category": UNCATEGORISED.id, "schedule_c_line": UNCATEGORISED.line,
                                    "status": "not_applicable"}
        result["tax_category"] = block
        return block
    if isinstance(remembered, dict):      # one of the customer's own categories
        block = custom_block(remembered, "remembered", "You chose this category for this supplier before.")
    elif remembered and remembered in BY_ID:
        block = _block(BY_ID[remembered], "remembered", "You chose this category for this supplier before.")
    else:
        block = _invoice_block(supplier, weights, lines, result)
    # Lines without their own decision follow the invoice.
    for item in lines:
        if "tax_category" not in item:
            item["tax_category"] = {"category": block["category"], "schedule_c_line": block["schedule_c_line"],
                                    "status": "from_invoice"}
    result["tax_category"] = block
    return block


def _invoice_block(supplier: str, weights: dict[str, Decimal], lines: list, result: dict[str, Any]) -> dict[str, Any]:
    by_supplier = [(cat, hits) for cat in CATEGORIES if (hits := _hits(supplier, _COMPILED[cat.id][0]))]
    if len(by_supplier) == 1:
        cat, hits = by_supplier[0]
        line_share = _share(weights, cat.id)
        status = "suggested" if not weights or line_share >= Decimal("0.5") else "check"
        return _block(cat, status, f"The supplier name matches \"{hits[0]}\".")
    if weights:
        best = max(weights, key=lambda k: weights[k])
        share = _share(weights, best)
        decided = sum(1 for item in lines if (item.get("tax_category") or {}).get("status") == "suggested")
        status = "suggested" if share >= Decimal("0.8") and decided >= max(1, len(lines) // 2) else "check"
        reason = (f"Most of the invoice amount is on lines that look like {BY_ID[best].name.lower()}."
                  if status == "suggested" else
                  f"Lines point to different categories; {BY_ID[best].name.lower()} has the largest share. Confirm it.")
        return _block(BY_ID[best], status, reason)
    # No supplier match and no line decided: look at the whole document once, weakly.
    text = " ".join(str(v) for v in (supplier, *(i.get("description") or "" for i in lines)))
    found = suggest_line(text)
    if found:
        return _block(found[0], "check", f"Some words point to {found[0].name.lower()} (\"{found[1][0]}\"). Confirm it.")
    return _block(UNCATEGORISED, "uncategorised", "Nothing on the invoice clearly points to a category.")


def _share(weights: dict[str, Decimal], key: str) -> Decimal:
    total = sum(weights.values())
    return weights.get(key, Decimal(0)) / total if total else Decimal(0)


# --------------------------------------------------------------------------- supplier memory

_SUFFIX = re.compile(r"\b(?:llc|l\.l\.c|inc|incorporated|corp|corporation|co|company|ltd|limited|plc|pty|cc|lp|llp)\b\.?", re.I)


def supplier_key(supplier: str | None) -> str | None:
    """Keyed hash of the normalised supplier name ("Shell Oil Co." == "SHELL OIL"). None if unusable."""
    if not supplier:
        return None
    norm = re.sub(r"[^a-z0-9]", "", _SUFFIX.sub("", supplier.lower()))
    if len(norm) < 3:
        return None
    secret = (os.getenv("RESULTS_ENCRYPTION_KEY", "").strip() or os.getenv("API_KEY_ENCRYPTION_KEY", "").strip())
    if not secret:
        return None
    key = hashlib.sha256(b"ramvora:supplier-category:v1|" + secret.encode("utf-8")).digest()
    return base64.urlsafe_b64encode(hmac.new(key, norm.encode("utf-8"), hashlib.sha256).digest()).decode("ascii")


def _scoped(key: str | None, folder_id: str | None) -> str | None:
    """Folders keep their own memory (each client may book the same supplier differently).
    Unfiled invoices use the plain key, so memory saved before folders existed still works."""
    if key is None or not folder_id:
        return key
    return f"f:{folder_id}:{key}"


def remembered_category(account_id: int | None, supplier: str | None, folder_id: str | None = None) -> str | None:
    key = _scoped(supplier_key(supplier), folder_id)
    if account_id is None or key is None:
        return None
    from app.security import _connect
    with _connect() as conn:
        row = conn.execute("SELECT category_id FROM supplier_categories WHERE account_id=? AND supplier_key=?",
                           (int(account_id), key)).fetchone()
    if not row:
        return None
    from app import custom_categories as cc
    if row["category_id"] in BY_ID or cc.get(account_id, row["category_id"]):
        return row["category_id"]
    return None


def remember_category(account_id: int, supplier: str | None, category_id: str, folder_id: str | None = None) -> bool:
    from app import custom_categories as cc
    key = _scoped(supplier_key(supplier), folder_id)
    if key is None or (category_id not in BY_ID and not cc.get(account_id, category_id)):
        return False
    from app.security import _connect
    with _connect() as conn:
        conn.execute("""INSERT INTO supplier_categories(account_id,supplier_key,category_id,updated_at) VALUES (?,?,?,?)
                        ON CONFLICT(account_id,supplier_key) DO UPDATE SET category_id=excluded.category_id,
                        updated_at=excluded.updated_at""",
                     (int(account_id), key, category_id, datetime.now(timezone.utc).isoformat()))
    return True


def _supplier_of(result: dict[str, Any]) -> str | None:
    return (result.get("fields") or {}).get("supplier_name") or ((result.get("seller") or {}).get("name")
                                                                  if isinstance(result.get("seller"), dict) else None)


def forget_folder(account_id: int, folder_id: str) -> None:
    """A deleted folder's supplier memory goes with it."""
    from app.security import _connect
    with _connect() as conn:
        conn.execute("DELETE FROM supplier_categories WHERE account_id=? AND supplier_key LIKE ?",
                     (int(account_id), f"f:{folder_id}:%"))


def categorise(result: dict[str, Any], account_id: int | None, folder_id: str | None = None) -> None:
    """Add suggestions to an API/web result, including every invoice of a multi-invoice file."""
    parts = [result] + [p for p in (result.get("invoices") or []) if p.get("status") == "ok"]
    from app import custom_categories as cc
    for part in parts:
        remembered = remembered_category(account_id, _supplier_of(part), folder_id)
        suggest(part, cc.get(account_id, remembered) if cc.is_custom(remembered) else remembered)
