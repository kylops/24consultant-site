import os, re, json, sqlite3, secrets, uuid, csv, io, urllib.request, urllib.parse, time, hashlib
import eta as ETA
import notify as NT
import dbx                                   # SQLite files or MariaDB, chosen by PORTAL_DB
from datetime import date, datetime, timedelta, timezone
import threading
from functools import wraps
from flask import (Flask, g, request, redirect, url_for, session, render_template, abort,
                   send_from_directory, flash, Response, jsonify)
from werkzeug.security import generate_password_hash, check_password_hash
from werkzeug.utils import secure_filename

DATA = os.environ.get('PORTAL_DATA', os.path.join(os.path.dirname(__file__), 'data'))
UPLOADS = os.path.join(DATA, 'uploads')
os.makedirs(UPLOADS, exist_ok=True)
DB = os.path.join(DATA, 'portal.db')          # before multi-company: everything; now only a backup of the old file
MASTER = os.path.join(DATA, 'master.db')      # users, companies, memberships, sign-in settings
COMP_DIR = os.path.join(DATA, 'companies')    # one database file per company
os.makedirs(COMP_DIR, exist_ok=True)
BASE = 'CAD'
CURRENCIES = ['CNY', 'USD', 'CAD', 'EUR']
ALLOWED = {'pdf', 'png', 'jpg', 'jpeg', 'webp', 'heic', 'gif', 'xlsx', 'xls', 'csv', 'docx'}

# ---- i18n: zh (source) / en / fr ----
from flask import has_request_context
from markupsafe import escape as _esc, Markup
LANGS = [('zh', '中文'), ('en', 'English'), ('fr', 'Français')]
_TRF = os.path.join(os.path.dirname(__file__), 'i18n.json')
TR = json.load(open(_TRF, encoding='utf-8')) if os.path.exists(_TRF) else {}

def cur_lang():
    if not has_request_context(): return 'zh'
    if 'lang' not in g:
        c = request.cookies.get('lang')
        g.lang = c if c in ('zh', 'en', 'fr') else (request.accept_languages.best_match(['zh', 'en', 'fr']) or 'zh')
    return g.lang

def _in(lang, s):
    """translate for someone else's language (emails, notifications), independent of the page language"""
    if lang == 'zh': return s
    tr_ = TR.get(s); return (tr_.get(lang) or s) if tr_ else s

def _(s):
    s = str.__str__(s) if isinstance(s, str) else s
    lg = cur_lang()
    if lg == 'zh' or not s: return s
    t = TR.get(s)
    return (t.get(lg) or s).replace("'", '’') if t else s

class N_(str):
    """A UI constant translated when shown."""
    def __str__(self): return _(str.__str__(self))
    def __html__(self): return str(_esc(_(str.__str__(self))))
    def __format__(self, spec): return format(_(str.__str__(self)), spec)

# ---- Template definition (one per customer/product type; more can be added) ----
TEMPLATES = {
    'snow-melt-mat': {
        'name': N_('融雪垫进口'),
        'steps': [
            ('order', N_('订货'), N_('货款、定金、尾款')),
            ('production', N_('生产'), N_('工厂生产与验货')),
            ('loading', N_('装柜 / 发货'), N_('货代、柜号、提单、装柜日期')),
            ('ocean', N_('海运'), N_('海上天数与运费')),
            ('customs', N_('到港清关'), N_('关税、清关费、港口费')),
            ('inland', N_('内陆转运'), N_('港口到仓库的运输')),
            ('warehouse', N_('仓库'), N_('到仓日期、仓储天数与仓储费')),
        ],
    },
}

STD_STEPS = {k: (n, h) for k, n, h in TEMPLATES['snow-melt-mat']['steps']}
PDIM = ['unit_l', 'unit_w', 'unit_h', 'unit_kg', 'ctn_qty', 'ctn_l', 'ctn_w', 'ctn_h', 'ctn_kg']
PFEE = ['fba_fee', 'fba_inbound', 'fbm_ship', 'ads_pct', 'return_pct']
PPKG = ['pkg_l', 'pkg_w', 'pkg_h', 'pkg_wt']   # the box a self-shipped (FBM) order goes out in: filled in by a person, never guessed

def all_tpls():
    out = dict(TEMPLATES)
    try:
        for r in q('SELECT * FROM tpls ORDER BY created_at'):
            out[r['key']] = dict(name=r['name'], steps=[tuple(x) for x in json.loads(r['steps'])], custom=True)
    except Exception:
        pass
    return out

def tpl(key):
    return all_tpls().get(key) or TEMPLATES['snow-melt-mat']

app = Flask(__name__)
from jinja2 import FileSystemLoader
import i18n_tpl, docs
class _I18nLoader(FileSystemLoader):
    """Wraps Chinese UI text in templates with _() at load time, so templates stay readable."""
    def get_source(self, env, name):
        src, fn, up = super().get_source(env, name)
        return i18n_tpl.transform(src, set()), fn, up
app.jinja_loader = _I18nLoader(os.path.join(os.path.dirname(os.path.abspath(__file__)), 'templates'))
app.jinja_env.globals['_'] = _
app.jinja_env.filters['tr'] = lambda v: _(v) if isinstance(v, str) else v
_HAN = re.compile('[\u4e00-\u9fff]')
_KEEP = {n for _k, n in LANGS}          # language names stay in their own language
def _finalize(v):
    """every {{ value }} that is Chinese UI text from Python (report titles, column names, account names, flash messages)
    is shown in the page language when a translation exists; anything without one is shown as it is"""
    if type(v) is str and v not in _KEEP and _HAN.search(v):
        t = _(v)
        if t != v or cur_lang() == 'zh': return t
        if ' · ' in v: return ' · '.join(_(x) for x in v.split(' · '))     # generated labels such as "销售 · SKU × 2"
        return v
    return v
app.jinja_env.finalize = _finalize

@app.context_processor
def _lang_ctx():
    return dict(lang=cur_lang(), LANGS=LANGS)

@app.route('/lang/<code>')
def set_lang(code):
    r = redirect(safe_next(request.args.get('next') or '/'))
    if code in ('zh', 'en', 'fr'): r.set_cookie('lang', code, max_age=365 * 86400, samesite='Lax', secure=request.is_secure)
    return r

kf = os.path.join(DATA, 'secret.key')
if not os.path.exists(kf):
    open(kf, 'w').write(secrets.token_hex(32)); os.chmod(kf, 0o600)
app.secret_key = open(kf).read().strip()
app.config.update(MAX_CONTENT_LENGTH=20 * 1024 * 1024, SESSION_COOKIE_HTTPONLY=True,
                  SESSION_COOKIE_SAMESITE='Lax', SESSION_COOKIE_SECURE=os.environ.get('PORTAL_INSECURE') != '1',
                  PERMANENT_SESSION_LIFETIME=60 * 60 * 24 * 30)

SCHEMA = '''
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
CREATE TABLE IF NOT EXISTS settings(k TEXT PRIMARY KEY, v TEXT);
CREATE TABLE IF NOT EXISTS warehouses(id INTEGER PRIMARY KEY, code TEXT, name TEXT, address TEXT, rent REAL, currency TEXT DEFAULT 'CAD', volume REAL,
  usable REAL DEFAULT 0.8, notes TEXT, is_test INTEGER DEFAULT 0, created_at TEXT);
CREATE TABLE IF NOT EXISTS tpls(key TEXT PRIMARY KEY, name TEXT, steps TEXT, created_at TEXT);
CREATE TABLE IF NOT EXISTS files(id INTEGER PRIMARY KEY, order_id INTEGER, step_key TEXT, kind TEXT, fn TEXT, orig TEXT, uploaded_at TEXT, extracted TEXT, uid INTEGER);
CREATE TABLE IF NOT EXISTS step_log(id INTEGER PRIMARY KEY, order_id INTEGER, step_key TEXT, field TEXT, old TEXT, new TEXT, at TEXT, uid INTEGER, src TEXT);
CREATE TABLE IF NOT EXISTS amz_tx(id INTEGER PRIMARY KEY, h TEXT UNIQUE, date TEXT, type TEXT, order_ref TEXT, sku TEXT, product_id INTEGER, qty INTEGER,
  fulfil TEXT, sales REAL, promo REAL, fees REAL, other REAL, tax REAL, total REAL, descr TEXT, batch TEXT, created_at TEXT);
CREATE TABLE IF NOT EXISTS analyses(id INTEGER PRIMARY KEY, title TEXT UNIQUE, brand TEXT, date TEXT, summary TEXT, link TEXT, params TEXT);
'''

MASTER_SCHEMA = '''
CREATE TABLE IF NOT EXISTS users(id INTEGER PRIMARY KEY, username TEXT UNIQUE, pw_hash TEXT, role TEXT DEFAULT 'admin', setup_token TEXT, setup_expires REAL,
  last_login TEXT, partner_id INTEGER, google_sub TEXT, google_email TEXT, is_test INTEGER DEFAULT 0, company_id INTEGER);
CREATE TABLE IF NOT EXISTS settings(k TEXT PRIMARY KEY, v TEXT);
CREATE TABLE IF NOT EXISTS companies(id INTEGER PRIMARY KEY, name TEXT, slug TEXT, is_test INTEGER DEFAULT 0, created_at TEXT);
CREATE TABLE IF NOT EXISTS inquiries(id INTEGER PRIMARY KEY, kind TEXT, name TEXT, email TEXT, phone TEXT, company TEXT, role TEXT, message TEXT, lang TEXT, cv_fn TEXT, cv_orig TEXT, ip TEXT, at TEXT, status TEXT DEFAULT 'new');
CREATE TABLE IF NOT EXISTS memberships(user_id INTEGER, company_id INTEGER, PRIMARY KEY(user_id, company_id));
CREATE TABLE IF NOT EXISTS passkeys(id INTEGER PRIMARY KEY, user_id INTEGER, cred_id TEXT UNIQUE, pem TEXT, alg INTEGER, sign_count INTEGER DEFAULT 0, name TEXT, created_at TEXT, last_used TEXT);
CREATE TABLE IF NOT EXISTS imp_log(id INTEGER PRIMARY KEY, admin_id INTEGER, user_id INTEGER, started_at TEXT, ended_at TEXT, ip TEXT);
CREATE TABLE IF NOT EXISTS devices(user_id INTEGER, dv TEXT, ua TEXT, ip TEXT, first_seen TEXT, last_seen TEXT, PRIMARY KEY(user_id, dv));
CREATE TABLE IF NOT EXISTS todos(id INTEGER PRIMARY KEY, company_id INTEGER, user_id INTEGER, role TEXT, kind TEXT, ref TEXT, title TEXT, body TEXT, link TEXT, due TEXT,
  created_at TEXT, created_by INTEGER, done_at TEXT, done_by INTEGER, auto INTEGER DEFAULT 0);
'''

def comp_path(cid): return os.path.join(COMP_DIR, f'{int(cid)}.db')

def init_company_db(path):
    c = dbx.connect(path); c.executescript(SCHEMA)
    c.executescript('''CREATE TABLE IF NOT EXISTS wh_transfers(id INTEGER PRIMARY KEY, date TEXT, from_loc TEXT, to_loc TEXT, notes TEXT, created_by INTEGER, created_at TEXT);
        CREATE TABLE IF NOT EXISTS wh_transfer_lines(id INTEGER PRIMARY KEY, transfer_id INTEGER, product_id INTEGER, qty INTEGER);
        CREATE TABLE IF NOT EXISTS wh_transfer_costs(id INTEGER PRIMARY KEY, transfer_id INTEGER, kind TEXT, label TEXT, vendor TEXT, amount REAL, currency TEXT);
        CREATE TABLE IF NOT EXISTS wh_vendors(id INTEGER PRIMARY KEY, name TEXT UNIQUE, last_used TEXT);
        CREATE TABLE IF NOT EXISTS wh_vendor_use(user_id INTEGER, vendor_id INTEGER, last_used TEXT, PRIMARY KEY(user_id, vendor_id));''')
    wc = {r[1] for r in c.execute('PRAGMA table_info(warehouses)')}
    for col, typ in (('lat', 'REAL'), ('lng', 'REAL'), ('photo', 'TEXT'), ('dim_l', 'REAL'), ('dim_w', 'REAL'), ('dim_h', 'REAL'), ('site_url', 'TEXT'), ('sizes', 'TEXT'), ('phone', 'TEXT'), ('hours', 'TEXT')):
        if wc and col not in wc: c.execute(f'ALTER TABLE warehouses ADD COLUMN {col} {typ}')
    pc = {r[1] for r in c.execute('PRAGMA table_info(products)')}
    if 'reorder_point' not in pc: c.execute('ALTER TABLE products ADD COLUMN reorder_point INTEGER')
    if 'supplier_id' not in pc: c.execute('ALTER TABLE products ADD COLUMN supplier_id INTEGER')
    if 'amz_cat' not in pc: c.execute('ALTER TABLE products ADD COLUMN amz_cat TEXT')
    oc = {r[1] for r in c.execute('PRAGMA table_info(orders)')}
    for col, typ in (('supplier_id', 'INTEGER'), ('forwarder_id', 'INTEGER'), ('alloc', "TEXT DEFAULT 'value'")):
        if col not in oc: c.execute(f'ALTER TABLE orders ADD COLUMN {col} {typ}')
    mc = {r[1] for r in c.execute('PRAGMA table_info(moves)')}
    if 'partner_id' not in mc: c.execute('ALTER TABLE moves ADD COLUMN partner_id INTEGER')
    for tb in ('partners', 'products', 'orders', 'moves', 'analyses'):
        tc = {r[1] for r in c.execute(f'PRAGMA table_info({tb})')}
        if 'is_test' not in tc: c.execute(f'ALTER TABLE {tb} ADD COLUMN is_test INTEGER DEFAULT 0')
    for tb, cols_ in (('steps', (('plan_start', 'TEXT'), ('plan_end', 'TEXT'), ('confirmed', 'INTEGER DEFAULT 0'))),
                      ('orders', (('contract_no', 'TEXT'), ('warehouse_id', 'INTEGER'), ('lane', 'TEXT'))),
                      ('products', tuple((k, 'REAL') for k in PDIM + PFEE + PPKG) + (('amazon_sku', 'TEXT'), ('warehouse_id', 'INTEGER'), ('pkg_dunit', "TEXT DEFAULT 'in'"), ('pkg_wunit', "TEXT DEFAULT 'lb'"))),
                      ('warehouses', (('start_date', 'TEXT'), ('promo_pct', 'REAL'), ('promo_months', 'INTEGER'), ('admin_fee', 'REAL')))):
        have_ = {r[1] for r in c.execute(f'PRAGMA table_info({tb})')}
        for col, typ in cols_:
            if col not in have_: c.execute(f'ALTER TABLE {tb} ADD COLUMN {col} {typ}')
    c.commit(); c.close()

def init_master():
    first = not dbx.exists(MASTER)
    c = dbx.connect(MASTER); c.executescript(MASTER_SCHEMA)
    uc = {r[1] for r in c.execute('PRAGMA table_info(users)')}
    if 'company_id' not in uc: c.execute('ALTER TABLE users ADD COLUMN company_id INTEGER')
    for col, typ in (('notify_email', 'TEXT'), ('phone', 'TEXT'), ('wechat_key', 'TEXT'), ('notify_ch', "TEXT DEFAULT 'email,sms,wechat'"), ('phone_ok', 'INTEGER DEFAULT 0'), ('display_name', 'TEXT'), ('perms', 'TEXT'), ('pk_ask', 'INTEGER DEFAULT 0'), ('pk_next', 'TEXT'), ('lang', 'TEXT'), ('avatar', 'TEXT')):
        if col not in uc: c.execute(f'ALTER TABLE users ADD COLUMN {col} {typ}')
    tc = {r[1] for r in c.execute('PRAGMA table_info(todos)')}
    for col, typ in (('urgent', 'INTEGER DEFAULT 0'), ('notify_back', 'INTEGER DEFAULT 0'), ('order_id', 'INTEGER')):
        if tc and col not in tc: c.execute(f'ALTER TABLE todos ADD COLUMN {col} {typ}')
    kc = {r[1] for r in c.execute('PRAGMA table_info(passkeys)')}
    if kc and 'dv' not in kc: c.execute('ALTER TABLE passkeys ADD COLUMN dv TEXT')
    cc = {r[1] for r in c.execute('PRAGMA table_info(companies)')}
    if cc and 'profile' not in cc: c.execute('ALTER TABLE companies ADD COLUMN profile TEXT')
    c.commit()
    if first and os.path.exists(DB):
        # one-time move from the single-database layout: old file becomes company 1, users move to the master
        old = sqlite3.connect(DB); old.row_factory = sqlite3.Row
        have = {r[0] for r in old.execute("SELECT name FROM sqlite_master WHERE type='table'")}
        if 'users' in have:
            ucols = [r[1] for r in old.execute('PRAGMA table_info(users)')]
            for r in old.execute('SELECT * FROM users'):
                d = {k: r[k] for k in ucols if k in ('id', 'username', 'pw_hash', 'role', 'setup_token', 'setup_expires', 'last_login', 'partner_id', 'google_sub', 'google_email', 'is_test')}
                c.execute('INSERT OR IGNORE INTO users(' + ','.join(d) + ') VALUES(' + ','.join('?' * len(d)) + ')', list(d.values()))
        if 'settings' in have:
            for r in old.execute("SELECT * FROM settings WHERE k LIKE 'google%'"): c.execute('INSERT OR REPLACE INTO settings VALUES(?,?)', (r['k'], r['v']))
        old.close()
        import shutil
        shutil.copy(DB, comp_path(1)); os.replace(DB, DB + '.premulti')
        d = sqlite3.connect(comp_path(1))
        d.execute('DROP TABLE IF EXISTS users'); d.execute("DELETE FROM settings WHERE k LIKE 'google%'"); d.commit(); d.close()
        c.execute("INSERT OR IGNORE INTO companies(id,name,slug,created_at) VALUES(1,'24 Consultant','24-consultant',?)", (datetime.now().isoformat(timespec='seconds'),))
        for r in c.execute('SELECT id, role, partner_id FROM users').fetchall():
            if r[1] in ('partner_admin', 'partner_user'): c.execute('UPDATE users SET company_id=1 WHERE id=?', (r[0],))
            else: c.execute('INSERT OR IGNORE INTO memberships VALUES(?,1)', (r[0],))
        c.execute("UPDATE users SET role='super' WHERE username='kyle@24consultant.ca'")
        c.commit()
    if not c.execute('SELECT 1 FROM companies').fetchone():
        c.execute("INSERT INTO companies(id,name,slug,created_at) VALUES(1,'24 Consultant','24-consultant',?)", (datetime.now().isoformat(timespec='seconds'),)); c.commit()
    c.execute("UPDATE users SET role='operator' WHERE role='user'")
    c.commit(); c.close()

init_master()
_inited = set()

# master DB (people and companies) and company DB (all business data) are separate connections
def mdb():
    if 'mdb' not in g:
        g.mdb = dbx.connect(MASTER); g.mdb.row_factory = sqlite3.Row
    return g.mdb

def cur_cid():
    if 'cid' not in g:
        g.cid = session.get('cid') if has_request_context() else None
    return g.cid

def db():
    if 'db' not in g:
        cid = cur_cid()
        if not cid: abort(403)
        p = comp_path(cid)
        if cid not in _inited: init_company_db(p); _inited.add(cid)
        g.db = dbx.connect(p); g.db.row_factory = sqlite3.Row
        g.db.execute('PRAGMA foreign_keys=ON')
    return g.db

@app.teardown_appcontext
def close_db(_):
    for k in ('db', 'mdb'):
        d = g.pop(k, None)
        if d: d.close()

# ---- helpers ----
def mq(sql, *a): return mdb().execute(sql, a).fetchall()
def mq1(sql, *a): return mdb().execute(sql, a).fetchone()
def mex(sql, *a):
    cur = mdb().execute(sql, a); mdb().commit(); return cur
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
    if request.endpoint in ('web_form', 'web_jobs'): return
    if request.method == 'POST' and request.endpoint != 'apple_cb':
        if not secrets.compare_digest(request.form.get('_csrf', ''), session.get('_csrf', 'x')):
            abort(400, 'CSRF')
    open_eps = {'login', 'login_phone', 'sms_start', 'sms_firebase', 'pk_login_options', 'pk_login_verify', 'setup_link', 'google_start', 'google_cb', 'apple_start', 'apple_cb', 'static', 'set_lang'}
    if request.endpoint in open_eps: return
    if not session.get('uid'):
        return redirect(url_for('login', next=request.path))
    u = me()
    if not u:
        session.clear(); return redirect(url_for('login'))
    if request.endpoint == 'imp_exit': return
    if session.get('imp_from') and request.endpoint in IMP_BLOCKED: abort(403)   # never change someone else's sign-in while viewing as them
    mine = [c['id'] for c in my_companies(u)]
    if not mine:
        if request.endpoint in ('logout', 'password', 'my_notify', 'pk_reg_options', 'pk_reg_verify', 'pk_delete', 'set_lang', 'static'): return
        return render_template('nocompany.html'), 403
    if session.get('cid') not in mine: session['cid'] = mine[0]
    g.cid = session['cid']
    if u['role'] in PARTNER_ROLES:
        if request.endpoint not in PARTNER_EPS:
            if request.method == 'POST': abort(403)
            return redirect(url_for('partner_home'))
    elif u['role'] not in ('admin', 'super') and request.endpoint in ADMIN_EPS:
        abort(403)
    if request.endpoint in SUPER_EPS and u['role'] != 'super': abort(403)

ROLES = [('super', N_('超级管理员')), ('admin', N_('公司管理员')), ('executive', N_('公司高管（CEO）')), ('finance', N_('财务 / 会计')),
         ('operator', N_('员工（运营）')), ('buyer', N_('采购与物流专员')), ('partner_admin', N_('伙伴管理员')), ('partner_user', N_('伙伴员工'))]
ROLE_DESC = {'super': N_('所有公司、所有功能'), 'admin': N_('本公司所有功能，包括用户和权限'), 'executive': N_('能看到所有业务和财务，只看不改'),
             'finance': N_('管成本、收据、价格和财务报表；业务只看'), 'operator': N_('管批次、库存、产品；看不到成本和利润'),
             'buyer': N_('管订货、物流、费用和收据；看不到售价利润'), 'partner_admin': N_('只进伙伴门户，可管理自己团队'), 'partner_user': N_('只进伙伴门户')}
PARTNER_ROLES = ('partner_admin', 'partner_user')
# Amazon-style permissions: each module is 0 none / 1 view / 2 edit. The role sets the defaults; an admin can adjust one person.
PERM_MODS = [('ops', N_('批次与物流'), N_('进货批次、时间线、仓库、出库')), ('inv', N_('库存与产品'), N_('库存数量、产品资料、伙伴')),
             ('cost', N_('采购成本与收据'), N_('工厂货款、运费、关税、收据、汇率')), ('fin', N_('价格、利润与财务'), N_('售价、毛利、亚马逊利润、财务分析')),
             ('amz', N_('亚马逊连接'), N_('卖家和广告 API 密钥')), ('users', N_('用户与权限'), N_('添加用户、改身份和权限、导入数据'))]
PERM_LV = [(0, N_('无')), (1, N_('查看')), (2, N_('编辑'))]
ROLE_PERMS = {'super': dict(ops=2, inv=2, cost=2, fin=2, amz=2, users=2), 'admin': dict(ops=2, inv=2, cost=2, fin=2, amz=2, users=2),
              'executive': dict(ops=1, inv=1, cost=1, fin=1, amz=0, users=0), 'finance': dict(ops=1, inv=1, cost=2, fin=2, amz=0, users=0),
              'operator': dict(ops=2, inv=2, cost=0, fin=0, amz=0, users=0), 'buyer': dict(ops=2, inv=2, cost=2, fin=0, amz=0, users=0)}
MOD_RANK = {'ops': 0, 'inv': 1, 'cost': 2, 'fin': 3, 'amz': 4, 'users': 5}

def perms_of(u):
    if not u: return {}
    base = dict(ROLE_PERMS.get(u['role'], {}))
    if u['role'] in ('super', 'admin'): return base          # admins always keep everything, so nobody can lock the company out
    try: extra = json.loads(u['perms'] or '{}') if 'perms' in u.keys() else {}
    except Exception: extra = {}
    for k, v in extra.items():
        if k in base and k != 'users' and v in (0, 1, 2): base[k] = v
    return base

def perm(mod):
    try: u = me()
    except Exception: return 0
    return perms_of(u).get(mod, 0)

# personal pages anyone signed in may post to, whatever their module rights
PERSONAL_EPS = {'pk_later', 'my_account', 'avatar_file', 'logout', 'password', 'my_notify', 'pk_reg_options', 'pk_reg_verify', 'pk_delete', 'set_lang', 'company_switch', 'imp_exit',
                'todos', 'notify_test', 'static'}
PARTNER_EPS = {'partner_home', 'partner_team', 'pk_later', 'my_account', 'avatar_file', 'logout', 'password', 'my_notify', 'pk_reg_options', 'pk_reg_verify', 'pk_delete', 'set_lang', 'static'}
ADMIN_EPS = {'users', 'data_import', 'test_data'}
IMP_BLOCKED = {'password', 'my_account', 'pk_reg_options', 'pk_reg_verify', 'pk_delete', 'imp_start'}
SUPER_EPS = {'login_settings', 'companies'}
STAFF_ROLES = ('super', 'admin', 'executive', 'finance', 'operator', 'buyer')

def me():
    if 'me' not in g:
        g.me = mq1('SELECT * FROM users WHERE id=?', session.get('uid')) if session.get('uid') else None
    return g.me

@app.context_processor
def inject_me():
    u = me() if session.get('uid') else None
    cs = my_companies(u) if u else []
    def qdata():
        return dict(sups=partners_of('supplier'), steps=[(k, str.__str__(n)) for k, (n, h) in STD_STEPS.items()])
    ntodo = 0; nopk = False
    try:
        if u and session.get('cid') and u['role'] not in PARTNER_ROLES:
            cid = session['cid']
            if time.time() - _synced.get(cid, 0) > 300: todo_sync(mdb(), db(), cid); _synced[cid] = time.time()
            ntodo = len(my_todos(u, cid))
        if u and request.endpoint == 'dashboard': nopk = not mq1('SELECT 1 FROM passkeys WHERE user_id=?', u['id'])
    except Exception as e_: app.logger.warning('todo count failed: %s', e_)
    # passkey nudge: right after the first sign-in, again 2 weeks after "later", then once more 6 months on, then never
    pkask = False
    try:
        if u and request.method == 'GET' and not session.get('imp_from') and session.get('mfa_ok') and request.endpoint not in ('my_notify', 'login', 'setup_link', 'password', 'mfa_verify', 'pw_renew', 'login_phone') \
                and (u['pk_ask'] or 0) < 3 and (not u['pk_next'] or u['pk_next'] <= date.today().isoformat()) \
                and not mq1('SELECT 1 FROM passkeys WHERE user_id=?', u['id']):
            pkask = True
    except Exception: pass
    imp_by = mq1('SELECT id, username, display_name FROM users WHERE id=?', session['imp_from']) if u and session.get('imp_from') else None
    ep_ = request.endpoint
    ro = bool(u and u['role'] not in PARTNER_ROLES and ep_ in RO_PAGES and perms_of(u).get(write_mod(ep_), 0) < 2)
    return dict(ro=ro, pkask=pkask, imp_by=imp_by, can_view_as=can_view_as, can_edit_perm=can_edit_perm, role_choices=role_choices, perms_of=perms_of, P=perms_of(u) if u else {}, PERM_MODS=PERM_MODS,
                PERM_LV=PERM_LV, ROLE_PERMS=ROLE_PERMS, ROLE_DESC=ROLE_DESC, guide_roles={r for d in DOCS for r in d['roles']}, DOC_LANGS=DOC_LANGS, ntodo=ntodo, nopk=nopk, fin=can_fin() if u else False, cv=can_cost() if u else False, qdata=qdata, me=u, ROLEN=dict(ROLES), my_cos=cs, cur_co=next((c for c in cs if c['id'] == session.get('cid')), cs[0] if cs else None))

@app.after_request
def headers(r):
    r.headers['X-Frame-Options'] = 'DENY'; r.headers['X-Content-Type-Options'] = 'nosniff'
    r.headers['Referrer-Policy'] = 'same-origin'; r.headers['X-Robots-Tag'] = 'noindex, nofollow'
    r.headers['Cache-Control'] = 'no-store'
    if g.get('set_dv'): r.set_cookie('dv', g.set_dv, max_age=400 * 86400, httponly=True, secure=app.config['SESSION_COOKIE_SECURE'], samesite='Lax')
    if g.get('set_lang'): r.set_cookie('lang', g.set_lang, max_age=365 * 86400, samesite='Lax', secure=request.is_secure)
    try:
        if r.mimetype == 'text/html' and not r.direct_passthrough and has_request_context() and cur_lang() != 'zh':
            r.set_data(_latin_spacing(r.get_data(as_text=True)))
    except Exception as e_: app.logger.warning('spacing fix failed: %s', e_)
    return r

# Translated fragments are glued together in templates; in English / French that can drop the space between words
# ("votrePrévu", "Production :6 jours"). Fix it in visible text only, never inside tags, scripts or styles.
_SP_WORDS = r'(?:your|our|the|of|by|in|on|at|to|from|until|before|after|and|or|votre|vos|notre|le|la|les|de|du|des|à|au|aux|et|ou|jusqu’au|avant|après|dès|par|pour|sur|dans|env\.)'
_SP_RX = [(re.compile(r'(?<![\w’\'])(' + _SP_WORDS + r')(?=[A-ZÀ-Ý0-9$])'), r'\1 '),
          (re.compile(r'(\d)(days?|jours?|units?|unités?|pcs|months?|mois)\b'), r'\1 \2'),
          (re.compile(r'([A-Za-zÀ-ÿ\)]) :(?=[^\s/])'), r'\1 : '),            # French: "Production :6" -> "Production : 6"
          (re.compile(r'([A-Za-zÀ-ÿ\)]):(?=[A-Za-zÀ-ÿ0-9])'), r'\1: ')]       # English: "Bottleneck:Inland" -> "Bottleneck: Inland"
def _latin_spacing(html):
    out = []; pos_ = 0
    for m in re.finditer(r'<(script|style|textarea|pre)\b.*?</\1>|<[^>]+>', html, re.S | re.I):
        txt = html[pos_:m.start()]
        if txt.strip() and not txt.lstrip().startswith('http'):
            for rx, rep in _SP_RX:
                if 'http' in txt or '://' in txt: break
                txt = rx.sub(rep, txt)
        out.append(txt); out.append(m.group(0)); pos_ = m.end()
    out.append(html[pos_:])
    return ''.join(out)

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
def step_state(s, done, today=None):
    """Planned vs actual for one step: returns (code, days, text). code in ok/late/early/overdue/due/plan/none."""
    today = today or date.today().isoformat()
    if not s: return ('none', None, '')
    pe, ps, ae, as_ = s['plan_end'], s['plan_start'], s['end_date'], s['start_date']
    if ae and pe:
        d = days_between(pe, ae)
        if d > 0: return ('late', d, _('晚了 {n} 天').format(n=d))
        if d < 0: return ('early', -d, _('提前 {n} 天').format(n=-d))
        return ('ok', 0, _('按时'))
    if done: return ('ok', None, _('已完成'))
    if pe and today > pe: return ('overdue', days_between(pe, today), _('已超过预计 {n} 天').format(n=days_between(pe, today)))
    if ps and not as_ and today > ps: return ('overdue', days_between(ps, today), _('预计 {d} 开始，还没开始').format(d=ps))
    if as_ and ps and as_ > ps and not ae: return ('late', days_between(ps, as_), _('晚开始 {n} 天').format(n=days_between(ps, as_)))
    if pe:
        left = days_between(today, pe)
        return ('due', left, _('还有 {n} 天').format(n=left)) if left <= 7 else ('plan', left, _('预计 {d}').format(d=pe))
    return ('none', None, '')

def refbar(ref, key, bar, pos):
    i_ = ref and ref['steps'].get(key)
    if not i_ or i_.get('actual') or not i_.get('e50'): return None
    b = bar(i_['s50'].isoformat(), i_['e50'].isoformat())
    b.update(hi=i_['e80'].isoformat(), w80=max(pos(i_['e80'].isoformat()) - pos(i_['e50'].isoformat()), 0),
             reasons=[(_(n), v) for n, v in i_['reasons']], note=_(i_['note']) if i_.get('note') else '')
    return b

def eta_events():
    try: return json.loads(setting('eta_events', '[]'))
    except Exception: return []

def _done_steps(conn, exclude_id=None):
    """completed steps with real dates -> residual ratios per step (actual / seasonal-model prediction)"""
    out = {}
    try:
        rs = conn.execute('SELECT st.key k, st.start_date a, st.end_date b, o.lane l FROM steps st JOIN orders o ON o.id=st.order_id '
                          'WHERE st.done=1 AND st.start_date IS NOT NULL AND st.end_date IS NOT NULL AND COALESCE(o.is_test,0)=0 AND o.id<>?', (exclude_id or -1,)).fetchall()
    except Exception: return out
    for r in rs:
        try: x = ETA.residual(r['l'], r['k'], date.fromisoformat(r['a']), date.fromisoformat(r['b']))
        except Exception: x = None
        if x: out.setdefault(r['k'], []).append(x)
    return out

def eta_hist(exclude_id):
    return _done_steps(db(), exclude_id)

def eta_calibrate():
    """Weekly global calibration: pool the residual ratios of every company's completed steps (only aggregated numbers are stored,
    no company can see another company's orders) and save them in the master settings."""
    pool = {}
    for c in mq('SELECT id FROM companies WHERE COALESCE(is_test,0)=0'):
        p = comp_path(c['id'])
        if not dbx.exists(p): continue
        conn = dbx.connect(p); conn.row_factory = sqlite3.Row
        try:
            for k, v in _done_steps(conn).items(): pool.setdefault(k, []).extend(v)
        finally: conn.close()
    prior = {k: [round(sum(v) / len(v), 4), len(v)] for k, v in pool.items() if v}
    mex("INSERT INTO settings(k,v) VALUES('eta_prior',?) ON CONFLICT(k) DO UPDATE SET v=excluded.v", json.dumps(dict(at=date.today().isoformat(), prior=prior)))
    return prior

def eta_prior():
    try: d = json.loads(gsetting('eta_prior') or '{}')
    except Exception: d = {}
    if not d.get('at') or (date.today() - date.fromisoformat(d['at'])).days >= 7:   # weekly refresh, lazily on first view
        try: return {k: tuple(v) for k, v in eta_calibrate().items()}
        except Exception as e_: app.logger.warning('eta calibrate failed: %s', e_)
    return {k: tuple(v) for k, v in (d.get('prior') or {}).items()}

