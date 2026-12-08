"""Payments to suppliers and reimbursements: who actually paid, through which accounts, and who still has to be paid back.

A payment is the money that reached the supplier: that amount, and only that, is the purchase cost.
Legs are the transfers that got the money there (shareholder -> staff in China -> supplier); they are cash movements, never costs.
Reimbursements are what the company paid back to the person who fronted the money.
"""
import os, uuid
from datetime import date, datetime

SCEN = [('company', '公司直接付款'), ('shareholder', '股东个人代付'), ('staff', '国内员工代付')]
METHODS = [('alipay', '支付宝'), ('third', '第三方支付平台'), ('wechat', '微信支付'), ('wire', '银行电汇'), ('card', '信用卡'), ('cash', '现金'), ('other', '其他')]
KINDS = [('company', '公司账户'), ('shareholder', '股东'), ('staff', '国内员工'), ('supplier', '供应商收款账户'), ('other', '其他')]
CURS = ['CNY', 'CAD', 'USD']
ST_ = {'none': ('无需报销', 'muted'), 'todo': ('待报销', 'bad'), 'part': ('部分报销', 'warn'), 'paid': ('已报销', 'ok')}

SCHEMA = '''
CREATE TABLE IF NOT EXISTS pay_accounts(id INTEGER PRIMARY KEY, name TEXT, kind TEXT, channel TEXT, label TEXT, partner_id INTEGER, notes TEXT, active INTEGER DEFAULT 1, created_at TEXT);
CREATE TABLE IF NOT EXISTS payments(id INTEGER PRIMARY KEY, code TEXT, pay_date TEXT, supplier_id INTEGER, order_id INTEGER, cost_id INTEGER, invoice_no TEXT,
  amount REAL, currency TEXT, method TEXT, scenario TEXT, payer_acct INTEGER, recipient TEXT, reimb_to INTEGER, fx_rate REAL, fee REAL, reference TEXT, notes TEXT,
  created_by INTEGER, created_at TEXT, updated_at TEXT);
CREATE TABLE IF NOT EXISTS payment_legs(id INTEGER PRIMARY KEY, payment_id INTEGER, seq INTEGER, leg_date TEXT, from_acct INTEGER, to_acct INTEGER,
  amount REAL, currency TEXT, method TEXT, fx_rate REAL, fee REAL, reference TEXT, notes TEXT);
CREATE TABLE IF NOT EXISTS reimbursements(id INTEGER PRIMARY KEY, payment_id INTEGER, person_acct INTEGER, amount REAL, currency TEXT, covers REAL,
  reimb_date TEXT, reference TEXT, notes TEXT, created_at TEXT);
CREATE TABLE IF NOT EXISTS payment_files(id INTEGER PRIMARY KEY, payment_id INTEGER, fn TEXT, orig TEXT, uploaded_at TEXT);
'''


