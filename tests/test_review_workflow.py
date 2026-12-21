"""Review workflow additions (Manus accounting reviews 2026-12-21).

Server side: possible duplicates (same bill uploaded twice), "Not a duplicate" remembered,
and the counts behind the "Needs checking" and "Possible duplicates" buttons.
Page side: the "Does it add up?" box, the checklist, the warning before CSV/JSON downloads
and the summary after several uploads (checked in app/static/app.html, and in a real browser by
tests/test_review_workflow_browser.py when Playwright is available).
"""
from __future__ import annotations

from pathlib import Path

from app import invoice_store
from tests.test_web_app import INVOICE, env, register, upload  # noqa: F401  (fixture)

ROOT = Path(__file__).resolve().parents[1]
APP = (ROOT / "app/static/app.html").read_text()

OTHER = ["Bayside Paper Co", "Invoice No: BP-77", "Date: 2026-03-20", "Qty Description Unit Price Amount",
         "4 Napkins 5.00 20.00", "Subtotal: 20.00", "Sales Tax: 1.65", "Total Due: USD 21.65"]
SAME_NUMBER_NEW_TOTAL = [l.replace("108.25", "118.25") for l in INVOICE]


def test_the_same_bill_uploaded_twice_is_a_possible_duplicate(env):
    c = register(env)
    first = upload(c).json()
    other = upload(c, OTHER, "bayside.pdf").json()
    again = upload(c, INVOICE, "acme-again.pdf").json()
    assert first["status"] == other["status"] == again["status"] == "done"
    listed = {d["id"]: d for d in c.get("/web/api/invoices").json()["items"]}
    assert listed[first["id"]]["possible_duplicate_of"] is None          # the first copy is not flagged
    assert listed[other["id"]]["possible_duplicate_of"] is None
    assert listed[again["id"]]["possible_duplicate_of"]["id"] == first["id"]
    detail = c.get(f"/web/api/invoices/{again['id']}").json()
    assert detail["possible_duplicate_of"]["id"] == first["id"] and detail["possible_duplicate_of"]["filename"] == "acme.pdf"
    only = c.get("/web/api/invoices?review=duplicate").json()
    assert [d["id"] for d in only["items"]] == [again["id"]] and only["possible_duplicates"] == 1


def test_not_a_duplicate_is_remembered_and_can_be_taken_back(env):
    c = register(env)
    first = upload(c).json()
    again = upload(c, INVOICE, "acme-again.pdf").json()
    r = c.post(f"/web/api/invoices/{again['id']}/edit", json={"not_duplicate": True})
    assert r.status_code == 200 and r.json()["possible_duplicate_of"] is None
    assert c.get("/web/api/invoices").json()["possible_duplicates"] == 0
    r = c.post(f"/web/api/invoices/{again['id']}/edit", json={"not_duplicate": False})
    assert r.json()["possible_duplicate_of"]["id"] == first["id"]


def test_a_different_total_or_another_account_is_not_a_duplicate(env):
    c = register(env)
    upload(c)
    changed = upload(c, SAME_NUMBER_NEW_TOTAL, "acme-credit.pdf").json()
    assert c.get(f"/web/api/invoices/{changed['id']}").json()["possible_duplicate_of"] is None
    other_account = register(env, email="someone-else@acme.test")
    theirs = upload(other_account).json()
    assert other_account.get(f"/web/api/invoices/{theirs['id']}").json()["possible_duplicate_of"] is None


def test_receipts_without_a_number_match_on_supplier_date_and_total():
    a = {"supplier_name": "Corner Cafe", "invoice_date": "2026-12-01", "total": "8.50"}
    assert invoice_store._same_bill(a, {**a, "supplier_name": "CORNER CAFE"})
    assert not invoice_store._same_bill(a, {**a, "invoice_date": "2026-12-02"})
    assert not invoice_store._same_bill(a, {**a, "total": "8.51"})
    assert not invoice_store._same_bill(a, {**a, "direction": "sent"})
    assert not invoice_store._same_bill({"total": "8.50"}, {"total": "8.50"})     # nothing to go on


def test_the_list_counts_invoices_that_need_checking_across_folders(env):
    c = register(env)
    upload(c)
    flagged = upload(c, [l for l in OTHER if not l.startswith("Invoice No")] + ["Total Due: 99.00"], "odd.pdf").json()
    assert flagged["review_count"] > 0
    data = c.get("/web/api/invoices").json()
    assert data["needs_checking"] == 1


def test_the_page_has_the_six_additions():
    # 1. "Does it add up?" box in plain words, replacing the bare "Difference" label
    assert "function addsUpCard(" in APP and "Does it add up?" in APP and '"Difference"' not in APP
    assert "than the subtotal" in APP and "The difference equals the" in APP and "If the subtotal already includes the" in APP
    # 2. Checklist with progress
    assert "function reviewChecklist(" in APP and "checked so far" in APP
    # 3. Warning before CSV / JSON downloads when values are still to check
    assert "function okToDownload(" in APP and "Download anyway?" in APP
    # 4. Possible duplicate banner with "Not a duplicate"
    assert "Possible duplicate" in APP and "not_duplicate: true" in APP
    # 5. Summary after several uploads
    assert "function uploadSummary(" in APP and "couldn't be read" in APP
    # 6. "Needs checking" button across all folders
    assert "Needs checking (" in APP and 'go("flagged")' in APP and 'go("duplicate")' in APP and "from all folders" in APP


MISMATCH = ["Northstar Office Supply LLC", "Invoice No: NS-4410", "Date: 2026-12-02", "Qty Description Unit Price Amount",
            "4 Ergonomic keyboard 79.00 316.00", "2 USB-C docking station 189.50 379.00",
            "Subtotal: 719.00", "Shipping: 24.00", "Sales Tax: 59.32", "Total Due: USD 778.32"]


def test_the_line_items_total_stays_flagged_until_it_is_checked_itself(env):
    """The list said "4 to check" while the page listed 3: correcting another value silently dropped
    the line-items flag, and the flag itself could not be marked as checked."""
    c = register(env)
    doc = upload(c, MISMATCH, "northstar.pdf").json()
    flagged = c.get(f"/web/api/invoices/{doc['id']}").json()["result"]["fields_needing_review"]
    assert "line_items" in flagged and "subtotal" in flagged
    after = c.post(f"/web/api/invoices/{doc['id']}/edit", json={"checked": ["subtotal"]}).json()
    assert "line_items" in after["result"]["fields_needing_review"]            # still there
    assert after["review_count"] == len(after["result"]["fields_needing_review"])
    after = c.post(f"/web/api/invoices/{doc['id']}/edit", json={"checked": ["line_items"]}).json()
    assert "line_items" not in after["result"]["fields_needing_review"]
    assert "line_items" in after["result"]["checked_fields"]


def test_a_flagged_line_is_still_checked_on_its_own_row(env):
    c = register(env)
    bad_line = [l.replace("2 Olive oil 41.25 82.50", "2 Olive oil 41.25 90.00") for l in INVOICE]
    doc = upload(c, bad_line, "acme-line.pdf").json()
    lines = doc["result"]["line_items"]
    assert any(i.get("fields_needing_review") for i in lines)
    assert c.post(f"/web/api/invoices/{doc['id']}/edit", json={"checked": ["line_items"]}).status_code == 422
