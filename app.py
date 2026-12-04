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
CREATE TABLE IF NOT EXISTS users(id INTEGER PRIMARY KEY, username TEXT UNIQUE, pw_hash TEXT);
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
    c = sqlite3.connect(DB); c.executescript(SCHEMA); c.commit(); c.close()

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
    if request.method == 'POST':
        if not secrets.compare_digest(request.form.get('_csrf', ''), session.get('_csrf', 'x')):
            abort(400, 'CSRF')
    open_eps = {'login', 'setup', 'static'}
    if request.endpoint not in open_eps and not session.get('uid'):
        if not q1('SELECT 1 FROM users'): return redirect(url_for('setup'))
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
    qty = order['qty'] or 0
    lead_days = None
    if order['order_date'] and wh and wh['start_date']:
        lead_days = days_between(order['order_date'], wh['start_date'])
    return dict(order=order, rows=rows, total=total, unit=(total / qty if qty else None), missing=missing,
                cur_step=cur_step, outs=outs, sent=sent, stock=(qty - sent) if received else 0,
                received=received, contract=(qty * (order['unit_price'] or 0)), lead_days=lead_days,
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
@app.route('/setup', methods=['GET', 'POST'])
def setup():
    if q1('SELECT 1 FROM users'): return redirect(url_for('login'))
    if request.method == 'POST':
        u, p, p2 = request.form['username'].strip(), request.form['password'], request.form['password2']
        if len(u) < 3 or len(p) < 10 or p != p2:
            flash('用户名至少 3 个字符，密码至少 10 位，并且两次输入一致。')
        else:
            ex('INSERT INTO users(username,pw_hash) VALUES(?,?)', u, generate_password_hash(p))
            session.clear(); session['uid'] = q1('SELECT id FROM users WHERE username=?', u)['id']; session.permanent = True
            return redirect('/')
    return render_template('auth.html', mode='setup')

_fails = {}
@app.route('/login', methods=['GET', 'POST'])
def login():
    if not q1('SELECT 1 FROM users'): return redirect(url_for('setup'))
    ip = request.headers.get('X-Real-IP', request.remote_addr)
    if request.method == 'POST':
        n, t = _fails.get(ip, (0, 0))
        if n >= 8 and time.time() - t < 600:
            flash('尝试次数过多，请 10 分钟后再试。')
        else:
            u = q1('SELECT * FROM users WHERE username=?', request.form['username'].strip())
            if u and check_password_hash(u['pw_hash'], request.form['password']):
                _fails.pop(ip, None); session.clear(); session['uid'] = u['id']; session.permanent = True
                nx = request.args.get('next', '/')
                return redirect(nx if nx.startswith('/') and not nx.startswith('//') else '/')
            _fails[ip] = (n + 1, time.time()); flash('用户名或密码不正确。')
    return render_template('auth.html', mode='login')

@app.route('/logout', methods=['POST'])
def logout():
    session.clear(); return redirect(url_for('login'))

@app.route('/password', methods=['GET', 'POST'])
def password():
    if request.method == 'POST':
        u = q1('SELECT * FROM users WHERE id=?', session['uid'])
        n1, n2 = request.form['new'], request.form['new2']
        if not check_password_hash(u['pw_hash'], request.form['old']): flash('当前密码不正确。')
        elif len(n1) < 10 or n1 != n2: flash('新密码至少 10 位，并且两次输入一致。')
        else:
            ex('UPDATE users SET pw_hash=? WHERE id=?', generate_password_hash(n1), u['id']); flash('密码已更新。')
            return redirect('/')
    return render_template('password.html')

# ---- dashboard ----
@app.route('/')
def dashboard():
    comps = [compute(o) for o in q('SELECT * FROM orders ORDER BY id DESC')]
    fx = {c: live_rate(c) for c in ['CNY', 'USD', 'EUR']}
    k = dict(open=sum(1 for c in comps if not c['received']),
             transit=sum(1 for c in comps if c['cur_step'] in ('loading', 'ocean', 'customs', 'inland')),
             stock=sum(c['stock'] for c in comps),
             value=sum(c['total'] for c in comps),
             selfopen=q1("SELECT COUNT(*) n FROM outbound WHERE channel='self' AND status!='delivered'")['n'])
    return render_template('dashboard.html', comps=comps, fx=fx, k=k, status_label=status_label)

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
        cur = ex('''INSERT INTO orders(code,template,supplier,product,sku,qty,unit_price,price_currency,order_date,fx_mode,custom_rates,notes,created_at)
                    VALUES(?,?,?,?,?,?,?,?,?,?,?,?,?)''', code, f.get('template', 'snow-melt-mat'), f.get('supplier', '').strip(),
                 f.get('product', '').strip(), f.get('sku', '').strip(), inum(f.get('qty'), 0), num(f.get('unit_price'), 0),
                 f.get('price_currency', 'USD'), f.get('order_date') or date.today().isoformat(), 'live', '{}', f.get('notes', ''),
                 datetime.now().isoformat(timespec='seconds'))
        for key, _, _ in TEMPLATES[f.get('template', 'snow-melt-mat')]['steps']:
            ex('INSERT INTO steps(order_id,key) VALUES(?,?)', cur.lastrowid, key)
        return redirect(url_for('order_view', oid=cur.lastrowid))
    return render_template('order_new.html', templates=TEMPLATES, currencies=CURRENCIES, today=date.today().isoformat())

@app.route('/orders')
def orders():
    return redirect('/')

@app.route('/orders/<int:oid>')
def order_view(oid):
    o = get_order(oid); c = compute(o)
    rates = {cur: live_rate(cur) for cur in CURRENCIES if cur != BASE}
    return render_template('order.html', o=o, c=c, currencies=CURRENCIES, rates=rates, base=BASE,
                           custom=json.loads(o['custom_rates'] or '{}'), status_label=status_label,
                           today=date.today().isoformat())

@app.route('/orders/<int:oid>/edit', methods=['POST'])
def order_edit(oid):
    get_order(oid); f = request.form
    ex('''UPDATE orders SET code=?,supplier=?,product=?,sku=?,qty=?,unit_price=?,price_currency=?,order_date=?,notes=? WHERE id=?''',
       f['code'].strip(), f['supplier'].strip(), f['product'].strip(), f['sku'].strip(), inum(f['qty'], 0), num(f['unit_price'], 0),
       f['price_currency'], f['order_date'], f['notes'], oid)
    return redirect(url_for('order_view', oid=oid))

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

@app.template_filter('money')
def money(v, d=2):
    return '—' if v is None else f'{v:,.{d}f}'

@app.template_filter('chan')
def chan(v): return '亚马逊 FBA' if v == 'amazon_fba' else '自发货'

@app.template_filter('ostat')
def ostat(v): return dict(OUT_STATUS).get(v, v)

if __name__ == '__main__':
    app.run(port=int(os.environ.get('PORT', 8090)))