def register(A):
    app, q, q1, ex, num, inum, _ = A.app, A.q, A.q1, A.ex, A.num, A.inum, A._
    from flask import request, redirect, render_template, abort, flash, session, send_from_directory, Response
    from werkzeug.utils import secure_filename

    _inited = set()
    def ensure():
        cid = A.cur_cid()
        if cid in _inited: return
        A.db().executescript(SCHEMA); A.db().commit(); _inited.add(cid)

    def rate(cur, fx=None):
        """CAD per one unit: the rate saved on the record if any, else today's"""
        if (cur or 'CAD') == 'CAD': return 1.0
        if fx: return fx
        try: return A.live_rate(cur)[0]
        except Exception: return None

    def acct_map(): return {a['id']: a for a in q('SELECT * FROM pay_accounts')}
    def sup_map(): return {p['id']: p for p in q("SELECT * FROM partners")}

    def calc(p, accts=None):
        """everything the pages show about one payment"""
        accts = accts if accts is not None else acct_map()
        legs = q('SELECT * FROM payment_legs WHERE payment_id=? ORDER BY seq, id', p['id'])
        reims = q('SELECT * FROM reimbursements WHERE payment_id=? ORDER BY reimb_date, id', p['id'])
        files = q('SELECT * FROM payment_files WHERE payment_id=? ORDER BY id', p['id'])
        r = rate(p['currency'], p['fx_rate'])
        need = p['scenario'] in ('shareholder', 'staff')
        due = ((p['amount'] or 0) + (p['fee'] or 0)) if need else 0.0
        paid = sum((x['covers'] if x['covers'] is not None else x['amount']) or 0 for x in reims)
        left = round(due - paid, 2) if need else 0.0
        st = 'none' if not need else ('paid' if left <= 0.005 else ('part' if paid > 0 else 'todo'))
        # the money's path: every leg, then the last hop to the supplier
        nodes, hops = [], []
        def nm(aid): a = accts.get(aid); return (a['name'] + (' · ' + a['channel'] if a['channel'] else '')) if a else '—'
        for lg in legs:
            if not nodes: nodes.append(nm(lg['from_acct']))
            nodes.append(nm(lg['to_acct'])); hops.append('%s %s' % (A.money(lg['amount'] or 0), lg['currency'] or ''))
        payer = nm(p['payer_acct']) if p['payer_acct'] else None
        if not nodes: nodes.append(payer or A._('公司'))
        elif payer and nodes[-1] != payer: nodes.append(payer); hops.append('')
        sup = q1('SELECT name FROM partners WHERE id=?', p['supplier_id']) if p['supplier_id'] else None
        nodes.append((sup['name'] if sup else (p['recipient'] or A._('供应商'))) + (' · ' + p['recipient'] if sup and p['recipient'] else ''))
        hops.append('%s %s' % (A.money(p['amount'] or 0), p['currency'] or ''))
        o = q1('SELECT id, code FROM orders WHERE id=?', p['order_id']) if p['order_id'] else None
        c = q1('SELECT * FROM costs WHERE id=?', p['cost_id']) if p['cost_id'] else None
        return dict(p=p, legs=legs, reims=reims, files=files, cad=(p['amount'] or 0) * r if r else None, fee_cad=(p['fee'] or 0) * r if r else None,
                    due=due, paid=paid, left=left, st=st, nodes=nodes, hops=hops, order=o, cost=c, sup=sup,
                    reimb_to=accts.get(p['reimb_to']), payer=accts.get(p['payer_acct']))


    def next_code(d):
        pre = 'PAY-' + (d or date.today().isoformat())[2:7].replace('-', '')
        n = q1("SELECT COUNT(*) n FROM payments WHERE code LIKE ?", pre + '-%')['n']
        return '%s-%02d' % (pre, n + 1)

    def tr(lst): return [(k, A._(n)) for k, n in lst]
    def opts():
        SCEN, METHODS, KINDS = tr(globals()['SCEN']), tr(globals()['METHODS']), tr(globals()['KINDS'])
        ST = {k: (A._(v[0]), v[1]) for k, v in globals()['ST_'].items()}
        return dict(accts=q('SELECT * FROM pay_accounts WHERE active=1 ORDER BY kind, name'), sups=q("SELECT id, name FROM partners WHERE type='supplier' ORDER BY name"),
                    orders=q('SELECT id, code, supplier_id FROM orders ORDER BY order_date DESC, id DESC'), SCEN=SCEN, METHODS=METHODS, KINDS=KINDS, CURS=CURS, ST=ST, SCN=dict(SCEN), MTH=dict(METHODS), KND=dict(KINDS))

    # ---------- list ----------
    @app.route('/payments')
    def payments():
        ensure(); a = request.args; accts = acct_map()
        rows = [calc(p, accts) for p in q('SELECT * FROM payments ORDER BY pay_date DESC, id DESC')]
        if a.get('sup'): rows = [r for r in rows if str(r['p']['supplier_id']) == a['sup']]
        if a.get('scen'): rows = [r for r in rows if r['p']['scenario'] == a['scen']]
        if a.get('st'): rows = [r for r in rows if r['st'] == a['st']]
        if a.get('from'): rows = [r for r in rows if (r['p']['pay_date'] or '') >= a['from']]
        if a.get('to'): rows = [r for r in rows if (r['p']['pay_date'] or '') <= a['to']]
        owe = {}
        for r in rows:
            if r['left'] > 0.005:
                k = (r['reimb_to']['name'] if r['reimb_to'] else A._('（未指定）'), r['p']['currency'])
                owe[k] = owe.get(k, 0) + r['left']
        tot = dict(n=len(rows), cad=sum(r['cad'] or 0 for r in rows), fee=sum(r['fee_cad'] or 0 for r in rows), noev=sum(1 for r in rows if not r['files']),
                   owe_cad=sum(r['left'] * (rate(r['p']['currency'], r['p']['fx_rate']) or 0) for r in rows if r['left'] > 0))
        return render_template('payments.html', rows=rows, owe=sorted(owe.items()), tot=tot, a=a, **opts())

    @app.route('/payments.csv')
    def payments_csv():
        ensure(); import csv, io; accts = acct_map(); out = io.StringIO(); w = csv.writer(out)
        w.writerow(['Payment ID', 'Date', 'Supplier', 'Purchase order', 'Invoice', 'Amount', 'Currency', 'FX to CAD', 'CAD', 'Fee', 'Method', 'Scenario',
                    'Actual payer', 'Recipient', 'Path', 'Reference', 'Reimburse to', 'Reimbursable', 'Reimbursed', 'Outstanding', 'Status', 'Evidence files', 'Notes'])
        for p in q('SELECT * FROM payments ORDER BY pay_date, id'):
            r = calc(p, accts)
            w.writerow([p['code'], p['pay_date'], r['sup']['name'] if r['sup'] else '', r['order']['code'] if r['order'] else '', p['invoice_no'] or '', p['amount'], p['currency'],
                        rate(p['currency'], p['fx_rate']) or '', round(r['cad'] or 0, 2), p['fee'] or '', dict(METHODS).get(p['method'], p['method']), dict(SCEN).get(p['scenario'], ''),
                        r['payer']['name'] if r['payer'] else '', p['recipient'] or '', ' -> '.join(r['nodes']), p['reference'] or '', r['reimb_to']['name'] if r['reimb_to'] else '',
                        round(r['due'], 2), round(r['paid'], 2), round(r['left'], 2), ST_[r['st']][0], len(r['files']), p['notes'] or ''])
        return Response('﻿' + out.getvalue(), mimetype='text/csv', headers={'Content-Disposition': 'attachment; filename=payments.csv'})

    # ---------- one payment ----------
    def save_payment(pid=None):
        f = request.form
        amt = num(f.get('amount'))
        if amt is None or amt <= 0: flash(A._('请填写付款金额。')); return None
        scen = f.get('scenario') if f.get('scenario') in dict(SCEN) else 'company'
        cur = f.get('currency') if f.get('currency') in CURS else 'CNY'
        d = f.get('pay_date') or date.today().isoformat()
        oid = inum(f.get('order_id')); sup = inum(f.get('supplier_id'))
        if oid and not sup:
            o = q1('SELECT supplier_id FROM orders WHERE id=?', oid); sup = o['supplier_id'] if o else None
        vals = dict(pay_date=d, supplier_id=sup, order_id=oid, invoice_no=f.get('invoice_no', '').strip(), amount=amt, currency=cur,
                    method=f.get('method') or 'alipay', scenario=scen, payer_acct=inum(f.get('payer_acct')), recipient=f.get('recipient', '').strip(),
                    reimb_to=inum(f.get('reimb_to')) if scen != 'company' else None, fx_rate=num(f.get('fx_rate')), fee=num(f.get('fee')),
                    reference=f.get('reference', '').strip(), notes=f.get('notes', '').strip(), updated_at=datetime.now().isoformat(timespec='seconds'))
        if vals['fx_rate'] is None and cur != 'CAD': vals['fx_rate'] = rate(cur)          # keep the rate of the day, so later FX moves don't rewrite history
        if pid:
            ex('UPDATE payments SET ' + ','.join(k + '=?' for k in vals) + ' WHERE id=?', *vals.values(), pid)
        else:
            vals.update(code=next_code(d), created_by=session.get('uid'), created_at=vals['updated_at'])
            pid = ex('INSERT INTO payments(' + ','.join(vals) + ') VALUES(' + ','.join('?' * len(vals)) + ')', *vals.values()).lastrowid
        # purchase cost: link to an existing cost line of the batch, or add one; never both, so nothing is counted twice
        link = f.get('cost_link', '')
        p = q1('SELECT * FROM payments WHERE id=?', pid)
        if link == 'new' and oid and not p['cost_id']:
            # the same goods payment may already be on the batch as a cost line: link it instead of adding it a second time
            used = {r['cost_id'] for r in q('SELECT cost_id FROM payments WHERE cost_id IS NOT NULL AND id<>?', pid)}
            same = [c for c in q('SELECT * FROM costs WHERE order_id=? AND currency=?', oid, cur) if abs((c['amount'] or 0) - amt) < 0.005 and c['id'] not in used]
            if same:
                ex('UPDATE payments SET cost_id=? WHERE id=?', same[0]['id'], pid)
                flash(A._('批次里已经有一条同样金额的费用，已直接关联，没有重复计入：') + (same[0]['label'] or ''))
                link = ''
        if link == 'new' and oid and not q1('SELECT cost_id FROM payments WHERE id=?', pid)['cost_id']:
            o = A.get_order(oid); keys = [k for k, _n, _h in A.tpl(o['template'])['steps']]
            sk = 'order' if 'order' in keys else keys[0]
            sn = q1('SELECT name FROM partners WHERE id=?', sup) if sup else None
            cid = ex('INSERT INTO costs(order_id,step_key,label,vendor,amount,currency,date) VALUES(?,?,?,?,?,?,?)', oid, sk,
                     A._('货款') + ' · ' + p['code'], sn['name'] if sn else '', amt, cur, d).lastrowid
            ex('UPDATE payments SET cost_id=? WHERE id=?', cid, pid)
        elif link.isdigit():
            ex('UPDATE payments SET cost_id=? WHERE id=?', int(link), pid)
        elif link == 'none':
            ex('UPDATE payments SET cost_id=NULL WHERE id=?', pid)
        elif p['cost_id'] and link in ('keep', 'new'):
            c = q1('SELECT * FROM costs WHERE id=?', p['cost_id'])
            if c and c['label'].endswith(p['code']): ex('UPDATE costs SET amount=?, currency=?, date=? WHERE id=?', amt, cur, d, c['id'])
        save_files(pid)
        return pid

    def save_files(pid):
        for file in request.files.getlist('evidence'):
            if not file or not file.filename: continue
            ext = file.filename.rsplit('.', 1)[-1].lower() if '.' in file.filename else ''
            if ext not in A.ALLOWED: flash(A._('不支持的文件类型。')); continue
            fn = uuid.uuid4().hex + '.' + ext; file.save(os.path.join(A.UPLOADS, fn))
            ex('INSERT INTO payment_files(payment_id,fn,orig,uploaded_at) VALUES(?,?,?,?)', pid, fn, secure_filename(file.filename) or ('evidence.' + ext), datetime.now().isoformat(timespec='seconds'))

    @app.route('/payments/new', methods=['GET', 'POST'])
    def payment_new():
        ensure()
        if request.method == 'POST':
            pid = save_payment()
            if pid: return redirect('/payments/%d' % pid)
        a = request.args; o = q1('SELECT * FROM orders WHERE id=?', inum(a.get('order'))) if a.get('order') else None
        pre = dict(order_id=o['id'] if o else None, supplier_id=(o['supplier_id'] if o else inum(a.get('sup'))), pay_date=date.today().isoformat(), currency='CNY', scenario='company', method='alipay')
        costs = q('SELECT * FROM costs WHERE order_id=? ORDER BY date', o['id']) if o else []
        return render_template('payment.html', r=None, pre=pre, costs=costs, **opts())

    @app.route('/payments/<int:pid>', methods=['GET', 'POST'])
    def payment_view(pid):
        ensure(); p = q1('SELECT * FROM payments WHERE id=?', pid) or abort(404)
        if request.method == 'POST':
            act = request.form.get('act', 'save')
            if act == 'save': save_payment(pid)
            elif act == 'delete':
                for fl in q('SELECT fn FROM payment_files WHERE payment_id=?', pid):
                    try: os.remove(os.path.join(A.UPLOADS, fl['fn']))
                    except OSError: pass
                if p['cost_id']:
                    c = q1('SELECT * FROM costs WHERE id=?', p['cost_id'])
                    if c and (c['label'] or '').endswith(p['code']): ex('DELETE FROM costs WHERE id=?', c['id'])   # only the cost line this payment created
                for t in ('payment_legs', 'reimbursements', 'payment_files'): ex('DELETE FROM %s WHERE payment_id=?' % t, pid)
                ex('DELETE FROM payments WHERE id=?', pid); flash(A._('已删除。')); return redirect('/payments')
            elif act == 'leg':
                f = request.form; amt = num(f.get('amount'))
                if amt and inum(f.get('from_acct')) and inum(f.get('to_acct')):
                    n = q1('SELECT COALESCE(MAX(seq),0) m FROM payment_legs WHERE payment_id=?', pid)['m']
                    ex('INSERT INTO payment_legs(payment_id,seq,leg_date,from_acct,to_acct,amount,currency,method,fx_rate,fee,reference,notes) VALUES(?,?,?,?,?,?,?,?,?,?,?,?)',
                       pid, n + 1, f.get('leg_date') or p['pay_date'], inum(f.get('from_acct')), inum(f.get('to_acct')), amt, f.get('currency') or p['currency'],
                       f.get('method') or 'alipay', num(f.get('fx_rate')), num(f.get('fee')), f.get('reference', '').strip(), f.get('notes', '').strip())
                else: flash(A._('转账要填转出、转入和金额。'))
                return redirect('/payments/%d#legs' % pid)
            elif act == 'leg_del':
                ex('DELETE FROM payment_legs WHERE id=? AND payment_id=?', inum(request.form.get('id')), pid); return redirect('/payments/%d#legs' % pid)
            elif act == 'reimb':
                f = request.form; amt = num(f.get('amount'))
                if amt:
                    cur = f.get('currency') or p['currency']; cov = num(f.get('covers'))
                    if cov is None:
                        if cur == p['currency']: cov = amt
                        else:
                            r1, r2 = rate(cur), rate(p['currency'], p['fx_rate'])
                            if not (r1 and r2):
                                flash(A._('币种不同，又拿不到汇率：请在"抵多少"里填这笔报销抵了多少原币。')); return redirect('/payments/%d#reimb' % pid)
                            cov = round(amt * r1 / r2, 2)
                    ex('INSERT INTO reimbursements(payment_id,person_acct,amount,currency,covers,reimb_date,reference,notes,created_at) VALUES(?,?,?,?,?,?,?,?,?)',
                       pid, inum(f.get('person_acct')) or p['reimb_to'], amt, cur, cov, f.get('reimb_date') or date.today().isoformat(),
                       f.get('reference', '').strip(), f.get('notes', '').strip(), datetime.now().isoformat(timespec='seconds'))
                return redirect('/payments/%d#reimb' % pid)
            elif act == 'reimb_del':
                ex('DELETE FROM reimbursements WHERE id=? AND payment_id=?', inum(request.form.get('id')), pid); return redirect('/payments/%d#reimb' % pid)
            elif act == 'files':
                save_files(pid); return redirect('/payments/%d#files' % pid)
            elif act == 'file_del':
                fl = q1('SELECT * FROM payment_files WHERE id=? AND payment_id=?', inum(request.form.get('id')), pid)
                if fl:
                    try: os.remove(os.path.join(A.UPLOADS, fl['fn']))
                    except OSError: pass
                    ex('DELETE FROM payment_files WHERE id=?', fl['id'])
                return redirect('/payments/%d#files' % pid)
            return redirect('/payments/%d' % pid)
        r = calc(p)
        costs = q('SELECT * FROM costs WHERE order_id=? ORDER BY date', p['order_id']) if p['order_id'] else []
        return render_template('payment.html', r=r, pre=p, costs=costs, today=date.today().isoformat(), **opts())

    @app.route('/payments/file/<int:fid>')
    def payment_file(fid):
        ensure(); fl = q1('SELECT * FROM payment_files WHERE id=?', fid) or abort(404)
        return send_from_directory(A.UPLOADS, fl['fn'], download_name=fl['orig'], as_attachment=False)

    # ---------- people and accounts ----------
    @app.route('/payments/accounts', methods=['GET', 'POST'])
    def pay_accounts():
        ensure()
        if request.method == 'POST':
            f = request.form; act = f.get('act')
            if act == 'add' and f.get('name', '').strip():
                ex('INSERT INTO pay_accounts(name,kind,channel,label,partner_id,notes,created_at) VALUES(?,?,?,?,?,?,?)', f['name'].strip(),
                   f.get('kind') if f.get('kind') in dict(KINDS) else 'other', f.get('channel', '').strip(), f.get('label', '').strip(), inum(f.get('partner_id')),
                   f.get('notes', '').strip(), datetime.now().isoformat(timespec='seconds'))
            elif act == 'toggle':
                ex('UPDATE pay_accounts SET active=1-COALESCE(active,1) WHERE id=?', inum(f.get('id')))
            nx = f.get('next', '')
            return redirect(nx if nx.startswith('/payments') else '/payments/accounts')
        rows = q('SELECT * FROM pay_accounts ORDER BY active DESC, kind, name')
        use = {r['a']: r['n'] for r in q('SELECT a, COUNT(*) n FROM (SELECT payer_acct a FROM payments UNION ALL SELECT from_acct FROM payment_legs UNION ALL SELECT to_acct FROM payment_legs UNION ALL SELECT reimb_to FROM payments) u GROUP BY a')}
        return render_template('pay_accounts.html', rows=rows, use=use, **opts())

    # ---------- used on the batch and supplier pages ----------
    def payments_for(order_id=None, supplier_id=None):
        try: ensure()
        except Exception: return []
        if order_id: ps = q('SELECT * FROM payments WHERE order_id=? ORDER BY pay_date', order_id)
        else: ps = q('SELECT * FROM payments WHERE supplier_id=? ORDER BY pay_date DESC', supplier_id)
        accts = acct_map(); return [calc(p, accts) for p in ps]
    app.jinja_env.globals['payments_for'] = payments_for
    class _St(dict):
        def __getitem__(self, k): v = ST_[k]; return (A._(v[0]), v[1])
    app.jinja_env.globals['PAY_ST'] = _St(ST_)
    class _Sc(dict):
        def get(self, k, d=None): return A._(dict(SCEN)[k]) if k in dict(SCEN) else d
    app.jinja_env.globals['SCN_ALL'] = _Sc()

    eps = {'payments', 'payments_csv', 'payment_new', 'payment_view', 'payment_file', 'pay_accounts'}
    A.COST_ENDPOINTS |= eps
    A.RO_PAGES |= {'payments', 'payment_view', 'pay_accounts'}