def compute(order):
    tpl_ = tpl(order['template'])
    steps = {s['key']: s for s in q('SELECT * FROM steps WHERE order_id=?', order['id'])}
    costs = q('SELECT * FROM costs WHERE order_id=? ORDER BY date, id', order['id'])
    outs = q('SELECT * FROM outbound WHERE order_id=? ORDER BY date DESC, id DESC', order['id'])
    files = q('SELECT * FROM files WHERE order_id=? ORDER BY id', order['id'])
    logs = q('SELECT * FROM step_log WHERE order_id=? ORDER BY id', order['id'])
    rows, total, missing = [], 0.0, False
    cur_step = None
    for key, name, hint in tpl_['steps']:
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
        rows.append(dict(key=key, name=name, hint=hint, s=s, costs=sc, sub=sub, days=days, done=done, state=step_state(s, done),
                         files=[f for f in files if f['step_key'] == key], log=[l for l in logs if l['step_key'] == key]))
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
    brk['goods'] += sum(r['sub'] for r in rows if r['key'] not in STD_STEPS)
    orig = {g: {} for g in list(grp) + ['total']}
    for r in rows:
        g_ = next((g for g, ks in grp.items() if r['key'] in ks), 'goods')
        for x in r['costs']:
            if x['currency'] != BASE:
                for gg in (g_, 'total'): orig[gg][x['currency']] = orig[gg].get(x['currency'], 0.0) + (x['amount'] or 0)
    lead_days = None
    if order['order_date'] and wh and wh['start_date']:
        lead_days = days_between(order['order_date'], wh['start_date'])
    # arrival: actual, else the latest plan; compare with the first plan ever recorded
    arr_key = next((k for k in ('warehouse', 'inland', 'customs', 'ocean') if k in steps), None)
    arrival = arr_plan = arr_first = None
    if arr_key:
        st_ = steps[arr_key]
        fld = 'plan_start' if arr_key == 'warehouse' else 'plan_end'
        arrival = st_['start_date'] if arr_key == 'warehouse' else st_['end_date']
        arr_plan = st_[fld]
        first = next((l['old'] for l in logs if l['step_key'] == arr_key and l['field'] == fld and l['old']), None)
        arr_first = first or arr_plan
    arr_slip = days_between(arr_first, arrival or arr_plan) if arr_first and (arrival or arr_plan) else None
    # timeline bars
    try: ref = ETA.estimate(rows, order, events=eta_events(), hist=eta_hist(order['id']), prior=eta_prior())
    except Exception as e_: app.logger.warning('eta failed: %s', e_); ref = None
    refd = [i_[k_].isoformat() for i_ in (ref['steps'].values() if ref else []) if i_ and not i_.get('actual') for k_ in ('s50', 'e80') if i_.get(k_)]
    pts = [order['order_date']] + refd + [v for r in rows if r['s'] for v in (r['s']['plan_start'], r['s']['plan_end'], r['s']['start_date'], r['s']['end_date'])]
    pts = sorted(p for p in pts if p)
    tl = None
    if True:
        today_ = date.today()
        d0 = (date.fromisoformat(pts[0]) if pts else today_) - timedelta(days=3); d1 = (date.fromisoformat(pts[-1]) if pts else today_) + timedelta(days=3)
        if (d1 - d0).days < 45: d1 = d0 + timedelta(days=45)       # nothing filled in yet: still draw an empty chart with the axis
        span = max((d1 - d0).days, 1); t0 = d0.isoformat()
        pos = lambda s_: (date.fromisoformat(s_) - d0).days / span * 100
        def bar(a_, b_):
            if not a_ and not b_: return None
            a_ = a_ or b_; b_ = b_ or a_
            return dict(l=pos(a_), w=max(pos(b_) - pos(a_), 0.9), a=a_, b=b_, d=days_between(a_, b_))
        tdy = date.today().isoformat()
        step_ = 7 if span <= 120 else 14 if span <= 240 else 30
        ticks, cur_ = [], d0
        while cur_ <= d1:
            ticks.append(dict(p=(cur_ - d0).days / span * 100, label=cur_.strftime('%m-%d'), month=(cur_.day <= 7), m=cur_.strftime('%Y-%m')))
            cur_ += timedelta(days=step_)
        months, cm = [], date(d0.year, d0.month, 1)
        while cm <= d1:
            nm = date(cm.year + (cm.month == 12), cm.month % 12 + 1, 1)
            l_, r_ = max(cm, d0), min(nm, d1)
            months.append(dict(l=(l_ - d0).days / span * 100, w=(r_ - l_).days / span * 100, label=cm.strftime('%Y-%m')))
            cm = nm
        tl = dict(start=d0.isoformat(), end=d1.isoformat(), ticks=ticks, months=months,
                  today=(pos(tdy) if d0.isoformat() <= tdy <= d1.isoformat() else None), today_label=tdy,
                  rows=[dict(name=r['name'], key=r['key'], state=r['state'], done=r['done'],
                             plan=bar(r['s']['plan_start'], r['s']['plan_end']) if r['s'] else None,
                             act=bar(r['s']['start_date'], r['s']['end_date'] or (tdy if r['s']['start_date'] and not r['done'] else None)) if r['s'] else None,
                             ongoing=bool(r['s'] and r['s']['start_date'] and not r['s']['end_date'] and not r['done']),
                             empty=not (r['s'] and any(r['s'][k_] for k_ in ('plan_start', 'plan_end', 'start_date', 'end_date'))),
                             ref=refbar(ref, r['key'], bar, pos)) for r in rows])
    issues = [(r, r['state']) for r in rows if r['state'][0] in ('late', 'overdue')]
    if tl:
        try: tl.update(smart_timeline(order, rows, ref, tl, lines, arr_first or arr_plan, arrival, received))
        except Exception as e_: app.logger.warning('smart timeline failed: %s', e_)
    return dict(ref=ref, order=order, rows=rows, total=total, unit=(total / qty if qty else None), missing=missing, lines=lines, qty=qty, brk=brk,
                cur_step=cur_step, outs=outs, sent=sent, stock=(qty - sent) if received else 0, files=files,
                received=received, contract=contract, lead_days=lead_days, arrival=arrival, arr_plan=arr_plan, arr_first=arr_first, arr_slip=arr_slip,
                tl=tl, issues=issues, orig=orig,
                transit_days=sum(r['days'] or 0 for r in rows if r['key'] in ('production', 'loading', 'ocean', 'customs', 'inland', 'warehouse')))

def smart_timeline(order, rows, ref, tl, lines, plan_arrival, arrival, received):
    """The one-line answer (when will it arrive, how sure, how late), the delay each step adds,
    the bottleneck, holiday bands, and stock-out risk per SKU."""
    today = date.today(); tdy = today.isoformat()
    d0, d1 = date.fromisoformat(tl['start']), date.fromisoformat(tl['end']); span = max((d1 - d0).days, 1)
    pos = lambda d: (d - d0).days / span * 100
    R = (ref or {}).get('steps') or {}
    eta50 = (ref or {}).get('eta50'); eta80 = (ref or {}).get('eta80')
    eta = date.fromisoformat(arrival) if arrival else (eta50 or (date.fromisoformat(plan_arrival) if plan_arrival else None))
    # per step: forecast end and slip against the plan
    steps, prev_slip = [], 0
    for r, tr in zip(rows, tl['rows']):
        s = dict(r['s']) if r['s'] else {}
        if r['done'] and s.get('end_date'): fc = s['end_date']; kind = 'actual'
        elif R.get(r['key']) and R[r['key']].get('e50') and not R[r['key']].get('actual'): fc = R[r['key']]['e50'].isoformat(); kind = 'forecast'
        else: fc = s.get('end_date') or s.get('plan_end'); kind = 'plan'
        pe = s.get('plan_end')
        slip = days_between(pe, fc) if pe and fc else None
        own = (slip - prev_slip) if slip is not None else None      # delay this step adds on top of earlier ones
        if slip is not None: prev_slip = slip
        st = 'done' if r['done'] else ('now' if s.get('start_date') else 'next')
        days_in = days_between(s['start_date'], tdy) if st == 'now' and s.get('start_date') else None
        exp = None
        if st == 'now' and R.get(r['key']) and R[r['key']].get('e50') and s.get('start_date'): exp = days_between(s['start_date'], R[r['key']]['e50'].isoformat())
        elif st == 'now' and s.get('plan_start') and s.get('plan_end'): exp = days_between(s['plan_start'], s['plan_end'])
        start = s.get('start_date') or s.get('plan_start') or (R[r['key']]['s50'].isoformat() if R.get(r['key']) and R[r['key']].get('s50') else None)
        tr.update(fc=fc, fc_kind=kind, slip=slip, own=own, status=st, days_in=days_in, exp=exp, start=start)
        steps.append(tr)
    open_ = [t for t in steps if t['status'] != 'done' and t['own'] and t['own'] > 0]
    neck = max(open_, key=lambda t: t['own'])['key'] if open_ else None
    for t in steps: t['neck'] = t['key'] == neck
    cur = next((t for t in steps if t['status'] == 'now'), None) or next((t for t in steps if t['status'] == 'next'), None)
    slip_total = days_between(plan_arrival, eta.isoformat()) if (plan_arrival and eta) else None
    head = dict(eta=eta.isoformat() if eta else None, eta80=eta80.isoformat() if eta80 and not arrival else None, arrived=bool(arrival and received),
                plan=plan_arrival, slip=slip_total, left=(eta - today).days if eta else None,
                cur=cur['name'] if cur else None, cur_in=cur['days_in'] if cur else None, cur_exp=cur['exp'] if cur else None, neck=next((t['name'] for t in steps if t['neck']), None))
    # holiday / seasonal bands from the same calendar the estimate uses
    bands = []
    ORIG, SEA = ('order', 'production', 'loading'), ('loading', 'ocean')
    DEST = ('customs', 'inland', 'warehouse')
    def band(a, b, label, rows, kind='hol', top=True):
        if b >= d0 and a <= d1:
            a_, b_ = max(a, d0), min(b, d1)
            bands.append(dict(l=pos(a_), w=max(pos(b_ + timedelta(days=1)) - pos(a_), 0.35), label=label, rows=rows, kind=kind, top=top,
                              tip='%s：%s → %s' % (label, a, b)))
    for c in ETA.CNY:
        c = date.fromisoformat(c); band(c - timedelta(days=7), c + timedelta(days=21), _('春节停工'), ORIG + ('ocean',))
    lane = ETA.LANES.get(order['lane'] if 'lane' in order.keys() and order['lane'] in ETA.LANES else ETA.DEFAULT_LANE)
    dest = lane.get('dest', 'QC')
    for s_, e_, n_ in ETA.holidays_between('CN', d0, d1):
        if n_ != '春节法定假': band(s_, e_, _('国内') + ' · ' + _(n_), ORIG, top=(e_ - s_).days >= 2)
    for s_, e_, n_ in ETA.holidays_between(dest, d0, d1):
        zh_, _sp, en_ = n_.partition(' ')               # destination names are stored as "中文 English"
        band(s_, e_, (n_ if cur_lang() == 'zh' else (en_ if _sp and not re.search(r'[一-鿿]', en_) else _(n_))), DEST, 'dhol', top=False)
    for y in range(d0.year - 1, d1.year + 1):       # seasons that slow things down (lighter shading)
        band(date(y, 7, 1), date(y, 10, 15), _('台风季'), SEA, 'sea', top=False)
        band(date(y, 8, 15), date(y, 10, 31), _('旺季港口拥堵'), ('ocean', 'customs'), 'sea', top=False)
        band(date(y, 12, 1), date(y + 1, 3, 15), _('冬季暴雪 / 极寒'), ('inland',), 'sea', top=False)
        band(date(y, 12, 24), date(y + 1, 1, 2), _('年终假期减班'), DEST, 'hol', top=True)
    # stock-out risk: will each SKU run out before this batch arrives?
    risk = []
    if eta and not received and lines:
        pm = {p['id']: p for p in all_products()}
        avail = eta + timedelta(days=3)          # unpacked and sellable a few days after reaching the warehouse
        for l in lines:
            l = dict(l); p = pm.get(l.get('product_id'))
            p = dict(p) if p else None
            if not p or not p.get('sold30'): continue
            daily = abs(p['sold30']) / 30.0; stock = max(p.get('stock') or 0, 0)
            runout = today + timedelta(days=int(stock / daily)) if daily else None
            gap = (avail - runout).days if runout else 0
            risk.append(dict(sku=l['sku'], name=l['name'], stock=stock, daily=round(daily, 1), runout=runout.isoformat() if runout else None,
                             gap=max(gap, 0), air=int(daily * gap + 0.999) if gap > 0 else 0, ok=gap <= 0,
                             pr=pos(runout) if runout and d0 <= runout <= d1 else None,
                             pt=pos(max(today, d0)) if today <= d1 else None, pe=pos(min(runout, d1)) if runout and runout >= d0 else None,
                             pa=pos(min(avail, d1)) if avail >= d0 else None))
        risk.sort(key=lambda x: -x['gap'])
    # payment milestones: money actually paid (from the costs), plus the usual ones still to come
    pays = []; paid_steps = set()
    contract = sum((l['qty'] or 0) * (l['unit_price'] or 0) for l in (lines or []))
    cur_ = order['price_currency'] if 'price_currency' in order.keys() else ''
    for r, t in zip(rows, steps):
        for c_ in r['costs']:
            if not c_['date']: continue
            try: dd = date.fromisoformat(c_['date'][:10])
            except ValueError: continue
            paid_steps.add(r['key'])
            pays.append(dict(p=pos(dd) if d0 <= dd <= d1 else None, d=c_['date'][:10], label=c_['label'] or r['name'], amt=c_['amount'], cur=c_['currency'],
                             cad=c_['conv'], done=dd <= today, kind='paid', step=r['key']))
    exp = [('order', 'start', _('定金（通常 30%）'), 0.3), ('production', 'fc', _('尾款（通常 70%，出货前）'), 0.7),
           ('loading', 'fc', _('海运费'), None), ('customs', 'fc', _('关税和清关费'), None), ('inland', 'fc', _('内陆运费'), None)]
    by = {t['key']: t for t in steps}
    for k, when, lab, share in exp:
        t = by.get(k)
        if not t or k in paid_steps or t['status'] == 'done': continue
        ds = t.get(when) or t.get('fc')
        if not ds: continue
        dd = date.fromisoformat(ds[:10])
        pays.append(dict(p=pos(dd) if d0 <= dd <= d1 else None, d=ds[:10], label=lab, amt=contract * share if share and contract else None, cur=cur_,
                         cad=None, done=False, kind='due', step=k))
    pays.sort(key=lambda x: x['d'])
    # next action for whoever runs this batch
    ACT = {'order': _('向工厂下单，确认 PI，安排付定金'), 'production': _('跟进生产进度，确认完工日期，安排验货'),
           'loading': _('订舱、确认装柜日期，拿到提单（B/L）'), 'ocean': _('跟踪船期，准备清关文件：商业发票、装箱单、提单'),
           'customs': _('和报关行确认放行，安排付关税'), 'inland': _('预约提柜、送仓时间'), 'warehouse': _('收货点数，核对 SKU 和数量后入库')}
    action = None
    if cur and not (arrival and received):
        due = cur.get('fc')
        late = bool(due and due < tdy and cur['status'] == 'now')
        action = dict(step=cur['key'], name=cur['name'], text=ACT.get(cur['key'], _('更新这一步的日期和单据')), due=due, late=late,
                      todos=[dict(t_) for t_ in mq('SELECT * FROM todos WHERE company_id=? AND order_id=? AND done_at IS NULL ORDER BY id', g.cid, order['id'])] if has_request_context() and g.get('cid') else [])
    return dict(head=head, bands=bands, risk=risk, pays=pays, action=action, eta_pos=pos(eta) if eta and d0 <= eta <= d1 else None)

def get_order(oid):
    o = q1('SELECT * FROM orders WHERE id=?', oid)
    if not o: abort(404)
    return o

def status_label(c):
    if not c['cur_step']: return (_('已完成'), 'ok') if c['received'] else (_('进行中'), 'go')
    names = {k: n for k, n, _h_ in tpl(c['order']['template'])['steps']}
    return (names[c['cur_step']], 'go')

# ---- auth ----
BASE_URL = os.environ.get('PORTAL_BASE_URL', 'https://portal.24consultant.ca').rstrip('/')
def setting(k, default=None):
    r = q1('SELECT v FROM settings WHERE k=?', k); return r['v'] if r and r['v'] else default
def gsetting(k, default=None):
    r = mq1('SELECT v FROM settings WHERE k=?', k); return r['v'] if r and r['v'] else default

def gput(k, v):
    mex('INSERT OR REPLACE INTO settings(k,v) VALUES(?,?)', k, v)

def sms_get(k):
    return os.environ.get(k.upper()) or gsetting(k)

def sms_quota_alert():
    """the free daily SMS allowance is used up: tell the admins once a day"""
    k = 'sms_alert:' + date.today().isoformat()
    if gsetting(k): return
    gput(k, '1')
    lim = SMS.daily_limit(sms_get)
    supers = mq("SELECT * FROM users WHERE role='super'") or mq("SELECT * FROM users WHERE role='admin'")
    NT.deliver_async(supers, {'zh': '今天的短信已达上限（%d 条）' % lim, 'en': 'Daily SMS cap reached (%d)' % lim, 'fr': 'Limite quotidienne de SMS atteinte (%d)' % lim},
                     {'zh': '今天已经发了 %d 条短信，达到你设的每日上限。\n从现在到明天，登录验证码和短信通知都改用邮件发送。\n要提高上限，到“用户 → 登录设置 → 短信（Twilio）”里修改。' % lim,
                      'en': "%d text messages have gone out today, which is your daily cap.\nUntil tomorrow, sign-in codes and SMS notifications go out by email instead.\nTo raise the cap, go to Users → Sign-in settings → SMS (Twilio)." % lim,
                      'fr': '%d SMS ont été envoyés aujourd’hui, soit votre limite quotidienne.\nJusqu’à demain, les codes de connexion et les notifications SMS partent par courriel.\nPour augmenter la limite : Utilisateurs → Paramètres de connexion → SMS (Twilio).' % lim},
                     BASE_URL + '/settings/login#sms')

def _setting_raw(k):
    """settings lookup that also works in background threads (no Flask context)"""
    try:
        c = dbx.connect(MASTER, timeout=5)
        try: r = c.execute('SELECT v FROM settings WHERE k=?', (k,)).fetchone()
        finally: c.close()
        if not r or not r[0]: return None
        return open_data(r[0]).get('v') if k in SECRET_SETTINGS else r[0]
    except Exception: return None
SECRET_SETTINGS = {'twilio_token'}
NT.setting = _setting_raw

def _sms_take_raw():
    """count one SMS against today's cap, from any thread. -> True if allowed"""
    try:
        c = dbx.connect(MASTER, timeout=5)
        try:
            k = 'sms_count:' + date.today().isoformat()
            lim = SMS.daily_limit(lambda x: os.environ.get(x.upper()) or _setting_raw(x))
            r = c.execute('SELECT v FROM settings WHERE k=?', (k,)).fetchone(); n = int(r[0]) if r and r[0] else 0
            mk = SMS.month_key(); r2 = c.execute('SELECT v FROM settings WHERE k=?', (mk,)).fetchone(); m = int(r2[0]) if r2 and r2[0] else 0
            mlim = SMS.monthly_limit(lambda x: os.environ.get(x.upper()) or _setting_raw(x))
            if n >= lim or m >= mlim: return False
            c.execute('INSERT OR REPLACE INTO settings(k,v) VALUES(?,?)', (k, str(n + 1))); c.execute('INSERT OR REPLACE INTO settings(k,v) VALUES(?,?)', (mk, str(m + 1))); c.commit(); return True
        finally: c.close()
    except Exception: return True

def _sms_notify_ok():
    """a notification SMS is allowed only while today's cap lasts; past it, alert the admins (once a day) and send it as email"""
    if _sms_take_raw(): return True
    try:
        with app.app_context(): sms_quota_alert()
    except Exception as e_: app.logger.warning('sms cap alert failed: %s', e_)
    return False
NT.sms_ok = _sms_notify_ok

def google_creds():
    return (os.environ.get('GOOGLE_CLIENT_ID') or gsetting('google_client_id'),
            os.environ.get('GOOGLE_CLIENT_SECRET') or gsetting('google_client_secret'))
APPLE = dict(client_id=os.environ.get('APPLE_CLIENT_ID'), team=os.environ.get('APPLE_TEAM_ID'),
             key_id=os.environ.get('APPLE_KEY_ID'), key_path=os.environ.get('APPLE_PRIVATE_KEY_PATH'))
from itsdangerous import URLSafeTimedSerializer, BadData
import base64, urllib.parse
_ser = URLSafeTimedSerializer(app.secret_key, salt='oauth-state')

def providers():
    gc = google_creds()
    return dict(google=bool(gc[0] and gc[1]), apple=all(APPLE.values()))

def norm(e): return (e or '').strip().lower()

def new_setup_link(uid, hours=48):
    tok = secrets.token_urlsafe(32)
    mex('UPDATE users SET setup_token=?, setup_expires=? WHERE id=?', tok, time.time() + hours * 3600, uid)
    return f'{BASE_URL}/s/{tok}'

def create_user(email, role='admin'):
    email = norm(email)
    if '@' not in email: raise ValueError('bad email')
    u = mq1('SELECT * FROM users WHERE username=?', email)
    if not u:
        mex('INSERT INTO users(username,role) VALUES(?,?)', email, role)
        u = mq1('SELECT * FROM users WHERE username=?', email)
    return u

def do_login(u, how=''):
    session.clear(); session['uid'] = u['id']; session.permanent = True
    now = datetime.now().isoformat(timespec='seconds')
    mex('UPDATE users SET last_login=? WHERE id=?', now, u['id'])
    try:   # the person's own language becomes the page language when they sign in (they can still switch the page any time)
        if u['lang'] in ('zh', 'en', 'fr'): g.set_lang = u['lang']
    except (IndexError, KeyError): pass
    try:   # remember this browser; warn the owner when a browser we have never seen signs in
        dv = request.cookies.get('dv') or ''
        ip = request.headers.get('X-Real-IP', request.remote_addr); ua = (request.headers.get('User-Agent') or '')[:200]
        known = bool(dv) and mq1('SELECT 1 FROM devices WHERE user_id=? AND dv=?', u['id'], hashlib.sha256(dv.encode()).hexdigest())
        if not known:
            had = mq1('SELECT 1 FROM devices WHERE user_id=?', u['id'])
            dv = secrets.token_urlsafe(24); g.set_dv = dv
            mex('INSERT OR REPLACE INTO devices VALUES(?,?,?,?,?,?)', u['id'], hashlib.sha256(dv.encode()).hexdigest(), ua, ip, now, now)
            if had:
                a_ = (u['username'], now.replace('T', ' ')[:16], ip, ua[:120])
                NT.deliver_async([u], {'zh': '24 Portal：新设备登录', 'en': '24 Portal: new sign-in', 'fr': '24 Portal : nouvelle connexion'},
                                 {'zh': '账号: %s\n时间: %s\nIP: %s\n设备: %s\n\n如果不是你本人，请立即修改密码并联系管理员。' % a_,
                                  'en': 'Account: %s\nTime: %s\nIP: %s\nDevice: %s\n\nIf this was not you, change your password now and contact your administrator.' % a_,
                                  'fr': 'Compte: %s\nHeure: %s\nIP: %s\nAppareil: %s\n\nSi ce n’était pas vous, changez votre mot de passe et contactez votre administrateur.' % a_},
                                 BASE_URL + '/me/notify')
        else: mex('UPDATE devices SET last_seen=?, ip=? WHERE user_id=? AND dv=?', now, ip, u['id'], hashlib.sha256(dv.encode()).hexdigest())
    except Exception as e_: app.logger.warning('device check failed: %s', e_)

def safe_next(nx): return nx if nx and nx.startswith('/') and not nx.startswith('//') else '/'

_fails = {}
@app.route('/login', methods=['GET', 'POST'])
def login():
    ip = request.headers.get('X-Real-IP', request.remote_addr)
    if request.method == 'POST':
        n, t = _fails.get(ip, (0, 0))
        if n >= 8 and time.time() - t < 600:
            flash(_('尝试次数过多，请 10 分钟后再试。'))
        else:
            u = mq1('SELECT * FROM users WHERE username=?', norm(request.form.get('email')))
            if u and u['pw_hash'] and check_password_hash(u['pw_hash'], request.form.get('password', '')):
                _fails.pop(ip, None); do_login(u)
                return redirect(safe_next(request.args.get('next')))
            _fails[ip] = (n + 1, time.time()); flash(_('邮箱或密码不正确。'))
    return render_template('auth.html', prov=providers(), sms=NT.has_sms() or NT.has_verify() or NT.has_email())

@app.route('/s/<token>', methods=['GET', 'POST'])
def setup_link(token):
    u = mq1('SELECT * FROM users WHERE setup_token=?', token)
    if not u or (u['setup_expires'] or 0) < time.time():
        return render_template('auth.html', prov=providers(), expired=True), 410
    if request.method == 'POST':
        p, p2 = request.form['password'], request.form['password2']
        err = pw_problem(p) or (None if p == p2 else _('两次输入的密码不一样。'))
        if err:
            flash(err)
        else:
            mex('UPDATE users SET pw_hash=?, setup_token=NULL, setup_expires=NULL, pw_changed_at=?, pw_weak=0 WHERE id=?', generate_password_hash(p), datetime.now().isoformat(timespec='seconds'), u['id'])
            do_login(u); return redirect('/')
    return render_template('setpw.html', email=u['username'])

@app.route('/logout', methods=['POST'])
def logout():
    session.clear(); return redirect(url_for('login'))

@app.route('/password', methods=['GET', 'POST'])
def password():
    if request.method == 'POST':
        u = mq1('SELECT * FROM users WHERE id=?', session['uid'])
        n1, n2 = request.form['new'], request.form['new2']
        if u['pw_hash'] and not check_password_hash(u['pw_hash'], request.form['old']): flash(_('当前密码不正确。'))
        elif pw_problem(n1) or n1 != n2: flash(pw_problem(n1) or _('两次输入的密码不一样。'))
        else:
            mex('UPDATE users SET pw_hash=?, pw_changed_at=?, pw_weak=0 WHERE id=?', generate_password_hash(n1), datetime.now().isoformat(timespec='seconds'), u['id']); flash(_('密码已更新。'))
            return redirect('/')
    return redirect('/me/notify#password')

# ---- phone (SMS code) login & personal notification settings ----
_codes = {}   # phone -> [code_hash, expires, tries]
_sms_ip = {}

def _code_user(key):
    if '@' in key: return mq1('SELECT * FROM users WHERE username=? OR notify_email=? ORDER BY username=? DESC', key, key, key)
    return mq1('SELECT * FROM users WHERE phone=?', key)

def _email_code(u, key):
    """send a sign-in code by email to this person; key = what they typed (phone or email)"""
    code = '%06d' % secrets.randbelow(10 ** 6)
    _codes[key] = [generate_password_hash(code), time.time() + 600, 0]
    to = u['notify_email'] or (u['username'] if '@' in u['username'] else None)
    lg = NT.user_lang(u)
    if to: NT.send_code_email(to, _in(lg, '24 Portal 登录验证码'), code, 10, _in(lg, '用这个验证码登录 24 Portal，请勿告诉任何人。'), lg)
    return to

@app.route('/login/sms/start', methods=['POST'])
def sms_start():
    """Firebase sign-in, step 1: check the number and today's free SMS allowance before the browser asks Firebase to text a code."""
    ip = request.headers.get('X-Real-IP', request.remote_addr)
    hits = [x for x in _sms_ip.get(ip, []) if x > time.time() - 3600]
    if len(hits) >= 6: return jsonify(ok=False, error=_('请求太频繁，请稍后再试。')), 429
    _sms_ip[ip] = hits + [time.time()]
    f = request.form
    ph = NT.norm_phone((f.get('cc', '') + f.get('phone', '')) if not f.get('phone', '').strip().startswith(('+', '00')) else f.get('phone'))
    if not ph: return jsonify(ok=False, error=_('请输入带国家区号的手机号。')), 400
    u = _code_user(ph)
    if not u: return jsonify(ok=True, mode='none', phone=ph)          # don't reveal whether the number is registered, and don't spend an SMS
    if SMS.take(sms_get, gput): return jsonify(ok=True, mode='firebase', phone=ph)
    sms_quota_alert()                                                 # allowance used up: send the code by email instead
    to = _email_code(u, ph)
    return jsonify(ok=True, mode='email', phone=ph, to=(to[0] + '•••' + to[to.index('@'):]) if to else '')

@app.route('/login/sms/firebase', methods=['POST'])
def sms_firebase():
    """Firebase sign-in, step 2: the browser hands over the Firebase ID token; we check it with Google's keys."""
    cfg = SMS.firebase_config(sms_get)
    if not cfg: abort(404)
    try: ph = SMS.verify_firebase_token(request.form.get('id_token', ''), cfg['projectId'])
    except ValueError as e_:
        app.logger.warning('firebase token rejected: %s', e_); return jsonify(ok=False, error=_('验证没有通过，请重新获取验证码。')), 400
    u = _code_user(NT.norm_phone(ph) or ph)
    if not u: return jsonify(ok=False, error=_('这个号码没有登记，请用邮箱登录。')), 403
    mex('UPDATE users SET phone_ok=1 WHERE id=?', u['id'])
    do_login(u)
    r = jsonify(ok=True, next=safe_next(request.form.get('next')))
    if g.get('set_dv'): r.set_cookie('dv', g.set_dv, max_age=400 * 86400, httponly=True, secure=app.config['SESSION_COOKIE_SECURE'], samesite='Lax')
    return r

@app.route('/login/phone', methods=['GET', 'POST'])
def login_phone():
    """one-time code sign-in: by SMS (Firebase now; Twilio-style providers later) or by e-mail (free, uses SMTP)"""
    fb = SMS.firebase_config(sms_get)
    sms_on, mail_on = bool(fb) or NT.has_sms() or NT.has_verify(), NT.has_email()
    if not (sms_on or mail_on): flash(_('验证码登录还没有开通。')); return redirect(url_for('login'))
    ip = request.headers.get('X-Real-IP', request.remote_addr); stage = 'phone'; ph = ''
    mode = request.values.get('by') if request.values.get('by') in ('sms', 'email') else ('sms' if sms_on else 'email')
    if mode == 'sms' and not sms_on: mode = 'email'
    if mode == 'email' and not mail_on: mode = 'sms'
    if request.method == 'POST':
        f = request.form
        if mode == 'email': ph = norm(f.get('email')) if '@' in (f.get('email') or '') else None
        else: ph = NT.norm_phone((f.get('cc', '') + f.get('phone', '')) if not f.get('phone', '').strip().startswith(('+', '00')) else f.get('phone'))
        if f.get('code'):
            stage = 'code'; c = _codes.get(ph)
            if not c or c[1] < time.time() or c[2] >= 5: flash(_('验证码已失效，请重新获取。')); stage = 'phone'
            elif (NT.verify_check(ph, f.get('code', '').strip()) if c[0] == 'verify' else check_password_hash(c[0], f.get('code', '').strip())):
                _codes.pop(ph, None); u = _code_user(ph)
                if u:
                    if mode == 'sms': mex('UPDATE users SET phone_ok=1 WHERE id=?', u['id'])
                    do_login(u); return redirect(safe_next(request.args.get('next')))
                stage = 'phone'
            else: c[2] += 1; flash(_('验证码不正确。'))
        elif not ph: flash(_('请输入有效的邮箱。') if mode == 'email' else _('请输入带国家区号的手机号，例如 +86 138 0000 0000 或 +1 514 000 0000。'))
        else:
            hits = [x for x in _sms_ip.get(ip, []) if x > time.time() - 3600]
            if len(hits) >= 6 or (_codes.get(ph) and _codes[ph][1] - 540 > time.time()): flash(_('请求太频繁，请稍后再试。'))
            else:
                _sms_ip[ip] = hits + [time.time()]; stage = 'code'
                u = _code_user(ph)
                if u:
                    try:
                        if mode == 'sms' and (not (NT.has_verify() or NT.has_sms()) or not _sms_take_raw()):
                            if NT.has_verify() or NT.has_sms():
                                sms_quota_alert(); flash(_('今天的短信额度已用完，验证码已发到你的邮箱。'))   # today's SMS cap is used up
                            _email_code(u, ph)          # no SMS provider, or over the daily cap: email the code instead
                        elif mode == 'sms' and not _sms_take_raw():
                            sms_quota_alert(); _email_code(u, ph)     # today's SMS cap reached: the code goes by email
                            flash(_('今天的短信额度已用完，验证码已发到你的邮箱。'))
                        elif mode == 'sms' and NT.has_verify():
                            NT.verify_start(ph, session.get('lang', 'zh')); _codes[ph] = ['verify', time.time() + 600, 0]
                        else:
                            code = '%06d' % secrets.randbelow(10 ** 6)
                            _codes[ph] = [generate_password_hash(code), time.time() + 600, 0]
                            lg = NT.user_lang(u)
                            msg = _in(lg, '24 Portal 登录验证码：{c}，10 分钟内有效。请勿告诉任何人。').format(c=code)
                            if mode == 'sms': NT.send_sms(ph, msg)
                            else: NT.send_code_email(ph, _in(lg, '24 Portal 登录验证码'), code, 10, _in(lg, '用这个验证码登录 24 Portal，请勿告诉任何人。'), lg)
                    except Exception as e_: app.logger.warning('code login failed: %s', e_)
                flash(_('如果这个邮箱已登记在系统里，验证码已发出。') if mode == 'email' else _('如果这个号码已登记在系统里，验证码已发出。'))
    return render_template('auth_phone.html', stage=stage, ph=ph, mode=mode, sms_on=sms_on, mail_on=mail_on, fb=fb if mode == 'sms' and not (NT.has_verify() or NT.has_sms()) else None)

@app.route('/me/notify', methods=['GET', 'POST'])
def my_notify():
    u = me(); res = None
    if request.method == 'POST':
        f = request.form   # notification settings only; name / email / phone change through /me/account with a code
        if True:
            ch = ','.join(c for c in NT.CHANNELS if f.get('ch_' + c))
            mex('UPDATE users SET notify_ch=? WHERE id=?', ch, u['id'])
            if f.get('ulang') in ('zh', 'en', 'fr'): mex('UPDATE users SET lang=? WHERE id=?', f.get('ulang'), u['id'])
            if f.get('test'):
                res = NT.deliver(mq1('SELECT * FROM users WHERE id=?', u['id']), lambda lg: _in(lg, '测试通知'), lambda lg: _in(lg, '这是一条来自 24 Portal 的测试通知。收到就说明设置成功了。'), BASE_URL + '/me/notify')
            else: flash(_('已保存。'))
    pks_ = mq('SELECT * FROM passkeys WHERE user_id=? ORDER BY id', u['id'])
    return render_template('account.html', pks=pks_, pk_here=passkey_here(pks_), u=mq1('SELECT * FROM users WHERE id=?', u['id']), res=res,
                           has=dict(email=NT.has_email(), sms=NT.has_sms()), mask=NT.mask_phone, pend=session.get('pend'), AVATARS=AVATARS)

# ---- my account: profile (verified changes), avatar, password ----
AVATARS = ['1f98a', '1f43c', '1f428', '1f981', '1f42f', '1f436', '1f431', '1f430', '1f43b', '1f427', '1f989', '1f984', '1f422', '1f42c', '1f433', '1f419',
           '1f335', '1f33b', '1f340', '1f341', '1f30a', '26f0', '1f680', '2708', '1f6a2', '1f69a', '1f4e6', '1f3af', '1f3a8', '1f3b8', '26bd', '1f3c0',
           '1f600', '1f60e', '1f913', '1f920', '1f469-200d-1f4bc', '1f468-200d-1f4bc', '1f9d1-200d-1f4bb', '1f9d1-200d-1f3a8']   # Twemoji (CC BY 4.0)
