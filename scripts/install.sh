#!/usr/bin/env bash
# BellexFire AI Sandbox: install or update on the BellexFire server. Run from the unpacked folder:
#   sudo bash scripts/install.sh
# Safe to re-run. It never stops or edits other sites or services. Every change backs up first (§30).
set -euo pipefail
SRC="$(cd "$(dirname "$0")/.." && pwd)"
# Set these two before running. The install stops if they still hold placeholders.
APP_USER="<SERVER_USER>"      # the Linux user that owns the code
DOMAIN="<YOUR_DOMAIN>"
case "$APP_USER$DOMAIN" in *"<"*) echo "Edit APP_USER and DOMAIN at the top of scripts/install.sh first."; exit 1;; esac
DEST=/var/www/bxf-sandbox
STAMP=$(date +%Y%m%d-%H%M%S)
BK=/home/$APP_USER/backups/bxf-sandbox-$STAMP
mkdir -p "$BK"
say() { printf '\n== %s\n' "$*"; }

say "1. Preflight"
ss -ltn | grep -q ':11434 ' && ! systemctl is-active --quiet ollama && { echo "Port 11434 is used by something else. Stop."; exit 1; }
[ -d "$DEST" ] && cp -a "$DEST" "$BK/www" && echo "backed up $DEST"
[ -f /var/lib/bxf-sandbox/sandbox.db ] && sqlite3 /var/lib/bxf-sandbox/sandbox.db ".backup '$BK/sandbox.db'" && echo "backed up database"

