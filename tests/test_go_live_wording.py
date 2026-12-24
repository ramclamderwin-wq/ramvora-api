"""Go-live handoff 2026-12-22: pricing says pages are shared, billing page states cancellation and
refunds, and says plainly when payments are in Stripe test mode."""
from pathlib import Path

from tests.test_web_app import env, register  # noqa: F401 (fixture)

APP = Path("app/static/app.html").read_text(encoding="utf-8")


def test_pricing_page_says_one_shared_allowance(env, monkeypatch):
    monkeypatch.setenv("BANK_STATEMENTS", "on")
    from fastapi.testclient import TestClient
    from app.main import app
    html = TestClient(app).get("/pricing").text
    assert "Pay only for the products you use" not in html
    assert "One page allowance for everything" in html
    assert "RAMVORA plans: invoices, receipts and bank statements" in html


def test_docs_no_longer_say_each_product_is_billed_separately():
    text = Path("app/content/docs/platform.md").read_text(encoding="utf-8")
    assert "one item per product" not in text and "allowance for this product" not in text


def test_billing_page_states_cancellation_and_refunds():
    assert "Cancel any time from Manage billing: your paid plan stays until the end of the month" in APP
    assert "/legal/terms#5-cancellation-and-refunds" in APP


def test_billing_page_says_test_mode(env, monkeypatch):
    assert 'ME.payments_mode === "test"' in APP and "no real card is charged" in APP
    c = register(env)
    monkeypatch.setenv("STRIPE_SECRET_KEY", "sk_test_dummy")
    assert c.get("/web/api/me").json()["payments_mode"] == "test"
    monkeypatch.setenv("STRIPE_SECRET_KEY", "sk_live_dummy")
    assert c.get("/web/api/me").json()["payments_mode"] == "live"


def test_upgrade_rule_is_written_down():
    terms = Path("app/content/legal/terms.md").read_text(encoding="utf-8")
    assert "Moving from the Free plan to a paid plan starts a new monthly period on the day you pay" in terms
    assert "pages already used in the current period stay counted" in terms
    from fastapi.testclient import TestClient
    from app.main import app
    assert "Upgrading between paid plans keeps the pages already used this period counted" in TestClient(app).get("/pricing").text


def test_restricted_stripe_keys_are_accepted(monkeypatch):
    # Go-live handoff 2: the live key is a restricted key (rk_live_...). Nothing may require sk_.
    from app import security
    from app.owner import payments_mode
    for key, mode, prefix in (("rk_live_x", "live", "iia_live_"), ("rk_test_x", "test", "iia_test_"),
                              ("sk_live_x", "live", "iia_live_"), ("sk_test_x", "test", "iia_test_")):
        monkeypatch.setenv("STRIPE_SECRET_KEY", key)
        assert (payments_mode(), security._key_prefix()) == (mode, prefix)


def test_sign_in_is_easy_to_find_on_the_home_page():
    # Owner request 2026-12-23: people who already have an account need a Sign in at the start,
    # on phones too (the top-bar link was hidden on small screens).
    from fastapi.testclient import TestClient
    from app.main import app
    html = TestClient(app).get("/", headers={"accept": "text/html"}).text
    assert 'class="" id="nav-signin">Sign in</a>' in html
    assert 'Already have an account? <a href="/login">Sign in</a>' in html
