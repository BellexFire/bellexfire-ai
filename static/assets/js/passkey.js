/* Passkey login and setup. No inline script (CSP). Talks to /passkey/* and /app/passkey/*. */
(function () {
  "use strict";
  function b64uToBuf(s) {
    s = s.replace(/-/g, "+").replace(/_/g, "/");
    while (s.length % 4) s += "=";
    var bin = atob(s), out = new Uint8Array(bin.length);
    for (var i = 0; i < bin.length; i++) out[i] = bin.charCodeAt(i);
    return out.buffer;
  }
  function bufToB64u(buf) {
    var bytes = new Uint8Array(buf), s = "";
    for (var i = 0; i < bytes.length; i++) s += String.fromCharCode(bytes[i]);
    return btoa(s).replace(/\+/g, "-").replace(/\//g, "_").replace(/=+$/, "");
  }
  function post(url, csrf, body) {
    var fd = new FormData();
    fd.append("csrf", csrf);
    if (body) fd.append("credential", JSON.stringify(body));
    return fetch(url, { method: "POST", body: fd, credentials: "same-origin" }).then(function (r) {
      return r.json().then(function (j) { if (!r.ok) throw new Error(j.error || "That did not work."); return j; });
    });
  }
  function credJSON(c) {
    var r = c.response, out = { id: c.id, rawId: bufToB64u(c.rawId), type: c.type, response: {} };
    out.response.clientDataJSON = bufToB64u(r.clientDataJSON);
    if (r.attestationObject) {
      out.response.attestationObject = bufToB64u(r.attestationObject);
      if (r.getTransports) out.response.transports = r.getTransports();
    }
    if (r.authenticatorData) {
      out.response.authenticatorData = bufToB64u(r.authenticatorData);
      out.response.signature = bufToB64u(r.signature);
      if (r.userHandle) out.response.userHandle = bufToB64u(r.userHandle);
    }
    out.clientExtensionResults = c.getClientExtensionResults ? c.getClientExtensionResults() : {};
    return out;
  }
  function say(t) { var m = document.getElementById("passkey-msg"); if (m) m.textContent = t; }
  if (!window.PublicKeyCredential) { say("This browser cannot use passkeys. Use the email link instead."); return; }

  var login = document.getElementById("passkey-login");
  if (login) login.addEventListener("click", function () {
    var csrf = login.getAttribute("data-csrf");
    say("");
    post("/passkey/start", csrf).then(function (o) {
      o.challenge = b64uToBuf(o.challenge);
      (o.allowCredentials || []).forEach(function (c) { c.id = b64uToBuf(c.id); });
      return navigator.credentials.get({ publicKey: o });
    }).then(function (c) { return post("/passkey/finish", csrf, credJSON(c)); })
      .then(function (j) { window.location = j.go; })
      .catch(function (e) { say(e && e.name === "NotAllowedError" ? "Cancelled." : (e.message || "That did not work.")); });
  });

  var make = document.getElementById("passkey-make");
  if (make) make.addEventListener("click", function () {
    var csrf = make.getAttribute("data-csrf");
    say("");
    post("/app/passkey/start", csrf).then(function (o) {
      o.challenge = b64uToBuf(o.challenge);
      o.user.id = b64uToBuf(o.user.id);
      (o.excludeCredentials || []).forEach(function (c) { c.id = b64uToBuf(c.id); });
      return navigator.credentials.create({ publicKey: o });
    }).then(function (c) { return post("/app/passkey/finish", csrf, credJSON(c)); })
      .then(function (j) { window.location = j.go; })
      .catch(function (e) { say(e && e.name === "NotAllowedError" ? "Cancelled." : (e.message || "That did not work.")); });
  });
})();
