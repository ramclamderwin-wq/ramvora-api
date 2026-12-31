"""Saved bank statements in folders, folder types (keep invoices and statements apart) and
whole-folder export (owner request 2026-12-08). Made-up statements only."""
from __future__ import annotations

import io
import zipfile

import pytest

from app import invoice_store
from app.security import delete_customer_local_data
from tests import statement_samples as ss
from tests.test_web_app import env, register, upload  # noqa: F401 (fixture)


@pytest.fixture
def on(env, monkeypatch):
    monkeypatch.setenv("BANK_STATEMENTS", "on")
    return env


def read(c, sample=ss.layout_a, folder_id="", name="statement.pdf"):
    data, _ = sample()
    return c.post("/web/api/statements/read", data={"folder_id": folder_id},
                  files={"file": (name, data, "application/pdf")})


def folder(c, name, kind="both"):
    r = c.post("/web/api/folders", json={"name": name, "kind": kind})
    assert r.status_code == 200, r.text
    return r.json()


def test_a_read_statement_is_saved_in_the_chosen_folder(on):
    c = register(on)
    f = folder(c, "Client A")
    st = read(c, folder_id=f["id"]).json()
    assert st["saved"] is True and st["folder_id"] == f["id"]
    listed = c.get("/web/api/statements", params={"folder": f["id"]}).json()
    assert listed["total"] == 1 and listed["items"][0]["folder_name"] == "Client A"
    assert listed["items"][0]["balance_matches"] is True and listed["items"][0]["transaction_count"] == 7
    opened = c.get(f"/web/api/statements/{st['id']}").json()
    assert len(opened["statement"]["transactions"]) == 7
    folders = c.get("/web/api/folders").json()
    assert folders["items"][0]["statements"] == 1 and folders["items"][0]["count"] == 0
    assert folders["unfiled_statements"] == 0


def test_saved_statements_are_encrypted_and_private_to_the_account(on):
    c = register(on)
    st = read(c).json()
    from app.security import _connect
    with _connect() as conn:
        raw = conn.execute("SELECT summary_enc, result_enc FROM bank_statements").fetchone()
    assert "SALARY" not in raw["result_enc"] and "statement.pdf" not in raw["summary_enc"]
    other = register(on, email="other@acme.test")
    assert other.get(f"/web/api/statements/{st['id']}").status_code == 404
    assert other.get("/web/api/statements").json()["total"] == 0
    assert other.post("/web/api/statements/delete", json={"ids": [st["id"]]}).json()["deleted"] == 0


def test_corrections_are_kept_and_the_totals_rechecked(on):
    c = register(on)
    st = read(c).json()
    rows = [{k: t[k] for k in ("date", "description", "money_out", "money_in", "balance")} for t in st["transactions"]]
    rows[0]["money_out"] = "246.60"        # a mistake: the totals stop adding up
    saved = c.post(f"/web/api/statements/{st['id']}/rows", json={"rows": rows}).json()
    assert saved["statement"]["transactions"][0]["money_out"] == "246.60"
    assert saved["statement"]["check"] == {"balance_matches": False, "difference": "-1.00"}
    assert c.get("/web/api/statements").json()["items"][0]["balance_matches"] is False


def test_a_highlighted_row_can_be_marked_as_checked_and_undone(on):
    """Owner request 2026-12-14: one click on "Check" marks a statement row as checked, like invoices."""
    c = register(on)
    st = read(c).json()
    rows = [{k: t[k] for k in ("date", "description", "money_out", "money_in", "balance")} for t in st["transactions"]]
    rows[2]["needs_review"] = True
    c.post(f"/web/api/statements/{st['id']}/rows", json={"rows": rows})
    assert c.get("/web/api/statements").json()["items"][0]["flagged_count"] == 1
    rows[2].update(needs_review=False, checked=True)
    saved = c.post(f"/web/api/statements/{st['id']}/rows", json={"rows": rows}).json()
    row = saved["statement"]["transactions"][2]
    assert row["checked"] is True and row["needs_review"] is False
    assert "checked" not in saved["statement"]["transactions"][0]
    assert c.get("/web/api/statements").json()["items"][0]["flagged_count"] == 0
    assert c.get(f"/web/api/statements/{st['id']}").json()["statement"]["transactions"][2]["checked"] is True
    rows[2].update(needs_review=True, checked=False)            # undo
    row = c.post(f"/web/api/statements/{st['id']}/rows", json={"rows": rows}).json()["statement"]["transactions"][2]
    assert row["needs_review"] is True and "checked" not in row


def test_the_statement_page_offers_a_check_button_per_row(env):
    html = env.client.get("/app").text
    assert "Mark row ${i + 1} as checked" in html and "checked: !!r.checked" in html


