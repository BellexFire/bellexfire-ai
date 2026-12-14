"""Spec §31.10 gate tests, adapted from WacoIndex tests/test_security.py for SQLite."""
import re
import sqlite3
import time

import pytest

from sandbox_app import create_app
from sandbox_app.core import safe_next


@pytest.fixture()
def app(tmp_path):
    a = create_app({"TESTING": True, "SECRET_KEY": "x" * 40, "DATABASE": str(tmp_path / "t.db"),
                    "ORIGIN": "https://<YOUR_DOMAIN>", "SESSION_COOKIE_SECURE": False,
                    "OLLAMA_URL": "http://127.0.0.1:9", "DAILY_MESSAGES": 2})
    return a


def sql(app, query, *args):
    con = sqlite3.connect(app.config["DATABASE"])
    cur = con.execute(query, args)
    rows = cur.fetchall()
    con.commit()
    con.close()
    return rows


def form_token(c, path):
    html = c.get(path).get_data(as_text=True)
    return re.search(r'name="ft" value="([^"]+)"', html).group(1)


def signup(c, app, email):
    ft = form_token(c, "/signup")
    time.sleep(2.05)
    return c.post("/signup", data={"email": email, "ft": ft, "first_name": "Pat", "last_name": "Lee"})


def last_link(app, email):
    body = sql(app, "SELECT body FROM outbox WHERE to_email = ? ORDER BY id DESC LIMIT 1", email)[0][0]
    return re.search(r"https://[^/\s]+(/link/\S+)", body).group(1)


def press(c, path):
    ft = re.search(r'name="ft" value="([^"]+)"', c.get(path).get_data(as_text=True)).group(1)
    return c.post(path, data={"ft": ft})


def person(app, email):
    c = app.test_client()
    signup(c, app, email)
    r = press(c, last_link(app, email))
    assert r.status_code == 302
    return c


def csrf(c):
    with c.session_transaction() as s:
        return s.setdefault("csrf", "t" * 24)


def test_signup_existing_email_changes_nothing_and_sends_link(app):
    c = person(app, "a@example.org")
    before = sql(app, "SELECT session_version, email_verified_at FROM users WHERE email = 'a@example.org'")
    signup(app.test_client(), app, "a@example.org")
    assert sql(app, "SELECT session_version, email_verified_at FROM users WHERE email = 'a@example.org'") == before
    assert sql(app, "SELECT count(*) FROM outbox WHERE to_email = 'a@example.org'")[0][0] == 2


def test_link_works_once(app):
    c = app.test_client()
    signup(c, app, "b@example.org")
    link = last_link(app, "b@example.org")
    assert press(c, link).status_code == 302
    assert app.test_client().get(link).status_code == 410


def test_expired_link(app):
    c = app.test_client()
    signup(c, app, "c@example.org")
    link = last_link(app, "c@example.org")
    sql(app, "UPDATE tokens SET expires_at = 0")
    assert c.get(link).status_code == 410


def test_get_does_not_use_link(app):
    c = app.test_client()
    signup(c, app, "d@example.org")
    link = last_link(app, "d@example.org")
    c.get(link)
    c.get(link)
    assert sql(app, "SELECT used_at FROM tokens")[0][0] is None


def test_logout_kills_copied_cookie(app):
    c = person(app, "e@example.org")
    copy = app.test_client()
    copy.set_cookie("bxs", c.get_cookie("bxs").value)
    assert copy.get("/app").status_code == 200
    c.post("/logout", data={"csrf": csrf(c)})
    assert copy.get("/app").status_code == 302


def test_logout_everywhere(app):
    c = person(app, "f@example.org")
    other = app.test_client()
    other.set_cookie("bxs", c.get_cookie("bxs").value)
    c.post("/app/settings", data={"csrf": csrf(c), "do": "everywhere"})
    assert other.get("/app").status_code == 302


@pytest.mark.parametrize("target", [
    "https://evil.example", "//evil.example", "/\\evil.example", "/\\/evil.example", "\\\\evil.example",
    "/\t/evil.example", "/\n/evil.example", "/\r//evil.example", "///evil.example", "http:/evil.example",
    "javascript:alert(1)", "", None])
def test_safe_next_refuses(target):
    assert safe_next(target) == "/app"


