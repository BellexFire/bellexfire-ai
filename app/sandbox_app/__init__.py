"""BellexFire AI Sandbox app server (Flask via gunicorn on a unix socket, spec §24.28/§24.29).

nginx serves the public homepage and /assets as static files and sends only the dynamic paths here:
signup and login, passkeys, the workspace (/app) and /internal.
Login (spec §31): email link + passkey. No passwords."""
import os
from datetime import timedelta
from pathlib import Path

from flask import Flask, abort, g, get_flashed_messages, jsonify, render_template, request

SECURITY_HEADERS = {
    "X-Content-Type-Options": "nosniff",
    "X-Frame-Options": "DENY",
    "Referrer-Policy": "strict-origin-when-cross-origin",
    "Permissions-Policy": "geolocation=(), camera=(), microphone=(), interest-cohort=()",
    "Content-Security-Policy": ("default-src 'self'; img-src 'self' data:; style-src 'self'; script-src 'self'; "
                                "font-src 'self'; connect-src 'self'; frame-ancestors 'none'; base-uri 'self'; "
                                "form-action 'self'"),
}
APP_PREFIXES = ("/app", "/login", "/signup", "/verify", "/link/", "/logout", "/passkey/", "/internal")
ROOT = Path(__file__).resolve().parents[2]


def asset_version():
    try:
        return (ROOT / "static" / "VERSION").read_text().strip()
    except OSError:
        return "dev"


def create_app(config=None):
    app = Flask(__name__)
    origin = os.environ.get("SANDBOX_ORIGIN", "https://<YOUR_DOMAIN>")
    app.config.update(
        SECRET_KEY=os.environ.get("SANDBOX_SECRET_KEY", ""),
        DATABASE=os.environ.get("SANDBOX_DATABASE", "/var/lib/bxf-sandbox/sandbox.db"),
        OLLAMA_URL=os.environ.get("SANDBOX_OLLAMA_URL", "http://127.0.0.1:11434").rstrip("/"),
        ORG_NAME=os.environ.get("SANDBOX_ORG_NAME", "BellexFire AI Sandbox"),
        DAILY_MESSAGES=int(os.environ.get("SANDBOX_DAILY_MESSAGES", "40")),
        CONTEXT_TOKENS=int(os.environ.get("SANDBOX_CONTEXT_TOKENS", "8192")),
        ORIGIN=origin,
        RP_ID=os.environ.get("SANDBOX_RP_ID", "<YOUR_DOMAIN>"),
        RP_ORIGINS=[o.strip() for o in os.environ.get("SANDBOX_RP_ORIGINS", "https://<YOUR_DOMAIN>").split(",") if o.strip()],
        SESSION_COOKIE_NAME="bxs",
        SESSION_COOKIE_HTTPONLY=True,
        SESSION_COOKIE_SAMESITE="Lax",
        SESSION_COOKIE_SECURE=origin.startswith("https"),
        PERMANENT_SESSION_LIFETIME=timedelta(days=30),
        MAX_CONTENT_LENGTH=21 * 1024 * 1024,      # document uploads up to 20 MB
    )
    if config:
        app.config.update(config)
    if len(app.config["SECRET_KEY"]) < 32:
        raise RuntimeError("SANDBOX_SECRET_KEY must be at least 32 characters (check /etc/bxf-sandbox.env)")

    from . import accounts, chat, internal, mailer, passkeys
    from .core import close_db, csrf_token, init_db, load_user
    init_db(app.config["DATABASE"])

    @app.before_request
    def gate():
        if not request.path.startswith(APP_PREFIXES):
            abort(404)
        load_user()

    @app.teardown_request
    def done(exc):
        queued = g.get("mail_queued")
        close_db(exc)
        if queued and exc is None:
            mailer.soon(app)

    @app.after_request
    def headers(resp):
        for k, v in SECURITY_HEADERS.items():
            resp.headers.setdefault(k, v)
        resp.headers["Cache-Control"] = "no-store"
        resp.headers["X-Robots-Tag"] = "noindex, nofollow"
        return resp

    @app.context_processor
    def chrome():
        return {"v": asset_version(), "user": g.get("user"), "role": g.get("role"), "csrf_token": csrf_token,
                "messages": get_flashed_messages(with_categories=True), "org": app.config["ORG_NAME"],
                "contact_email": os.environ.get("SANDBOX_CONTACT_EMAIL", ""), "config": app.config}

    accounts.register(app)
    passkeys.register(app)
    chat.register(app)
    internal.register(app)

    def wants_json():
        return request.path.startswith(("/app/api/", "/passkey/", "/app/passkey/"))

    def page(code, title, lead, again="/app", again_text="Go to the workspace"):
        if wants_json():
            return jsonify(error=lead), code
        return render_template("message.html", title=title, lead=lead, again=again, again_text=again_text), code

    @app.errorhandler(400)
    def bad(e):
        return page(400, "That did not work", e.description if isinstance(e.description, str)
                    and not e.description.startswith("The browser") else "Something in that request was not right.")

    @app.errorhandler(401)
    def unauth(_e):
        return page(401, "Please sign in", "Your session has ended. Please sign in again.", "/login", "Sign in")

    @app.errorhandler(403)
    def forbidden(e):
        msg = e.description if (e.description or "").startswith("Your account is waiting") else "Your account cannot open this page."
        return page(403, "Not allowed", msg)

    @app.errorhandler(404)
    def not_found(_e):
        if wants_json():
            return jsonify(error="Not found."), 404
        return "Not found.\n", 404, {"Content-Type": "text/plain; charset=utf-8"}

    @app.errorhandler(413)
    def too_big(_e):
        return page(413, "That file is too big", "Files must be under 20 MB.")

    @app.errorhandler(429)
    def too_many(e):
        lead = e.description if isinstance(e.description, str) and "messages a day" in e.description else \
            "Too many tries in a short time. Please wait a few minutes and try again."
        return page(429, "Please slow down", lead, "/", "Back to BellexFire.ai")

    return app
