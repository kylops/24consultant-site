"""24 Consultant website admin (cms.24consultant.ca): website messages and job applications, job openings,
and editing the text of the public site in all its languages. Separate from the portal: own login, own data.

Data lives in CMS_DATA (default /var/lib/24cms): cms.db, inquiries/ (CVs), secret.
The site itself is the folder SITE_ROOT (the built static site that nginx serves). Text edits are written straight into its
HTML files and remembered, so they can be put back after the site is rebuilt or pulled again:  python cms.py reapply
Admin accounts:  python cms.py adduser you@example.com "Your name"   (e-mails a link to set the password, or prints it)
"""
import os, re, sys, json, uuid, sqlite3, secrets, hashlib, hmac, time, glob, html, urllib.parse
from datetime import datetime, timedelta
from functools import wraps
from flask import Flask, request, session, redirect, render_template, abort, flash, send_from_directory, jsonify, url_for, g
from werkzeug.security import generate_password_hash, check_password_hash
from werkzeug.utils import secure_filename
import htmledit as H
import notify as NT
import mails as MAIL
TEAM_LANG = os.environ.get('CMS_LANG', 'zh') if os.environ.get('CMS_LANG', 'zh') in ('zh', 'en', 'fr') else 'zh'

DATA = os.environ.get('CMS_DATA', '/var/lib/24cms')
SITE_ROOT = os.environ.get('SITE_ROOT', '/var/www/24consultant')
BASE_URL = os.environ.get('CMS_URL', 'https://cms.24consultant.ca')
CV_MAX = 5 * 1024 * 1024                      # CVs: PDF only, 5 MB at most
PORTAL_URL = os.environ.get('PORTAL_URL', 'https://portal.24consultant.ca').rstrip('/')
SITE_URL = os.environ.get('SITE_URL', 'https://www.24consultant.ca')
os.makedirs(DATA, exist_ok=True)
INQ_DIR = os.path.join(DATA, 'inquiries'); os.makedirs(INQ_DIR, exist_ok=True)
DB = os.path.join(DATA, 'cms.db')
LANGS = [('en', 'English'), ('fr', 'Français'), ('zh', '简体中文'), ('zh-hant', '繁體中文'), ('es', 'Español'), ('it', 'Italiano'), ('de', 'Deutsch'), ('ja', '日本語'), ('pt', 'Português')]
LN = dict(LANGS)
SITE_HOSTS = ('24consultant.ca', 'www.24consultant.ca', 'deuxquatreconsultant.ca', 'www.deuxquatreconsultant.ca',
              'deuxquatreconsultant.com', 'www.deuxquatreconsultant.com')
JOB_ST = [('upcoming', '即将开放'), ('active', '正在招聘'), ('reviewing', '简历筛选中'), ('closed', '已关闭')]
JOBS0 = [('logistics-analyst', '供应链与货运分析师', 'active'), ('customs-coordinator', '清关与贸易合规专员', 'reviewing'),
         ('ecommerce-specialist', '亚马逊与电商运营专员', 'active'), ('software-developer', '全栈开发工程师（物流软件）', 'upcoming'),
         ('sourcing-specialist', '采购与供应商关系专员（普通话）', 'closed')]

SCHEMA = '''
CREATE TABLE IF NOT EXISTS users(id INTEGER PRIMARY KEY, email TEXT UNIQUE, name TEXT, pw TEXT, role TEXT DEFAULT 'admin', active INTEGER DEFAULT 1,
  setup_token TEXT, setup_until TEXT, created_at TEXT, last_login TEXT);
CREATE TABLE IF NOT EXISTS inquiries(id INTEGER PRIMARY KEY, kind TEXT, name TEXT, email TEXT, phone TEXT, company TEXT, role TEXT, message TEXT, lang TEXT,
  cv_fn TEXT, cv_orig TEXT, ip TEXT, at TEXT, status TEXT DEFAULT 'new', note TEXT);
CREATE TABLE IF NOT EXISTS jobs(slug TEXT PRIMARY KEY, name TEXT, status TEXT, sort INTEGER);
CREATE TABLE IF NOT EXISTS edits(id INTEGER PRIMARY KEY, file TEXT, key TEXT, lang TEXT, old TEXT, new TEXT, at TEXT, user_id INTEGER, state TEXT DEFAULT 'live');
CREATE INDEX IF NOT EXISTS ix_edits ON edits(file, key);
CREATE TABLE IF NOT EXISTS log(id INTEGER PRIMARY KEY, at TEXT, user_id INTEGER, what TEXT);
CREATE TABLE IF NOT EXISTS logins(ip TEXT, at TEXT);
'''

