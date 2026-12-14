"""Operator pages (§31.7): people and the outbox. Every request checks a logged-in session AND an
admin_users row with role operator (deny by default). There is no web page that grants operator access."""
from datetime import datetime, timezone

from flask import g, redirect, render_template, request, url_for

from .core import absolute, audit, manual_approval, one, operator, q, say, send


def when(ts):
    return datetime.fromtimestamp(ts, timezone.utc).strftime("%b %d, %Y %H:%M UTC") if ts else ""


@operator
def people():
    if request.method == "POST":
        if request.form.get("manual_approval") in ("on", "off"):
            on = request.form["manual_approval"] == "on"
            q("INSERT INTO settings (key, value) VALUES ('manual_approval', ?) "
              "ON CONFLICT (key) DO UPDATE SET value = excluded.value", "1" if on else "0")
            audit("set manual approval", status="on" if on else "off")
            say("Manual approval is on. New accounts wait for you." if on else
                "Manual approval is off. New accounts are approved when they sign up.")
            return redirect(url_for("internal_people"))
        uid = request.form.get("user_id", type=int)
        if request.form.get("approve") and uid:
            u = one("SELECT u.email, u.first_name FROM users u WHERE u.id = ? AND u.status = 'active' "
                    "AND u.id NOT IN (SELECT user_id FROM approvals)", uid)
            if u:
                q("INSERT INTO approvals (user_id, approved_by) VALUES (?, ?)", uid, g.user["id"])
                audit("approved an account", target=u["email"])
                send(u["email"], "approved", "Your BellexFire.ai demo is ready",
                     f"Hi {u['first_name'] or 'there'},\n\nYour account is approved. Sign in here to start: "
                     f"{absolute('login')}\n\nBellexFire.ai\n")
                say(f"{u['email']} is approved and has been emailed.")
            return redirect(url_for("internal_people"))
        status = request.form.get("status")
        if status in ("active", "disabled") and uid:
            u = one("UPDATE users SET status = ?, session_version = session_version + 1 WHERE id = ? "
                    "AND id NOT IN (SELECT user_id FROM admin_users) RETURNING email", status, uid)
            if u:
                audit("set account status", target=u["email"], status=status)
                say(f"{u['email']} is now {status}.")
        return redirect(url_for("internal_people"))
    rows = q("""SELECT u.id, u.email, u.first_name, u.last_name, u.status, u.created_at, u.last_login_at,
                       u.email_verified_at, u.website, a.role, ap.approved_at,
                       (SELECT count(*) FROM messages m JOIN conversations c ON c.id = m.conversation_id
                        WHERE c.user_id = u.id AND m.role = 'user') AS asked
                FROM users u LEFT JOIN admin_users a ON a.user_id = u.id
                LEFT JOIN approvals ap ON ap.user_id = u.id
                ORDER BY (ap.approved_at IS NULL AND a.role IS NULL) DESC, u.created_at DESC LIMIT 500""")
    return render_template("internal/people.html", rows=rows, when=when, manual=manual_approval())


@operator
def outbox():
    rows = q("SELECT id, to_email, kind, subject, created_at, sent_at, tries, error FROM outbox ORDER BY id DESC LIMIT 100")
    return render_template("internal/outbox.html", rows=rows, when=when)


def register(app):
    app.add_url_rule("/internal/people", "internal_people", people, methods=["GET", "POST"])
    app.add_url_rule("/internal/outbox", "internal_outbox", outbox, methods=["GET"])