def test_safe_next_allows_local():
    assert safe_next("/app/settings") == "/app/settings"


def test_internal_is_operator_only(app):
    assert app.test_client().get("/internal/people").status_code == 302
    c = person(app, "g@example.org")
    assert c.get("/internal/people").status_code == 403
    uid = sql(app, "SELECT id FROM users WHERE email = 'g@example.org'")[0][0]
    sql(app, "INSERT INTO admin_users (user_id, role) VALUES (?, 'operator')", uid)
    assert c.get("/internal/people").status_code == 200


def test_post_without_csrf_is_400(app):
    c = person(app, "h@example.org")
    assert c.post("/app/settings", data={"do": "names", "first_name": "X"}).status_code == 400
    assert c.post("/app/api/chat", json={"message": "hi", "model": "qwen3:1.7b"}).status_code == 400
    assert c.post("/logout").status_code == 400


def test_unconfirmed_cannot_log_in(app):
    c = app.test_client()
    signup(c, app, "i@example.org")
    with c.session_transaction() as s:
        uid = sql(app, "SELECT id FROM users WHERE email = 'i@example.org'")[0][0]
        s.update(uid=uid, sv=1, sid="x")
    assert c.get("/app").status_code == 302


def test_members_cannot_see_others_conversations_or_upload(app):
    a = person(app, "j@example.org")
    b = person(app, "k@example.org")
    uid = sql(app, "SELECT id FROM users WHERE email = 'j@example.org'")[0][0]
    cid = sql(app, "INSERT INTO conversations (user_id, title, model) VALUES (?, 't', 'qwen3:1.7b') RETURNING id", uid)[0][0]
    assert a.get(f"/app/api/conversations/{cid}").status_code == 200
    assert b.get(f"/app/api/conversations/{cid}").status_code == 404
    r = b.post("/app/api/documents/upload", headers={"X-CSRF-Token": csrf(b)}, data={})
    assert r.status_code == 403


def test_unapproved_model_and_daily_cap(app):
    c = person(app, "l@example.org")
    h = {"X-CSRF-Token": csrf(c)}
    assert c.post("/app/api/chat", headers=h, json={"message": "hi", "model": "llama3"}).status_code == 400
    uid = sql(app, "SELECT id FROM users WHERE email = 'l@example.org'")[0][0]
    sql(app, "INSERT OR IGNORE INTO approvals (user_id) VALUES (?)", uid)
    cid = sql(app, "INSERT INTO conversations (user_id, title, model) VALUES (?, 't', 'qwen3:1.7b') RETURNING id", uid)[0][0]
    for _ in range(2):
        sql(app, "INSERT INTO messages (conversation_id, role, content) VALUES (?, 'user', 'x')", cid)
    r = c.post("/app/api/chat", headers=h, json={"message": "hi", "model": "qwen3:1.7b"})
    assert r.status_code == 429 and "messages a day" in r.get_json()["error"]


def test_unknown_paths_404_and_no_signup_leak(app):
    c = app.test_client()
    assert c.get("/admin").status_code == 404
    r1 = c.post("/login", data={"email": "nobody@example.org", "ft": form_token(c, "/login")})
    assert r1.status_code == 302 and r1.headers["Location"].endswith("/verify")


def test_signup_requires_first_and_last_name(app):
    c = app.test_client()
    for first, last in [("", ""), ("Pat", ""), ("", "Lee"), ("123", "Lee"), ("Pat", "http://spam.example")]:
        ft = form_token(c, "/signup")
        time.sleep(2.05)
        r = c.post("/signup", data={"email": "n@example.org", "ft": ft, "first_name": first, "last_name": last})
        assert r.status_code == 400
    with app.app_context():
        from sandbox_app.core import one
        assert one("SELECT 1 FROM users WHERE email = ?", "n@example.org") is None


