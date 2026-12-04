import os, json, sqlite3, secrets, uuid, csv, io, urllib.request, time
from datetime import date, datetime
from functools import wraps
from flask import (Flask, g, request, redirect, url_for, session, render_template, abort,
                   send_from_directory, flash, Response)
from werkzeug.security import generate_password_hash, check_password_hash
from werkzeug.utils import secure_filename

DATA = os.environ.get('PORTAL_DATA', os.path.join(os.path.dirname(__file__), 'data'))
UPLOADS = os.path.join(DATA, 'uploads')
os.makedirs(UPLOADS, exist_ok=True)
DB = os.path.join(DATA, 'portal.db')
BASE = 'CAD'
CURRENCIES = ['CNY', 'USD', 'CAD', 'EUR']
ALLOWED = {'pdf', 'png', 'jpg', 'jpeg', 'webp', 'heic', 'gif', 'xlsx', 'xls', 'csv', 'docx'}

# ---- Template definition (one per customer/product type; more can be added) ----
TEMPLATES = {
    'snow-melt-mat': {
        'name': '融雪垫进口',
        'steps': [
            ('order', '订货', '货款、定金、尾款'),
            ('production', '生产', '工厂生产与验货'),
            ('loading', '装柜 / 发货', '货代、柜号、提单、装柜日期'),
            ('ocean', '海运', '海上天数与运费'),
            ('customs', '到港清关', '关税、清关费、港口费'),
            ('inland', '内陆转运', '港口到仓库的运输'),
            ('warehouse', '仓库', '到仓日期、仓储天数与仓储费'),
        ],
    },
}

app = Flask(__name__)
kf = os.path.join(DATA, 'secret.key')
if not os.path.exists(kf):
    open(kf, 'w').write(secrets.token_hex(32)); os.chmod(kf, 0o600)
app.secret_key = open(kf).read().strip()
app.config.update(MAX_CONTENT_LENGTH=20 * 1024 * 1024, SESSION_COOKIE_HTTPONLY=True,
                  SESSION_COOKIE_SAMESITE='Lax', SESSION_COOKIE_SECURE=os.environ.get('PORTAL_INSECURE') != '1',
                  PERMANENT_SESSION_LIFETIME=60 * 60 * 24 * 14)

SCHEMA = '''
CREATE TABLE IF NOT EXISTS users(id INTEGER PRIMARY KEY, username TEXT UNIQUE, pw_hash TEXT, role TEXT DEFAULT 'admin', setup_token TEXT, setup_expires REAL, last_login TEXT);
CREATE TABLE IF NOT EXISTS fx(currency TEXT PRIMARY KEY, rate REAL, fetched_at REAL, rate_date TEXT);
CREATE TABLE IF NOT EXISTS orders(id INTEGER PRIMARY KEY, code TEXT, template TEXT, supplier TEXT, product TEXT, sku TEXT,
  qty INTEGER, unit_price REAL, price_currency TEXT, order_date TEXT, fx_mode TEXT DEFAULT 'live', custom_rates TEXT DEFAULT '{}',
  notes TEXT, created_at TEXT);
CREATE TABLE IF NOT EXISTS steps(id INTEGER PRIMARY KEY, order_id INTEGER, key TEXT, start_date TEXT, end_date TEXT, days INTEGER,
  vendor TEXT, ref TEXT, notes TEXT, done INTEGER DEFAULT 0, UNIQUE(order_id,key));
CREATE TABLE IF NOT EXISTS costs(id INTEGER PRIMARY KEY, order_id INTEGER, step_key TEXT, label TEXT, vendor TEXT, amount REAL,
  currency TEXT, date TEXT, receipt TEXT, receipt_orig TEXT);
CREATE TABLE IF NOT EXISTS outbound(id INTEGER PRIMARY KEY, order_id INTEGER, channel TEXT, qty INTEGER, date TEXT, destination TEXT,
  customer TEXT, tracking TEXT, price REAL, currency TEXT, status TEXT, notes TEXT);
CREATE TABLE IF NOT EXISTS products(id INTEGER PRIMARY KEY, sku TEXT UNIQUE, brand TEXT, category TEXT, name TEXT, variant TEXT,
  status TEXT DEFAULT 'active', msrp REAL, price REAL, cost REAL, ship REAL, fee_pct REAL DEFAULT 0.15, wholesale REAL, wholesale_ship REAL,
  amazon_price REAL, coupon REAL, asin TEXT, upc TEXT, moq INTEGER, stock INTEGER, channels TEXT, notes TEXT, updated_at TEXT);
CREATE TABLE IF NOT EXISTS moves(id INTEGER PRIMARY KEY, product_id INTEGER, date TEXT, type TEXT, from_loc TEXT, to_loc TEXT, qty INTEGER,
  channel TEXT, ref TEXT, price REAL, notes TEXT, order_id INTEGER, created_at TEXT);
CREATE TABLE IF NOT EXISTS partners(id INTEGER PRIMARY KEY, name TEXT, type TEXT, contact TEXT, email TEXT, phone TEXT, country TEXT, terms TEXT, notes TEXT, created_at TEXT);
CREATE TABLE IF NOT EXISTS order_lines(id INTEGER PRIMARY KEY, order_id INTEGER, product_id INTEGER, qty INTEGER, unit_price REAL, notes TEXT);
CREATE TABLE IF NOT EXISTS analyses(id INTEGER PRIMARY KEY, title TEXT UNIQUE, brand TEXT, date TEXT, summary TEXT, link TEXT, params TEXT);
'''

def db():
    if 'db' not in g:
        g.db = sqlite3.connect(DB); g.db.row_factory = sqlite3.Row
        g.db.execute('PRAGMA foreign_keys=ON')
    return g.db

@app.teardown_appcontext
def close_db(_):
    d = g.pop('db', None)
    if d: d.close()

with app.app_context():
    c = sqlite3.connect(DB); c.executescript(SCHEMA)
    cols = {r[1] for r in c.execute('PRAGMA table_info(users)')}
    for col, typ in (('role', "TEXT DEFAULT 'admin'"), ('setup_token', 'TEXT'), ('setup_expires', 'REAL'), ('last_login', 'TEXT')):
        if col not in cols: c.execute(f'ALTER TABLE users ADD COLUMN {col} {typ}')
    pc = {r[1] for r in c.execute('PRAGMA table_info(products)')}
    if 'reorder_point' not in pc: c.execute('ALTER TABLE products ADD COLUMN reorder_point INTEGER')
    if 'supplier_id' not in pc: c.execute('ALTER TABLE products ADD COLUMN supplier_id INTEGER')
    oc = {r[1] for r in c.execute('PRAGMA table_info(orders)')}
    for col, typ in (('supplier_id', 'INTEGER'), ('forwarder_id', 'INTEGER'), ('alloc', "TEXT DEFAULT 'value'")):
        if col not in oc: c.execute(f'ALTER TABLE orders ADD COLUMN {col} {typ}')
    mc = {r[1] for r in c.execute('PRAGMA table_info(moves)')}
    if 'partner_id' not in mc: c.execute('ALTER TABLE moves ADD COLUMN partner_id INTEGER')
    c.commit(); c.close()

# ---- helpers ----
def q(sql, *a): return db().execute(sql, a).fetchall()
def q1(sql, *a): return db().execute(sql, a).fetchone()
def ex(sql, *a):
    cur = db().execute(sql, a); db().commit(); return cur

def num(v, default=None):
    try:
        v = (v or '').strip().replace(',', '')
        return float(v) if v != '' else default
    except ValueError:
        return default

def inum(v, default=None):
    n = num(v)
    return int(n) if n is not None else default

