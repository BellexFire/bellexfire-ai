"""Passkeys (ported from WacoIndex passkeys.py, spec §31.4). The private key never leaves the person's phone
or computer; we keep only the public key. The email link is the way back in on a new device.

The relying-party ID is the registrable domain (<YOUR_DOMAIN>), and both the preview and demo hosts are accepted
origins, so a passkey made on preview keeps working on demo."""
import json
import secrets

from flask import current_app, g, jsonify, redirect, render_template, request, session, url_for
from webauthn import (generate_authentication_options, generate_registration_options, options_to_json,
                      verify_authentication_response, verify_registration_response)
from webauthn.helpers import base64url_to_bytes, bytes_to_base64url
from webauthn.helpers.structs import (AuthenticatorSelectionCriteria, PublicKeyCredentialDescriptor,
                                      ResidentKeyRequirement, UserVerificationRequirement)

from .core import audit, check_csrf, limit_or_429, member, now, one, q, safe_next, say

MOST = 10
TRIED = "That passkey did not work. Try again, or use the email link."


def rp_id():
    return current_app.config["RP_ID"]


def origins():
    return current_app.config["RP_ORIGINS"]


def device():
    ua = request.headers.get("User-Agent", "")
    for word, name in (("iPhone", "iPhone"), ("iPad", "iPad"), ("Android", "Android"), ("CrOS", "Chromebook"),
                       ("Windows", "Windows computer"), ("Macintosh", "Mac"), ("Linux", "Linux computer")):
        if word in ua:
            return name
    return "Device"


def mine(user_id):
    return q("SELECT * FROM passkeys WHERE user_id = ? ORDER BY created_at", user_id)


def options(o, key):
    session[key] = bytes_to_base64url(o.challenge)
    return current_app.response_class(options_to_json(o), mimetype="application/json")


def credential():
    try:
        data = json.loads(request.form.get("credential", ""))
        return data, base64url_to_bytes(data["rawId"])
    except (ValueError, KeyError, TypeError):
        return None, None


def no(message=TRIED, code=400):
    return jsonify(error=message), code


# ---- logging in ----
def login_start():
    limit_or_429("passkey", 30, 900)
    return options(generate_authentication_options(rp_id=rp_id(), user_verification=UserVerificationRequirement.REQUIRED),
                   "pk_login")


def login_finish():
    limit_or_429("passkey", 30, 900)
    challenge = session.pop("pk_login", None)
    data, raw = credential()
    pk = one("SELECT * FROM passkeys WHERE credential_id = ?", raw) if raw else None
    if not challenge or not pk:
        if challenge and raw:
            return no("This device's passkey is not on any account. Use the email link to get in, then make a new one.")
        return no()
    try:
        v = verify_authentication_response(credential=data, expected_challenge=base64url_to_bytes(challenge),
                                           expected_rp_id=rp_id(), expected_origin=origins(),
                                           credential_public_key=bytes(pk["public_key"]),
                                           credential_current_sign_count=pk["sign_count"], require_user_verification=True)
    except Exception:              # any failure is the same answer: no
        return no()
    user = one("SELECT * FROM users WHERE id = ? AND email_verified_at IS NOT NULL AND status = 'active'", pk["user_id"])
    if not user:
        return no()
    q("UPDATE passkeys SET sign_count = ?, last_used_at = ? WHERE id = ?", v.new_sign_count, now(), pk["id"])
    audit("logged in with a passkey", actor=user["id"])
    nxt = session.get("next")
    from .accounts import start_session
    start_session(user, "passkey")
    return jsonify(go=safe_next(nxt))


# ---- making one ----
@member
def offer():
    return render_template("passkey.html", keys=mine(g.user["id"]))


@member
def make_start():
    limit_or_429("passkey", 30, 900)
    u = g.user
    handle = u["passkey_handle"] or one("UPDATE users SET passkey_handle = ? WHERE id = ? RETURNING passkey_handle",
                                        secrets.token_bytes(32), u["id"])["passkey_handle"]
    name = f"{u['first_name'] or ''} {u['last_name'] or ''}".strip() or u["email"]
    o = generate_registration_options(
        rp_id=rp_id(), rp_name="BellexFire AI Sandbox", user_id=bytes(handle), user_name=u["email"], user_display_name=name,
        exclude_credentials=[PublicKeyCredentialDescriptor(id=bytes(k["credential_id"])) for k in mine(u["id"])],
        authenticator_selection=AuthenticatorSelectionCriteria(resident_key=ResidentKeyRequirement.REQUIRED,
                                                               user_verification=UserVerificationRequirement.REQUIRED))
    return options(o, "pk_make")


@member
def make_finish():
    limit_or_429("passkey", 30, 900)
    challenge = session.pop("pk_make", None)
    data, raw = credential()
    if not challenge or not raw:
        return no("That did not work. Please try again.")
    if len(mine(g.user["id"])) >= MOST:
        return no(f"You already have {MOST} passkeys. Remove one in Settings first.")
    try:
        v = verify_registration_response(credential=data, expected_challenge=base64url_to_bytes(challenge),
                                         expected_rp_id=rp_id(), expected_origin=origins(),
                                         require_user_verification=True)
    except Exception:
        return no("That did not work. Please try again.")
    transports = [t for t in (data.get("response", {}).get("transports") or []) if isinstance(t, str)][:6]
    added = one("""INSERT INTO passkeys (user_id, credential_id, public_key, sign_count, transports, device)
                   VALUES (?,?,?,?,?,?) ON CONFLICT (credential_id) DO NOTHING RETURNING id""",
                g.user["id"], v.credential_id, v.credential_public_key, v.sign_count, json.dumps(transports), device())
    if not added:
        return no("That passkey is already saved.")
    audit("made a passkey")
    say("Passkey saved. Next time, press Log in with a passkey.")
    return jsonify(go=url_for("app_home"))


@member
def remove():
    gone = one("DELETE FROM passkeys WHERE id = ? AND user_id = ? RETURNING device",
               request.form.get("passkey_id", type=int), g.user["id"])
    if gone:
        audit("removed a passkey")
        say(f"Passkey removed. That {gone['device']} can no longer log in with it.")
    return redirect(url_for("settings"))


def register(app):
    def guarded(view):
        def wrapped():
            check_csrf()
            return view()
        wrapped.__name__ = view.__name__
        return wrapped
    for path, name, view in [("/passkey/start", "passkey_start", guarded(login_start)),
                             ("/passkey/finish", "passkey_finish", guarded(login_finish)),
                             ("/app/passkey/start", "app_passkey_start", make_start),
                             ("/app/passkey/finish", "app_passkey_finish", make_finish),
                             ("/app/passkey/remove", "app_passkey_remove", remove)]:
        app.add_url_rule(path, name, view, methods=["POST"])
    app.add_url_rule("/app/passkey", "app_passkey", offer)