def test_new_accounts_wait_for_approval(app):
    sql(app, "UPDATE settings SET value = '1' WHERE key = 'manual_approval'")
    c = person(app, "p@example.org")
    h = {"X-CSRF-Token": csrf(c)}
    r = c.post("/app/api/chat", headers=h, json={"message": "hi", "model": "qwen3:1.7b"})
    assert r.status_code == 403 and "waiting for approval" in r.get_json()["error"]
    assert "waiting for approval" in c.get("/app").get_data(as_text=True)
    uid = sql(app, "SELECT id FROM users WHERE email = 'p@example.org'")[0][0]
    # a member cannot approve anyone
    assert c.post("/internal/people", headers=h, data={"csrf": csrf(c), "user_id": uid, "approve": "1"}).status_code == 403
    op = person(app, "op@example.org")
    oid = sql(app, "SELECT id FROM users WHERE email = 'op@example.org'")[0][0]
    sql(app, "INSERT INTO admin_users (user_id, role) VALUES (?, 'operator')", oid)
    assert "Approve" in op.get("/internal/people").get_data(as_text=True)
    r = op.post("/internal/people", headers={"X-CSRF-Token": csrf(op)}, data={"csrf": csrf(op), "user_id": uid, "approve": "1"})
    assert r.status_code == 302
    assert sql(app, "SELECT approved_by FROM approvals WHERE user_id = ?", uid)[0][0] == oid
    assert sql(app, "SELECT count(*) FROM outbox WHERE to_email = 'p@example.org' AND kind = 'approved'")[0][0] == 1
    assert "waiting for approval" not in c.get("/app").get_data(as_text=True)


def test_off_topic_questions_do_not_cite_documents():
    from sandbox_app.chat import relevant
    text = "Staff accrue vacation days monthly. Update your computer password every 90 days."
    assert not relevant(text, ["update", "snipping", "tool", "windows", "computer", "lags"])
    assert relevant(text, ["vacation", "days", "get"])


def test_website_is_optional_and_honeypot_still_works(app):
    c = app.test_client()
    signup(c, app, "w1@example.org")                       # no website given
    assert sql(app, "SELECT count(*) FROM users WHERE email = 'w1@example.org'")[0][0] == 1
    ft = form_token(c, "/signup"); time.sleep(2.05)
    c.post("/signup", data={"email": "w2@example.org", "ft": ft, "first_name": "Ana", "last_name": "Ruiz",
                            "website": "artsgroup.org"})
    assert sql(app, "SELECT website FROM users WHERE email = 'w2@example.org'")[0][0] == "artsgroup.org"
    ft = form_token(c, "/signup"); time.sleep(2.05)
    c.post("/signup", data={"email": "w3@example.org", "ft": ft, "first_name": "Bo", "last_name": "Tran",
                            "hp_extra": "spam"})
    assert sql(app, "SELECT count(*) FROM users WHERE email = 'w3@example.org'")[0][0] == 0
    assert "Website (optional)" in c.get("/signup").get_data(as_text=True)


def test_auto_approval_by_default_and_switch(app, monkeypatch):
    monkeypatch.setenv("SANDBOX_SUPPORT_TO", "alerts@example.org")
    c = person(app, "auto@example.org")
    uid = sql(app, "SELECT id FROM users WHERE email = 'auto@example.org'")[0][0]
    assert sql(app, "SELECT count(*) FROM approvals WHERE user_id = ?", uid)[0][0] == 1
    assert "waiting for approval" not in c.get("/app").get_data(as_text=True)
    op = person(app, "boss@example.org")
    oid = sql(app, "SELECT id FROM users WHERE email = 'boss@example.org'")[0][0]
    sql(app, "INSERT INTO admin_users (user_id, role) VALUES (?, 'operator')", oid)
    assert "Manual approval is OFF" in op.get("/internal/people").get_data(as_text=True)
    # a member cannot flip the switch
    assert c.post("/internal/people", headers={"X-CSRF-Token": csrf(c)},
                  data={"csrf": csrf(c), "manual_approval": "on"}).status_code == 403
    op.post("/internal/people", headers={"X-CSRF-Token": csrf(op)}, data={"csrf": csrf(op), "manual_approval": "on"})
    assert sql(app, "SELECT value FROM settings WHERE key = 'manual_approval'")[0][0] == "1"
    c2 = person(app, "later@example.org")
    assert "waiting for approval" in c2.get("/app").get_data(as_text=True)
    assert sql(app, "SELECT count(*) FROM outbox WHERE kind = 'approval'")[0][0] >= 3   # an alert for every sign-up