def days_between(a, b):
    try:
        return (datetime.strptime(b, '%Y-%m-%d') - datetime.strptime(a, '%Y-%m-%d')).days
    except (TypeError, ValueError):
        return None

def csrf_token():
    if '_csrf' not in session: session['_csrf'] = secrets.token_hex(16)
    return session['_csrf']
app.jinja_env.globals['csrf'] = csrf_token

@app.before_request
def guard():
    if request.method == 'POST' and request.endpoint != 'apple_cb':
        if not secrets.compare_digest(request.form.get('_csrf', ''), session.get('_csrf', 'x')):
            abort(400, 'CSRF')
    open_eps = {'login', 'setup_link', 'google_start', 'google_cb', 'apple_start', 'apple_cb', 'static'}
    if request.endpoint not in open_eps and not session.get('uid'):
        return redirect(url_for('login', next=request.path))

@app.after_request
def headers(r):
    r.headers['X-Frame-Options'] = 'DENY'; r.headers['X-Content-Type-Options'] = 'nosniff'
    r.headers['Referrer-Policy'] = 'same-origin'; r.headers['X-Robots-Tag'] = 'noindex, nofollow'
    r.headers['Cache-Control'] = 'no-store'
    return r

# ---- FX ----
FX_TTL = 6 * 3600
_fx_fail = {}
def live_rate(cur):
    if cur == BASE: return 1.0, date.today().isoformat(), False
    row = q1('SELECT * FROM fx WHERE currency=?', cur)
    if row and time.time() - row['fetched_at'] < FX_TTL: return row['rate'], row['rate_date'], False
    if time.time() - _fx_fail.get(cur, 0) < 60:
        return (row['rate'], row['rate_date'], True) if row else (None, None, True)
    try:
        j = None
        for url in (f'https://api.frankfurter.dev/v1/latest?base={cur}&symbols={BASE}',
                    f'https://api.frankfurter.app/latest?from={cur}&to={BASE}'):
            try:
                with urllib.request.urlopen(url, timeout=4) as r:
                    j = json.load(r)
                break
            except Exception:
                continue
        if j is None: raise RuntimeError('fx unavailable')
        rate = float(j['rates'][BASE]); rd = j.get('date', date.today().isoformat())
        ex('INSERT OR REPLACE INTO fx VALUES(?,?,?,?)', cur, rate, time.time(), rd)
        return rate, rd, False
    except Exception:
        _fx_fail[cur] = time.time()
        if row: return row['rate'], row['rate_date'], True   # stale fallback
        return None, None, True

def order_rate(order, cur):
    if cur == BASE: return 1.0
    if order['fx_mode'] == 'custom':
        cr = json.loads(order['custom_rates'] or '{}')
        if cr.get(cur): return float(cr[cur])
    return live_rate(cur)[0]

def to_base(order, amount, cur):
    r = order_rate(order, cur)
    return None if r is None or amount is None else amount * r

# ---- order computation ----
def compute(order):
    tpl = TEMPLATES[order['template']]
    steps = {s['key']: s for s in q('SELECT * FROM steps WHERE order_id=?', order['id'])}
    costs = q('SELECT * FROM costs WHERE order_id=? ORDER BY date, id', order['id'])
    outs = q('SELECT * FROM outbound WHERE order_id=? ORDER BY date DESC, id DESC', order['id'])
    rows, total, missing = [], 0.0, False
    cur_step = None
    for key, name, hint in tpl['steps']:
        s = steps.get(key)
        sc = []
        sub = 0.0
        for c in costs:
            if c['step_key'] != key: continue
            v = to_base(order, c['amount'], c['currency'])
            if v is None: missing = True
            else: sub += v
            sc.append(dict(c, conv=v))
        total += sub
        days = None
        if s:
            days = s['days'] if s['days'] is not None else days_between(s['start_date'], s['end_date'])
        done = bool(s and s['done'])
        if not done and cur_step is None: cur_step = key
        rows.append(dict(key=key, name=name, hint=hint, s=s, costs=sc, sub=sub, days=days, done=done))
    sent = sum(o['qty'] or 0 for o in outs)
    wh = steps.get('warehouse')
    received = bool(wh and wh['done'])
    lines = [dict(l) for l in q('SELECT order_lines.*, products.sku, products.name, products.variant FROM order_lines '
                                'JOIN products ON products.id=order_lines.product_id WHERE order_id=? ORDER BY order_lines.id', order['id'])]
    qty = sum(l['qty'] or 0 for l in lines) if lines else (order['qty'] or 0)
    contract = sum((l['qty'] or 0) * (l['unit_price'] or 0) for l in lines) if lines else qty * (order['unit_price'] or 0)
    by_value = order['alloc'] != 'qty' and contract > 0
    for l in lines:
        share = ((l['qty'] or 0) * (l['unit_price'] or 0) / contract) if by_value else ((l['qty'] or 0) / qty if qty else 0)
        l['share'] = share; l['alloc_cost'] = total * share
        l['unit_landed'] = l['alloc_cost'] / l['qty'] if l['qty'] else None
        l['received'] = q1("SELECT COALESCE(SUM(qty),0) n FROM moves WHERE order_id=? AND product_id=? AND type='receive'", order['id'], l['product_id'])['n']
    grp = {'goods': ('order', 'production'), 'freight': ('loading', 'ocean', 'inland'), 'duty': ('customs',), 'storage': ('warehouse',)}
    brk = {g: sum(r['sub'] for r in rows if r['key'] in ks) for g, ks in grp.items()}
    lead_days = None
    if order['order_date'] and wh and wh['start_date']:
        lead_days = days_between(order['order_date'], wh['start_date'])
    return dict(order=order, rows=rows, total=total, unit=(total / qty if qty else None), missing=missing, lines=lines, qty=qty, brk=brk,
                cur_step=cur_step, outs=outs, sent=sent, stock=(qty - sent) if received else 0,
                received=received, contract=contract, lead_days=lead_days,
                transit_days=sum(r['days'] or 0 for r in rows if r['key'] in ('production', 'loading', 'ocean', 'customs', 'inland', 'warehouse')))

def get_order(oid):
    o = q1('SELECT * FROM orders WHERE id=?', oid)
    if not o: abort(404)
    return o

def status_label(c):
    if not c['cur_step']: return ('已完成', 'ok') if c['received'] else ('进行中', 'go')
    names = {k: n for k, n, _ in TEMPLATES[c['order']['template']]['steps']}
    return (names[c['cur_step']], 'go')

# ---- auth ----
BASE_URL = os.environ.get('PORTAL_BASE_URL', 'https://portal.24consultant.ca').rstrip('/')
GOOGLE = (os.environ.get('GOOGLE_CLIENT_ID'), os.environ.get('GOOGLE_CLIENT_SECRET'))
APPLE = dict(client_id=os.environ.get('APPLE_CLIENT_ID'), team=os.environ.get('APPLE_TEAM_ID'),
             key_id=os.environ.get('APPLE_KEY_ID'), key_path=os.environ.get('APPLE_PRIVATE_KEY_PATH'))
from itsdangerous import URLSafeTimedSerializer, BadData
import base64, urllib.parse
_ser = URLSafeTimedSerializer(app.secret_key, salt='oauth-state')

def providers():
    return dict(google=bool(GOOGLE[0] and GOOGLE[1]), apple=all(APPLE.values()))

def norm(e): return (e or '').strip().lower()

def new_setup_link(uid, hours=48):
    tok = secrets.token_urlsafe(32)
    ex('UPDATE users SET setup_token=?, setup_expires=? WHERE id=?', tok, time.time() + hours * 3600, uid)
    return f'{BASE_URL}/s/{tok}'

