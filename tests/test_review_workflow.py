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


# ---------------------------------------------------------------- reasons, notes, history, try again
# (Manus "accounting professionals" review, 2026-12-21; owner approved the four small additions.)

def test_the_list_says_why_an_invoice_needs_checking(env):
    c = register(env)
    upload(c, MISMATCH, "northstar.pdf")
    row = c.get("/web/api/invoices").json()["items"][0]
    assert "Line items are USD 24.00 less than the subtotal" in row["reasons"]
    assert any(r.startswith("The total is USD 24.00 less than subtotal + tax + shipping") for r in row["reasons"])
    # Corrected and checked: the reasons go with the flags.
    c.post(f"/web/api/invoices/{row['id']}/edit", json={"checked": ["subtotal", "tax", "total", "line_items"]})
    assert c.get("/web/api/invoices").json()["items"][0]["reasons"] == []


def test_a_note_is_saved_searchable_and_private(env):
    c = register(env)
    doc = upload(c, MISMATCH, "northstar.pdf").json()
    text = "Confirmed with client that shipping is included in the subtotal."
    r = c.post(f"/web/api/invoices/{doc['id']}/edit", json={"note": "  " + text + " "})
    assert r.status_code == 200 and r.json()["note"] == text
    assert c.get("/web/api/invoices", params={"q": "shipping is included"}).json()["total"] == 1
    assert c.get("/web/api/invoices").json()["items"][0]["note"] == text
    assert "Confirmed with client" not in c.get(f"/web/api/invoices/{doc['id']}/download", params={"format": "csv"}).text
    assert c.post(f"/web/api/invoices/{doc['id']}/edit", json={"note": "x" * 1001}).status_code == 422
    other = register(env, "other@corp.test")
    assert other.post(f"/web/api/invoices/{doc['id']}/edit", json={"note": "mine"}).status_code == 404
    # Switching between bill and sales invoice keeps the note and the history.
    assert c.post(f"/web/api/invoices/{doc['id']}/direction", json={"direction": "sent"}).status_code == 200
    after = c.get(f"/web/api/invoices/{doc['id']}").json()
    assert after["note"] == text and any(x["text"] == "Note added" for x in after["history"])
    r = c.post(f"/web/api/invoices/{doc['id']}/edit", json={"note": ""})
    assert r.json()["note"] is None and r.json()["history"][-1]["text"] == "Note removed"


def test_the_invoice_keeps_a_history(env):
    c = register(env)
    doc = upload(c, MISMATCH, "northstar.pdf").json()
    texts = lambda: [x["text"] for x in c.get(f"/web/api/invoices/{doc['id']}").json()["history"]]
    assert texts()[:2] == ["Uploaded (northstar.pdf)", "Read by RAMVORA: 4 values to check"]
    c.post(f"/web/api/invoices/{doc['id']}/edit", json={"fields": {"total": "754.32"}})
    c.post(f"/web/api/invoices/{doc['id']}/edit", json={"checked": ["tax"]})
    c.post(f"/web/api/invoices/{doc['id']}/edit", json={"unchecked": ["tax"]})
    c.post(f"/web/api/invoices/{doc['id']}/edit", json={"fields": {"total": "754.32"}})        # no change: no line
    c.get(f"/web/api/invoices/{doc['id']}/download", params={"format": "csv"})
    c.post("/web/api/invoices/export", json={"ids": [doc["id"]], "format": "json"})
    assert texts()[2:] == ["Total changed from 778.32 to 754.32", "Tax marked as checked", "Tax marked to check again",
                           "Downloaded as CSV", "Downloaded as JSON"]
    # Another account's download never writes into this history.
    other = register(env, "other@corp.test")
    other.post("/web/api/invoices/export", json={"ids": [doc["id"]], "format": "csv"})
    assert texts()[-1] == "Downloaded as JSON"


