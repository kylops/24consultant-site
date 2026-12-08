#!/bin/bash
# Set up / update the new Laravel portal (v2/) on the server. Safe to run again: it is also the deploy script.
#   sudo bash /opt/24portal/app/deploy/v2-setup.sh
# What it does:
#   1. PHP extensions and Composer (first time)
#   2. a separate PHP-FPM pool "portal2" (max 3 processes, 128 MB each) so it never starves the WordPress sites
#   3. v2/.env (first time): app key, MariaDB user from /etc/24portal.env, file sessions and cache
#   4. composer install, translations from i18n.json, caches, tests
#   5. nginx: the sign-in check and the Laravel addresses (deploy/nginx-v2.conf), only if nginx -t passes
set -euo pipefail
APP=/opt/24portal/app; V2=$APP/v2; ENVF=/etc/24portal.env

echo "== 1. packages"
NEED=""
for p in php8.3-fpm php8.3-mysql php8.3-mbstring php8.3-xml php8.3-curl php8.3-zip php8.3-bcmath php8.3-intl unzip composer; do
  dpkg -s $p >/dev/null 2>&1 || NEED="$NEED $p"
done
if [ -n "$NEED" ]; then apt-get update -q && DEBIAN_FRONTEND=noninteractive apt-get install -y -q $NEED; fi

echo "== 2. PHP-FPM pool portal2"
POOL=/etc/php/8.3/fpm/pool.d/portal2.conf
cat > $POOL.new <<'EOF'
[portal2]
user = www-data
group = www-data
listen = /run/php/portal2.sock
listen.owner = www-data
listen.group = www-data
pm = ondemand
pm.max_children = 3
pm.process_idle_timeout = 30s
pm.max_requests = 500
php_admin_value[memory_limit] = 128M
php_admin_value[upload_max_filesize] = 20M
php_admin_value[post_max_size] = 20M
php_admin_value[expose_php] = Off
EOF
if ! cmp -s $POOL.new $POOL 2>/dev/null; then mv $POOL.new $POOL; php-fpm8.3 -t && systemctl reload php8.3-fpm; else rm $POOL.new; fi

echo "== 3. settings (v2/.env)"
cd $V2
if [ ! -f .env ]; then
  URL=$(grep '^PORTAL_DB=' $ENVF | cut -d= -f2-)
  [ -n "$URL" ] || { echo "PORTAL_DB missing in $ENVF"; exit 1; }
  DBUSER=$(echo "$URL" | sed -E 's#mysql://([^:]+):.*#\1#'); DBPASS=$(echo "$URL" | sed -E 's#mysql://[^:]+:([^@]+)@.*#\1#')
  PREFIX=$(echo "$URL" | sed -E 's#.*/([^/]*)$#\1#')
  cat > .env <<EOF
APP_NAME="24 Portal"
APP_ENV=production
APP_KEY=
APP_DEBUG=false
APP_URL=https://portal.24consultant.ca
APP_LOCALE=zh
APP_FALLBACK_LOCALE=zh
LOG_CHANNEL=daily
LOG_LEVEL=warning
DB_CONNECTION=master
DB_SOCKET=/run/mysqld/mysqld.sock
DB_USERNAME=$DBUSER
DB_PASSWORD=$DBPASS
PORTAL_DB_PREFIX=${PREFIX:-portal_}
SESSION_DRIVER=file
SESSION_COOKIE=portal_v2
SESSION_SECURE_COOKIE=true
CACHE_STORE=file
QUEUE_CONNECTION=sync
PORTAL_LEGACY_URL=http://127.0.0.1:8090
PORTAL_BASE_URL=https://portal.24consultant.ca
EOF
  chmod 640 .env; chown root:www-data .env
fi

echo "== 4. code"
export COMPOSER_ALLOW_SUPERUSER=1
composer install -q --no-interaction --optimize-autoloader
grep -q '^APP_KEY=base64' .env || php artisan key:generate --force -q
mkdir -p storage/framework/{cache,sessions,views} storage/logs bootstrap/cache lang
chown -R www-data:www-data storage bootstrap/cache lang
php artisan optimize:clear -q
php artisan portal:lang
php artisan test
php artisan config:cache -q && php artisan route:cache -q && php artisan view:cache -q
chown -R www-data:www-data storage bootstrap/cache
systemctl reload php8.3-fpm

echo "== 5. nginx"
cp $APP/deploy/nginx-v2.conf /etc/nginx/snippets/portal-v2.conf
cp $APP/deploy/nginx-v2-php.conf /etc/nginx/snippets/portal-v2-php.conf
SITE=/etc/nginx/sites-enabled/portal24
if ! grep -q 'snippets/portal-v2.conf' $SITE; then
  cp $SITE /root/portal24.nginx.bak-$(date +%Y%m%d-%H%M%S)
  # first "location / {" is the https server's (the http one only redirects)
  sed -i '0,/^\s*location \/ {/s//    include snippets\/portal-v2.conf;\n    location \/ {/' $SITE
fi
if nginx -t 2>&1; then systemctl reload nginx; else echo "nginx test failed: not reloaded"; exit 1; fi
echo "V2 OK"