def create_user(email, role='admin'):
    email = norm(email)
    if '@' not in email: raise ValueError('bad email')
    u = q1('SELECT * FROM users WHERE username=?', email)
    if not u:
        ex('INSERT INTO users(username,role) VALUES(?,?)', email, role)
        u = q1('SELECT * FROM users WHERE username=?', email)
    return u

def do_login(u):
    session.clear(); session['uid'] = u['id']; session.permanent = True
    ex('UPDATE users SET last_login=? WHERE id=?', datetime.now().isoformat(timespec='seconds'), u['id'])

def safe_next(nx): return nx if nx and nx.startswith('/') and not nx.startswith('//') else '/'

_fails = {}
@app.route('/login', methods=['GET', 'POST'])
def login():
    ip = request.headers.get('X-Real-IP', request.remote_addr)
    if request.method == 'POST':
        n, t = _fails.get(ip, (0, 0))
        if n >= 8 and time.time() - t < 600:
            flash('尝试次数过多，请 10 分钟后再试。')
        else:
            u = q1('SELECT * FROM users WHERE username=?', norm(request.form.get('email')))
            if u and u['pw_hash'] and check_password_hash(u['pw_hash'], request.form.get('password', '')):
                _fails.pop(ip, None); do_login(u)
                return redirect(safe_next(request.args.get('next')))
            _fails[ip] = (n + 1, time.time()); flash('邮箱或密码不正确。')
    return render_template('auth.html', prov=providers())

@app.route('/s/<token>', methods=['GET', 'POST'])
def setup_link(token):
    u = q1('SELECT * FROM users WHERE setup_token=?', token)
    if not u or (u['setup_expires'] or 0) < time.time():
        return render_template('auth.html', prov=providers(), expired=True), 410
    if request.method == 'POST':
        p, p2 = request.form['password'], request.form['password2']
        if len(p) < 10 or p != p2:
            flash('密码至少 10 位，并且两次输入一致。')
        else:
            ex('UPDATE users SET pw_hash=?, setup_token=NULL, setup_expires=NULL WHERE id=?', generate_password_hash(p), u['id'])
            do_login(u); return redirect('/')
    return render_template('setpw.html', email=u['username'])

@app.route('/logout', methods=['POST'])
def logout():
    session.clear(); return redirect(url_for('login'))

@app.route('/password', methods=['GET', 'POST'])
def password():
    if request.method == 'POST':
        u = q1('SELECT * FROM users WHERE id=?', session['uid'])
        n1, n2 = request.form['new'], request.form['new2']
        if u['pw_hash'] and not check_password_hash(u['pw_hash'], request.form['old']): flash('当前密码不正确。')
        elif len(n1) < 10 or n1 != n2: flash('新密码至少 10 位，并且两次输入一致。')
        else:
            ex('UPDATE users SET pw_hash=? WHERE id=?', generate_password_hash(n1), u['id']); flash('密码已更新。')
            return redirect('/')
    return render_template('password.html')

# ---- OAuth: Google / Apple (sign-in only for emails already added by an admin) ----
def _post_form(url, data):
    req = urllib.request.Request(url, data=urllib.parse.urlencode(data).encode(), headers={'Content-Type': 'application/x-www-form-urlencoded'})
    with urllib.request.urlopen(req, timeout=10) as r: return json.load(r)

def _claims(jwt_str):
    p = jwt_str.split('.')[1]; p += '=' * (-len(p) % 4)
    return json.loads(base64.urlsafe_b64decode(p))

def _finish(email, verified, provider):
    u = q1('SELECT * FROM users WHERE username=?', norm(email)) if email and verified else None
    if not u:
        flash(f'该 {provider} 账号（{email or "未提供邮箱"}）没有访问权限。请先让管理员把这个邮箱加入用户列表。')
        return redirect(url_for('login'))
    do_login(u); return redirect('/')

@app.route('/auth/google')
def google_start():
    if not providers()['google']: abort(404)
    nonce = secrets.token_urlsafe(16)
    st = _ser.dumps({'p': 'google', 'n': nonce})
    return redirect('https://accounts.google.com/o/oauth2/v2/auth?' + urllib.parse.urlencode(dict(
        client_id=GOOGLE[0], redirect_uri=BASE_URL + '/auth/google/callback', response_type='code',
        scope='openid email', state=st, nonce=nonce, prompt='select_account')))

@app.route('/auth/google/callback')
def google_cb():
    if not providers()['google']: abort(404)
    try:
        d = _ser.loads(request.args.get('state', ''), max_age=600)
        assert d['p'] == 'google' and request.args.get('code')
        tok = _post_form('https://oauth2.googleapis.com/token', dict(code=request.args['code'], client_id=GOOGLE[0],
              client_secret=GOOGLE[1], redirect_uri=BASE_URL + '/auth/google/callback', grant_type='authorization_code'))
        c = _claims(tok['id_token'])
        assert c['aud'] == GOOGLE[0] and c['iss'] in ('https://accounts.google.com', 'accounts.google.com') and c['nonce'] == d['n']
        assert c['exp'] > time.time()
        return _finish(c.get('email'), c.get('email_verified') in (True, 'true'), 'Google')
    except Exception:
        flash('Google 登录失败，请重试。'); return redirect(url_for('login'))

def _apple_secret():
    import jwt
    now = int(time.time())
    return jwt.encode({'iss': APPLE['team'], 'iat': now, 'exp': now + 600, 'aud': 'https://appleid.apple.com', 'sub': APPLE['client_id']},
                      open(APPLE['key_path']).read(), algorithm='ES256', headers={'kid': APPLE['key_id']})

@app.route('/auth/apple')
def apple_start():
    if not providers()['apple']: abort(404)
    nonce = secrets.token_urlsafe(16)
    st = _ser.dumps({'p': 'apple', 'n': nonce})
    return redirect('https://appleid.apple.com/auth/authorize?' + urllib.parse.urlencode(dict(
        client_id=APPLE['client_id'], redirect_uri=BASE_URL + '/auth/apple/callback', response_type='code',
        response_mode='form_post', scope='email', state=st, nonce=nonce)))

@app.route('/auth/apple/callback', methods=['POST'])
def apple_cb():
    if not providers()['apple']: abort(404)
    try:
        d = _ser.loads(request.form.get('state', ''), max_age=600)
        assert d['p'] == 'apple' and request.form.get('code')
        tok = _post_form('https://appleid.apple.com/auth/token', dict(code=request.form['code'], client_id=APPLE['client_id'],
              client_secret=_apple_secret(), redirect_uri=BASE_URL + '/auth/apple/callback', grant_type='authorization_code'))
        c = _claims(tok['id_token'])
        assert c['aud'] == APPLE['client_id'] and c['iss'] == 'https://appleid.apple.com' and c.get('nonce') == d['n'] and c['exp'] > time.time()
        return _finish(c.get('email'), c.get('email_verified') in (True, 'true'), 'Apple')
    except Exception:
        flash('Apple 登录失败，请重试。'); return redirect(url_for('login'))

# ---- user management (admin) ----
def is_admin(): 
    u = q1('SELECT role FROM users WHERE id=?', session.get('uid')); return bool(u and u['role'] == 'admin')

@app.route('/users', methods=['GET', 'POST'])
def users():
    if not is_admin(): abort(403)
    link = None
    if request.method == 'POST':
        act = request.form.get('act')
        try:
            if act == 'add':
                u = create_user(request.form.get('email'), 'admin' if request.form.get('role') == 'admin' else 'user')
                link = (u['username'], new_setup_link(u['id']))
            elif act == 'link':
                u = q1('SELECT * FROM users WHERE id=?', inum(request.form.get('uid'))) or abort(404)
                link = (u['username'], new_setup_link(u['id']))
            elif act == 'delete':
                uid = inum(request.form.get('uid'))
                if uid == session['uid']: flash('不能删除自己。')
                else: ex('DELETE FROM users WHERE id=?', uid)
        except ValueError:
            flash('请输入有效的邮箱。')
    return render_template('users.html', rows=q('SELECT * FROM users ORDER BY id'), link=link, prov=providers())

