"""Web app accounts: people who sign in with email and password.

Kept separate from developer API keys:
- A *user* signs in to the web app with email + password and gets a session cookie.
- An *account* is the existing customer record (``api_keys`` row): plan, Stripe
  subscription and usage. Web users and API keys of the same account share them,
  so the web app and the API use one subscription and one monthly allowance.

Security choices (plain language):
- Passwords are hashed with scrypt (slow on purpose, salted per user). We never store
  or log the password itself.
- Sessions are long random tokens; only a hash is stored, so a database copy cannot be
  used to sign in. Sessions expire after 14 days of inactivity and 30 days at most.
- Email links (verify, reset) are random, single-use, short-lived and stored hashed.
- Repeated wrong passwords lock the account for 15 minutes.
"""
from __future__ import annotations

import hashlib
import hmac
import secrets
from datetime import datetime, timedelta, timezone
from typing import Any

from app.products import default_product
from app.security import _connect, hash_key

SCRYPT_N, SCRYPT_R, SCRYPT_P = 2 ** 14, 8, 1
MIN_PASSWORD = 10
MAX_PASSWORD = 200
LOCK_AFTER = 10
LOCK_MINUTES = 15
SESSION_IDLE_DAYS = 14
SESSION_MAX_DAYS = 30
VERIFY_HOURS = 24
RESET_MINUTES = 30


class AuthError(Exception):
    """Sign-in problem with a reason code the web layer turns into a message."""

    def __init__(self, code: str, message: str):
        super().__init__(message)
        self.code = code


def _now() -> datetime:
    return datetime.now(timezone.utc)


def _iso(dt: datetime) -> str:
    return dt.isoformat()


def normalise_email(email: str) -> str:
    return email.strip().lower()


# --------------------------------------------------------------------------- passwords

def hash_password(password: str) -> str:
    salt = secrets.token_bytes(16)
    digest = hashlib.scrypt(password.encode("utf-8"), salt=salt, n=SCRYPT_N, r=SCRYPT_R, p=SCRYPT_P, dklen=32)
    return f"scrypt${SCRYPT_N}${SCRYPT_R}${SCRYPT_P}${salt.hex()}${digest.hex()}"


