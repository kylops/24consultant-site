"""Sign-in security for the portal: two-step sign-in for everyone, password rules and yearly password change.

- Two steps: a passkey counts as both (the device plus a fingerprint, face or PIN). Every other sign-in needs a second step:
  password, Google or Apple  ->  a one-time code sent to the person's e-mail;
  a code (SMS / e-mail)      ->  the person's password (someone without one sets a strong one now).
- Passwords: at least 12 characters, with a letter, a digit and a special character.
- A password is good for 365 days; then it must be changed before anything else. Weak older passwords too.
Sessions that started before this was switched on are asked for the second step on their next page."""
import re, time, secrets
from datetime import datetime, timedelta

MAX_AGE_DAYS = 365
OPEN_EPS = {'static', 'logout', 'mfa_verify', 'pw_renew', 'set_lang', 'web_form', 'web_jobs', 'avatar_file', 'health', 'manifest', 'login', 'setup_link'}


def pw_problem(p, _=lambda s: s):
    """None when the password follows the rules, else what is missing"""
    p = p or ''
    if len(p) < 12: return _('密码至少 12 位。')
    if not re.search(r'[A-Za-z]', p) or not re.search(r'\d', p): return _('密码要同时有字母和数字。')
    if not re.search(r'[^A-Za-z0-9]', p): return _('密码要至少有一个特殊字符，例如 ! @ # $ % & * ?')
    return None