# ---- dashboard ----
@app.route('/')
def dashboard():
    comps = [compute(o) for o in q('SELECT * FROM orders ORDER BY id DESC')]
    fx = {c: live_rate(c) for c in ['CNY', 'USD', 'EUR']}
    k = dict(open=sum(1 for c in comps if not c['received']),
             transit=sum(1 for c in comps if c['cur_step'] in ('loading', 'ocean', 'customs', 'inland')),
             stock=0,
             value=sum(c['total'] for c in comps),
             selfopen=q1("SELECT COUNT(*) n FROM outbound WHERE channel='self' AND status!='delivered'")['n'])
    ps = all_products()
    k['stock'] = sum(p['stock'] for p in ps); k['fba'] = sum(p['fba'] for p in ps); k['wh'] = sum(p['wh'] for p in ps)
    alerts = [(p, a) for p in ps for a in p['alerts'] if a[0] != 'info']
    return render_template('dashboard.html', comps=comps, fx=fx, k=k, status_label=status_label, today=date.today().isoformat(), stats=brand_stats(ps), alerts=alerts, nprod=len(ps))

@app.route('/fx/refresh', methods=['POST'])
def fx_refresh():
    ex('DELETE FROM fx'); [live_rate(c) for c in ['CNY', 'USD', 'EUR']]
    return redirect(request.form.get('next') or '/')

# ---- orders ----
@app.route('/orders/new', methods=['GET', 'POST'])
def order_new():
    if request.method == 'POST':
        f = request.form
        n = q1('SELECT COUNT(*) n FROM orders')['n'] + 1
        code = f.get('code', '').strip() or f'PO-{date.today():%y%m}-{n:02d}'
        sp = q1('SELECT * FROM partners WHERE id=?', inum(f.get('supplier_id')))
        cur = ex('''INSERT INTO orders(code,template,supplier,product,sku,qty,unit_price,price_currency,order_date,fx_mode,custom_rates,notes,created_at)
                    VALUES(?,?,?,?,?,?,?,?,?,?,?,?,?)''', code, f.get('template', 'snow-melt-mat'), sp['name'] if sp else f.get('supplier', '').strip(),
                 f.get('product', '').strip(), f.get('sku', '').strip(), inum(f.get('qty'), 0), num(f.get('unit_price'), 0),
                 f.get('price_currency', 'USD'), f.get('order_date') or date.today().isoformat(), 'live', '{}', f.get('notes', ''),
                 datetime.now().isoformat(timespec='seconds'))
        oid_ = cur.lastrowid
        ex('UPDATE orders SET supplier_id=?, forwarder_id=? WHERE id=?', sp['id'] if sp else None, inum(f.get('forwarder_id')), oid_)
        for key, _, _ in TEMPLATES[f.get('template', 'snow-melt-mat')]['steps']:
            ex('INSERT INTO steps(order_id,key) VALUES(?,?)', oid_, key)
        for pid_, qv, pv in zip(f.getlist('line_pid'), f.getlist('line_qty'), f.getlist('line_price')):
            if inum(pid_) and inum(qv): ex('INSERT INTO order_lines(order_id,product_id,qty,unit_price) VALUES(?,?,?,?)', oid_, inum(pid_), inum(qv), num(pv, 0))
        return redirect(url_for('order_view', oid=cur.lastrowid))
    return render_template('order_new.html', templates=TEMPLATES, currencies=CURRENCIES, today=date.today().isoformat(), sups=partners_of('supplier'), fwds=partners_of('forwarder'), allp=q('SELECT id, sku, name, variant, supplier_id FROM products ORDER BY brand, id'))

@app.route('/orders')
def orders():
    return redirect('/')

@app.route('/orders/<int:oid>')
def order_view(oid):
    o = get_order(oid); c = compute(o)
    rates = {cur: live_rate(cur) for cur in CURRENCIES if cur != BASE}
    return render_template('order.html', o=o, c=c, currencies=CURRENCIES, rates=rates, base=BASE,
                           custom=json.loads(o['custom_rates'] or '{}'), status_label=status_label,
                           allp=q('SELECT id, sku, name, variant FROM products ORDER BY brand, id'), sups=partners_of('supplier'), fwds=partners_of('forwarder'),
                           recv=q('SELECT moves.*, products.sku FROM moves JOIN products ON products.id=moves.product_id WHERE order_id=? ORDER BY moves.id', oid),
                           today=date.today().isoformat())

@app.route('/orders/<int:oid>/edit', methods=['POST'])
def order_edit(oid):
    get_order(oid); f = request.form
    ex('''UPDATE orders SET code=?,supplier=?,product=?,sku=?,qty=?,unit_price=?,price_currency=?,order_date=?,notes=? WHERE id=?''',
       f['code'].strip(), f['supplier'].strip(), f['product'].strip(), f['sku'].strip(), inum(f['qty'], 0), num(f['unit_price'], 0),
       f['price_currency'], f['order_date'], f['notes'], oid)
    sp = q1('SELECT * FROM partners WHERE id=?', inum(f.get('supplier_id')))
    ex('UPDATE orders SET supplier_id=?, forwarder_id=?, alloc=?, supplier=COALESCE(?, supplier) WHERE id=?', sp['id'] if sp else None, inum(f.get('forwarder_id')),
       'qty' if f.get('alloc') == 'qty' else 'value', sp['name'] if sp else None, oid)
    return redirect(url_for('order_view', oid=oid))

@app.route('/orders/<int:oid>/line', methods=['POST'])
def order_line(oid):
    get_order(oid); f = request.form
    if f.get('act') == 'delete': ex('DELETE FROM order_lines WHERE id=? AND order_id=?', inum(f.get('id')), oid)
    elif inum(f.get('product_id')) and inum(f.get('qty')):
        ex('INSERT INTO order_lines(order_id,product_id,qty,unit_price) VALUES(?,?,?,?)', oid, inum(f.get('product_id')), inum(f.get('qty')), num(f.get('unit_price'), 0))
    else: flash('请选择产品并填写数量。')
    return redirect(url_for('order_view', oid=oid) + '#lines')

@app.route('/orders/<int:oid>/delete', methods=['POST'])
def order_delete(oid):
    get_order(oid)
    for c in q('SELECT receipt FROM costs WHERE order_id=?', oid):
        if c['receipt']:
            try: os.remove(os.path.join(UPLOADS, c['receipt']))
            except OSError: pass
    for t in ('costs', 'steps', 'outbound'): ex(f'DELETE FROM {t} WHERE order_id=?', oid)
    ex('DELETE FROM orders WHERE id=?', oid)
    return redirect('/')

@app.route('/orders/<int:oid>/fx', methods=['POST'])
def order_fx(oid):
    get_order(oid); f = request.form
    mode = 'custom' if f.get('mode') == 'custom' else 'live'
    rates = {c: num(f.get('rate_' + c)) for c in CURRENCIES if c != BASE and num(f.get('rate_' + c))}
    ex('UPDATE orders SET fx_mode=?, custom_rates=? WHERE id=?', mode, json.dumps(rates), oid)
    return redirect(url_for('order_view', oid=oid) + '#fx')

