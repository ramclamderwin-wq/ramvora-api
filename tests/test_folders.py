"""Folders: one person keeping invoices for several clients apart (owner request 2026-12-02).

Every test here failed before folders existed (no /folders routes, no folder_id on uploads,
no folder filter, column or per-folder category memory)."""
from __future__ import annotations

import csv
import io
import os
import sqlite3

from tests.test_tax_categories import FUEL, ODD, pdf
from tests.test_web_app import PASSWORD, env, register  # noqa: F401 (fixture)


def upload(c, lines, folder_id=None, name="inv.pdf"):
    data = {"folder_id": folder_id} if folder_id else {}
    r = c.post("/web/api/invoices", files={"file": (name, pdf(lines), "application/pdf")}, data=data)
    assert r.status_code == 200, r.text
    return r.json()


def folder(c, name):
    r = c.post("/web/api/folders", json={"name": name})
    assert r.status_code == 200, r.text
    return r.json()


def listing(c, **params):
    return c.get("/web/api/invoices", params=params).json()


def test_create_list_rename_and_names_are_encrypted(env):
    c = register(env)
    a = folder(c, "  Smith   Bakery ")
    assert a["name"] == "Smith Bakery"
    folder(c, "Acme Plumbing")
    names = [f["name"] for f in c.get("/web/api/folders").json()["items"]]
    assert names == ["Acme Plumbing", "Smith Bakery"]
    r = c.post(f"/web/api/folders/{a['id']}/rename", json={"name": "Smith's Bakery"})
    assert r.status_code == 200 and r.json()["name"] == "Smith's Bakery"
    with sqlite3.connect(os.environ["DATABASE_PATH"]) as conn:
        stored = [row[0] for row in conn.execute("SELECT name_enc FROM folders")]
    assert stored and all("smith" not in s.lower() and "acme" not in s.lower() for s in stored)


def test_bad_names_are_refused(env):
    c = register(env)
    folder(c, "Smith Bakery")
    for bad in ("", "   ", "x" * 61, "Unfiled", "smith bakery"):
        r = c.post("/web/api/folders", json={"name": bad})
        assert r.status_code == 422, bad


def test_upload_into_a_folder_and_filter_by_it(env):
    c = register(env)
    a, b = folder(c, "Smith Bakery"), folder(c, "Acme Plumbing")
    d1 = upload(c, FUEL, a["id"])
    assert (d1["folder_id"], d1["folder_name"]) == (a["id"], "Smith Bakery")
    upload(c, ODD, b["id"])
    upload(c, ODD)
    assert listing(c)["total"] == 3
    assert [d["id"] for d in listing(c, folder=a["id"])["items"]] == [d1["id"]]
    assert listing(c, folder=b["id"])["total"] == 1
    un = listing(c, folder="unfiled")
    assert un["total"] == 1 and un["items"][0]["folder_id"] is None
    assert listing(c, q="smith")["total"] == 1  # search finds the folder name too
    counts = {f["name"]: f["count"] for f in c.get("/web/api/folders").json()["items"]}
    assert counts == {"Smith Bakery": 1, "Acme Plumbing": 1}
    assert c.get("/web/api/folders").json()["unfiled"] == 1


def test_upload_without_a_folder_still_works_as_before(env):
    c = register(env)
    doc = upload(c, FUEL)
    assert doc["folder_id"] is None and doc["folder_name"] is None


def test_someone_elses_folder_cannot_be_used_or_changed(env):
    c = register(env)
    a = folder(c, "Smith Bakery")
    doc = upload(c, FUEL)
    other = register(env, "other@corp.test")
    r = other.post("/web/api/invoices", files={"file": ("f.pdf", pdf(FUEL), "application/pdf")},
                   data={"folder_id": a["id"]})
    assert r.status_code == 404
    assert other.post(f"/web/api/folders/{a['id']}/rename", json={"name": "Mine"}).status_code == 404
    assert other.post(f"/web/api/folders/{a['id']}/delete").status_code == 404
    assert other.get("/web/api/folders").json()["items"] == []
    # Moving someone else's invoice does nothing; moving into someone else's folder is refused.
    mine = folder(other, "Mine")
    assert other.post("/web/api/invoices/move", json={"ids": [doc["id"]], "folder_id": mine["id"]}).json()["moved"] == 0
    own = upload(other, FUEL)
    assert other.post("/web/api/invoices/move", json={"ids": [own["id"]], "folder_id": a["id"]}).status_code == 404
    assert c.get(f"/web/api/invoices/{doc['id']}").json()["folder_id"] is None


def test_move_to_a_folder_and_back_to_unfiled(env):
    c = register(env)
    a = folder(c, "Smith Bakery")
    d1, d2 = upload(c, FUEL), upload(c, ODD)
    assert c.post("/web/api/invoices/move", json={"ids": [d1["id"], d2["id"]], "folder_id": a["id"]}).json()["moved"] == 2
    assert listing(c, folder=a["id"])["total"] == 2
    assert c.post("/web/api/invoices/move", json={"ids": [d1["id"]], "folder_id": None}).json()["moved"] == 1
    assert [d["id"] for d in listing(c, folder="unfiled")["items"]] == [d1["id"]]