def test_card_statement_recheck_uses_the_card_formula(on):
    c = register(on)
    st = read(c, ss.card_statement).json()
    rows = [{k: t[k] for k in ("date", "description", "money_out", "money_in", "balance")} for t in st["transactions"]]
    saved = c.post(f"/web/api/statements/{st['id']}/rows", json={"rows": rows}).json()
    assert saved["statement"]["check"]["balance_matches"] is True


def test_move_delete_and_folder_delete_keep_statements(on):
    c = register(on)
    a, b = folder(c, "Client A"), folder(c, "Client B")
    st = read(c, folder_id=a["id"]).json()
    assert c.post("/web/api/statements/move", json={"ids": [st["id"]], "folder_id": b["id"]}).json()["moved"] == 1
    assert c.get("/web/api/statements", params={"folder": b["id"]}).json()["total"] == 1
    c.post(f"/web/api/folders/{b['id']}/delete")
    assert c.get("/web/api/statements", params={"folder": "unfiled"}).json()["total"] == 1   # kept, now Unfiled
    assert c.post("/web/api/statements/delete", json={"ids": [st["id"]]}).json()["deleted"] == 1
    assert c.get("/web/api/statements").json()["total"] == 0


def test_folder_types_keep_invoices_and_statements_apart(on):
    c = register(on)
    inv_only, st_only, both = folder(c, "Invoices A", "invoices"), folder(c, "Statements A", "statements"), folder(c, "Client C")
    assert {f["name"]: f["kind"] for f in c.get("/web/api/folders").json()["items"]} == {
        "Invoices A": "invoices", "Statements A": "statements", "Client C": "both"}
    # A statement cannot go into an invoices-only folder, and an invoice cannot go into a statements-only one.
    assert read(c, folder_id=inv_only["id"]).status_code == 422
    r = c.post("/web/api/invoices", data={"folder_id": st_only["id"]},
               files={"file": ("acme.pdf", __import__("tests.test_web_app", fromlist=["pdf_bytes"]).pdf_bytes(), "application/pdf")})
    assert r.status_code == 422 and "bank statements only" in r.json()["error"]["message"]
    st = read(c, folder_id=st_only["id"]).json()
    assert c.post("/web/api/statements/move", json={"ids": [st["id"]], "folder_id": inv_only["id"]}).status_code == 422
    inv = upload(c).json()
    assert c.post("/web/api/invoices/move", json={"ids": [inv["id"]], "folder_id": st_only["id"]}).status_code == 404
    assert c.post("/web/api/invoices/move", json={"ids": [inv["id"]], "folder_id": both["id"]}).json()["moved"] == 1
    # A folder's type can change only when nothing in it would be left out.
    r = c.post(f"/web/api/folders/{st_only['id']}/kind", json={"kind": "invoices"})
    assert r.status_code == 422 and "Move them" in r.json()["error"]["message"]
    assert c.post(f"/web/api/folders/{both['id']}/kind", json={"kind": "statements"}).status_code == 422
    assert c.post(f"/web/api/folders/{inv_only['id']}/kind", json={"kind": "both"}).json()["kind"] == "both"


def test_existing_folders_hold_both_and_folder_type_is_ignored_while_statements_are_off(env):
    c = register(env)
    f = c.post("/web/api/folders", json={"name": "Old style"}).json()
    assert f["kind"] == "both"
    g = c.post("/web/api/folders", json={"name": "Asked for statements", "kind": "statements"}).json()
    assert g["kind"] == "both"              # nothing changes for customers without bank statements
    assert "unfiled_statements" not in c.get("/web/api/folders").json()


def test_whole_folder_statement_export_is_one_zip_with_a_file_each(on):
    c = register(on)
    f = folder(c, "Client A")
    read(c, ss.layout_a, f["id"], "nov.pdf")
    read(c, ss.card_statement, f["id"], "card.pdf")
    read(c, ss.layout_b, "", "elsewhere.pdf")            # not in the folder
    r = c.post("/web/api/statements/export-folder", json={"folder": f["id"], "target": "desktop", "date_format": "dmy"})
    assert r.status_code == 200 and r.headers["content-type"] == "application/zip"
    z = zipfile.ZipFile(io.BytesIO(r.content))
    assert sorted(z.namelist()) == ["READ_ME.txt", "card-quickbooks-desktop.iif", "nov-quickbooks-desktop.iif"]
    assert "CCARD" in z.read("card-quickbooks-desktop.iif").decode()      # each statement keeps its account type
    assert "BANK" in z.read("nov-quickbooks-desktop.iif").decode()
    r = c.post("/web/api/statements/export-folder", json={"folder": f["id"], "target": "excel"})
    names = zipfile.ZipFile(io.BytesIO(r.content)).namelist()
    assert "all-statements-spreadsheet.csv" in names
    combined = zipfile.ZipFile(io.BytesIO(r.content)).read("all-statements-spreadsheet.csv").decode("utf-8-sig")
    assert combined.splitlines()[0] == "Statement,Date,Description,Money out,Money in,Balance,Category,Schedule C line"
    assert len(combined.splitlines()) == 1 + 7 + 3
    unfiled = c.post("/web/api/statements/export-folder", json={"folder": "unfiled", "target": "online"})
    assert zipfile.ZipFile(io.BytesIO(unfiled.content)).namelist() == ["elsewhere-quickbooks-online.csv", "READ_ME.txt"]


