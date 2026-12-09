"""Open portal pages as the super admin inside the server (no network, no changes besides what opening a page does) and print
each page's status, so a deploy can be checked without signing in. Usage, as root:
  set -a; . /etc/24portal.env; set +a; PORTAL_CHSYNC=0 PORTAL_ALERTS=0 /opt/24portal/venv/bin/python deploy/smoke.py /channels /channels/ship ..."""
import os, sys, re
os.environ.setdefault('PORTAL_DATA', '/var/lib/24portal')    # same folder as the service (secret key, uploads)
os.environ.setdefault('PORTAL_CHSYNC', '0'); os.environ.setdefault('PORTAL_ALERTS', '0')
sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
import app as A
m = A._raw(A.MASTER)
u = m.execute("SELECT id FROM users WHERE role='super' ORDER BY id").fetchone()
cids = [r['id'] for r in m.execute('SELECT id FROM companies ORDER BY id').fetchall()]
c = A.app.test_client()
for cid in cids:
    with c.session_transaction() as s:
        s['uid'] = u['id']; s['cid'] = cid; s['mfa_ok'] = True
    for p in sys.argv[1:] or ['/']:
        r = c.get(p)
        body = r.get_data(as_text=True)
        print('company %s %-28s %s %s%s' % (cid, p, r.status_code, r.headers.get('Location') or '', ' TRACEBACK' if 'Traceback' in body else ''))
    if os.environ.get('SMOKE_AMZ'):          # which Amazon key slots are saved (names only, never values)
        with A.app.test_request_context('/'):
            A.g.cid = cid
            k = A.amz_get()
            print('company %s amazon slots: %s; sp: %s; sp_sandbox: %s' % (cid, sorted(k), sorted((k.get('sp') or {})), sorted((k.get('sp_sandbox') or {}))))
