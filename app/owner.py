"""Owner page: how the website is doing (visitors, sign-ups, uploads, plans).

Who is the owner: the signed-in emails listed in the OWNER_EMAILS setting (comma
separated). When it is not set, nobody is the owner and the page answers "not found".

Visitors are counted on our own server, without cookies or outside trackers:
- only public website pages (not the API, files or the signed-in app's data calls);
- obvious robots (search engines, uptime checkers, scripts) are skipped;
- a visitor is a one-way hash of (address + browser + day + a server secret), so the
  same person counts once a day and nobody can be traced back from what is stored.
Counting must never break a page: every failure here is swallowed.

Our own and testing accounts are left out of the numbers (see looks_like_test); the owner
can mark any account as test or real, and switch tests back in to see everything.

The summary only reads. The one thing the owner can change here is the test mark, which is
kept in its own table (owner_test_flags) and never touches customer data.
"""
from __future__ import annotations

import hashlib
import logging
import os
import re
import secrets
from datetime import datetime, timedelta, timezone
from typing import Any
from urllib.parse import urlsplit

from fastapi import Request

from app.net import client_ip
from app.products import default_product
from app.security import _connect

logger = logging.getLogger("invoice_api")

VISITOR_DAYS = 90      # daily visitor hashes are kept this long, then deleted
PAGE_VIEW_DAYS = 400   # daily page counts (no personal data) are kept this long

# Public pages worth counting. Everything else (API, /web/api, files, /health) is not a page view.
TRACKED = re.compile(r"^/(?:$|pricing$|bank-statements$|sample$|products/[\w-]+$|docs(?:/[\w-]+)?$|legal/[\w-]+$"
                      r"|signup$|login$|app$|dashboard$|faq$|for-accountants-bookkeepers$)")
_BOT = re.compile(r"bot|crawl|spider|slurp|preview|monitor|uptime|pingdom|headless|lighthouse|python|curl|wget"
                  r"|httpx|go-http|java/|okhttp|node-fetch|axios|render|facebookexternalhit|scan", re.I)
_FALLBACK_SALT = secrets.token_hex(16)  # used only if the server has no secret configured


def owner_emails() -> set[str]:
    return {e.strip().lower() for e in os.getenv("OWNER_EMAILS", "").split(",") if e.strip()}


def is_owner(email: str | None) -> bool:
    return bool(email) and str(email).strip().lower() in owner_emails()


def _ensure(conn) -> None:
    conn.execute("""CREATE TABLE IF NOT EXISTS site_page_views (
        day TEXT NOT NULL, path TEXT NOT NULL, views INTEGER NOT NULL DEFAULT 0, PRIMARY KEY(day, path))""")
    conn.execute("""CREATE TABLE IF NOT EXISTS site_visitors (
        day TEXT NOT NULL, visitor TEXT NOT NULL, PRIMARY KEY(day, visitor))""")
    conn.execute("""CREATE TABLE IF NOT EXISTS site_sources (
        day TEXT NOT NULL, source TEXT NOT NULL, views INTEGER NOT NULL DEFAULT 0, PRIMARY KEY(day, source))""")


def _salt() -> str:
    return (os.getenv("API_KEY_ENCRYPTION_KEY") or os.getenv("API_ADMIN_KEY")
            or os.getenv("RESULTS_ENCRYPTION_KEY") or _FALLBACK_SALT)


def _source(request: Request) -> str:
    """Where the visitor came from: ?utm_source=… / ?ref=… if the link had one, else the other site's name."""
    tag = request.query_params.get("utm_source") or request.query_params.get("ref") or ""
    tag = re.sub(r"[^\w.-]", "", tag)[:40].lower()
    if tag:
        return tag
    referer = request.headers.get("referer", "")
    host = (urlsplit(referer).hostname or "").lower()
    if host.startswith("www."):
        host = host[4:]
    own = (request.url.hostname or "").lower().removeprefix("www.")
    if not host or host == own or host.endswith("ramvora.io") or host.endswith("onrender.com"):
        return "direct"
    return host[:60]