app = Flask(__name__)
def _secret():
    p = os.path.join(DATA, 'secret')
    if not os.path.exists(p):
        with open(p, 'w') as f: f.write(secrets.token_hex(32))
        os.chmod(p, 0o600)
    return open(p).read().strip()
app.secret_key = os.environ.get('CMS_SECRET') or _secret()
app.config.update(SESSION_COOKIE_SECURE=BASE_URL.startswith('https'), SESSION_COOKIE_HTTPONLY=True, SESSION_COOKIE_SAMESITE='Lax',
                  MAX_CONTENT_LENGTH=8 * 1024 * 1024, PERMANENT_SESSION_LIFETIME=timedelta(days=14))


def db():
    if 'db' not in g:
        g.db = sqlite3.connect(DB); g.db.row_factory = sqlite3.Row
    return g.db
@app.teardown_appcontext
def _close(e):
    d = g.pop('db', None)
    if d: d.close()
def q(sql, *a): return db().execute(sql, a).fetchall()
def q1(sql, *a): return db().execute(sql, a).fetchone()
def ex(sql, *a):
    c = db().execute(sql, a); db().commit(); return c
def now(): return datetime.now().isoformat(timespec='seconds')
def init():
    c = sqlite3.connect(DB); c.executescript(SCHEMA)
    if not c.execute('SELECT COUNT(*) FROM jobs').fetchone()[0]:
        for i, (s, n, st) in enumerate(JOBS0): c.execute('INSERT INTO jobs(slug,name,status,sort) VALUES(?,?,?,?)', (s, n, st, i))
    c.commit(); c.close()
init()


# ---------- sign-in ----------
def me():
    if 'me' not in g:
        g.me = q1('SELECT * FROM users WHERE id=? AND active=1', session.get('uid')) if session.get('uid') else None
    return g.me
def login_required(f):
    @wraps(f)
    def w(*a, **k):
        if not me(): return redirect(url_for('login', next=request.full_path))
        return f(*a, **k)
    return w
def csrf():
    if '_csrf' not in session: session['_csrf'] = secrets.token_hex(16)
    return session['_csrf']
app.jinja_env.globals.update(csrf=csrf, me=me, LANGS=LANGS, LN=LN, SITE_URL=SITE_URL, JOB_ST=JOB_ST)
PUBLIC = {'login', 'setpw', 'forgot', 'web_form', 'web_jobs', 'static', 'health', 'sso'}
@app.before_request
def _guard():
    if request.method == 'POST' and request.endpoint not in ('web_form',):
        if not hmac.compare_digest(request.form.get('_csrf', ''), session.get('_csrf', '-')): abort(400)
    if request.endpoint not in PUBLIC and not me():
        return redirect(url_for('login', next=request.full_path))
def logit(what): ex('INSERT INTO log(at,user_id,what) VALUES(?,?,?)', now(), session.get('uid'), what[:500])

def client_ip(): return (request.headers.get('X-Forwarded-For') or request.remote_addr or '').split(',')[0].strip()

@app.route('/health')
def health(): return 'ok'

@app.route('/login', methods=['GET', 'POST'])
def login():
    if request.method == 'POST':
        ip = client_ip(); since = (datetime.now() - timedelta(minutes=15)).isoformat(timespec='seconds')
        if q1('SELECT COUNT(*) n FROM logins WHERE ip=? AND at>?', ip, since)['n'] >= 8:
            flash('尝试次数太多，请 15 分钟后再试。'); return redirect(url_for('login'))
        u = q1('SELECT * FROM users WHERE email=? AND active=1', request.form.get('email', '').strip().lower())
        if u and u['pw'] and check_password_hash(u['pw'], request.form.get('password', '')):
            session.clear(); session.permanent = True; session['uid'] = u['id']
            ex('UPDATE users SET last_login=? WHERE id=?', now(), u['id'])
            nx = request.args.get('next', '/')
            return redirect(nx if nx.startswith('/') and not nx.startswith('//') else '/')
        ex('INSERT INTO logins(ip,at) VALUES(?,?)', ip, now())
        flash('邮箱或密码不对。')
    return render_template('login.html', portal=PORTAL_URL)