def test_a_failed_upload_can_be_tried_again(env, monkeypatch):
    from fastapi import HTTPException
    from app import main as core
    real, calls = core._extract_upload, []

    async def flaky(*a, **k):
        calls.append(1)
        if len(calls) == 1:
            raise HTTPException(408, "Reading took too long.")
        return await real(*a, **k)
    monkeypatch.setattr(core, "_extract_upload", flaky)
    c = register(env)
    assert upload(c).status_code == 408
    failed = c.get("/web/api/invoices").json()["items"][0]
    assert failed["status"] == "failed" and failed["original"]          # the file was kept
    assert c.get(f"/web/api/invoices/{failed['id']}").json()["can_retry"] is True
    new = c.post(f"/web/api/invoices/{failed['id']}/retry")
    assert new.status_code == 200, new.text
    assert new.json()["status"] == "done" and new.json()["supplier_name"]
    items = c.get("/web/api/invoices").json()["items"]
    assert [d["status"] for d in items] == ["done"]                      # the failed record is gone
    assert c.post(f"/web/api/invoices/{failed['id']}/retry").status_code == 404
    other = register(env, "other@corp.test")
    assert other.post(f"/web/api/invoices/{items[0]['id']}/retry").status_code == 404
    # A finished invoice is not "tried again".
    assert c.post(f"/web/api/invoices/{items[0]['id']}/retry").status_code == 422


def test_the_page_has_the_four_additions():
    assert "function reviewReasons(" in APP and "function noteCard(" in APP and "function historyCard(" in APP
    assert "/retry`" in APP and "Try again" in APP and "retry-extra" in APP


def test_a_file_that_can_never_be_read_offers_no_try_again(env):
    c = register(env)
    assert upload(c, ["   "], "blank.pdf").status_code == 422
    failed = c.get("/web/api/invoices").json()["items"][0]
    assert failed["status"] == "failed" and not failed["original"]
    assert c.get(f"/web/api/invoices/{failed['id']}").json()["can_retry"] is False
    assert c.post(f"/web/api/invoices/{failed['id']}/retry").status_code == 422


# --- Owner requests 2026-12-22: "Next" through a folder, and the invoice category following its lines.

def test_previous_and_next_follow_the_folder_the_list_was_showing(env):
    from tests.test_folders import folder
    c = register(env)
    box = folder(c, "Client A")["id"]
    first = upload(c).json()
    outside = upload(c, OTHER, "bayside.pdf").json()
    last = upload(c, SAME_NUMBER_NEW_TOTAL, "acme-credit.pdf").json()
    c.post("/web/api/invoices/move", json={"ids": [first["id"], last["id"]], "folder_id": box})
    order = [d["id"] for d in c.get(f"/web/api/invoices?folder={box}").json()["items"]]
    assert sorted(order) == sorted([first["id"], last["id"]])
    top = c.get(f"/web/api/invoices/{order[0]}/neighbours?folder={box}").json()
    assert top == {"position": 1, "total": 2, "previous": None, "next": order[1]}
    end = c.get(f"/web/api/invoices/{order[1]}/neighbours?folder={box}").json()
    assert end == {"position": 2, "total": 2, "previous": order[0], "next": None}
    # Without a folder chosen: every invoice, in list order; one outside the list has no position.
    every = c.get(f"/web/api/invoices/{outside['id']}/neighbours").json()
    assert every["total"] == 3 and every["position"] is not None
    assert c.get(f"/web/api/invoices/{outside['id']}/neighbours?folder={box}").json()["position"] is None


def test_setting_every_line_makes_the_invoice_category_set_by_you(env):
    c = register(env)
    doc = upload(c).json()
    lines = c.get(f"/web/api/invoices/{doc['id']}").json()["result"]["line_items"]
    assert len(lines) == 3
    for item in lines[:-1]:
        out = c.post(f"/web/api/invoices/{doc['id']}/category", json={"category": "supplies", "line_no": item["line_no"]}).json()
        assert out["result"]["tax_category"]["status"] != "customer_set"          # not until every line is set
    out = c.post(f"/web/api/invoices/{doc['id']}/category", json={"category": "supplies", "line_no": lines[-1]["line_no"]}).json()
    tc = out["result"]["tax_category"]
    assert (tc["category"], tc["status"]) == ("supplies", "customer_set")
    assert tc["reason"] == "You set this category on every line."
    listed = c.get("/web/api/invoices").json()["items"][0]
    assert (listed["tax_category"], listed["tax_category_status"]) == ("supplies", "customer_set")


