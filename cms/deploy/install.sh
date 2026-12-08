#!/bin/bash
# Run as root on the server:  SITE_ROOT=/path/to/website bash /opt/24portal/app/cms/deploy/install.sh
# The admin ships in the portal's checkout (folder cms/) but runs as its own service, with its own login and data.
set -e
APP=/opt/24portal/app/cms
: "${SITE_ROOT:?set SITE_ROOT to the folder nginx serves www.24consultant.ca from}"
/opt/24portal/venv/bin/pip install -q -r $APP/requirements.txt
mkdir -p /var/lib/24cms/inquiries && chown -R www-data:www-data /var/lib/24cms && chmod 700 /var/lib/24cms
if [ ! -f /etc/24cms.env ]; then
  { echo "SITE_ROOT=$SITE_ROOT"; echo "CMS_URL=https://cms.24consultant.ca"; grep -E '^(SMTP_|INQUIRY_TO)' /etc/24portal.env 2>/dev/null || true; } > /etc/24cms.env
  chmod 600 /etc/24cms.env
fi
# the admin edits the website's HTML files: give its service user write access to them (files stay readable by nginx)
chgrp -R www-data "$SITE_ROOT" && chmod -R g+w "$SITE_ROOT" && find "$SITE_ROOT" -type d -exec chmod g+s {} +
cp $APP/deploy/cms.service /etc/systemd/system/cms24.service
systemctl daemon-reload && systemctl enable --now cms24 && systemctl restart cms24
if [ ! -f /etc/nginx/sites-available/cms24 ]; then
  cp $APP/deploy/nginx.conf /etc/nginx/sites-available/cms24
  ln -sf /etc/nginx/sites-available/cms24 /etc/nginx/sites-enabled/cms24
fi
nginx -t && systemctl reload nginx
if ! grep -q 443 /etc/nginx/sites-available/cms24; then
  certbot --nginx -d cms.24consultant.ca --non-interactive --agree-tos -m info@24consultant.ca --redirect
fi
echo "CMS INSTALL OK"; systemctl is-active cms24
