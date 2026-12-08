#!/bin/bash
# Server hardening (run as root):  bash /opt/24portal/app/deploy/harden.sh
# firewall (only SSH + web open), fail2ban intrusion prevention, ClamAV daily malware scan, automatic security updates.
set -e
export DEBIAN_FRONTEND=noninteractive
apt-get update -qq
apt-get install -y -qq ufw fail2ban clamav unattended-upgrades >/dev/null

# --- firewall: deny everything inbound except SSH and HTTP/HTTPS; databases and app servers stay on 127.0.0.1 ---
ufw default deny incoming >/dev/null
ufw default allow outgoing >/dev/null
ufw allow OpenSSH >/dev/null
ufw allow 'Nginx Full' >/dev/null
ufw --force enable >/dev/null

# --- fail2ban: ban IPs that keep failing SSH logins or hammer nginx with bad requests; repeat offenders for a week ---
cat > /etc/fail2ban/jail.local <<'EOF'
[DEFAULT]
bantime = 1h
findtime = 10m
maxretry = 5
backend = systemd
ignoreip = 127.0.0.1/8 ::1

[sshd]
enabled = true

[nginx-bad-request]
enabled = true
backend = auto
logpath = /var/log/nginx/access.log

[nginx-botsearch]
enabled = true
backend = auto
logpath = /var/log/nginx/access.log

[recidive]
enabled = true
backend = auto
logpath = /var/log/fail2ban.log
bantime = 1w
findtime = 1d
EOF
systemctl enable --now fail2ban >/dev/null 2>&1
systemctl restart fail2ban

# --- ClamAV: signatures update by themselves (clamav-freshclam); scan web files and uploads every night ---
systemctl enable --now clamav-freshclam >/dev/null 2>&1 || true
mkdir -p /var/log/clamav
cat > /etc/cron.d/clamscan-web <<'EOF'
# nightly malware scan of the websites and every uploaded file (receipts, CVs, evidence); results in /var/log/clamav/scan.log
30 4 * * * root nice -n 19 ionice -c3 clamscan -r -i --no-summary --max-filesize=50M --max-scansize=200M /var/www /var/lib/24portal /var/lib/24cms /opt/24portal >> /var/log/clamav/scan.log 2>&1; [ $? -eq 1 ] && logger -p auth.alert "ClamAV found infected files, see /var/log/clamav/scan.log"
EOF
chmod 644 /etc/cron.d/clamscan-web

# --- automatic security updates ---
cat > /etc/apt/apt.conf.d/20auto-upgrades <<'EOF'
APT::Periodic::Update-Package-Lists "1";
APT::Periodic::Unattended-Upgrade "1";
EOF

echo "HARDEN OK"
ufw status | head -8
fail2ban-client status | tail -2
systemctl is-active clamav-freshclam
