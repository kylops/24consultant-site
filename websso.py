"""Website admin (cms.24consultant.ca) through the portal sign-in.

- One account: people open the website admin from the portal ("官网后台"); the portal hands the website admin a one-time ticket,
  the website admin redeems it server-to-server and signs the person in. No second user name or password.
- Who may go: super admins always; other portal users only when a super admin ticks "网站后台" for them on the users page.
- A new role, content (内容管理员): only the website admin and their own account pages, no company data in the portal.
Tickets are random, single use and valid for 60 seconds; only a hash is stored.
"""
import hashlib, json, os, secrets, time

TTL = 60


def register(A):
    app = A.app
    from flask import request, session, redirect, abort, Response, render_template, flash
    CMS_URL = os.environ.get('CMS_URL', 'https://cms.24consultant.ca').rstrip('/')

    A.ROLES.insert(len(A.ROLES) - 2, ('content', A.N_('内容管理员')))
    A.ROLE_DESC['content'] = A.N_('只管官网内容：只能进网站后台，看不到公司数据')
    A.ROLE_PERMS['content'] = {k: 0 for k in A.ROLE_PERMS['operator']}
    A.STAFF_ROLES = tuple(A.STAFF_ROLES) + ('content',)

    m = A._raw(A.MASTER)
    try:
        cols = {r['name'] for r in m.execute('PRAGMA table_info(users)').fetchall()}
        if 'web' not in cols: m.execute('ALTER TABLE users ADD COLUMN web INTEGER DEFAULT 0')
        m.execute('CREATE TABLE IF NOT EXISTS sso_tickets(h TEXT PRIMARY KEY, user_id INTEGER, exp REAL, used INTEGER DEFAULT 0)')
        m.commit()
    finally:
        m.close()

    def can_web(u):
        return bool(u) and (u['role'] in ('super', 'content') or bool(u['web'] if 'web' in u.keys() else 0))
    A.can_web = can_web

    @app.context_processor
    def _web_ctx():
        try: u = A.me() if session.get('uid') else None
        except Exception: u = None
        return dict(can_web=can_web(u), CMS_URL=CMS_URL)

    @app.route('/website')
    def website():
        """open the website admin, already signed in"""
        u = A.me()
        if not can_web(u): abort(403)
        tok = secrets.token_urlsafe(32)
        A.mex('INSERT INTO sso_tickets(h,user_id,exp,used) VALUES(?,?,?,0)', hashlib.sha256(tok.encode()).hexdigest(), u['id'], time.time() + TTL)
        A.mex('DELETE FROM sso_tickets WHERE exp < ?', time.time() - 3600)
        return redirect(CMS_URL + '/sso?t=' + tok)

    @app.route('/website/home')
    def content_home():
        return render_template('content_home.html')

    def _redeem():
        """the website admin's server asks who a ticket belongs to (no session, no CSRF: the ticket itself is the check)"""
        if request.path != '/_bridge/sso' or request.method != 'POST': return None
        tok = request.form.get('t', '')
        h = hashlib.sha256(tok.encode()).hexdigest()
        r = A.mq1('SELECT * FROM sso_tickets WHERE h=?', h)
        if not r or r['used'] or r['exp'] < time.time(): return Response(json.dumps({'ok': False}), 403, mimetype='application/json')
        A.mex('UPDATE sso_tickets SET used=1 WHERE h=?', h)
        u = A.mq1('SELECT * FROM users WHERE id=?', r['user_id'])
        if not can_web(u): return Response(json.dumps({'ok': False}), 403, mimetype='application/json')
        return Response(json.dumps({'ok': True, 'email': u['username'], 'name': u['display_name'] or u['username'],
                                    'role': 'content' if u['role'] == 'content' else 'admin', 'lang': u['lang'] or 'zh'}), 200, mimetype='application/json')
    app.before_request_funcs.setdefault(None, []).insert(0, _redeem)

    PAGES = {'website', 'content_home', 'mfa_verify', 'pw_renew', 'set_lang', 'static'}

    @app.before_request
    def _content_guard():
        """the content role only reaches the website admin and its own account pages"""
        if not session.get('uid'): return
        u = A.me()
        if not u or u['role'] != 'content': return
        ep = request.endpoint
        if ep in PAGES or ep in A.PERSONAL_EPS: return
        if request.method == 'POST': abort(403)
        return redirect('/website/home')

    _users = app.view_functions['users']
    def users():
        """super admins tick who may open the website admin"""
        if request.method == 'POST' and request.form.get('act') == 'web':
            if not A.is_super(): abort(403)
            uid = A.inum(request.form.get('uid')); t = A.mq1('SELECT * FROM users WHERE id=?', uid) or abort(404)
            on = 1 if request.form.get('web') else 0
            A.mex('UPDATE users SET web=? WHERE id=?', on, uid)
            flash(A._('已更新 {who} 的网站后台权限。').format(who=t['display_name'] or t['username']))
            return redirect('/users')
        return _users()
    app.view_functions['users'] = users