@app.route('/sso')
def sso():
    """signed in from the portal: the portal gave a one-time ticket; ask the portal (server to server) whose it is"""
    t = request.args.get('t', '')
    if not t or len(t) > 100: return redirect(url_for('login'))
    try:
        import urllib.request
        req = urllib.request.Request(PORTAL_URL + '/_bridge/sso', data=urllib.parse.urlencode({'t': t}).encode(), method='POST',
                                     headers={'Content-Type': 'application/x-www-form-urlencoded'})
        with urllib.request.urlopen(req, timeout=10) as r: j = json.loads(r.read())
    except Exception:
        j = {}
    if not j.get('ok') or not j.get('email'):
        flash('Portal 登录链接已失效，请从 Portal 再点一次“官网后台”。'); return redirect(url_for('login'))
    em = j['email'].strip().lower(); role = 'content' if j.get('role') == 'content' else 'admin'
    u = q1('SELECT * FROM users WHERE email=?', em)
    if not u:
        ex('INSERT INTO users(email,name,role,created_at) VALUES(?,?,?,?)', em, j.get('name') or em, role, now()); u = q1('SELECT * FROM users WHERE email=?', em)
        logit('通过 Portal 登录，自动建立账号 ' + em)
    elif not u['active']:
        flash('这个账号在网站后台已被停用。'); return redirect(url_for('login'))
    else:
        ex('UPDATE users SET role=?, name=COALESCE(NULLIF(name,\'\'),?) WHERE id=?', role, j.get('name') or em, u['id'])
    session.clear(); session.permanent = True; session['uid'] = u['id']
    ex('UPDATE users SET last_login=? WHERE id=?', now(), u['id'])
    return redirect('/')

@app.route('/logout', methods=['POST'])
def logout():
    session.clear(); return redirect(url_for('login'))

def send_setup(u, reset=False):
    tok = secrets.token_urlsafe(32)
    ex('UPDATE users SET setup_token=?, setup_until=? WHERE id=?', hashlib.sha256(tok.encode()).hexdigest(), (datetime.now() + timedelta(hours=48)).isoformat(timespec='seconds'), u['id'])
    link = '%s/setpw/%s' % (BASE_URL, tok)
    subj, text, htm = MAIL.account_mail('reset' if reset else 'setup', TEAM_LANG, link)
    ok = False
    if NT.has_email():
        try: ok = NT.send_email(u['email'], subj, text, html=htm)
        except Exception: ok = False
    return ok, link

@app.route('/forgot', methods=['GET', 'POST'])
def forgot():
    if request.method == 'POST':
        u = q1('SELECT * FROM users WHERE email=? AND active=1', request.form.get('email', '').strip().lower())
        if u: send_setup(u, reset=True)
        flash('如果这个邮箱有账户，我们已经发了重设密码的链接。'); return redirect(url_for('login'))
    return render_template('forgot.html')

@app.route('/setpw/<tok>', methods=['GET', 'POST'])
def setpw(tok):
    h = hashlib.sha256(tok.encode()).hexdigest()
    u = q1('SELECT * FROM users WHERE setup_token=? AND active=1', h)
    if not u or (u['setup_until'] or '') < now(): return render_template('message.html', title='链接已失效', text='这个链接已经用过或过期了。请在登录页点"忘记密码"重新获取。'), 410
    if request.method == 'POST':
        pw = request.form.get('password', '')
        if len(pw) < 12 or not re.search(r'[A-Za-z]', pw) or not re.search(r'\d', pw) or not re.search(r'[^A-Za-z0-9]', pw):
            flash('密码至少 12 位，要有字母、数字和特殊字符（例如 ! @ # $ %）。')
        elif pw != request.form.get('password2'): flash('两次输入的密码不一样。')
        else:
            ex('UPDATE users SET pw=?, setup_token=NULL, setup_until=NULL WHERE id=?', generate_password_hash(pw), u['id'])
            session.clear(); session['uid'] = u['id']; session.permanent = True
            flash('密码已设置。'); return redirect('/')
    return render_template('setpw.html', u=u)


# ---------- public endpoints the website calls ----------
def _cors(r):
    o = request.headers.get('Origin', '')
    if (urllib.parse.urlparse(o).hostname or '') in SITE_HOSTS: r.headers['Access-Control-Allow-Origin'] = o
    r.headers['Vary'] = 'Origin'; return r

def _notify_inquiry(row, cv=None):
    """the team gets an alert in the admin language (with the CV attached); the person who wrote gets a receipt in the language of the page they used"""
    if not NT.has_email(): return
    try:
        subj, text, htm = MAIL.team_alert(row, TEAM_LANG, BASE_URL + '/inbox')
        NT.send_email(os.environ.get('INQUIRY_TO', 'info@24consultant.ca'), subj, text, reply_to=row['email'], html=htm,
                      attachments=[(cv[0], cv[1], 'application/pdf')] if cv else None)
    except Exception as e_: app.logger.warning('inquiry alert failed: %s', e_)
    try:
        subj, text, htm = MAIL.confirmation(row)
        NT.send_email(row['email'], subj, text, reply_to=os.environ.get('INQUIRY_TO', 'info@24consultant.ca'), html=htm)
    except Exception as e_: app.logger.warning('inquiry receipt failed: %s', e_)