@app.route('/orders/<int:oid>/step/<key>', methods=['POST'])
def step_save(oid, key):
    o = get_order(oid); f = request.form
    if key not in [k for k, _, _ in TEMPLATES[o['template']]['steps']]: abort(404)
    ex('''UPDATE steps SET start_date=?,end_date=?,days=?,vendor=?,ref=?,notes=?,done=? WHERE order_id=? AND key=?''',
       f.get('start_date') or None, f.get('end_date') or None, inum(f.get('days')), f.get('vendor', '').strip(),
       f.get('ref', '').strip(), f.get('notes', ''), 1 if f.get('done') else 0, oid, key)
    return redirect(url_for('order_view', oid=oid) + '#s-' + key)

@app.route('/orders/<int:oid>/cost', methods=['POST'])
def cost_add(oid):
    o = get_order(oid); f = request.form
    key = f['step_key']
    if key not in [k for k, _, _ in TEMPLATES[o['template']]['steps']]: abort(404)
    fn = orig = None
    file = request.files.get('receipt')
    if file and file.filename:
        ext = file.filename.rsplit('.', 1)[-1].lower() if '.' in file.filename else ''
        if ext not in ALLOWED:
            flash('不支持的文件类型。'); return redirect(url_for('order_view', oid=oid) + '#s-' + key)
        fn = uuid.uuid4().hex + '.' + ext; orig = secure_filename(file.filename) or ('receipt.' + ext)
        file.save(os.path.join(UPLOADS, fn))
    amt = num(f.get('amount'))
    if amt is None:
        flash('请填写金额。'); return redirect(url_for('order_view', oid=oid) + '#s-' + key)
    ex('INSERT INTO costs(order_id,step_key,label,vendor,amount,currency,date,receipt,receipt_orig) VALUES(?,?,?,?,?,?,?,?,?)',
       oid, key, f.get('label', '').strip() or '费用', f.get('vendor', '').strip(), amt, f.get('currency', 'CNY'),
       f.get('date') or date.today().isoformat(), fn, orig)
    return redirect(url_for('order_view', oid=oid) + '#s-' + key)

@app.route('/cost/<int:cid>/delete', methods=['POST'])
def cost_delete(cid):
    c = q1('SELECT * FROM costs WHERE id=?', cid) or abort(404)
    if c['receipt']:
        try: os.remove(os.path.join(UPLOADS, c['receipt']))
        except OSError: pass
    ex('DELETE FROM costs WHERE id=?', cid)
    return redirect(url_for('order_view', oid=c['order_id']) + '#s-' + c['step_key'])

@app.route('/cost/<int:cid>/receipt')
def receipt(cid):
    c = q1('SELECT * FROM costs WHERE id=?', cid)
    if not c or not c['receipt']: abort(404)
    return send_from_directory(UPLOADS, c['receipt'], download_name=c['receipt_orig'], as_attachment=False)

@app.route('/cost/<int:cid>/attach', methods=['POST'])
def receipt_attach(cid):
    c = q1('SELECT * FROM costs WHERE id=?', cid) or abort(404)
    file = request.files.get('receipt')
    if file and file.filename:
        ext = file.filename.rsplit('.', 1)[-1].lower() if '.' in file.filename else ''
        if ext in ALLOWED:
            fn = uuid.uuid4().hex + '.' + ext
            file.save(os.path.join(UPLOADS, fn))
            if c['receipt']:
                try: os.remove(os.path.join(UPLOADS, c['receipt']))
                except OSError: pass
            ex('UPDATE costs SET receipt=?, receipt_orig=? WHERE id=?', fn, secure_filename(file.filename) or ('receipt.' + ext), cid)
    return redirect(url_for('order_view', oid=c['order_id']) + '#s-' + c['step_key'])

@app.route('/orders/<int:oid>.csv')
def order_csv(oid):
    o = get_order(oid); c = compute(o); out = io.StringIO(); w = csv.writer(out)
    w.writerow(['步骤', '项目', '供应商/公司', '日期', '金额', '币种', f'折合{BASE}'])
    for r in c['rows']:
        for x in r['costs']:
            w.writerow([r['name'], x['label'], x['vendor'], x['date'], x['amount'], x['currency'],
                        round(to_base(o, x['amount'], x['currency']) or 0, 2)])
    w.writerow([]); w.writerow(['合计', '', '', '', '', '', round(c['total'], 2)])
    return Response('﻿' + out.getvalue(), mimetype='text/csv',
                    headers={'Content-Disposition': f'attachment; filename={o["code"]}.csv'})

# ---- outbound (Amazon FBA / self-ship) ----
OUT_STATUS = [('pending', '待发'), ('shipped', '已发货'), ('delivered', '已送达')]
@app.route('/orders/<int:oid>/out', methods=['POST'])
def out_add(oid):
    get_order(oid); f = request.form
    ch = 'amazon_fba' if f.get('channel') == 'amazon_fba' else 'self'
    ex('''INSERT INTO outbound(order_id,channel,qty,date,destination,customer,tracking,price,currency,status,notes) VALUES(?,?,?,?,?,?,?,?,?,?,?)''',
       oid, ch, inum(f.get('qty'), 0), f.get('date') or date.today().isoformat(), f.get('destination', '').strip(),
       f.get('customer', '').strip(), f.get('tracking', '').strip(), num(f.get('price')), f.get('currency', 'CAD'),
       f.get('status', 'pending'), f.get('notes', ''))
    return redirect(request.form.get('next') or url_for('order_view', oid=oid) + '#out')

@app.route('/out/<int:xid>/update', methods=['POST'])
def out_update(xid):
    x = q1('SELECT * FROM outbound WHERE id=?', xid) or abort(404); f = request.form
    ex('UPDATE outbound SET status=?, tracking=? WHERE id=?', f.get('status', x['status']), f.get('tracking', x['tracking']).strip(), xid)
    return redirect(request.form.get('next') or url_for('order_view', oid=x['order_id']) + '#out')

@app.route('/out/<int:xid>/delete', methods=['POST'])
def out_delete(xid):
    x = q1('SELECT * FROM outbound WHERE id=?', xid) or abort(404)
    ex('DELETE FROM outbound WHERE id=?', xid)
    return redirect(request.form.get('next') or url_for('order_view', oid=x['order_id']) + '#out')

@app.route('/outbound')
def outbound():
    ch = request.args.get('channel', ''); st = request.args.get('status', '')
    sql = 'SELECT outbound.*, orders.code, orders.product FROM outbound JOIN orders ON orders.id=outbound.order_id WHERE 1=1'
    a = []
    if ch: sql += ' AND channel=?'; a.append(ch)
    if st: sql += ' AND status=?'; a.append(st)
    rows = q(sql + ' ORDER BY date DESC, outbound.id DESC', *a)
    comps = [compute(o) for o in q('SELECT * FROM orders ORDER BY id DESC')]
    return render_template('outbound.html', rows=rows, comps=[c for c in comps if c['received']], ch=ch, st=st,
                           OUT_STATUS=OUT_STATUS, today=date.today().isoformat(), currencies=CURRENCIES)

# ---- products / analysis ----
PF = ['brand','category','supplier_id','name','variant','status','msrp','price','cost','ship','fee_pct','wholesale','wholesale_ship','amazon_price','coupon','asin','upc','moq','reorder_point','channels','notes']
PNUM = {'msrp','price','cost','ship','fee_pct','wholesale','wholesale_ship','amazon_price','coupon'}
PINT = {'moq','reorder_point','supplier_id'}

LOCS = [('warehouse', '本地总仓'), ('fba', '亚马逊 FBA')]
LOCN = dict(LOCS)
CHANNELS = [('amazon_fba', '亚马逊 FBA'), ('amazon_fbm', '亚马逊自发货'), ('website', '网站'), ('distributor', '经销商'), ('other', '其他')]
MTYPE = {'opening': '期初', 'receive': '入库', 'transfer': '调拨', 'sale': '售出', 'adjust': '盘点调整'}

