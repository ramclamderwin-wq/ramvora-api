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
    monkeypatch.setenv("OWNER_EMAILS", " Boss@Ramvora-owner.com , other@x.com")
    boss = register(env, "boss@ramvora-owner.com")
    customer = register(env, "customer@acmeshop.com")
    register(env, "second@acmeshop.com")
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
    # The owner's own account is a test account: left out unless asked for.
    assert d["signups"]["today"] == 2 and d["signups"]["total"] == 2 and d["signups"]["verified"] == 2
    assert d["tests_left_out"] == {"accounts": 1, "sign_ups": 1}
    assert d["visitors"]["today"]["views"] == 4
    assert d["visitors"]["today"]["visitors"] == 1            # same browser, same day: one visitor
    pages = {p["path"]: p["views"] for p in d["visitors"]["top_pages"]}
    assert pages == {"/": 3, "/pricing": 1}
    sources = {s["source"]: s["views"] for s in d["visitors"]["sources"]}
    assert sources == {"direct": 2, "facebook": 1, "reddit.com": 1}
    assert d["activity"]["30d"]["saved"] >= 1 and d["activity"]["30d"]["web_pages"] >= 1
    assert d["activity"]["30d"]["web_active"] == 1 and d["accounts"]["web"] == 2
    assert sum(p["accounts"] for p in d["plans"]) == 2
    newest = {x["email"]: x for x in d["recent"]}
    assert set(newest) == {"customer@acmeshop.com", "second@acmeshop.com"}
    assert newest["customer@acmeshop.com"]["saved"] >= 1
    assert newest["customer@acmeshop.com"]["email_masked"] == "cu••••@acmeshop.com"
    assert len(d["visitors"]["series"]) == 30 and d["visitors"]["series"][-1]["views"] == 4

    everything = boss.get("/web/api/owner/summary?include_tests=true").json()
    assert everything["signups"]["total"] == 3 and everything["tests_left_out"] is None
    assert {x["email"]: x["test"] for x in everything["recent"]}["boss@ramvora-owner.com"] is True


def test_active_accounts_never_exceed_the_accounts_they_are_part_of(env, monkeypatch):
    """Regression: '25 accounts used it' was shown next to '20 accounts in total' because API-only
    keys were counted as users of the website."""
    from app.security import create_api_key, record_usage
    monkeypatch.setenv("OWNER_EMAILS", "boss@ramvora-owner.com")
    boss = register(env, "boss@ramvora-owner.com")
    customer = register(env, "customer@acmeshop.com")
    assert upload(customer).status_code == 200
    for i in range(3):
        _, rec = create_api_key(f"Partner {i}")
        record_usage(int(rec["id"]))
    d = boss.get("/web/api/owner/summary").json()
    acc, a30 = d["accounts"], d["activity"]["30d"]
    assert acc["web"] == 1 and acc["api_only"] == 3
    assert a30["web_active"] == 1 <= acc["web"] and a30["api_active"] == 3 <= acc["api_only"]
    assert a30["web_active"] <= d["signups"]["verified"]
    assert len(d["api_only"]) == 3 and all(x["pages_this_period"] == 1 for x in d["api_only"])


def test_test_accounts_are_recognised_and_can_be_marked(env, monkeypatch):
    import app.owner as owner
    monkeypatch.setenv("OWNER_EMAILS", "boss@ramvora-owner.com")
    for email, test in [("boss@ramvora-owner.com", True), ("boss+decline@ramvora-owner.com", True),
                        ("derwin+chrome@ramvora.io", True), ("delivered+x@resend.dev", True),
                        ("tester@example.test", True), ("a@example.com", True),
                        ("jane@gmail.com", False), ("books@acmeshop.com", False), ("x@notramvora.io", False)]:
        assert owner.looks_like_test(email) is test, email

    boss = register(env, "boss@ramvora-owner.com")
    register(env, "jane@acmeshop.com")
    d = boss.get("/web/api/owner/summary").json()
    jane = [x for x in d["recent"] if x["email"] == "jane@acmeshop.com"][0]
    assert jane["test"] is False and d["signups"]["total"] == 1

    # Changing a mark needs the page's CSRF token, and only the owner may do it.
    no_csrf = boss.post("/web/api/owner/test-mark", json={"subject": jane["subject"], "test": True}, headers={"X-CSRF-Token": ""})
    assert no_csrf.status_code == 403
    assert boss.post("/web/api/owner/test-mark", json={"subject": jane["subject"], "test": True}).status_code == 200
    d = boss.get("/web/api/owner/summary").json()
    assert d["signups"]["total"] == 0 and d["recent"] == []
    assert boss.post("/web/api/owner/test-mark", json={"subject": jane["subject"], "test": False}).status_code == 200
    assert boss.get("/web/api/owner/summary").json()["signups"]["total"] == 1
    assert boss.post("/web/api/owner/test-mark", json={"subject": "account:1; DROP", "test": True}).status_code == 422
    customer = register(env, "real@acmeshop.com")
    assert customer.post("/web/api/owner/test-mark", json={"subject": jane["subject"], "test": True}).status_code == 404
    with _connect() as conn:
        assert conn.execute("SELECT COUNT(*) FROM admin_audit_log WHERE action='owner_mark_test'").fetchone()[0] == 2


