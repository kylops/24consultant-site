#!/bin/bash
# Restore from an encrypted backup (tested procedure; RPO 24 h, RTO about 4 h on a new server).
# usage: sudo bash restore.sh /var/backups/24portal/24-YYYYMMDD-HHMM.tgz.enc  [--apply]
# Without --apply it only decrypts and checks the archive into /root/restore-check.
set -eu
F=$1; KEY=/root/.24backup.key; OUT=/root/restore-check
rm -rf "$OUT"; mkdir -p "$OUT"; chmod 700 "$OUT"
openssl enc -d -aes-256-cbc -pbkdf2 -iter 200000 -pass file:"$KEY" -in "$F" | tar -xz -C "$OUT"
ls -la "$OUT"; tar -tzf "$OUT/files.tgz" | head -5
for s in "$OUT"/*.sql; do echo "$(basename "$s"): $(grep -c 'INSERT INTO' "$s") insert statements"; done
if [ "${2:-}" = "--apply" ]; then
  systemctl stop portal24 cms24
  for s in "$OUT"/*.sql; do d=$(basename "$s" .sql); mariadb -e "CREATE DATABASE IF NOT EXISTS \`$d\`"; mariadb "$d" < "$s"; done
  tar -xzf "$OUT/files.tgz" -C /
  systemctl start portal24 cms24; echo "RESTORED"
fi
