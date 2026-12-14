"""Shared helpers: database, rate limits, email queue, audit, the login guards and form tokens.

Ported from WacoIndex core.py (spec v1.27 §31, §32) with one change: the database is SQLite, not Postgres.
psycopg is LGPL-3.0, which is outside the sandbox's MIT/BSD/Apache rule; SQLite ships with Python.
"""
import hashlib
import hmac
import ipaddress
import json
import os
import re
import secrets
import sqlite3
import time
from datetime import date
from functools import wraps
from pathlib import Path
from urllib.parse import urlsplit

from flask import abort, current_app, flash, g, redirect, request, session, url_for
from itsdangerous import BadSignature, SignatureExpired, URLSafeTimedSerializer

EMAIL_RE = re.compile(r"^[^@\s]{1,64}@[^@\s]+\.[a-z]{2,}$")
SCHEMA = Path(__file__).resolve().parents[2] / "schema" / "schema.sql"


# ---- database ----------------------------------------------------------------------------------
def connect(path):
    con = sqlite3.connect(path, timeout=15, isolation_level=None)   # autocommit; transactions are explicit
    con.row_factory = sqlite3.Row
    con.execute("PRAGMA foreign_keys = ON")
    con.execute("PRAGMA busy_timeout = 15000")
    return con


def init_db(path):
    con = connect(path)
    had_users = con.execute("SELECT 1 FROM sqlite_master WHERE name = 'users'").fetchone()
    new_approvals = not con.execute("SELECT 1 FROM sqlite_master WHERE name = 'approvals'").fetchone()
    if had_users and "website" not in {r[1] for r in con.execute("PRAGMA table_info(users)")}:
        con.execute("ALTER TABLE users ADD COLUMN website TEXT")      # added Dec 14; optional at signup
    con.executescript(SCHEMA.read_text())
    if had_users and new_approvals:     # accounts made before approvals existed keep working
        con.execute("INSERT OR IGNORE INTO approvals (user_id) SELECT id FROM users")
    con.close()


def is_approved(user_id):
    return val("SELECT 1 FROM approvals WHERE user_id = ?", user_id) is not None


def manual_approval():
    return val("SELECT value FROM settings WHERE key = 'manual_approval'") == "1"


def db():
    if "db" not in g:
        g.db = connect(current_app.config["DATABASE"])
        g.db.execute("BEGIN IMMEDIATE")      # one write transaction per request, like the Postgres version
    return g.db


def close_db(exc=None):
    con = g.pop("db", None)
    if con is not None:
        con.execute("COMMIT" if exc is None else "ROLLBACK")
        con.close()


def q(sql, *args):
    return db().execute(sql, args).fetchall()


def one(sql, *args):
    return db().execute(sql, args).fetchone()


def val(sql, *args):
    row = one(sql, *args)
    return row[0] if row else None


def now():
    return time.time()


# ---- hashing and keys --------------------------------------------------------------------------
def digest(token: str) -> str:
    return hashlib.sha256(token.encode()).hexdigest()


def visitor_key() -> str:
    """sha256(daily salt + IP + UA). The salt is derived per day from the app secret, so no raw IP is stored."""
    salt = hmac.new(current_app.secret_key.encode(), date.today().isoformat().encode(), hashlib.sha256).hexdigest()
    return digest(salt + client_ip() + request.headers.get("User-Agent", "")[:200])


def client_ip() -> str:
    """The IP nginx sets in X-Real-IP (overwritten by nginx, never the client's X-Forwarded-For).
    IPv6 visitors are keyed by their /64 (§32.1)."""
    ip = request.headers.get("X-Real-IP") or request.remote_addr or ""
    try:
        addr = ipaddress.ip_address(ip)
    except ValueError:
        return ip
    if addr.version == 6:
        if addr.ipv4_mapped:
            return str(addr.ipv4_mapped)
        return str(ipaddress.ip_network(f"{addr}/64", strict=False))
    return str(addr)


# ---- rate limits (shared by every worker, kept across restarts) --------------------------------
def limit(name, n, seconds, key=None) -> bool:
    """True if this hit is allowed. Records the hit."""
    k = digest(key) if key else visitor_key()
    used = val("SELECT count(*) FROM rate_hits WHERE name = ? AND key = ? AND ts > ?", name, k, now() - seconds)
    if used >= n:
        return False
    q("INSERT INTO rate_hits (name, key) VALUES (?, ?)", name, k)
    return True