def _spam_reason(f, name, email, msg):
    """checks a person filling in the form on the site never trips; returns why it looks like spam, or ''"""
    try: took = time.time() * 1000 - float(f.get('t') or 0)
    except ValueError: took = -1
    if not f.get('t') or took < 0: return 'no page time'                        # posted straight to the endpoint, not from the page
    if took < 3000: return 'too fast'                                           # filled in under 3 s
    links = len(re.findall(r'https?://|www\.|\[url|<a\s', msg, re.I))
    if re.search(r'https?://|www\.|<|>', name, re.I): return 'link in name'
    if links > 2: return 'links'
    if msg and not re.search(r'[A-Za-zÀ-ÿ\u4e00-\u9fff\u3040-\u30ff]{2}', msg): return 'no words'
    if msg and q1('SELECT 1 FROM inquiries WHERE email=? AND message=? AND at>? LIMIT 1', email, msg,
                  (datetime.now() - timedelta(days=1)).isoformat(timespec='seconds')): return 'repeat'
    return ''

@app.route('/web/form', methods=['POST'])
def web_form():
    ref = request.headers.get('Origin') or request.headers.get('Referer') or ''
    host = urllib.parse.urlparse(ref).hostname or ''
    if host not in SITE_HOSTS: abort(403)
    back = (request.headers.get('Referer') or SITE_URL + '/').split('?')[0].split('#')[0]
    bp = request.form.get('back', '')
    if bp.startswith('/') and not bp.startswith('//') and re.fullmatch(r'[\w/.-]+', bp): back = 'https://%s%s' % (host, bp)
    f = request.form
    if f.get('website'): return redirect(back + '?sent=1#form')                 # honeypot
    name, email, msg = f.get('name', '').strip()[:120], f.get('email', '').strip()[:160], f.get('message', '').strip()[:5000]
    kind = 'apply' if f.get('kind') == 'apply' else 'contact'
    ip = client_ip()
    why = _spam_reason(f, name, email, msg)
    if why:                                                                     # dropped quietly: the bot still sees "sent"
        logit('表单被当作垃圾信息丢弃（%s）：%s %s' % (why, ip, email)); return redirect(back + '?sent=1#form')
    if kind == 'apply':                                                         # only while the job is open
        job = q1('SELECT * FROM jobs WHERE slug=?', (f.get('job') or '').strip()[:60]) if f.get('job') else None
        if f.get('job') and (not job or job['status'] != 'active'): return redirect(back + '?err=4#form')
    if not name or not re.fullmatch(r'[^@\s]+@[^@\s]+\.[^@\s]+', email) or (kind == 'contact' and not msg):
        return redirect(back + '?err=1#form')
    if q1('SELECT COUNT(*) n FROM inquiries WHERE ip=? AND at>?', ip, (datetime.now() - timedelta(hours=1)).isoformat(timespec='seconds'))['n'] >= 6:
        return redirect(back + '?err=2#form')
    cv_fn = cv_orig = None; cv = request.files.get('cv'); cv_bytes = None
    if cv and cv.filename:
        ext = os.path.splitext(cv.filename)[1].lower()
        data = cv.read(CV_MAX + 1)
        if ext != '.pdf' or len(data) > CV_MAX or not data.startswith(b'%PDF-'): return redirect(back + '?err=3#form')     # PDF only, 5 MB at most
        cv_fn = uuid.uuid4().hex + ext; cv_orig = secure_filename(cv.filename) or ('cv' + ext)
        with open(os.path.join(INQ_DIR, cv_fn), 'wb') as fh: fh.write(data)
        cv_bytes = data
    elif kind == 'apply': return redirect(back + '?err=3#form')
    row = dict(kind=kind, name=name, email=email, phone=f.get('phone', '').strip()[:60], company=f.get('company', '').strip()[:160],
               role=f.get('role', '').strip()[:160], message=msg, lang=f.get('lang', '')[:8])
    ex('INSERT INTO inquiries(kind,name,email,phone,company,role,message,lang,cv_fn,cv_orig,ip,at) VALUES(?,?,?,?,?,?,?,?,?,?,?,?)',
       kind, name, email, row['phone'], row['company'], row['role'], msg, row['lang'], cv_fn, cv_orig, ip, now())
    _notify_inquiry(row, (cv_orig, cv_bytes) if cv_bytes else None)
    return redirect(back + '?sent=1#form')

@app.errorhandler(413)
def too_big(e_):
    """a file over the upload limit: back to the form with the CV message instead of an error page"""
    if request.path == '/web/form':
        back = (request.headers.get('Referer') or SITE_URL + '/').split('?')[0].split('#')[0]
        if (urllib.parse.urlparse(back).hostname or '') in SITE_HOSTS: return redirect(back + '?err=3#form')
    return 'File too large', 413

