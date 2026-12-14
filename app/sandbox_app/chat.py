"""The AI workspace: chat with local models, and ask questions of the organization's own documents.

Models run in Ollama on this machine (127.0.0.1 only). Nothing is sent to an outside AI company."""
import io
import json
import re
import time
import urllib.error
import urllib.request
from pathlib import Path

from flask import Response, abort, current_app, g, jsonify, render_template, request

from .core import audit, close_db, connect, editor, is_approved, member, one, q, val

MODELS_FILE = Path(__file__).with_name("models.json")
STOP = set("a an and are as at be by can do does for from how i in is it me my of on or our "
           "should the this to was we what when where which who why will with you your".split())
BASE_PROMPT = ("You are a helpful assistant for {org}, a nonprofit organization. Be clear, warm and concise. "
               "If you are not sure of something, say so instead of guessing.")
DOC_PROMPT = ("\n\nAnswer using the numbered excerpts from {org}'s own documents below. Quote numbers, times, ages "
              "and limits exactly as written. Cite the excerpt numbers you used in square brackets, like [1], and only "
              "cite an excerpt that actually says what you wrote. If the excerpts do not contain the answer, begin with "
              "\"The documents don't cover this.\" and do not cite anything.\n\n{excerpts}")
NO_DOCS = ("\n\nThe user asked you to answer from the organization's documents, but none of them are about this "
           "question. Begin your answer with \"The documents don't cover this.\" Then, if you can, give brief general "
           "help and say plainly that it is general advice, not from the documents. Do not cite anything.")


def vetted():
    """The license-checked list. Only models named here can be used."""
    return json.loads(MODELS_FILE.read_text())


def ollama(path, payload=None, timeout=600):
    data = json.dumps(payload).encode() if payload is not None else None
    req = urllib.request.Request(current_app.config["OLLAMA_URL"] + path, data=data,
                                 headers={"Content-Type": "application/json"})
    return urllib.request.urlopen(req, timeout=timeout)


# ---- pages -------------------------------------------------------------------------------------
@member
def app_home():
    return render_template("chat.html", can_edit_docs=g.role in ("operator", "editor"),
                           pending=g.role is None and not is_approved(g.user["id"]))


# ---- models ------------------------------------------------------------------------------------
@member
def models():
    try:
        with ollama("/api/tags", timeout=5) as r:
            installed = {m["name"] for m in json.load(r).get("models", [])}
    except (urllib.error.URLError, OSError, ValueError):
        return jsonify(error="The model server is not responding."), 503
    return jsonify([{k: m[k] for k in ("id", "name", "about")}
                    for m in vetted() if m["id"] in installed or f'{m["id"]}:latest' in installed])


# ---- conversations -----------------------------------------------------------------------------
def own(cid):
    c = one("SELECT * FROM conversations WHERE id = ? AND user_id = ?", cid, g.user["id"])
    if not c:
        abort(404)
    return c


@member
def conversations():
    return jsonify([dict(r) for r in q("SELECT id, title, model FROM conversations WHERE user_id = ? "
                                       "ORDER BY created_at DESC LIMIT 200", g.user["id"])])


@member
def conversation(cid):
    c = own(cid)
    if request.method == "DELETE":
        q("DELETE FROM conversations WHERE id = ?", cid)
        return jsonify(ok=True)
    msgs = q("SELECT role, content, sources FROM messages WHERE conversation_id = ? ORDER BY id", cid)
    return jsonify(id=c["id"], title=c["title"], model=c["model"],
                   messages=[{"role": m["role"], "content": m["content"], "sources": json.loads(m["sources"])}
                             for m in msgs])


# ---- documents ---------------------------------------------------------------------------------
def extract_pages(filename, data):
    name = filename.lower()
    if name.endswith(".pdf"):
        from pypdf import PdfReader
        try:
            reader = PdfReader(io.BytesIO(data))
            return [(i + 1, p.extract_text() or "") for i, p in enumerate(reader.pages)]
        except Exception:
            abort(400, "That PDF could not be read.")
    if name.endswith((".txt", ".md", ".csv")):
        return [(1, data.decode("utf-8", errors="replace"))]
    abort(400, "Upload a PDF, .txt, .md or .csv file.")