def should_count(request: Request, status: int, content_type: str) -> bool:
    if request.method != "GET" or status != 200 or not content_type.startswith("text/html"):
        return False
    if not TRACKED.match(request.url.path):
        return False
    agent = request.headers.get("user-agent", "")
    return bool(agent) and not _BOT.search(agent)


def _skip_signed_in(request: Request) -> bool:
    try:
        return signed_in_test_visitor(request)
    except Exception:  # never block counting on a lookup problem
        return False


def record_page_view(request: Request) -> None:
    """Count one page view. Called after the page was sent; never raises."""
    try:
        if _skip_signed_in(request):
            return  # the owner's and test accounts' own visits are not visitors
        day = datetime.now(timezone.utc).strftime("%Y-%m-%d")
        path = request.url.path.rstrip("/") or "/"
        visitor = hashlib.sha256(
            f"{_salt()}|{day}|{client_ip(request)}|{request.headers.get('user-agent', '')}".encode()).hexdigest()[:20]
        source = _source(request)
        with _connect() as conn:
            _ensure(conn)
            conn.execute("""INSERT INTO site_page_views(day,path,views) VALUES (?,?,1)
                            ON CONFLICT(day,path) DO UPDATE SET views=views+1""", (day, path))
            conn.execute("INSERT OR IGNORE INTO site_visitors(day,visitor) VALUES (?,?)", (day, visitor))
            conn.execute("""INSERT INTO site_sources(day,source,views) VALUES (?,?,1)
                            ON CONFLICT(day,source) DO UPDATE SET views=views+1""", (day, source))
    except Exception as exc:  # a counter must never break the website
        logger.warning("page_view_not_counted reason=%s", type(exc).__name__)


def _prune(conn, now: datetime) -> None:
    conn.execute("DELETE FROM site_visitors WHERE day<?", ((now - timedelta(days=VISITOR_DAYS)).strftime("%Y-%m-%d"),))
    old = (now - timedelta(days=PAGE_VIEW_DAYS)).strftime("%Y-%m-%d")
    conn.execute("DELETE FROM site_page_views WHERE day<?", (old,))
    conn.execute("DELETE FROM site_sources WHERE day<?", (old,))


def mask_email(email: str) -> str:
    name, _, domain = str(email).partition("@")
    return (name[:2] + "•" * max(1, min(len(name) - 2, 4)) + "@" + domain) if domain else "•••"


# --------------------------------------------------------------------------- test accounts
# Our own and testing accounts are left out of the numbers (the page has a switch to include them).
# Automatic: the owner's emails and their "+" aliases, our own @ramvora.io addresses, and the
# reserved test domains. The owner can mark any account as test / not test on the page.
_TEST_DOMAINS = ("resend.dev", "example.com", "example.org", "example.net", "ramvora.io")
_TEST_ENDINGS = (".test", ".example", ".invalid", ".localhost")


def looks_like_test(email: str | None) -> bool:
    email = str(email or "").strip().lower()
    name, _, domain = email.partition("@")
    if not domain:
        return False
    if email in owner_emails() or f"{name.split('+')[0]}@{domain}" in owner_emails():
        return True
    return domain in _TEST_DOMAINS or domain.endswith(tuple("." + d for d in _TEST_DOMAINS)) \
        or domain.endswith(_TEST_ENDINGS)


def _ensure_flags(conn) -> None:
    conn.execute("""CREATE TABLE IF NOT EXISTS owner_test_flags (
        subject TEXT PRIMARY KEY, test INTEGER NOT NULL, updated_at TEXT NOT NULL)""")


def _flags(conn) -> dict[str, bool]:
    _ensure_flags(conn)
    return {r[0]: bool(r[1]) for r in conn.execute("SELECT subject, test FROM owner_test_flags").fetchall()}


