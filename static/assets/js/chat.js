/* BellexFire AI Sandbox workspace. Plain JavaScript, no build step, no outside scripts (CSP). */
(function () {
  "use strict";
  var $ = function (s) { return document.querySelector(s); };
  var CSRF = document.querySelector('meta[name="csrf"]').content;
  var canEdit = document.querySelector(".ws").getAttribute("data-can-edit") === "yes";
  var state = { models: [], convId: null, busy: false };

  function api(path, opts) {
    opts = opts || {};
    opts.credentials = "same-origin";
    opts.headers = Object.assign({ "X-CSRF-Token": CSRF }, opts.headers || {});
    return fetch(path, opts).then(function (r) {
      if (r.status === 401) { window.location = "/login?next=/app"; throw new Error("Signed out"); }
      if (!r.ok) return r.json().catch(function () { return {}; }).then(function (j) { throw new Error(j.error || "Something went wrong."); });
      return r;
    });
  }
  function getJSON(p) { return api(p).then(function (r) { return r.json(); }); }
  function sendJSON(p, body) {
    return api(p, { method: "POST", headers: { "Content-Type": "application/json" }, body: JSON.stringify(body) });
  }

  // ---- tiny, safe markdown ----
  function esc(s) {
    return String(s).replace(/[&<>"']/g, function (c) { return { "&": "&amp;", "<": "&lt;", ">": "&gt;", '"': "&quot;", "'": "&#39;" }[c]; });
  }
  var CITES = 0;
  function inline(s) {
  var n = CITES;
    return s.replace(/`([^`]+)`/g, "<code>$1</code>")
      .replace(/\*\*([^*]+)\*\*/g, "<strong>$1</strong>")
      .replace(/(^|[^*])\*([^*\n]+)\*/g, "$1<em>$2</em>")
      .replace(/\s?\[(\d{1,2})\]/g, function (m, d) { return +d >= 1 && +d <= (n || 0) ? '<sup class="cite">[' + d + ']</sup>' : ""; });
  }
  function md(src, n) {
    CITES = n || 0;
    return esc(src).split(/```[\w-]*\n?/).map(function (part, i) {
      if (i % 2 === 1) return "<pre><code>" + part + "</code></pre>";
      return part.split(/\n{2,}/).map(function (block) {
        var lines = block.split("\n").filter(function (l) { return l.trim(); });
        if (!lines.length) return "";
        if (lines.every(function (l) { return /^\s*([-*]|\d+\.)\s+/.test(l); })) {
          var tag = /^\s*\d+\./.test(lines[0]) ? "ol" : "ul";
          return "<" + tag + ">" + lines.map(function (l) { return "<li>" + inline(l.replace(/^\s*([-*]|\d+\.)\s+/, "")) + "</li>"; }).join("") + "</" + tag + ">";
        }
        if (lines.length === 1 && /^#{1,4}\s/.test(lines[0])) return "<p><strong>" + inline(lines[0].replace(/^#+\s/, "")) + "</strong></p>";
        return "<p>" + lines.map(inline).join("<br>") + "</p>";
      }).join("");
    }).join("");
  }

  // ---- models ----
  function loadModels() {
    return getJSON("/app/api/models").then(function (m) { state.models = m; }).catch(function (e) {
      state.models = []; $("#model-about").textContent = e.message;
    }).then(function () {
      var sel = $("#model"), saved = localStorage.getItem("model");
      sel.innerHTML = state.models.map(function (m) { return '<option value="' + esc(m.id) + '">' + esc(m.name) + "</option>"; }).join("");
      if (state.models.some(function (m) { return m.id === saved; })) sel.value = saved;
      about();
      $("#about-models").innerHTML = state.models.map(function (m) {
        return "<li><strong>" + esc(m.name) + "</strong>. " + esc(m.about) + "</li>";
      }).join("") || "<li>No models are installed yet.</li>";
    });
  }
  function about() {
    var m = state.models.find(function (x) { return x.id === $("#model").value; });
    if (m) $("#model-about").textContent = m.about;
  }
  $("#model").addEventListener("change", function () { localStorage.setItem("model", $("#model").value); about(); });

  // ---- conversations ----
  function empty() {
    $("#messages").innerHTML = '<div class="ws-empty"><h2>How can I help today?</h2>' +
      '<p class="muted">Turn on <em>Answer from the documents</em> to ask about the sample handbook in the Document library. ' +
      'Try: <em>How many PTO days carry over?</em></p></div>';
  }
  function loadConversations() {
    return getJSON("/app/api/conversations").then(function (convs) {
      var nav = $("#conv-list");
      nav.innerHTML = "";
      convs.forEach(function (c) {
        var row = document.createElement("div");
        row.className = "conv" + (c.id === state.convId ? " active" : "");
        var open = document.createElement("button");
        open.className = "link"; open.textContent = c.title; open.title = c.title;
        open.onclick = function () { openConversation(c.id); };
        var del = document.createElement("button");
        del.className = "link del"; del.textContent = "✕"; del.setAttribute("aria-label", "Delete " + c.title);
        del.onclick = function () {
          api("/app/api/conversations/" + c.id, { method: "DELETE" }).then(function () {
            if (state.convId === c.id) newChat(); else loadConversations();
          });
        };
        row.append(open, del);
        nav.append(row);
      });
    });
  }
  function newChat() { state.convId = null; empty(); loadConversations(); $("#input").focus(); }
  $("#new-chat").addEventListener("click", newChat);
  function openConversation(id) {
    getJSON("/app/api/conversations/" + id).then(function (c) {
      state.convId = c.id;
      $("#messages").innerHTML = "";
      c.messages.forEach(function (m) { add(m.role, m.content, m.sources); });
      if (state.models.some(function (x) { return x.id === c.model; })) { $("#model").value = c.model; about(); }
      loadConversations();
    });
  }
  function add(role, content, sources) {
    var e = $("#messages .ws-empty");
    if (e) e.remove();
    var el = document.createElement("div");
    el.className = "msg " + role;
    el.innerHTML = '<div class="who">' + (role === "user" ? "You" : "Assistant") + '</div><div class="bubble"></div>';
    var b = el.querySelector(".bubble");
    if (role === "user") b.textContent = content; else b.innerHTML = md(content, (sources || []).length);
    if (sources && sources.length) el.append(sourceBlock(sources));
    $("#messages").append(el);
    el.scrollIntoView({ block: "end" });
    return el;
  }
  function sourceBlock(sources) {
    var d = document.createElement("details");
    d.className = "sources";
    d.innerHTML = "<summary>Sources from the documents (" + sources.length + ")</summary>" + sources.map(function (s) {
      return "<div><strong>[" + s.n + "] " + esc(s.filename) + ", page " + s.page + "</strong><blockquote>" + esc(s.text) + "…</blockquote></div>";
    }).join("");
    return d;
  }

  // ---- sending ----
  $("#input").addEventListener("keydown", function (e) {
    if (e.key === "Enter" && !e.shiftKey) { e.preventDefault(); $("#chat-form").requestSubmit(); }
  });
  $("#chat-form").addEventListener("submit", function (e) {
    e.preventDefault();
    var text = $("#input").value.trim();
    if (!text || state.busy) return;
    if (!$("#model").value) { add("assistant", "No model is available right now. Please try again in a minute."); return; }
    state.busy = true; $("#send").disabled = true; $("#input").value = "";
    add("user", text);
    var el = add("assistant", ""), b = el.querySelector(".bubble"), answer = "", sources = [];
    b.classList.add("thinking");
    sendJSON("/app/api/chat", { message: text, model: $("#model").value, conversation_id: state.convId, use_documents: $("#use-docs").checked })
      .then(function (r) {
        var reader = r.body.getReader(), dec = new TextDecoder(), buf = "";
        function pump() {
          return reader.read().then(function (x) {
            if (x.done) return;
            buf += dec.decode(x.value, { stream: true });
            var nl;
            while ((nl = buf.indexOf("\n")) >= 0) {
              var line = buf.slice(0, nl); buf = buf.slice(nl + 1);
              if (!line) continue;
              var ev = JSON.parse(line);
              if (ev.type === "meta") { state.convId = ev.conversation_id; sources = ev.sources; }
              else if (ev.type === "token") { answer += ev.text; b.innerHTML = md(answer, sources.length); el.scrollIntoView({ block: "end" }); }
              else if (ev.type === "error") { b.innerHTML += '<p class="error">' + esc(ev.text) + "</p>"; }
              else if (ev.type === "done") {
                if (sources.length) el.append(sourceBlock(sources));
                if (ev.stats && ev.stats.per_second) {
                  var s = document.createElement("div");
                  s.className = "stats";
                  s.textContent = ev.stats.tokens + " tokens (word pieces), " + ev.stats.per_second + " per second, generated on BellexFire's server";
                  el.append(s);
                }
              }
            }
            return pump();
          });
        }
        return pump();
      })
      .catch(function (err) { b.innerHTML = '<p class="error">' + esc(err.message) + "</p>"; })
      .then(function () { b.classList.remove("thinking"); state.busy = false; $("#send").disabled = false; loadConversations(); });
  });

  // ---- dialogs ----
  document.querySelectorAll("dialog .close").forEach(function (btn) { btn.onclick = function () { btn.closest("dialog").close(); }; });
  function loadDocs() {
    getJSON("/app/api/documents").then(function (docs) {
      var ul = $("#doc-list");
      ul.innerHTML = docs.length ? "" : '<li class="muted">No documents yet.</li>';
      docs.forEach(function (d) {
        var li = document.createElement("li");
        li.innerHTML = "<span>" + esc(d.filename) + ' <span class="muted small">(' + d.sections + " sections)</span></span>";
        if (canEdit) {
          var x = document.createElement("button");
          x.className = "btn btn-sm"; x.textContent = "Remove";
          x.onclick = function () { api("/app/api/documents/" + d.id, { method: "DELETE" }).then(loadDocs); };
          li.append(x);
        }
        ul.append(li);
      });
    });
  }
  $("#open-docs").onclick = function () { $("#upload-form").hidden = !canEdit; loadDocs(); $("#docs-dialog").showModal(); };
  $("#upload-form").addEventListener("submit", function (e) {
    e.preventDefault();
    var f = $("#upload-file").files[0];
    if (!f) return;
    var fd = new FormData(); fd.append("file", f);
    $("#upload-status").textContent = "Reading the file…";
    api("/app/api/documents/upload", { method: "POST", body: fd }).then(function (r) { return r.json(); })
      .then(function (r) { $("#upload-status").textContent = "Added in " + r.sections + " sections."; e.target.reset(); loadDocs(); })
      .catch(function (err) { $("#upload-status").textContent = err.message; });
  });
  $("#open-about").onclick = function () { $("#about-dialog").showModal(); };

  empty();
  $("#use-docs").checked = true;
  loadModels();
  loadConversations();
})();
