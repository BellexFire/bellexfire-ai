#!/usr/bin/env bash
# Nightly backup of the sandbox database. Stays on DigitalOcean only:
# a consistent SQLite copy in /var/backups/bxf-sandbox on this droplet, and, if an rclone remote named
# in BXF_DO_SPACES_REMOTE (in /etc/bxf-sandbox-backup.conf) exists, a copy to that DigitalOcean Spaces bucket.
# Never sent to Cloudflare R2 or anywhere else. Fails loudly if the copy is under 1 KB or not intact.
set -euo pipefail
DB=/var/lib/bxf-sandbox/sandbox.db
OUT=/var/backups/bxf-sandbox
KEEP=14
mkdir -p "$OUT"; chmod 700 "$OUT"
F="$OUT/sandbox-$(date +%Y%m%d-%H%M%S).db"
sqlite3 "$DB" ".backup '$F'"
[ "$(sqlite3 "$F" 'PRAGMA integrity_check;')" = "ok" ] || { echo "integrity check FAILED for $F"; exit 1; }
SIZE=$(stat -c %s "$F")
[ "$SIZE" -ge 1024 ] || { echo "backup too small ($SIZE bytes): FAILED"; exit 1; }
gzip -9 "$F"; chmod 600 "$F.gz"
echo "ok $F.gz raw=$SIZE bytes gz=$(stat -c %s "$F.gz") bytes"
ls -1t "$OUT"/sandbox-*.db.gz | tail -n +$((KEEP + 1)) | xargs -r rm -f
if [ -f /etc/bxf-sandbox-backup.conf ]; then
  . /etc/bxf-sandbox-backup.conf
  if [ -n "${BXF_DO_SPACES_REMOTE:-}" ]; then
    rclone copy "$F.gz" "$BXF_DO_SPACES_REMOTE" && echo "copied to DigitalOcean Spaces"
  fi
fi