def set_test_flag(subject: str, test: bool, client_hash: str = "") -> None:
    """subject is "account:<id>" or "user:<id>" (a sign-up that never confirmed its email)."""
    if not re.fullmatch(r"(account|user):\d{1,12}", subject):
        raise ValueError("unknown account")
    now = datetime.now(timezone.utc).isoformat()
    with _connect() as conn:
        _ensure_flags(conn)
        conn.execute("""INSERT INTO owner_test_flags(subject,test,updated_at) VALUES (?,?,?)
                        ON CONFLICT(subject) DO UPDATE SET test=excluded.test, updated_at=excluded.updated_at""",
                     (subject, 1 if test else 0, now))
        conn.execute("""INSERT INTO admin_audit_log(created_at,actor,action,target,detail,client_hash,success)
                        VALUES (?,?,?,?,?,?,1)""", (now, "owner", "owner_mark_test", subject, "test" if test else "not test", client_hash))


def _test_sets(conn) -> tuple[set[int], set[int], dict[str, bool]]:
    """(test account ids, test user ids, flags). A manual mark always wins over the automatic rule."""
    flags = _flags(conn)
    accounts: set[int] = set()
    users: set[int] = set()
    for u in conn.execute("SELECT id, email, account_id FROM users").fetchall():
        subject = f"account:{u['account_id']}" if u["account_id"] else f"user:{u['id']}"
        test = flags.get(subject, looks_like_test(u["email"]))
        if test:
            users.add(int(u["id"]))
            if u["account_id"]:
                accounts.add(int(u["account_id"]))
    for k in conn.execute("""SELECT id FROM api_keys k WHERE NOT EXISTS (SELECT 1 FROM users u WHERE u.account_id=k.id)""").fetchall():
        if flags.get(f"account:{k['id']}"):
            accounts.add(int(k["id"]))
    return accounts, users, flags


def signed_in_test_visitor(request: Request) -> bool:
    """True when the browser is signed in as the owner or a test account: those visits aren't counted.
    Read-only lookup (does not extend the session)."""
    raw = request.cookies.get("rv_session", "")
    if not raw:
        return False
    from app.security import hash_key
    with _connect() as conn:
        row = conn.execute("""SELECT u.id, u.email, u.account_id FROM sessions s JOIN users u ON u.id=s.user_id
                              WHERE s.token_hash=? AND s.expires_at>?""",
                           (hash_key(raw), datetime.now(timezone.utc).isoformat())).fetchone()
        if not row:
            return False
        subject = f"account:{row['account_id']}" if row["account_id"] else f"user:{row['id']}"
        flags = _flags(conn)
    return flags.get(subject, looks_like_test(row["email"]))


def _audit(action: str, target: str, detail: str, client_hash: str = "") -> None:
    with _connect() as conn:
        conn.execute("""INSERT INTO admin_audit_log(created_at,actor,action,target,detail,client_hash,success)
                        VALUES (?,?,?,?,?,?,1)""", (datetime.now(timezone.utc).isoformat(), "owner", action, target, detail, client_hash))


def account_of(subject: str) -> int:
    m = re.fullmatch(r"account:(\d{1,12})", subject or "")
    if not m:
        raise ValueError("Free pages can only be given to an account that has confirmed its email.")
    return int(m.group(1))


def give_pages(subject: str, pages: int, note: str = "", client_hash: str = "") -> dict[str, Any]:
    from app.security import grant_bonus_pages
    account_id = account_of(subject)
    result = grant_bonus_pages(account_id, pages, note)
    _audit("owner_give_pages", subject, f"{int(pages)} pages" + (f" ({note[:80]})" if note else ""), client_hash)
    return result


def take_back_pages(subject: str, client_hash: str = "") -> int:
    from app.security import remove_bonus_pages
    removed = remove_bonus_pages(account_of(subject))
    _audit("owner_remove_pages", subject, f"{removed} pages", client_hash)
    return removed


