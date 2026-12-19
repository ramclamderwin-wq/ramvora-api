"""Owner report 2026-12-05: on a result from a file holding several invoices, pressing Next on the
original moves the picture to the next invoice's page but the results underneath stay on the first
invoice. The detail must list where each invoice of the file sits, and the page must switch results
when the picture moves onto another invoice's pages."""
from __future__ import annotations

from pathlib import Path

from tests.test_web_app import env, register  # noqa: F401 (fixture)
from tests.test_background_jobs import ocr, storage_key  # noqa: F401 (fixtures)


def test_each_result_knows_where_the_other_invoices_of_its_file_are(env):
    from tests.test_qa_addendum9 import A, B, pdf as pages_pdf
    c = register(env)
    r = c.post("/web/api/invoices", files={"file": ("two.pdf", pages_pdf(A, B), "application/pdf")})
    ids = [d["id"] for d in r.json()["bundle"]]
    assert len(ids) == 2
    for i in ids:
        d = c.get(f"/web/api/invoices/{i}").json()
        spots = d["file_invoices"]
        assert [s["id"] for s in spots] == ids                       # in page order
        assert [(s["page_start"], s["page_end"]) for s in spots] == [(1, 1), (2, 2)]
        assert all(s["status"] == "done" for s in spots)


def test_a_single_invoice_has_no_list(env):
    from tests.test_web_app import upload
    c = register(env)
    d = upload(c).json()
    assert c.get(f"/web/api/invoices/{d['id']}").json().get("file_invoices") in (None, [])


def test_another_account_never_sees_the_list(env):
    from tests.test_qa_addendum9 import A, B, pdf as pages_pdf
    c = register(env)
    ids = [d["id"] for d in c.post("/web/api/invoices", files={"file": ("two.pdf", pages_pdf(A, B), "application/pdf")}).json()["bundle"]]
    other = register(env, email="other@example.com")
    assert other.get(f"/web/api/invoices/{ids[0]}").status_code == 404


def test_page_switches_results_when_the_picture_moves_to_another_invoice():
    html = (Path(__file__).resolve().parents[1] / "app" / "static" / "app.html").read_text()
    assert "file_invoices" in html and "ORIGINAL_PAGE" in html


def test_invoices_from_a_large_background_file_know_their_neighbours(env, ocr):
    """Large files keep each invoice's own pages only, so the picture of a one-page receipt had no Next
    at all. Each result must list the other invoices of the same file so Next can move to them."""
    from app import jobs
    from tests.test_background_jobs import big
    c = register(env)
    job = c.post("/web/api/invoices", files={"file": ("stack.pdf", big(18), "application/pdf")}).json()["job"]
    jobs.run_until_idle()
    rows = c.get("/web/api/invoices", params={"job": job["id"], "limit": 100}).json()["items"]
    done = [r for r in rows if r["status"] == "done"]
    assert len(done) > 1
    d = c.get(f"/web/api/invoices/{done[0]['id']}").json()
    spots = d["file_invoices"]
    assert {s["id"] for s in spots if s["status"] == "done"} == {r["id"] for r in done}
    assert [s["page_start"] for s in spots] == sorted(s["page_start"] for s in spots)


def test_page_offers_next_invoice_for_large_file_results():
    html = (Path(__file__).resolve().parents[1] / "app" / "static" / "app.html").read_text()
    assert "nextSpot" in html and "prevSpot" in html
