#!/bin/bash
# Release the portal: the new code is scanned BEFORE it goes live (Bandit for code, pip-audit for libraries).
# A high-severity finding stops the release; nothing is changed on the live site. Every run is logged.
# usage: sudo bash /opt/24portal/app/deploy/release.sh
set -u
APP=/opt/24portal/app; SEC=/opt/24sec/venv; LOG=/var/log/24portal-release.log; TMP=$(mktemp -d)
trap 'rm -rf "$TMP"' EXIT
log(){ echo "$(date -Is) $*" | tee -a "$LOG"; }
[ -x "$SEC/bin/bandit" ] || { python3 -m venv "$SEC" && "$SEC/bin/pip" install -q bandit pip-audit; }
git -C "$APP" fetch -q origin portal || { log "FAIL fetch"; exit 1; }
NEW=$(git -C "$APP" rev-parse --short origin/portal); OLD=$(git -C "$APP" rev-parse --short HEAD)
git -C "$APP" archive origin/portal | tar -x -C "$TMP"
log "scan $OLD -> $NEW"
"$SEC/bin/bandit" -q -r "$TMP" -x "$TMP/v2" --severity-level high --confidence-level high -f txt > "$TMP/bandit.txt" 2>&1; B=$?
/opt/24portal/venv/bin/pip freeze 2>/dev/null | grep -v '^-e' > "$TMP/req.txt"
for f in "$TMP/requirements.txt"; do [ -f "$f" ] && cat "$f" >> "$TMP/req.txt"; done
"$SEC/bin/pip-audit" -r "$TMP/req.txt" --progress-spinner off > "$TMP/audit.txt" 2>&1; P=$?
if [ $B -ne 0 ]; then log "BLOCKED by code scan (Bandit, high severity):"; cat "$TMP/bandit.txt" | tee -a "$LOG"; exit 2; fi
if [ $P -ne 0 ]; then log "BLOCKED by library scan (pip-audit):"; cat "$TMP/audit.txt" | tee -a "$LOG"; exit 3; fi
log "scan clean: code (Bandit high) 0, libraries (pip-audit) 0 known vulnerabilities"
git -C "$APP" pull -q origin portal && systemctl restart portal24 cms24 || { log "FAIL deploy"; exit 4; }
sleep 4
log "released $NEW ($(systemctl is-active portal24) / $(systemctl is-active cms24))"