def test_deleting_a_folder_keeps_its_invoices(env):
    c = register(env)
    a = folder(c, "Smith Bakery")
    doc = upload(c, FUEL, a["id"])
    r = c.post(f"/web/api/folders/{a['id']}/delete")
    assert r.status_code == 200 and r.json()["moved_to_unfiled"] == 1
    kept = c.get(f"/web/api/invoices/{doc['id']}")
    assert kept.status_code == 200 and kept.json()["folder_id"] is None
    assert c.get("/web/api/folders").json()["items"] == []


def test_exports_have_a_folder_column_at_the_end(env):
    c = register(env)
    a = folder(c, "Smith Bakery")
    doc = upload(c, FUEL, a["id"])
    rows = list(csv.reader(io.StringIO(c.post("/web/api/invoices/export",
                                              json={"ids": [doc["id"]], "format": "csv"}).text)))
    assert rows[0][-1] == "folder" and rows[1][-1] == "Smith Bakery"
    assert rows[0][13:18] == ["tax_category", "schedule_c_line", "tax_category_status", "tax_category_note",
                              "edited_fields"]  # older columns stay where they were
    items = list(csv.reader(io.StringIO(c.post("/web/api/invoices/export",
                                               json={"ids": [doc["id"]], "format": "items_csv"}).text)))
    assert items[0][-1] == "folder" and items[1][-1] == "Smith Bakery"
    j = c.post("/web/api/invoices/export", json={"ids": [doc["id"]], "format": "json"}).json()
    assert j["invoices"][0]["folder"] == "Smith Bakery"


def test_each_folder_remembers_its_own_tax_category(env):
    """Two clients can book the same supplier differently."""
    c = register(env)
    a, b = folder(c, "Smith Bakery"), folder(c, "Acme Plumbing")
    first = upload(c, ODD, a["id"])
    c.post(f"/web/api/invoices/{first['id']}/category", json={"category": "supplies"})
    nxt = ODD[:3] + ["Invoice No: Z-2"] + ODD[4:]
    assert upload(c, nxt, a["id"])["result"]["tax_category"]["category"] == "supplies"
    assert upload(c, nxt, b["id"])["result"]["tax_category"]["category"] == "uncategorised"
    assert upload(c, nxt)["result"]["tax_category"]["category"] == "uncategorised"
    # Deleting the folder removes its memory; memory saved for Unfiled is untouched.
    unf = upload(c, ODD)
    c.post(f"/web/api/invoices/{unf['id']}/category", json={"category": "office_expense"})
    c.post(f"/web/api/folders/{a['id']}/delete")
    with sqlite3.connect(os.environ["DATABASE_PATH"]) as conn:
        keys = [k for (k,) in conn.execute("SELECT supplier_key FROM supplier_categories")]
    assert len(keys) == 1 and not keys[0].startswith("f:")


def test_a_multi_invoice_file_lands_in_one_folder_and_moves_together(env):
    from tests.test_qa_addendum9 import A, B, pdf as pages_pdf
    c = register(env)
    a, b = folder(c, "Smith Bakery"), folder(c, "Acme Plumbing")
    r = c.post("/web/api/invoices", files={"file": ("two.pdf", pages_pdf(A, B), "application/pdf")},
               data={"folder_id": a["id"]})
    assert r.status_code == 200, r.text
    ids = [d["id"] for d in r.json()["bundle"]]
    assert len(ids) == 2 and listing(c, folder=a["id"])["total"] == 2
    c.post("/web/api/invoices/move", json={"ids": [ids[1]], "folder_id": b["id"]})
    assert listing(c, folder=b["id"])["total"] == 2 and listing(c, folder=a["id"])["total"] == 0


def test_deleting_the_account_removes_its_folders(env):
    c = register(env)
    folder(c, "Smith Bakery")
    assert c.post("/web/api/account/delete", json={"password": PASSWORD, "confirm": "DELETE"}).status_code == 200
    with sqlite3.connect(os.environ["DATABASE_PATH"]) as conn:
        assert conn.execute("SELECT COUNT(*) FROM folders").fetchone()[0] == 0


def test_an_existing_database_upgrades_and_old_invoices_are_unfiled(env):
    """Staging already holds v7 data: the upgrade only adds; existing rows land in Unfiled."""
    c = register(env)
    doc = upload(c, FUEL)
    db = os.environ["DATABASE_PATH"]
    with sqlite3.connect(db) as conn:  # put the database back the way v7 left it
        conn.execute("DROP TABLE folders")
        conn.execute("ALTER TABLE invoice_documents DROP COLUMN folder_id")
        conn.execute("PRAGMA user_version=7")
    from app.security import init_db
    init_db()
    with sqlite3.connect(db) as conn:
        assert conn.execute("PRAGMA user_version").fetchone()[0] >= 8
    assert c.get(f"/web/api/invoices/{doc['id']}").json()["folder_id"] is None
    assert listing(c, folder="unfiled")["total"] == 1
    a = folder(c, "Smith Bakery")
    assert c.post("/web/api/invoices/move", json={"ids": [doc["id"]], "folder_id": a["id"]}).json()["moved"] == 1


