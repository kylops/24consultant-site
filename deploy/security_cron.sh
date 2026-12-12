#!/bin/bash
# Security checks for the Amazon data protection programme (run as root by cron):
#   review  — every Monday; files a 14-day log review when the last one is 13+ days old
#   scan    — 1st of each month; vulnerability scan (libraries, pending security updates, open ports, malware)
# The server facts go to /var/lib/24portal/security; the portal files the report, e-mails the admin and opens to-dos.
set -u
MODE=${1:-review}; SECDIR=/var/lib/24portal/security; SEC=/opt/24sec/venv; APP=/opt/24portal/app
mkdir -p "$SECDIR"; chmod 750 "$SECDIR"
[ -x "$SEC/bin/pip-audit" ] || { python3 -m venv "$SEC" && "$SEC/bin/pip" install -q bandit pip-audit; }

if [ "$MODE" = review ]; then
  {
    echo "Blocked IPs (fail2ban) in the last 14 days:"
    zgrep -h " Ban " /var/log/fail2ban.log* 2>/dev/null | awk -v d="$(date -d '-14 days' +%F)" '$1>=d' | awk '{print $NF}' | sort | uniq -c | sort -rn | head -20 | sed 's/^/  /' || true
    echo "  total bans: $(zgrep -h " Ban " /var/log/fail2ban.log* 2>/dev/null | awk -v d="$(date -d '-14 days' +%F)" '$1>=d' | wc -l)"
    echo; echo "SSH sign-ins accepted in the last 14 days:"
    journalctl -u ssh -u sshd --since "-14 days" --no-pager 2>/dev/null | grep -E "Accepted (publickey|password)" | awk '{print "  "$1" "$2" "$3"  "$9"  from "$11}' | tail -40
    echo; echo "Failed SSH attempts in the last 14 days: $(journalctl -u ssh -u sshd --since "-14 days" --no-pager 2>/dev/null | grep -c 'Failed password\|Invalid user')"
    echo; echo "Malware scan (ClamAV) findings in the last 14 days:"
    grep -h "FOUND" /var/log/clamav/scan.log 2>/dev/null | tail -20 | sed 's/^/  /'; echo "  infected files: $(grep -c FOUND /var/log/clamav/scan.log 2>/dev/null || echo 0)"
    echo; echo "Releases (scanned before going live):"; tail -n 20 /var/log/24portal-release.log 2>/dev/null | sed 's/^/  /'
    echo; echo "Firewall:"; ufw status 2>/dev/null | sed 's/^/  /'
  } > "$SECDIR/review.txt" 2>&1
else
  F="$SECDIR/scan.json"; echo "[]" > "$F"
  add(){ python3 - "$F" "$1" "$2" "$3" "$4" <<'PY'
import json,sys; f,sev,i,t,d=sys.argv[1:]; L=json.load(open(f)); L.append(dict(severity=sev,id=i,title=t,detail=d)); json.dump(L,open(f,'w'))
PY
  }
  {
    echo "== Libraries with known vulnerabilities (pip-audit) =="
    /opt/24portal/venv/bin/pip freeze 2>/dev/null | grep -v '^-e' > /tmp/sec-req.txt
    "$SEC/bin/pip-audit" -r /tmp/sec-req.txt --progress-spinner off -f json -o /tmp/sec-audit.json >/dev/null 2>&1
    python3 - <<'PY'
import json
try: d=json.load(open('/tmp/sec-audit.json'))
except Exception: d={'dependencies':[]}
n=0
for dep in d.get('dependencies',[]):
    for v in dep.get('vulns',[]):
        n+=1; print('  %s %s: %s (fix: %s)' % (dep['name'], dep['version'], v['id'], ', '.join(v.get('fix_versions') or ['none'])))
print('  total: %d' % n)
PY
    python3 - "$F" <<'PY'
import json,sys
try: d=json.load(open('/tmp/sec-audit.json'))
except Exception: d={'dependencies':[]}
L=json.load(open(sys.argv[1]))
for dep in d.get('dependencies',[]):
    for v in dep.get('vulns',[]):
        L.append(dict(severity='high', id='pip:%s:%s' % (dep['name'], v['id']), title='%s %s has %s' % (dep['name'], dep['version'], v['id']), detail='Upgrade to %s' % ', '.join(v.get('fix_versions') or ['a fixed version'])))
json.dump(L,open(sys.argv[1],'w'))
PY
    echo; echo "== Pending security updates (Ubuntu) =="
    apt-get update -qq >/dev/null 2>&1
    S=$(apt-get -s dist-upgrade 2>/dev/null | grep -i '^Inst' | grep -i security)
    echo "${S:-  none}" | sed 's/^Inst /  /'
    N=$(echo -n "$S" | grep -c . || true)
    [ "$N" -gt 0 ] && add high "apt-security-$(date +%Y%m)" "$N pending Ubuntu security updates" "Automatic updates should install these; run apt upgrade if they stay pending"
    [ -f /var/run/reboot-required ] && { echo "  reboot required"; add high "reboot-$(date +%Y%m)" "Server reboot required to finish security updates" "Reboot at a quiet time"; }
    echo; echo "== Ports open to the internet =="
    ss -tlnH | awk '{print $4}' | grep -vE '^(127\.|\[::1\]|::1)' | sed 's/^/  /'
    for p in $(ss -tlnH | awk '{print $4}' | grep -vE '^(127\.|\[::1\]|::1)' | sed 's/.*://' | sort -u); do
      case "$p" in 22|80|443) ;; *) ufw status | grep -qE "^$p(/tcp)? +ALLOW" && add critical "port-$p" "Port $p is open to the internet" "Only 22, 80 and 443 should be reachable";; esac
    done
    echo; echo "== Firewall =="; ufw status | sed 's/^/  /'
    ufw status | grep -q "Status: active" || add critical "ufw-off" "Firewall is not active" "Run ufw enable"
    echo; echo "== Malware (ClamAV, last 30 days) =="
    I=$(grep -c FOUND /var/log/clamav/scan.log 2>/dev/null || true); echo "  infected files: ${I:-0}"
    [ "${I:-0}" -gt 0 ] && add critical "clamav-$(date +%Y%m)" "ClamAV found $I infected files" "See /var/log/clamav/scan.log"
    echo; echo "== Services =="; for s in portal24 cms24 nginx mariadb fail2ban clamav-freshclam; do echo "  $s: $(systemctl is-active $s)"; done
    systemctl is-active fail2ban >/dev/null || add high "fail2ban-off" "fail2ban is not running" "systemctl restart fail2ban"
  } > "$SECDIR/scan.txt" 2>&1
fi
chown -R www-data:www-data "$SECDIR"
set -a; . /etc/24portal.env; set +a          # root reads the portal settings, the report itself runs as the portal user
export PORTAL_DATA=/var/lib/24portal PORTAL_CHSYNC=0 PORTAL_DIGEST=0 PORTAL_ALERTS=0 SEC_FORCE=${SEC_FORCE:-0}
cd "$APP" && sudo -E -u www-data /opt/24portal/venv/bin/python -c "import app; print('report', app.security_run('$MODE'))" 2>&1 | tail -2