def find_account(email: str) -> dict[str, Any] | None:
    """An account by its sign-in email, with this month's numbers, for the owner's 'give pages' box."""
    from app.platform import quota_for
    from app.security import bonus_pages, get_account, key_usage
    with _connect() as conn:
        u = conn.execute("SELECT id, email, account_id, email_verified_at FROM users WHERE email=?",
                         (str(email).strip().lower(),)).fetchone()
    if not u:
        return None
    out = {"email": u["email"], "verified": bool(u["email_verified_at"]),
           "subject": f"account:{u['account_id']}" if u["account_id"] else f"user:{u['id']}"}
    if u["account_id"]:
        acc = get_account(int(u["account_id"]))
        pid = default_product().id
        use = key_usage(int(u["account_id"]), quota_for(acc, pid), pid) if acc else {}
        out.update({"plan": (acc or {}).get("plan"), "pages_this_period": use.get("used", 0),
                    "monthly_limit": use.get("monthly_limit", 0), "bonus_pages": bonus_pages(int(u["account_id"]), pid)})
    return out


def payments_mode() -> str:
    key = os.getenv("STRIPE_SECRET_KEY", "")
    return "test" if key.startswith(("sk_test_", "rk_test_")) else ("live" if key else "off")


# --------------------------------------------------------------------------- summary

def _days(now: datetime, n: int) -> list[str]:
    return [(now - timedelta(days=i)).strftime("%Y-%m-%d") for i in range(n - 1, -1, -1)]


