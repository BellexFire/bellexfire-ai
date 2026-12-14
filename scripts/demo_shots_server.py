"""Run a PRIVATE, temporary copy of the app for homepage screenshots (127.0.0.1 only, throwaway database).
Usage (as root, so it can read the env file; nothing is printed from it):
  sudo /var/www/bxf-sandbox/.venv/bin/python scripts/demo_shots_server.py
It uses a fresh database in /tmp with only the made-up sample handbook and one test operator.
Open http://127.0.0.1:8799/app/shot-login in a headless browser to be signed in. Stop it with Ctrl-C."""
import os, sys, tempfile
from pathlib import Path
here = Path(__file__).resolve().parents[1]
for line in open("/etc/bxf-sandbox.env"):
    if "=" in line and not line.lstrip().startswith("#"):
        k, v = line.rstrip("\n").split("=", 1)
        os.environ.setdefault(k, v)
db = Path(tempfile.mkdtemp(prefix="bxf-shots-")) / "shots.db"
os.environ["SANDBOX_DATABASE"] = str(db)
os.environ["SANDBOX_ORIGIN"] = "http://127.0.0.1:8799"
sys.path.insert(0, str(here / "app"))
from sandbox_app import create_app
from sandbox_app.core import connect
from flask import redirect, session
app = create_app({"DATABASE": str(db), "SESSION_COOKIE_SECURE": False})
con = connect(str(db))
con.execute("INSERT INTO users (id, email, email_key, first_name, last_name, email_verified_at, is_test) "
            "VALUES (1, 'demo@example.org', 'demo', 'Demo', 'User', 1, 1)")
con.execute("INSERT INTO admin_users (user_id, role) VALUES (1, 'operator')")
con.execute("INSERT INTO approvals (user_id) VALUES (1)")
con.close()
os.environ["SANDBOX_DATABASE"] = str(db)
import subprocess
subprocess.run([sys.executable, str(here / "scripts/load_sample.py"), str(here / "sample/sample-employee-handbook.md")],
               check=True, env={**os.environ, "PYTHONPATH": str(here / "app")})

@app.route("/app/shot-login")
def shot_login():
    session.update(uid=1, sv=1, how="shots", sid="shots")
    return redirect("/app")

from werkzeug.middleware.shared_data import SharedDataMiddleware
app.wsgi_app = SharedDataMiddleware(app.wsgi_app, {"/assets": str(here / "static/assets")})
print("temporary app on http://127.0.0.1:8799  database:", db)
app.run(host="127.0.0.1", port=8799, threaded=True)
