#!/bin/bash
# Run a one-line Python command inside the portal (as the portal user, with its settings). usage: sudo bash portal_py.sh "print(app.rekey_all())"
set -a; . /etc/24portal.env; set +a
export PORTAL_DATA=/var/lib/24portal PORTAL_CHSYNC=0 PORTAL_DIGEST=0 PORTAL_ALERTS=0
cd /opt/24portal/app && sudo -E -u www-data /opt/24portal/venv/bin/python -c "import app; $1" 2>&1 | tail -3
