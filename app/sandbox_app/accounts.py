"""Log in by email link, log out, settings and export. Ported from WacoIndex accounts.py (spec §31).

Open signup by email (§31.2), so grant reviewers and nonprofits can try the demo. Signing up never changes an
account that already exists (§26.3). There is no password anywhere: the email link and passkeys are the only ways in."""
import csv
import os
import io
import json
import secrets
from datetime import datetime, timezone

from flask import Response, current_app, g, redirect, render_template, request, session, url_for

from . import guard
from .core import (EMAIL_RE, absolute, audit, check_csrf, check_form_token, digest, form_token, limit,
                   limit_or_429, manual_approval, member, now, one, q, safe_next, say, send, val)

MINUTES = {"verify": 60 * 24, "login": 30, "email": 60 * 24}


def names():
    return request.form.get("first_name", "").strip()[:60], request.form.get("last_name", "").strip()[:60]


def clean_email(field="email"):
    email = request.form.get(field, "").strip().lower()
    return email if len(email) <= 254 and EMAIL_RE.match(email) else ""


def make_token(user_id, purpose, data=""):
    token = secrets.token_urlsafe(32)
    q("INSERT INTO tokens (token_hash, user_id, purpose, data, expires_at) VALUES (?,?,?,?,?)",
      digest(token), user_id, purpose, data, now() + MINUTES[purpose] * 60)
    return token


def mail_link(user, purpose, to=None, data=""):
    org = current_app.config["ORG_NAME"]
    link = absolute("open_link", token=make_token(user["id"], purpose, data))
    subject, lead, tail = {
        "verify": ("Confirm your email for the BellexFire AI Sandbox",
                   f"Press this link to confirm your email and open the {org}:",
                   "The link works once, for 24 hours. There is no password."),
        "login": ("Your sign-in link", "Use this link to sign in to the AI workspace:",
                  "The link works once, for 30 minutes."),
        "email": ("Confirm your new email", "Confirm this address for the AI workspace:",
                  "The link works for 24 hours."),
    }[purpose]
    send(to or user["email"], purpose, subject,
         f"{lead}\n\n{link}\n\n{tail} If you did not expect this, you can ignore it.\n\nBellexFire, Waco, Texas")


def start_session(user, method):
    session.clear()                      # no session fixation
    session.update(uid=user["id"], sv=user["session_version"], how=method, sid=secrets.token_urlsafe(16))
    session.permanent = True
    q("UPDATE users SET last_login_at = ? WHERE id = ?", now(), user["id"])


def notify_operator(user):
    to = os.environ.get("SANDBOX_SUPPORT_TO", "").strip()
    if to:
        waiting = manual_approval()
        send(to, "approval", "New demo sign-up" + (" waiting for approval" if waiting else ""),
             f"{user['first_name']} {user['last_name']} <{user['email']}> signed up for the demo.\n\n"
             + (f"Approve or ignore them here: {absolute('internal_people')}\n" if waiting else
                f"They were approved automatically. See everyone here: {absolute('internal_people')}\n"))


def real_name(v):
    """A name needs a letter and no links or digits. Required at signup to slow down bots."""
    v = (v or "").strip()
    return (any(ch.isalpha() for ch in v) and not any(ch.isdigit() for ch in v)
            and "://" not in v and "www." not in v.lower() and "@" not in v)