AV_DIR = os.path.join(DATA, 'avatars'); os.makedirs(AV_DIR, exist_ok=True)

@app.template_global()
def avatar_html(u, size=32):
    u = dict(u) if u else {}
    av = u.get('avatar') or ''
    if av.startswith('img:'): inner = '<img src="/avatar/%d?v=%s" alt="">' % (u['id'], av[4:12])
    elif av.startswith('emo:') and av[4:] in AVATARS: inner = '<img src="https://cdn.jsdelivr.net/gh/jdecked/twemoji@15.1.0/assets/svg/%s.svg" alt="">' % av[4:]
    else:
        n = (u.get('display_name') or u.get('username') or '?').strip()
        inner = '<span>%s</span>' % _esc(n[:1].upper())
    return Markup('<span class="av" style="width:%dpx;height:%dpx;font-size:%dpx">%s</span>' % (size, size, int(size * 0.45), inner))

@app.route('/avatar/<int:uid>')
def avatar_file(uid):
    u = mq1('SELECT avatar FROM users WHERE id=?', uid)
    if not u or not (u['avatar'] or '').startswith('img:'): abort(404)
    r = send_from_directory(AV_DIR, u['avatar'][4:]); r.headers['Cache-Control'] = 'private, max-age=86400'; return r

@app.route('/me/account', methods=['POST'])
def my_account():
    u = mq1('SELECT * FROM users WHERE id=?', session['uid']); f = request.form; act = f.get('act')
    if act == 'avatar':
        fl = request.files.get('photo')
        if fl and fl.filename:
            data = fl.read(2_500_001)
            kind = 'jpg' if data[:3] == b'\xff\xd8\xff' else 'png' if data[:8] == b'\x89PNG\r\n\x1a\n' else 'webp' if data[8:12] == b'WEBP' else None
            if not kind or len(data) > 2_500_000: flash(_('头像只支持 JPG、PNG、WebP，最大 2.5 MB。'))
            else:
                try:   # shrink to 256 px when Pillow is available
                    from PIL import Image
                    im = Image.open(io.BytesIO(data)); im = im.convert('RGB'); s = min(im.size)
                    im = im.crop(((im.width - s) // 2, (im.height - s) // 2, (im.width + s) // 2, (im.height + s) // 2)).resize((256, 256))
                    b = io.BytesIO(); im.save(b, 'JPEG', quality=86); data, kind = b.getvalue(), 'jpg'
                except Exception: pass
                fn = '%d_%s.%s' % (u['id'], secrets.token_hex(6), kind)
                with open(os.path.join(AV_DIR, fn), 'wb') as fh: fh.write(data)
                old = u['avatar'] or ''
                if old.startswith('img:'):
                    try: os.remove(os.path.join(AV_DIR, old[4:]))
                    except OSError: pass
                mex('UPDATE users SET avatar=? WHERE id=?', 'img:' + fn, u['id']); flash(_('头像已更新。'))
        elif f.get('emoji') in AVATARS: mex('UPDATE users SET avatar=? WHERE id=?', 'emo:' + f.get('emoji'), u['id']); flash(_('头像已更新。'))
        elif f.get('emoji') == 'none': mex('UPDATE users SET avatar=NULL WHERE id=?', u['id']); flash(_('已改回默认头像。'))
    elif act == 'profile':
        name = f.get('display_name', '').strip()[:60]
        email = norm(f.get('email')); ph_raw = f.get('phone', '').strip(); ph = NT.norm_phone(ph_raw) if ph_raw else None
        ch = {}
        if name != (u['display_name'] or ''): ch['display_name'] = name
        if email and email != u['username']:
            if '@' not in email: flash(_('请输入有效的邮箱。')); return redirect('/me/notify#profile')
            if mq1('SELECT 1 FROM users WHERE (username=? OR notify_email=?) AND id!=?', email, email, u['id']): flash(_('这个邮箱已被其他账号使用。')); return redirect('/me/notify#profile')
            ch['username'] = email
        if ph_raw and not ph: flash(_('手机号格式不对：请以 + 和国家区号开头。')); return redirect('/me/notify#profile')
        if (ph or None) != (u['phone'] or None):
            if ph and mq1('SELECT 1 FROM users WHERE phone=? AND id!=?', ph, u['id']): flash(_('这个手机号已被其他账号使用。')); return redirect('/me/notify#profile')
            ch['phone'] = ph
        if not ch: flash(_('没有改动。')); return redirect('/me/notify#profile')
        to = ch.get('username') or u['notify_email'] or u['username']
        code = '%06d' % secrets.randbelow(10 ** 6); lg = NT.user_lang(u)
        session['pend'] = dict(ch=ch, h=generate_password_hash(code), exp=time.time() + 900, tries=0, to=to[0] + '•••' + to[to.index('@'):] if '@' in to else to)
        try: NT.send_code_email(to, _in(lg, '确认修改个人资料'), code, 15, _in(lg, '在 24 Portal 的“我的账户”页面输入这个验证码，修改才会生效。'), lg)
        except Exception as e_: app.logger.warning('profile code mail failed: %s', e_)
    elif act == 'verify':
        p = session.get('pend')
        if not p or p['exp'] < time.time() or p['tries'] >= 5: session.pop('pend', None); flash(_('验证码已失效，请重新提交修改。'))
        elif check_password_hash(p['h'], f.get('code', '').strip()):
            ch = p['ch']; sets = ', '.join('%s=?' % k for k in ch); vals = [v or None for v in ch.values()]
            mex('UPDATE users SET %s WHERE id=?' % sets, *vals, u['id'])
            if 'phone' in ch: mex('UPDATE users SET phone_ok=0 WHERE id=?', u['id'])
            if 'username' in ch: mex('UPDATE users SET notify_email=NULL WHERE id=? AND notify_email=?', u['id'], u['username'])
            session.pop('pend', None); flash(_('个人资料已更新。'))
        else: p['tries'] += 1; session['pend'] = p; flash(_('验证码不正确。'))
    elif act == 'cancel': session.pop('pend', None)
    elif act == 'password':
        n1, n2 = f.get('new', ''), f.get('new2', '')
        if u['pw_hash'] and not check_password_hash(u['pw_hash'], f.get('old', '')): flash(_('当前密码不正确。'))
        elif pw_problem(n1) or n1 != n2: flash(pw_problem(n1) or _('两次输入的密码不一样。'))
        else: mex('UPDATE users SET pw_hash=?, pw_changed_at=?, pw_weak=0 WHERE id=?', generate_password_hash(n1), datetime.now().isoformat(timespec='seconds'), u['id']); flash(_('密码已更新。'))
        return redirect('/me/notify#password')
    return redirect('/me/notify#' + ('avatar' if act == 'avatar' else 'profile'))

def notify_new_batch(oid_):
    """tell the buyers of this company that a new batch is waiting to be ordered from the factory"""
    o = q1('SELECT * FROM orders WHERE id=?', oid_)
    lines = q('SELECT l.qty, p.sku, p.name, p.variant FROM order_lines l LEFT JOIN products p ON p.id=l.product_id WHERE l.order_id=?', oid_)
    todo_add(mdb(), g.cid, 'order_batch', oid_, '向工厂订货 · Order from factory: %s' % o['code'], '/orders/%d' % oid_, role='buyer', body=o['supplier'] or '')
    rcp = [r for r in mq("SELECT u.* FROM users u JOIN memberships m ON m.user_id=u.id WHERE m.company_id=? AND u.role='buyer'", g.cid) if r['id'] != session.get('uid')]
    if not rcp: return 0
    co = (mq1('SELECT name FROM companies WHERE id=?', g.cid) or {'name': ''})['name']
    m_ = dict(me() or {}); who = m_.get('display_name') or m_.get('username')
    W = {'zh': ('新进货批次待订货：%s', '工厂', '产品明细见系统', '总件数', '创建人', '备注'),
         'en': ('New batch to order: %s', 'Factory', 'See the portal for the products', 'Total qty', 'Created by', 'Notes'),
         'fr': ('Nouveau lot à commander : %s', 'Usine', 'Voir les produits dans le portail', 'Quantité totale', 'Créé par', 'Remarques')}
    def body(lg):
        w = W[lg]; b = ['%s · %s' % (co, o['code']), '%s: %s' % (w[1], o['supplier'] or '—')]
        b += ['- %s %s%s × %s' % (l['sku'] or '', l['name'] or '', (' / ' + l['variant']) if l['variant'] else '', l['qty']) for l in lines] or [w[2]]
        b += ['%s: %s' % (w[3], sum(l['qty'] or 0 for l in lines)), '%s: %s' % (w[4], who)]
        if o['notes']: b.append('%s: %s' % (w[5], o['notes'][:300]))
        return '\n'.join(b)
    NT.deliver_async(rcp, lambda lg: W[lg][0] % o['code'], body, '%s/orders/%s' % (BASE_URL, oid_))
    return len(rcp)

# ---- passkeys (WebAuthn) ----
import passkeys as PK
RP_ID = urllib.parse.urlparse(BASE_URL).hostname

def default_channels(email, phone):
    """everyone starts with email and SMS; each person can turn either off in their account"""
    return 'email,sms'

def _pk_origin(): return BASE_URL if os.environ.get('PORTAL_INSECURE') != '1' else request.host_url.rstrip('/')
def _pk_rp(): return RP_ID if os.environ.get('PORTAL_INSECURE') != '1' else request.host.split(':')[0]

@app.route('/passkey/reg/options', methods=['POST'])
def pk_reg_options():
    u = me(); ch = PK.challenge(); session['pk_reg'] = ch
    return jsonify(challenge=ch, rp=dict(name='24 Portal', id=_pk_rp()), user=dict(id=PK.b64u(b'u%d' % u['id']), name=u['username'], displayName=u['display_name'] or u['username']),
                   pubKeyCredParams=[dict(type='public-key', alg=-7), dict(type='public-key', alg=-257)], timeout=60000, attestation='none',
                   authenticatorSelection=dict(authenticatorAttachment='platform', residentKey='required', requireResidentKey=True, userVerification='required'),
                   hints=['client-device'],
                   excludeCredentials=[dict(type='public-key', id=r['cred_id']) for r in mq('SELECT cred_id FROM passkeys WHERE user_id=?', u['id'])])

def _ua_device(ua):
    return next((n for k, n in (('iPhone', 'iPhone'), ('iPad', 'iPad'), ('Android', 'Android'), ('Macintosh', 'Mac'), ('Windows', 'Windows')) if k in (ua or '')), 'Passkey')

def _dv_hash():
    dv = request.cookies.get('dv') or g.get('set_dv') or ''
    return hashlib.sha256(dv.encode()).hexdigest() if dv else None

def passkey_here(pks):
    """has this browser/device already got a passkey? (same device cookie; older keys: same kind of device)"""
    h = _dv_hash(); dev = _ua_device(request.headers.get('User-Agent', ''))
    for p in pks:
        pd = p['dv'] if 'dv' in p.keys() else None
        if (pd and h and pd == h) or (not pd and p['name'] == dev): return p
    return None

@app.route('/passkey/reg/verify', methods=['POST'])
def pk_reg_verify():
    u = me(); ch = session.pop('pk_reg', None)
    try:
        if not ch: raise ValueError('no challenge')
        r = PK.verify_registration(json.loads(request.form['cred']), ch, _pk_origin(), _pk_rp())
        ua = request.headers.get('User-Agent', '')
        name = request.form.get('name', '').strip()[:40] or _ua_device(ua)
        mex('INSERT INTO passkeys(user_id,cred_id,pem,alg,sign_count,name,created_at,dv) VALUES(?,?,?,?,?,?,?,?)', u['id'], r['cred_id'], r['pem'], r['alg'], r['sign_count'], name,
            datetime.now().isoformat(timespec='seconds'), _dv_hash())
        return jsonify(ok=True)
    except Exception as e_:
        app.logger.warning('passkey registration failed: %s', e_); return jsonify(ok=False, error=_('通行密钥没有保存，请再试一次。')), 400

@app.route('/passkey/later', methods=['POST'])
def pk_later():
    """'Not now' on the passkey prompt: ask again in 14 days, then in 6 months, then stop."""
    u = me(); n = (u['pk_ask'] or 0) + 1
    nxt = (date.today() + timedelta(days=14 if n == 1 else 182)).isoformat() if n < 3 else None
    mex('UPDATE users SET pk_ask=?, pk_next=? WHERE id=?', n, nxt, u['id'])
    return ('', 204) if request.headers.get('X-Requested-With') else redirect(request.form.get('next') or '/')

@app.route('/passkey/delete', methods=['POST'])
def pk_delete():
    mex('DELETE FROM passkeys WHERE id=? AND user_id=?', inum(request.form.get('id')), session['uid']); flash(_('已删除这个通行密钥。'))
    return redirect(url_for('my_notify'))

@app.route('/passkey/login/options', methods=['POST'])
def pk_login_options():
    ch = PK.challenge(); session['pk_auth'] = ch
    return jsonify(challenge=ch, rpId=_pk_rp(), timeout=60000, userVerification='required', hints=['client-device'])

@app.route('/passkey/login/verify', methods=['POST'])
def pk_login_verify():
    ch = session.pop('pk_auth', None)
    try:
        if not ch: raise ValueError('no challenge')
        cred = json.loads(request.form['cred'])
        pk = mq1('SELECT * FROM passkeys WHERE cred_id=?', cred.get('id')) or abort(400)
        cnt = PK.verify_assertion(cred, ch, _pk_origin(), _pk_rp(), pk['pem'], pk['alg'], pk['sign_count'])
        u = mq1('SELECT * FROM users WHERE id=?', pk['user_id'])
        if not u: raise ValueError('user gone')
        mex('UPDATE passkeys SET sign_count=?, last_used=? WHERE id=?', cnt, datetime.now().isoformat(timespec='seconds'), pk['id'])
        do_login(u); return jsonify(ok=True, next=safe_next(request.form.get('next')))
    except Exception as e_:
        app.logger.warning('passkey login failed: %s', e_); return jsonify(ok=False, error=_('这个通行密钥不能登录。请用邮箱验证码或密码登录。')), 400

# ---- to-do centre ----
def _raw(path):
    c = dbx.connect(path); c.row_factory = sqlite3.Row; return c

def todo_add(m, cid, kind, ref, title, link, role=None, user_id=None, body='', auto=1, by=None, due=None):
    """one open to-do per (company, kind, ref, target); returns id when it was created"""
    # an automatic to-do that someone already marked as handled is not created again
    if m.execute('SELECT 1 FROM todos WHERE company_id=? AND kind=? AND ref=? AND (done_at IS NULL OR (auto=1 AND done_by>0)) AND COALESCE(role,\'\')=? AND COALESCE(user_id,0)=?', (cid, kind, str(ref), role or '', user_id or 0)).fetchone(): return None
    cur = m.execute('INSERT INTO todos(company_id,user_id,role,kind,ref,title,body,link,due,created_at,created_by,auto) VALUES(?,?,?,?,?,?,?,?,?,?,?,?)',
                    (cid, user_id, role, kind, str(ref), title, body, link, due, datetime.now().isoformat(timespec='seconds'), by, auto))
    m.commit(); return cur.lastrowid

def todo_sync(m, c, cid):
    """keep the automatic to-dos in step with the batches: order from factory, missing receipts"""
    now = datetime.now().isoformat(timespec='seconds')
    since = (date.today() - timedelta(days=180)).isoformat()   # only recent batches, so old history does not flood the list
    orders = {o['id']: o for o in c.execute('SELECT id, code, supplier FROM orders WHERE COALESCE(order_date, created_at) >= ?', (since,))}
    ordered = {r['order_id'] for r in c.execute("SELECT order_id FROM steps WHERE key='order' AND end_date IS NOT NULL AND end_date!=''")}
    miss = {r['order_id']: r['n'] for r in c.execute("SELECT order_id, COUNT(*) n FROM costs WHERE receipt IS NULL OR receipt='' GROUP BY order_id")}
    for oid, o in orders.items():
        if oid not in ordered: todo_add(m, cid, 'order_batch', oid, '向工厂订货 · Order from factory: %s' % o['code'], '/orders/%d' % oid, role='buyer', body=o['supplier'] or '')
        if miss.get(oid): todo_add(m, cid, 'receipt', oid, '补传收据 · Upload missing receipts: %s (%d)' % (o['code'], miss[oid]), '/receipts?oid=%d&has=no' % oid, role='buyer')
    for t_ in m.execute("SELECT id, kind, ref FROM todos WHERE company_id=? AND done_at IS NULL AND auto=1", (cid,)).fetchall():
        oid = inum(t_['ref'])
        gone = oid not in orders or (t_['kind'] == 'order_batch' and oid in ordered) or (t_['kind'] == 'receipt' and not miss.get(oid))
        if gone: m.execute('UPDATE todos SET done_at=?, done_by=0 WHERE id=?', (now, t_['id']))
    m.commit()

_synced = {}

def my_todos(u, cid, all_=False):
    rows = mq('SELECT * FROM todos WHERE company_id=? AND done_at IS NULL ORDER BY COALESCE(due, \'9999\'), id DESC', cid)
    mine = [r for r in rows if r['user_id'] == u['id'] or (r['role'] and r['role'] == u['role']) or (not r['user_id'] and not r['role'] and u['role'] in ('admin', 'super'))]
    return rows if (all_ and u['role'] in ('admin', 'super')) else mine

@app.route('/todos', methods=['GET', 'POST'])
def todos():
    u = me(); cid = session['cid']
    if request.method == 'POST':
        f = request.form; act = f.get('act')
        if act == 'done':
            t_ = mq1('SELECT * FROM todos WHERE id=? AND company_id=?', inum(f.get('id')), cid) or abort(404)
            if u['role'] in ('admin', 'super') or t_['user_id'] == u['id'] or t_['role'] == u['role']:
                now_ = datetime.now().isoformat(timespec='seconds')
                mex('UPDATE todos SET done_at=?, done_by=? WHERE id=?', now_, u['id'], t_['id'])
                if t_['notify_back'] and t_['created_by'] and t_['created_by'] != u['id']:
                    boss = mq1('SELECT * FROM users WHERE id=?', t_['created_by'])
                    a_ = (u['display_name'] or u['username'], now_.replace('T', ' ')[:16])
                    if boss: NT.deliver_async([boss], {'zh': '✅ 待办已完成：%s' % t_['title'], 'en': '✅ To-do done: %s' % t_['title'], 'fr': '✅ Tâche terminée : %s' % t_['title']},
                                              {'zh': '完成人: %s\n时间: %s' % a_, 'en': 'Done by: %s\nTime: %s' % a_, 'fr': 'Fait par: %s\nHeure: %s' % a_}, BASE_URL + (t_['link'] or '/todos'))
        elif act == 'add' and u['role'] in ('admin', 'super') and f.get('title', '').strip():
            tgt = f.get('target', ''); uid_ = inum(tgt[2:]) if tgt.startswith('u:') else None; role_ = tgt[2:] if tgt.startswith('r:') and tgt[2:] in dict(ROLES) else None
            if uid_ and not mq1('SELECT 1 FROM memberships WHERE user_id=? AND company_id=?', uid_, cid): abort(403)
            o_ = q1('SELECT id, code, supplier FROM orders WHERE id=?', inum(f.get('order_id'))) if f.get('order_id') else None
            urgent = 1 if f.get('urgent') else 0
            title = f.get('title').strip()[:160]
            if o_ and o_['code'] not in title: title = '%s · %s' % (title, o_['code'])
            link = '/orders/%d' % o_['id'] if o_ else (f.get('link', '').strip() if f.get('link', '').strip().startswith('/') else '/todos')
            body = f.get('body', '').strip()[:1000]
            tid = todo_add(mdb(), cid, 'manual', secrets.token_hex(4), ('【紧急】' if urgent else '') + title, link, role=role_, user_id=uid_, body=body, auto=0, by=u['id'], due=f.get('due') or None)
            if tid: mex('UPDATE todos SET urgent=?, notify_back=?, order_id=? WHERE id=?', urgent, 1 if f.get('notify_back') else 0, o_['id'] if o_ else None, tid)
            rcp = mq('SELECT u.* FROM users u JOIN memberships m ON m.user_id=u.id WHERE m.company_id=? AND (u.id=? OR u.role=?)', cid, uid_ or 0, role_ or '-')
            rcp = [r for r in rcp if r['id'] != u['id']]
            if tid and rcp:
                who = u['display_name'] or u['username']; due_ = f.get('due')
                W = {'zh': ('批次', '⏰ 截止', '派发人', '完成后请在“我的待办”点“已处理”。', '🔴 紧急待办：', '新待办：'),
                     'en': ('Batch', '⏰ Due', 'From', 'When it is done, click “Handled” in My to-dos.', '🔴 Urgent to-do: ', 'New to-do: '),
                     'fr': ('Lot', '⏰ Échéance', 'De', 'Une fois terminé, cliquez sur « Traité » dans Mes tâches.', '🔴 Tâche urgente : ', 'Nouvelle tâche : ')}
                def tbody(lg):
                    w = W[lg]; ls = ['📌 %s' % title]
                    if o_: ls.append('%s: %s%s' % (w[0], o_['code'], (' · ' + o_['supplier']) if o_['supplier'] else ''))
                    if due_: ls.append('%s: %s' % (w[1], due_))
                    ls.append('%s: %s' % (w[2], who))
                    if body: ls += ['', body]
                    return '\n'.join(ls + ['', w[3]])
                NT.deliver_async(rcp, lambda lg: W[lg][4 if urgent else 5] + title, tbody, BASE_URL + link)
            flash(_('已添加待办。'))
        return redirect(url_for('todos', all=request.args.get('all') or None))
    todo_sync(mdb(), db(), cid)
    show_all = bool(request.args.get('all')) and u['role'] in ('admin', 'super')
    rows = my_todos(u, cid, show_all)
    names = {r['id']: (r['display_name'] or r['username']) for r in mq('SELECT id, username, display_name FROM users')}
    done = mq('SELECT * FROM todos WHERE company_id=? AND done_at IS NOT NULL ORDER BY done_at DESC LIMIT 15', cid) if u['role'] in ('admin', 'super') else \
        mq('SELECT * FROM todos WHERE company_id=? AND done_at IS NOT NULL AND (user_id=? OR role=?) ORDER BY done_at DESC LIMIT 15', cid, u['id'], u['role'])
    staff = mq("SELECT u.id, u.username, u.display_name, u.role FROM users u JOIN memberships m ON m.user_id=u.id WHERE m.company_id=? ORDER BY u.id", cid)
    batches = [dict(id=o['id'], code=o['code'], supplier=o['supplier'] or '') for o in q('SELECT id, code, supplier FROM orders ORDER BY id DESC LIMIT 60')]
    return render_template('todos.html', rows=rows, done=done, names=names, staff=staff, show_all=show_all, today=date.today().isoformat(), batches=batches, me_id=u['id'])

def _digest_loop():
    """every morning (08:00 local: China for +86 numbers, Montreal for everyone else) send each person the list of what is waiting for them"""
    from zoneinfo import ZoneInfo
    while True:
        time.sleep(600)
        try:
            m = _raw(MASTER)
            for tz, cn in (('Asia/Shanghai', True), ('America/Toronto', False)):
                now = datetime.now(ZoneInfo(tz))
                if now.hour < 8 or now.hour >= 11 or now.weekday() == 6: continue
                key = 'digest:%s:%s' % (tz, now.date().isoformat())
                if m.execute('INSERT OR IGNORE INTO settings(k,v) VALUES(?,?)', (key, '1')).rowcount != 1: m.commit(); continue
                m.commit()
                for co in m.execute('SELECT id, name FROM companies').fetchall():
                    if dbx.exists(comp_path(co['id'])):
                        c = _raw(comp_path(co['id']))
                        try: todo_sync(m, c, co['id'])
                        finally: c.close()
                for u in m.execute("SELECT * FROM users WHERE role NOT IN ('partner_admin','partner_user')").fetchall():
                    if ((u['phone'] or '').startswith('+86')) != cn: continue
                    lines = []
                    for co in m.execute('SELECT c.id, c.name FROM companies c ' + ('' if u['role'] == 'super' else 'JOIN memberships mb ON mb.company_id=c.id AND mb.user_id=%d' % u['id'])).fetchall():
                        ts = [t_ for t_ in m.execute('SELECT * FROM todos WHERE company_id=? AND done_at IS NULL ORDER BY id', (co['id'],)).fetchall()
                              if t_['user_id'] == u['id'] or (t_['role'] and t_['role'] == u['role'])]
                        lg = NT.user_lang(u); dw = {'zh': '截止', 'en': 'due', 'fr': 'échéance'}[lg]
                        if ts: lines += ['【%s】' % co['name']] + ['- %s%s' % (t_['title'], (' (%s %s)' % (dw, t_['due'])) if t_['due'] else '') for t_ in ts[:15]]
                    n_ = sum(1 for l in lines if l.startswith('- '))
                    if lines: NT.deliver(u, {'zh': '今日待办（%d）' % n_, 'en': "Today's to-dos (%d)" % n_, 'fr': 'Tâches du jour (%d)' % n_}, '\n'.join(lines), BASE_URL + '/todos')
            m.close()
        except Exception as e_: app.logger.warning('digest failed: %s', e_)

if os.environ.get('PORTAL_DIGEST', '1') == '1':
    import threading
    threading.Thread(target=_digest_loop, daemon=True).start()

# ---- OAuth: Google / Apple (sign-in only for emails already added by an admin) ----
def _post_form(url, data):
    req = urllib.request.Request(url, data=urllib.parse.urlencode(data).encode(), headers={'Content-Type': 'application/x-www-form-urlencoded'})
    with urllib.request.urlopen(req, timeout=10) as r: return json.load(r)

def _claims(jwt_str):
    p = jwt_str.split('.')[1]; p += '=' * (-len(p) % 4)
    return json.loads(base64.urlsafe_b64decode(p))

def _finish(email, verified, provider):
    u = mq1('SELECT * FROM users WHERE username=?', norm(email)) if email and verified else None
    if not u:
        flash(_('该 {provider} 账号（{email}）没有访问权限。请先让管理员把这个邮箱加入用户列表。').format(provider=provider, email=email or _('未提供邮箱')))
        return redirect(url_for('login'))
    do_login(u); return redirect('/')

@app.route('/auth/google')
def google_start():
    if not providers()['google']: abort(404)
    nonce = secrets.token_urlsafe(16)
    st = _ser.dumps({'p': 'google', 'n': nonce})
    return redirect('https://accounts.google.com/o/oauth2/v2/auth?' + urllib.parse.urlencode(dict(
        client_id=google_creds()[0], redirect_uri=BASE_URL + '/auth/google/callback', response_type='code',
        scope='openid email', state=st, nonce=nonce, prompt='select_account')))

@app.route('/auth/google/callback')
def google_cb():
    if not providers()['google']: abort(404)
    try:
        d = _ser.loads(request.args.get('state', ''), max_age=600)
        assert d['p'] == 'google' and request.args.get('code')
        gid, gsec = google_creds()
        tok = _post_form('https://oauth2.googleapis.com/token', dict(code=request.args['code'], client_id=gid,
              client_secret=gsec, redirect_uri=BASE_URL + '/auth/google/callback', grant_type='authorization_code'))
        c = _claims(tok['id_token'])
        assert c['aud'] == gid and c['iss'] in ('https://accounts.google.com', 'accounts.google.com') and c['nonce'] == d['n']
        assert c['exp'] > time.time()
    except Exception:
        flash(_('Google 登录失败，请重试。')); return redirect(url_for('login'))
    # sign-in only: an account must already exist; the Google account is linked on first use
    sub, email, verified = c.get('sub'), norm(c.get('email')), c.get('email_verified') in (True, 'true')
    u = mq1('SELECT * FROM users WHERE google_sub=?', sub) if sub else None
    if not u and email and verified:
        u = mq1('SELECT * FROM users WHERE username=?', email)
        if u and u['google_sub'] and u['google_sub'] != sub:
            u = None   # this account is already linked to a different Google account
        elif u:
            mex('UPDATE users SET google_sub=?, google_email=? WHERE id=?', sub, email, u['id'])
            do_login(u); flash(_('已把你的 Google 账号（{email}）关联到这个账户，以后可以直接用 Google 登录。').format(email=email))
            return redirect('/p' if u['role'] in PARTNER_ROLES else '/')
    if not u:
        flash(_('该 {provider} 账号（{email}）没有访问权限。请先让管理员把这个邮箱加入用户列表。').format(provider='Google', email=email or _('未提供邮箱')))
        return redirect(url_for('login'))
    do_login(u); return redirect('/p' if u['role'] in PARTNER_ROLES else '/')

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
        flash(_('Apple 登录失败，请重试。')); return redirect(url_for('login'))

# ---- user management (admin) ----
def is_admin():
    u = me(); return bool(u and u['role'] in ('admin', 'super'))
def is_super():
    u = me(); return bool(u and u['role'] == 'super')
def can_fin():
    """Only owners (super) and company admins see money: costs, prices, margins, profit, FX, rents."""
    try: u = me()
    except Exception: return False
    return bool(u and perms_of(u).get('fin', 0) >= 1)
def can_cost():
    """Purchase-side costs (factory payments, freight, duty, receipts): anyone with at least view on the cost module."""
    try: u = me()
    except Exception: return False
    return bool(u and perms_of(u).get('cost', 0) >= 1)
def can_users():
    u = me(); return bool(u and perms_of(u).get('users', 0) >= 2)
COST_ENDPOINTS = {'order_fx', 'cost_add', 'cost_delete', 'receipt', 'receipt_attach', 'order_csv', 'storage_estimate', 'fx_refresh',
                  'order_import', 'receipts', 'receipts_csv', 'receipts_zip'}
FIN_ENDPOINTS = {'amazon_connect', 'amazon_ads_cb','pricing', 'pricing_one', 'profit', 'analysis', 'analysis_note', 'warehouses', 'data_import'}
FIN_PRODUCT_KEYS = {'notes', 'msrp', 'price', 'cost', 'ship', 'fee_pct', 'wholesale', 'wholesale_ship', 'amazon_price', 'coupon'} | set(PFEE)

FIN_ENDPOINTS |= {'finance', 'finance_csv', 'amazon_calc'}
INV_ENDPOINTS = {'products', 'product_edit', 'inventory', 'partners', 'partner_view', 'quick_add'}
USER_ENDPOINTS = {'users', 'imp_start', 'send_guide', 'data_import', 'test_data'}
SUPER_ONLY = {'companies', 'login_settings', 'inbox', 'inbox_cv', 'inbox_jobs'}
RO_PAGES = {'shipments', 'order_view', 'order_new', 'products', 'product_edit', 'inventory', 'partners', 'partner_view', 'warehouses',
            'receipts', 'pricing', 'profit', 'analysis', 'outbound', 'amazon_connect'}
def write_mod(ep):
    """Which permission module a change on this page needs."""
    if ep in ('amazon_connect', 'amazon_ads_cb'): return 'amz'
    if ep in USER_ENDPOINTS: return 'users'
    if ep in COST_ENDPOINTS: return 'cost'
    if ep in FIN_ENDPOINTS: return 'fin'
    if ep in INV_ENDPOINTS: return 'inv'
    return 'ops'

@app.before_request
def _fin_guard():
    if not session.get('uid'): return
    u = me()
    if not u or u['role'] in PARTNER_ROLES: return
    ep = request.endpoint
    if (ep in FIN_ENDPOINTS and not can_fin()) or (ep in COST_ENDPOINTS and not can_cost()): abort(403)
    if ep in ('amazon_connect', 'amazon_ads_cb') and perm('amz') < 1: abort(403)
    if request.method == 'POST' and ep not in PERSONAL_EPS and ep not in SUPER_ONLY and ep not in ('eta_page', 'web_form', 'login', 'login_phone', 'setup_link', 'apple_cb', 'pk_login_options', 'pk_login_verify'):
        if perm(write_mod(ep)) < 2: abort(403)

def my_companies(u=None):
    u = u or me()
    if not u: return []
    if u['role'] == 'super': return mq('SELECT * FROM companies ORDER BY id')
    if u['role'] in PARTNER_ROLES: return mq('SELECT * FROM companies WHERE id=?', u['company_id'] or 0)
    return mq('SELECT companies.* FROM companies JOIN memberships ON memberships.company_id=companies.id WHERE memberships.user_id=? ORDER BY companies.id', u['id'])

def _can_see_user(t):
    """Company admins only reach people of the company they are looking at; the super admin reaches everyone."""
    if is_super(): return True
    if t['role'] == 'super': return False
    cid = session.get('cid')
    if t['role'] in PARTNER_ROLES: return t['company_id'] == cid
    return bool(mq1('SELECT 1 FROM memberships WHERE user_id=? AND company_id=?', t['id'], cid))

# ---- Amazon connection (SP-API + Ads API), per company, credentials encrypted ----
import amazon_api as AMZ
import sms as SMS

# ---- data encryption keys: buyer details, API keys and bank numbers are sealed with their own keys (AES-128 + HMAC, Fernet),
# kept in a separate root/www-data-only file, not in the database or its backups. Newest key first; rotate_data_key() adds a
# new one and re-seals everything with it.
DATA_KEYS = os.environ.get('PORTAL_DATA_KEYS') or os.path.join(DATA, 'data.keys')

def _data_keys():
    if not os.path.exists(DATA_KEYS):
        from cryptography.fernet import Fernet as _F
        with open(DATA_KEYS, 'w') as fh: fh.write(_F.generate_key().decode() + '\n')
        os.chmod(DATA_KEYS, 0o600)
    return [l.strip() for l in open(DATA_KEYS) if l.strip() and not l.startswith('#')]

def _ring(): return AMZ.keyring(_data_keys(), app.secret_key)

def seal_data(d): return _ring().encrypt(json.dumps(d).encode()).decode()

def open_data(blob):
    try: return json.loads(_ring().decrypt(blob.encode()))
    except Exception: return {}

def pii_seal(d): return seal_data(d)
def pii_open(blob): return open_data(blob) or None

SEALED = [('settings', 'k', 'v', "k IN ('amazon_cred','bestbuy_cred')"), ('ch_orders', 'id', 'pii', 'pii IS NOT NULL'),
          ('partners', 'id', 'bank_acct_sealed', 'bank_acct_sealed IS NOT NULL')]

def rekey_all():
    """re-seal every sealed value with the newest key (after a rotation); returns how many values were re-sealed"""
    ring, n = _ring(), 0
    paths = [MASTER] + [comp_path(r['id']) for r in _raw(MASTER).execute('SELECT id FROM companies').fetchall()]
    for path in paths:
        if not dbx.exists(path): continue
        c = _raw(path)
        for tb, kc, col, where in SEALED + ([('settings', 'k', 'v', "k IN (%s)" % ','.join("'%s'" % k for k in SECRET_SETTINGS))] if path == MASTER else []):
            try: rows = c.execute('SELECT %s, %s FROM %s WHERE %s' % (kc, col, tb, where)).fetchall()
            except Exception: continue
            for r in rows:
                try: c.execute('UPDATE %s SET %s=? WHERE %s=?' % (tb, col, kc), (ring.rotate(r[1].encode()).decode(), r[0])); n += 1
                except Exception: pass
        c.commit(); c.close()
    return n

def rotate_data_key(keep_old=1):
    """new data key first, re-seal everything, keep only `keep_old` older keys"""
    from cryptography.fernet import Fernet as _F
    keys = [_F.generate_key().decode()] + _data_keys()
    with open(DATA_KEYS, 'w') as fh: fh.write('\n'.join(keys) + '\n')
    n = rekey_all()
    with open(DATA_KEYS, 'w') as fh: fh.write('\n'.join(keys[:1 + keep_old]) + '\n')
    os.chmod(DATA_KEYS, 0o600)
    return n

def amz_get():
    r = q1("SELECT v FROM settings WHERE k='amazon_cred'")
    return open_data(r['v']) if r else {}

def amz_put(d):
    ex("INSERT OR REPLACE INTO settings(k,v) VALUES('amazon_cred',?)", seal_data(d))

AMZ_ENVS = ('prod', 'sandbox')          # two sets of keys, kept apart; data pulled with each is stored apart too
def amz_env(c=None):
    c = c if c is not None else amz_get()
    return c.get('mode') if c.get('mode') in AMZ_ENVS else 'prod'
def amz_sp(c=None, env=None):
    """the seller-API keys of one environment (default: the one switched on), with the sandbox flag set"""
    c = c if c is not None else amz_get(); env = env or amz_env(c)
    d = dict(c.get('sp' if env == 'prod' else 'sp_sandbox') or {}); d['sandbox'] = env == 'sandbox'; return d
def amz_store():
    db().executescript('CREATE TABLE IF NOT EXISTS amz_data(id INTEGER PRIMARY KEY, env TEXT, kind TEXT, key TEXT, data TEXT, synced_at TEXT, UNIQUE(env, kind, key));')

@app.route('/amazon/connect', methods=['GET', 'POST'])
def amazon_connect():
    c = amz_get(); ads = c.get('ads', {})
    if request.method == 'POST':
        f = request.form; act = f.get('act'); env = f.get('env') if f.get('env') in AMZ_ENVS else 'prod'
        slot = 'sp' if env == 'prod' else 'sp_sandbox'; sp = dict(c.get(slot) or {})
        if act == 'mode':
            c['mode'] = env; amz_put(c)
            flash(_('已切换到正式数据（Production）。') if env == 'prod' else _('已切换到测试数据（Sandbox）。'))
            return redirect(url_for('amazon_connect'))
        if act == 'sp_save':
            sp = dict(client_id=f.get('client_id', '').strip() or sp.get('client_id', ''), client_secret=f.get('client_secret', '').strip() or sp.get('client_secret', ''),
                      refresh_token=f.get('refresh_token', '').strip() or sp.get('refresh_token', ''), region=f.get('region') if f.get('region') in AMZ.SP_HOST else 'na')
            try:
                mk = AMZ.sp_test(dict(sp, sandbox=env == 'sandbox')); sp.update(ok=True, checked=datetime.now().isoformat(timespec='minutes'), markets=mk, err=None)
                flash(_('已连接亚马逊卖家账号（SP-API）。') if env == 'prod' else _('测试（Sandbox）钥匙连接正常。'))
            except Exception as e_:
                sp.update(ok=False, checked=datetime.now().isoformat(timespec='minutes'), err=str(e_)[:300]); flash(_('已保存，但连接测试没有通过：{e}').format(e=str(e_)[:200]))
            c[slot] = sp; amz_put(c)
            return redirect(url_for('amazon_connect') + '#sp-' + env)
        elif act == 'sp_sync':
            # pull recent orders with the keys of this environment; rows are stored under the environment, so switching loses nothing
            amz_store(); n = 0
            try:
                cred = amz_sp(c, env)
                for o in AMZ.sp_orders(cred, [m[0] for m in (cred.get('markets') or [])]):
                    oid = o.get('AmazonOrderId') or ''
                    if not oid: continue
                    ex('INSERT INTO amz_data(env,kind,key,data,synced_at) VALUES(?,?,?,?,?) ON CONFLICT(env,kind,key) DO UPDATE SET data=excluded.data, synced_at=excluded.synced_at',
                       env, 'order', oid, json.dumps(o), datetime.now().isoformat(timespec='seconds')); n += 1
                flash(_('同步了 {n} 个订单（{env}）。').format(n=n, env=_('正式') if env == 'prod' else _('测试')))
            except Exception as e_:
                flash(_('同步没有成功：{e}').format(e=str(e_)[:200]))
            return redirect(url_for('amazon_connect') + '#data')
        elif act == 'sp_clear_test':
            amz_store(); ex("DELETE FROM amz_data WHERE env='sandbox'"); flash(_('已清空测试数据。正式数据没有动。'))
            return redirect(url_for('amazon_connect') + '#data')
        elif act == 'ads_save':
            ads = dict(ads, client_id=f.get('client_id', '').strip() or ads.get('client_id', ''), client_secret=f.get('client_secret', '').strip() or ads.get('client_secret', ''),
                       region=f.get('region') if f.get('region') in AMZ.ADS_HOST else 'na')
            c['ads'] = ads; amz_put(c)
            if ads.get('client_id') and ads.get('client_secret'):
                st = secrets.token_urlsafe(16); session['amz_state'] = st
                return redirect(AMZ.ads_auth_url(ads, BASE_URL + '/amazon/ads/callback', st))
        elif act == 'ads_test' and ads.get('refresh_token'):
            try: ads.update(ok=True, profiles=AMZ.ads_profiles(ads), checked=datetime.now().isoformat(timespec='minutes'), err=None); flash(_('亚马逊广告 API 连接正常。'))
            except Exception as e_: ads.update(ok=False, err=str(e_)[:300]); flash(_('广告 API 测试没有通过：{e}').format(e=str(e_)[:200]))
            c['ads'] = ads; amz_put(c)
        elif act in ('sp_forget', 'ads_forget'):
            c.pop(slot if act == 'sp_forget' else 'ads', None); amz_put(c); flash(_('已删除保存的密钥。'))
        return redirect(url_for('amazon_connect'))
    view = lambda d: {k: (AMZ.mask(v) if k in ('client_secret', 'refresh_token') else v) for k, v in d.items()}
    amz_store(); mode = amz_env(c)
    counts = {e: q1("SELECT COUNT(*) n, MAX(synced_at) t FROM amz_data WHERE env=? AND kind='order'", e) for e in AMZ_ENVS}
    orders = []
    for r in q("SELECT * FROM amz_data WHERE env=? AND kind='order' ORDER BY synced_at DESC, id DESC LIMIT 50", mode):
        try: d = json.loads(r['data'])
        except Exception: d = {}
        tot = d.get('OrderTotal') or {}
        orders.append(dict(id=r['key'], date=(d.get('PurchaseDate') or '')[:10], status=d.get('OrderStatus') or '', channel=d.get('FulfillmentChannel') or '',
                           total=tot.get('Amount'), cur=tot.get('CurrencyCode') or '', market=AMZ.MARKETPLACES.get(d.get('MarketplaceId'), d.get('MarketplaceId') or '')))
    return render_template('amazon_connect.html', sp=view(c.get('sp') or {}), sps=view(c.get('sp_sandbox') or {}), mode=mode, ads=view(ads),
                           counts=counts, orders=orders, cb=BASE_URL + '/amazon/ads/callback', base=BASE_URL)

@app.route('/amazon/ads/callback')
def amazon_ads_cb():
    if not request.args.get('state') or request.args.get('state') != session.pop('amz_state', None): abort(400)
    c = amz_get(); ads = c.get('ads', {})
    if request.args.get('error'): flash(_('亚马逊没有授权：{e}').format(e=request.args.get('error_description') or request.args.get('error'))); return redirect(url_for('amazon_connect'))
    try:
        ads['refresh_token'] = AMZ.exchange_code(ads['client_id'], ads['client_secret'], request.args.get('code', ''), BASE_URL + '/amazon/ads/callback')
        ads.update(ok=True, profiles=AMZ.ads_profiles(ads), checked=datetime.now().isoformat(timespec='minutes'), err=None); flash(_('已连接亚马逊广告账号。'))
    except Exception as e_:
        ads.update(ok=False, err=str(e_)[:300]); flash(_('广告账号连接没有完成：{e}').format(e=str(e_)[:200]))
    c['ads'] = ads; amz_put(c)
    return redirect(url_for('amazon_connect'))

# ---- document centre: role guides in zh / en / fr, downloadable and e-mailable to a user ----
DOC_DIR = os.path.join(os.path.dirname(os.path.abspath(__file__)), 'docs')
DOCS = [dict(key='buyer', roles=('buyer',), title=N_('采购与物流专员使用指南'), desc=N_('订货、发货、海运、费用与收据；登录、微信通知、通行密钥、待办。'),
             files={'zh': ('guide-buyer-zh.pdf', '24 Portal 使用指南 - 采购与物流专员.pdf'), 'en': ('guide-buyer-en.pdf', '24 Portal guide - Purchasing and logistics.pdf'),
                    'fr': ('guide-buyer-fr.pdf', 'Guide 24 Portal - Achats et logistique.pdf')}),
        dict(key='incident', roles=('executive',), title=N_('安全事件应急预案'), desc=N_('发现、控制、调查、报告（24 小时内通知亚马逊）和恢复的步骤、分工与联系方式；每 6 个月复查。'),
             files={'zh': ('incident-response-zh.pdf', '安全事件应急预案 - Deux-Quatre Consultant.pdf'), 'en': ('incident-response-en.pdf', 'Security incident response plan - Deux-Quatre Consultant.pdf'),
                    'fr': ('incident-response-fr.pdf', 'Plan de réponse aux incidents - Deux-Quatre Consultant.pdf')}),
        dict(key='secpolicy', roles=('executive',), title=N_('信息安全与数据保护制度'), desc=N_('数据分级和处理记录、权限、设备使用、加密和密钥、日志、变更管理、漏洞管理、备份恢复、密码；每年复查。'),
             files={'zh': ('security-policy-zh.pdf', '信息安全与数据保护制度 - Deux-Quatre Consultant.pdf'), 'en': ('security-policy-en.pdf', 'Information security and data protection policy - Deux-Quatre Consultant.pdf')})]
DOC_LANGS = (('zh', '中文'), ('en', 'English'), ('fr', 'Français'))

def docs_for(role):
    return DOCS if role in ('admin', 'super') else [d for d in DOCS if role in d['roles']]

@app.route('/docs')
def docs_page():
    return render_template('docs.html', docs=docs_for(me()['role']), langs=DOC_LANGS)

@app.route('/docs/<key>/<lang>')
def doc_file(key, lang):
    d = next((x for x in docs_for(me()['role']) if x['key'] == key), None)
    if not d or lang not in d['files']: abort(404)
    fn, nice = d['files'][lang]
    return send_from_directory(DOC_DIR, fn, as_attachment=request.args.get('dl') == '1', download_name=nice, mimetype='application/pdf')

@app.route('/users/<int:uid>/send-guide', methods=['POST'])
def send_guide(uid):
    if not is_admin(): abort(403)
    t = mq1('SELECT * FROM users WHERE id=?', uid)
    if not t or not _can_see_user(t): abort(403)
    # the e-mail and the guide go out in the recipient's own language setting, unless the sender picked one
    lang = request.form.get('lang') if request.form.get('lang') in dict(DOC_LANGS) else NT.user_lang(t)
    if lang not in dict(DOC_LANGS): lang = 'en'
    ds = [d for d in DOCS if t['role'] in d['roles']]
    to = t['notify_email'] or (t['username'] if '@' in t['username'] else None)
    if not ds or not to: flash(_('这个用户没有对应的使用指南，或没有邮箱。')); return redirect(url_for('users'))
    if not NT.has_email(): flash(_('服务器还没开通发邮件。')); return redirect(url_for('users'))
    name = t['display_name'] or t['username']
    subj = {'zh': '24 Portal 使用指南', 'en': '24 Portal user guide', 'fr': 'Guide d’utilisation 24 Portal'}[lang]
    body = {'zh': '%s，你好：\n\n附件是 24 Portal 的使用指南，里面有登录、微信通知、待办、批次进度、费用和收据的图文说明。\n\n登录地址：%s\n\n有问题随时联系。\n',
            'en': 'Hi %s,\n\nAttached is the 24 Portal user guide, with illustrated steps for signing in, WeChat notifications, to-dos, batch progress, costs and receipts.\n\nSign in at: %s\n\nLet me know if you have any questions.\n',
            'fr': 'Bonjour %s,\n\nVous trouverez ci-joint le guide d’utilisation de 24 Portal : connexion, notifications WeChat, tâches, suivi des lots, coûts et reçus, avec illustrations.\n\nConnexion : %s\n\nN’hésitez pas si vous avez des questions.\n'}[lang] % (name, BASE_URL)
    att = []
    for d in ds:
        fn, nice = d['files'][lang]
        with open(os.path.join(DOC_DIR, fn), 'rb') as fh: att.append((nice, fh.read(), 'application/pdf'))
    try:
        NT.send_email(to, subj, body, attachments=att, reply_to=me()['notify_email'] or me()['username'], lang=lang)   # header, footer and button in the guide's language
        flash(_('已把使用指南发到 {to}。').format(to=to))
    except Exception as e_:
        app.logger.warning('guide mail failed: %s', e_); flash(_('邮件没有发出去：{e}').format(e=str(e_)[:150]))
    return redirect(url_for('users'))

def can_edit_perm(t):
    """Nobody changes their own role or permissions; only admins change others; only the super admin changes admins."""
    u = me()
    if not u or not t or t['id'] == u['id'] or not can_users() or session.get('imp_from'): return False
    if u['role'] == 'super': return True                       # the super admin can change anyone else
    if t['role'] in ('super', 'admin'): return False           # a company admin changes everyone else in the company, not other admins
    return _can_see_user(t)

def role_choices(t):
    """Roles this person may be switched to by the current user."""
    u = me()
    if t['role'] in PARTNER_ROLES: return [r for r in ROLES if r[0] in PARTNER_ROLES]
    return [r for r in ROLES if r[0] not in PARTNER_ROLES and (r[0] != 'super' or u['role'] == 'super')]

# ---- view as another user (support): super -> anyone, company admin -> staff, buyers and partners of their company ----
def can_view_as(t):
    u = me()
    if not u or not t or t['id'] == u['id'] or session.get('imp_from'): return False
    if u['role'] == 'super': return True
    return u['role'] == 'admin' and t['role'] in ('executive', 'finance', 'operator', 'buyer', 'warehouse') + PARTNER_ROLES and _can_see_user(t)

@app.route('/users/<int:uid>/view-as', methods=['POST'])
def imp_start(uid):
    t = mq1('SELECT * FROM users WHERE id=?', uid)
    if not can_view_as(t): abort(403)
    orig = me(); cid = session.get('cid'); keep = {k: session[k] for k in ('_csrf', 'lang') if k in session}
    mex('INSERT INTO imp_log(admin_id,user_id,started_at,ip) VALUES(?,?,?,?)', orig['id'], t['id'], datetime.now().isoformat(timespec='seconds'), request.headers.get('X-Real-IP', request.remote_addr))
    session.clear(); session.update(keep); session.permanent = True
    session['uid'] = t['id']; session['imp_from'] = orig['id']; session['imp_cid'] = cid
    if t['role'] in PARTNER_ROLES: session['cid'] = t['company_id']; return redirect(url_for('partner_home'))
    session['cid'] = cid
    return redirect('/')

@app.route('/view-as/exit', methods=['POST'])
def imp_exit():
    orig = session.get('imp_from')
    if not orig: return redirect('/')
    who = session.get('uid'); cid = session.get('imp_cid'); keep = {k: session[k] for k in ('_csrf', 'lang') if k in session}
    mex('UPDATE imp_log SET ended_at=? WHERE id=(SELECT MAX(id) FROM imp_log WHERE admin_id=? AND user_id=?)', datetime.now().isoformat(timespec='seconds'), orig, who)
    session.clear(); session.update(keep); session.permanent = True; session['uid'] = orig
    if cid: session['cid'] = cid
    return redirect(url_for('users'))

@app.route('/users', methods=['GET', 'POST'])
def users():
    if not is_admin(): abort(403)
    link = None; me_ = me(); cid = session['cid']
    mine = {c['id'] for c in my_companies()}
    if request.method == 'POST':
        f = request.form; act = f.get('act')
        try:
            if act == 'add':
                role = f.get('role') if f.get('role') in dict(ROLES) else 'operator'
                if role == 'super' and not is_super(): abort(403)
                pid_ = inum(f.get('partner_id'))
                if role in PARTNER_ROLES and not pid_: raise ValueError('partner')
                email = norm(f.get('email'))
                old = mq1('SELECT * FROM users WHERE username=?', email)
                if old and not (old['role'] in STAFF_ROLES[1:] and role in STAFF_ROLES[1:]): raise ValueError('taken')   # staff can belong to several companies; nobody else is shared
                u = create_user(email, role)
                if not old: mex('UPDATE users SET role=? WHERE id=?', role, u['id'])
                if role in PARTNER_ROLES: mex('UPDATE users SET partner_id=?, company_id=? WHERE id=?', pid_, cid, u['id'])
                elif role != 'super':
                    picked = {inum(x) for x in f.getlist('cos')} & mine or {cid}
                    for c_ in picked: mex('INSERT OR IGNORE INTO memberships VALUES(?,?)', u['id'], c_)
                ph_ = NT.norm_phone(f.get('phone', '')) if f.get('phone', '').strip() else None
                if ph_ and not mq1('SELECT 1 FROM users WHERE phone=? AND id!=?', ph_, u['id']): mex('UPDATE users SET phone=? WHERE id=?', ph_, u['id'])
                elif f.get('phone', '').strip(): flash(_('手机号没有保存：格式不对或已被其他账号使用。'))
                if f.get('display_name', '').strip(): mex('UPDATE users SET display_name=? WHERE id=?', f.get('display_name').strip()[:60], u['id'])
                if not old: mex('UPDATE users SET notify_ch=? WHERE id=?', default_channels(email, ph_), u['id'])
                if not old: mex('UPDATE users SET lang=? WHERE id=?', f.get('ulang') if f.get('ulang') in ('zh', 'en', 'fr') else ('zh' if (ph_ or '').startswith('+86') else 'en'), u['id'])
                link = (u['username'], new_setup_link(u['id']))
            elif act == 'perm':
                uid = inum(f.get('uid')); t = mq1('SELECT * FROM users WHERE id=?', uid) or abort(404)
                if not can_edit_perm(t): abort(403)
                role = f.get('role') if f.get('role') in dict(role_choices(t)) else t['role']
                base = ROLE_PERMS.get(role, {}); extra = {}
                for k, _l, _d in PERM_MODS:
                    v = inum(f.get('p_' + k))
                    if base and k != 'users' and v in (0, 1, 2) and v != base[k]: extra[k] = v
                mex('UPDATE users SET role=?, perms=? WHERE id=?', role, json.dumps(extra) if extra and role not in ('admin', 'super') else None, uid)
                if f.get('ulang') in ('zh', 'en', 'fr'): mex('UPDATE users SET lang=? WHERE id=?', f.get('ulang'), uid)
                if role == 'super': mex('DELETE FROM memberships WHERE user_id=?', uid)
                elif t['role'] == 'super': mex('INSERT OR IGNORE INTO memberships VALUES(?,?)', uid, cid)
                app.logger.info('perm change by %s on user %s: %s %s', me_['id'], uid, role, json.dumps(extra))
                flash(_('已更新 {who} 的身份和权限。').format(who=t['display_name'] or t['username']))
            elif act == 'memb' and is_super():
                uid = inum(f.get('uid')); t = mq1('SELECT * FROM users WHERE id=?', uid) or abort(404)
                if t['role'] not in PARTNER_ROLES and t['role'] != 'super':
                    mex('DELETE FROM memberships WHERE user_id=?', uid)
                    for c_ in {inum(x) for x in f.getlist('cos')}:
                        if c_: mex('INSERT OR IGNORE INTO memberships VALUES(?,?)', uid, c_)
                    flash(_('已更新这个人可以进入的公司。'))
            elif act in ('link', 'unlink', 'delete'):
                uid = inum(f.get('uid')); t = mq1('SELECT * FROM users WHERE id=?', uid) or abort(404)
                if not _can_see_user(t): abort(403)
                if act == 'link': link = (t['username'], new_setup_link(t['id']))
                elif act == 'unlink': mex('UPDATE users SET google_sub=NULL, google_email=NULL WHERE id=?', uid)
                elif uid == session['uid']: flash(_('不能删除自己。'))
                elif t['role'] in PARTNER_ROLES or t['role'] == 'super':
                    mex('DELETE FROM users WHERE id=?', uid)
                else:
                    mex('DELETE FROM memberships WHERE user_id=? AND company_id=?', uid, cid)
                    if not mq1('SELECT 1 FROM memberships WHERE user_id=?', uid): mex('DELETE FROM users WHERE id=?', uid)
        except ValueError as e_:
            flash(_('伙伴账号必须选择所属伙伴。') if str(e_) == 'partner' else _('这个邮箱已被其他账号使用。') if str(e_) == 'taken' else _('请输入有效的邮箱。'))
    show_all = is_super() and request.args.get('all')
    rows = mq('SELECT * FROM users ORDER BY is_test, id') if show_all else mq(
        'SELECT * FROM users WHERE (company_id=? AND role IN (?,?)) OR id IN (SELECT user_id FROM memberships WHERE company_id=?) ORDER BY is_test, id', cid, *PARTNER_ROLES, cid)
    pn = {p['id']: p['name'] for p in q('SELECT id, name FROM partners')}
    mem = {}
    for m in mq('SELECT * FROM memberships'): mem.setdefault(m['user_id'], set()).add(m['company_id'])
    cname = {c['id']: c['name'] for c in mq('SELECT * FROM companies')}
    tcount = {tb: q1(f'SELECT COUNT(*) n FROM {tb} WHERE is_test=1')['n'] for tb in ('partners', 'products', 'orders', 'moves', 'analyses')}
    tcount['users'] = mq1('SELECT COUNT(*) n FROM users WHERE is_test=1 AND (company_id=? OR id IN (SELECT user_id FROM memberships WHERE company_id=?))', cid, cid)['n']
    return render_template('users.html', rows=rows, link=link, prov=providers(), ROLES=[r for r in ROLES if r[0] != 'super' or is_super()], pn=pn, mem=mem, cname=cname,
                           plist=q('SELECT * FROM partners ORDER BY name'), tcount=tcount, show_all=show_all, cos=my_companies(), all_cos=mq('SELECT * FROM companies ORDER BY id'))

# ---- companies (super admin) and the company switcher ----
@app.route('/company/switch', methods=['POST'])
def company_switch():
    cid = inum(request.form.get('cid'))
    if cid in {c['id'] for c in my_companies()}: session['cid'] = cid
    return redirect(safe_next(request.form.get('next') or '/'))

# Company profile: everything a bank, a marketplace, a carrier or customs asks for when opening an account.
# (key, label, kind, regions) - regions: '' = everyone, 'CA' / 'QC' / 'US' / 'CN' = only shown for that country
CO_GROUPS = [
    (N_('基本信息'), [('legal_name', N_('法定名称（注册全称）'), 'text', ''), ('name_local', N_('中文名 / 其他语言名称'), 'text', ''),
                   ('dba', N_('经营名称 / 品牌（DBA）'), 'text', ''), ('country', N_('注册国家 / 地区'), 'country', ''),
                   ('entity', N_('公司类型'), 'entity', ''), ('incorporated', N_('成立日期'), 'date', ''),
                   ('industry', N_('行业类别'), 'industry', ''), ('employees', N_('员工人数'), 'text', ''),
                   ('scope', N_('经营范围 / 主营产品（做什么）'), 'area', ''), ('website', N_('网站'), 'text', '')]),
    (N_('地址'), [('addr', N_('注册地址（街道、门牌号）'), 'text', ''), ('addr2', N_('单元 / 楼层'), 'text', ''), ('city', N_('城市'), 'text', ''),
               ('region', N_('省 / 州'), 'text', ''), ('postal', N_('邮编'), 'text', ''),
               ('ship_addr', N_('经营 / 收货地址（和注册地址不同时填写）'), 'area', ''), ('return_addr', N_('退货地址'), 'area', '')]),
    (N_('联系人'), [('phone', N_('公司电话'), 'text', ''), ('email', N_('公司邮箱'), 'text', ''), ('contact', N_('负责人 / 联系人'), 'text', ''),
                 ('contact_title', N_('职位'), 'text', ''), ('contact_phone', N_('联系人电话'), 'text', ''), ('ap_email', N_('财务 / 发票邮箱'), 'text', '')]),
    (N_('税号与登记号'), [('bn', N_('Business Number（BN，9 位）'), 'text', 'CA'), ('gst', N_('GST/HST 号（BN + RT0001）'), 'text', 'CA'),
                     ('qst', N_('QST 号（魁北克销售税）'), 'text', 'QC'), ('neq', N_('NEQ（魁北克企业号）'), 'text', 'QC'),
                     ('corp_no', N_('公司注册号（联邦 / 省）'), 'text', 'CA'), ('rm', N_('进出口账号（BN + RM0001）'), 'text', 'CA'),
                     ('ein', N_('EIN（联邦税号）'), 'text', 'US'), ('state_id', N_('州税号 / 销售税许可证'), 'text', 'US'),
                     ('reseller', N_('转售证书（Resale certificate）'), 'text', 'US'), ('cbp', N_('CBP 进口商号'), 'text', 'US'),
                     ('uscc', N_('统一社会信用代码（18 位）'), 'text', 'CN'), ('vat_type', N_('增值税纳税人类型'), 'vat', 'CN'),
                     ('customs_code', N_('海关编码（10 位）'), 'text', 'CN'), ('legal_rep', N_('法定代表人'), 'text', 'CN'),
                     ('reg_capital', N_('注册资本'), 'text', 'CN'), ('duns', N_('邓白氏编码（D-U-N-S）'), 'text', ''),
                     ('eori', N_('EORI（发往欧洲时）'), 'text', ''), ('vat_other', N_('其他税号'), 'text', '')]),
    (N_('银行（收付款）'), [('bank', N_('银行名称'), 'text', ''), ('bank_holder', N_('账户名'), 'text', ''), ('bank_branch', N_('分行 / 网点'), 'text', ''),
                        ('bank_inst', N_('机构号 + 分行号（Institution / Transit）'), 'text', 'CA'), ('bank_aba', N_('ABA 路由号'), 'text', 'US'),
                        ('bank_cnaps', N_('联行号（CNAPS）'), 'text', 'CN'), ('swift', N_('SWIFT / BIC'), 'text', ''),
                        ('bank_acct', N_('账号（加密保存，只显示后 4 位）'), 'secret', ''), ('bank_cur', N_('账户币种'), 'text', '')]),
]
CO_COUNTRY = [('CA', N_('加拿大')), ('QC', N_('加拿大 · 魁北克')), ('US', N_('美国')), ('CN', N_('中国大陆')), ('HK', N_('中国香港')),
              ('OT', N_('其他'))]
CO_ENTITY = {'CA': ['Inc. / Corp. / Ltée', 'Sole proprietorship', 'Partnership', 'Non-profit'], 'QC': ['Inc. / Corp. / Ltée', 'Entreprise individuelle', 'Société en nom collectif', 'OBNL'],
             'US': ['LLC', 'C-Corp', 'S-Corp', 'Sole proprietorship', 'Partnership'], 'CN': ['有限责任公司', '股份有限公司', '个人独资企业', '合伙企业', '个体工商户'],
             'HK': ['Private Limited Company', 'Sole proprietorship', 'Partnership'], 'OT': ['Company', 'Sole proprietorship', 'Partnership']}
CO_INDUSTRY = [N_('电商零售'), N_('批发 / 分销'), N_('品牌商'), N_('制造 / 工厂'), N_('进出口贸易'), N_('物流 / 货代'), N_('咨询服务'), N_('其他')]
CO_VAT = [N_('一般纳税人'), N_('小规模纳税人')]

app.jinja_env.globals.update(CO_GROUPS=CO_GROUPS, CO_COUNTRY=CO_COUNTRY, CO_ENTITY=CO_ENTITY, CO_INDUSTRY=CO_INDUSTRY, CO_VAT=CO_VAT)

def co_profile(c):
    try: p = json.loads(c['profile'] or '{}') if c and 'profile' in c.keys() else {}
    except Exception: p = {}
    if p.get('bank_acct_sealed'):
        try: p['bank_acct_mask'] = '•••• ' + open_data(p['bank_acct_sealed']).get('n', '')[-4:]
        except Exception: p['bank_acct_mask'] = '••••'
    return p

def co_profile_from_form(f, old=None):
    p = dict(old or {}); p.pop('bank_acct_mask', None)
    for _g, fields in CO_GROUPS:
        for k, _l, kind, _r in fields:
            if kind == 'secret':
                v = f.get(k, '').strip().replace(' ', '')
                if v: p['bank_acct_sealed'] = seal_data({'n': v[:40]})
                elif f.get(k + '_clear'): p.pop('bank_acct_sealed', None)
                continue
            if k in f: p[k] = f.get(k, '').strip()[:2000 if kind == 'area' else 200]
    return p

def can_edit_company(cid):
    u = me()
    return bool(u and (u['role'] == 'super' or (u['role'] == 'admin' and cid in {c['id'] for c in my_companies()})))

@app.route('/company/profile', methods=['GET', 'POST'])
def company_profile():
    cid = inum(request.values.get('id')) or session.get('cid')
    c = mq1('SELECT * FROM companies WHERE id=?', cid) or abort(404)
    if cid not in {x['id'] for x in my_companies()}: abort(403)
    edit = can_edit_company(cid)
    if request.method == 'POST':
        if not edit: abort(403)
        name = request.form.get('name', '').strip() or c['name']
        mex('UPDATE companies SET name=?, profile=? WHERE id=?', name[:120], json.dumps(co_profile_from_form(request.form, co_profile(c)), ensure_ascii=False), cid)
        flash(_('公司资料已保存。')); return redirect(url_for('company_profile', id=cid))
    return render_template('company_profile.html', c=c, p=co_profile(c), edit=edit, new=False)

@app.route('/companies', methods=['GET', 'POST'])
def companies():
    if request.method == 'POST':
        f = request.form; name = f.get('name', '').strip()
        if f.get('act') == 'rename' and name: mex('UPDATE companies SET name=? WHERE id=?', name, inum(f.get('id')))
        elif f.get('act') == 'add':
            if not name: flash(_('请填写公司名称。'))
            else:
                slug = re.sub(r'[^a-z0-9]+', '-', name.lower()).strip('-') or 'co'
                nid = mex('INSERT INTO companies(name,slug,created_at,profile) VALUES(?,?,?,?)', name, slug, datetime.now().isoformat(timespec='seconds'),
                          json.dumps(co_profile_from_form(f), ensure_ascii=False)).lastrowid
                init_company_db(comp_path(nid)); _inited.add(nid)
                session['cid'] = nid; flash(_('已创建公司 {n}，现在你在这家公司里。').format(n=name))
                return redirect('/')
        return redirect('/companies')
    if request.args.get('new'): return render_template('company_profile.html', c=None, p={}, edit=True, new=True)
    rows = []
    for c in mq('SELECT * FROM companies ORDER BY id'):
        n_users = mq1('SELECT COUNT(*) n FROM memberships WHERE company_id=?', c['id'])['n'] + mq1('SELECT COUNT(*) n FROM users WHERE company_id=?', c['id'])['n']
        try:
            d = dbx.connect(comp_path(c['id'])); n_prod = d.execute('SELECT COUNT(*) FROM products').fetchone()[0]; n_ord = d.execute('SELECT COUNT(*) FROM orders').fetchone()[0]; d.close()
        except sqlite3.Error: n_prod = n_ord = 0
        rows.append(dict(c=c, users=n_users, products=n_prod, orders=n_ord))
    return render_template('companies.html', rows=rows)

@app.route('/settings/login', methods=['GET', 'POST'])
def login_settings():
    if request.method == 'POST':
        f = request.form
        if f.get('act') == 'twilio':
            for k in ('twilio_sid', 'twilio_from', 'twilio_msg_sid', 'twilio_verify_sid'):
                v = (f.get(k) or '').strip()
                if v: gput(k, v[:120])
                elif f.get(k + '_clear'): mex('DELETE FROM settings WHERE k=?', k)
            tok = (f.get('twilio_token') or '').strip()
            if tok: gput('twilio_token', seal_data({'v': tok}))
            if (f.get('sms_daily_limit') or '').strip().isdigit(): gput('sms_daily_limit', str(min(int(f.get('sms_daily_limit')), 10000)))
            if (f.get('sms_monthly_limit') or '').strip().isdigit(): gput('sms_monthly_limit', str(min(int(f.get('sms_monthly_limit')), 100000)))
            flash(_('短信设置已保存。'))
            if f.get('test') and me()['phone']:
                try: ok = NT.send_sms(me()['phone'], _in(NT.user_lang(me()), '24 Portal 测试短信：收到说明短信已开通。'))
                except Exception as e_: ok = False; flash(str(e_)[:200])
                flash(_('测试短信已发出。') if ok else _('测试短信没有发出，请检查 SID、Token 和发送号码。'))
        elif f.get('act') == 'twilio_clear':
            mex("DELETE FROM settings WHERE k IN ('twilio_sid','twilio_token','twilio_from','twilio_msg_sid','twilio_verify_sid')"); flash(_('已清除 Twilio 设置。'))
        elif f.get('act') == 'sms':
            for k in ('firebase_api_key', 'firebase_auth_domain', 'firebase_project_id'):
                v = (f.get(k) or '').strip()
                if v: gput(k, v[:200])
            if (f.get('sms_daily_limit') or '').strip().isdigit(): gput('sms_daily_limit', str(min(int(f.get('sms_daily_limit')), 10000)))
            flash(_('短信设置已保存。'))
        elif f.get('act') == 'sms_clear':
            mex("DELETE FROM settings WHERE k IN ('firebase_api_key','firebase_auth_domain','firebase_project_id')"); flash(_('已清除 Firebase 设置。'))
        elif f.get('act') == 'clear':
            mex("DELETE FROM settings WHERE k IN ('google_client_id','google_client_secret')"); flash(_('已清除 Google 登录设置。'))
        else:
            cid = (f.get('client_id') or '').strip(); sec = (f.get('client_secret') or '').strip()
            if cid: mex('INSERT OR REPLACE INTO settings(k,v) VALUES(?,?)', 'google_client_id', cid)
            if sec: mex('INSERT OR REPLACE INTO settings(k,v) VALUES(?,?)', 'google_client_secret', sec)
            flash(_('已保存。'))
        return redirect(url_for('login_settings'))
    gid, gsec = google_creds()
    return render_template('login_settings.html', gid=gid or '', has_secret=bool(gsec), redirect_uri=BASE_URL + '/auth/google/callback',
                           from_env=bool(os.environ.get('GOOGLE_CLIENT_ID')),
                           fb=dict(api_key=gsetting('firebase_api_key') or '', auth_domain=gsetting('firebase_auth_domain') or '', project_id=gsetting('firebase_project_id') or ''),
                           fb_on=bool(SMS.firebase_config(sms_get)), show_twilio=bool(os.environ.get('SHOW_TWILIO')), sms_limit=SMS.daily_limit(sms_get), sms_used=SMS.used_today(sms_get), sms_mlimit=SMS.monthly_limit(sms_get), sms_mused=SMS.used_month(sms_get),
                           tw=dict(sid=NT.env('TWILIO_SID') or '', has_token=bool(NT.env('TWILIO_TOKEN')), frm=NT.env('TWILIO_FROM') or '', msg=NT.env('TWILIO_MSG_SID') or '',
                                   verify=NT.env('TWILIO_VERIFY_SID') or '', on=NT.has_sms(), env=bool(os.environ.get('TWILIO_SID'))),
                           sms_hist=[(r['k'][10:], r['v']) for r in mq("SELECT k, v FROM settings WHERE k LIKE 'sms_count:%' ORDER BY k DESC LIMIT 14")])

@app.route('/test-data', methods=['POST'])
def test_data():
    if me()['is_test']:
        flash(_('请用正式管理员账号删除测试数据。')); return redirect('/users')
    n = purge_test_data()
    flash(_('已删除全部测试数据：{n} 条记录。').format(n=n)); return redirect('/users')

def purge_test_data():
    n = 0; cid = session['cid']
    toids = [r['id'] for r in q('SELECT id FROM orders WHERE is_test=1')]
    tpids = [r['id'] for r in q('SELECT id FROM products WHERE is_test=1')]
    tparts = [r['id'] for r in q('SELECT id FROM partners WHERE is_test=1')]
    for oid in toids:
        for c in q('SELECT receipt FROM costs WHERE order_id=?', oid):
            if c['receipt']:
                try: os.remove(os.path.join(UPLOADS, c['receipt']))
                except OSError: pass
        for x in q('SELECT fn FROM files WHERE order_id=?', oid):
            try: os.remove(os.path.join(UPLOADS, x['fn']))
            except OSError: pass
        for tb in ('costs', 'steps', 'order_lines', 'outbound', 'files', 'step_log'): n += ex(f'DELETE FROM {tb} WHERE order_id=?', oid).rowcount
    for pid in tpids:
        n += ex('DELETE FROM order_lines WHERE product_id=?', pid).rowcount
        n += ex('DELETE FROM moves WHERE product_id=?', pid).rowcount
    for xid in tparts:
        ex('UPDATE products SET supplier_id=NULL WHERE supplier_id=?', xid); ex('UPDATE orders SET supplier_id=NULL WHERE supplier_id=?', xid)
        ex('UPDATE orders SET forwarder_id=NULL WHERE forwarder_id=?', xid); ex('UPDATE moves SET partner_id=NULL WHERE partner_id=?', xid)
    for tb in ('moves', 'products', 'orders', 'partners', 'analyses'):
        n += ex(f'DELETE FROM {tb} WHERE is_test=1').rowcount
    ids = [r['id'] for r in mq('SELECT id FROM users WHERE is_test=1 AND (company_id=? OR id IN (SELECT user_id FROM memberships WHERE company_id=?))', cid, cid)]
    for uid in ids:
        mex('DELETE FROM memberships WHERE user_id=?', uid); n += mex('DELETE FROM users WHERE id=?', uid).rowcount
    return n

# ---- partner portal ----
@app.route('/p')
def partner_home():
    u = me()
    if u['role'] not in PARTNER_ROLES: return redirect('/')
    p = q1('SELECT * FROM partners WHERE id=?', u['partner_id'])
    if not p: return render_template('partner_home.html', p=None)
    buys = q("SELECT moves.date, moves.qty, moves.price, moves.ref, products.sku, products.name, products.variant FROM moves JOIN products ON products.id=moves.product_id "
             "WHERE moves.partner_id=? AND moves.type='sale' ORDER BY moves.date DESC, moves.id DESC", p['id'])
    bysku = {}
    for b in buys:
        x = bysku.setdefault(b['sku'], dict(sku=b['sku'], name=b['name'], variant=b['variant'], n=0, rev=0.0))
        x['n'] += b['qty'] or 0; x['rev'] += (b['qty'] or 0) * (b['price'] or 0)
    ships = []
    for o in q('SELECT * FROM orders WHERE supplier_id=? OR forwarder_id=? ORDER BY order_date DESC', p['id'], p['id']):
        c = compute(o); ships.append(c)
    prods = q('SELECT sku, name, variant, status FROM products WHERE supplier_id=? ORDER BY brand, category, id', p['id'])
    return render_template('partner_home.html', p=p, buys=buys, bysku=list(bysku.values()), ships=ships, prods=prods, status_label=status_label,
                           total=sum(x['rev'] for x in bysku.values()), units=sum(x['n'] for x in bysku.values()))

@app.route('/p/team', methods=['GET', 'POST'])
def partner_team():
    u = me()
    if u['role'] != 'partner_admin': abort(403)
    link = None
    if request.method == 'POST':
        f = request.form
        if f.get('act') == 'add':
            try:
                nu = create_user(f.get('email'), 'partner_user')
                if nu['role'] not in PARTNER_ROLES or (nu['partner_id'] and (nu['partner_id'] != u['partner_id'] or nu['company_id'] != u['company_id'])):
                    flash(_('这个邮箱已被其他账号使用。'))
                else:
                    mex('UPDATE users SET role=?, partner_id=?, company_id=?, is_test=? WHERE id=?', 'partner_user', u['partner_id'], u['company_id'], u['is_test'], nu['id'])
                    link = (nu['username'], new_setup_link(nu['id']))
            except ValueError:
                flash(_('请输入有效的邮箱。'))
        elif f.get('act') in ('delete', 'link'):
            t = mq1("SELECT * FROM users WHERE id=? AND partner_id=? AND role='partner_user'", inum(f.get('uid')), u['partner_id'])
            if t and f.get('act') == 'delete': mex('DELETE FROM users WHERE id=?', t['id'])
            elif t: link = (t['username'], new_setup_link(t['id']))
    rows = mq('SELECT * FROM users WHERE partner_id=? AND company_id=? ORDER BY role, id', u['partner_id'], u['company_id'])
    return render_template('partner_team.html', rows=rows, link=link)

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
    todo = [c for c in comps if not c['received'] and c['cur_step'] in (None, 'order')]
    return render_template('dashboard.html', todo=todo, comps=comps, fx=fx, k=k, status_label=status_label, today=date.today().isoformat(), stats=brand_stats(ps), alerts=alerts, nprod=len(ps))

@app.route('/fx/refresh', methods=['POST'])
def fx_refresh():
    ex('DELETE FROM fx'); [live_rate(c) for c in ['CNY', 'USD', 'EUR']]
    return redirect(request.form.get('next') or '/')

# ---- orders ----
@app.route('/orders/new', methods=['GET', 'POST'])
def order_new():
    if request.method == 'POST':
        f = request.form
        tk = f.get('template') if f.get('template') in all_tpls() else 'snow-melt-mat'
        n = q1('SELECT COUNT(*) n FROM orders')['n'] + 1
        code = f.get('code', '').strip() or f'PO-{date.today():%y%m}-{n:02d}'
        sp = q1('SELECT * FROM partners WHERE id=?', inum(f.get('supplier_id')))
        cur = ex('''INSERT INTO orders(code,template,supplier,product,sku,qty,unit_price,price_currency,order_date,fx_mode,custom_rates,notes,created_at)
                    VALUES(?,?,?,?,?,?,?,?,?,?,?,?,?)''', code, tk, sp['name'] if sp else f.get('supplier', '').strip(),
                 '', '', 0, 0, f.get('price_currency', 'USD'), f.get('order_date') or date.today().isoformat(), 'live', '{}', f.get('notes', ''),
                 datetime.now().isoformat(timespec='seconds'))
        oid_ = cur.lastrowid
        cno = f.get('contract_no', '').strip()
        ex('UPDATE orders SET supplier_id=?, forwarder_id=?, contract_no=?, warehouse_id=? WHERE id=?', sp['id'] if sp else None, inum(f.get('forwarder_id')),
           cno or None, inum(f.get('warehouse_id')), oid_)
        ex('UPDATE orders SET lane=? WHERE id=?', f.get('lane') if f.get('lane') in ETA.LANES else None, oid_)
        for key, _n_, _h_ in tpl(tk)['steps']:
            ex('INSERT INTO steps(order_id,key) VALUES(?,?)', oid_, key)
        if cno: ex("UPDATE steps SET ref=? WHERE order_id=? AND key='order'", cno, oid_)
        if f.get('delivery'): ex("UPDATE steps SET plan_end=? WHERE order_id=? AND key='production'", f.get('delivery'), oid_)
        ex("UPDATE steps SET start_date=? WHERE order_id=? AND key='order'", f.get('order_date') or date.today().isoformat(), oid_)
        for pid_, qv, pv in zip(f.getlist('line_pid'), f.getlist('line_qty'), f.getlist('line_price')):
            if inum(pid_) and inum(qv): ex('INSERT INTO order_lines(order_id,product_id,qty,unit_price) VALUES(?,?,?,?)', oid_, inum(pid_), inum(qv), num(pv, 0) if can_cost() else ((q1('SELECT cost FROM products WHERE id=?', inum(pid_)) or {'cost': 0})['cost'] or 0))
        pend = session.get('pend_files', {})
        fk = f.get('pending_file')
        if fk and fk in pend:
            p_ = pend.pop(fk); session['pend_files'] = pend
            ex('INSERT INTO files(order_id,step_key,kind,fn,orig,uploaded_at,extracted,uid) VALUES(?,?,?,?,?,?,?,?)', oid_, 'order', 'contract', fk, p_['orig'],
               datetime.now().isoformat(timespec='seconds'), p_.get('found'), session.get('uid'))
        try:
            nn = notify_new_batch(oid_)
            if nn: flash(_('已通知 {n} 位采购与物流专员（邮件 / 短信 / 微信）。').format(n=nn))
        except Exception as e_: app.logger.warning('batch notify failed: %s', e_)
        return redirect(url_for('order_view', oid=oid_))
    return render_order_new()

def render_order_new(pre=None):
    return render_template('order_new.html', lanes=ETA.LANES, templates=all_tpls(), currencies=CURRENCIES, today=date.today().isoformat(), sups=partners_of('supplier'),
                           fwds=partners_of('forwarder'), whs=q('SELECT * FROM warehouses ORDER BY code'), pre=pre or {},
                           allp=q('SELECT id, sku, name, variant, supplier_id FROM products ORDER BY brand, id'), ocr=docs.has_ocr())

def save_upload(file):
    if not file or not file.filename: return None, None
    ext = file.filename.rsplit('.', 1)[-1].lower() if '.' in file.filename else ''
    if ext not in ALLOWED: raise ValueError(_('不支持的文件类型。'))
    fn = uuid.uuid4().hex + '.' + ext
    file.save(os.path.join(UPLOADS, fn))
    return fn, (secure_filename(file.filename) or ('file.' + ext))

def read_doc(fn):
    text, how = docs.extract_text(os.path.join(UPLOADS, fn))
    d = docs.parse(text, q('SELECT id, sku, name, variant, asin FROM products'), q('SELECT id, name, type FROM partners'))
    d['how'] = how; d['chars'] = len(text.strip())
    return d

@app.route('/orders/import', methods=['POST'])
def order_import():
    try:
        fn, orig = save_upload(request.files.get('doc'))
        if not fn: raise ValueError(_('请选择文件。'))
    except ValueError as e_:
        flash(str(e_)); return redirect(url_for('order_new'))
    d = read_doc(fn)
    pend = session.get('pend_files', {}); pend[fn] = dict(orig=orig, found=json.dumps(d['found'], ensure_ascii=False))
    session['pend_files'] = dict(list(pend.items())[-5:])
    if not d['chars']:
        flash(_('读不出这个文件里的文字（可能是扫描件，服务器还没装文字识别）。文件已经留作附件，请手动填写。'))
    elif not d['lines']:
        flash(_('读到了文字，但没找到"数量 × 单价 = 金额"的产品行。已填好能识别的信息，产品请手动选择。'))
    else:
        nm = sum(1 for l in d['lines'] if not l['product_id'])
        flash(_('从文件里读到 {n} 行产品').format(n=len(d['lines'])) + (_('，其中 {m} 行没对上 SKU，请选择或新建产品。').format(m=nm) if nm else _('，请核对后创建。')))
    d['pending_file'] = fn; d['orig'] = orig
    return render_order_new(d)

@app.route('/orders/<int:oid>/file', methods=['POST'])
def order_file(oid):
    o = get_order(oid); f = request.form; key = f.get('step_key') or 'order'
    if key not in [k for k, _n_, _h_ in tpl(o['template'])['steps']]: abort(404)
    try:
        fn, orig = save_upload(request.files.get('doc'))
        if not fn: raise ValueError(_('请选择文件。'))
    except ValueError as e_:
        flash(str(e_)); return redirect(url_for('order_view', oid=oid) + '#s-' + key)
    d = read_doc(fn) if f.get('read') else dict(found=[], lines=[], chars=0)
    ex('INSERT INTO files(order_id,step_key,kind,fn,orig,uploaded_at,extracted,uid) VALUES(?,?,?,?,?,?,?,?)', oid, key, f.get('kind') or key, fn, orig,
       datetime.now().isoformat(timespec='seconds'), json.dumps(d['found'], ensure_ascii=False), session.get('uid'))
    if f.get('read'):
        st = q1('SELECT * FROM steps WHERE order_id=? AND key=?', oid, key)
        upd, done_ = {}, []
        def fill(fld, val, label, overwrite=False):
            if val and (overwrite or not (st and st[fld])) and (not st or st[fld] != val): upd[fld] = val; done_.append(f'{label} {val}')
        if key == 'order':
            fill('ref', d.get('contract_no'), _('合同号'))
            if d.get('contract_no') and not o['contract_no']: ex('UPDATE orders SET contract_no=? WHERE id=?', d['contract_no'], oid)
            if d.get('delivery'): set_step(oid, 'production', dict(plan_end=d['delivery']), 'doc'); done_.append(_('生产预计完成') + ' ' + d['delivery'])
        elif key == 'production':
            fill('plan_end', d.get('delivery'), _('预计完成'), True); fill('ref', d.get('contract_no'), _('编号'))
        elif key in ('loading', 'ocean'):
            fill('ref', ' / '.join(x for x in (d.get('container_no'), d.get('bl_no')) if x), _('柜号 / 提单号'))
            if d.get('vessel'): fill('notes', d['vessel'], _('船名'))
            if key == 'ocean':
                fill('plan_start', d.get('etd'), 'ETD', True); fill('plan_end', d.get('eta'), 'ETA', True)
            else:
                fill('plan_end', d.get('etd'), 'ETD', True)
        else:
            fill('ref', d.get('bl_no') or d.get('contract_no'), _('编号')); fill('plan_end', d.get('eta') or d.get('delivery'), _('预计日期'), True)
        if upd: set_step(oid, key, upd, 'doc')
        if key == 'order' and d['lines'] and not q1('SELECT 1 FROM order_lines WHERE order_id=?', oid):
            k_ = 0
            for l in d['lines']:
                if l['product_id']: ex('INSERT INTO order_lines(order_id,product_id,qty,unit_price) VALUES(?,?,?,?)', oid, l['product_id'], l['qty'], l['price']); k_ += 1
            if k_: done_.append(_('{n} 行产品').format(n=k_))
        flash((_('已存为附件，并读到：') + '；'.join(done_)) if done_ else
              (_('已存为附件。没读到可以自动填写的新信息。') if d['chars'] else _('已存为附件。这个文件读不出文字，请手动填写。')))
    else:
        flash(_('已存为附件。'))
    return redirect(url_for('order_view', oid=oid) + '#s-' + key)

FIN_STEPS = ('order',)   # contracts / proforma invoices carry prices

@app.route('/file/<int:xid>')
def file_view(xid):
    r = q1('SELECT * FROM files WHERE id=?', xid) or abort(404)
    if r['step_key'] in FIN_STEPS and not can_cost(): abort(403)
    return send_from_directory(UPLOADS, r['fn'], download_name=r['orig'], as_attachment=False)

@app.route('/file/<int:xid>/delete', methods=['POST'])
def file_delete(xid):
    r = q1('SELECT * FROM files WHERE id=?', xid) or abort(404)
    try: os.remove(os.path.join(UPLOADS, r['fn']))
    except OSError: pass
    ex('DELETE FROM files WHERE id=?', xid)
    return redirect(url_for('order_view', oid=r['order_id']) + '#s-' + r['step_key'])

@app.route('/orders')
def orders():
    return redirect('/')

@app.route('/orders/<int:oid>')
def order_view(oid):
    o = get_order(oid); c = compute(o)
    rates = {cur: live_rate(cur) for cur in CURRENCIES if cur != BASE}
    return render_template('order.html', lanes=ETA.LANES, o=o, c=c, currencies=CURRENCIES, rates=rates, base=BASE,
                           custom=json.loads(o['custom_rates'] or '{}'), status_label=status_label,
                           allp=q('SELECT id, sku, name, variant FROM products ORDER BY brand, id'), sups=partners_of('supplier'), fwds=partners_of('forwarder'), whs=q('SELECT id, code FROM warehouses ORDER BY id'), LOCN=loc_names(),
                           recv=q('SELECT moves.*, products.sku FROM moves JOIN products ON products.id=moves.product_id WHERE order_id=? ORDER BY moves.id', oid),
                           today=date.today().isoformat())

@app.route('/orders/<int:oid>/edit', methods=['POST'])
def order_edit(oid):
    o0 = get_order(oid); f = request.form; fin = can_cost()
    ex('''UPDATE orders SET code=?,supplier=?,product=?,sku=?,qty=?,unit_price=?,price_currency=?,order_date=?,notes=? WHERE id=?''',
       f['code'].strip(), f['supplier'].strip(), f['product'].strip(), f['sku'].strip(), inum(f['qty'], 0),
       num(f.get('unit_price'), 0) if fin else o0['unit_price'], f.get('price_currency') if fin else o0['price_currency'], f['order_date'], f['notes'], oid)
    sp = q1('SELECT * FROM partners WHERE id=?', inum(f.get('supplier_id')))
    ex('UPDATE orders SET supplier_id=?, forwarder_id=?, alloc=?, supplier=COALESCE(?, supplier), contract_no=?, warehouse_id=? WHERE id=?', sp['id'] if sp else None,
       inum(f.get('forwarder_id')), ('qty' if f.get('alloc') == 'qty' else 'value') if fin else o0['alloc'], sp['name'] if sp else None, f.get('contract_no', '').strip() or None,
       inum(f.get('warehouse_id')), oid)
    ex('UPDATE orders SET lane=? WHERE id=?', f.get('lane') if f.get('lane') in ETA.LANES else None, oid)
    return redirect(url_for('order_view', oid=oid))

@app.route('/orders/<int:oid>/line', methods=['POST'])
def order_line(oid):
    get_order(oid); f = request.form
    if f.get('act') == 'delete': ex('DELETE FROM order_lines WHERE id=? AND order_id=?', inum(f.get('id')), oid)
    elif inum(f.get('product_id')) and inum(f.get('qty')):
        ex('INSERT INTO order_lines(order_id,product_id,qty,unit_price) VALUES(?,?,?,?)', oid, inum(f.get('product_id')), inum(f.get('qty')), num(f.get('unit_price'), 0) if can_cost() else (q1('SELECT cost FROM products WHERE id=?', inum(f.get('product_id'))) or {'cost': 0})['cost'] or 0)
    else: flash(_('请选择产品并填写数量。'))
    return redirect(url_for('order_view', oid=oid) + '#lines')

@app.route('/orders/<int:oid>/delete', methods=['POST'])
def order_delete(oid):
    if not is_admin(): abort(403)
    get_order(oid)
    for c in q('SELECT receipt FROM costs WHERE order_id=?', oid):
        if c['receipt']:
            try: os.remove(os.path.join(UPLOADS, c['receipt']))
            except OSError: pass
    for x in q('SELECT fn FROM files WHERE order_id=?', oid):
        try: os.remove(os.path.join(UPLOADS, x['fn']))
        except OSError: pass
    for t in ('costs', 'steps', 'outbound', 'files', 'step_log', 'order_lines'): ex(f'DELETE FROM {t} WHERE order_id=?', oid)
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
    if key not in [k for k, _n_, _h_ in tpl(o['template'])['steps']]: abort(404)
    vals = dict(plan_start=f.get('plan_start') or None, plan_end=f.get('plan_end') or None, start_date=f.get('start_date') or None,
                end_date=f.get('end_date') or None, days=inum(f.get('days')), vendor=f.get('vendor', '').strip(), ref=f.get('ref', '').strip(),
                notes=f.get('notes', ''), done=1 if f.get('done') else 0, confirmed=1 if f.get('confirmed') else 0)
    set_step(oid, key, vals, 'manual')
    if key == 'order' and vals['ref'] and not o['contract_no']: ex('UPDATE orders SET contract_no=? WHERE id=?', vals['ref'], oid)
    return redirect(url_for('order_view', oid=oid) + '#s-' + key)

LOGGED = ('plan_start', 'plan_end', 'start_date', 'end_date', 'done', 'confirmed')
def set_step(oid, key, vals, src):
    old = q1('SELECT * FROM steps WHERE order_id=? AND key=?', oid, key)
    if not old:
        ex('INSERT INTO steps(order_id,key) VALUES(?,?)', oid, key); old = q1('SELECT * FROM steps WHERE order_id=? AND key=?', oid, key)
    now = datetime.now().isoformat(timespec='seconds')
    for k_ in LOGGED:
        if k_ in vals and (old[k_] or None) != (vals[k_] or None) and not (k_ in ('done', 'confirmed') and not old[k_] and not vals[k_]):
            ex('INSERT INTO step_log(order_id,step_key,field,old,new,at,uid,src) VALUES(?,?,?,?,?,?,?,?)', oid, key, k_, old[k_], vals[k_], now, session.get('uid'), src)
    ex('UPDATE steps SET ' + ','.join(k_ + '=?' for k_ in vals) + ' WHERE order_id=? AND key=?', *vals.values(), oid, key)

@app.route('/orders/<int:oid>/cost', methods=['POST'])
def cost_add(oid):
    o = get_order(oid); f = request.form
    key = f['step_key']
    if key not in [k for k, _n_, _h_ in tpl(o['template'])['steps']]: abort(404)
    fn = orig = None
    file = request.files.get('receipt')
    if file and file.filename:
        ext = file.filename.rsplit('.', 1)[-1].lower() if '.' in file.filename else ''
        if ext not in ALLOWED:
            flash(_('不支持的文件类型。')); return redirect(url_for('order_view', oid=oid) + '#s-' + key)
        fn = uuid.uuid4().hex + '.' + ext; orig = secure_filename(file.filename) or ('receipt.' + ext)
        file.save(os.path.join(UPLOADS, fn))
    amt = num(f.get('amount'))
    if amt is None:
        flash(_('请填写金额。')); return redirect(url_for('order_view', oid=oid) + '#s-' + key)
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
    nx = request.form.get('next', '')
    if nx.startswith('/receipts'): return redirect(nx)
    return redirect(url_for('order_view', oid=c['order_id']) + '#s-' + c['step_key'])

@app.route('/orders/<int:oid>.csv')
def order_csv(oid):
    o = get_order(oid); c = compute(o); out = io.StringIO(); w = csv.writer(out)
    w.writerow([_('步骤'), _('项目'), _('供应商/公司'), _('日期'), _('金额'), _('币种'), _('折合') + BASE])
    for r in c['rows']:
        for x in r['costs']:
            w.writerow([r['name'], x['label'], x['vendor'], x['date'], x['amount'], x['currency'],
                        round(to_base(o, x['amount'], x['currency']) or 0, 2)])
    w.writerow([]); w.writerow([_('合计'), '', '', '', '', '', round(c['total'], 2)])
    return Response('﻿' + out.getvalue(), mimetype='text/csv',
                    headers={'Content-Disposition': f'attachment; filename={o["code"]}.csv'})

# ---- outbound (Amazon FBA / self-ship) ----
OUT_STATUS = [('pending', N_('待发')), ('shipped', N_('已发货')), ('delivered', N_('已送达'))]
@app.route('/orders/<int:oid>/out', methods=['POST'])
def out_add(oid):
    get_order(oid); f = request.form
    ch = 'amazon_fba' if f.get('channel') == 'amazon_fba' else 'self'
    ex('''INSERT INTO outbound(order_id,channel,qty,date,destination,customer,tracking,price,currency,status,notes) VALUES(?,?,?,?,?,?,?,?,?,?,?)''',
       oid, ch, inum(f.get('qty'), 0), f.get('date') or date.today().isoformat(), f.get('destination', '').strip(),
       f.get('customer', '').strip(), f.get('tracking', '').strip(), num(f.get('price')) if can_fin() else None, f.get('currency', 'CAD'),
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
PF = ['brand','category','supplier_id','name','variant','status','msrp','price','cost','ship','fee_pct','wholesale','wholesale_ship','amazon_price','coupon','asin','upc','moq','reorder_point','channels','notes'] + PDIM + PFEE + ['amazon_sku', 'warehouse_id', 'amz_cat'] + PPKG + ['pkg_dunit', 'pkg_wunit']
PNUM = {'msrp','price','cost','ship','fee_pct','wholesale','wholesale_ship','amazon_price','coupon'} | set(PDIM) | set(PFEE) | set(PPKG)
PINT = {'moq','reorder_point','supplier_id','warehouse_id'}

LOCS = [('warehouse', N_('本地总仓')), ('fba', N_('亚马逊 FBA'))]
LOCN = dict(LOCS)
CHANNELS = [('amazon_fba', N_('亚马逊 FBA')), ('amazon_fbm', N_('亚马逊自发货')), ('website', N_('网站')), ('distributor', N_('经销商')), ('other', N_('其他'))]
def sale_channels():
    """channels a sale can be recorded under: the fixed ones plus every channel added on the channels page"""
    out = list(CHANNELS)
    try:
        for c in q("SELECT * FROM ch_channels WHERE active=1 AND kind IN ('website','market','retail') ORDER BY id"):
            out.append(('ch:%d' % c['id'], c['name']))
    except sqlite3.Error: pass
    return out

def channel_keys(c):
    """the keys a channel's sales carry in the data (Amazon transactions, sale moves)"""
    return {'amazon': {'amazon'}, 'bestbuy': {'bestbuy'}, 'dist': {'distributor'}}.get(c['kind'], {'ch:%d' % c['id'], c['name']})

MTYPE = {'opening': N_('期初'), 'receive': N_('入库'), 'transfer': N_('调拨'), 'sale': N_('售出'), 'adjust': N_('盘点调整')}

def inv_map():
    m = {}
    for r in q('''SELECT product_id, loc, SUM(x) n FROM (SELECT product_id, to_loc loc, qty x FROM moves WHERE to_loc IS NOT NULL
                  UNION ALL SELECT product_id, from_loc, -qty FROM moves WHERE from_loc IS NOT NULL) mv GROUP BY product_id, loc'''):
        m.setdefault(r['product_id'], {})[r['loc']] = r['n'] or 0
    for v in m.values():     # 'local' = every own warehouse together ('warehouse' is the main one, 'wh:<id>' the others)
        v['local'] = sum(n for k, n in v.items() if k == 'warehouse' or (k or '').startswith('wh:'))
    return m

def wh_loc(w):
    """stock location key of a warehouse: the main (first) one keeps the old key 'warehouse'"""
    if not w: return 'warehouse'
    d = default_wh()
    return 'warehouse' if (not d or w['id'] == d['id']) else 'wh:%d' % w['id']

def loc_list(with_fba=True):
    out = [(wh_loc(w), w['code'] + (' · ' + w['name'] if w['name'] and w['name'] != w['code'] else '')) for w in q('SELECT * FROM warehouses ORDER BY id')]
    if not out: out = [('warehouse', _('本地总仓'))]
    return out + ([('fba', _('亚马逊 FBA'))] if with_fba else [])

def loc_names():
    return dict(loc_list())

def sold_map(days=30):
    since = date.fromordinal(date.today().toordinal() - days).isoformat()
    return {r['product_id']: r['n'] for r in q("SELECT product_id, SUM(qty) n FROM moves WHERE type='sale' AND date>=? GROUP BY product_id", since)}

def add_move(pid, typ, qty, from_loc=None, to_loc=None, d=None, channel=None, ref=None, price=None, notes=None, order_id=None):
    ex('INSERT INTO moves(product_id,date,type,from_loc,to_loc,qty,channel,ref,price,notes,order_id,created_at) VALUES(?,?,?,?,?,?,?,?,?,?,?,?)',
       pid, d or date.today().isoformat(), typ, from_loc, to_loc, qty, channel, ref, price, notes, order_id, datetime.now().isoformat(timespec='seconds'))

def pcalc(p, inv=None, sold=None):
    d = dict(p)
    iv = (inv or {}).get(d['id'], {})
    d['wh'] = iv.get('local', iv.get('warehouse', 0)); d['fba'] = iv.get('fba', 0); d['stock'] = d['wh'] + d['fba']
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
    fin_ = (not has_request_context()) or can_fin()
    if fin_ and d['gross'] is not None and d['gross'] < 0: al.append(('bad', _('按现价每件亏 ${v}（未扣佣金）').format(v=f"{-d['gross']:.2f}")))
    elif fin_ and d['net'] is not None and d['net'] < 0: al.append(('warn', _('扣 {f}% 佣金后每件亏 ${v}').format(f=f"{fee*100:.0f}", v=f"{-d['net']:.2f}")))
    if fin_ and d['wholesale'] and price and d['wholesale'] > price: al.append(('bad', _('批发价 ${w} 高于零售现价 ${p}').format(w=f"{d['wholesale']:.2f}", p=f"{price:.2f}")))
    if fin_ and d['ws_pct'] is not None and 0 <= d['ws_pct'] < 0.08: al.append(('warn', _('批发毛利只有 {v}%').format(v=f"{d['ws_pct']*100:.1f}")))
    if d.get('reorder_point') is not None and d['stock'] <= d['reorder_point'] and d['status'] == 'active':
        al.append(('warn', _('总库存 {s} 已到补货点 {r}').format(s=d['stock'], r=d['reorder_point'])))
    elif d['stock'] == 0 and d['status'] == 'active': al.append(('info', _('在售但库存为 0')))
    d['alerts'] = al
    return d

def all_products(brand=None):
    rows = q('SELECT * FROM products WHERE brand=? ORDER BY category, id', brand) if brand else q('SELECT * FROM products ORDER BY brand, category, id')
    inv, sold = inv_map(), sold_map()
    return [pcalc(r, inv, sold) for r in rows]

def brand_stats(ps):
    out = {}
    for p in ps:
        b = out.setdefault(p['brand'] or _('未分类'), dict(n=0, active=0, loss=0, gp=[], np=[], stock=0, alerts=0))
        b['n'] += 1; b['active'] += p['status'] == 'active'; b['loss'] += bool(p['gross'] is not None and p['gross'] < 0)
        if p['gross_pct'] is not None: b['gp'].append(p['gross_pct'])
        if p['net_pct'] is not None: b['np'].append(p['net_pct'])
        b['stock'] += p['stock'] or 0; b['alerts'] += len([a for a in p['alerts'] if a[0] != 'info'])
    for b in out.values():
        b['gp'] = sum(b['gp']) / len(b['gp']) if b['gp'] else None
        b['np'] = sum(b['np']) / len(b['np']) if b['np'] else None
    return out

def save_product(f, pid=None):
    keys = PF if hasattr(f, 'getlist') and not f.get('_quick') else [k for k in PF if k in f]
    vals = []
    keep = None
    if not can_fin():
        keys = [k for k in keys if k not in FIN_PRODUCT_KEYS]
    for k in keys:
        v = f.get(k)
        if k in PNUM: v = num(v) if isinstance(v, str) else v
        elif k in PINT: v = inum(v) if isinstance(v, str) else v
        elif isinstance(v, str): v = v.strip()
        if k == 'brand' and not v: v = '未分类'
        if k == 'status' and not v: v = 'active'
        if k == 'coupon' and v is not None and v > 1: v = v / 100
        if k in ('fee_pct', 'ads_pct', 'return_pct') and v is not None and v > 1: v = v / 100
        vals.append(v)
    now = datetime.now().isoformat(timespec='seconds')
    sku = (f.get('sku') or '').strip()
    if not sku: raise ValueError('sku')
    opening = inum(str(f.get('stock'))) if f.get('stock') not in (None, '') else None
    ex_ = q1('SELECT id FROM products WHERE sku=?', sku) if pid is None else {'id': pid}
    if ex_:
        if f.get('_quick'): raise sqlite3.IntegrityError('exists')
        ex('UPDATE products SET sku=?,' + ','.join(k + '=?' for k in keys) + ',updated_at=? WHERE id=?', sku, *vals, now, ex_['id'])
    else:
        cur = ex('INSERT INTO products(sku,' + ','.join(keys) + ',updated_at) VALUES(' + ','.join('?' * (len(keys) + 2)) + ')', sku, *vals, now)
        ex_ = {'id': cur.lastrowid}
    if opening and not q1('SELECT 1 FROM moves WHERE product_id=?', ex_['id']):
        add_move(ex_['id'], 'opening', opening, to_loc='warehouse', notes='期初库存')
    return ex_['id']

@app.route('/products')
def products():
    brand = request.args.get('brand', '')
    ps = all_products(brand or None)
    by = request.args.get('by', 'category')
    sn = {p['id']: p['name'] for p in q('SELECT id, name FROM partners')}
    key = {'brand': lambda p: p['brand'] or _('未分类'), 'supplier': lambda p: sn.get(p.get('supplier_id'), _('未指定供应商')),
           'status': lambda p: {'active': _('在售'), 'paused': _('暂停'), 'planned': _('计划中')}.get(p['status'], p['status'] or '—')}.get(
           by, lambda p: f"{p['brand'] or _('未分类')} › {p['category'] or _('未分类')}")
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
            if not is_admin(): abort(403)
            ex('DELETE FROM moves WHERE product_id=?', pid); ex('DELETE FROM order_lines WHERE product_id=?', pid)
            ex('DELETE FROM products WHERE id=?', pid); return redirect('/products')
        try:
            save_product(request.form, pid); return redirect('/products' + (('?brand=' + urllib.parse.quote(request.form.get('brand', ''))) if request.form.get('brand') else ''))
        except ValueError: flash(_('SKU 不能为空。'))
        except sqlite3.IntegrityError: flash(_('这个 SKU 已经存在。'))
    hist = sales = None
    if p:
        hist = []
        for o in q('SELECT DISTINCT orders.* FROM orders JOIN order_lines ON order_lines.order_id=orders.id WHERE order_lines.product_id=? ORDER BY order_date DESC', pid):
            c = compute(o); ln = next(l for l in c['lines'] if l['product_id'] == pid); hist.append((c, ln))
        sales = q("SELECT moves.channel, partners.name pname, SUM(moves.qty) n, SUM(moves.qty*moves.price) rev FROM moves LEFT JOIN partners ON partners.id=moves.partner_id "
                  "WHERE moves.product_id=? AND moves.type='sale' GROUP BY moves.channel, pname ORDER BY n DESC", pid)
    return render_template('product_form.html', p=pcalc(p, inv_map(), sold_map()) if p else None, PF=PF, sups=partners_of('supplier'), whs=q('SELECT id, code, name FROM warehouses ORDER BY code'), hist=hist, sales=sales,
                           CH=dict(sale_channels()))

def _pid(f):
    p = q1('SELECT * FROM products WHERE id=?', inum(f.get('product_id')))
    if not p: raise ValueError(_('请选择产品。'))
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
                    if now_q is None or now_q < 0: raise ValueError(_('请填写亚马逊后台现在的 FBA 可售数量。'))
                    diff = have.get('fba', 0) - now_q
                    if diff > 0: add_move(p['id'], 'sale', diff, from_loc='fba', d=d, channel='amazon_fba', notes='按亚马逊后台数量同步')
                    elif diff < 0: add_move(p['id'], 'adjust', -diff, to_loc='fba', d=d, notes='按亚马逊后台数量同步（多出）')
                    flash(_('{sku}：FBA 库存已同步为 {n}').format(sku=p['sku'], n=now_q) + (_('，记为售出 {n} 件。').format(n=diff) if diff > 0 else _('。')))
                else:
                    qty = inum(f.get('qty'))
                    if not qty or (qty < 0 and act != 'adjust'): raise ValueError(_('请填写数量。'))
                    LN = loc_names()
                    def need(loc, n):
                        if have.get(loc, 0) < n: raise ValueError(_('{loc}只有 {h} 件，不够 {n} 件。').format(loc=LN.get(loc, loc), h=have.get(loc, 0), n=n))
                    wl = f.get('wloc') if f.get('wloc') in LN and f.get('wloc') != 'fba' else 'warehouse'     # which own warehouse
                    if act == 'receive': add_move(p['id'], 'receive', qty, to_loc=wl, d=d, ref=ref, notes=notes)
                    elif act == 'to_fba': need(wl, qty); add_move(p['id'], 'transfer', qty, wl, 'fba', d, ref=ref, notes=notes)
                    elif act == 'from_fba': need('fba', qty); add_move(p['id'], 'transfer', qty, 'fba', wl, d, ref=ref, notes=notes or 'FBA 移除/退回总仓')
                    elif act == 'sale':
                        ch = f.get('channel') if f.get('channel') in dict(sale_channels()) else 'other'
                        loc = 'fba' if ch == 'amazon_fba' else wl
                        need(loc, qty); add_move(p['id'], 'sale', qty, from_loc=loc, d=d, channel=ch, ref=ref, price=num(f.get('price')) if can_fin() else None, notes=notes)
                        if inum(f.get('partner_id')): ex('UPDATE moves SET partner_id=? WHERE id=(SELECT MAX(id) FROM moves)', inum(f.get('partner_id')))
                    elif act == 'adjust':
                        loc = f.get('loc') if f.get('loc') in LN else wl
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
                           allp=q('SELECT id, sku, name, variant FROM products ORDER BY brand, id'), CHANNELS=sale_channels(), LOCN=loc_names(), WLOCS=loc_list(False), MTYPE=MTYPE,
                           CH=dict(sale_channels()), today=date.today().isoformat(), buyers=q("SELECT * FROM partners WHERE type IN ('distributor','customer') ORDER BY name"))

@app.route('/orders/<int:oid>/receive', methods=['POST'])
def order_receive(oid):
    o = get_order(oid); f = request.form
    try:
        p = _pid(f); qty = inum(f.get('qty'))
        if not qty or qty <= 0: raise ValueError(_('请填写入库数量。'))
        w = q1('SELECT * FROM warehouses WHERE id=?', inum(f.get('warehouse_id')) or o['warehouse_id'] or p['warehouse_id'] or 0) or default_wh()
        add_move(p['id'], 'receive', qty, to_loc=wh_loc(w), d=f.get('date') or None, ref=o['code'], notes='进货订单入库', order_id=oid)
        if w and not o['warehouse_id']: ex('UPDATE orders SET warehouse_id=? WHERE id=?', w['id'], oid)
        if f.get('setcost') and can_cost():
            c = compute(o)
            ln = next((l for l in c['lines'] if l['product_id'] == p['id']), None)
            if ln and ln['unit_landed'] is not None:
                ex('UPDATE products SET cost=?, updated_at=? WHERE id=?', round(ln['unit_landed'], 2), datetime.now().isoformat(timespec='seconds'), p['id'])
            elif c['unit'] is not None: ex('UPDATE products SET cost=?, updated_at=? WHERE id=?', round(c['unit'], 2), datetime.now().isoformat(timespec='seconds'), p['id'])
        flash(_('{sku} 已入库 {n} 件到 {w}。').format(sku=p['sku'], n=qty, w=(w['code'] if w else _('本地总仓'))))
    except ValueError as e_:
        flash(str(e_))
    return redirect(url_for('order_view', oid=oid) + '#out')

PTYPES = [('supplier', N_('工厂 / 供应商')), ('forwarder', N_('货代 / 物流')), ('distributor', N_('经销商')), ('customer', N_('客户'))]
def partners_of(t): return q('SELECT * FROM partners WHERE type=? ORDER BY name', t)

@app.route('/partners', methods=['GET', 'POST'])
def partners():
    if request.method == 'POST':
        f = request.form
        if not f.get('name', '').strip(): flash(_('请填写名称。'))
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
        if not is_admin(): abort(403)
        mex('UPDATE users SET partner_id=NULL WHERE partner_id=? AND company_id=?', xid, session['cid'])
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
                           CH=dict(sale_channels()))

@app.route('/shipments')
def shipments():
    pn = {p['id']: p['name'] for p in q('SELECT id, name FROM partners')}
    comps = [compute(o) for o in q('SELECT * FROM orders ORDER BY order_date DESC, id DESC')]
    tot = dict(n=len(comps), qty=sum(c['qty'] for c in comps), total=sum(c['total'] for c in comps))
    for k in ('goods', 'freight', 'duty', 'storage'): tot[k] = sum(c['brk'][k] for c in comps)
    return render_template('shipments.html', comps=comps, pn=pn, tot=tot, status_label=status_label, ov=batches_overview(comps))

def batches_overview(comps):
    """All batches still on the way on one shared time axis, plus stock cover per SKU against the next arrival."""
    live = [c for c in comps if c.get('tl') and c['tl'].get('head') and not c['received']]
    if not live: return None
    today = date.today(); ds = [today]
    for c in live:
        for t in c['tl']['rows']:
            for f in ('start', 'fc'):
                if t.get(f):
                    try: ds.append(date.fromisoformat(t[f][:10]))
                    except ValueError: pass
        if c['tl']['head'].get('eta80'): ds.append(date.fromisoformat(c['tl']['head']['eta80']))
    d0 = min(ds) - timedelta(days=3); d1 = max(ds) + timedelta(days=5); span = max((d1 - d0).days, 1)
    pos = lambda d: (d - d0).days / span * 100
    rows = []
    for c in sorted(live, key=lambda c: c['tl']['head'].get('eta') or '9999'):
        segs = []
        for t in c['tl']['rows']:
            a, b = t.get('start'), t.get('fc')
            if not (a and b): continue
            a, b = date.fromisoformat(a[:10]), date.fromisoformat(b[:10])
            if b < a: continue
            segs.append(dict(l=pos(a), w=max(pos(b + timedelta(days=1)) - pos(a), 0.4), name=t['name'], st=t['status'], late=bool(t.get('own') and t['own'] > 0),
                             tip='%s：%s → %s' % (t['name'], a, b)))
        H = c['tl']['head']
        rows.append(dict(o=c['order'], segs=segs, eta=H.get('eta'), eta80=H.get('eta80'), slip=H.get('slip'), cur=H.get('cur'),
                         pe=pos(date.fromisoformat(H['eta'])) if H.get('eta') else None, risk=[x for x in c['tl']['risk'] if not x['ok']]))
    months = []; m = d0.replace(day=1)
    while m <= d1:
        nm = date(m.year + (m.month == 12), m.month % 12 + 1, 1)
        a, b = max(m, d0), min(nm, d1)
        months.append(dict(l=pos(a), w=pos(b) - pos(a), label=m.strftime('%Y-%m'))); m = nm
    # stock cover: each SKU against its earliest incoming batch
    cover = {}
    for r in rows:
        for c in live:
            if c['order']['id'] != r['o']['id']: continue
            for x in c['tl']['risk']:
                k = x['sku']
                if k not in cover or (r['eta'] or '9999') < (cover[k]['eta'] or '9999'): cover[k] = dict(x, eta=r['eta'], code=r['o']['code'], oid=r['o']['id'])
    cover = sorted(cover.values(), key=lambda x: -x['gap'])
    return dict(rows=rows, months=months, today=pos(today), cover=cover)

@app.route('/analysis')
def analysis():
    ps = all_products()
    by = {}
    for p in ps: by.setdefault(p['brand'] or _('未分类'), []).append(p)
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

def import_bundle(d, test=False):
    """Load a data bundle. Same SKU / partner name / batch code is updated, not duplicated."""
    T = 1 if test else 0; cnt = dict(products=0, partners=0, orders=0, analyses=0)
    for o_, n_ in (d.get('rename') or {}).items():
        if q1('SELECT 1 FROM products WHERE sku=?', o_) and not q1('SELECT 1 FROM products WHERE sku=?', n_):
            ex('UPDATE products SET sku=? WHERE sku=?', n_, o_)
    whids = {}
    for w in d.get('warehouses', []):
        r = q1('SELECT id FROM warehouses WHERE code=?', w['code'])
        vals = (w['code'], w.get('name') or w['code'], w.get('address', ''), w.get('rent'), w.get('currency', 'CAD'), w.get('volume'), w.get('usable', 1.0), w.get('notes', ''),
                w.get('start_date'), w.get('promo_pct'), w.get('promo_months'), w.get('admin_fee'))
        if r:
            ex('UPDATE warehouses SET code=?,name=?,address=?,rent=?,currency=?,volume=?,usable=?,notes=?,start_date=?,promo_pct=?,promo_months=?,admin_fee=? WHERE id=?', *vals, r['id']); whids[w['code']] = r['id']
        else:
            whids[w['code']] = ex('INSERT INTO warehouses(code,name,address,rent,currency,volume,usable,notes,start_date,promo_pct,promo_months,admin_fee,created_at,is_test) VALUES(?,?,?,?,?,?,?,?,?,?,?,?,?,?)',
                                  *vals, datetime.now().isoformat(timespec='seconds'), T).lastrowid
    for code in d.get('drop_orders', []):
        o_ = q1('SELECT id FROM orders WHERE code=?', code)
        if o_:
            for tb in ('costs', 'steps', 'outbound', 'files', 'step_log', 'order_lines'): ex(f'DELETE FROM {tb} WHERE order_id=?', o_['id'])
            ex('DELETE FROM orders WHERE id=?', o_['id'])
    pids = {}
    for p in d.get('partners', []):
        r = q1('SELECT id FROM partners WHERE name=?', p['name'])
        vals = [p.get(k) or '' for k in ('type', 'contact', 'email', 'phone', 'country', 'terms', 'notes')]
        if r: ex('UPDATE partners SET type=?,contact=?,email=?,phone=?,country=?,terms=?,notes=? WHERE id=?', *vals, r['id']); pids[p['name']] = r['id']
        else:
            pids[p['name']] = ex('INSERT INTO partners(name,type,contact,email,phone,country,terms,notes,created_at,is_test) VALUES(?,?,?,?,?,?,?,?,?,?)',
                                 p['name'], *vals, datetime.now().isoformat(timespec='seconds'), T).lastrowid
        cnt['partners'] += 1
    def pid_of(name):
        if not name: return None
        if name in pids: return pids[name]
        r = q1('SELECT id FROM partners WHERE name=?', name); return r['id'] if r else None
    for p in d.get('products', []):
        p = dict(p)
        if p.get('supplier'): p['supplier_id'] = pid_of(p['supplier'])
        if p.get('warehouse'): p['warehouse_id'] = whids.get(p['warehouse'])
        save_product(p); cnt['products'] += 1
        if T: ex('UPDATE products SET is_test=1 WHERE sku=?', p['sku'])
    for sku, mv in (d.get('moves') or {}).items():
        pr = q1('SELECT id FROM products WHERE sku=?', sku)
        if not pr or q1("SELECT 1 FROM moves WHERE product_id=? AND type!='opening'", pr['id']): continue
        ex('DELETE FROM moves WHERE product_id=?', pr['id'])
        for m in mv:
            add_move(pr['id'], m['type'], m['qty'], m.get('from'), m.get('to'), m.get('date'), m.get('channel'), m.get('ref'), m.get('price'), m.get('notes'))
            ex('UPDATE moves SET partner_id=?, is_test=? WHERE id=(SELECT MAX(id) FROM moves)', pid_of(m.get('partner')), T)
    for o in d.get('orders', []):
        if q1('SELECT 1 FROM orders WHERE code=?', o['code']): continue
        wid_ = whids.get(o.get('warehouse')) if o.get('warehouse') else None
        oid = ex('INSERT INTO orders(code,template,supplier,product,sku,qty,unit_price,price_currency,order_date,fx_mode,custom_rates,notes,created_at,supplier_id,forwarder_id,alloc,is_test) '
                 'VALUES(?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)', o['code'], o.get('template', 'snow-melt-mat'), o.get('supplier', ''), '', '', 0, 0,
                 o.get('price_currency', 'CNY'), o.get('order_date'), o.get('fx_mode', 'live'), json.dumps(o.get('custom_rates', {})), o.get('notes', ''),
                 datetime.now().isoformat(timespec='seconds'), pid_of(o.get('supplier')), pid_of(o.get('forwarder')), o.get('alloc', 'value'), T).lastrowid
        ex('UPDATE orders SET contract_no=?, warehouse_id=?, lane=? WHERE id=?', o.get('contract_no'), wid_, o.get('lane'), oid)
        stp = o.get('steps', {})
        for key, _n, _h in tpl(o.get('template', 'snow-melt-mat'))['steps']:
            x = stp.get(key, {})
            ex('INSERT INTO steps(order_id,key,start_date,end_date,days,vendor,ref,notes,done,plan_start,plan_end,confirmed) VALUES(?,?,?,?,?,?,?,?,?,?,?,?)', oid, key, x.get('start'), x.get('end'),
               x.get('days'), x.get('vendor', ''), x.get('ref', ''), x.get('notes', ''), 1 if x.get('done') else 0, x.get('plan_start'), x.get('plan_end'), 1 if x.get('confirmed') else 0)
        for l in o.get('lines', []):
            pr = q1('SELECT id FROM products WHERE sku=?', l['sku'])
            if pr: ex('INSERT INTO order_lines(order_id,product_id,qty,unit_price) VALUES(?,?,?,?)', oid, pr['id'], l['qty'], l.get('unit_price', 0))
        for c in o.get('costs', []):
            ex('INSERT INTO costs(order_id,step_key,label,vendor,amount,currency,date) VALUES(?,?,?,?,?,?,?)', oid, c['step'], c['label'], c.get('vendor', ''),
               c['amount'], c.get('currency', 'CNY'), c.get('date'))
        for r_ in o.get('receive', []):
            pr = q1('SELECT id FROM products WHERE sku=?', r_['sku'])
            if pr:
                add_move(pr['id'], 'receive', r_['qty'], to_loc='warehouse', d=r_.get('date'), ref=o['code'], notes='进货批次入库', order_id=oid)
                ex('UPDATE moves SET is_test=? WHERE id=(SELECT MAX(id) FROM moves)', T)
        cnt['orders'] += 1
    for a_ in d.get('analyses', []):
        ex('INSERT OR REPLACE INTO analyses(title,brand,date,summary,link,params,is_test) VALUES(?,?,?,?,?,?,?)', a_['title'], a_.get('brand'), a_.get('date'),
           a_.get('summary', ''), a_.get('link'), json.dumps(a_.get('params', []), ensure_ascii=False), T)
        cnt['analyses'] += 1
    return cnt

@app.route('/import', methods=['GET', 'POST'])
def data_import():
    if request.method == 'POST':
        try:
            raw = request.files['file'].read().decode('utf-8-sig'); d = json.loads(raw)
            c = import_bundle(d)
            flash(_('导入完成：{a} 个产品，{b} 个伙伴，{c} 个进货批次，{d} 份分析。同一 SKU 会被更新，不会重复。').format(a=c['products'], b=c['partners'], c=c['orders'], d=c['analyses']))
            return redirect('/products')
        except Exception:
            flash(_('导入失败：文件不是有效的数据包（JSON）。'))
    return render_template('import.html')

# ---- warehouses & storage by volume ----
def unit_m3(p):
    p = dict(p)
    if p.get('ctn_qty') and p.get('ctn_l') and p.get('ctn_w') and p.get('ctn_h'):
        return p['ctn_l'] * p['ctn_w'] * p['ctn_h'] / 1e6 / p['ctn_qty']
    if p.get('unit_l') and p.get('unit_w') and p.get('unit_h'):
        return p['unit_l'] * p['unit_w'] * p['unit_h'] / 1e6
    return None

def wh_month_cost(w, on=None):
    """What the unit costs per month on a given date: rent (with an opening discount for the first N months) + monthly admin fee. Sales tax is left out."""
    if not w or not w['rent']: return None
    on = on or date.today().isoformat(); r = 1.0 if (w['currency'] or BASE) == BASE else live_rate(w['currency'])[0]
    if r is None: return None
    rent = w['rent']; promo = False
    if w['start_date'] and w['promo_pct'] and w['promo_months']:
        try:
            d0 = datetime.strptime(w['start_date'], '%Y-%m-%d').date(); d1 = datetime.strptime(on, '%Y-%m-%d').date()
            idx = (d1.year - d0.year) * 12 + d1.month - d0.month - (1 if d1.day < d0.day else 0)     # 0 = first month
            if 0 <= idx < w['promo_months']: rent = rent * (1 - w['promo_pct']); promo = True
        except ValueError: pass
    return dict(rent=rent * r, admin=(w['admin_fee'] or 0) * r, total=(rent + (w['admin_fee'] or 0)) * r, promo=promo)

def wh_rate(w, on=None):
    """CAD per cubic metre of usable space per month, on a given date."""
    if not w or not w['volume']: return None
    mc = wh_month_cost(w, on)
    return mc['total'] / (w['volume'] * (w['usable'] or 1)) if mc else None

def default_wh(): return q1('SELECT * FROM warehouses ORDER BY id LIMIT 1')

def wh_of(p, whs=None):
    whs = whs if whs is not None else {w['id']: w for w in q('SELECT * FROM warehouses')}
    return whs.get(dict(p).get('warehouse_id')) or (whs[min(whs)] if whs else None)

def warehouse_stats():
    whs = {w['id']: w for w in q('SELECT * FROM warehouses ORDER BY code, id')}
    inv = inv_map()
    out = {i: dict(w=w, loc=wh_loc(w), rate=wh_rate(w), occ=0.0, units=0, items=[], nodim=0) for i, w in whs.items()}
    prods = q('SELECT * FROM products ORDER BY brand, id') if whs else []
    for o in out.values():
        for p in prods:
            st = inv.get(p['id'], {}).get(o['loc'], 0)
            if st <= 0: continue
            v = unit_m3(p); rt = o['rate']
            o['units'] += st
            if v is None: o['nodim'] += 1
            else: o['occ'] += v * st
            o['items'].append(dict(p=p, stock=st, v=v, m3=(v * st if v else None), cost=(v * st * rt if v and rt else None), per_unit=(v * rt if v and rt else None)))
    for o in out.values():
        w = o['w']; cap = (w['volume'] or 0) * (w['usable'] or 1)
        o['cap'] = cap; o['pct'] = o['occ'] / cap if cap else None
        o['rent_cad'] = o['rate'] * cap if o['rate'] else None
        o['used_cost'] = o['occ'] * o['rate'] if o['rate'] else None
        o['idle'] = (o['rent_cad'] - o['used_cost']) if o['rent_cad'] is not None else None
    return out

def save_wh(f):
    code, name = f.get('code', '').strip(), f.get('name', '').strip()
    if not code and not name: raise ValueError(_('请填写仓库编号或名称。'))
    us = num(f.get('usable'), 100); us = us / 100 if us > 1 else us
    vol = num(f.get('volume'))
    if not vol and num(f.get('len')) and num(f.get('wid')) and num(f.get('hgt')):       # feet in, cubic metres stored
        vol = num(f.get('len')) * num(f.get('wid')) * num(f.get('hgt')) * 0.0283168
    pp = num(f.get('promo_pct')); pp = pp / 100 if pp and pp > 1 else pp
    vals = (code or name, name or code, f.get('address', '').strip(), num(f.get('rent')), f.get('currency') if f.get('currency') in CURRENCIES else 'CAD',
            vol, us, f.get('notes', '').strip(), f.get('start_date') or None, pp, inum(f.get('promo_months')), num(f.get('admin_fee')))
    if inum(f.get('id')):
        wid = inum(f.get('id'))
        ex('UPDATE warehouses SET code=?,name=?,address=?,rent=?,currency=?,volume=?,usable=?,notes=?,start_date=?,promo_pct=?,promo_months=?,admin_fee=? WHERE id=?', *vals, wid)
    else:
        wid = ex('INSERT INTO warehouses(code,name,address,rent,currency,volume,usable,notes,start_date,promo_pct,promo_months,admin_fee,created_at) VALUES(?,?,?,?,?,?,?,?,?,?,?,?,?)', *vals,
                 datetime.now().isoformat(timespec='seconds')).lastrowid
    wh_extra(wid, f)
    return wid

FT = 0.3048
def wh_extra(wid, f):
    """dimensions (feet), website, size list, map position and photo for a warehouse"""
    l, w_, h = num(f.get('len')), num(f.get('wid')), num(f.get('hgt'))
    if l and w_ and h: ex('UPDATE warehouses SET dim_l=?,dim_w=?,dim_h=? WHERE id=?', l, w_, h, wid)
    for col in ('site_url', 'phone', 'hours'):
        if col in f: ex(f'UPDATE warehouses SET {col}=? WHERE id=?', (f.get(col) or '').strip()[:300] or None, wid)
    if f.get('sizes') is not None: ex('UPDATE warehouses SET sizes=? WHERE id=?', f.get('sizes') or None, wid)
    w = q1('SELECT * FROM warehouses WHERE id=?', wid)
    if w['address'] and (not w['lat'] or f.get('regeo') == '1'):
        pos = geocode(w['address'])
        if pos: ex('UPDATE warehouses SET lat=?,lng=? WHERE id=?', pos[0], pos[1], wid)
    if not w['address']: ex('UPDATE warehouses SET lat=NULL,lng=NULL WHERE id=?', wid)
    fl = request.files.get('photo') if has_request_context() else None
    if fl and fl.filename and (fl.mimetype or '').startswith('image/'):
        fn = 'wh%d_%s%s' % (wid, uuid.uuid4().hex[:8], os.path.splitext(secure_filename(fl.filename))[1].lower()[:6])
        fl.save(os.path.join(UPLOADS, fn))
        if w['photo']:
            try: os.remove(os.path.join(UPLOADS, w['photo']))
            except OSError: pass
        ex('UPDATE warehouses SET photo=? WHERE id=?', fn, wid)
    elif f.get('del_photo') and w['photo']:
        try: os.remove(os.path.join(UPLOADS, w['photo']))
        except OSError: pass
        ex('UPDATE warehouses SET photo=NULL WHERE id=?', wid)

def geocode(addr):
    """free OpenStreetMap lookup (no key); returns (lat, lng) or None"""
    try:
        req = urllib.request.Request('https://nominatim.openstreetmap.org/search?' + urllib.parse.urlencode(dict(q=addr, format='json', limit=1)),
                                     headers={'User-Agent': 'consultant-portal/1.0'})
        with urllib.request.urlopen(req, timeout=6) as r: d = json.load(r)
        return (float(d[0]['lat']), float(d[0]['lon'])) if d else None
    except Exception: return None

def safe_fetch(url, limit=1500000):
    import socket, ipaddress
    u = urllib.parse.urlparse(url)
    if u.scheme not in ('http', 'https') or not u.hostname: raise ValueError(_('请填写以 http 或 https 开头的网址。'))
    for info in socket.getaddrinfo(u.hostname, u.port or (443 if u.scheme == 'https' else 80)):
        ip = ipaddress.ip_address(info[4][0])
        if ip.is_private or ip.is_loopback or ip.is_link_local or ip.is_reserved: raise ValueError(_('这个网址不能访问。'))
    req = urllib.request.Request(url, headers={'User-Agent': 'Mozilla/5.0 (compatible; consultant-portal)', 'Accept-Language': 'en'})
    with urllib.request.urlopen(req, timeout=10) as r: return r.read(limit).decode('utf-8', 'ignore')

SIZE_RE = re.compile(r"(\d{1,2}(?:\.\d)?)\s*(?:'|ft\.?|feet|′|’)?\s*(?:x|×|X|by)\s*(\d{1,2}(?:\.\d)?)\s*(?:'|ft\.?|feet|′|’)?")
@app.route('/api/warehouse/sizes', methods=['POST'])
def wh_sizes():
    """read a storage company's page and list the unit sizes (feet) it shows, with a nearby price when there is one"""
    try: html_ = safe_fetch((request.form.get('url') or '').strip())
    except ValueError as e_: return jsonify(ok=False, error=str(e_)), 400
    except Exception: return jsonify(ok=False, error=_('打不开这个网页，请检查网址。')), 400
    txt = re.sub(r'\s+', ' ', re.sub(r'<[^>]+>', ' ', re.sub(r'(?is)<(script|style).*?</\1>', ' ', html_)))
    seen, out = set(), []
    for m in SIZE_RE.finditer(txt):
        a, b = float(m.group(1)), float(m.group(2))
        if not (2 <= a <= 40 and 2 <= b <= 60): continue
        k = (max(a, b), min(a, b))
        if k in seen: continue
        seen.add(k)
        pr = re.search(r'\$\s?(\d{2,4}(?:\.\d\d)?)', txt[m.end():m.end() + 120])
        out.append(dict(l=k[0], w=k[1], price=float(pr.group(1)) if pr else None))
    out.sort(key=lambda x: x['l'] * x['w'])
    return jsonify(ok=True, sizes=out[:40])

@app.route('/warehouses/<int:wid>/photo')
def wh_photo(wid):
    w = q1('SELECT photo FROM warehouses WHERE id=?', wid)
    if not w or not w['photo']: abort(404)
    return send_from_directory(UPLOADS, w['photo'])

WH_COLORS = ['#d6224a', '#2b6cb0', '#2f855a', '#b7791f', '#6b46c1', '#c05621', '#2c7a7b', '#718096']
def _shade(hexc, k):
    r, g_, b = (int(hexc[i:i + 2], 16) for i in (1, 3, 5))
    return '#%02x%02x%02x' % tuple(max(0, min(255, int(c * k))) for c in (r, g_, b))

def wh_iso(o):
    """2-D drawing of the storage unit as a 3-D box (isometric), with the stock stacked inside as coloured slabs"""
    import math
    w = o['w']
    if w['dim_l'] and w['dim_w'] and w['dim_h']: L, W, H = w['dim_l'] * FT, w['dim_w'] * FT, w['dim_h'] * FT
    elif w['volume']:
        H = 2.4; L = (w['volume'] / H * 1.5) ** 0.5; W = w['volume'] / H / L
    else: return None
    c30, s30 = 0.92, 0.3      # a lower camera: looks into the room from the front, so the stock inside is easy to see
    k = min(300 / ((L + W) * c30), 210 / ((L + W) * s30 + H))
    ox, oy = 56 + W * c30 * k, 20 + H * k
    def P(a, b, z): return (ox + (a - b) * c30 * k, oy + (a + b) * s30 * k - z * k)
    def poly(pts, fill, stroke='none', sw=1): return '<polygon points="%s" fill="%s" stroke="%s" stroke-width="%s" stroke-linejoin="round"/>' % (' '.join('%.1f,%.1f' % p for p in pts), fill, stroke, sw)
    def line(p1, p2, dash=''): return '<line x1="%.1f" y1="%.1f" x2="%.1f" y2="%.1f" stroke="#8d96a0" stroke-width="1.3" %s/>' % (p1[0], p1[1], p2[0], p2[1], ('stroke-dasharray="3 3"' if dash else ''))
    def lab(p, t, anc='middle'): return '<text x="%.1f" y="%.1f" font-size="12" fill="#5d6670" text-anchor="%s">%s</text>' % (p[0], p[1], anc, t)
    ft = lambda m: '%.1f ft' % (m / FT)
    # the viewer looks from the (a, b) = (L, W) corner: the walls at a = 0 and b = 0 are the far walls, the stock fills the room from the a = 0 end
    s = [poly([P(0, 0, 0), P(L, 0, 0), P(L, W, 0), P(0, W, 0)], '#eef0f2'),
         poly([P(0, 0, 0), P(0, W, 0), P(0, W, H), P(0, 0, H)], '#f6f7f8', '#cfd4d9'),
         poly([P(0, 0, 0), P(L, 0, 0), P(L, 0, H), P(0, 0, H)], '#f1f3f4', '#cfd4d9')]
    # every SKU becomes a compact block of its own cartons (carton shape if known, else the single item), stacked and laid out from the far wall
    blocks, legend, over = [], [], False
    for i, it in enumerate([x for x in o['items'] if x['m3']]):
        p = dict(it['p']); col = WH_COLORS[i % len(WH_COLORS)]
        if p.get('ctn_qty') and p.get('ctn_l') and p.get('ctn_w') and p.get('ctn_h'):
            dims, per = sorted((p['ctn_l'], p['ctn_w'], p['ctn_h']), reverse=True), p['ctn_qty']
        else:
            dims, per = sorted((p['unit_l'], p['unit_w'], p['unit_h']), reverse=True), 1
        cl, cw, ch = (d / 100.0 for d in dims)                       # carton lying down: longest side along the room, shortest is the height
        ch, cw = min(ch, cw), max(ch, cw)
        n = max(1, -(-int(it['stock']) // int(per)))
        zmax, ymax, xmax = max(1, int(min(H, 2.0) / ch)), max(1, int(W / cw)), max(1, int(L / cl))
        best = None                                                    # the most cube-like pile that holds n cartons and fits the room
        for nz in range(1, min(zmax, n) + 1):
            for ny in range(1, min(ymax, n) + 1):
                nx = -(-n // (nz * ny))
                if nx > xmax: continue
                d = (nx * cl, ny * cw, nz * ch); sc = max(d) / min(d) + 3.0 * (nx * ny * nz - n) / n
                if best is None or sc < best[0]: best = (sc, nx, ny, nz)
        if best is None: best = (0, xmax, ymax, zmax); over = True
        nx, ny, nz = best[1:]
        blocks.append(dict(nx=nx, ny=ny, nz=nz, la=nx * cl, lb=ny * cw, lh=nz * ch, col=col, sku=p['sku'], m3=it['m3'], stock=it['stock'], dims=dims, per=per, n=n))
        legend.append(dict(sku=p['sku'], color=col, m3=it['m3'], stock=it['stock'], n=n, per=per, dims=' × '.join('%g' % d for d in dims)))
    placed, ra, rb, rlen, gap = [], 0.0, 0.0, 0.0, 0.03
    for bk in blocks:
        if rb + bk['lb'] > W + 1e-6: rb, ra, rlen = 0.0, ra + rlen + gap, 0.0
        if ra + bk['la'] > L + 1e-6: over = True; continue
        placed.append((ra, rb, bk)); rb += bk['lb'] + gap; rlen = max(rlen, bk['la'])
    def grid(bk, a0, b0, a1, b1, h):
        col, out = '#ffffff', []
        for i in range(1, bk['nx']):
            x = a0 + (a1 - a0) * i / bk['nx']
            out += [line2(P(x, b1, 0), P(x, b1, h)), line2(P(x, b0, h), P(x, b1, h))]
        for j in range(1, bk['ny']):
            y = b0 + (b1 - b0) * j / bk['ny']
            out += [line2(P(a1, y, 0), P(a1, y, h)), line2(P(a0, y, h), P(a1, y, h))]
        for k_ in range(1, bk['nz']):
            z_ = h * k_ / bk['nz']
            out += [line2(P(a0, b1, z_), P(a1, b1, z_)), line2(P(a1, b0, z_), P(a1, b1, z_))]
        return out
    def line2(p1, p2): return '<line x1="%.1f" y1="%.1f" x2="%.1f" y2="%.1f" stroke="#fff" stroke-opacity=".55" stroke-width=".7"/>' % (p1[0], p1[1], p2[0], p2[1])
    for a0, b0, bk in sorted(placed, key=lambda t: (t[0] + t[2]['la']) + (t[1] + t[2]['lb'])):
        a1, b1, h, col = a0 + bk['la'], b0 + bk['lb'], bk['lh'], bk['col']
        s += [poly([P(a0, b1, 0), P(a1, b1, 0), P(a1, b1, h), P(a0, b1, h)], _shade(col, .88), '#fff', .8),
              poly([P(a1, b0, 0), P(a1, b1, 0), P(a1, b1, h), P(a1, b0, h)], _shade(col, .68), '#fff', .8),
              poly([P(a0, b0, h), P(a1, b0, h), P(a1, b1, h), P(a0, b1, h)], _shade(col, 1.14), '#fff', .8)] + grid(bk, a0, b0, a1, b1, h)
    s += [line(P(0, W, 0), P(L, W, 0)), line(P(L, 0, 0), P(L, W, 0)), line(P(0, 0, 0), P(0, 0, H), 1), line(P(L, 0, 0), P(L, 0, H)), line(P(L, W, 0), P(L, W, H)),
          line(P(0, W, 0), P(0, W, H)), line(P(0, 0, H), P(L, 0, H)), line(P(L, 0, H), P(L, W, H)), line(P(0, W, H), P(L, W, H)), line(P(0, 0, H), P(0, W, H), 1)]
    pl, pw, ph = P(L / 2, W, 0), P(L, W / 2, 0), P(0, W, H / 2)
    s += [lab((pl[0] - 8, pl[1] + 24), ft(L)), lab((pw[0] + 14, pw[1] + 16), ft(W), 'start'), lab((ph[0] - 8, ph[1] + 4), ft(H), 'end')]
    # a 1.75 m person next to the near corner: the quickest way to see that the proportions are true to scale
    if w['dim_l'] and w['dim_w'] and w['dim_h']:
        px, py = P(L + 0.7, W * 0.12, 0); hh = 1.75 * k   # just outside the right-hand wall, near its back corner: clear of the size labels
        s += ['<g fill="#9aa3ad" opacity=".9"><circle cx="%.1f" cy="%.1f" r="%.1f"/><rect x="%.1f" y="%.1f" width="%.1f" height="%.1f" rx="%.1f"/></g>' % (
            px, py - hh + 0.13 * k, 0.13 * k, px - 0.21 * k, py - hh + 0.3 * k, 0.42 * k, hh - 0.3 * k, 0.12 * k),
            '<text x="%.1f" y="%.1f" font-size="11" fill="#8a9099" text-anchor="middle">%s</text>' % (px, py - hh - 6, _('人 1.75 m'))]
    wd, ht = int((L + W) * c30 * k + 130), int(oy + (L + W) * s30 * k + 30)
    if w['dim_l'] and w['dim_w'] and w['dim_h']: ht = max(ht, int(py + 24))
    return dict(svg=Markup('<svg viewBox="0 0 %d %d" class="whiso" role="img">%s</svg>' % (wd, ht, ''.join(s))), legend=legend, over=over)

import amazon_fees as AF

FX_CURS = ['CAD', 'USD', 'CNY', 'EUR', 'GBP', 'JPY', 'MXN', 'HKD', 'AUD']

@app.route('/tools/fx')
def fx_tool():
    """currency converter: live rates (each currency against CAD, cached 6 h), converted in the page"""
    rates, when, stale = {}, '', False
    for c_ in FX_CURS:
        r, d, st = live_rate(c_)
        if r: rates[c_] = r; when = max(when, d or ''); stale = stale or st
    return render_template('fx_tool.html', rates=rates, when=when, stale=stale, CURS=[c_ for c_ in FX_CURS if c_ in rates],
                           a=request.args.get('from', 'USD'), b=request.args.get('to', 'CAD'), amt=request.args.get('amt', '100'))

@app.route('/tools/amazon-calc')
def amazon_calc():
    """Amazon.ca revenue calculator (FBA vs your own fulfilment), prefilled from our products and costs."""
    inv, sold = inv_map(), sold_map()
    whs = {w['id']: w for w in q('SELECT * FROM warehouses')}
    prods = []
    for p in q('SELECT * FROM products ORDER BY brand, id'):
        p = dict(p); w = wh_of(p, whs) if whs else None; rt = wh_rate(w) if w else None
        iv = inv.get(p['id'], {})
        prods.append(dict(id=p['id'], sku=p['sku'], name=p['name'], variant=p['variant'] or '', brand=p['brand'] or '', category=p['category'] or '',
                          price=p['amazon_price'] or p['price'], msrp=p['msrp'], cost=landed_cached(p) if can_cost() else None,
                          l=p['unit_l'], w=p['unit_w'], h=p['unit_h'], kg=p['unit_kg'], inbound=p['fba_inbound'], fbm_ship=p['fbm_ship'],
                          ads=p['ads_pct'], ret=p['return_pct'], wh_rate=rt, fba=iv.get('fba', 0), local=iv.get('local', 0), sold30=sold.get(p['id'], 0),
                          amz=p['amz_cat'] or ''))
    return render_template('amazon_calc.html', prods=prods, fees=AF.as_json(), pick=inum(request.args.get('pid')))

app.jinja_env.globals['AMZ_CATS'] = [(r['k'], r['label']) for r in AF.as_json()['referral']]

@app.route('/tools/amazon-calc/cat', methods=['POST'])
def amazon_calc_cat():
    """remember a product's Amazon category (it decides the referral fee) when it is picked in the calculator"""
    k = request.form.get('cat', '')
    if k not in dict(AMZ_CATS_LIST()): return jsonify(ok=False), 400
    ex('UPDATE products SET amz_cat=? WHERE id=?', k, inum(request.form.get('id')))
    return jsonify(ok=True)

def AMZ_CATS_LIST(): return [(r['k'], r['label']) for r in AF.as_json()['referral']]

TR_KINDS = [('courier', N_('快递（FedEx / UPS / Canada Post 等）')), ('truck', N_('租车 / 卡车运费')), ('labor', N_('搬运工人')), ('pallet', N_('托盘 / 包材')), ('fuel', N_('油费 / 过路费')),
            ('equip', N_('叉车 / 设备租用')), ('handling', N_('仓库进出库费')), ('other', N_('其他'))]

def save_transfer(f):
    """move goods between our warehouses (or to / from FBA), with what the move cost: truck, labour, pallets..."""
    LN = loc_names(); a, b = f.get('from_loc'), f.get('to_loc')
    if a not in LN or b not in LN or a == b: raise ValueError(_('请选择不同的调出仓库和调入仓库。'))
    lines = []
    for pid, qv in zip(f.getlist('pid'), f.getlist('qty')):
        pid, qv = inum(pid), inum(qv)
        if pid and qv and qv > 0: lines.append((pid, qv))
    if not lines: raise ValueError(_('请至少填一个 SKU 和数量。'))
    inv = inv_map()
    for pid, qv in lines:
        h = inv.get(pid, {}).get(a, 0)
        if h < qv:
            p = q1('SELECT sku FROM products WHERE id=?', pid)
            raise ValueError(_('{sku} 在 {loc} 只有 {h} 件，不够 {n} 件。').format(sku=p['sku'] if p else pid, loc=LN[a], h=h, n=qv))
    d = f.get('date') or date.today().isoformat()
    tid = ex('INSERT INTO wh_transfers(date,from_loc,to_loc,notes,created_by,created_at) VALUES(?,?,?,?,?,?)', d, a, b, f.get('notes', '').strip()[:500],
             session.get('uid'), datetime.now().isoformat(timespec='seconds')).lastrowid
    for pid, qv in lines:
        ex('INSERT INTO wh_transfer_lines(transfer_id,product_id,qty) VALUES(?,?,?)', tid, pid, qv)
        add_move(pid, 'transfer', qv, a, b, d, ref='TR-%d' % tid, notes=f.get('notes', '').strip()[:200] or None)
    n_cost = 0
    for k, lab, ven, amt, cur in zip(f.getlist('ckind'), f.getlist('clabel'), f.getlist('cvendor'), f.getlist('camount'), f.getlist('ccur')):
        v = num(amt)
        if not v: continue
        ex('INSERT INTO wh_transfer_costs(transfer_id,kind,label,vendor,amount,currency) VALUES(?,?,?,?,?,?)', tid, k if k in dict(TR_KINDS) else 'other',
           lab.strip()[:120], ven.strip()[:120], v, cur if cur in CURRENCIES else BASE); n_cost += 1
        remember_vendor(ven)
    return _('已调拨 {n} 个 SKU、共 {q} 件：{a} → {b}。').format(n=len(lines), q=sum(x[1] for x in lines), a=LN[a], b=LN[b]) + \
        (_('记录了 {c} 笔费用。').format(c=n_cost) if n_cost else '')

VENDOR_DEFAULTS = ['FedEx', 'UPS', 'Canada Post', 'Purolator', 'DHL', 'Canpar', 'Loomis', 'Intelcom', 'U-Haul', 'Budget Truck Rental']

def remember_vendor(name):
    """a carrier / truck rental / helper used on a transfer is remembered for this company, so next time it is one click away"""
    name = (name or '').strip()[:120]
    if not name: return
    now = datetime.now().isoformat(timespec='seconds')
    r = q1('SELECT id FROM wh_vendors WHERE name=? COLLATE NOCASE', name)
    vid = r['id'] if r else ex('INSERT INTO wh_vendors(name,last_used) VALUES(?,?)', name, now).lastrowid
    ex('UPDATE wh_vendors SET last_used=? WHERE id=?', now, vid)
    ex('INSERT INTO wh_vendor_use(user_id,vendor_id,last_used) VALUES(?,?,?) ON CONFLICT(user_id,vendor_id) DO UPDATE SET last_used=excluded.last_used', session.get('uid') or 0, vid, now)

def vendor_list():
    """this company's saved names, the ones this user used most recently first (each company keeps its own list)"""
    if not q1('SELECT 1 FROM wh_vendors LIMIT 1') and not setting('wh_vendors_seeded'):
        for n in VENDOR_DEFAULTS: ex('INSERT OR IGNORE INTO wh_vendors(name) VALUES(?)', n)
        ex("INSERT OR REPLACE INTO settings(k,v) VALUES('wh_vendors_seeded','1')")
    return [dict(id=r['id'], name=r['name']) for r in q(
        'SELECT v.id, v.name FROM wh_vendors v LEFT JOIN wh_vendor_use u ON u.vendor_id=v.id AND u.user_id=? '
        'ORDER BY (u.last_used IS NULL), u.last_used DESC, (v.last_used IS NULL), v.last_used DESC, v.name COLLATE NOCASE', session.get('uid') or 0)]

@app.route('/api/warehouse/vendor/delete', methods=['POST'])
def wh_vendor_delete():
    vid = inum(request.form.get('id'))
    ex('DELETE FROM wh_vendor_use WHERE vendor_id=?', vid); ex('DELETE FROM wh_vendors WHERE id=?', vid)
    return jsonify(ok=True)

def to_cad(amount, cur):
    if amount is None: return None
    if (cur or BASE) == BASE: return amount
    r = live_rate(cur)[0]
    return amount * r if r else None

def transfer_log(limit=40):
    LN = loc_names(); out = []
    for t in q('SELECT * FROM wh_transfers ORDER BY date DESC, id DESC LIMIT ?', limit):
        ls = q('SELECT l.qty, p.sku, p.name FROM wh_transfer_lines l LEFT JOIN products p ON p.id=l.product_id WHERE transfer_id=?', t['id'])
        cs = q('SELECT * FROM wh_transfer_costs WHERE transfer_id=?', t['id'])
        cad = [to_cad(c['amount'], c['currency']) for c in cs]
        out.append(dict(t=t, a=LN.get(t['from_loc'], t['from_loc']), b=LN.get(t['to_loc'], t['to_loc']), lines=ls, costs=cs, total=sum(x for x in cad if x is not None),
                        qty=sum(l['qty'] or 0 for l in ls), kinds=dict(TR_KINDS)))
    return out

@app.route('/warehouses', methods=['GET', 'POST'])
def warehouses():
    if request.method == 'POST':
        f = request.form
        if f.get('act') == 'delete':
            if not is_admin(): abort(403)
            wid = inum(f.get('id'))
            ex('UPDATE products SET warehouse_id=NULL WHERE warehouse_id=?', wid); ex('UPDATE orders SET warehouse_id=NULL WHERE warehouse_id=?', wid)
            ex('DELETE FROM warehouses WHERE id=?', wid)
        elif f.get('act') == 'assign':
            ex('UPDATE products SET warehouse_id=? WHERE id=?', inum(f.get('warehouse_id')), inum(f.get('product_id')))
        elif f.get('act') == 'transfer':
            try: flash(save_transfer(f))
            except ValueError as e_: flash(str(e_))
            return redirect('/warehouses#transfer')
        elif f.get('act') == 'transfer_delete':
            if not is_admin(): abort(403)
            tid = inum(f.get('id'))
            ex("DELETE FROM moves WHERE ref=? AND type='transfer'", 'TR-%d' % tid)
            for tb in ('wh_transfer_lines', 'wh_transfer_costs'): ex(f'DELETE FROM {tb} WHERE transfer_id=?', tid)
            ex('DELETE FROM wh_transfers WHERE id=?', tid); flash(_('已撤销这次调拨，库存已还原。'))
            return redirect('/warehouses#transfer')
        else:
            try: save_wh(f)
            except ValueError as e_: flash(str(e_))
        return redirect('/warehouses')
    st = warehouse_stats()
    inv = inv_map()
    stockp = [dict(id=p['id'], sku=p['sku'], name=p['name'], at={k: v for k, v in inv.get(p['id'], {}).items() if v > 0 and k != 'local'})
              for p in q('SELECT id, sku, name FROM products ORDER BY brand, id')]
    iso = {i: wh_iso(o) for i, o in st.items()}
    vendors = vendor_list()
    return render_template('warehouses.html', stats=st, iso=iso, vendors=vendors, currencies=CURRENCIES, base=BASE, whs=[o['w'] for o in st.values()], LOCS_=loc_list(), TR_KINDS=TR_KINDS,
                           trlog=transfer_log(), stockp=[s for s in stockp if s['at']], today=date.today().isoformat(),
                           month_label={'zh': date.today().strftime('%Y 年 %-m 月'), 'fr': date.today().strftime('%Y-%m')}.get(cur_lang(), date.today().strftime('%B %Y')),
                           edit=q1('SELECT * FROM warehouses WHERE id=?', inum(request.args.get('edit'))) if request.args.get('edit') else None)

@app.route('/orders/<int:oid>/storage', methods=['POST'])
def storage_estimate(oid):
    o = get_order(oid); f = request.form
    w = q1('SELECT * FROM warehouses WHERE id=?', inum(f.get('warehouse_id')) or o['warehouse_id'] or 0) or default_wh()
    stw = q1("SELECT * FROM steps WHERE order_id=? AND key='warehouse'", oid)
    on = (stw['start_date'] or stw['plan_start']) if stw else None
    rate = wh_rate(w, on or date.today().isoformat()); months = num(f.get('months'), 1) or 1
    if not rate:
        flash(_('先在"仓库"页建好仓库，填上月租金和容积。')); return redirect(url_for('order_view', oid=oid) + '#s-warehouse')
    m3, miss = 0.0, []
    for l in q('SELECT order_lines.qty lq, products.* FROM order_lines JOIN products ON products.id=order_lines.product_id WHERE order_id=?', oid):
        v = unit_m3(l)
        if v is None: miss.append(l['sku'])
        else: m3 += v * (l['lq'] or 0)
    if not m3:
        flash(_('这一批的产品都还没填尺寸，算不出体积。请先在产品页填写外箱尺寸和每箱件数。')); return redirect(url_for('order_view', oid=oid) + '#s-warehouse')
    amt = round(m3 * rate * months, 2)
    ex('INSERT INTO costs(order_id,step_key,label,vendor,amount,currency,date) VALUES(?,?,?,?,?,?,?)', oid, 'warehouse',
       f'仓储费（按体积 {m3:.2f} m³ × {months:g} 月）', w['code'], amt, BASE, date.today().isoformat())
    ex('UPDATE orders SET warehouse_id=? WHERE id=?', w['id'], oid)
    flash(_('已按体积 {m} m³、每立方米每月 ${r} 估算仓储费 ${a}。').format(m=f'{m3:.2f}', r=f'{rate:.2f}', a=f'{amt:,.2f}') +
          (_('这些 SKU 没有尺寸，没算进去：') + ', '.join(miss) if miss else ''))
    return redirect(url_for('order_view', oid=oid) + '#s-warehouse')

# ---- add a product / partner / template / warehouse from a pop-up, without leaving the page ----
@app.route('/api/quick/<kind>', methods=['POST'])
def quick_add(kind):
    f = request.form
    try:
        if kind == 'product':
            d = {k: f.get(k) for k in ('sku', 'name', 'variant', 'brand', 'category', 'supplier_id', 'price', 'cost', 'unit_l', 'unit_w', 'unit_h',
                                       'ctn_qty', 'ctn_l', 'ctn_w', 'ctn_h', 'warehouse_id', 'asin') if f.get(k) not in (None, '')}
            if not (f.get('sku') or '').strip(): raise ValueError(_('SKU 不能为空。'))
            if not d.get('name'): raise ValueError(_('请填写产品名。'))
            d['_quick'] = 1; d.setdefault('brand', '未分类'); d['status'] = 'active'
            pid = save_product(d); p = q1('SELECT * FROM products WHERE id=?', pid)
            return jsonify(ok=True, id=pid, label=p['sku'] + ' · ' + p['name'] + (' · ' + p['variant'] if p['variant'] else ''), sup=p['supplier_id'])
        if kind in dict(PTYPES):
            name = f.get('name', '').strip()
            if not name: raise ValueError(_('请填写名称。'))
            vals = [name, kind] + [f.get(k, '').strip() for k in ('contact', 'email', 'phone', 'country', 'terms', 'notes')]
            pid = ex('INSERT INTO partners(name,type,contact,email,phone,country,terms,notes,created_at) VALUES(?,?,?,?,?,?,?,?,?)', *vals,
                     datetime.now().isoformat(timespec='seconds')).lastrowid
            return jsonify(ok=True, id=pid, label=name)
        if kind == 'warehouse':
            wid = save_wh(f); w = q1('SELECT * FROM warehouses WHERE id=?', wid)
            return jsonify(ok=True, id=wid, label=w['code'] + (' · ' + w['name'] if w['name'] != w['code'] else ''))
        if kind == 'template':
            name = f.get('name', '').strip()
            if not name: raise ValueError(_('请填写模板名称。'))
            keys = f.getlist('std')
            extra = [x.strip() for x in re.split(r'[,，\n]', f.get('extra', '')) if x.strip()]
            steps = [[k, str.__str__(n), str.__str__(h)] for k, (n, h) in STD_STEPS.items() if k in keys] + [[f'c{i + 1}', x, ''] for i, x in enumerate(extra)]
            if not steps: raise ValueError(_('至少选一个步骤。'))
            key = 't' + uuid.uuid4().hex[:8]
            ex('INSERT INTO tpls(key,name,steps,created_at) VALUES(?,?,?,?)', key, name, json.dumps(steps, ensure_ascii=False), datetime.now().isoformat(timespec='seconds'))
            return jsonify(ok=True, id=key, label=name)
        abort(404)
    except ValueError as e_:
        return jsonify(ok=False, error=str(e_)), 400
    except sqlite3.IntegrityError:
        return jsonify(ok=False, error=_('这个 SKU 已经存在。')), 400

# ---- channel cost and Amazon pricing ----
COST_DEF = dict(ref_pct=0.15, fba_surcharge=0.035, fba_store_off=36.0, fba_store_peak=64.0, fba_months=2.0, local_months=1.0,
                coupon_fixed=5.0, coupon_var=0.025, deal_day=70.0, deal_var=0.01, ads_pct=0.08, return_pct=0.03, target=0.25, floor=0.10)
COST_PCT = {'ref_pct', 'fba_surcharge', 'coupon_var', 'deal_var', 'ads_pct', 'return_pct', 'target', 'floor'}

def cost_cfg():
    c = dict(COST_DEF)
    try: c.update({k: float(v) for k, v in json.loads(setting('cost_cfg') or '{}').items() if k in COST_DEF})
    except (ValueError, TypeError): pass
    return c

def latest_landed(p):
    for o in q('SELECT DISTINCT orders.* FROM orders JOIN order_lines ON order_lines.order_id=orders.id WHERE order_lines.product_id=? '
               'ORDER BY orders.order_date DESC, orders.id DESC', p['id']):
        ln = next((l for l in compute(o)['lines'] if l['product_id'] == p['id']), None)
        if ln and ln['unit_landed']: return ln['unit_landed'], o['code']
    return (p['cost'], None) if p['cost'] is not None else (None, None)

def price_for(fixed, var, margin):
    d = 1 - var - margin
    return fixed / d if fixed is not None and d > 0 else None

def unit_model(p, cfg=None, whs=None, inv=None, sold=None):
    cfg = cfg or cost_cfg(); p = dict(p)
    inv = inv if inv is not None else inv_map(); sold = sold if sold is not None else sold_map()
    v = unit_m3(p); w = wh_of(p, whs); rate = wh_rate(w)
    landed, src = latest_landed(p)
    local, s30 = inv.get(p['id'], {}).get('local', 0), sold.get(p['id'], 0)
    m_fbm = min(max(local / s30, 0.5), 12) if s30 else 3.0
    peak = date.today().month >= 10
    fba_rate = cfg['fba_store_peak' if peak else 'fba_store_off']
    pct = lambda k: p[k] if p.get(k) is not None else cfg[{'fee_pct': 'ref_pct'}.get(k, k)]
    m = dict(v=v, cuft=v * 35.3147 if v else None, wh=w, rate=rate, landed=landed, landed_src=src, peak=peak, fba_rate=fba_rate, m_fbm=m_fbm,
             local_fba=(v * rate * cfg['local_months']) if v and rate else 0.0, local_fbm=(v * rate * m_fbm) if v and rate else 0.0,
             fba_store=(v * fba_rate * cfg['fba_months']) if v else 0.0, fba_fee=(p.get('fba_fee') or 0) * (1 + cfg['fba_surcharge']),
             fba_inbound=p.get('fba_inbound') or 0.0, fbm_ship=p.get('fbm_ship') or 0.0,
             ref=pct('fee_pct'), ads=pct('ads_pct'), ret=pct('return_pct'))
    m['var'] = m['ref'] + m['ads'] + m['ret']
    m['fixed_fba'] = (landed + m['local_fba'] + m['fba_inbound'] + m['fba_fee'] + m['fba_store']) if landed is not None else None
    m['fixed_fbm'] = (landed + m['local_fbm'] + m['fbm_ship']) if landed is not None else None
    price = p.get('price') or p.get('amazon_price')
    m['price'] = price
    for ch in ('fba', 'fbm'):
        fx = m['fixed_' + ch]
        m['be_' + ch] = price_for(fx, m['var'], 0)
        m['rec_' + ch] = price_for(fx, m['var'], cfg['target'])
        m['profit_' + ch] = (price * (1 - m['var']) - fx) if price and fx is not None else None
        m['margin_' + ch] = (m['profit_' + ch] / price) if m['profit_' + ch] is not None else None
    miss = []
    if landed is None: miss.append(_('落地成本'))
    if not p.get('fba_fee'): miss.append(_('FBA 配送费'))
    if not p.get('fbm_ship'): miss.append(_('自发货运费'))
    if v is None: miss.append(_('尺寸'))
    m['missing'] = miss
    return m

def actual_amz(pid, days=90):
    since = date.fromordinal(date.today().toordinal() - days).isoformat()
    r = q1("SELECT SUM(CASE WHEN lower(type) LIKE '%order%' OR lower(type) LIKE '%commande%' THEN qty ELSE 0 END) u, "
           "SUM(CASE WHEN lower(type) LIKE '%refund%' OR lower(type) LIKE '%rembours%' THEN qty ELSE 0 END) ru, "
           "SUM(total-COALESCE(tax,0)) net, SUM(sales) sales FROM amz_tx WHERE product_id=? AND date>=?", pid, since)
    if not r or not r['u']: return None
    nu = r['u'] - (r['ru'] or 0)
    return dict(units=r['u'], net_units=nu, net=r['net'], sales=r['sales'], per_unit=(r['net'] / nu) if nu else None, days=days)

@app.route('/pricing', methods=['GET', 'POST'])
def pricing():
    if request.method == 'POST':
        c = cost_cfg()
        for k in COST_DEF:
            v = num(request.form.get(k))
            if v is not None: c[k] = v / 100 if k in COST_PCT and v > 1 else v
        ex('INSERT OR REPLACE INTO settings(k,v) VALUES(?,?)', 'cost_cfg', json.dumps(c))
        flash(_('费率设置已保存。')); return redirect('/pricing')
    cfg = cost_cfg(); whs = {w['id']: w for w in q('SELECT * FROM warehouses')}; inv, sold = inv_map(), sold_map()
    rows = [(p, unit_model(p, cfg, whs, inv, sold)) for p in q("SELECT * FROM products WHERE status!='paused' ORDER BY brand, category, id")]
    return render_template('pricing.html', rows=rows, cfg=cfg, COST_PCT=COST_PCT)

@app.route('/pricing/<int:pid>')
def pricing_one(pid):
    p = q1('SELECT * FROM products WHERE id=?', pid) or abort(404)
    cfg = cost_cfg(); m = unit_model(p, cfg)
    data = {k: m[k] for k in ('landed', 'local_fba', 'local_fbm', 'fba_store', 'fba_fee', 'fba_inbound', 'fbm_ship', 'ref', 'ads', 'ret', 'price')}
    data.update(cfg=cfg, msrp=p['msrp'], coupon=p['coupon'])
    return render_template('pricing_one.html', p=p, m=m, cfg=cfg, data=data, act=actual_amz(pid))

# ---- Amazon payouts back into the portal: profit per SKU ----
AMZ_NUM = lambda s: (lambda t: float(t) if t not in ('', '-', '.') else 0.0)(
    re.sub(r'[^\d.\-]', '', (s or '').replace(' ', '').replace(' ', '').replace(',', '.') if re.fullmatch(r'\s*-?[\d\s ]*,\d{1,2}\s*', s or '') else (s or '').replace(',', '')))

def parse_amz(text):
    lines = text.splitlines()
    hi = next((i for i, l in enumerate(lines[:60]) if ('date/time' in l.lower() or 'date/heure' in l.lower()) or ('type' in l.lower() and 'sku' in l.lower() and 'total' in l.lower())), None)
    if hi is None: raise ValueError(_('没找到表头。请上传亚马逊后台 报告 → 付款 → 报告存储库 里的"日期范围报告"（交易明细 CSV）。'))
    rd = csv.reader(lines[hi:]); hdr = [h.strip().lower() for h in next(rd)]
    def col(*names):
        for n_ in names:
            for i, h in enumerate(hdr):
                if h == n_: return i
        return None
    ix = dict(date=col('date/time', 'date/heure'), type=col('type'), order=col('order id', 'numéro de la commande'), sku=col('sku'),
              desc=col('description'), qty=col('quantity', 'quantité'), ful=col('fulfillment', 'fulfilment', 'expédition'), total=col('total'))
    sales_c = [i for i, h in enumerate(hdr) if h in ('product sales', 'shipping credits', 'gift wrap credits', 'ventes de produits', 'crédits d’expédition', "crédits d'expédition")]
    promo_c = [i for i, h in enumerate(hdr) if 'promotional rebates' in h and 'tax' not in h or h.startswith('remises promotionnelles') and 'tax' not in h]
    fee_c = [i for i, h in enumerate(hdr) if h in ('selling fees', 'fba fees', 'other transaction fees', 'frais de vente', 'frais expédié par amazon', 'autres frais de transaction')]
    other_c = [i for i, h in enumerate(hdr) if h in ('other', 'autre', 'regulatory fee')]
    tax_c = [i for i, h in enumerate(hdr) if ('tax' in h or 'taxe' in h) and 'model' not in h and 'modèle' not in h]
    if ix['total'] is None or ix['type'] is None: raise ValueError(_('这个文件缺少"type"或"total"列，不是亚马逊交易明细报告。'))
    prods = q('SELECT id, sku, amazon_sku FROM products')
    by = {}
    for p in prods:
        by[p['sku'].lower()] = p['id']
        if p['amazon_sku']:
            for s_ in p['amazon_sku'].split(','): by[s_.strip().lower()] = p['id']
    g_ = lambda r, i: r[i].strip() if i is not None and i < len(r) else ''
    out = []
    for r in rd:
        if not r or len(r) < len(hdr) // 2: continue
        typ = g_(r, ix['type'])
        if typ.lower() in ('transfer', 'transfert', 'virement'): continue
        ds = docs.dates_in(g_(r, ix['date']))
        sku = g_(r, ix['sku'])
        out.append(dict(h=hashlib.sha1('|'.join(r).encode(), usedforsecurity=False).hexdigest(), date=ds[0][1] if ds else None, type=typ, order_ref=g_(r, ix['order']), sku=sku,
                        product_id=by.get(sku.lower()) if sku else None, qty=int(AMZ_NUM(g_(r, ix['qty'])) or 0),
                        fulfil=g_(r, ix['ful']), sales=sum(AMZ_NUM(g_(r, i)) for i in sales_c), promo=sum(AMZ_NUM(g_(r, i)) for i in promo_c),
                        fees=sum(AMZ_NUM(g_(r, i)) for i in fee_c), other=sum(AMZ_NUM(g_(r, i)) for i in other_c),
                        tax=sum(AMZ_NUM(g_(r, i)) for i in tax_c), total=AMZ_NUM(g_(r, ix['total'])), descr=g_(r, ix['desc'])[:200]))
    return out

def landed_cached(p):
    """Latest landed unit cost, cached for the request (finance pages ask for it many times)."""
    if not p: return None
    c = g.setdefault('_landed', {}) if has_request_context() else {}
    if p['id'] not in c: c[p['id']] = latest_landed(p)[0]
    return c[p['id']]

def _month_add(d, n):
    y, m = d.year + (d.month - 1 + n) // 12, (d.month - 1 + n) % 12 + 1
    return date(y, m, 1)

def finance_period(key, start=None, end=None):
    t = date.today(); m0 = t.replace(day=1)
    if key == 'last_month': a = _month_add(m0, -1); b = m0 - timedelta(days=1)
    elif key == 'quarter': a = date(t.year, (t.month - 1) // 3 * 3 + 1, 1); b = t
    elif key == 'ytd': a = date(t.year, 1, 1); b = t
    elif key == '12m': a = _month_add(m0, -11); b = t
    elif key == 'custom' and start and end:
        try: a, b = date.fromisoformat(start), date.fromisoformat(end)
        except ValueError: a, b = m0, t
    else: key = 'month'; a, b = m0, t
    n = (b - a).days + 1
    return key, a, b, b - timedelta(days=n), a - timedelta(days=1)   # same length just before, for comparison

def finance_numbers(a, b, chf=None):
    """Management P&L for [a, b]: Amazon settlements + other channel sales, cost of goods, fees, purchasing cash out.
    chf: only these channel keys (see channel_keys); purchasing is left out then, it belongs to no channel."""
    A, B = a.isoformat(), b.isoformat()
    rows, acct, unk, T, n = profit_report(A, B)
    if chf is not None and 'amazon' not in chf:
        rows, acct, unk, n = [], acct * 0 if isinstance(acct, (int, float)) else type(acct)(), [], 0
        T = {k: ([] if isinstance(v, (list, set, tuple)) else 0) for k, v in T.items()}
    prods = {p['id']: p for p in q('SELECT * FROM products')}
    per = {}      # product id -> revenue / cogs / profit across all channels
    for p, x in rows:
        if not p: continue
        d = per.setdefault(p['id'], dict(p=p, rev=0.0, cogs=0.0, profit=0.0, units=0, ch={}))
        d['rev'] += x['sales']; d['cogs'] += x['cogs'] or 0; d['profit'] += x['profit'] or 0; d['units'] += x['units'] - x['refunds']
        d['ch']['amazon'] = d['ch'].get('amazon', 0) + x['sales']
    ch = {'amazon': dict(rev=T['sales'], cogs=T['cogs'], fees=T['fees'] + T['acct'] + sum(x['other'] for _p, x in rows), promo=T['promo'], units=T['units'] - T['refunds'])}
    other_rev = other_cogs = 0.0; nocost = set(T['nocost']); noprice = 0
    for m in q("SELECT * FROM moves WHERE type='sale' AND date>=? AND date<=? AND COALESCE(lower(channel),'') NOT LIKE 'amazon%' AND COALESCE(is_test,0)=0", A, B):
        qty = abs(m['qty'] or 0); p = prods.get(m['product_id'])
        if m['price'] is None: noprice += 1; continue
        rev = qty * m['price']; uc = landed_cached(p)
        if uc is None: nocost.add(p['sku'] if p else '?')
        cg = qty * (uc or 0); k = (m['channel'] or _('其他渠道')).strip()
        if chf is not None and k not in chf: continue
        c = ch.setdefault(k, dict(rev=0.0, cogs=0.0, fees=0.0, promo=0.0, units=0)); c['rev'] += rev; c['cogs'] += cg; c['units'] += qty
        other_rev += rev; other_cogs += cg
        if p:
            d = per.setdefault(p['id'], dict(p=p, rev=0.0, cogs=0.0, profit=0.0, units=0, ch={}))
            d['rev'] += rev; d['cogs'] += cg; d['profit'] += rev - cg; d['units'] += qty; d['ch'][k] = d['ch'].get(k, 0) + rev
    fees = sum(x['fees'] + x['other'] for _p, x in rows) + T['acct']       # negative numbers, as Amazon reports them
    gross_sales = T['sales'] + other_rev
    net_sales = gross_sales + T['promo']
    cogs = T['cogs'] + other_cogs
    gp = net_sales - cogs
    contrib = gp + fees
    # purchasing paid in the period (cash out), by kind
    grp = {'order': 'goods', 'production': 'goods', 'loading': 'freight', 'ocean': 'freight', 'inland': 'freight', 'customs': 'duty', 'warehouse': 'storage'}
    buy = dict(goods=0.0, freight=0.0, duty=0.0, storage=0.0, moving=0.0); buy_missing = 0
    try:
        for c in q('SELECT c.amount, c.currency FROM wh_transfer_costs c JOIN wh_transfers t ON t.id=c.transfer_id WHERE t.date>=? AND t.date<=?', A, B):
            v = to_cad(c['amount'], c['currency'])
            if v is None: buy_missing += 1
            else: buy['moving'] += v
    except sqlite3.Error: pass
    orders = {o['id']: o for o in q('SELECT * FROM orders')}
    for c in q('SELECT * FROM costs WHERE date>=? AND date<=?', A, B):
        o = orders.get(c['order_id'])
        v = to_base(o, c['amount'], c['currency']) if o else None
        if v is None: buy_missing += 1; continue
        buy[grp.get(c['step_key'], 'goods')] += v
    if chf is not None: buy = {k: 0.0 for k in buy}; buy_missing = 0
    out = dict(gross_sales=gross_sales, promo=T['promo'], net_sales=net_sales, cogs=cogs, gp=gp, gpm=gp / net_sales if net_sales else None,
               fees=fees, fee_pct=-fees / gross_sales if gross_sales else None, contrib=contrib, cm=contrib / net_sales if net_sales else None,
               units=sum(c['units'] for c in ch.values()), buy=buy, buy_total=sum(buy.values()), ch=ch, per=per, acct=acct,
               nocost=sorted(nocost), unk=unk, noprice=noprice, buy_missing=buy_missing, ntx=n, days=(b - a).days + 1)
    return out

def finance_report(key, start=None, end=None, chf=None):
    key, a, b, pa, pb = finance_period(key, start, end)
    cur, prev = finance_numbers(a, b, chf), finance_numbers(pa, pb, chf)
    # stock on hand at landed cost, and how long it lasts at the period's pace
    inv = inv_map(); inv_val = 0.0; inv_units = 0
    for p in q("SELECT * FROM products WHERE COALESCE(is_test,0)=0"):
        st = sum(max(v, 0) for v in inv.get(p['id'], {}).values()); uc = landed_cached(p)
        if st and uc: inv_val += st * uc; inv_units += st
    daily_cogs = cur['cogs'] / cur['days'] if cur['days'] else 0
    # 12-month trend
    m0 = date.today().replace(day=1); trend = []
    for i in range(11, -1, -1):
        ma = _month_add(m0, -i); mb = min(_month_add(ma, 1) - timedelta(days=1), date.today())
        x = finance_numbers(ma, mb, chf)
        trend.append(dict(m=ma.strftime('%Y-%m'), rev=x['net_sales'], gp=x['gp'], contrib=x['contrib'], buy=x['buy_total']))
    top = max([max(t['rev'], t['buy'], 0) for t in trend] + [1])
    for t in trend:
        t['hr'] = t['rev'] / top * 100 if t['rev'] > 0 else 0; t['hb'] = t['buy'] / top * 100 if t['buy'] > 0 else 0
        t['hc'] = abs(t['contrib']) / top * 100
    prods = sorted(cur['per'].values(), key=lambda d: -d['profit'])
    for d in prods: d['m'] = d['profit'] / d['rev'] if d['rev'] else None
    notes = []
    if cur['nocost']: notes.append(_('这些 SKU 没有成本，销货成本按 0 算，利润偏高：') + '、'.join(cur['nocost'][:8]))
    if cur['unk']: notes.append(_('{n} 个亚马逊 SKU 没对上产品，没算进按产品的利润，去“亚马逊利润”重新匹配。').format(n=len(cur['unk'])))
    if cur['noprice']: notes.append(_('{n} 条其他渠道的出库没有填售价，没算进收入。').format(n=cur['noprice']))
    if cur['buy_missing']: notes.append(_('{n} 笔采购费用缺汇率，没算进采购付款。').format(n=cur['buy_missing']))
    if not cur['ntx'] and (chf is None or 'amazon' in chf): notes.append(_('这个时间段没有导入亚马逊交易明细，亚马逊收入为 0。到“亚马逊利润”上传，或连接亚马逊 API 后自动同步。'))
    return dict(key=key, a=a, b=b, pa=pa, pb=pb, cur=cur, prev=prev, inv_val=inv_val, inv_units=inv_units,
                doi=inv_val / daily_cogs if daily_cogs else None, trend=trend, best=prods[:8], worst=[d for d in reversed(prods) if d['profit'] < 0][:5], notes=notes)

def finance_extra(a, b):
    """the same period in the original currencies (what was actually paid and ordered), and sales per distributor / customer"""
    a, b = str(a), str(b)
    out = dict(paid=[], ordered=[], partners=[])
    try:
        out['paid'] = [dict(cur=r['currency'] or 'CAD', amt=r['amt'] or 0, n=r['n']) for r in
                       q("SELECT currency, SUM(amount) amt, COUNT(*) n FROM payments WHERE pay_date>=? AND pay_date<=? GROUP BY currency ORDER BY amt DESC", a, b)]
    except sqlite3.OperationalError: pass                               # payments not set up for this company yet
    out['ordered'] = [dict(cur=r['cur'] or 'CNY', amt=r['amt'] or 0, n=r['n']) for r in
                      q("SELECT o.price_currency cur, SUM(l.qty*l.unit_price) amt, COUNT(DISTINCT o.id) n FROM orders o JOIN order_lines l ON l.order_id=o.id "
                        "WHERE COALESCE(o.is_test,0)=0 AND o.order_date>=? AND o.order_date<=? GROUP BY o.price_currency ORDER BY amt DESC", a, b)]
    out['partners'] = q("SELECT p.id, p.name, p.type, SUM(m.qty) units, SUM(m.qty*COALESCE(m.price,0)) rev, COUNT(DISTINCT m.ref) orders FROM moves m JOIN partners p ON p.id=m.partner_id "
                        "WHERE m.type='sale' AND m.date>=? AND m.date<=? GROUP BY p.id ORDER BY rev DESC", a, b)
    return out

@app.route('/finance')
def finance():
    k = request.args.get('p', 'month')
    chs, sel = finance_channels(), request.args.get('ch', '')
    c = next((x for x in chs if str(x['id']) == sel), None)
    R = finance_report(k, request.args.get('start'), request.args.get('end'), channel_keys(c) if c else None)
    return render_template('finance.html', R=R, X=finance_extra(R['a'], R['b']), CH=fin_ch_names(), chs=chs, sel=c)

def finance_channels():
    try: return q("SELECT * FROM ch_channels WHERE active>=0 ORDER BY active DESC, id")
    except sqlite3.Error: return []

def fin_ch_names():
    d = dict(sale_channels())
    for c in finance_channels(): d['ch:%d' % c['id']] = c['name']
    return d

@app.route('/finance.csv')
def finance_csv():
    c_ = next((x for x in finance_channels() if str(x['id']) == request.args.get('ch', '')), None)
    R = finance_report(request.args.get('p', 'month'), request.args.get('start'), request.args.get('end'), channel_keys(c_) if c_ else None)
    c, p = R['cur'], R['prev']; buf = io.StringIO(); w = csv.writer(buf)
    w.writerow(['', '%s → %s' % (R['a'], R['b']), '%s → %s' % (R['pa'], R['pb'])])
    for lab, k in (('Gross sales', 'gross_sales'), ('Promotions', 'promo'), ('Net sales', 'net_sales'), ('Cost of goods sold', 'cogs'), ('Gross profit', 'gp'),
                   ('Platform fees (Amazon)', 'fees'), ('Contribution profit', 'contrib'), ('Purchasing paid', 'buy_total'), ('Units sold', 'units')):
        w.writerow([lab, round(c[k], 2), round(p[k], 2)])
    w.writerow([]); w.writerow(['Purchasing', 'CAD'])
    for k, v in c['buy'].items(): w.writerow([k, round(v, 2)])
    w.writerow([]); w.writerow(['Channel', 'Revenue', 'COGS', 'Fees', 'Units'])
    for k, v in c['ch'].items(): w.writerow([k, round(v['rev'], 2), round(v['cogs'], 2), round(v['fees'], 2), v['units']])
    w.writerow([]); w.writerow(['SKU', 'Name', 'Units', 'Revenue', 'COGS', 'Profit'])
    for d in sorted(c['per'].values(), key=lambda d: -d['profit']): w.writerow([d['p']['sku'], d['p']['name'], d['units'], round(d['rev'], 2), round(d['cogs'], 2), round(d['profit'], 2)])
    return Response('﻿' + buf.getvalue(), mimetype='text/csv', headers={'Content-Disposition': 'attachment; filename=finance_%s_%s.csv' % (R['a'], R['b'])})

def profit_report(start, end):
    rows = q('SELECT * FROM amz_tx WHERE date>=? AND date<=? ORDER BY date', start, end)
    prods = {p['id']: p for p in q('SELECT * FROM products')}
    cost_cache = {}
    per, acct, unk = {}, {}, {}
    is_order = lambda t: 'order' in t.lower() or 'commande' in t.lower()
    is_refund = lambda t: 'refund' in t.lower() or 'rembours' in t.lower()
    for r in rows:
        net = (r['total'] or 0) - (r['tax'] or 0)
        if r['product_id']:
            a = per.setdefault(r['product_id'], dict(units=0, refunds=0, sales=0.0, promo=0.0, fees=0.0, other=0.0, net=0.0))
            if is_order(r['type']): a['units'] += r['qty'] or 0
            elif is_refund(r['type']): a['refunds'] += r['qty'] or 0
            a['sales'] += r['sales'] or 0; a['promo'] += r['promo'] or 0; a['fees'] += r['fees'] or 0; a['other'] += r['other'] or 0; a['net'] += net
        elif r['sku']:
            u = unk.setdefault(r['sku'], dict(n=0, net=0.0)); u['n'] += 1; u['net'] += net
        else:
            k = (r['descr'] or r['type'] or '—')[:60]
            acct[k] = acct.get(k, 0.0) + net
    tot_sales = sum(a['sales'] for a in per.values()) or 0
    acct_total = sum(acct.values())
    out = []
    for pid, a in per.items():
        p = prods.get(pid)
        if pid not in cost_cache: cost_cache[pid] = landed_cached(p)
        uc = cost_cache[pid]; nu = a['units'] - a['refunds']
        a['cogs'] = uc * nu if uc is not None else None
        a['alloc'] = acct_total * (a['sales'] / tot_sales) if tot_sales else 0.0
        a['profit'] = (a['net'] + a['alloc'] - a['cogs']) if a['cogs'] is not None else None
        a['margin'] = a['profit'] / a['sales'] if a['profit'] is not None and a['sales'] else None
        a['per_unit'] = a['profit'] / nu if a['profit'] is not None and nu else None
        a['unit_cost'] = uc
        out.append((p, a))
    out.sort(key=lambda x: -(x[1]['sales'] or 0))
    T = dict(sales=tot_sales, promo=sum(a['promo'] for _p, a in out), fees=sum(a['fees'] for _p, a in out), net=sum(a['net'] for _p, a in out),
             acct=acct_total, cogs=sum(a['cogs'] or 0 for _p, a in out), units=sum(a['units'] for _p, a in out), refunds=sum(a['refunds'] for _p, a in out))
    T['profit'] = T['net'] + T['acct'] - T['cogs']; T['margin'] = T['profit'] / T['sales'] if T['sales'] else None
    T['nocost'] = [p['sku'] for p, a in out if a['cogs'] is None and p]
    return out, sorted(acct.items(), key=lambda x: x[1]), unk, T, len(rows)

@app.route('/profit', methods=['GET', 'POST'])
def profit():
    if request.method == 'POST':
        f = request.files.get('file')
        if f and f.filename:
            try:
                raw = f.read()
                for enc in ('utf-8-sig', 'cp1252', 'latin-1'):
                    try: txt = raw.decode(enc); break
                    except UnicodeDecodeError: continue
                rows = parse_amz(txt); bt = datetime.now().isoformat(timespec='seconds'); n_new = 0
                for r in rows:
                    cur = db().execute('INSERT OR IGNORE INTO amz_tx(h,date,type,order_ref,sku,product_id,qty,fulfil,sales,promo,fees,other,tax,total,descr,batch,created_at) '
                                       'VALUES(?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)', r['h'], r['date'], r['type'], r['order_ref'], r['sku'], r['product_id'], r['qty'],
                                       r['fulfil'], r['sales'], r['promo'], r['fees'], r['other'], r['tax'], r['total'], r['descr'], bt, bt)
                    n_new += cur.rowcount
                db().commit()
                ds = sorted(r['date'] for r in rows if r['date'])
                flash(_('导入 {n} 行新记录（{d} 行重复已跳过）。').format(n=n_new, d=len(rows) - n_new) + (f' {ds[0]} → {ds[-1]}' if ds else ''))
            except ValueError as e_:
                flash(str(e_))
        elif request.form.get('act') == 'relink':
            for p in q('SELECT id, sku, amazon_sku FROM products'):
                for s_ in [p['sku']] + [x.strip() for x in (p['amazon_sku'] or '').split(',') if x.strip()]:
                    ex('UPDATE amz_tx SET product_id=? WHERE product_id IS NULL AND lower(sku)=lower(?)', p['id'], s_)
            flash(_('已按最新的 SKU 对照重新匹配。'))
        elif request.form.get('act') == 'clear' and is_admin():
            ex('DELETE FROM amz_tx'); flash(_('已清空导入的亚马逊交易记录。'))
        elif request.form.get('act') == 'api_import' and is_admin():
            flash(amz_fin_start(request.form.get('start'), request.form.get('end')))
        return redirect('/profit')
    d = request.args.get('d', '90')
    end = request.args.get('end') or date.today().isoformat()
    start = request.args.get('start') or (date.fromordinal(date.today().toordinal() - int(d)).isoformat() if d.isdigit() else '2000-01-01')
    rows, acct, unk, T, n = profit_report(start, end)
    span = q1('SELECT MIN(date) a, MAX(date) b, COUNT(*) n FROM amz_tx')
    amz_tx_cols()
    src = {r['s']: r for r in q("SELECT COALESCE(src,'csv') s, COUNT(*) n, MIN(date) a, MAX(date) b FROM amz_tx GROUP BY COALESCE(src,'csv')")}
    chans = q("SELECT COALESCE(NULLIF(channel,''),'Amazon') ch, COUNT(*) n, SUM(sales) sales FROM amz_tx WHERE date BETWEEN ? AND ? GROUP BY 1 ORDER BY 3 DESC", start, end)
    try: job = json.loads(get_setting('amz_fin_job') or '{}')
    except Exception: job = {}
    fy = fiscal_year_default()
    return render_template('profit.html', rows=rows, acct=acct, unk=unk, T=T, n=n, start=start, end=end, d=d, span=span, src=src, chans=chans, job=job,
                           fy=fy, sp_ok=bool(amz_sp().get('refresh_token')), sp_env=amz_env())

def get_setting(k):
    r = q1('SELECT v FROM settings WHERE k=?', k); return r['v'] if r else None
def set_setting(k, v): ex('INSERT OR REPLACE INTO settings(k,v) VALUES(?,?)', k, v)

def amz_tx_cols():
    """amz_tx keeps where each row came from (CSV upload or the API) and its sales channel (Amazon.ca, ...)"""
    have = {r['name'] for r in q('PRAGMA table_info(amz_tx)')}
    for c_ in ('src', 'channel'):
        if c_ not in have: db().execute('ALTER TABLE amz_tx ADD COLUMN %s TEXT' % c_)
    db().commit()

def fiscal_year_default():
    """the last complete fiscal year from the accounting settings (year end month), else the last calendar year"""
    try: ye = int(get_setting('ac_fy_end') or 12)
    except ValueError: ye = 12
    t = date.today(); y = t.year if t.month > ye else t.year - 1
    end = date(y, ye, 1); end = _month_add(end, 1) - timedelta(days=1)
    start = _month_add(end.replace(day=1), -11)
    return start.isoformat(), end.isoformat()

def amz_fin_start(a, b):
    """start importing Amazon sales, refunds and fees for [a, b] from the Finances API in the background"""
    try: da, db_ = date.fromisoformat(a), date.fromisoformat(b)
    except (TypeError, ValueError): return _('请填写开始和结束日期。')
    if db_ < da or (db_ - da).days > 731: return _('日期范围不对（最长两年）。')
    cred = amz_sp()
    if not cred.get('refresh_token'): return _('还没有连接亚马逊卖家 API。')
    try: job = json.loads(get_setting('amz_fin_job') or '{}')
    except Exception: job = {}
    if job.get('state') == 'running' and job.get('beat', '') > (datetime.now() - timedelta(minutes=3)).isoformat(): return _('上一次导入还在进行中。')
    cid = g.cid; uid = session.get('uid'); env_ = amz_env()
    set_setting('amz_fin_job', json.dumps(dict(state='running', a=a, b=b, env=env_, started=datetime.now().isoformat(timespec='seconds'), beat=datetime.now().isoformat(timespec='seconds'), step='')))
    def run():
        import amazon_fin as AFIN
        with app.test_request_context('/profit'):
            g.cid = cid
            def save(**k):
                try: j = json.loads(get_setting('amz_fin_job') or '{}')
                except Exception: j = {}
                j.update(k, beat=datetime.now().isoformat(timespec='seconds')); set_setting('amz_fin_job', json.dumps(j))
            try:
                if cred.get('sandbox'): raise RuntimeError(_('现在用的是测试（Sandbox）钥匙，亚马逊测试环境没有真实的财务数据。请切换到正式数据后再导入。'))
                ev = AFIN.fetch(cred, datetime(da.year, da.month, da.day, tzinfo=timezone.utc), datetime(db_.year, db_.month, db_.day, tzinfo=timezone.utc) + timedelta(days=1),
                              progress=lambda i, n, x, y: save(step='%d/%d · %s' % (i, n, x.date().isoformat())))
                rs, skipped = AFIN.rows(ev)
                amz_tx_cols()
                by = {}
                for p in q('SELECT id, sku, amazon_sku FROM products'):
                    by[p['sku'].lower()] = p['id']
                    for s_ in (p['amazon_sku'] or '').split(','):
                        if s_.strip(): by[s_.strip().lower()] = p['id']
                bt = datetime.now().isoformat(timespec='seconds')
                # the API is the record for these dates: rows from earlier CSV uploads or imports in the same dates are replaced
                db().execute('DELETE FROM amz_tx WHERE date BETWEEN ? AND ?', (a, b))
                for r in rs:
                    db().execute('INSERT OR IGNORE INTO amz_tx(h,date,type,order_ref,sku,product_id,qty,fulfil,sales,promo,fees,other,tax,total,descr,batch,created_at,src,channel) '
                                 'VALUES(?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)', (r['h'], r['date'], r['type'], r['order_ref'], r['sku'], by.get((r['sku'] or '').lower()),
                                 r['qty'], r['fulfil'], r['sales'], r['promo'], r['fees'], r['other'], r['tax'], r['total'], r['descr'], bt, bt, 'api', r['channel']))
                db().commit()
                save(state='done', rows=len(rs), skipped=skipped, finished=bt, err=None)
            except Exception as e_:
                save(state='error', err=str(e_)[:300])
    threading.Thread(target=run, daemon=True).start()
    return _('已开始从亚马逊导入 {a} → {b}。一年的数据大约要几分钟，可以离开这个页面，回来刷新看结果。').format(a=a, b=b)

@app.route('/roadmap')
def roadmap():
    return render_template('roadmap.html')

@app.template_filter('pct')
def pct(v, d=1):
    if not _fin_ok(): return '—'
    return '—' if v is None else f'{v*100:.{d}f}%'
def _fin_ok():
    from flask import has_request_context
    return (not has_request_context()) or can_cost()

CUR_SYM = {'CNY': '¥', 'USD': 'US$', 'EUR': '€', 'GBP': '£', 'JPY': 'JP¥', 'HKD': 'HK$', 'CAD': 'CA$'}
@app.template_filter('orig')
def orig_filter(d):
    """{'CNY': 17400} -> '(¥17,400)': what was really paid, shown next to the converted CAD figure."""
    if not d or not _fin_ok(): return ''
    return '(' + ' + '.join(f"{CUR_SYM.get(c, c + ' ')}{v:,.0f}" if abs(v - round(v)) < 0.005 else f"{CUR_SYM.get(c, c + ' ')}{v:,.2f}" for c, v in d.items()) + ')'

@app.template_filter('money')
def money(v, d=2):
    if not _fin_ok(): return '—'
    return '—' if v is None else f'{v:,.{d}f}'

@app.template_filter('chan')
def chan(v): return _('亚马逊 FBA') if v == 'amazon_fba' else _('自发货')

@app.template_filter('salech')
def salech(v): return fin_ch_names().get(v, v or '')

@app.template_filter('ostat')
def ostat(v): return dict(OUT_STATUS).get(v, v)

if __name__ == '__main__':
    import sys
    def _co():
        a_ = sys.argv
        return int(a_[a_.index('--company') + 1]) if '--company' in a_ else 1
    if len(sys.argv) >= 3 and sys.argv[1] == 'create-admin':
        with app.app_context():
            u = create_user(sys.argv[2], 'super' if '--super' in sys.argv else 'admin')
            mex('UPDATE users SET role=? WHERE id=?', 'super' if '--super' in sys.argv else 'admin', u['id'])
            if '--super' not in sys.argv: mex('INSERT OR IGNORE INTO memberships VALUES(?,?)', u['id'], _co())
            print('SETUP LINK (valid 48h, single use):', new_setup_link(u['id']))
    elif len(sys.argv) >= 3 and sys.argv[1] == 'import':
        with app.app_context():
            g.cid = _co()
            print('IMPORTED', import_bundle(json.load(open(sys.argv[2], encoding='utf-8')), test='--test' in sys.argv))
    elif sys.argv[1:2] == ['purge-test']:
        with app.app_context():
            g.cid = _co(); session_cid = g.cid
            from flask import session as _s
            with app.test_request_context():
                _s['cid'] = session_cid; g.cid = session_cid
                print('PURGED', purge_test_data())
    elif len(sys.argv) >= 3 and sys.argv[1] == 'seed-test':
        with app.app_context():
            g.cid = _co()
            print('IMPORTED', import_bundle(json.load(open(sys.argv[2], encoding='utf-8')), test=True))
            pn = q1("SELECT id FROM partners WHERE name='TESTING · Demo Distributor Inc.'")
            for email, role in (('test-admin@24consultant.ca', 'admin'), ('test-operator@24consultant.ca', 'operator'),
                                ('test-partner-admin@24consultant.ca', 'partner_admin'), ('test-partner-staff@24consultant.ca', 'partner_user')):
                u = create_user(email, role)
                mex('UPDATE users SET role=?, partner_id=?, company_id=?, is_test=1 WHERE id=?', role, pn['id'] if role in PARTNER_ROLES else None, _co() if role in PARTNER_ROLES else None, u['id'])
                if role not in PARTNER_ROLES: mex('INSERT OR IGNORE INTO memberships VALUES(?,?)', u['id'], _co())
                print(f'{role:14s} {email:38s} {new_setup_link(u["id"])}')
    else:
        app.run(port=int(os.environ.get('PORT', 8090)))


@app.route('/eta', methods=['GET', 'POST'])
def eta_page():
    if request.method == 'POST':
        ev = eta_events(); f = request.form
        if f.get('act') == 'calibrate':
            eta_calibrate(); flash(_('已用所有公司的历史数据重新校正。')); return redirect(url_for('eta_page'))
        if f.get('act') == 'del':
            i = inum(f.get('i'));
            if i is not None and 0 <= i < len(ev): ev.pop(i)
        elif f.get('name') and f.get('start') and f.get('end'):
            ev.append(dict(name=f['name'].strip(), start=f['start'], end=f['end'], steps=f.getlist('steps'),
                           mult=num(f.get('mult'), 1) or 1, add=num(f.get('add'), 0) or 0, note=''))
        ex("INSERT INTO settings(k,v) VALUES('eta_events',?) ON CONFLICT(k) DO UPDATE SET v=excluded.v", json.dumps(ev))
        return redirect(url_for('eta_page'))
    probe = {}
    for lane in ETA.LANES:
        a = date.today()
        probe[lane] = [(k, ETA.duration(lane, k, a, ETA.LANES[lane]['steps'][k], eta_events())) for k in ETA.LANES[lane]['steps']]
    return render_template('eta.html', sn={k: n for k, (n, h) in STD_STEPS.items()}, prior=eta_prior(), prior_at=(json.loads(gsetting('eta_prior') or '{}').get('at')), lanes=ETA.LANES, hist=ETA.HIST_EVENTS, events=eta_events(), probe=probe, cny=ETA.CNY, year=ETA.YEAR_OCEAN)


# ---- public website forms (contact + job applications) ----
SITE_HOSTS = ('24consultant.ca', 'www.24consultant.ca', 'deuxquatreconsultant.ca', 'www.deuxquatreconsultant.ca',
              'deuxquatreconsultant.com', 'www.deuxquatreconsultant.com')
INQ_DIR = os.path.join(DATA, 'inquiries'); os.makedirs(INQ_DIR, exist_ok=True)

def _notify_inquiry(row):
    """optional e-mail alert; set SMTP_HOST, SMTP_USER, SMTP_PASS (and INQUIRY_TO) in /etc/24portal.env to enable"""
    if not NT.has_email(): return
    subj = ('Job application: %s — %s' % (row['role'], row['name'])) if row['kind'] == 'apply' else ('Website contact: %s' % row['name'])
    labels = dict(name='Name', email='Email', phone='Phone', company='Company', role='Position', lang='Language')
    text = '\n'.join('%s: %s' % (labels[k], row[k]) for k in labels if row[k]) + ('\n\n' + row['message'] if row['message'] else '')
    try: NT.send_email(os.environ.get('INQUIRY_TO', 'info@24consultant.ca'), subj, text, reply_to=row['email'], link=BASE_URL + '/inbox', button='Open inbox')
    except Exception as e_: app.logger.warning('inquiry mail failed: %s', e_)

def _old_web_form():          # kept for reference; the website admin (cms.24consultant.ca) handles the forms now
    ref =request.headers.get('Origin') or request.headers.get('Referer') or ''
    host = urllib.parse.urlparse(ref).hostname or ''
    back = request.headers.get('Referer') or 'https://www.24consultant.ca/'
    if host not in SITE_HOSTS: abort(403)
    back = back.split('?')[0].split('#')[0]
    bp = request.form.get('back', '')
    if bp.startswith('/') and not bp.startswith('//') and re.fullmatch(r'[\w/.-]+', bp): back = 'https://%s%s' % (host, bp)
    f = request.form
    if f.get('website'): return redirect(back + '?sent=1#form')           # honeypot: bots fill it, people don't see it
    name, email, msg = f.get('name', '').strip()[:120], f.get('email', '').strip()[:160], f.get('message', '').strip()[:5000]
    kind = 'apply' if f.get('kind') == 'apply' else 'contact'
    ip = (request.headers.get('X-Forwarded-For') or request.remote_addr or '').split(',')[0].strip()
    if not name or not re.fullmatch(r'[^@\s]+@[^@\s]+\.[^@\s]+', email) or (kind == 'contact' and not msg):
        return redirect(back + '?err=1#form')
    recent = mq1("SELECT COUNT(*) n FROM inquiries WHERE ip=? AND at>?", ip, (datetime.now() - timedelta(hours=1)).isoformat(timespec='seconds'))['n']
    if recent >= 6: return redirect(back + '?err=2#form')
    cv_fn = cv_orig = None
    cv = request.files.get('cv')
    if cv and cv.filename:
        ext = os.path.splitext(cv.filename)[1].lower()
        if ext not in ('.pdf', '.doc', '.docx'): return redirect(back + '?err=3#form')
        cv_fn = uuid.uuid4().hex + ext; cv_orig = secure_filename(cv.filename) or ('cv' + ext)
        cv.save(os.path.join(INQ_DIR, cv_fn))
    elif kind == 'apply': return redirect(back + '?err=3#form')
    row = dict(kind=kind, name=name, email=email, phone=f.get('phone', '').strip()[:60], company=f.get('company', '').strip()[:160],
               role=f.get('role', '').strip()[:160], message=msg, lang=f.get('lang', '')[:8])
    mex('INSERT INTO inquiries(kind,name,email,phone,company,role,message,lang,cv_fn,cv_orig,ip,at) VALUES(?,?,?,?,?,?,?,?,?,?,?,?)',
        row['kind'], name, email, row['phone'], row['company'], row['role'], msg, row['lang'], cv_fn, cv_orig, ip, datetime.now().isoformat(timespec='seconds'))
    _notify_inquiry(row)
    return redirect(back + '?sent=1#form')

def _old_inbox():
    if not is_super(): abort(403)
    if request.method == 'POST':
        i = inum(request.form.get('id')); act = request.form.get('act')
        r = mq1('SELECT * FROM inquiries WHERE id=?', i)
        if r and act == 'done': mex("UPDATE inquiries SET status=? WHERE id=?", 'done' if r['status'] != 'done' else 'new', i)
        elif r and act == 'delete':
            if r['cv_fn']:
                try: os.remove(os.path.join(INQ_DIR, r['cv_fn']))
                except OSError: pass
            mex('DELETE FROM inquiries WHERE id=?', i)
        return redirect(url_for('inbox', k=request.args.get('k', '')))
    k = request.args.get('k', '')
    rows = mq('SELECT * FROM inquiries' + (' WHERE kind=?' if k in ('contact', 'apply') else '') + ' ORDER BY id DESC', *([k] if k in ('contact', 'apply') else []))
    return render_template('inbox.html', rows=rows, k=k, jobs=[(i, n, job_status()[i]) for i, n in JOB_IDS], JOB_ST=JOB_ST)

def _old_inbox_cv(i):
    if not is_super(): abort(403)
    r = mq1('SELECT * FROM inquiries WHERE id=?', i)
    if not r or not r['cv_fn']: abort(404)
    return send_from_directory(INQ_DIR, r['cv_fn'], download_name=r['cv_orig'], as_attachment=True)

JOB_IDS = [('logistics-analyst', '供应链与货运分析师'), ('customs-coordinator', '清关与贸易合规专员'), ('ecommerce-specialist', '亚马逊与电商运营专员'),
           ('software-developer', '全栈开发工程师（物流软件）'), ('sourcing-specialist', '采购与供应商关系专员（普通话）')]
JOB_ST = [('upcoming', '即将开放'), ('active', '正在招聘'), ('reviewing', '简历筛选中'), ('closed', '已关闭')]
def job_status():
    try: d = json.loads(gsetting('job_status') or '{}')
    except Exception: d = {}
    dflt = {'logistics-analyst': 'active', 'customs-coordinator': 'reviewing', 'ecommerce-specialist': 'active', 'software-developer': 'upcoming', 'sourcing-specialist': 'closed'}
    return {k: d.get(k, dflt.get(k, 'active')) for k, _n in JOB_IDS}

def _old_web_jobs():
    r = jsonify(job_status())
    o = request.headers.get('Origin', '')
    if (urllib.parse.urlparse(o).hostname or '') in SITE_HOSTS: r.headers['Access-Control-Allow-Origin'] = o
    r.headers['Cache-Control'] = 'no-cache'; r.headers['Vary'] = 'Origin'
    return r

def _old_inbox_jobs():
    if not is_super(): abort(403)
    d = {k: (request.form.get(k) if request.form.get(k) in dict(JOB_ST) else 'active') for k, _n in JOB_IDS}
    mex("INSERT INTO settings(k,v) VALUES('job_status',?) ON CONFLICT(k) DO UPDATE SET v=excluded.v", json.dumps(d))
    flash(_('招聘状态已更新，网站会立即显示。')); return redirect(url_for('inbox'))


# ---- the website's forms, messages and job openings now live in the separate website admin (cms.24consultant.ca) ----
CMS_URL = os.environ.get('CMS_URL', 'https://cms.24consultant.ca')

@app.route('/web/form', methods=['POST'])
def web_form():
    return redirect(CMS_URL + '/web/form', code=307)      # pages still cached in a visitor's browser keep working

@app.route('/web/jobs.json')
def web_jobs():
    return redirect(CMS_URL + '/web/jobs.json', code=302)

@app.route('/inbox')
@app.route('/inbox/<path:rest>')
def inbox(rest=None):
    return redirect(CMS_URL + '/inbox')


# ---- receipts & costs centre: every cost line across all batches, searchable and grouped ----
def _rc_rows(args):
    rows = q('SELECT c.*, o.code ocode, o.template otpl, o.supplier osup, o.order_date odate FROM costs c JOIN orders o ON o.id=c.order_id ORDER BY c.date DESC, c.id DESC')
    orders = {o['id']: o for o in q('SELECT * FROM orders')}
    names = {}
    out = []
    qs = (args.get('q') or '').strip().lower()
    for r in rows:
        if r['otpl'] not in names: names[r['otpl']] = {k: n for k, n, _h in tpl(r['otpl'])['steps']}
        d = dict(r); d['cat'] = names[r['otpl']].get(r['step_key'], r['step_key'])
        d['cad'] = to_base(orders[r['order_id']], r['amount'] or 0, r['currency'] or BASE)
        d['month'] = (r['date'] or '')[:7]
        out.append(d)
    def ok(d):
        if args.get('cat') and d['step_key'] != args['cat']: return False
        if args.get('oid') and str(d['order_id']) != args['oid']: return False
        if args.get('vendor') and (d['vendor'] or '') != args['vendor']: return False
        if args.get('cur') and (d['currency'] or '') != args['cur']: return False
        if args.get('from') and (d['date'] or '') < args['from']: return False
        if args.get('to') and (d['date'] or '') > args['to']: return False
        if args.get('has') == 'yes' and not d['receipt']: return False
        if args.get('has') == 'no' and d['receipt']: return False
        if qs and qs not in ' '.join(str(d.get(k) or '') for k in ('label', 'vendor', 'ocode', 'receipt_orig', 'cat', 'osup')).lower(): return False
        return True
    res = [d for d in out if ok(d)]
    srt = args.get('sort', 'date')
    if srt == 'amount': res.sort(key=lambda d: -(d['cad'] or 0))
    elif srt == 'old': res.sort(key=lambda d: (d['date'] or '', d['id']))
    return out, res

@app.route('/receipts')
def receipts():
    a = request.args
    allr, res = _rc_rows(a)
    by = a.get('by', 'cat')
    keyf = {'cat': lambda d: d['cat'], 'vendor': lambda d: d['vendor'] or _('（未填）'), 'month': lambda d: d['month'] or '—', 'batch': lambda d: d['ocode']}.get(by, lambda d: d['cat'])
    groups = {}
    for d in res:
        g_ = groups.setdefault(keyf(d), dict(n=0, cad=0.0, missing=0, cur={}))
        g_['n'] += 1; g_['cad'] += d['cad'] or 0; g_['missing'] += 0 if d['receipt'] else 1
        g_['cur'][d['currency']] = g_['cur'].get(d['currency'], 0) + (d['amount'] or 0)
    groups = sorted(groups.items(), key=lambda kv: (kv[0] if by == 'month' else -kv[1]['cad']), reverse=(by == 'month'))
    today = date.today()
    q0 = date(today.year, (today.month - 1) // 3 * 3 + 1, 1)
    lm_end = today.replace(day=1) - timedelta(days=1)
    periods = [(_('本月'), today.replace(day=1).isoformat(), today.isoformat()), (_('上月'), lm_end.replace(day=1).isoformat(), lm_end.isoformat()),
               (_('本季度'), q0.isoformat(), today.isoformat()), (_('今年'), date(today.year, 1, 1).isoformat(), today.isoformat()),
               (_('去年'), date(today.year - 1, 1, 1).isoformat(), date(today.year - 1, 12, 31).isoformat())]
    opts = dict(cats=sorted({(d['step_key'], d['cat']) for d in allr}, key=lambda x: x[1]),
                vendors=sorted({d['vendor'] for d in allr if d['vendor']}), curs=sorted({d['currency'] for d in allr if d['currency']}),
                orders=sorted({(d['order_id'], d['ocode']) for d in allr}, key=lambda x: x[1]))
    tot = dict(n=len(res), cad=sum(d['cad'] or 0 for d in res), missing=sum(1 for d in res if not d['receipt']))
    qsx = urllib.parse.urlencode({k: v for k, v in a.items() if v and k not in ('by',)})
    qsp = urllib.parse.urlencode({k: v for k, v in a.items() if v and k not in ('by', 'from', 'to')})
    return render_template('receipts.html', qsp=qsp, rows=res, groups=groups, by=by, a=a, opts=opts, tot=tot, periods=periods, qsx=qsx)

@app.route('/receipts.csv')
def receipts_csv():
    _all, res = _rc_rows(request.args); out = io.StringIO(); w = csv.writer(out)
    w.writerow([_('日期'), _('批次'), _('类别'), _('项目'), _('供应商/公司'), _('金额'), _('币种'), _('折合') + BASE, _('收据文件')])
    for d in res: w.writerow([d['date'], d['ocode'], d['cat'], d['label'], d['vendor'], d['amount'], d['currency'], round(d['cad'] or 0, 2), d['receipt_orig'] or ''])
    return Response('﻿' + out.getvalue(), mimetype='text/csv', headers={'Content-Disposition': 'attachment; filename=receipts.csv'})

@app.route('/receipts.zip')
def receipts_zip():
    import zipfile
    _all, res = _rc_rows(request.args); buf = io.BytesIO()
    with zipfile.ZipFile(buf, 'w', zipfile.ZIP_DEFLATED) as z:
        for d in res:
            if not d['receipt']: continue
            pth = os.path.join(UPLOADS, d['receipt'])
            if os.path.exists(pth):
                nm = '%s_%s_%s_%s_%s' % (d['date'] or '', d['ocode'], d['step_key'], secure_filename(d['vendor'] or 'x') or 'x', d['receipt_orig'] or d['receipt'])
                z.write(pth, '%s/%s' % (d['month'] or 'nodate', nm))
    buf.seek(0)
    return Response(buf.getvalue(), mimetype='application/zip', headers={'Content-Disposition': 'attachment; filename=receipts.zip'})

# ---- modules kept in their own files ----
import sys as _sys, payments as _payments, shipping as _shipping, audit as _audit, planning as _planning, security as _security
_security.register(_sys.modules[__name__])
_audit.register(_sys.modules[__name__])
import dataprotect as _dataprotect
_dataprotect.register(_sys.modules[__name__])
import secreport as _secreport
_secreport.register(_sys.modules[__name__])
_planning.register(_sys.modules[__name__])
_payments.register(_sys.modules[__name__])
_shipping.register(_sys.modules[__name__])
import porders as _porders
_porders.register(_sys.modules[__name__])
import bridge as _bridge                     # sign-in check and page frame for the new Laravel pages (v2/)
_bridge.register(_sys.modules[__name__])
import accounting as _accounting
_accounting.register(_sys.modules[__name__])
import channels as _channels                 # 渠道: Amazon stores, websites, distributors; FBM shipping desk and the warehouse role
_channels.register(_sys.modules[__name__])
import websso as _websso                       # website admin through the portal sign-in, and the content-manager role
_websso.register(_sys.modules[__name__])
