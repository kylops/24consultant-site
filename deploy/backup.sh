#!/bin/bash
# Nightly encrypted backup (root, 03:40): every portal database, the website admin data and uploaded files.
# - Encrypted with AES-256 (openssl, PBKDF2) using a key that is NOT stored with the backups (/root/.24backup.key;
#   the owner keeps a copy in a password manager). Encryption keys of the portal itself are never put in a backup.
# - Kept 14 days on the server; copied to object storage in another region when /etc/24backup.env is set
#   (RCLONE_CONFIG_OFF_* variables + OFFSITE=off:bucket/path), kept there 90 days.
# - Result written to /var/log/24backup.log and to the security review.
set -u
KEY=/root/.24backup.key; DIR=/var/backups/24portal; LOG=/var/log/24backup.log; TS=$(date +%Y%m%d-%H%M)
W=$(mktemp -d); trap 'rm -rf "$W"' EXIT
log(){ echo "$(date -Is) $*" >> "$LOG"; }
mkdir -p "$DIR"; chmod 700 "$DIR"
[ -s "$KEY" ] || { umask 077; openssl rand -base64 48 > "$KEY"; log "new backup key created"; }
for d in $(mariadb -N -e "SHOW DATABASES LIKE 'portal\_%'"); do mysqldump --single-transaction --routines "$d" > "$W/$d.sql" || log "FAIL dump $d"; done
tar -C / --exclude='var/lib/24portal/*.key' --exclude='var/lib/24portal/data.keys' --exclude='var/lib/24cms/secret*' \
    -czf "$W/files.tgz" var/lib/24portal var/lib/24cms 2>/dev/null
tar -C "$W" -czf - $(cd "$W" && ls *.sql files.tgz 2>/dev/null) | openssl enc -aes-256-cbc -pbkdf2 -iter 200000 -salt -pass file:"$KEY" -out "$DIR/24-$TS.tgz.enc" \
  || { log "FAIL encrypt"; exit 1; }
chmod 600 "$DIR/24-$TS.tgz.enc"
SIZE=$(du -h "$DIR/24-$TS.tgz.enc" | cut -f1)
find "$DIR" -name '24-*.tgz.enc' -mtime +14 -delete; find "$DIR" -name 'portal_*.sql.gz' -delete   # old unencrypted dumps are removed
OFF="local only (offsite storage not configured yet)"
if [ -f /etc/24backup.env ]; then
  set -a; . /etc/24backup.env; set +a
  command -v rclone >/dev/null || apt-get install -y -qq rclone >/dev/null 2>&1
  if rclone copy "$DIR/24-$TS.tgz.enc" "$OFFSITE/" 2>>"$LOG"; then
    rclone delete --min-age 90d "$OFFSITE/" 2>>"$LOG"; OFF="copied to $OFFSITE"
  else OFF="OFFSITE COPY FAILED"; fi
fi
log "backup 24-$TS.tgz.enc ($SIZE) — $OFF"
mkdir -p /var/lib/24portal/security; tail -n 14 "$LOG" > /var/lib/24portal/security/backup.txt; chown -R www-data:www-data /var/lib/24portal/security