def test_lines_with_different_categories_give_the_invoice_the_largest_one(env):
    c = register(env)
    doc = upload(c).json()
    lines = c.get(f"/web/api/invoices/{doc['id']}").json()["result"]["line_items"]
    big = max(lines, key=lambda i: float(i["line_total"]))["line_no"]
    for item in lines:
        cat = "office_expense" if item["line_no"] == big else "supplies"
        out = c.post(f"/web/api/invoices/{doc['id']}/category", json={"category": cat, "line_no": item["line_no"]}).json()
    tc = out["result"]["tax_category"]
    assert (tc["category"], tc["status"]) == ("office_expense", "customer_set")
    assert "largest amount" in tc["reason"]


def test_apply_to_all_lines_then_one_line_change_keeps_the_invoice_choice(env):
    c = register(env)
    doc = upload(c).json()
    c.post(f"/web/api/invoices/{doc['id']}/category", json={"category": "supplies", "all_lines": True})
    out = c.post(f"/web/api/invoices/{doc['id']}/category", json={"category": "office_expense", "line_no": 1}).json()
    assert out["result"]["tax_category"]["category"] == "supplies"


def test_the_invoice_page_has_previous_next_and_redraws_after_a_line_category():
    assert "function stepper(d)" in APP and "/neighbours?" in APP and "Next →" in APP and "← Previous" in APP
    assert "steps[0]" in APP and "steps[1]" in APP                # top and bottom of the page
    assert "originalCard(d),\n    steps[2]," in APP                  # and right under the photo of the receipt
    assert "Every line is set, so the invoice is now" in APP


ODD_LINES = ["Bayside Paper Co", "Invoice No: BP-78", "Date: 2026-03-21", "Qty Description Unit Price Amount",
             "2 Napkins 5.00 20.00", "1 Cups 4.00 4.00", "Subtotal: 24.00", "Sales Tax: 1.98", "Total Due: USD 25.98"]


def _flagged_lines(c, doc_id):
    return [i["line_no"] for i in c.get(f"/web/api/invoices/{doc_id}").json()["result"]["line_items"] if i["fields_needing_review"]]


def test_apply_to_all_lines_marks_flagged_lines_as_checked(env):
    c = register(env)
    doc = upload(c, ODD_LINES, "odd-lines.pdf").json()
    assert _flagged_lines(c, doc["id"])                                    # 2 x 5.00 is not 20.00
    out = c.post(f"/web/api/invoices/{doc['id']}/category", json={"category": "supplies", "all_lines": True}).json()
    lines = out["result"]["line_items"]
    assert not any(i["fields_needing_review"] for i in lines) and any(i.get("checked") for i in lines)
    assert "line_items" not in out["result"]["fields_needing_review"]
    # Still undone by clicking "Checked" on the line.
    n = next(i["line_no"] for i in lines if i.get("checked"))
    back = c.post(f"/web/api/invoices/{doc['id']}/edit", json={"line_items": [{"line_no": n, "checked": False}]}).json()
    assert n in [i["line_no"] for i in back["result"]["line_items"] if i["fields_needing_review"]]


def test_choosing_one_line_category_checks_that_line_only(env):
    c = register(env)
    doc = upload(c, ODD_LINES, "odd-lines.pdf").json()
    flagged = _flagged_lines(c, doc["id"])
    out = c.post(f"/web/api/invoices/{doc['id']}/category", json={"category": "supplies", "line_no": flagged[0]}).json()
    target = next(i for i in out["result"]["line_items"] if i["line_no"] == flagged[0])
    assert target.get("checked") and not target["fields_needing_review"]


def test_changing_only_the_invoice_category_does_not_check_lines(env):
    c = register(env)
    doc = upload(c, ODD_LINES, "odd-lines.pdf").json()
    before = _flagged_lines(c, doc["id"])
    c.post(f"/web/api/invoices/{doc['id']}/category", json={"category": "supplies"})
    assert _flagged_lines(c, doc["id"]) == before


# --- Bookkeeper review 2026-12-22.

def test_i_categorize_in_quickbooks_is_saved_per_account(env):
    c = register(env)
    assert c.get("/web/api/me").json()["settings"] == {"categories_in_quickbooks": False, "categories_asked": False}
    r = c.post("/web/api/settings", json={"name": "categories_in_quickbooks", "value": True})
    assert r.status_code == 200 and r.json()["settings"]["categories_in_quickbooks"] is True
    assert c.get("/web/api/me").json()["settings"]["categories_in_quickbooks"] is True
    other = register(env, email="someone-else@acme.test")
    assert other.get("/web/api/me").json()["settings"]["categories_in_quickbooks"] is False
    assert c.post("/web/api/settings", json={"name": "plan", "value": True}).status_code == 422
    c.post("/web/api/settings", json={"name": "categories_in_quickbooks", "value": False})
    assert c.get("/web/api/me").json()["settings"]["categories_in_quickbooks"] is False