def inv_map():
    m = {}
    for r in q('''SELECT product_id, loc, SUM(x) n FROM (SELECT product_id, to_loc loc, qty x FROM moves WHERE to_loc IS NOT NULL
                  UNION ALL SELECT product_id, from_loc, -qty FROM moves WHERE from_loc IS NOT NULL) GROUP BY product_id, loc'''):
        m.setdefault(r['product_id'], {})[r['loc']] = r['n'] or 0
    return m

def sold_map(days=30):
    since = date.fromordinal(date.today().toordinal() - days).isoformat()
    return {r['product_id']: r['n'] for r in q("SELECT product_id, SUM(qty) n FROM moves WHERE type='sale' AND date>=? GROUP BY product_id", since)}

def add_move(pid, typ, qty, from_loc=None, to_loc=None, d=None, channel=None, ref=None, price=None, notes=None, order_id=None):
    ex('INSERT INTO moves(product_id,date,type,from_loc,to_loc,qty,channel,ref,price,notes,order_id,created_at) VALUES(?,?,?,?,?,?,?,?,?,?,?,?)',
       pid, d or date.today().isoformat(), typ, from_loc, to_loc, qty, channel, ref, price, notes, order_id, datetime.now().isoformat(timespec='seconds'))

def pcalc(p, inv=None, sold=None):
    d = dict(p)
    iv = (inv or {}).get(d['id'], {})
    d['wh'] = iv.get('warehouse', 0); d['fba'] = iv.get('fba', 0); d['stock'] = d['wh'] + d['fba']
    d['sold30'] = (sold or {}).get(d['id'], 0)
    price, cost, ship = d['price'], d['cost'], d['ship'] or 0
    fee = d['fee_pct'] if d['fee_pct'] is not None else 0.15
    d['landed'] = (cost + ship) if cost is not None else None
    d['gross'] = (price - d['landed']) if price is not None and d['landed'] is not None else None
    d['gross_pct'] = (d['gross'] / price) if d['gross'] is not None and price else None
    d['net'] = (price * (1 - fee) - d['landed']) if d['gross'] is not None else None
    d['net_pct'] = (d['net'] / price) if d['net'] is not None and price else None
    d['disc'] = (1 - price / d['msrp']) if price and d['msrp'] else None
    d['ws_profit'] = (d['wholesale'] - cost) if d['wholesale'] is not None and cost is not None else None
    d['ws_pct'] = (d['ws_profit'] / d['wholesale']) if d['ws_profit'] is not None and d['wholesale'] else None
    d['dealer_margin'] = (1 - d['wholesale'] / price) if d['wholesale'] and price else None
    al = []
    if d['gross'] is not None and d['gross'] < 0: al.append(('bad', f"按现价每件亏 ${-d['gross']:.2f}（未扣佣金）"))
    elif d['net'] is not None and d['net'] < 0: al.append(('warn', f"扣 {fee*100:.0f}% 佣金后每件亏 ${-d['net']:.2f}"))
    if d['wholesale'] and price and d['wholesale'] > price: al.append(('bad', f"批发价 ${d['wholesale']:.2f} 高于零售现价 ${price:.2f}"))
    if d['ws_pct'] is not None and 0 <= d['ws_pct'] < 0.08: al.append(('warn', f"批发毛利只有 {d['ws_pct']*100:.1f}%"))
    if d.get('reorder_point') is not None and d['stock'] <= d['reorder_point'] and d['status'] == 'active':
        al.append(('warn', f"总库存 {d['stock']} 已到补货点 {d['reorder_point']}"))
    elif d['stock'] == 0 and d['status'] == 'active': al.append(('info', '在售但库存为 0'))
    d['alerts'] = al
    return d

def all_products(brand=None):
    rows = q('SELECT * FROM products WHERE brand=? ORDER BY category, id', brand) if brand else q('SELECT * FROM products ORDER BY brand, category, id')
    inv, sold = inv_map(), sold_map()
    return [pcalc(r, inv, sold) for r in rows]

def brand_stats(ps):
    out = {}
    for p in ps:
        b = out.setdefault(p['brand'] or '未分类', dict(n=0, active=0, loss=0, gp=[], np=[], stock=0, alerts=0))
        b['n'] += 1; b['active'] += p['status'] == 'active'; b['loss'] += bool(p['gross'] is not None and p['gross'] < 0)
        if p['gross_pct'] is not None: b['gp'].append(p['gross_pct'])
        if p['net_pct'] is not None: b['np'].append(p['net_pct'])
        b['stock'] += p['stock'] or 0; b['alerts'] += len([a for a in p['alerts'] if a[0] != 'info'])
    for b in out.values():
        b['gp'] = sum(b['gp']) / len(b['gp']) if b['gp'] else None
        b['np'] = sum(b['np']) / len(b['np']) if b['np'] else None
    return out

def save_product(f, pid=None):
    vals = []
    for k in PF:
        v = f.get(k)
        if k in PNUM: v = num(v) if isinstance(v, str) else v
        elif k in PINT: v = inum(v) if isinstance(v, str) else v
        elif isinstance(v, str): v = v.strip()
        if k == 'brand' and not v: v = '未分类'
        if k == 'status' and not v: v = 'active'
        if k == 'coupon' and v is not None and v > 1: v = v / 100
        if k == 'fee_pct' and v is not None and v > 1: v = v / 100
        vals.append(v)
    now = datetime.now().isoformat(timespec='seconds')
    sku = (f.get('sku') or '').strip()
    if not sku: raise ValueError('sku')
    opening = inum(str(f.get('stock'))) if f.get('stock') not in (None, '') else None
    ex_ = q1('SELECT id FROM products WHERE sku=?', sku) if pid is None else {'id': pid}
    if ex_:
        ex('UPDATE products SET sku=?,' + ','.join(k + '=?' for k in PF) + ',updated_at=? WHERE id=?', sku, *vals, now, ex_['id'])
    else:
        cur = ex('INSERT INTO products(sku,' + ','.join(PF) + ',updated_at) VALUES(' + ','.join('?' * (len(PF) + 2)) + ')', sku, *vals, now)
        ex_ = {'id': cur.lastrowid}
    if opening and not q1('SELECT 1 FROM moves WHERE product_id=?', ex_['id']):
        add_move(ex_['id'], 'opening', opening, to_loc='warehouse', notes='期初库存')

@app.route('/products')
def products():
    brand = request.args.get('brand', '')
    ps = all_products(brand or None)
    by = request.args.get('by', 'category')
    sn = {p['id']: p['name'] for p in q('SELECT id, name FROM partners')}
    key = {'brand': lambda p: p['brand'] or '未分类', 'supplier': lambda p: sn.get(p.get('supplier_id'), '未指定供应商'),
           'status': lambda p: {'active': '在售', 'paused': '暂停', 'planned': '计划中'}.get(p['status'], p['status'] or '—')}.get(
           by, lambda p: f"{p['brand'] or '未分类'} › {p['category'] or '未分类'}")
    groups = {}
    for p in ps: groups.setdefault(key(p), []).append(p)
    gs = []
    for k_, items in groups.items():
        gp = [x['gross_pct'] for x in items if x['gross_pct'] is not None]
        gs.append(dict(name=k_, items=items, n=len(items), stock=sum(x['stock'] for x in items), sold=sum(x['sold30'] for x in items),
                       value=sum(x['stock'] * x['cost'] for x in items if x['cost'] is not None), gp=sum(gp) / len(gp) if gp else None,
                       loss=sum(1 for x in items if x['gross'] is not None and x['gross'] < 0)))
    return render_template('products.html', ps=ps, gs=gs, by=by, brand=brand, brands=[r['brand'] for r in q('SELECT DISTINCT brand FROM products ORDER BY brand')],
                           stats=brand_stats(all_products()))