def signup():
    if g.user:
        return redirect(url_for("app_home"))
    if request.method in ("GET", "HEAD"):
        return render_template("signup.html", ft=form_token("signup"))
    limit_or_429("signup", 8, 3600)
    if request.form.get("hp_extra") or not check_form_token("signup"):   # honeypot / no real page load
        return redirect(url_for("verify"))
    email = clean_email()
    if not email:
        say("That email address does not look right. Please check it.", bad=True)
        return render_template("signup.html", ft=form_token("signup")), 400
    first, last = names()
    if not (real_name(first) and real_name(last)):
        say("Please enter your first and last name.", bad=True)
        return render_template("signup.html", ft=form_token("signup")), 400
    if guard.throwaway(email):
        say("Please use an email address you keep. Throwaway inboxes cannot open accounts.", bad=True)
        return render_template("signup.html", ft=form_token("signup")), 400
    key = guard.email_key(email)
    if limit("mail", 5, 3600, email):
        existing = one("SELECT * FROM users WHERE email = ? OR email_key = ? ORDER BY id LIMIT 1", email, key)
        if existing:                      # already a person here: send a way in, change nothing (§26.3)
            audit("signup matched an existing account", actor=existing["id"])
            if existing["status"] == "active":
                mail_link(existing, "login" if existing["email_verified_at"] else "verify")
        else:
            site = request.form.get("website", "").strip()[:200] or None
            new = one("""INSERT INTO users (email, email_key, first_name, last_name, website) VALUES (?,?,?,?,?)
                         ON CONFLICT (email) DO NOTHING RETURNING *""", email, key, first or None, last or None, site)
            if new:
                audit("signed up", actor=new["id"])
                mail_link(new, "verify")
                if not manual_approval():
                    q("INSERT INTO approvals (user_id) VALUES (?)", new["id"])
                notify_operator(new)
    return redirect(url_for("verify"))


def verify():
    return render_template("message.html", title="Check your email",
                           lead="If that address has an account, a sign-in link is on its way. There is no password.",
                           more="Nothing after a few minutes? Check your spam folder.",
                           again=url_for("login"), again_text="Send a new link")


def login():
    """Passkeys log in on this page with no form post. The email link is the way in on a new device."""
    if g.user:
        return redirect(safe_next(request.args.get("next")))
    if request.method in ("GET", "HEAD"):
        if request.args.get("next"):
            session["next"] = safe_next(request.args["next"])
        return render_template("login.html", ft=form_token("login"))
    limit_or_429("login", 20, 900)
    if request.form.get("hp_extra") or not check_form_token("login", min_seconds=1):
        return redirect(url_for("verify"))
    email = clean_email()
    user = one("SELECT * FROM users WHERE email = ? AND status = 'active'", email) if email else None
    if user and limit("mail", 5, 3600, email):
        mail_link(user, "login" if user["email_verified_at"] else "verify")
    return redirect(url_for("verify"))            # same page whether or not the email exists


def open_link(token):
    """Opening the link shows a button. Pressing it uses the link, so email scanners cannot use it up."""
    limit_or_429("link", 30, 900)
    t = one("SELECT * FROM tokens WHERE token_hash = ? AND used_at IS NULL AND expires_at > ?", digest(token), now())
    if not t:
        return render_template("message.html", title="That link has expired",
                               lead="Links work once, for a short time.", again=url_for("login"),
                               again_text="Send a new link"), 410
    if request.method in ("GET", "HEAD"):
        return render_template("open_link.html", purpose=t["purpose"], ft=form_token("link"))
    if not check_form_token("link", min_seconds=0):
        return redirect(url_for("open_link", token=token))
    # single use: only one request can flip used_at (the request holds the write lock)
    if not one("UPDATE tokens SET used_at = ? WHERE token_hash = ? AND used_at IS NULL RETURNING 1",
               now(), t["token_hash"]):
        return render_template("message.html", title="That link has expired",
                               lead="Links work once, for a short time.", again=url_for("login")), 410
    user = one("SELECT * FROM users WHERE id = ? AND status = 'active'", t["user_id"])
    if not user:
        return render_template("message.html", title="That did not work",
                               lead="This account is not active.", again=url_for("login")), 410
    if t["purpose"] == "email":
        if one("SELECT 1 FROM users WHERE email = ?", t["data"]):
            return render_template("message.html", title="That did not work",
                                   lead="That email is already in use. Please try again from Settings.",
                                   again=url_for("login")), 409
        old = user["email"]
        q("UPDATE users SET email = ?, email_key = ?, session_version = session_version + 1 WHERE id = ?",
          t["data"], guard.email_key(t["data"]), user["id"])
        send(old, "email", "Your AI workspace email was changed",
             "The email on your AI workspace account was changed. If this was not you, reply to this email right away.")
    else:
        q("UPDATE users SET email_verified_at = coalesce(email_verified_at, ?) WHERE id = ?", now(), user["id"])
    audit({"verify": "confirmed email", "login": "logged in by email link", "email": "changed email"}[t["purpose"]],
          actor=user["id"])
    nxt = session.get("next")
    start_session(one("SELECT * FROM users WHERE id = ?", user["id"]), "link")
    if t["purpose"] in ("verify", "login") and not val("SELECT count(*) FROM passkeys WHERE user_id = ?", user["id"]):
        return redirect(url_for("app_passkey"))      # came in by email: offer a passkey for this device
    return redirect(safe_next(nxt))


