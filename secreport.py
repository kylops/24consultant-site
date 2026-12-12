"""Security reviews for the Amazon data protection programme.

- Every 14 days: a review of the portal logs (who viewed buyer details, changes, new devices) plus the server's own logs
  (blocked IPs, SSH sign-ins, malware scan). The super admin gets it by e-mail and as a to-do; marking it reviewed records who and when.
- Every month: a vulnerability scan (libraries with known vulnerabilities, pending security updates, open ports, malware).
  Each finding becomes a to-do with a due date by severity (critical 7 days, high 30 days) until it is fixed.
Server facts are collected by deploy/security_cron.sh (as root) into SEC_DIR; this module adds the portal side and files the report.
Reports are kept for 3 years."""
import json, os
from datetime import datetime, timedelta, date

SCHEMA = '''CREATE TABLE IF NOT EXISTS security_reports(id INTEGER PRIMARY KEY, kind TEXT, created_at TEXT, period_from TEXT, period_to TEXT,
  body TEXT, findings TEXT, reviewed_by INTEGER, reviewed_at TEXT, note TEXT);'''
DUE = {'critical': 7, 'high': 30, 'medium': 90}


def register(A):
    app = A.app
    from flask import request, session, render_template, abort, redirect, flash
    c = A.dbx.connect(A.MASTER); c.executescript(SCHEMA); c.commit(); c.close()
    app.jinja_env.filters.setdefault('fromjson', lambda v: json.loads(v) if v else [])
    sec_dir = os.environ.get('PORTAL_SEC_DIR') or os.path.join(A.DATA, 'security')

    def admin_only():
        u = A.me()
        if not u or u['role'] not in ('super', 'admin'): abort(403)
        return u

    @app.route('/security')
    def security_list():
        admin_only()
        rows = A.mq('SELECT * FROM security_reports ORDER BY id DESC LIMIT 200')
        users = {r['id']: r for r in A.mq('SELECT id, username, display_name FROM users')}
        return render_template('security.html', rows=rows, users=users, rep=None)

    @app.route('/security/<int:rid>', methods=['GET', 'POST'])
    def security_view(rid):
        u = admin_only()
        r = A.mq1('SELECT * FROM security_reports WHERE id=?', rid)
        if not r: abort(404)
        if request.method == 'POST' and request.form.get('act') == 'reviewed' and not r['reviewed_at']:
            A.mex('UPDATE security_reports SET reviewed_by=?, reviewed_at=?, note=? WHERE id=?', u['id'], datetime.now().isoformat(timespec='seconds'),
                  (request.form.get('note') or '')[:2000], rid)
            A.mex("UPDATE todos SET done_at=?, done_by=? WHERE kind='sec_review' AND ref=? AND done_at IS NULL", datetime.now().isoformat(timespec='seconds'), u['id'], str(rid))
            flash(A._('已记录：这份报告已检查。')); return redirect('/security/%d' % rid)
        users = {x['id']: x for x in A.mq('SELECT id, username, display_name FROM users')}
        try: fs = json.loads(r['findings'] or '[]')
        except ValueError: fs = []
        return render_template('security.html', rep=r, fs=fs, users=users, rows=None)

    def server_part(name):
        p = os.path.join(sec_dir, name)
        try: return open(p, encoding='utf-8', errors='replace').read()[:20000]
        except OSError: return '(server data not available: %s)' % name

    def portal_review(a, b):
        A_, B_ = a.isoformat(), (b + timedelta(days=1)).isoformat()
        m = A._raw(A.MASTER)
        users = {r['id']: (r['display_name'] or r['username']) for r in m.execute('SELECT id, username, display_name FROM users').fetchall()}
        out = []
        views = m.execute("SELECT user_id, COUNT(*) n, summary FROM activity_log WHERE method='VIEW' AND at>=? AND at<? GROUP BY user_id", (A_, B_)).fetchall()
        out.append('Buyer details viewed (pages showing name/address/phone):')
        out += ['  - %s: %d page views' % (users.get(r['user_id'], r['user_id']), r['n']) for r in views] or ['  - none']
        ch = m.execute("SELECT user_id, COUNT(*) n FROM activity_log WHERE method<>'VIEW' AND at>=? AND at<? GROUP BY user_id", (A_, B_)).fetchall()
        out.append('Changes made in the portal:')
        out += ['  - %s: %d' % (users.get(r['user_id'], r['user_id']), r['n']) for r in ch] or ['  - none']
        err = m.execute("SELECT COUNT(*) n FROM activity_log WHERE status>=400 AND at>=? AND at<?", (A_, B_)).fetchone()['n']
        out.append('Refused or failed actions (status 400+): %d' % err)
        dv = m.execute('SELECT user_id, ip, ua, first_seen FROM devices WHERE first_seen>=? AND first_seen<? ORDER BY first_seen', (A_, B_)).fetchall()
        out.append('New devices that signed in:')
        out += ['  - %s · %s · %s · %s' % (users.get(r['user_id'], r['user_id']), r['first_seen'][:16].replace('T', ' '), r['ip'], (r['ua'] or '')[:60]) for r in dv] or ['  - none']
        acc = m.execute("SELECT username, role, dp_ack FROM users ORDER BY role").fetchall()
        out.append('Accounts (review that each still needs access):')
        out += ['  - %s · %s · data rules: %s' % (r['username'], r['role'], r['dp_ack'] or 'not accepted') for r in acc]
        m.close()
        return '\n'.join(out)

    def notify(rid, title, body):
        supers = A.mq("SELECT * FROM users WHERE role='super'") or A.mq("SELECT * FROM users WHERE role='admin'")
        for u in supers:
            try: A.NT.send_email(u['username'], title, body[:6000], link=A.BASE_URL + '/security/%d' % rid, button='Open report', lang='en')
            except Exception as e: app.logger.warning('security mail: %s', e)
        return supers

    def run(kind):
        """kind: 'review' (14 days) or 'scan' (monthly); called by deploy/security_cron.sh"""
        today = date.today()
        m = A._raw(A.MASTER)
        if kind == 'review':
            last = m.execute("SELECT MAX(period_to) d FROM security_reports WHERE kind='review'").fetchone()['d']
            if last and date.fromisoformat(last) > today - timedelta(days=13) and os.environ.get('SEC_FORCE') != '1': return None
            a, b = today - timedelta(days=14), today - timedelta(days=1)
            body = 'Security review %s to %s\n\n== Portal ==\n%s\n\n== Server ==\n%s' % (a, b, portal_review(a, b), server_part('review.txt'))
            findings = []
        else:
            a = b = today
            raw = server_part('scan.txt')
            try: findings = json.loads(server_part('scan.json'))
            except ValueError: findings = []
            body = 'Monthly vulnerability scan %s\n\n%s' % (today, raw)
        cur = m.execute('INSERT INTO security_reports(kind,created_at,period_from,period_to,body,findings) VALUES(?,?,?,?,?,?)',
                        (kind, datetime.now().isoformat(timespec='seconds'), a.isoformat(), b.isoformat(), body, json.dumps(findings)))
        m.commit(); rid = cur.lastrowid
        supers = notify(rid, ('24 Portal security review %s' if kind == 'review' else '24 Portal vulnerability scan %s') % today, body)
        cid = (m.execute('SELECT id FROM companies ORDER BY id LIMIT 1').fetchone() or {'id': 1})['id']
        for u in supers:
            A.todo_add(m, cid, 'sec_review', rid, ('检查安全报告 · Review security report %s' if kind == 'review' else '检查漏洞扫描 · Review vulnerability scan %s') % today,
                       '/security/%d' % rid, user_id=u['id'], auto=0, due=(today + timedelta(days=3)).isoformat())
            for f in findings:
                d = DUE.get(f.get('severity'), 30)
                A.todo_add(m, cid, 'sec_finding', '%s:%s' % (f.get('severity'), f.get('id')), '修复安全问题 · Fix (%s): %s' % (f.get('severity'), f.get('title', '')[:150]),
                           '/security/%d' % rid, user_id=u['id'], auto=0, due=(today + timedelta(days=d)).isoformat(), body=f.get('detail', '')[:500])
        m.close()
        return rid
    def run_ctx(kind):
        with app.test_request_context('/security'): return run(kind)
    A.security_run = run_ctx
