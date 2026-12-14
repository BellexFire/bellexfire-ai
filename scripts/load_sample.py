"""Load a document into the library once (skips it if a document with that name is already there)."""
import sys
from pathlib import Path

from sandbox_app import create_app
from sandbox_app.chat import split
from sandbox_app.core import connect

path = Path(sys.argv[1])
app = create_app()
con = connect(app.config["DATABASE"])
if con.execute("SELECT 1 FROM documents WHERE filename = ?", (path.name,)).fetchone():
    print("sample already loaded")
else:
    pieces = split(path.read_text())
    doc = con.execute("INSERT INTO documents (filename, sections) VALUES (?, ?) RETURNING id", (path.name, len(pieces))).fetchone()[0]
    con.executemany("INSERT INTO sections (text, doc_id, page) VALUES (?,?,1)", [(p, doc) for p in pieces])
    print(f"loaded {path.name}: {len(pieces)} sections")
con.close()
