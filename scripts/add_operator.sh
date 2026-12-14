#!/usr/bin/env bash
# Give an existing, confirmed account a role (§31.7). The person signs up at /signup and confirms first.
#   sudo scripts/add_operator.sh person@example.com operator      # operator | editor | viewer
set -euo pipefail
EMAIL="${1:?email}"; ROLE="${2:-operator}"
[[ "$EMAIL" =~ ^[^@[:space:]\'\"]+@[^@[:space:]\'\"]+$ ]] || { echo "bad email"; exit 1; }
[[ "$ROLE" =~ ^(operator|editor|viewer)$ ]] || { echo "role must be operator, editor or viewer"; exit 1; }
DB=/var/lib/bxf-sandbox/sandbox.db
sudo -u www-data /var/www/bxf-sandbox/.venv/bin/python - "$DB" "$EMAIL" "$ROLE" <<'PY'
import sqlite3, sys, json
db, email, role = sys.argv[1], sys.argv[2].lower(), sys.argv[3]
con = sqlite3.connect(db)
row = con.execute("SELECT id FROM users WHERE email = ? AND email_verified_at IS NOT NULL", (email,)).fetchone()
if not row:
    sys.exit("NOT FOUND: sign up at https://<YOUR_DOMAIN>/signup and confirm the email first")
con.execute("INSERT INTO admin_users (user_id, role) VALUES (?, ?) ON CONFLICT (user_id) DO UPDATE SET role = excluded.role", (row[0], role))
con.execute("INSERT INTO audit_log (action, target, detail) VALUES ('operator role set', ?, ?)", (email, json.dumps({"role": role})))
con.commit()
print(f"ok: {email} is now {role}")
PY
