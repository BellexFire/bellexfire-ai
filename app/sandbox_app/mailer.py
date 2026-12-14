"""Hands queued emails to Brevo (ported from WacoIndex mailer.py).

Without SANDBOX_BREVO_KEY nothing leaves: mail stays in the outbox, visible to operators at /internal/outbox.
Runs in a thread after a request that queued mail, and every two minutes from the sandbox-mailer timer
(python -m sandbox_app.mailer), which retries failures. A row is claimed before it is sent, so two runs never
send the same email twice. Sign-in links are blanked from the stored copy after sending (§31.3 rule 7)."""
import json
import os
import re
import threading
import time
import urllib.error
import urllib.request

from .core import connect

API = "https://api.brevo.com/v3/smtp/email"
TRIES = 5
LINK = re.compile(r"https?://\S+/link/\S+")


def ready():
    return bool(os.environ.get("SANDBOX_BREVO_KEY"))


def post(row, key, sender, reply_to):
    body = json.dumps({
        "sender": {"name": "BellexFire AI Sandbox", "email": sender},
        "to": [{"email": row["to_email"]}],
        "replyTo": {"email": reply_to},
        "subject": row["subject"],
        "textContent": row["body"],
        "tags": [f"bxf-sandbox-{row['kind']}"],
    }).encode()
    req = urllib.request.Request(API, data=body, method="POST", headers={
        "api-key": key, "accept": "application/json", "content-type": "application/json"})
    with urllib.request.urlopen(req, timeout=15) as resp:
        return json.loads(resp.read() or b"{}").get("messageId", "")


def deliver(db_path, limit=20, poster=post):
    """Send what is waiting. Returns (sent, failed)."""
    key = os.environ.get("SANDBOX_BREVO_KEY")
    if not key:
        return 0, 0
    sender = os.environ.get("SANDBOX_MAIL_FROM", "<SENDER_ADDRESS>")
    reply_to = os.environ.get("SANDBOX_SUPPORT_TO", "<SUPPORT_ADDRESS>")
    con = connect(db_path)
    sent = failed = 0
    try:
        for _ in range(limit):
            t = time.time()
            # claim one row; a claim older than 5 minutes (a crashed run) can be taken again
            row = con.execute("""UPDATE outbox SET claimed_at = ? WHERE id = (
                                   SELECT id FROM outbox WHERE sent_at IS NULL AND tries < ? AND created_at > ?
                                   AND (claimed_at IS NULL OR claimed_at < ?) ORDER BY id LIMIT 1)
                                 RETURNING *""", (t, TRIES, t - 86400, t - 300)).fetchone()
            if not row:
                break
            try:
                provider_id = poster(row, key, sender, reply_to)
            except (urllib.error.URLError, OSError, ValueError) as e:
                why = f"HTTP {e.code}" if isinstance(e, urllib.error.HTTPError) else type(e).__name__
                con.execute("UPDATE outbox SET tries = tries + 1, error = ?, claimed_at = NULL WHERE id = ?", (why, row["id"]))
                failed += 1
                continue
            con.execute("UPDATE outbox SET sent_at = ?, tries = tries + 1, error = '', provider_id = ?, body = ? WHERE id = ?",
                        (time.time(), provider_id, LINK.sub("[link removed after sending]", row["body"]), row["id"]))
            sent += 1
    finally:
        con.close()
    return sent, failed


def soon(app):
    """Called after a request that queued mail has committed."""
    if ready() and not app.testing:
        threading.Thread(target=deliver, args=(app.config["DATABASE"],), daemon=True).start()


if __name__ == "__main__":   # the systemd timer
    path = os.environ["SANDBOX_DATABASE"]
    s, f = deliver(path, limit=100)
    con = connect(path)
    con.execute("INSERT INTO heartbeat_log (job, status, detail) VALUES ('mailer', ?, ?)",
                ("ok" if not f else "warn", f"sent {s}, failed {f}"))
    con.close()
    print(f"sent {s}, failed {f}")