def summary(now: datetime | None = None, include_tests: bool = False) -> dict[str, Any]:
    from app.platform import quota_for
    from app.security import get_account, key_usage

    now = now or datetime.now(timezone.utc)
    today = now.strftime("%Y-%m-%d")
    series_days = _days(now, 30)
    first = series_days[0]
    since = {n: (now - timedelta(days=n)).isoformat() for n in (7, 30)}
    product = default_product()
    plan_names = {p.id: p.name for p in product.plans}
    free_ids = {p.id for p in product.plans if p.is_free}
    mode = payments_mode()
    with _connect() as conn:
        _ensure(conn)
        _prune(conn, now)
        test_accounts, test_users, flags = _test_sets(conn)
        skip_acc = set() if include_tests else test_accounts
        skip_usr = set() if include_tests else test_users

        def not_in(col: str, ids: set[int]) -> tuple[str, list[int]]:
            if not ids:
                return "", []
            return f" AND {col} NOT IN ({','.join('?' * len(ids))})", sorted(ids)

        one = lambda sql, *a: int(conn.execute(sql, a).fetchone()[0] or 0)  # noqa: E731

        def per_day(sql: str, *args) -> dict[str, int]:
            return {r[0]: int(r[1]) for r in conn.execute(sql, args).fetchall()}

        views = per_day("SELECT day, SUM(views) FROM site_page_views WHERE day>=? GROUP BY day", first)
        visitors = per_day("SELECT day, COUNT(*) FROM site_visitors WHERE day>=? GROUP BY day", first)
        uf, ua = not_in("id", skip_usr)
        signups = per_day(f"SELECT substr(created_at,1,10) d, COUNT(*) FROM users WHERE created_at>=?{uf} GROUP BY d", first, *ua)

        def total(series: dict[str, int], n: int) -> int:
            return sum(series.get(d, 0) for d in series_days[-n:])

        top_pages = [{"path": r[0], "views": int(r[1])} for r in conn.execute(
            "SELECT path, SUM(views) v FROM site_page_views WHERE day>=? GROUP BY path ORDER BY v DESC LIMIT 10",
            (first,)).fetchall()]
        sources = [{"source": r[0], "views": int(r[1])} for r in conn.execute(
            "SELECT source, SUM(views) v FROM site_sources WHERE day>=? GROUP BY source ORDER BY v DESC LIMIT 10",
            (first,)).fetchall()]

        users_total = one(f"SELECT COUNT(*) FROM users WHERE 1=1{uf}", *ua)
        users_verified = one(f"SELECT COUNT(*) FROM users WHERE email_verified_at IS NOT NULL{uf}", *ua)

        # Accounts, split by kind. Website = has a sign-in; API-only = an API key with no sign-in.
        live_key = "k.active=1 AND k.revoked_at IS NULL"
        has_user = "EXISTS (SELECT 1 FROM users u WHERE u.account_id=k.id)"
        accounts = {"web": [], "api": []}
        for k in conn.execute(f"""SELECT k.id, k.label, k.plan, k.subscription_id, k.key_hint, {has_user} AS web
                                 FROM api_keys k WHERE {live_key}""").fetchall():
            if int(k["id"]) in skip_acc:
                continue
            accounts["web" if k["web"] else "api"].append(k)
        ids = {kind: {int(k["id"]) for k in rows} for kind, rows in accounts.items()}

        def used(kind: str, n: int) -> tuple[int, int]:
            """(accounts that used it, pages read) in the last n days, for one kind of account."""
            if not ids[kind]:
                return 0, 0
            marks = ",".join("?" * len(ids[kind]))
            row = conn.execute(f"""SELECT COUNT(DISTINCT api_key_id), COUNT(*) FROM api_usage
                                   WHERE used_at>=? AND api_key_id IN ({marks})""", (since[n], *sorted(ids[kind]))).fetchone()
            return int(row[0] or 0), int(row[1] or 0)

        df, da = not_in("account_id", skip_acc)
        activity = {}
        for n in (7, 30):
            web_active, web_pages = used("web", n)
            api_active, api_pages = used("api", n)
            s = since[n]
            activity[f"{n}d"] = {
                "web_active": web_active, "api_active": api_active,
                "pages_read": web_pages + api_pages, "web_pages": web_pages, "api_pages": api_pages,
                "saved": one(f"SELECT COUNT(*) FROM invoice_documents WHERE status='done' AND created_at>=?{df}", s, *da),
                "flagged": one(f"SELECT COUNT(*) FROM invoice_documents WHERE status='done' AND review_count>0 AND created_at>=?{df}", s, *da),
                "failed": one(f"SELECT COUNT(*) FROM invoice_documents WHERE status='failed' AND created_at>=?{df}", s, *da),
                "statements": one(f"SELECT COUNT(*) FROM bank_statements WHERE created_at>=?{df}", s, *da),
            }

        def paid_kind(k) -> str | None:
            if (k["plan"] or "free") in free_ids:
                return None
            if not k["subscription_id"]:
                return "set_by_admin"
            if mode == "test" or str(k["key_hint"] or "").startswith("iia_test_"):
                return "test_payment"
            return "paid"

        plan_rows: dict[str, dict[str, int]] = {}
        for k in accounts["web"]:
            name = plan_names.get(k["plan"], (k["plan"] or "custom").title())
            row = plan_rows.setdefault(name, {"accounts": 0, "test_payment": 0, "set_by_admin": 0})
            row["accounts"] += 1
            kind = paid_kind(k)
            if kind in ("test_payment", "set_by_admin"):
                row[kind] += 1
        plans = sorted(({"plan": n, **v} for n, v in plan_rows.items()), key=lambda r: -r["accounts"])

        recent_rows = conn.execute(
            """SELECT u.id AS uid, u.email, u.created_at, u.email_verified_at, k.id AS kid, k.plan, k.subscription_id, k.key_hint,
                      (SELECT COUNT(*) FROM invoice_documents d WHERE d.account_id=k.id AND d.status='done') AS docs,
                      (SELECT MAX(a.used_at) FROM api_usage a WHERE a.api_key_id=k.id) AS last_used
               FROM users u LEFT JOIN api_keys k ON k.id=u.account_id
               ORDER BY u.created_at DESC LIMIT 40""").fetchall()
        api_rows = conn.execute(
            f"""SELECT k.id AS kid, k.label, k.plan, k.subscription_id, k.key_hint, k.created_at,
                       (SELECT MAX(a.used_at) FROM api_usage a WHERE a.api_key_id=k.id) AS last_used
                FROM api_keys k WHERE {live_key} AND NOT {has_user} ORDER BY k.created_at DESC LIMIT 40""").fetchall()

    # Usage this billing period, counted the same way the customer's own page counts it
    # (each account's own reset date, not the calendar month).
    from app.security import bonus_pages as _bonus, usage_window

    def period_usage(account_id: int) -> dict[str, int]:
        acc = get_account(account_id)
        if not acc:
            return {"used": 0, "monthly_limit": 0, "bonus": 0}
        u = key_usage(account_id, quota_for(acc, product.id), product.id)
        return {"used": int(u.get("used", 0)), "monthly_limit": int(u.get("monthly_limit", 0)),
                "bonus": _bonus(account_id, product.id), "resets": usage_window(account_id)[1]}

    near_limit = 0
    for kind in ("web", "api"):
        for account_id in ids[kind]:
            u = period_usage(account_id)
            if u["monthly_limit"] and u["used"] >= 0.8 * u["monthly_limit"]:
                near_limit += 1

    def plan_label(k) -> str:
        return plan_names.get(k["plan"], (k["plan"] or "—").title())

    recent = []
    for r in recent_rows:
        subject = f"account:{r['kid']}" if r["kid"] else f"user:{r['uid']}"
        is_test = (int(r["kid"]) in test_accounts) if r["kid"] else (int(r["uid"]) in test_users)
        if is_test and not include_tests:
            continue
        u = period_usage(int(r["kid"])) if r["kid"] else {"used": 0, "monthly_limit": 0, "bonus": 0}
        recent.append({
            "subject": subject, "email": r["email"], "email_masked": mask_email(r["email"]),
            "signed_up": r["created_at"], "verified": bool(r["email_verified_at"]),
            "plan": plan_label(r) if r["kid"] else "—", "payment": paid_kind(r) if r["kid"] else None,
            "pages_this_period": u["used"], "monthly_limit": u["monthly_limit"], "bonus_pages": u["bonus"],
            "resets": u.get("resets"), "saved": int(r["docs"] or 0),
            "last_active": r["last_used"], "test": is_test, "test_marked": subject in flags,
            "near_limit": bool(u["monthly_limit"]) and u["used"] >= 0.8 * u["monthly_limit"],
        })
        if len(recent) >= 25:
            break

    api_only = []
    for r in api_rows:
        is_test = int(r["kid"]) in test_accounts
        if is_test and not include_tests:
            continue
        u = period_usage(int(r["kid"]))
        api_only.append({
            "subject": f"account:{r['kid']}", "label": r["label"], "created": r["created_at"], "plan": plan_label(r),
            "payment": paid_kind(r), "pages_this_period": u["used"], "monthly_limit": u["monthly_limit"],
            "bonus_pages": u["bonus"], "resets": u.get("resets"), "last_active": r["last_used"], "test": is_test,
        })

    return {
        "generated_at": now.isoformat(), "today": today, "include_tests": include_tests,
        "payments_mode": mode,
        "tests_left_out": {"accounts": len(test_accounts), "sign_ups": len(test_users)} if not include_tests else None,
        "visitors": {
            "today": {"views": views.get(today, 0), "visitors": visitors.get(today, 0)},
            "7d": {"views": total(views, 7), "visitors": total(visitors, 7)},
            "30d": {"views": total(views, 30), "visitors": total(visitors, 30)},
            "series": [{"day": d, "views": views.get(d, 0), "visitors": visitors.get(d, 0)} for d in series_days],
            "top_pages": top_pages, "sources": sources,
        },
        "signups": {
            "today": signups.get(today, 0), "7d": total(signups, 7), "30d": total(signups, 30),
            "total": users_total, "verified": users_verified,
            "series": [{"day": d, "signups": signups.get(d, 0)} for d in series_days],
        },
        "accounts": {"web": len(ids["web"]), "api_only": len(ids["api"]), "near_limit": near_limit},
        "activity": activity,
        "plans": plans,
        "recent": recent,
        "api_only": api_only,
    }