@app.route('/products/new', methods=['GET', 'POST'])
@app.route('/products/<int:pid>', methods=['GET', 'POST'])
def product_edit(pid=None):
    p = q1('SELECT * FROM products WHERE id=?', pid) if pid else None
    if pid and not p: abort(404)
    if request.method == 'POST':
        if request.form.get('act') == 'delete' and pid:
            ex('DELETE FROM products WHERE id=?', pid); return redirect('/products')
        try:
            save_product(request.form, pid); return redirect('/products' + (('?brand=' + urllib.parse.quote(request.form.get('brand', ''))) if request.form.get('brand') else ''))
        except ValueError: flash('SKU 不能为空。')
        except sqlite3.IntegrityError: flash('这个 SKU 已经存在。')
    hist = sales = None
    if p:
        hist = []
        for o in q('SELECT DISTINCT orders.* FROM orders JOIN order_lines ON order_lines.order_id=orders.id WHERE order_lines.product_id=? ORDER BY order_date DESC', pid):
            c = compute(o); ln = next(l for l in c['lines'] if l['product_id'] == pid); hist.append((c, ln))
        sales = q("SELECT moves.channel, partners.name pname, SUM(moves.qty) n, SUM(moves.qty*moves.price) rev FROM moves LEFT JOIN partners ON partners.id=moves.partner_id "
                  "WHERE moves.product_id=? AND moves.type='sale' GROUP BY moves.channel, pname ORDER BY n DESC", pid)
    return render_template('product_form.html', p=pcalc(p, inv_map(), sold_map()) if p else None, PF=PF, sups=partners_of('supplier'), hist=hist, sales=sales,
                           CH=dict(CHANNELS))

def _pid(f):
    p = q1('SELECT * FROM products WHERE id=?', inum(f.get('product_id')))
    if not p: raise ValueError('请选择产品。')
    return p

@app.route('/inventory', methods=['GET', 'POST'])
def inventory():
    if request.method == 'POST':
        f = request.form; act = f.get('act')
        try:
            if act == 'delete':
                ex('DELETE FROM moves WHERE id=?', inum(f.get('id')))
            else:
                p = _pid(f); have = inv_map().get(p['id'], {}); d = f.get('date') or None
                ref, notes = f.get('ref', '').strip(), f.get('notes', '').strip()
                if act == 'fba_sync':
                    now_q = inum(f.get('qty'))
                    if now_q is None or now_q < 0: raise ValueError('请填写亚马逊后台现在的 FBA 可售数量。')
                    diff = have.get('fba', 0) - now_q
                    if diff > 0: add_move(p['id'], 'sale', diff, from_loc='fba', d=d, channel='amazon_fba', notes='按亚马逊后台数量同步')
                    elif diff < 0: add_move(p['id'], 'adjust', -diff, to_loc='fba', d=d, notes='按亚马逊后台数量同步（多出）')
                    flash(f"{p['sku']}：FBA 库存已同步为 {now_q}" + (f"，记为售出 {diff} 件。" if diff > 0 else '。'))
                else:
                    qty = inum(f.get('qty'))
                    if not qty or (qty < 0 and act != 'adjust'): raise ValueError('请填写数量。')
                    def need(loc, n):
                        if have.get(loc, 0) < n: raise ValueError(f"{LOCN[loc]}只有 {have.get(loc, 0)} 件，不够 {n} 件。")
                    if act == 'receive': add_move(p['id'], 'receive', qty, to_loc='warehouse', d=d, ref=ref, notes=notes)
                    elif act == 'to_fba': need('warehouse', qty); add_move(p['id'], 'transfer', qty, 'warehouse', 'fba', d, ref=ref, notes=notes)
                    elif act == 'from_fba': need('fba', qty); add_move(p['id'], 'transfer', qty, 'fba', 'warehouse', d, ref=ref, notes=notes or 'FBA 移除/退回总仓')
                    elif act == 'sale':
                        ch = f.get('channel') if f.get('channel') in dict(CHANNELS) else 'other'
                        loc = 'fba' if ch == 'amazon_fba' else 'warehouse'
                        need(loc, qty); add_move(p['id'], 'sale', qty, from_loc=loc, d=d, channel=ch, ref=ref, price=num(f.get('price')), notes=notes)
                        if inum(f.get('partner_id')): ex('UPDATE moves SET partner_id=? WHERE id=(SELECT MAX(id) FROM moves)', inum(f.get('partner_id')))
                    elif act == 'adjust':
                        loc = f.get('loc') if f.get('loc') in LOCN else 'warehouse'
                        if qty > 0: add_move(p['id'], 'adjust', qty, to_loc=loc, d=d, notes=notes or '盘点调整')
                        else: need(loc, -qty); add_move(p['id'], 'adjust', -qty, from_loc=loc, d=d, notes=notes or '盘点调整')
        except ValueError as e_:
            flash(str(e_))
        return redirect(url_for('inventory', brand=request.args.get('brand') or None))
    brand = request.args.get('brand', '')
    ps = all_products(brand or None)
    log = q('SELECT moves.*, products.sku, products.name, products.variant FROM moves JOIN products ON products.id=moves.product_id ORDER BY moves.id DESC LIMIT 60')
    tot = dict(wh=sum(p['wh'] for p in ps), fba=sum(p['fba'] for p in ps), all=sum(p['stock'] for p in ps), sold=sum(p['sold30'] for p in ps),
               value=sum((p['stock'] * p['cost']) for p in ps if p['cost'] is not None))
    return render_template('inventory.html', ps=ps, log=log, tot=tot, brand=brand, brands=[r['brand'] for r in q('SELECT DISTINCT brand FROM products ORDER BY brand')],
                           allp=q('SELECT id, sku, name, variant FROM products ORDER BY brand, id'), CHANNELS=CHANNELS, LOCN=LOCN, MTYPE=MTYPE,
                           CH=dict(CHANNELS), today=date.today().isoformat(), buyers=q("SELECT * FROM partners WHERE type IN ('distributor','customer') ORDER BY name"))

@app.route('/orders/<int:oid>/receive', methods=['POST'])
def order_receive(oid):
    o = get_order(oid); f = request.form
    try:
        p = _pid(f); qty = inum(f.get('qty'))
        if not qty or qty <= 0: raise ValueError('请填写入库数量。')
        add_move(p['id'], 'receive', qty, to_loc='warehouse', d=f.get('date') or None, ref=o['code'], notes='进货订单入库', order_id=oid)
        if f.get('setcost'):
            c = compute(o)
            ln = next((l for l in c['lines'] if l['product_id'] == p['id']), None)
            if ln and ln['unit_landed'] is not None:
                ex('UPDATE products SET cost=?, updated_at=? WHERE id=?', round(ln['unit_landed'], 2), datetime.now().isoformat(timespec='seconds'), p['id'])
            elif c['unit'] is not None: ex('UPDATE products SET cost=?, updated_at=? WHERE id=?', round(c['unit'], 2), datetime.now().isoformat(timespec='seconds'), p['id'])
        flash(f"{p['sku']} 已入库 {qty} 件到本地总仓。")
    except ValueError as e_:
        flash(str(e_))
    return redirect(url_for('order_view', oid=oid) + '#out')

PTYPES = [('supplier', '工厂 / 供应商'), ('forwarder', '货代 / 物流'), ('distributor', '经销商'), ('customer', '客户')]
def partners_of(t): return q('SELECT * FROM partners WHERE type=? ORDER BY name', t)

