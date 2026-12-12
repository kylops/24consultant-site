"""Activity log: every change anyone makes (each POST by a signed-in user) is written down with who, when, where and what.
Secrets never reach the log: passwords, codes, keys and tokens are masked, uploaded files are logged by name only."""
import json
from datetime import datetime, timedelta

SCHEMA = '''CREATE TABLE IF NOT EXISTS activity_log(id INTEGER PRIMARY KEY, company_id INTEGER, user_id INTEGER, imp_by INTEGER, at TEXT, method TEXT,
  path TEXT, endpoint TEXT, status INTEGER, summary TEXT, ip TEXT);
CREATE INDEX IF NOT EXISTS ix_act_co ON activity_log(company_id, at);'''
SECRET = ('pass', 'pw', 'secret', 'token', 'key', 'code', 'otp', 'refresh', 'client_id', 'cred', 'card', 'account_no')
SKIP_EPS = {'static', 'login', 'login_phone', 'sms_start', 'sms_firebase', 'pk_login_options', 'pk_login_verify', 'pk_reg_options', 'pk_reg_verify',
            'setup_link', 'apple_cb', 'set_lang', 'web_form', 'web_jobs', 'pk_later'}
# what each page is called in the log, so the list reads like sentences
AREA = [('/channels', '渠道'), ('/payments', '付款与报销'), ('/plan', '备货计划'), ('/activity', '操作日志'), ('/orders', '进货批次'), ('/cost', '费用 / 收据'), ('/products', '产品'), ('/shipping-profiles', '发货资料'),
        ('/partners', '伙伴'), ('/warehouses', '仓库'), ('/inventory', '库存'), ('/out', '出货'), ('/users', '用户与权限'), ('/amazon', '亚马逊'),
        ('/tools/amazon-calc', '亚马逊计算器'), ('/company', '公司'), ('/companies', '公司'), ('/todos', '待办'), ('/me', '我的账户'), ('/file', '附件'),
        ('/view-as', '以他人身份查看'), ('/login-settings', '登录设置'), ('/pricing', '定价'), ('/analysis', '分析'), ('/receipts', '收据与费用')]


def area_of(path):
    for pre, n in AREA:
        if path.startswith(pre): return n
    return path