def test_owner_and_test_visits_are_not_counted_as_visitors(env, monkeypatch):
    monkeypatch.setenv("OWNER_EMAILS", "boss@ramvora-owner.com")
    boss = register(env, "boss@ramvora-owner.com")
    real = register(env, "jane@acmeshop.com")
    boss.get("/", headers=BROWSER)
    boss.get("/app", headers=BROWSER)
    real.get("/pricing", headers=BROWSER)
    with _connect() as conn:
        assert [tuple(r) for r in conn.execute("SELECT path, views FROM site_page_views")] == [("/pricing", 1)]


def test_near_limit_uses_each_accounts_own_billing_period(env, monkeypatch):
    from app.security import record_usage
    monkeypatch.setenv("OWNER_EMAILS", "boss@ramvora-owner.com")
    boss = register(env, "boss@ramvora-owner.com")
    register(env, "jane@acmeshop.com")
    with _connect() as conn:
        acc = conn.execute("SELECT account_id FROM users WHERE email='jane@acmeshop.com'").fetchone()[0]
    me = boss.get("/web/api/owner/summary").json()
    limit = [x for x in me["recent"] if x["email"] == "jane@acmeshop.com"][0]["monthly_limit"]
    for _ in range(int(limit * 0.8)):
        record_usage(int(acc))
    d = boss.get("/web/api/owner/summary").json()
    jane = [x for x in d["recent"] if x["email"] == "jane@acmeshop.com"][0]
    assert jane["near_limit"] is True and jane["pages_this_period"] == int(limit * 0.8)
    assert d["accounts"]["near_limit"] == 1


def test_paid_plans_paid_with_stripe_test_cards_are_marked_as_test_payments(env, monkeypatch):
    monkeypatch.setenv("OWNER_EMAILS", "boss@ramvora-owner.com")
    monkeypatch.setenv("STRIPE_SECRET_KEY", "sk_test_dummy")
    boss = register(env, "boss@ramvora-owner.com")
    register(env, "jane@acmeshop.com")
    register(env, "sam@acmeshop.com")
    with _connect() as conn:
        conn.execute("""UPDATE api_keys SET plan='starter', subscription_id='sub_123' WHERE id=
                        (SELECT account_id FROM users WHERE email='jane@acmeshop.com')""")
        conn.execute("""UPDATE api_keys SET plan='business' WHERE id=
                        (SELECT account_id FROM users WHERE email='sam@acmeshop.com')""")
    d = boss.get("/web/api/owner/summary").json()
    assert d["payments_mode"] == "test"
    by = {x["email"]: x["payment"] for x in d["recent"]}
    assert by["jane@acmeshop.com"] == "test_payment" and by["sam@acmeshop.com"] == "set_by_admin"
    plans = {p["plan"]: p for p in d["plans"]}
    assert plans["Starter"]["test_payment"] == 1 and plans["Business"]["set_by_admin"] == 1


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


# ------------------------------------------------------------------ search engines

def test_search_engines_get_robots_sitemap_and_the_main_address(env, monkeypatch):
    monkeypatch.setenv("APP_BASE_URL", "https://ramvora.io")
    c = env.client
    robots = c.get("/robots.txt")
    assert robots.status_code == 200 and "Sitemap: https://ramvora.io/sitemap.xml" in robots.text
    for private in ("/owner", "/web/api/", "/v1/"):
        assert f"Disallow: {private}" in robots.text
    # /app is no longer blocked so Google can see its noindex (Search Console 2026-12-16): see test_search_console.
    assert "Disallow: /app\n" not in robots.text and c.get("/app").headers["x-robots-tag"] == "noindex"
    sm = c.get("/sitemap.xml")
    assert sm.status_code == 200 and sm.headers["content-type"].startswith("application/xml")
    assert "<loc>https://ramvora.io/</loc>" in sm.text and "<loc>https://ramvora.io/pricing</loc>" in sm.text
    assert "/app<" not in sm.text and "/owner" not in sm.text
    # Every public page names ramvora.io as its main address (the Render address is a copy).
    assert c.get("/pricing").headers["link"] == '<https://ramvora.io/pricing>; rel="canonical"'
    assert c.get("/").headers["link"] == '<https://ramvora.io/>; rel="canonical"'
    assert "link" not in c.get("/health").headers


def test_google_verification_tag_only_when_set(env, monkeypatch):
    assert "google-site-verification" not in env.client.get("/").text
    monkeypatch.setenv("GOOGLE_SITE_VERIFICATION", 'abc_DEF-123"><script>')
    page = env.client.get("/").text
    assert '<meta name="google-site-verification" content="abc_DEF-123script">' in page


def _set_used(account_id: int, pages: int) -> None:
    from app.security import record_usage
    for _ in range(pages):
        record_usage(account_id)