def split(text, size=900, overlap=150):
    text = re.sub(r"[ \t]+", " ", text).strip()
    if not text:
        return []
    out, cur = [], ""
    for p in re.split(r"\n\s*\n", text):
        if len(cur) + len(p) + 2 <= size:
            cur = f"{cur}\n\n{p}" if cur else p
            continue
        if cur:
            out.append(cur)
        while len(p) > size:
            out.append(p[:size])
            p = p[size - overlap:]
        cur = p
    if cur:
        out.append(cur)
    return out


@member
def documents():
    return jsonify([dict(r) for r in q("SELECT id, filename, sections, created_at FROM documents ORDER BY created_at DESC")])


@editor
def upload():
    f = request.files.get("file")
    if not f:
        abort(400, "Choose a file.")
    data = f.read()
    filename = Path(f.filename or "document").name[:200]
    pieces = [(pg, s) for pg, t in extract_pages(filename, data) for s in split(t)]
    if not pieces:
        abort(400, "No readable text found. Scanned PDFs need OCR first.")
    doc_id = one("INSERT INTO documents (filename, uploaded_by, sections) VALUES (?,?,?) RETURNING id",
                 filename, g.user["id"], len(pieces))["id"]
    for pg, s in pieces:
        q("INSERT INTO sections (text, doc_id, page) VALUES (?,?,?)", s, doc_id, pg)
    audit("uploaded a document", target=filename, sections=len(pieces))
    return jsonify(id=doc_id, sections=len(pieces))


@editor
def delete_document(doc_id):
    d = one("SELECT filename FROM documents WHERE id = ?", doc_id)
    if not d:
        abort(404)
    q("DELETE FROM sections WHERE doc_id = ?", doc_id)
    q("DELETE FROM documents WHERE id = ?", doc_id)
    audit("removed a document", target=d["filename"])
    return jsonify(ok=True)


def search(question, k=4):
    """Keyword search with BM25 ranking (built into SQLite) over the document library."""
    words = [w for w in re.findall(r"[a-z0-9]+", question.lower()) if w not in STOP and len(w) > 1]
    if not words:
        return []
    match = " OR ".join(f'"{w}"' for w in words[:30])
    return [dict(r) for r in q(
        "SELECT m.text, m.page, d.filename FROM (SELECT text, page, doc_id, bm25(sections) AS score FROM sections "
        "WHERE sections MATCH ? ORDER BY score LIMIT ?) m JOIN documents d ON d.id = m.doc_id ORDER BY m.score",
        match, k) if relevant(r["text"], words)]


