"""AppFolio bill upload file (owner request 2026-12-11: "i need files to be able to be exported into
appfolio format"). Owner's choices: a best-guess layout (AppFolio doesn't publish its template) and
the property typed in the download window. Made-up invoices only. Existing exports are unchanged."""
from __future__ import annotations

import csv
import io
from pathlib import Path

from app import appfolio
from tests.test_quickbooks import doc
from tests.test_sales_invoices import sale, send
from tests.test_web_app import env, register, upload  # noqa: F401 (fixture)


def rows(text):
    assert text.endswith("\r\n")
    return list(csv.reader(io.StringIO(text)))


def test_one_bill_per_row_with_the_property_and_gl_account():
    text, p = appfolio.build([doc(), doc("d2", supplier="Staples", number="A-9", day="2026-04-02", total="42.10",
                                         category="office_expense")],
                             property_name="123 Main Street", accounts={"car_truck": "6110 Auto Expense"}, due_days=30)
    r = rows(text)
    assert r[0] == appfolio.COLUMNS == ["Payee Name", "Property", "Unit", "Bill Date", "Due Date", "GL Account",
                                        "Amount", "Reference", "Description"]
    assert r[1][:8] == ["Shell", "123 Main Street", "", "03/31/2026", "04/30/2026", "6110 Auto Expense", "598.95", "00017705"]
    assert r[2][:8] == ["Staples", "123 Main Street", "", "04/02/2026", "05/02/2026", "Office Supplies", "42.10", "A-9"]
    assert len(p.entries) == 2 and not p.skipped


def test_without_a_property_the_column_is_left_empty_and_due_is_the_bill_date():
    r = rows(appfolio.build([doc()])[0])
    assert r[1][1] == "" and r[1][3] == r[1][4] == "03/31/2026"


def test_day_first_dates():
    assert rows(appfolio.build([doc()], date_format="dmy")[0])[1][3] == "31/03/2026"


def test_invoices_that_cannot_go_in_are_left_out_with_a_reason():
    text, p = appfolio.build([doc(), sale(), doc("x", total=None), doc("c", kind="credit_note"), doc("e", currency="EUR")])
    assert len(rows(text)) == 2
    reasons = " ".join(s["reason"] for s in p.skipped)
    assert "bills you received" in reasons and "No total" in reasons and "EUR" in reasons
    assert "QuickBooks" not in reasons


def test_text_cannot_become_a_spreadsheet_formula():
    r = rows(appfolio.build([doc(supplier="=HYPERLINK(1)", number="+1")], property_name="@evil")[0])
    assert r[1][0].startswith("'=") and r[1][1] == "'@evil" and r[1][7] == "'+1"


def test_flags_show_in_the_description():
    r = rows(appfolio.build([doc(review=["invoice_date"])])[0])
    assert "RAMVORA: check date" in r[1][8]


def test_summary_for_the_download_window():
    s = appfolio.summary([doc(), doc("d2"), sale()])
    assert s["included"] == 2 and s["total"] == "1197.90" and len(s["skipped"]) == 1
    assert s["categories"] == [{"category": "car_truck", "count": 2, "default_account": "Car & Truck"}]


# --- website ----------------------------------------------------------------------------

def test_off_unless_switched_on(env, monkeypatch):
    monkeypatch.delenv("QUICKBOOKS_EXPORT", raising=False)
    monkeypatch.delenv("APPFOLIO_EXPORT", raising=False)
    c = register(env)
    d = upload(c).json()
    assert c.get("/web/api/me").json()["features"]["appfolio_export"] is False
    assert c.post("/web/api/invoices/appfolio", json={"ids": [d["id"]]}).status_code == 404


def test_website_download(env, monkeypatch):
    monkeypatch.setenv("APPFOLIO_EXPORT", "on")
    c = register(env)
    d = upload(c).json()
    s_ = send(c)
    assert c.get("/web/api/me").json()["features"]["appfolio_export"] is True
    info = c.post("/web/api/invoices/appfolio/check", json={"ids": [d["id"], s_["id"]]}).json()
    assert info["included"] == 1 and info["total"] == "108.25" and len(info["skipped"]) == 1
    r = c.post("/web/api/invoices/appfolio", json={"ids": [d["id"], s_["id"]], "property_name": "Oak Court"})
    assert r.status_code == 200 and 'filename="ramvora-appfolio-bills-1.csv"' in r.headers["content-disposition"]
    row = rows(r.text)[1]
    assert row[0] == "Acme Supplies LLC" and row[1] == "Oak Court" and row[3] == "03/15/2026" and row[6] == "108.25"
    assert c.post("/web/api/invoices/appfolio", json={"ids": [s_["id"]]}).status_code == 422       # nothing importable
    assert c.post("/web/api/invoices/appfolio", json={"ids": [d["id"]], "due_days": 999}).status_code == 422
    other = register(env, "other@corp.test")
    assert other.post("/web/api/invoices/appfolio/check", json={"ids": [d["id"]]}).status_code == 404


def test_quickbooks_switch_also_turns_it_on_and_it_can_be_turned_off_alone(env, monkeypatch):
    monkeypatch.setenv("QUICKBOOKS_EXPORT", "on")
    assert appfolio.enabled()
    monkeypatch.setenv("APPFOLIO_EXPORT", "off")
    assert not appfolio.enabled()


def test_the_invoice_history_offers_the_download():
    html = (Path(__file__).resolve().parents[1] / "app" / "static" / "app.html").read_text()
    assert 'mk("AppFolio…", () => appfolioDialog([...sel]))' in html and "/web/api/invoices/appfolio" in html
    assert "AppFolio does not publish its bill upload layout" in html