@app.route('/web/jobs.json')
def web_jobs():
    r = jsonify({j['slug']: j['status'] for j in q('SELECT * FROM jobs')})
    r.headers['Cache-Control'] = 'no-cache'; return _cors(r)


# ---------- dashboard, inbox, jobs ----------
@app.route('/')
def home():
    n = {k: q1("SELECT COUNT(*) n FROM inquiries WHERE kind=? AND status='new'", k)['n'] for k in ('contact', 'apply')}
    recent = q("SELECT e.*, u.name uname FROM edits e LEFT JOIN users u ON u.id=e.user_id ORDER BY e.id DESC LIMIT 8")
    return render_template('home.html', n=n, recent=recent, latest=q('SELECT * FROM inquiries ORDER BY id DESC LIMIT 5'),
                           jobs=q('SELECT * FROM jobs ORDER BY sort'), npages=len(page_index()), site_ok=os.path.isdir(SITE_ROOT))

@app.route('/inbox', methods=['GET', 'POST'])
def inbox():
    if request.method == 'POST':
        i = request.form.get('id', type=int); act = request.form.get('act'); r = q1('SELECT * FROM inquiries WHERE id=?', i)
        if r and act == 'done': ex('UPDATE inquiries SET status=? WHERE id=?', 'done' if r['status'] != 'done' else 'new', i)
        elif r and act == 'note': ex('UPDATE inquiries SET note=? WHERE id=?', request.form.get('note', '')[:2000], i)
        elif r and act == 'delete':
            if r['cv_fn']:
                try: os.remove(os.path.join(INQ_DIR, r['cv_fn']))
                except OSError: pass
            ex('DELETE FROM inquiries WHERE id=?', i); logit('删除留言 #%d %s' % (i, r['email']))
        return redirect(url_for('inbox', k=request.args.get('k', ''), s=request.args.get('s', '')))
    k, s, qq = request.args.get('k', ''), request.args.get('s', ''), request.args.get('q', '').strip()
    sql, a = 'SELECT * FROM inquiries WHERE 1=1', []
    if k in ('contact', 'apply'): sql += ' AND kind=?'; a.append(k)
    if s in ('new', 'done'): sql += ' AND status=?'; a.append(s)
    if qq: sql += ' AND (name LIKE ? OR email LIKE ? OR company LIKE ? OR message LIKE ? OR role LIKE ?)'; a += ['%' + qq + '%'] * 5
    return render_template('inbox.html', rows=q(sql + ' ORDER BY id DESC', *a), k=k, s=s, qq=qq)

@app.route('/inbox/<int:i>/cv')
def inbox_cv(i):
    r = q1('SELECT * FROM inquiries WHERE id=?', i)
    if not r or not r['cv_fn']: abort(404)
    return send_from_directory(INQ_DIR, r['cv_fn'], download_name=r['cv_orig'], as_attachment=True)

@app.route('/jobs', methods=['GET', 'POST'])
def jobs():
    if request.method == 'POST':
        for j in q('SELECT * FROM jobs'):
            st = request.form.get('st_' + j['slug'])
            if st in dict(JOB_ST) and st != j['status']:
                ex('UPDATE jobs SET status=? WHERE slug=?', st, j['slug']); logit('职位 %s → %s' % (j['slug'], st))
        flash('招聘状态已更新，网站马上就会显示。'); return redirect(url_for('jobs'))
    return render_template('jobs.html', jobs=q('SELECT * FROM jobs ORDER BY sort'))


# ---------- the site's pages ----------
PFX = [c for c, _n in LANGS if c != 'en']
def lang_of(rel):
    first = rel.split('/', 1)[0]
    return (first, rel.split('/', 1)[1]) if first in PFX and '/' in rel else ('en', rel)
def file_for(page, lang): return os.path.join(SITE_ROOT, page if lang == 'en' else lang + '/' + page)
def rel_of(page, lang): return page if lang == 'en' else lang + '/' + page

def page_index():
    """{page: [langs]} for every html page of the site"""
    out = {}
    for f in glob.glob(os.path.join(SITE_ROOT, '**', '*.html'), recursive=True):
        rel = os.path.relpath(f, SITE_ROOT).replace(os.sep, '/')
        if rel.startswith('.') or '/.' in rel: continue
        l, p = lang_of(rel); out.setdefault(p, []).append(l)
    return dict(sorted(out.items(), key=lambda kv: (kv[0].count('/'), kv[0] != 'index.html', kv[0])))

def read(path):
    with open(path, encoding='utf-8') as f: return f.read()