say "2. Code into $DEST (owned by $APP_USER; www-data can run it, never change it: §26.6)"
mkdir -p "$DEST"
rsync -a --delete --exclude .venv --exclude __pycache__ --exclude tests --exclude "static/assets/fonts/" "$SRC/" "$DEST/"
chown -R $APP_USER:www-data "$DEST"
find "$DEST" -path "$DEST/.venv" -prune -o -type d -exec chmod 750 {} + ; find "$DEST" -path "$DEST/.venv" -prune -o -type f -exec chmod 640 {} +
chmod 750 "$DEST/scripts/"*.sh
# public pages: fill the contact address from the env file
CONTACT=$(grep -E '^SANDBOX_CONTACT_EMAIL=' /etc/bxf-sandbox.env 2>/dev/null | cut -d= -f2- || true)
[ -n "$CONTACT" ] && sed -i "s#__CONTACT_EMAIL__#$CONTACT#g" "$DEST"/static/*.html

say "2b. Self-hosted fonts (SIL OFL; fetched once from the npm registry, never a font CDN at page load)"
F="$DEST/static/assets/fonts"; mkdir -p "$F"
if [ ! -f "$F/inter-600.woff2" ]; then
  T=$(mktemp -d); ( cd "$T" && npm pack -q @fontsource/orbitron@5.3.1 @fontsource/inter@5.3.2 >/dev/null && for t in *.tgz; do mkdir -p "${t%.tgz}" && tar xzf "$t" -C "${t%.tgz}"; done
    for w in 400 600 800; do cp fontsource-orbitron-5.3.1/package/files/orbitron-latin-$w-normal.woff2 "$F/orbitron-$w.woff2"; done
    for w in 400 500 600; do cp fontsource-inter-5.3.2/package/files/inter-latin-$w-normal.woff2 "$F/inter-$w.woff2"; done
    cp fontsource-orbitron-5.3.1/package/LICENSE "$F/OFL-orbitron.txt"; cp fontsource-inter-5.3.2/package/LICENSE "$F/OFL-inter.txt" )
  rm -rf "$T"; chown -R $APP_USER:www-data "$F"; chmod 640 "$F"/*
fi
ls "$F"

say "3. Python venv"
[ -x "$DEST/.venv/bin/python" ] || sudo -u "$APP_USER" python3 -m venv "$DEST/.venv"
sudo -u "$APP_USER" "$DEST/.venv/bin/pip" install -q --disable-pip-version-check -r "$DEST/requirements.txt"
chown -R $APP_USER:www-data "$DEST/.venv"; chmod -R g+rX,o-rwx "$DEST/.venv"

say "4. Secrets file /etc/bxf-sandbox.env (root:root 600). Values are never printed."
if [ ! -f /etc/bxf-sandbox.env ]; then
  install -m 600 -o root -g root "$SRC/deploy/bxf-sandbox.env.example" /etc/bxf-sandbox.env
  KEY=$(python3 -c 'import secrets; print(secrets.token_urlsafe(48))')
  sed -i "s#^SANDBOX_SECRET_KEY=.*#SANDBOX_SECRET_KEY=$KEY#" /etc/bxf-sandbox.env
  BREVO=$(sudo -u "$APP_USER" bash -c 'source ~/.ai-secrets >/dev/null 2>&1; printf %s "${BREVO_API_KEY:-}"')
  [ -n "$BREVO" ] && sed -i "s#^SANDBOX_BREVO_KEY=.*#SANDBOX_BREVO_KEY=$BREVO#" /etc/bxf-sandbox.env
  echo "created; secret key generated; Brevo key copied from ~/.ai-secrets: $([ -n "$BREVO" ] && echo yes || echo NO)"
  echo "Now set SANDBOX_MAIL_FROM, SANDBOX_SUPPORT_TO and SANDBOX_CONTACT_EMAIL in /etc/bxf-sandbox.env, then re-run."
  exit 0
fi
grep -o '^[A-Z_]*=.' /etc/bxf-sandbox.env | sed 's/=.$/=(set)/' | tr '\n' ' '; echo

say "5. Ollama (MIT), capped at 2.5 GB RAM, 2 cores, one model at a time"
if ! command -v ollama >/dev/null; then curl -fsSL https://ollama.com/install.sh | sh; fi
mkdir -p /etc/systemd/system/ollama.service.d
[ -f /etc/systemd/system/ollama.service.d/override.conf ] && cp /etc/systemd/system/ollama.service.d/override.conf "$BK/"
# restart Ollama only when its settings change: a restart cuts off any answer that is still being written
OV=/etc/systemd/system/ollama.service.d/override.conf
if ! cmp -s "$SRC/deploy/systemd/ollama-override.conf" "$OV"; then
  install -m 644 "$SRC/deploy/systemd/ollama-override.conf" "$OV"
  systemctl daemon-reload; systemctl enable --now ollama; systemctl restart ollama; sleep 3
else
  systemctl enable --now ollama
fi
for m in qwen3:1.7b granite3.3:2b; do ollama list | grep -q "^$m" || ollama pull "$m"; done
ollama list

say "6. App + mailer services"
UNIT_CHANGED=0
cmp -s "$SRC/deploy/systemd/bxf-sandbox-app.service" /etc/systemd/system/bxf-sandbox-app.service || UNIT_CHANGED=1
install -m 644 "$SRC/deploy/systemd/bxf-sandbox-app.service" /etc/systemd/system/
install -m 644 "$SRC/deploy/systemd/bxf-sandbox-mailer.service" /etc/systemd/system/
install -m 644 "$SRC/deploy/systemd/bxf-sandbox-mailer.timer" /etc/systemd/system/
install -m 644 "$SRC/deploy/systemd/bxf-sandbox-backup.service" /etc/systemd/system/
install -m 644 "$SRC/deploy/systemd/bxf-sandbox-backup.timer" /etc/systemd/system/
systemctl daemon-reload
systemctl enable --now bxf-sandbox-app bxf-sandbox-mailer.timer bxf-sandbox-backup.timer
# a graceful reload lets answers that are still streaming finish (up to the graceful timeout)
if [ "$UNIT_CHANGED" = 1 ]; then systemctl restart bxf-sandbox-app; else systemctl reload-or-restart bxf-sandbox-app; fi; sleep 2; systemctl --no-pager --lines=3 status bxf-sandbox-app | head -5
# load the sample handbook once, so the document answers work on day one
python3 - "$DEST" <<'PY'
import subprocess, sys
dest = sys.argv[1]
pairs = [l.strip() for l in open("/etc/bxf-sandbox.env") if "=" in l and not l.lstrip().startswith("#")]
subprocess.run(["sudo", "-u", "www-data", "env", *pairs, f"PYTHONPATH={dest}/app", f"{dest}/.venv/bin/python",
                f"{dest}/scripts/load_sample.py", f"{dest}/sample/sample-employee-handbook.md"], check=True)
PY

say "7. nginx snippets + vhost (tested before reload)"
install -m 644 "$SRC/deploy/nginx/bxfai-headers.conf" /etc/nginx/snippets/
install -m 644 "$SRC/deploy/nginx/bxfai-proxy.conf" /etc/nginx/snippets/
if [ -f /etc/letsencrypt/live/$DOMAIN/fullchain.pem ]; then
  [ -f /etc/nginx/sites-available/$DOMAIN ] && cp /etc/nginx/sites-available/$DOMAIN "$BK/"
  sed "s#<YOUR_DOMAIN>#$DOMAIN#g" "$SRC/deploy/nginx/site.conf" | install -m 644 /dev/stdin /etc/nginx/sites-available/$DOMAIN
  ln -sf /etc/nginx/sites-available/$DOMAIN /etc/nginx/sites-enabled/$DOMAIN
  nginx -t && systemctl reload nginx && echo "nginx reloaded"
else
  echo "No certificate yet. Get one first (DNS-01, no DNS record change needed):"
  echo "  sudo certbot certonly --dns-cloudflare --dns-cloudflare-credentials /root/.secrets/cloudflare.ini --dns-cloudflare-propagation-seconds 60 -d $DOMAIN -d www.$DOMAIN"
  echo "then re-run this script."
fi
say "Done. Backups in $BK"