def limit_or_429(name, n, seconds, key=None):
    if not limit(name, n, seconds, key):
        abort(429)


# ---- email -------------------------------------------------------------------------------------
def absolute(endpoint, **values):
    """Links in emails come from the configured origin, never from the Host header (§31.3 rule 4)."""
    return current_app.config["ORIGIN"].rstrip("/") + url_for(endpoint, **values)


def send(to, kind, subject, body):
    q("INSERT INTO outbox (to_email, kind, subject, body) VALUES (?,?,?,?)", to, kind, subject, body)
    g.mail_queued = True


# ---- audit (§17) -------------------------------------------------------------------------------
def audit(action, target=None, actor=None, **detail):
    u = g.get("user")
    q("INSERT INTO audit_log (actor_user_id, action, target, detail) VALUES (?,?,?,?)",
      actor if actor is not None else (u["id"] if u else None), action, target, json.dumps(detail))


def say(message, bad=False):
    flash(message, "bad" if bad else "ok")


# ---- form tokens: proof the form came from a real page load (§27.5) ----------------------------
def _signer():
    return URLSafeTimedSerializer(current_app.secret_key, salt="sandbox-form")


def form_token(purpose: str) -> str:
    return _signer().dumps({"p": purpose, "t": time.time()})


def check_form_token(purpose: str, min_seconds=2, max_seconds=86400) -> bool:
    try:
        data = _signer().loads(request.form.get("ft", ""), max_age=max_seconds)
    except (BadSignature, SignatureExpired):
        return False
    return data.get("p") == purpose and time.time() - data.get("t", 0) >= min_seconds


# ---- CSRF for logged-in requests ---------------------------------------------------------------
def csrf_token():
    if "csrf" not in session:
        session["csrf"] = secrets.token_urlsafe(24)
    return session["csrf"]


def check_csrf():
    sent = request.form.get("csrf", "") or request.headers.get("X-CSRF-Token", "")
    if not sent or not hmac.compare_digest(sent, session.get("csrf", "")):
        abort(400)


# ---- who is logged in --------------------------------------------------------------------------
def load_user():
    g.user = None
    g.role = None
    uid, sv = session.get("uid"), session.get("sv")
    if not uid:
        return
    u = one("SELECT * FROM users WHERE id = ? AND status = 'active'", uid)
    ended = session.get("sid") and val("SELECT 1 FROM ended_sessions WHERE sid = ?", session["sid"])
    if not u or u["session_version"] != sv or u["email_verified_at"] is None or ended:
        session.clear()
        return
    g.user = u
    g.role = val("SELECT role FROM admin_users WHERE user_id = ?", u["id"])


def member(view):
    @wraps(view)
    def wrapped(*a, **kw):
        if not g.user:
            if request.path.startswith("/app/api/"):
                abort(401)
            return redirect(url_for("login", next=request.path))
        if request.method in ("POST", "DELETE"):
            check_csrf()
        return view(*a, **kw)
    return wrapped


def role_required(*roles):
    """Deny by default: a logged-in session AND an admin_users row with one of these roles (§26.1, §31.7)."""
    def deco(view):
        @wraps(view)
        def wrapped(*a, **kw):
            if not g.user:
                if request.path.startswith("/app/api/"):
                    abort(401)
                return redirect(url_for("login", next=request.path))
            if g.role not in roles:
                abort(403)
            if request.method in ("POST", "DELETE"):
                check_csrf()
            return view(*a, **kw)
        return wrapped
    return deco


operator = role_required("operator")
editor = role_required("operator", "editor")


def safe_next(target, default="/app"):
    """§31.6: only same-site relative paths after login."""
    if not target or not target.startswith("/") or target.startswith("//") or "\\" in target:
        return default
    if any(ord(ch) < 32 or ord(ch) == 127 for ch in target):
        return default
    parts = urlsplit(target)
    return default if parts.scheme or parts.netloc else target


def env(name, default=None):
    return os.environ.get(name, default)