def test_owner_can_give_free_pages_that_raise_the_allowance_until_the_reset(env, monkeypatch):
    """Owner gives extra pages: the customer's allowance goes up now, an upload over the plan's limit
    goes through, the plan itself is untouched, and the gift is written to the audit log."""
    monkeypatch.setenv("OWNER_EMAILS", "boss@ramvora-owner.com")
    boss = register(env, "boss@ramvora-owner.com")
    customer = register(env, "customer@acmeshop.com")
    me = customer.get("/web/api/me").json()
    base = me["usage"]["monthly_limit"]
    with _connect() as conn:
        account_id = conn.execute("SELECT account_id FROM users WHERE email='customer@acmeshop.com'").fetchone()[0]
        plan_before = conn.execute("SELECT plan, monthly_limit FROM api_keys WHERE id=?", (account_id,)).fetchone()
    _set_used(account_id, base)                                   # plan used up
    assert upload(customer).status_code == 429

    subject = f"account:{account_id}"
    assert boss.post("/web/api/owner/give-pages", json={"subject": subject, "pages": 25}, headers={"X-CSRF-Token": ""}).status_code == 403
    r = boss.post("/web/api/owner/give-pages", json={"subject": subject, "pages": 25, "note": "tester"})
    assert r.status_code == 200, r.text
    assert r.json()["pages"] == 25 and r.json()["until"]
    usage = customer.get("/web/api/me").json()["usage"]
    assert usage["monthly_limit"] == base + 25 and usage["remaining"] == 25
    assert upload(customer).status_code == 200                    # now goes through

    with _connect() as conn:
        assert tuple(conn.execute("SELECT plan, monthly_limit FROM api_keys WHERE id=?", (account_id,)).fetchone()) == tuple(plan_before)
        assert conn.execute("SELECT COUNT(*) FROM admin_audit_log WHERE action='owner_give_pages' AND target=?", (subject,)).fetchone()[0] == 1

    row = {x["email"]: x for x in boss.get("/web/api/owner/summary").json()["recent"]}["customer@acmeshop.com"]
    assert row["bonus_pages"] == 25 and row["monthly_limit"] == base + 25 and row["resets"]
    found = boss.post("/web/api/owner/find", json={"email": "Customer@AcmeShop.com"}).json()
    assert found["subject"] == subject and found["bonus_pages"] == 25
    assert boss.post("/web/api/owner/find", json={"email": "nobody@acmeshop.com"}).status_code == 404

    # Taking them back returns the allowance to the plan's limit; pages already used stay used.
    assert boss.post("/web/api/owner/remove-pages", json={"subject": subject}).json() == {"removed": 25}
    assert customer.get("/web/api/me").json()["usage"]["monthly_limit"] == base
    with _connect() as conn:
        assert conn.execute("SELECT COUNT(*) FROM admin_audit_log WHERE action='owner_remove_pages'").fetchone()[0] == 1


def test_free_pages_end_at_the_next_monthly_reset(env, monkeypatch):
    from app.security import bonus_pages, grant_bonus_pages
    monkeypatch.setenv("OWNER_EMAILS", "boss@ramvora-owner.com")
    register(env, "customer@acmeshop.com")
    with _connect() as conn:
        account_id = conn.execute("SELECT account_id FROM users WHERE email='customer@acmeshop.com'").fetchone()[0]
    grant_bonus_pages(account_id, 40)
    assert bonus_pages(account_id) == 40
    with _connect() as conn:                                       # pretend it was given last month
        conn.execute("UPDATE bonus_pages SET window_end='2000-01-01T00:00:00+00:00'")
    assert bonus_pages(account_id) == 0


def test_only_the_owner_can_give_pages_and_amounts_are_checked(env, monkeypatch):
    monkeypatch.setenv("OWNER_EMAILS", "boss@ramvora-owner.com")
    boss = register(env, "boss@ramvora-owner.com")
    customer = register(env, "customer@acmeshop.com")
    with _connect() as conn:
        account_id = conn.execute("SELECT account_id FROM users WHERE email='customer@acmeshop.com'").fetchone()[0]
    subject = f"account:{account_id}"
    assert customer.post("/web/api/owner/give-pages", json={"subject": subject, "pages": 100}).status_code == 404
    assert customer.post("/web/api/owner/remove-pages", json={"subject": subject}).status_code == 404
    assert customer.post("/web/api/owner/find", json={"email": "boss@ramvora-owner.com"}).status_code == 404
    for bad in (0, -5, 10_001):
        assert boss.post("/web/api/owner/give-pages", json={"subject": subject, "pages": bad}).status_code == 422
    assert boss.post("/web/api/owner/give-pages", json={"subject": "user:3", "pages": 5}).status_code == 422
    assert boss.post("/web/api/owner/give-pages", json={"subject": "account:999999", "pages": 5}).status_code == 422
    with _connect() as conn:
        assert conn.execute("SELECT COUNT(*) FROM bonus_pages").fetchone()[0] == 0
    # A customer nobody gave pages to sees exactly what they saw before.
    from app.platform import quota_for
    from app.products import default_product
    from app.security import get_account
    acc = get_account(account_id)
    assert quota_for(acc, default_product().id) == int(acc["monthly_limit"])