def logout():
    check_csrf()
    if session.get("sid"):      # a copied cookie stops working too, not just this browser's
        q("INSERT OR IGNORE INTO ended_sessions (sid) VALUES (?)", session["sid"])
        q("DELETE FROM ended_sessions WHERE ended_at < ?", now() - 31 * 86400)
    session.clear()
    return redirect(url_for("login"))


@member
def settings():
    if request.method == "POST":
        what = request.form.get("do")
        if what == "names":
            first, last = names()
            q("UPDATE users SET first_name = ?, last_name = ? WHERE id = ?", first or None, last or None, g.user["id"])
            audit("changed name")
            say("Saved.")
        elif what == "email":
            email = clean_email("new_email")
            if not email or guard.throwaway(email):
                say("That email address does not look right.", bad=True)
            elif limit("mail", 5, 3600, email):
                if not one("SELECT 1 FROM users WHERE email = ?", email):
                    mail_link(g.user, "email", to=email, data=email)
                say("Check the new inbox for a confirmation link. Nothing changes until you press it.")
        elif what == "everywhere":
            q("UPDATE users SET session_version = session_version + 1 WHERE id = ?", g.user["id"])
            audit("logged out everywhere")
            session.clear()
            return redirect(url_for("login"))
        return redirect(url_for("settings"))
    keys = q("SELECT id, device, created_at FROM passkeys WHERE user_id = ? ORDER BY created_at", g.user["id"])
    return render_template("settings.html", keys=keys)


def iso(ts):
    return datetime.fromtimestamp(ts, timezone.utc).isoformat() if ts else None


@member
def export():
    """Everything held about the account, any time (§7.5, §31.8)."""
    u = g.user
    convs = q("SELECT id, title, model, created_at FROM conversations WHERE user_id = ? ORDER BY id", u["id"])
    data = {
        "user": {"email": u["email"], "first_name": u["first_name"], "last_name": u["last_name"],
                 "created_at": iso(u["created_at"]), "email_verified_at": iso(u["email_verified_at"])},
        "passkeys": [{"device": k["device"], "created_at": iso(k["created_at"])}
                     for k in q("SELECT device, created_at FROM passkeys WHERE user_id = ?", u["id"])],
        "conversations": [{"title": c["title"], "model": c["model"], "created_at": iso(c["created_at"]),
                           "messages": [{"role": m["role"], "content": m["content"], "at": iso(m["created_at"])}
                                        for m in q("SELECT role, content, created_at FROM messages "
                                                   "WHERE conversation_id = ? ORDER BY id", c["id"])]}
                          for c in convs],
        "activity": [{"ts": iso(a["ts"]), "action": a["action"]}
                     for a in q("SELECT ts, action FROM audit_log WHERE actor_user_id = ? ORDER BY ts", u["id"])],
    }
    audit("exported data")
    if request.args.get("format") == "csv":
        buf = io.StringIO()
        w = csv.writer(buf)
        w.writerow(["ts", "action"])
        for a in data["activity"]:
            w.writerow([a["ts"], a["action"]])
        return Response(buf.getvalue(), mimetype="text/csv",
                        headers={"Content-Disposition": "attachment; filename=ai-workspace-activity.csv"})
    return Response(json.dumps(data, indent=2), mimetype="application/json",
                    headers={"Content-Disposition": "attachment; filename=ai-workspace-export.json"})


def register(app):
    both = ["GET", "POST"]
    for path, name, view, methods in [
        ("/signup", "signup", signup, both), ("/verify", "verify", verify, ["GET"]), ("/login", "login", login, both),
        ("/link/<token>", "open_link", open_link, both), ("/logout", "logout", logout, ["POST"]),
        ("/app/settings", "settings", settings, both), ("/app/export", "export", export, ["GET"])]:
        app.add_url_rule(path, name, view, methods=methods)