def register(A):
    app, mq1, mex = A.app, A.mq1, A.mex
    from flask import request, session, redirect, render_template, flash, g
    _ = A._

    import sqlite3
    c = sqlite3.connect(A.MASTER)
    for col, typ in (('pw_changed_at', 'TEXT'), ('pw_weak', 'INTEGER DEFAULT 0')):
        try: c.execute('ALTER TABLE users ADD COLUMN %s %s' % (col, typ))
        except sqlite3.OperationalError: pass                          # already there
    # passwords set before this rule start their 365 days today
    c.execute('UPDATE users SET pw_changed_at=? WHERE pw_hash IS NOT NULL AND pw_changed_at IS NULL', (datetime.now().isoformat(timespec='seconds'),))
    c.commit(); c.close()

    orig_login = A.do_login
    def do_login(u, how=''):
        ep = request.endpoint or ''
        keep = session.get('mfa_ok') and ep.startswith('imp')          # an admin switching view keeps their own verified session
        typed = request.form.get('password') if ep == 'login' else None
        orig_login(u, how)
        if ep in ('pk_login_verify', 'setup_link') or keep:
            session['mfa_ok'] = True                                    # passkey = two factors; set-up link = e-mail + new password
            return
        first = 'code' if ep in ('sms_firebase', 'login_phone') else ('password' if ep == 'login' else 'provider')
        session['mfa'] = dict(uid=u['id'], first=first, exp=time.time() + 900, tries=0, sent=0)
        session['mfa_ok'] = False
        if typed is not None and pw_problem(typed):
            mex('UPDATE users SET pw_weak=1 WHERE id=?', u['id'])
    A.do_login = do_login                                               # every sign-in path in the app calls do_login by name
    A.PARTNER_EPS |= {'mfa_verify', 'pw_renew'}                         # partners go through the same two steps

    def pw_due(u):
        if not u or not u['pw_hash']: return False
        if u['pw_weak']: return True
        try: return datetime.fromisoformat(u['pw_changed_at']) < datetime.now() - timedelta(days=MAX_AGE_DAYS)
        except (TypeError, ValueError): return False

    @app.before_request
    def _mfa_guard():
        uid = session.get('uid')
        if not uid or request.endpoint in OPEN_EPS: return
        if not session.get('mfa_ok'):
            if not session.get('mfa'):                                  # signed in before two-step sign-in existed
                session['mfa'] = dict(uid=uid, first='session', exp=time.time() + 900, tries=0, sent=0)
            return redirect('/login/verify?next=' + (request.full_path if request.method == 'GET' else '/'))
        u = mq1('SELECT * FROM users WHERE id=?', uid)
        if pw_due(u) and not session.get('imp_from'):
            return redirect('/password/renew')

    def send_code(u, m):
        code = '%06d' % secrets.randbelow(10 ** 6)
        m.update(h=A.generate_password_hash(code), cexp=time.time() + 600, sent=time.time())
        to = u['notify_email'] or (u['username'] if '@' in (u['username'] or '') else None)
        if to:
            lg = A.NT.user_lang(u)
            try: A.NT.send_code_email(to, A._in(lg, '24 Portal 登录验证码'), code, 10, A._in(lg, '这是你登录 24 Portal 的第二步验证码，请勿告诉任何人。'), lg)
            except Exception as e_: app.logger.warning('2-step code mail failed: %s', e_)
        return to

    @app.route('/login/verify', methods=['GET', 'POST'])
    def mfa_verify():
        m = session.get('mfa'); uid = session.get('uid')
        if session.get('mfa_ok'): return redirect(A.safe_next(request.args.get('next')))
        if not uid or not m or m.get('uid') != uid: session.clear(); return redirect('/login')
        u = mq1('SELECT * FROM users WHERE id=?', uid)
        if not u or m['exp'] < time.time() or m['tries'] >= 6:
            session.clear(); flash(_('验证超时或次数太多，请重新登录。')); return redirect('/login')
        ask = 'password' if m['first'] == 'code' else 'code'
        if ask == 'password' and not u['pw_hash']: ask = 'newpw'
        to = None
        if request.method == 'POST':
            f = request.form
            if f.get('act') == 'resend' and ask == 'code':
                if time.time() - m.get('sent', 0) > 45: to = send_code(u, m)
                else: flash(_('请稍等一会儿再重新发送。'))
            else:
                ok = False
                if ask == 'code':
                    ok = bool(m.get('h')) and m.get('cexp', 0) > time.time() and A.check_password_hash(m['h'], f.get('code', '').strip())
                elif ask == 'password':
                    ok = A.check_password_hash(u['pw_hash'], f.get('password', ''))
                    if ok and pw_problem(f.get('password', '')): mex('UPDATE users SET pw_weak=1 WHERE id=?', uid)
                else:
                    p1, p2 = f.get('new', ''), f.get('new2', '')
                    err = pw_problem(p1, _) or (None if p1 == p2 else _('两次输入的密码不一样。'))
                    if err: flash(err)
                    else:
                        mex('UPDATE users SET pw_hash=?, pw_changed_at=?, pw_weak=0 WHERE id=?', A.generate_password_hash(p1), datetime.now().isoformat(timespec='seconds'), uid); ok = True
                if ok:
                    session['mfa_ok'] = True; session.pop('mfa', None)
                    return redirect(A.safe_next(request.args.get('next')))
                if ask != 'newpw': m['tries'] += 1; flash(_('验证码不正确。') if ask == 'code' else _('密码不正确。'))
            session['mfa'] = m
        elif ask == 'code' and not m.get('h'):
            to = send_code(u, m); session['mfa'] = m
        if not to and ask == 'code':
            to = u['notify_email'] or u['username']
        masked = (to[0] + '•••' + to[to.index('@'):]) if to and '@' in to else ''
        return render_template('mfa.html', ask=ask, masked=masked, has_pk=bool(A.mq('SELECT 1 FROM passkeys WHERE user_id=?', uid)))

    @app.route('/password/renew', methods=['GET', 'POST'])
    def pw_renew():
        uid = session.get('uid')
        if not uid or not session.get('mfa_ok'): return redirect('/login')
        u = mq1('SELECT * FROM users WHERE id=?', uid)
        if request.method == 'POST':
            p1, p2 = request.form.get('new', ''), request.form.get('new2', '')
            err = pw_problem(p1, _) or (None if p1 == p2 else _('两次输入的密码不一样。'))
            if not err and A.check_password_hash(u['pw_hash'] or '', p1): err = _('新密码不能和旧密码一样。')
            if err: flash(err)
            else:
                mex('UPDATE users SET pw_hash=?, pw_changed_at=?, pw_weak=0 WHERE id=?', A.generate_password_hash(p1), datetime.now().isoformat(timespec='seconds'), uid)
                flash(_('密码已更新。')); return redirect('/')
        return render_template('pw_renew.html', weak=bool(u['pw_weak']), days=MAX_AGE_DAYS)

    A.pw_problem = lambda p: pw_problem(p, _)
    app.jinja_env.globals['PW_RULE'] = lambda: _('至少 12 位，要有字母、数字和特殊字符（例如 ! @ # $ %）。')