def write(path, src):
    tmp = path + '.cms-tmp'
    with open(tmp, 'w', encoding='utf-8') as f: f.write(src)
    try: os.chmod(tmp, os.stat(path).st_mode & 0o777)
    except OSError: pass
    os.replace(tmp, path)

def page_title(src):
    m = re.search(r'<title>(.*?)</title>', src, re.S); return html.unescape(m.group(1)).split(' | ')[0] if m else ''

def safe_page(p):
    p = (p or '').lstrip('/')
    if not p.endswith('.html') or '..' in p or p.startswith('.'): abort(404)
    return p

@app.route('/pages')
def pages():
    idx = page_index(); l = request.args.get('l', 'zh' if 'zh' in PFX else 'en')
    rows = []
    for p, ls in idx.items():
        f = file_for(p, l if l in ls else 'en')
        try: t = page_title(read(f))
        except OSError: t = p
        rows.append(dict(p=p, langs=ls, title=t, n=q1('SELECT COUNT(*) n FROM edits WHERE file LIKE ? AND state=?', '%' + p, 'live')['n']))
    groups = {}
    for r in rows: groups.setdefault(r['p'].split('/')[0] if '/' in r['p'] else '', []).append(r)
    return render_template('pages.html', groups=groups, l=l, total=len(rows))

GROUPS = [('seo', '搜索结果里显示的标题和简介'), ('body', '正文'), ('shared', '页眉、菜单和页脚（每页都有）')]
@app.route('/page', methods=['GET', 'POST'])
def page():
    p = safe_page(request.args.get('p')); l = request.args.get('l', 'en')
    if l not in LN: abort(404)
    path = file_for(p, l)
    if not os.path.isfile(path): abort(404)
    if request.method == 'POST':
        src = read(path); bl = {b['key']: b for b in H.blocks(src)}; n = 0; spread = 0
        for k, v in request.form.items():
            if not k.startswith('b:'): continue
            key = k[2:]; b = bl.get(key)
            if not b or request.form.get('h:' + key) != hsh(b['html']): continue        # changed underneath since the page was opened
            if unchanged(v, b): continue
            new = H.to_html(v, b['rich'], attr=key == '@description')
            src2, st = H.replace(src, key, new, expect=b['html'])
            if st != 'ok': continue
            src = src2; n += 1
            ex('INSERT INTO edits(file,key,lang,old,new,at,user_id) VALUES(?,?,?,?,?,?,?)', rel_of(p, l), key, l, b['html'], new, now(), session['uid'])
            if b['shared'] and request.form.get('all_' + key):
                spread += apply_everywhere(l, p, key, b['html'], new)
            bl = {x['key']: x for x in H.blocks(src)}
        if n: write(path, src); logit('编辑 %s（%s）%d 处' % (rel_of(p, l), l, n))
        flash(('已保存 %d 处修改，网站上马上生效。' % n + ('另外同步到了同语言的 %d 个页面。' % spread if spread else '')) if n else '没有修改。')
        return redirect(url_for('page', p=p, l=l) + (request.form.get('anchor') or ''))
    src = read(path); bl = H.blocks(src)
    live = {r['key']: r for r in q("SELECT * FROM edits WHERE file=? AND state='live' ORDER BY id", rel_of(p, l))}
    grp = {'seo': [], 'body': [], 'shared': []}
    for b in bl:
        b['h'] = hsh(b['html']); b['edited'] = b['key'] in live
        grp['seo' if b['key'].startswith('@') else ('shared' if b['shared'] else 'body')].append(b)
    return render_template('page.html', p=p, l=l, grp=grp, GROUPS=GROUPS, langs=page_index().get(p, []), title=page_title(src),
                           url=SITE_URL + '/' + rel_of(p, l).replace('index.html', ''))

def unchanged(v, b):
    """the textarea still shows what the page has (browsers turn newlines into CRLF and may trim)"""
    v = v.replace('\r\n', '\n')
    if b['rich']: return v.strip() == b['html'].strip()
    return re.sub(r'\s+', ' ', v).strip() == b['text']

def hsh(s): return hashlib.sha1(s.encode(), usedforsecurity=False).hexdigest()[:12]

def apply_everywhere(l, page0, key, old, new):
    """a header / footer text changed on one page: change it on every page of that language that still has the old text"""
    n = 0
    for p, ls in page_index().items():
        if p == page0 or l not in ls: continue
        f = file_for(p, l); src = read(f); src2, st = H.replace(src, key, new, expect=old)
        if st == 'ok':
            write(f, src2); n += 1
            ex('INSERT INTO edits(file,key,lang,old,new,at,user_id) VALUES(?,?,?,?,?,?,?)', rel_of(p, l), key, l, old, new, now(), session['uid'])
    return n