@app.route('/partners', methods=['GET', 'POST'])
def partners():
    if request.method == 'POST':
        f = request.form
        if not f.get('name', '').strip(): flash('请填写名称。')
        else:
            vals = [f.get(k, '').strip() for k in ('name', 'type', 'contact', 'email', 'phone', 'country', 'terms', 'notes')]
            if inum(f.get('id')):
                ex('UPDATE partners SET name=?,type=?,contact=?,email=?,phone=?,country=?,terms=?,notes=? WHERE id=?', *vals, inum(f.get('id')))
                return redirect(url_for('partner_view', xid=inum(f.get('id'))))
            ex('INSERT INTO partners(name,type,contact,email,phone,country,terms,notes,created_at) VALUES(?,?,?,?,?,?,?,?,?)', *vals, datetime.now().isoformat(timespec='seconds'))
        return redirect(url_for('partners', t=f.get('type')))
    t = request.args.get('t', '')
    rows = q('SELECT * FROM partners' + (' WHERE type=?' if t else '') + ' ORDER BY type, name', *([t] if t else []))
    stats = {}
    for r in rows:
        stats[r['id']] = dict(products=q1('SELECT COUNT(*) n FROM products WHERE supplier_id=?', r['id'])['n'],
                              orders=q1('SELECT COUNT(*) n FROM orders WHERE supplier_id=? OR forwarder_id=?', r['id'], r['id'])['n'],
                              bought=q1("SELECT COALESCE(SUM(qty),0) n FROM moves WHERE partner_id=? AND type='sale'", r['id'])['n'])
    return render_template('partners.html', rows=rows, stats=stats, t=t, PTYPES=PTYPES, PT=dict(PTYPES))

@app.route('/partners/<int:xid>', methods=['GET', 'POST'])
def partner_view(xid):
    r = q1('SELECT * FROM partners WHERE id=?', xid) or abort(404)
    if request.method == 'POST' and request.form.get('act') == 'delete':
        ex('UPDATE products SET supplier_id=NULL WHERE supplier_id=?', xid); ex('UPDATE orders SET supplier_id=NULL WHERE supplier_id=?', xid)
        ex('UPDATE orders SET forwarder_id=NULL WHERE forwarder_id=?', xid); ex('UPDATE moves SET partner_id=NULL WHERE partner_id=?', xid)
        ex('DELETE FROM partners WHERE id=?', xid); return redirect('/partners')
    inv, sold = inv_map(), sold_map()
    prods = [pcalc(p, inv, sold) for p in q('SELECT * FROM products WHERE supplier_id=? ORDER BY brand, category, id', xid)]
    ships = [compute(o) for o in q('SELECT * FROM orders WHERE supplier_id=? OR forwarder_id=? ORDER BY order_date DESC', xid, xid)]
    sales = q("SELECT products.id pid, products.sku, products.name, products.variant, SUM(moves.qty) n, SUM(moves.qty*moves.price) rev, MAX(moves.date) last "
              "FROM moves JOIN products ON products.id=moves.product_id WHERE moves.partner_id=? AND moves.type='sale' GROUP BY products.id ORDER BY n DESC", xid)
    log = q("SELECT moves.*, products.sku FROM moves JOIN products ON products.id=moves.product_id WHERE moves.partner_id=? ORDER BY moves.date DESC, moves.id DESC LIMIT 50", xid)
    return render_template('partner.html', r=r, prods=prods, ships=ships, sales=sales, log=log, PTYPES=PTYPES, PT=dict(PTYPES), status_label=status_label,
                           CH=dict(CHANNELS))

@app.route('/shipments')
def shipments():
    pn = {p['id']: p['name'] for p in q('SELECT id, name FROM partners')}
    comps = [compute(o) for o in q('SELECT * FROM orders ORDER BY order_date DESC, id DESC')]
    tot = dict(n=len(comps), qty=sum(c['qty'] for c in comps), total=sum(c['total'] for c in comps))
    for k in ('goods', 'freight', 'duty', 'storage'): tot[k] = sum(c['brk'][k] for c in comps)
    return render_template('shipments.html', comps=comps, pn=pn, tot=tot, status_label=status_label)

@app.route('/analysis')
def analysis():
    ps = all_products()
    by = {}
    for p in ps: by.setdefault(p['brand'] or '未分类', []).append(p)
    notes = q('SELECT * FROM analyses ORDER BY date DESC, id DESC')
    return render_template('analysis.html', by=by, stats=brand_stats(ps), notes=[dict(n, params=json.loads(n['params'] or '[]')) for n in notes])

@app.route('/analysis/note', methods=['POST'])
def analysis_note():
    f = request.form
    if f.get('act') == 'delete':
        ex('DELETE FROM analyses WHERE id=?', inum(f.get('id')))
    elif f.get('title', '').strip():
        ex('INSERT OR REPLACE INTO analyses(title,brand,date,summary,link,params) VALUES(?,?,?,?,?,?)', f['title'].strip(), f.get('brand', '').strip(),
           f.get('date') or date.today().isoformat(), f.get('summary', ''), f.get('link', '').strip(), '[]')
    return redirect('/analysis#notes')

@app.route('/import', methods=['GET', 'POST'])
def data_import():
    if not is_admin(): abort(403)
    if request.method == 'POST':
        try:
            raw = request.files['file'].read().decode('utf-8-sig'); d = json.loads(raw)
            n = 0
            for o_, n_ in (d.get('rename') or {}).items():
                if q1('SELECT 1 FROM products WHERE sku=?', o_) and not q1('SELECT 1 FROM products WHERE sku=?', n_):
                    ex('UPDATE products SET sku=? WHERE sku=?', n_, o_)
            for p in d.get('products', []): save_product(p); n += 1
            for sku, mv in (d.get('moves') or {}).items():
                pr = q1('SELECT id FROM products WHERE sku=?', sku)
                if not pr or q1("SELECT 1 FROM moves WHERE product_id=? AND type!='opening'", pr['id']): continue
                ex('DELETE FROM moves WHERE product_id=?', pr['id'])
                for m in mv:
                    add_move(pr['id'], m['type'], m['qty'], m.get('from'), m.get('to'), m.get('date'), m.get('channel'), m.get('ref'), m.get('price'), m.get('notes'))
            for a in d.get('analyses', []):
                ex('INSERT OR REPLACE INTO analyses(title,brand,date,summary,link,params) VALUES(?,?,?,?,?,?)', a['title'], a.get('brand'), a.get('date'),
                   a.get('summary', ''), a.get('link'), json.dumps(a.get('params', []), ensure_ascii=False))
            flash(f"导入完成：{n} 个产品，{len(d.get('analyses', []))} 份分析。同一 SKU 会被更新，不会重复。")
            return redirect('/products')
        except Exception as e_:
            flash('导入失败：文件不是有效的数据包（JSON）。')
    return render_template('import.html')

@app.route('/roadmap')
def roadmap():
    return render_template('roadmap.html')

@app.template_filter('pct')
def pct(v, d=1):
    return '—' if v is None else f'{v*100:.{d}f}%'

@app.template_filter('money')
def money(v, d=2):
    return '—' if v is None else f'{v:,.{d}f}'

@app.template_filter('chan')
def chan(v): return '亚马逊 FBA' if v == 'amazon_fba' else '自发货'

@app.template_filter('ostat')
def ostat(v): return dict(OUT_STATUS).get(v, v)

if __name__ == '__main__':
    import sys
    if len(sys.argv) >= 3 and sys.argv[1] == 'create-admin':
        with app.app_context():
            u = create_user(sys.argv[2], 'admin')
            print('SETUP LINK (valid 48h, single use):', new_setup_link(u['id']))
    else:
        app.run(port=int(os.environ.get('PORT', 8090)))
