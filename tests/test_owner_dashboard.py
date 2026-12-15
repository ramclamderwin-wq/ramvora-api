"""Owner dashboard: only the owner sees it, visitors are counted without cookies, nothing private leaks."""
from __future__ import annotations

from tests.test_web_app import env, register, upload  # noqa: F401  (pytest fixture + helpers)

from app.security import _connect

BROWSER = {"user-agent": "Mozilla/5.0 (iPhone; CPU iPhone OS 18_0 like Mac OS X) AppleWebKit/605.1.15 Safari/604.1"}


def test_owner_page_is_hidden_from_everyone_but_the_owner(env, monkeypatch):
    customer = register(env, "customer@acme.test")
    assert customer.get("/web/api/me").json()["is_owner"] is False
    # Not set at all: nobody is the owner.
    assert customer.get("/web/api/owner/summary").status_code == 404
    monkeypatch.setenv("OWNER_EMAILS", "boss@ramvora.test")
    assert customer.get("/web/api/owner/summary").status_code == 404
    # Signed out: asked to sign in, no numbers.
    from fastapi.testclient import TestClient
    from app.main import app
    assert TestClient(app).get("/web/api/owner/summary").status_code == 401


def test_owner_sees_signups_visitors_and_use(env, monkeypatch):
    monkeypatch.setenv("OWNER_EMAILS", " Boss@Ramvora.test , other@x.test")
    boss = register(env, "boss@ramvora.test")
    customer = register(env, "customer@acme.test")
    register(env, "second@acme.test")
    assert upload(customer).status_code == 200
    visitor = env.client
    for path, headers in [("/", BROWSER), ("/", BROWSER), ("/pricing?ref=facebook", BROWSER),
                          ("/", {**BROWSER, "referer": "https://www.reddit.com/r/SideProject/"})]:
        assert visitor.get(path, headers=headers).status_code == 200

    me = boss.get("/web/api/me").json()
    assert me["is_owner"] is True
    r = boss.get("/web/api/owner/summary")
    assert r.status_code == 200, r.text
    d = r.json()
    assert d["signups"]["today"] == 3 and d["signups"]["total"] == 3 and d["signups"]["verified"] == 3
    assert d["visitors"]["today"]["views"] == 4
    assert d["visitors"]["today"]["visitors"] == 1            # same browser, same day: one visitor
    pages = {p["path"]: p["views"] for p in d["visitors"]["top_pages"]}
    assert pages == {"/": 3, "/pricing": 1}
    sources = {s["source"]: s["views"] for s in d["visitors"]["sources"]}
    assert sources == {"direct": 2, "facebook": 1, "reddit.com": 1}
    assert d["activity"]["30d"]["saved"] >= 1 and d["activity"]["30d"]["pages_read"] >= 1
    assert d["activity"]["30d"]["active_accounts"] == 1
    assert sum(p["accounts"] for p in d["plans"]) == 3
    newest = {x["email"]: x for x in d["recent"]}
    assert newest["customer@acme.test"]["saved"] >= 1
    assert newest["customer@acme.test"]["email_masked"] == "cu••••@acme.test"
    assert len(d["visitors"]["series"]) == 30 and d["visitors"]["series"][-1]["views"] == 4


def test_robots_api_calls_and_files_are_not_counted_and_no_address_is_stored(env, monkeypatch):
    c = env.client
    c.get("/", headers={"user-agent": "Googlebot/2.1 (+http://www.google.com/bot.html)"})
    c.get("/", headers={"user-agent": "python-requests/2.32"})
    c.get("/health", headers=BROWSER)
    c.get("/sample-invoice.pdf", headers=BROWSER)
    c.get("/does-not-exist", headers=BROWSER)
    c.post("/web/api/login", json={"email": "a@b.test", "password": "x"}, headers=BROWSER)
    c.get("/docs", headers=BROWSER)  # the one real page view
    with _connect() as conn:
        assert [tuple(r) for r in conn.execute("SELECT path, views FROM site_page_views")] == [("/docs", 1)]
        stored = " ".join(str(v) for r in conn.execute("SELECT * FROM site_visitors") for v in r)
    assert "testclient" not in stored and "127.0.0.1" not in stored and "Mozilla" not in stored


def test_a_counting_failure_never_breaks_the_page(env, monkeypatch):
    import app.owner as owner

    def broken(*a, **k):
        raise RuntimeError("disk full")
    monkeypatch.setattr(owner, "_ensure", broken)
    assert env.client.get("/", headers=BROWSER).status_code == 200


def test_owner_page_loads_and_is_not_indexed(env):
    r = env.client.get("/owner")
    assert r.status_code == 200 and "Owner dashboard" in r.text
    assert r.headers["x-robots-tag"] == "noindex, nofollow" and r.headers["cache-control"] == "no-store"
    assert "script-src 'self' 'sha256-" in r.headers["content-security-policy"]
    assert "/web/api/owner/summary" in r.text


def test_app_shows_the_owner_link_only_to_the_owner():
    from pathlib import Path
    html = (Path(__file__).parent.parent / "app" / "static" / "app.html").read_text()
    assert 'if (ME.is_owner) $("nav").append(' in html and 'href: "/owner"' in html