def test_the_page_hides_categories_when_they_are_done_in_quickbooks():
    assert "const catsOff = () =>" in APP and "function quickbooksCategoriesCard()" in APP
    assert "if (!tc || catsOff()) return null;" in APP                                   # invoice card
    assert 'catsOff() ? null : h("th", {}, "Tax category")' in APP                        # list + lines
    assert 'catsOff() ? null : catBulk' in APP                                            # bulk "Set tax category"
    assert '...(catsOff() ? [] : ["Category"])' in APP and 'catsOff() ? null : h("td", {}, catCell(r, i))' in APP
    assert "const n = catsOff() ? 0 :" in APP                                             # no "categories to check"


def test_a_line_that_is_not_an_item_can_be_removed_and_is_kept_in_history(env):
    c = register(env)
    doc = upload(c).json()
    lines = c.get(f"/web/api/invoices/{doc['id']}").json()["result"]["line_items"]
    assert len(lines) == 3
    r = c.post(f"/web/api/invoices/{doc['id']}/edit", json={"line_items": [{"line_no": 3, "remove": True}]})
    assert r.status_code == 200
    out = r.json()
    assert [i["line_no"] for i in out["result"]["line_items"]] == [1, 2]
    assert out["result"]["removed_lines"][0]["line_no"] == 3
    assert out["result"]["line_items_total"] == "97.50"                     # 82.50 + 15.00
    assert any("Line 3 removed" in e["text"] for e in out["history"])
    assert c.post(f"/web/api/invoices/{doc['id']}/edit", json={"line_items": [{"line_no": 3, "remove": True}]}).status_code == 422


def test_editing_a_line_total_updates_the_sum_of_line_items(env):
    c = register(env)
    doc = upload(c).json()
    out = c.post(f"/web/api/invoices/{doc['id']}/edit", json={"line_items": [{"line_no": 3, "line_total": "12.50"}]}).json()
    assert out["result"]["line_items_total"] == "110.00"


def test_quick_fixes_on_the_pages():
    assert '"Upload an invoice"' not in APP and "dropzone(true)" not in APP          # no upload box on Overview
    assert '`${f.path || f.name} (${what === "invoices" ? "bank statements only" : "invoices only"})`' in APP
    assert 'removeBtn(it)' in APP and '{line_no: it.line_no, remove: true}' in APP
    assert '"Upload bank & card statements"' in APP and '"Bank & card statements"' in APP


def test_the_categories_question_is_asked_once_on_the_upload_pages(env):
    # Owner request 2026-12-22: ask "Do you categorize in QuickBooks?" once, so QBO users never see category flags.
    assert "holdBanner(), limitBanner(), categoriesQuestion()," in APP                    # invoice upload page
    assert "holdBanner(), limitBanner(), categoriesQuestion(), upload," in APP            # statement upload page
    assert "if (set.categories_asked || set.categories_in_quickbooks) return categoriesSwitch();" in APP
    assert '"Yes, I categorize in QuickBooks"' in APP and '"No, suggest categories for me"' in APP
    c = register(env)
    c.post("/web/api/settings", json={"name": "categories_asked", "value": True})
    assert c.get("/web/api/me").json()["settings"] == {"categories_in_quickbooks": False, "categories_asked": True}


def test_the_categories_choice_stays_on_the_upload_pages_after_the_first_answer(env):
    # Owner request 2026-12-31: the choice must always be available, not only before the first upload.
    assert "box.replaceWith(categoriesSwitch());" in APP                         # the question turns into the switch
    assert '"Suggest tax categories for me"' in APP
    assert '{name: "categories_in_quickbooks", value: !box.checked}' in APP       # on = suggest, off = QuickBooks
    c = register(env)
    for value in (True, False, True):
        c.post("/web/api/settings", json={"name": "categories_in_quickbooks", "value": value})
        assert c.get("/web/api/me").json()["settings"]["categories_in_quickbooks"] is value