def relevant(text, words):
    """Keep an excerpt only if it shares at least half of the question's key words.
    BM25 returns something for any shared word, so 'update my computer' would otherwise cite the handbook."""
    found = set(re.findall(r"[a-z0-9]+", text.lower()))
    key = set(words)
    return len(key & found) >= max(1, (len(key) + 1) // 2)


# ---- chat --------------------------------------------------------------------------------------
@member
def chat():
    body = request.get_json(silent=True) or {}
    models_ = {m["id"]: m for m in vetted()}
    model, text = body.get("model"), str(body.get("message", "")).strip()[:8000]
    if model not in models_:
        abort(400, "That model is not on the approved list.")
    if not text:
        abort(400, "Type a message first.")
    if g.role is None and not is_approved(g.user["id"]):
        abort(403, "Your account is waiting for approval. You'll get an email when it's ready.")
    cap = current_app.config["DAILY_MESSAGES"]
    if g.role is None and val("SELECT count(*) FROM messages m JOIN conversations c ON c.id = m.conversation_id "
                              "WHERE c.user_id = ? AND m.role = 'user' AND m.created_at > ?",
                              g.user["id"], time.time() - 86400) >= cap:
        abort(429, f"The demo allows {cap} messages a day per person, so everyone gets a turn. Please come back tomorrow.")
    cid = body.get("conversation_id")
    if cid:
        own(int(cid))
    else:
        cid = one("INSERT INTO conversations (user_id, title, model) VALUES (?,?,?) RETURNING id",
                  g.user["id"], text[:60], model)["id"]
    history = q("SELECT role, content FROM messages WHERE conversation_id = ? ORDER BY id DESC LIMIT 12", cid)[::-1]
    q("INSERT INTO messages (conversation_id, role, content) VALUES (?,?,?)", cid, "user", text)
    use_docs = bool(body.get("use_documents"))
    sources = search(text) if use_docs else []
    org = current_app.config["ORG_NAME"]
    system = BASE_PROMPT.format(org=org)
    if use_docs:
        if sources:
            excerpts = "\n\n".join(f"[{i + 1}] ({s['filename']}, page {s['page']})\n{s['text']}"
                                   for i, s in enumerate(sources))
            system += DOC_PROMPT.format(org=org, excerpts=excerpts)
        else:
            system += NO_DOCS
    payload = {"model": model, "stream": True, "options": {"num_ctx": current_app.config["CONTEXT_TOKENS"]},
               "messages": [{"role": "system", "content": system}]
               + [{"role": h["role"], "content": h["content"]} for h in history]
               + [{"role": "user", "content": text}]}
    if models_[model].get("think") is False:
        payload["think"] = False
    shown = [{"n": i + 1, "filename": s["filename"], "page": s["page"], "text": s["text"][:400]}
             for i, s in enumerate(sources)]
    db_path, base = current_app.config["DATABASE"], current_app.config["OLLAMA_URL"]
    close_db()       # commit now: the database must not stay locked while the model writes its answer

    def stream():
        yield json.dumps({"type": "meta", "conversation_id": cid, "sources": shown}) + "\n"
        answer, stats = "", {}
        try:
            req = urllib.request.Request(base + "/api/chat", data=json.dumps(payload).encode(),
                                         headers={"Content-Type": "application/json"})
            with urllib.request.urlopen(req, timeout=600) as r:
                for line in r:
                    if not line.strip():
                        continue
                    part = json.loads(line)
                    piece = part.get("message", {}).get("content", "")
                    if piece:
                        answer += piece
                        yield json.dumps({"type": "token", "text": piece}) + "\n"
                    if part.get("done"):
                        n, dur = part.get("eval_count", 0), part.get("eval_duration", 0)
                        stats = {"tokens": n, "per_second": round(n / (dur / 1e9), 1) if dur else None}
        except urllib.error.HTTPError as e:
            yield json.dumps({"type": "error", "text": "The model server could not answer (HTTP %d)." % e.code}) + "\n"
        except (urllib.error.URLError, OSError, ValueError):
            yield json.dumps({"type": "error", "text": "The model server stopped responding."}) + "\n"
        finally:
            if answer:
                con = connect(db_path)
                con.execute("INSERT INTO messages (conversation_id, role, content, sources) VALUES (?,?,?,?)",
                            (cid, "assistant", answer, json.dumps(shown)))
                con.close()
        yield json.dumps({"type": "done", "stats": stats}) + "\n"

    return Response(stream(), mimetype="application/x-ndjson", headers={"X-Accel-Buffering": "no"})


def register(app):
    for path, name, view, methods in [
        ("/app", "app_home", app_home, ["GET"]),
        ("/app/api/models", "api_models", models, ["GET"]),
        ("/app/api/conversations", "api_conversations", conversations, ["GET"]),
        ("/app/api/conversations/<int:cid>", "api_conversation", conversation, ["GET", "DELETE"]),
        ("/app/api/documents", "api_documents", documents, ["GET"]),
        ("/app/api/documents/upload", "api_upload", upload, ["POST"]),
        ("/app/api/documents/<int:doc_id>", "api_delete_document", delete_document, ["DELETE"]),
        ("/app/api/chat", "api_chat", chat, ["POST"])]:
        app.add_url_rule(path, name, view, methods=methods)