def register(A):
    app = A.app
    from flask import request, session, g, render_template, abort
    import sqlite3
    c = A.dbx.connect(A.MASTER); c.executescript(SCHEMA); c.commit(); c.close()

    def summarize():
        out = {}
        for k in request.form:
            if k == '_csrf': continue
            v = request.form.getlist(k)
            if any(s in k.lower() for s in SECRET): out[k] = '•••'; continue
            v = [x if len(x) <= 80 else x[:80] + '…' for x in v]
            out[k] = v[0] if len(v) == 1 else v
        for k in request.files:
            names = [f.filename for f in request.files.getlist(k) if f and f.filename]
            if names: out[k] = ['📎 ' + n for n in names]
        out.update(getattr(g, '_audit_extra', None) or {})
        return json.dumps(out, ensure_ascii=False)[:2000]

    # sensitive changes: keep the old value next to the new one (prices), and what exactly was deleted
    PRICE = ('msrp', 'price', 'cost', 'ship', 'fee_pct', 'wholesale', 'wholesale_ship', 'amazon_price', 'coupon')
    TARGET = {'product_edit': ('products', 'pid', 'sku'), 'order_delete': ('orders', 'oid', 'code'), 'partner_view': ('partners', 'xid', 'name')}

    @app.before_request
    def _snap():
        try:
            if request.method != 'POST' or not session.get('uid'): return
            ep, va = request.endpoint, request.view_args or {}
            extra = {}
            if ep in TARGET and va.get(TARGET[ep][1]):
                tb, key, lab = TARGET[ep]
                row = A.q1('SELECT * FROM %s WHERE id=?' % tb, va[key])
                if row:
                    if ep == 'order_delete' or request.form.get('act') == 'delete': extra['_deleted'] = row[lab]
                    if ep == 'product_edit':
                        ch = {k: [row[k], request.form.get(k)] for k in PRICE if k in request.form and k in row.keys()
                              and str(row[k] if row[k] is not None else '') != (request.form.get(k) or '').strip()
                              and A.num(request.form.get(k)) != row[k]}
                        if ch: extra['_price_change'] = {k: '%s → %s' % (a if a is not None else '—', b or '—') for k, (a, b) in ch.items()}
            if request.form.get('act') == 'delete' and ep == 'warehouses' and A.inum(request.form.get('id')):
                w = A.q1('SELECT code, name FROM warehouses WHERE id=?', A.inum(request.form.get('id')))
                if w: extra['_deleted'] = w['name'] or w['code']
            if extra: g._audit_extra = extra
        except Exception:
            pass

    @app.after_request
    def _log(resp):
        try:
            seen = getattr(g, '_pii_view', None)
            if seen and session.get('uid'):          # buyer name / address / phone shown: who saw which orders, and never cached by the browser
                resp.headers['Cache-Control'] = 'no-store, private'; resp.headers['Pragma'] = 'no-cache'
                A.mex('INSERT INTO activity_log(company_id,user_id,imp_by,at,method,path,endpoint,status,summary,ip) VALUES(?,?,?,?,?,?,?,?,?,?)',
                      session.get('cid'), session.get('uid'), session.get('imp_from'), datetime.now().isoformat(timespec='seconds'), 'VIEW',
                      request.full_path.rstrip('?')[:300], request.endpoint, resp.status_code,
                      json.dumps({'_pii_view': sorted(set(seen))[:200]}, ensure_ascii=False)[:2000],
                      request.headers.get('X-Forwarded-For', request.remote_addr or '')[:60])
        except Exception:
            pass
        try:
            if request.method != 'POST' or request.endpoint in SKIP_EPS or not session.get('uid'): return resp
            A.mex('INSERT INTO activity_log(company_id,user_id,imp_by,at,method,path,endpoint,status,summary,ip) VALUES(?,?,?,?,?,?,?,?,?,?)',
                  session.get('cid'), session.get('uid'), session.get('imp_from'), datetime.now().isoformat(timespec='seconds'), request.method,
                  request.path, request.endpoint, resp.status_code, summarize(), request.headers.get('X-Forwarded-For', request.remote_addr or '')[:60])
        except Exception:
            pass                                    # the log must never break the action itself
        return resp

    @app.route('/activity')
    def activity():
        u = A.me()
        if not u or u['role'] not in ('super', 'admin', 'executive'): abort(403)
        a = request.args
        sql = 'SELECT * FROM activity_log WHERE company_id=?'; args = [session.get('cid')]
        if a.get('user'): sql += ' AND user_id=?'; args.append(A.inum(a['user']))
        if a.get('from'): sql += ' AND at>=?'; args.append(a['from'])
        if a.get('to'): sql += ' AND at<=?'; args.append(a['to'] + 'T99')
        if a.get('area'):
            pre = [p for p, n in AREA if n == a['area']]
            if pre: sql += ' AND (' + ' OR '.join('path LIKE ?' for _ in pre) + ')'; args += [p + '%' for p in pre]
        if a.get('kind') == 'pii': sql += " AND method='VIEW'"
        elif a.get('kind') == 'change': sql += " AND method<>'VIEW'"
        sql += ' ORDER BY id DESC LIMIT 500'
        rows = A.mq(sql, *args)
        users = {r['id']: r for r in A.mq('SELECT id, username, display_name FROM users')}
        items = []
        for r in rows:
            try: d = json.loads(r['summary'] or '{}')
            except Exception: d = {}
            items.append(dict(r=r, who=users.get(r['user_id']), imp=users.get(r['imp_by']), area=A._(area_of(r['path'])), d=d))
        mem = [users[m['user_id']] for m in A.mq('SELECT user_id FROM memberships WHERE company_id=?', session.get('cid')) if m['user_id'] in users]
        return render_template('activity.html', items=items, a=a, mem=mem, areas=list(dict.fromkeys(n for _p, n in AREA)))

    app.jinja_env.globals['activity_area'] = area_of
