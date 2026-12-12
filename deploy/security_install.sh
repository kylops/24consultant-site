#!/bin/bash
# Installs the Amazon data protection jobs (root): scanners, encrypted backups, 14-day log review, monthly vulnerability scan.
set -e
APP=/opt/24portal/app
[ -x /opt/24sec/venv/bin/pip-audit ] || { python3 -m venv /opt/24sec/venv && /opt/24sec/venv/bin/pip install -q bandit pip-audit; }
rm -f /etc/cron.d/portal-mysqldump
cat > /etc/cron.d/24security <<EOC
40 3 * * * root bash $APP/deploy/backup.sh
15 6 * * 1 root bash $APP/deploy/security_cron.sh review >> /var/log/24security.log 2>&1
30 5 1 * * root bash $APP/deploy/security_cron.sh scan >> /var/log/24security.log 2>&1
EOC
chmod 644 /etc/cron.d/24security
touch /var/log/24portal-release.log /var/log/24backup.log /var/log/24security.log; chmod 640 /var/log/24portal-release.log /var/log/24backup.log /var/log/24security.log
echo INSTALLED; cat /etc/cron.d/24security
