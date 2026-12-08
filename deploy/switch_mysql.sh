#!/bin/bash
# Move portal.24consultant.ca from SQLite files to MariaDB (run once, as root: sudo bash switch_mysql.sh)
#   1. backs up the SQLite files            4. stops the portal, copies the data, checks every table
#   2. creates the MariaDB user and databases 5. compares the portal's key numbers old vs new
#   3. installs the MariaDB driver           6. switches the setting and starts the portal again
# Anything that fails stops the script and the portal stays on SQLite.
# Roll back:  sudo bash switch_mysql.sh rollback   (puts the portal back on the untouched SQLite files)
set -euo pipefail
APP=/opt/24portal/app; VENV=/opt/24portal/venv; DATA=/var/lib/24portal; ENVF=/etc/24portal.env
BK=/var/backups/24portal; TS=$(date +%Y%m%d-%H%M%S)
mkdir -p $BK; chmod 700 $BK

if [ "${1:-}" = "rollback" ]; then
  sed -i '/^PORTAL_DB=/d' $ENVF
  systemctl restart portal24; sleep 3; systemctl is-active portal24
  echo "ROLLED BACK: portal is on the SQLite files again"; exit 0
fi

echo "== 1. backup of the SQLite files"
tar czf $BK/sqlite-$TS.tgz -C $(dirname $DATA) $(basename $DATA)/master.db $(basename $DATA)/companies
ls -l $BK/sqlite-$TS.tgz

echo "== 2. MariaDB user (password generated here, stored only in $ENVF)"
if grep -q '^PORTAL_DB=' $ENVF; then
  URL=$(grep '^PORTAL_DB=' $ENVF | cut -d= -f2-)
else
  PW=$(openssl rand -hex 24)
  mariadb -e "CREATE USER IF NOT EXISTS 'portal'@'localhost' IDENTIFIED BY '$PW'; ALTER USER 'portal'@'localhost' IDENTIFIED BY '$PW';
              GRANT ALL PRIVILEGES ON \`portal\\_%\`.* TO 'portal'@'localhost'; FLUSH PRIVILEGES;"
  URL="mysql://portal:$PW@localhost/portal_"
fi

echo "== 3. driver"
$VENV/bin/pip install -q pymysql
$VENV/bin/python -c "import pymysql; print('pymysql', pymysql.__version__)"

echo "== 4. stop, copy, check"
systemctl stop portal24
trap 'echo "FAILED — starting the portal again on SQLite"; systemctl start portal24' ERR
cd $APP
PORTAL_DB="$URL" $VENV/bin/python deploy/migrate_mysql.py $DATA --fresh

echo "== 5. same numbers on both?"
set -a; . $ENVF; set +a
unset PORTAL_DB
export PORTAL_DATA=$DATA
runuser -u www-data -- $VENV/bin/python deploy/compare_backends.py > /tmp/cmp_sqlite.json 2>/tmp/cmp_sqlite.err
PORTAL_DB="$URL" runuser -u www-data -- $VENV/bin/python deploy/compare_backends.py > /tmp/cmp_mysql.json 2>/tmp/cmp_mysql.err
if ! diff /tmp/cmp_sqlite.json /tmp/cmp_mysql.json; then echo "NUMBERS DIFFER"; false; fi
echo "identical"

echo "== 6. switch"
grep -q '^PORTAL_DB=' $ENVF || echo "PORTAL_DB=$URL" >> $ENVF
chmod 600 $ENVF
trap - ERR
systemctl start portal24; sleep 4
systemctl is-active portal24
curl -s -o /dev/null -w "login page %{http_code}\n" https://portal.24consultant.ca/login
rm -f /tmp/cmp_sqlite.json /tmp/cmp_mysql.json /tmp/cmp_*.err

echo "== 7. nightly backup of the portal databases (03:40, keeps 14 days)"
cat > /etc/cron.d/portal-mysqldump <<'EOC'
40 3 * * * root for d in $(mariadb -N -e "SHOW DATABASES LIKE 'portal\_\%'"); do mysqldump --single-transaction --routines $d | gzip > /var/backups/24portal/$d-$(date +\%Y\%m\%d).sql.gz; done; find /var/backups/24portal -name 'portal_*.sql.gz' -mtime +14 -delete
EOC
chmod 644 /etc/cron.d/portal-mysqldump
echo "SWITCHED: portal runs on MariaDB. SQLite backup: $BK/sqlite-$TS.tgz"