@app.route('/block', methods=['GET', 'POST'])
def block():
    """one piece of text in every language, side by side"""
    p = safe_page(request.args.get('p')); key = request.args.get('k', '')
    ls = page_index().get(p, [])
    if request.method == 'POST':
        n = 0
        for l in ls:
            v = request.form.get('v_' + l)
            if v is None: continue
            f = file_for(p, l); src = read(f); b = H.find(src, key)
            if not b or request.form.get('h_' + l) != hsh(b['html']): continue
            if unchanged(v, b): continue
            new = H.to_html(v, b['rich'], attr=key == '@description')
            src2, st = H.replace(src, key, new, expect=b['html'])
            if st == 'ok':
                write(f, src2); n += 1
                ex('INSERT INTO edits(file,key,lang,old,new,at,user_id) VALUES(?,?,?,?,?,?,?)', rel_of(p, l), key, l, b['html'], new, now(), session['uid'])
        if n: logit('多语言编辑 %s %s：%d 种语言' % (p, key, n))
        flash('已保存 %d 种语言。' % n if n else '没有修改。')
        return redirect(url_for('block', p=p, k=key))
    rows = []
    for l, _n in LANGS:
        if l not in ls: continue
        b = H.find(read(file_for(p, l)), key)
        if b: b['h'] = hsh(b['html']); rows.append((l, b))
    return render_template('block.html', p=p, key=key, rows=rows, back=request.args.get('back', 'en'))

@app.route('/search')
def search():
    qq = request.args.get('q', '').strip(); l = request.args.get('l', '')
    hits = []
    if len(qq) >= 2:
        low = qq.lower()
        for p, ls in page_index().items():
            for lg in ls:
                if l and lg != l: continue
                for b in H.blocks(read(file_for(p, lg))):
                    if low in b['text'].lower():
                        hits.append(dict(p=p, l=lg, key=b['key'], text=b['text'], shared=b['shared']))
                        if len(hits) >= 300: break
    return render_template('search.html', hits=hits, qq=qq, l=l)


# ---------- history, undo, re-apply ----------
@app.route('/history', methods=['GET', 'POST'])
def history():
    if request.method == 'POST':
        e = q1('SELECT * FROM edits WHERE id=?', request.form.get('id', type=int))
        if e and e['state'] == 'live':
            f = os.path.join(SITE_ROOT, e['file']); src = read(f); src2, st = H.replace(src, e['key'], e['old'], expect=e['new'])
            if st in ('ok', 'same'):
                if st == 'ok': write(f, src2)
                ex("UPDATE edits SET state='reverted' WHERE id=?", e['id']); logit('撤销修改 #%d %s' % (e['id'], e['file'])); flash('已撤销，网站已恢复原来的文字。')
            else: flash('撤销不了：这段文字后来又被改过。请先撤销后面那次修改。')
        return redirect(url_for('history'))
    return render_template('history.html', rows=q('SELECT e.*, u.name uname FROM edits e LEFT JOIN users u ON u.id=e.user_id ORDER BY e.id DESC LIMIT 400'),
                           log=q('SELECT l.*, u.name uname FROM log l LEFT JOIN users u ON u.id=l.user_id ORDER BY l.id DESC LIMIT 100'))

def reapply(conn=None):
    """after the site was rebuilt or pulled again, put every live edit back. -> (applied, already, conflicts)"""
    c = conn or db(); out = [0, 0, []]
    latest = {}
    for e in c.execute("SELECT * FROM edits WHERE state='live' ORDER BY id").fetchall(): latest[(e['file'], e['key'])] = e
    files = {}
    for (fn, key), e in latest.items():
        f = os.path.join(SITE_ROOT, fn)
        if not os.path.isfile(f): out[2].append((fn, key, 'page gone')); continue
        src = files.get(f) or read(f)
        b = H.find(src, key)
        if not b: out[2].append((fn, key, 'text block gone')); continue
        if b['html'] == e['new']: out[1] += 1; continue
        first = c.execute("SELECT old FROM edits WHERE file=? AND key=? AND state='live' ORDER BY id LIMIT 1", (fn, key)).fetchone()['old']
        if b['html'] in (e['old'], first):
            files[f], _ = H.replace(src, key, e['new']); out[0] += 1
        else: out[2].append((fn, key, 'site text changed: ' + re.sub('<[^>]+>', '', b['html'])[:60]))
    for f, src in files.items(): write(f, src)
    return out

