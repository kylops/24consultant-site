#!/bin/bash
# Run as root on the server:  bash /opt/24portal/app/deploy/install.sh
set -e
APP=/opt/24portal/app
command -v python3 >/dev/null || apt-get install -y python3
python3 -m venv /opt/24portal/venv 2>/dev/null || { apt-get install -y python3-venv; python3 -m venv /opt/24portal/venv; }
/opt/24portal/venv/bin/pip install -q -r $APP/requirements.txt
mkdir -p /var/lib/24portal/uploads && chown -R www-data:www-data /var/lib/24portal && chmod 700 /var/lib/24portal
cp $APP/deploy/portal.service /etc/systemd/system/portal24.service
systemctl daemon-reload && systemctl enable --now portal24 && systemctl restart portal24
if [ ! -f /etc/nginx/sites-available/portal24 ]; then
  cp $APP/deploy/nginx.conf /etc/nginx/sites-available/portal24
  ln -sf /etc/nginx/sites-available/portal24 /etc/nginx/sites-enabled/portal24
fi
nginx -t && systemctl reload nginx
if ! grep -q 443 /etc/nginx/sites-available/portal24; then
  certbot --nginx -d portal.24consultant.ca --non-interactive --agree-tos -m info@24consultant.ca --redirect
fi
echo "PORTAL INSTALL OK"; systemctl is-active portal24