# ---- folders inside folders (owner request 2026-12-23)

def sub(c, name, parent):
    r = c.post("/web/api/folders", json={"name": name, "parent_id": parent["id"]})
    assert r.status_code == 200, r.text
    return r.json()


def test_a_folder_can_be_made_inside_a_folder(env):
    c = register(env)
    smith = folder(c, "Smith Bakery")
    y25 = sub(c, "2025", smith)
    assert (y25["parent_id"], y25["path"], y25["depth"]) == (smith["id"], "Smith Bakery / 2025", 1)
    acme = folder(c, "Acme Plumbing")
    sub(c, "2025", acme)                                     # same name inside another folder is fine
    items = c.get("/web/api/folders").json()["items"]
    assert [f["path"] for f in items] == ["Acme Plumbing", "Acme Plumbing / 2025", "Smith Bakery", "Smith Bakery / 2025"]
    assert next(f for f in items if f["id"] == smith["id"])["children"] == [y25["id"]]
    r = c.post("/web/api/folders", json={"name": "2025", "parent_id": smith["id"]})
    assert r.status_code == 422 and "inside" in r.json()["error"]["message"]


def test_invoices_go_in_a_folder_inside_a_folder(env):
    c = register(env)
    y25 = sub(c, "2025", folder(c, "Smith Bakery"))
    doc = upload(c, FUEL, y25["id"])
    assert doc["folder_name"] == "Smith Bakery / 2025"
    assert listing(c, folder=y25["id"])["total"] == 1


def test_folders_go_three_levels_deep(env):
    c = register(env)
    a = folder(c, "Smith Bakery")
    b = sub(c, "2025", a)
    q = sub(c, "Receipts", b)
    r = c.post("/web/api/folders", json={"name": "Too deep", "parent_id": q["id"]})
    assert r.status_code == 422 and "3 levels" in r.json()["error"]["message"]
    r = c.post("/web/api/folders", json={"name": "X", "parent_id": "0" * 32})
    assert r.status_code == 422


def test_a_folder_can_be_moved_inside_another_and_back(env):
    c = register(env)
    a, b = folder(c, "Smith Bakery"), folder(c, "2025")
    r = c.post(f"/web/api/folders/{b['id']}/move", json={"parent_id": a["id"]})
    assert r.status_code == 200 and r.json()["path"] == "Smith Bakery / 2025"
    r = c.post(f"/web/api/folders/{a['id']}/move", json={"parent_id": b["id"]})       # not inside itself
    assert r.status_code == 422
    r = c.post(f"/web/api/folders/{b['id']}/move", json={"parent_id": None})
    assert r.status_code == 200 and r.json()["path"] == "2025" and r.json()["parent_id"] is None


def test_deleting_a_folder_keeps_the_folders_inside_it(env):
    c = register(env)
    a = folder(c, "Smith Bakery")
    b = sub(c, "2025", a)
    doc = upload(c, FUEL, b["id"])
    assert c.post(f"/web/api/folders/{a['id']}/delete").status_code == 200
    items = c.get("/web/api/folders").json()["items"]
    assert [(f["path"], f["parent_id"]) for f in items] == [("2025", None)]
    assert c.get(f"/web/api/invoices/{doc['id']}").json()["folder_id"] == b["id"]


def test_deleting_a_folder_and_its_files_includes_the_folders_inside(env):
    c = register(env)
    a = folder(c, "Smith Bakery")
    b = sub(c, "2025", a)
    keep = upload(c, ODD)
    upload(c, FUEL, b["id"])
    r = c.post(f"/web/api/folders/{a['id']}/delete", json={"delete_contents": True})
    assert r.status_code == 200 and r.json()["deleted"] == {"invoices": 1, "statements": 0}
    assert c.get("/web/api/folders").json()["items"] == []
    assert [d["id"] for d in listing(c)["items"]] == [keep["id"]]


def test_someone_elses_folder_cannot_be_used_as_a_parent(env):
    c = register(env)
    theirs = folder(c, "Theirs")
    c.cookies.clear()
    other = register(env, email="other@example.com")
    assert other.post("/web/api/folders", json={"name": "Mine", "parent_id": theirs["id"]}).status_code == 422
    mine = other.post("/web/api/folders", json={"name": "Mine"}).json()
    assert other.post(f"/web/api/folders/{mine['id']}/move", json={"parent_id": theirs["id"]}).status_code == 422