@app.route('/sync', methods=['POST'])
def sync():
    a, same, bad = reapply(); logit('重新套用修改：%d 处，冲突 %d' % (a, len(bad)))
    flash('重新套用了 %d 处修改（%d 处本来就在）。' % (a, same) + (' 有 %d 处因为网站原文改了没法自动套用，见下方。' % len(bad) if bad else ''))
    session['sync_bad'] = bad[:50]
    return redirect(url_for('history'))

@app.route('/export.json')
def export():
    rows = [dict(r) for r in q("SELECT file,key,lang,old,new,at FROM edits WHERE state='live' ORDER BY id")]
    return app.response_class(json.dumps(rows, ensure_ascii=False, indent=1), mimetype='application/json',
                              headers={'Content-Disposition': 'attachment; filename=cms-edits.json'})


# ---------- people who can sign in here ----------
@app.route('/users', methods=['GET', 'POST'])
def users():
    if (me()['role'] or 'admin') == 'content': abort(403)          # content managers edit the site, admins manage accounts
    if request.method == 'POST':
        act = request.form.get('act')
        if act == 'add':
            em = request.form.get('email', '').strip().lower()
            if not re.fullmatch(r'[^@\s]+@[^@\s]+\.[^@\s]+', em): flash('邮箱格式不对。')
            elif q1('SELECT id FROM users WHERE email=?', em): flash('这个邮箱已经有账户了。')
            else:
                ex('INSERT INTO users(email,name,role,created_at) VALUES(?,?,?,?)', em, request.form.get('name', '').strip() or em, 'admin', now())
                ok, link = send_setup(q1('SELECT * FROM users WHERE email=?', em)); logit('添加后台用户 ' + em)
                flash('已发送设置密码的邮件。' if ok else '邮件没发出去（服务器没配邮件）。把这个链接发给对方，48 小时内有效：' + link)
        elif act in ('toggle', 'reset'):
            u = q1('SELECT * FROM users WHERE id=?', request.form.get('id', type=int))
            if u and u['id'] != session['uid']:
                if act == 'toggle': ex('UPDATE users SET active=1-active WHERE id=?', u['id']); logit(('停用 ' if u['active'] else '启用 ') + u['email'])
                else:
                    ok, link = send_setup(u, reset=True); flash('已发送重设密码的邮件。' if ok else '邮件没发出去。重设链接：' + link)
        return redirect(url_for('users'))
    return render_template('users.html', rows=q('SELECT * FROM users ORDER BY id'))


# ---------- command line ----------
def _cli():
    cmd = sys.argv[1] if len(sys.argv) > 1 else ''
    with app.app_context():
        if cmd == 'adduser':
            em, nm = sys.argv[2].strip().lower(), (sys.argv[3] if len(sys.argv) > 3 else sys.argv[2])
            u = q1('SELECT * FROM users WHERE email=?', em)
            if not u: ex('INSERT INTO users(email,name,role,created_at) VALUES(?,?,?,?)', em, nm, 'admin', now()); u = q1('SELECT * FROM users WHERE email=?', em)
            ok, link = send_setup(u)
            print('setup e-mail sent to ' + em if ok else 'no mail server configured; set-password link (48 h): ' + link)
        elif cmd == 'reapply':
            a, same, bad = reapply(); print('re-applied %d, already there %d, conflicts %d' % (a, same, len(bad)))
            for b in bad: print('  conflict:', *b)
        elif cmd == 'import-portal':
            # one-time move of the website messages and job states out of the portal's master database
            src = sqlite3.connect(sys.argv[2]); src.row_factory = sqlite3.Row; n = 0
            for r in src.execute('SELECT * FROM inquiries ORDER BY id'):
                if q1('SELECT id FROM inquiries WHERE email=? AND at=?', r['email'], r['at']): continue
                ex('INSERT INTO inquiries(kind,name,email,phone,company,role,message,lang,cv_fn,cv_orig,ip,at,status) VALUES(?,?,?,?,?,?,?,?,?,?,?,?,?)',
                   r['kind'], r['name'], r['email'], r['phone'], r['company'], r['role'], r['message'], r['lang'], r['cv_fn'], r['cv_orig'], r['ip'], r['at'], r['status'] or 'new'); n += 1
            js = src.execute("SELECT v FROM settings WHERE k='job_status'").fetchone()
            if js:
                for k, v in json.loads(js['v'] or '{}').items():
                    if v in dict(JOB_ST): ex('UPDATE jobs SET status=? WHERE slug=?', v, k)
            print('imported %d messages; job states %s' % (n, 'copied' if js else 'defaults'))
        else:
            print(__doc__)

if __name__ == '__main__':
    if len(sys.argv) > 1 and sys.argv[1] == 'run': app.run(port=int(os.environ.get('PORT', 8095)), debug=False)
    else: _cli()
