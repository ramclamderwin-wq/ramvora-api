"""Owner page: how the website is doing (visitors, sign-ups, uploads, plans).

Who is the owner: the signed-in emails listed in the OWNER_EMAILS setting (comma
separated). When it is not set, nobody is the owner and the page answers "not found".

Visitors are counted on our own server, without cookies or outside trackers:
- only public website pages (not the API, files or the signed-in app's data calls);
- obvious robots (search engines, uptime checkers, scripts) are skipped;
- a visitor is a one-way hash of (address + browser + day + a server secret), so the
  same person counts once a day and nobody can be traced back from what is stored.
Counting must never break a page: every failure here is swallowed.

Everything the summary shows is read-only: it changes no customer data.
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
_TRACKED = re.compile(r"^/(?:$|pricing$|bank-statements$|sample$|products/[\w-]+$|docs(?:/[\w-]+)?$|legal/[\w-]+$"
                      r"|signup$|login$|app$|dashboard$)")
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
    if not _TRACKED.match(request.url.path):
        return False
    agent = request.headers.get("user-agent", "")
    return bool(agent) and not _BOT.search(agent)


def record_page_view(request: Request) -> None:
    """Count one page view. Called after the page was sent; never raises."""
    try:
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


def _days(now: datetime, n: int) -> list[str]:
    return [(now - timedelta(days=i)).strftime("%Y-%m-%d") for i in range(n - 1, -1, -1)]


def summary(now: datetime | None = None) -> dict[str, Any]:
    now = now or datetime.now(timezone.utc)
    today = now.strftime("%Y-%m-%d")
    series_days = _days(now, 30)
    first = series_days[0]
    since = {n: (now - timedelta(days=n)).isoformat() for n in (1, 7, 30)}
    pid = default_product().id
    with _connect() as conn:
        _ensure(conn)
        _prune(conn, now)
        one = lambda sql, *a: int(conn.execute(sql, a).fetchone()[0] or 0)  # noqa: E731

        def per_day(sql: str, *args) -> dict[str, int]:
            return {r[0]: int(r[1]) for r in conn.execute(sql, args).fetchall()}

        views = per_day("SELECT day, SUM(views) FROM site_page_views WHERE day>=? GROUP BY day", first)
        visitors = per_day("SELECT day, COUNT(*) FROM site_visitors WHERE day>=? GROUP BY day", first)
        signups = per_day("SELECT substr(created_at,1,10) d, COUNT(*) FROM users WHERE created_at>=? GROUP BY d", first)

        def total(series: dict[str, int], n: int) -> int:
            return sum(series.get(d, 0) for d in series_days[-n:])

        top_pages = [{"path": r[0], "views": int(r[1])} for r in conn.execute(
            "SELECT path, SUM(views) v FROM site_page_views WHERE day>=? GROUP BY path ORDER BY v DESC LIMIT 10",
            (first,)).fetchall()]
        sources = [{"source": r[0], "views": int(r[1])} for r in conn.execute(
            "SELECT source, SUM(views) v FROM site_sources WHERE day>=? GROUP BY source ORDER BY v DESC LIMIT 10",
            (first,)).fetchall()]

        users_total = one("SELECT COUNT(*) FROM users")
        users_verified = one("SELECT COUNT(*) FROM users WHERE email_verified_at IS NOT NULL")
        activity = {}
        for n in (7, 30):
            s = since[n]
            activity[f"{n}d"] = {
                "pages_read": one("SELECT COUNT(*) FROM api_usage WHERE used_at>=?", s),
                "active_accounts": one("SELECT COUNT(DISTINCT api_key_id) FROM api_usage WHERE used_at>=?", s),
                "saved": one("SELECT COUNT(*) FROM invoice_documents WHERE status='done' AND created_at>=?", s),
                "flagged": one("SELECT COUNT(*) FROM invoice_documents WHERE status='done' AND review_count>0 AND created_at>=?", s),
                "failed": one("SELECT COUNT(*) FROM invoice_documents WHERE status='failed' AND created_at>=?", s),
                "statements": one("SELECT COUNT(*) FROM bank_statements WHERE created_at>=?", s),
            }

        plan_names = {p.id: p.name for p in default_product().plans}
        plans = [{"plan": plan_names.get(r[0], (r[0] or "custom").title()), "accounts": int(r[1])} for r in conn.execute(
            """SELECT k.plan, COUNT(*) FROM api_keys k WHERE k.active=1 AND k.revoked_at IS NULL
               AND EXISTS (SELECT 1 FROM users u WHERE u.account_id=k.id) GROUP BY k.plan ORDER BY COUNT(*) DESC""").fetchall()]
        api_only = one("""SELECT COUNT(*) FROM api_keys k WHERE k.active=1 AND k.revoked_at IS NULL
                          AND NOT EXISTS (SELECT 1 FROM users u WHERE u.account_id=k.id)""")

        month_start = now.replace(day=1, hour=0, minute=0, second=0, microsecond=0).isoformat()
        recent = []
        for r in conn.execute(
                """SELECT u.email, u.created_at, u.email_verified_at, k.plan, k.monthly_limit, k.id AS kid,
                          (SELECT COUNT(*) FROM api_usage a WHERE a.api_key_id=k.id AND a.used_at>=?) AS pages,
                          (SELECT COUNT(*) FROM invoice_documents d WHERE d.account_id=k.id AND d.status='done') AS docs,
                          (SELECT MAX(a.used_at) FROM api_usage a WHERE a.api_key_id=k.id) AS last_used
                   FROM users u LEFT JOIN api_keys k ON k.id=u.account_id
                   ORDER BY u.created_at DESC LIMIT 25""", (month_start,)).fetchall():
            limit = int(r["monthly_limit"] or 0)
            recent.append({
                "email": r["email"], "email_masked": mask_email(r["email"]), "signed_up": r["created_at"],
                "verified": bool(r["email_verified_at"]),
                "plan": plan_names.get(r["plan"], (r["plan"] or "—").title()) if r["kid"] else "—",
                "pages_this_month": int(r["pages"] or 0), "monthly_limit": limit, "saved": int(r["docs"] or 0),
                "last_active": r["last_used"],
                "near_limit": bool(limit) and int(r["pages"] or 0) >= 0.8 * limit,
            })

    return {
        "generated_at": now.isoformat(), "today": today, "product": pid,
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
        "activity": activity,
        "plans": plans, "api_only_accounts": api_only,
        "recent": recent,
    }