def verify_password(password: str, stored: str) -> bool:
    try:
        scheme, n, r, p, salt_hex, digest_hex = stored.split("$")
        if scheme != "scrypt":
            return False
        digest = hashlib.scrypt(password.encode("utf-8"), salt=bytes.fromhex(salt_hex),
                                n=int(n), r=int(r), p=int(p), dklen=len(digest_hex) // 2)
    except (ValueError, TypeError):
        return False
    return hmac.compare_digest(digest.hex(), digest_hex)


_DUMMY_HASH = hash_password(secrets.token_urlsafe(16))  # equalises timing for unknown emails


def password_problem(password: str, email: str = "") -> str | None:
    """Return a plain-English reason the password is not acceptable, or None."""
    if len(password) < MIN_PASSWORD:
        return f"Use at least {MIN_PASSWORD} characters."
    if len(password) > MAX_PASSWORD:
        return f"Use at most {MAX_PASSWORD} characters."
    if email and password.lower() == normalise_email(email):
        return "Don't use your email address as your password."
    if len(set(password)) < 4:
        return "Choose a password that is harder to guess."
    return None


# --------------------------------------------------------------------------- users

def get_user(user_id: int) -> dict[str, Any] | None:
    with _connect() as conn:
        row = conn.execute("SELECT * FROM users WHERE id=?", (user_id,)).fetchone()
    return dict(row) if row else None


def get_user_by_email(email: str) -> dict[str, Any] | None:
    with _connect() as conn:
        row = conn.execute("SELECT * FROM users WHERE email=?", (normalise_email(email),)).fetchone()
    return dict(row) if row else None


def create_user(email: str, password: str, name: str | None = None) -> tuple[dict[str, Any], bool]:
    """Create an unverified user. Returns (user, created). An existing email is not changed."""
    email = normalise_email(email)
    existing = get_user_by_email(email)
    if existing:
        return existing, False
    now = _iso(_now())
    with _connect() as conn:
        cur = conn.execute(
            "INSERT INTO users(email,password_hash,name,created_at,password_changed_at) VALUES (?,?,?,?,?)",
            (email, hash_password(password), (name or "").strip()[:100] or None, now, now))
        user_id = cur.lastrowid
    return get_user(int(user_id)), True


def _new_account(conn, email: str) -> int:
    """A new customer record on the Free plan. Its API key is unusable until the
    customer creates one from the Developer page (only a hash of a random value is stored)."""
    free = default_product().free_plan
    limit = free.quota if free else 20
    now = _iso(_now())
    cur = conn.execute(
        """INSERT INTO api_keys(label,key_hash,monthly_limit,active,created_at,plan,subscription_status,key_issued)
           VALUES (?,?,?,1,?,?,'active',0)""",
        (email, hash_key("unissued_" + secrets.token_urlsafe(32)), limit, now, free.id if free else "free"))
    return int(cur.lastrowid)


def mark_verified(user_id: int) -> dict[str, Any]:
    """Confirm the email and attach the user to an account.

    If a paying API customer already exists with this email (signed up before the web
    app existed) and no web user is linked to it yet, the user joins that account, so
    the customer keeps one subscription. Otherwise a new Free account is created.
    """
    now = _iso(_now())
    with _connect() as conn:
        conn.execute("BEGIN IMMEDIATE")
        user = conn.execute("SELECT * FROM users WHERE id=?", (user_id,)).fetchone()
        if user is None:
            raise AuthError("not_found", "Account not found.")
        account_id = user["account_id"]
        if account_id is None:
            match = conn.execute(
                """SELECT k.id FROM api_keys k LEFT JOIN checkout_claims c ON c.api_key_id=k.id
                   WHERE (lower(k.label)=? OR lower(c.delivery_email)=?) AND k.stripe_customer_id IS NOT NULL
                   AND k.revoked_at IS NULL
                   AND NOT EXISTS (SELECT 1 FROM users u WHERE u.account_id=k.id)
                   ORDER BY k.id DESC LIMIT 1""",
                (user["email"], user["email"])).fetchone()
            account_id = int(match["id"]) if match else _new_account(conn, user["email"])
        conn.execute("UPDATE users SET email_verified_at=COALESCE(email_verified_at,?), account_id=? WHERE id=?",
                     (now, account_id, user_id))
    return get_user(user_id)


def authenticate(email: str, password: str) -> dict[str, Any]:
    """Check the password. Raises AuthError('invalid'|'locked'|'unverified')."""
    user = get_user_by_email(email)
    if user is None:
        verify_password(password, _DUMMY_HASH)
        raise AuthError("invalid", "That email and password don't match.")
    now = _now()
    if user["locked_until"] and datetime.fromisoformat(user["locked_until"]) > now:
        raise AuthError("locked", "Too many wrong passwords. Try again in 15 minutes, or reset your password.")
    if not verify_password(password, user["password_hash"]):
        failures = int(user["failed_logins"]) + 1
        lock = _iso(now + timedelta(minutes=LOCK_MINUTES)) if failures >= LOCK_AFTER else None
        with _connect() as conn:
            conn.execute("UPDATE users SET failed_logins=?, locked_until=? WHERE id=?",
                         (0 if lock else failures, lock, user["id"]))
        if lock:
            raise AuthError("locked", "Too many wrong passwords. Try again in 15 minutes, or reset your password.")
        raise AuthError("invalid", "That email and password don't match.")
    with _connect() as conn:
        conn.execute("UPDATE users SET failed_logins=0, locked_until=NULL WHERE id=?", (user["id"],))
    if not user["email_verified_at"]:
        raise AuthError("unverified", "Confirm your email address first. We can send the link again.")
    return user


def set_password(user_id: int, new_password: str) -> None:
    """Change the password and sign out every session (used by reset and change)."""
    now = _iso(_now())
    with _connect() as conn:
        conn.execute("UPDATE users SET password_hash=?, password_changed_at=?, failed_logins=0, locked_until=NULL WHERE id=?",
                     (hash_password(new_password), now, user_id))
        conn.execute("DELETE FROM sessions WHERE user_id=?", (user_id,))


def update_name(user_id: int, name: str) -> None:
    with _connect() as conn:
        conn.execute("UPDATE users SET name=? WHERE id=?", ((name or "").strip()[:100] or None, user_id))


# --------------------------------------------------------------------------- email links

def issue_email_token(user_id: int, kind: str) -> str:
    """Single-use link token ('verify' 24 h, 'reset' 30 min). Older unused ones stop working."""
    ttl = timedelta(hours=VERIFY_HOURS) if kind == "verify" else timedelta(minutes=RESET_MINUTES)
    raw = secrets.token_urlsafe(32)
    now = _now()
    with _connect() as conn:
        conn.execute("UPDATE email_tokens SET used_at=? WHERE user_id=? AND kind=? AND used_at IS NULL",
                     (_iso(now), user_id, kind))
        conn.execute("INSERT INTO email_tokens(user_id,kind,token_hash,created_at,expires_at) VALUES (?,?,?,?,?)",
                     (user_id, kind, hash_key(raw), _iso(now), _iso(now + ttl)))
    return raw


def consume_email_token(raw: str, kind: str) -> int | None:
    """Return the user id if the token is valid, unused and unexpired; mark it used."""
    now = _iso(_now())
    with _connect() as conn:
        conn.execute("BEGIN IMMEDIATE")
        row = conn.execute(
            "SELECT id,user_id FROM email_tokens WHERE token_hash=? AND kind=? AND used_at IS NULL AND expires_at>?",
            (hash_key(raw), kind, now)).fetchone()
        if not row:
            return None
        conn.execute("UPDATE email_tokens SET used_at=? WHERE id=?", (now, row["id"]))
    return int(row["user_id"])


def recent_token_count(user_id: int, kind: str, minutes: int = 60) -> int:
    since = _iso(_now() - timedelta(minutes=minutes))
    with _connect() as conn:
        return int(conn.execute("SELECT COUNT(*) n FROM email_tokens WHERE user_id=? AND kind=? AND created_at>=?",
                                (user_id, kind, since)).fetchone()["n"])


# --------------------------------------------------------------------------- sessions

def create_session(user_id: int) -> tuple[str, str]:
    """Return (raw session token, csrf token)."""
    raw, csrf = secrets.token_urlsafe(32), secrets.token_urlsafe(24)
    now = _now()
    with _connect() as conn:
        conn.execute("INSERT INTO sessions(token_hash,user_id,csrf_token,created_at,last_seen_at,expires_at) VALUES (?,?,?,?,?,?)",
                     (hash_key(raw), user_id, csrf, _iso(now), _iso(now), _iso(now + timedelta(days=SESSION_IDLE_DAYS))))
        conn.execute("DELETE FROM sessions WHERE expires_at<?", (_iso(now),))
    return raw, csrf


def get_session(raw: str) -> dict[str, Any] | None:
    """Look up a session; slide its idle expiry; enforce the absolute maximum."""
    if not raw:
        return None
    now = _now()
    with _connect() as conn:
        row = conn.execute("SELECT * FROM sessions WHERE token_hash=?", (hash_key(raw),)).fetchone()
        if not row:
            return None
        created = datetime.fromisoformat(row["created_at"])
        if datetime.fromisoformat(row["expires_at"]) < now or now - created > timedelta(days=SESSION_MAX_DAYS):
            conn.execute("DELETE FROM sessions WHERE token_hash=?", (row["token_hash"],))
            return None
        if now - datetime.fromisoformat(row["last_seen_at"]) > timedelta(minutes=5):
            conn.execute("UPDATE sessions SET last_seen_at=?, expires_at=? WHERE token_hash=?",
                         (_iso(now), _iso(now + timedelta(days=SESSION_IDLE_DAYS)), row["token_hash"]))
    return dict(row)


def delete_session(raw: str) -> None:
    with _connect() as conn:
        conn.execute("DELETE FROM sessions WHERE token_hash=?", (hash_key(raw),))


# --------------------------------------------------------------------------- website settings
# Choices a customer makes for their account on the website. Only names listed here are accepted.
SETTINGS = {"categories_in_quickbooks": False,   # True: hide RAMVORA's categories (they categorize in QuickBooks)
            "categories_asked": False}           # True once the customer answered "Do you categorize in QuickBooks?"


def get_settings(account_id: int) -> dict[str, Any]:
    with _connect() as conn:
        rows = conn.execute("SELECT name, value FROM account_settings WHERE account_id=?", (account_id,)).fetchall()
    out = dict(SETTINGS)
    for row in rows:
        if row["name"] in SETTINGS:
            out[row["name"]] = row["value"] == "1"
    return out


def set_setting(account_id: int, name: str, value: bool) -> dict[str, Any]:
    if name not in SETTINGS:
        raise ValueError("Unknown setting.")
    now = datetime.now(timezone.utc).isoformat()
    with _connect() as conn:
        conn.execute("INSERT INTO account_settings(account_id, name, value, updated_at) VALUES(?,?,?,?) "
                     "ON CONFLICT(account_id, name) DO UPDATE SET value=excluded.value, updated_at=excluded.updated_at",
                     (account_id, name, "1" if value else "0", now))
    return get_settings(account_id)