def test_whole_folder_invoice_export(on):
    c = register(on)
    f = folder(c, "Client A")
    ids = [upload(c, name=f"inv{i}.pdf").json()["id"] for i in range(3)]
    c.post("/web/api/invoices/move", json={"ids": ids[:2], "folder_id": f["id"]})
    r = c.post("/web/api/invoices/export-folder", json={"folder": f["id"], "format": "csv"})
    assert r.status_code == 200 and "Client-A-invoices-2" in r.headers["content-disposition"]
    assert len(r.text.strip().splitlines()) == 3                       # header + 2 invoices
    r = c.post("/web/api/invoices/export-folder", json={"folder": "unfiled", "format": "json"})
    assert r.status_code == 200 and "invoices-1" in r.headers["content-disposition"]


def test_statements_go_with_the_account_and_expire(on):
    c = register(on)
    read(c)
    from app.security import _connect
    with _connect() as conn:
        conn.execute("UPDATE bank_statements SET expires_at='2000-01-01T00:00:00+00:00'")
    assert invoice_store.purge_expired()["statements"] == 1
    read(c)
    with _connect() as conn:
        acct = conn.execute("SELECT account_id FROM bank_statements").fetchone()["account_id"]
    delete_customer_local_data(acct)
    with _connect() as conn:
        assert conn.execute("SELECT COUNT(*) FROM bank_statements").fetchone()[0] == 0


def test_website_has_folder_types_saved_statements_and_folder_export():
    html = open("app/static/app.html", encoding="utf-8").read()
    for needle in ('KIND_LABEL = {both: "Invoices and statements", invoices: "Invoices only", statements: "Bank & card statements only"}',
                   'uploadFolderPicker("statements")', 'foldersCard({what: "statements"', 'foldersCard({what: "invoices"',
                   "/web/api/statements/export-folder", "/web/api/invoices/export-folder", "/web/api/statements/move",
                   "/web/api/folders/${fo.id}/kind", "Corrections are saved automatically.", "savedStatementView(arg)"):
        assert needle in html, needle
    assert "Nothing is saved: if you leave or reload this page" not in html


# Re-check 18 notes (Claude in Chrome, 2026-12-08)

def test_folder_export_file_names_are_tidy(on):
    c = register(on)
    f = folder(c, "Chrome check - statements")
    read(c, folder_id=f["id"])
    r = c.post("/web/api/statements/export-folder", json={"folder": f["id"], "target": "desktop"})
    assert 'filename="ramvora-Chrome-check-statements-quickbooks-desktop.zip"' in r.headers["content-disposition"]
    g = folder(c, "Chrome check - invoices")
    inv = upload(c).json()
    c.post("/web/api/invoices/move", json={"ids": [inv["id"]], "folder_id": g["id"]})
    r = c.post("/web/api/invoices/export-folder", json={"folder": g["id"], "format": "csv"})
    assert 'filename="ramvora-Chrome-check-invoices-invoices-1.csv"' in r.headers["content-disposition"]


def test_single_statement_download_example_name_follows_the_account_type():
    html = open("app/static/app.html", encoding="utf-8").read()
    assert 'acct.placeholder = acctType.value === "credit_card" ? "Credit Card" : "Checking"' in html
    assert 'acctType.addEventListener("change", acctHint); acctHint();' in html
    assert "(a 3-page statement uses 3 pages)" in html


def test_a_suggested_category_can_be_confirmed_with_one_click(on):
    """Owner request 2026-12-14: "✓ Correct" on an amber "Please check" category confirms it as it is."""
    c = register(on)
    st = read(c).json()
    opened = c.get(f"/web/api/statements/{st['id']}").json()["statement"]["transactions"]
    i = next(n for n, t in enumerate(opened) if t.get("category_status") == "check" and t.get("category") != "uncategorised")
    cat = opened[i]["category"]
    d = c.post(f"/web/api/statements/{st['id']}/category", json={"row": i, "category": cat}).json()
    row = d["statement"]["transactions"][i]
    assert row["category"] == cat and row["category_status"] == "customer_set"
    html = c.get("/app").text
    assert "Confirm the category for row" in html and "✓ Correct" in html
