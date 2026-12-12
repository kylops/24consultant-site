"""Accounting: a double-entry general ledger with Canadian GST/HST + QST, wired to the rest of the portal.

Everything the business already records is turned into journal entries automatically (and kept in step when the source changes):
  batch cost lines      -> Dr Inventory (or Storage)     Cr Accounts payable
  supplier payments     -> Dr Accounts payable           Cr Bank / Due to shareholder / Due to employee   (+ fees, FX gain/loss)
  reimbursements        -> Dr Due to shareholder/staff   Cr Bank
  distributor / web sales (stock movements with a price)
                        -> Dr Accounts receivable        Cr Sales, GST payable, QST payable;   Dr COGS  Cr Inventory
  Amazon settlements    -> Dr Amazon clearing            Cr Sales; Dr fees, advertising, storage ...;   Dr COGS  Cr Inventory
Anything else (rent, software, taxes paid, owner money in or out) is entered by hand as a bill, an invoice, a receipt / payment or a manual journal.
Reports: trial balance, P&L, balance sheet, cash flow, general ledger, receivable / payable by party, and the GST/QST return figures.
"""
import csv, io, json, hashlib, uuid, sqlite3
from datetime import date, datetime, timedelta

SCHEMA = '''
CREATE TABLE IF NOT EXISTS ac_accounts(id INTEGER PRIMARY KEY, code TEXT UNIQUE, name TEXT, name_en TEXT, type TEXT, system INTEGER DEFAULT 0, active INTEGER DEFAULT 1);
CREATE TABLE IF NOT EXISTS ac_journal(id INTEGER PRIMARY KEY, date TEXT, memo TEXT, party TEXT, ref TEXT, source TEXT, sid TEXT, h TEXT, created_by INTEGER, created_at TEXT, UNIQUE(source, sid));
CREATE TABLE IF NOT EXISTS ac_lines(id INTEGER PRIMARY KEY, journal_id INTEGER, account_id INTEGER, debit REAL DEFAULT 0, credit REAL DEFAULT 0, memo TEXT);
CREATE INDEX IF NOT EXISTS ac_lines_j ON ac_lines(journal_id);
CREATE INDEX IF NOT EXISTS ac_lines_a ON ac_lines(account_id);
CREATE INDEX IF NOT EXISTS ac_journal_d ON ac_journal(date);
CREATE TABLE IF NOT EXISTS ac_tax_filings(id INTEGER PRIMARY KEY, period_from TEXT, period_to TEXT, gst_coll REAL, gst_itc REAL, qst_coll REAL, qst_itc REAL, net REAL,
  filed_on TEXT, paid_on TEXT, ref TEXT, notes TEXT, journal_id INTEGER, created_at TEXT);
'''

# code, 中文, English, type          type: asset liability equity revenue cogs expense
CHART = [
    ('1000', '银行存款', 'Bank', 'asset'), ('1010', '亚马逊待结算款', 'Amazon clearing', 'asset'), ('1100', '应收账款', 'Accounts receivable', 'asset'),
    ('1200', '库存（落地成本）', 'Inventory (landed cost)', 'asset'), ('1300', '应收 GST/HST（进项税 ITC）', 'GST/HST receivable (ITC)', 'asset'),
    ('1310', '应收 QST（进项税 ITR）', 'QST receivable (ITR)', 'asset'), ('1400', '预付款', 'Prepaid expenses', 'asset'),
    ('2000', '应付账款', 'Accounts payable', 'liability'), ('2100', '应缴 GST/HST（销项）', 'GST/HST payable', 'liability'), ('2110', '应缴 QST（销项）', 'QST payable', 'liability'),
    ('2200', '欠股东款', 'Due to shareholders', 'liability'), ('2210', '欠员工款', 'Due to employees', 'liability'), ('2300', '其他应付 / 预提', 'Accrued liabilities', 'liability'),
    ('3000', '股本 / 股东投入', 'Share capital', 'equity'), ('3100', '留存收益（期初）', 'Retained earnings (opening)', 'equity'), ('3200', '股东提款 / 分红', 'Shareholder draws / dividends', 'equity'),
    ('4000', '销售收入 · 亚马逊', 'Sales · Amazon', 'revenue'), ('4010', '销售收入 · 经销商 / 批发', 'Sales · distributors / wholesale', 'revenue'),
    ('4020', '销售收入 · 网站及其他', 'Sales · website / other', 'revenue'), ('4090', '折扣与退货', 'Discounts and returns', 'revenue'),
    ('5000', '销货成本', 'Cost of goods sold', 'cogs'),
    ('6000', '亚马逊佣金与 FBA 费用', 'Amazon referral and FBA fees', 'expense'), ('6010', '广告费', 'Advertising', 'expense'), ('6100', '仓储与物流费', 'Storage and logistics', 'expense'),
    ('6200', '出货运费', 'Outbound shipping', 'expense'), ('6300', '软件与订阅', 'Software and subscriptions', 'expense'), ('6400', '专业服务费（会计、法律、咨询）', 'Professional fees', 'expense'),
    ('6500', '银行与支付手续费', 'Bank and payment fees', 'expense'), ('6600', '汇兑损益 / 尾差', 'FX gain/loss and rounding', 'expense'),
    ('6700', '办公及其他费用', 'Office and other', 'expense'), ('6800', '利息', 'Interest', 'expense'),
]
SYSTEM = {c for c, *_ in CHART}
TYPES = [('asset', '资产'), ('liability', '负债'), ('equity', '权益'), ('revenue', '收入'), ('cogs', '销货成本'), ('expense', '费用')]
DEBIT_NORMAL = ('asset', 'cogs', 'expense')
AUTO = ('cost', 'pay', 'reimb', 'sale', 'cogs', 'amz', 'amzcogs')
SRC = {'cost': '批次费用', 'pay': '供应商付款', 'reimb': '报销', 'sale': '销售', 'cogs': '销货成本', 'amz': '亚马逊结算', 'amzcogs': '亚马逊销货成本',
       'bill': '支出单', 'invoice': '销售发票', 'settle': '收付款', 'journal': '手工分录', 'taxpay': '税款申报'}
# province -> (GST or HST rate, QST rate)
RATES = {'QC': (0.05, 0.09975), 'ON': (0.13, 0), 'NB': (0.15, 0), 'NL': (0.15, 0), 'NS': (0.15, 0), 'PE': (0.15, 0), 'BC': (0.05, 0), 'AB': (0.05, 0),
         'SK': (0.05, 0), 'MB': (0.05, 0), 'YT': (0.05, 0), 'NT': (0.05, 0), 'NU': (0.05, 0), 'EXP': (0, 0)}
PROV_NAME = {'QC': '魁北克 QC', 'ON': '安大略 ON (HST 13%)', 'NB': '新不伦瑞克 NB (HST 15%)', 'NL': '纽芬兰 NL (HST 15%)', 'NS': '新斯科舍 NS (HST 15%)', 'PE': '爱德华王子岛 PE (HST 15%)',
             'BC': '不列颠哥伦比亚 BC', 'AB': '阿尔伯塔 AB', 'SK': '萨斯喀彻温 SK', 'MB': '曼尼托巴 MB', 'YT': '育空 YT', 'NT': '西北地区 NT', 'NU': '努纳武特 NU', 'EXP': '出口 / 零税率'}
SETTLE = {  # kind -> (label, debit code, credit code, who)
    'cust': ('收到客户付款（冲应收账款）', '1000', '1100', '客户'), 'amz': ('收到亚马逊打款（冲待结算款）', '1000', '1010', '亚马逊'),
    'supp': ('支付供应商 / 账单（冲应付账款）', '2000', '1000', '供应商'), 'shr': ('归还股东垫款', '2200', '1000', '股东'), 'emp': ('归还员工垫款', '2210', '1000', '员工'),
    'cap': ('股东投入资金', '1000', '3000', '股东'), 'draw': ('股东提款 / 分红', '3200', '1000', '股东'),
}
CA = ('', 'ca', 'canada', 'canadá', '加拿大', 'can')


def register(A):
    app, q, q1, ex, num, inum, _ = A.app, A.q, A.q1, A.ex, A.num, A.inum, A._
    from flask import request, redirect, render_template, abort, flash, session, Response

    _inited = set()

    def ensure():
        cid = A.cur_cid()
        if cid in _inited: return
        A.db().executescript(SCHEMA)
        if not q1('SELECT 1 FROM ac_accounts LIMIT 1'):
            for c, zh, en, t in CHART:
                A.db().execute('INSERT OR IGNORE INTO ac_accounts(code,name,name_en,type,system) VALUES(?,?,?,?,1)', (c, zh, en, t))
        A.db().commit(); _inited.add(cid)

    def S(k, d=''):
        r = q1('SELECT v FROM settings WHERE k=?', 'ac_' + k)
        return r['v'] if r and r['v'] is not None else d

    def S_set(k, v): ex('INSERT OR REPLACE INTO settings(k,v) VALUES(?,?)', 'ac_' + k, str(v))

    def books_start(): return S('start') or date(date.today().year, 1, 1).isoformat()
    def lock(): return S('lock')
    def rate(cur, fx=None):
        if (cur or 'CAD') == 'CAD': return 1.0
        if fx: return fx
        try: return A.live_rate(cur)[0]
        except Exception: return None

    def acc_ids(): return {r['code']: r['id'] for r in q('SELECT id, code FROM ac_accounts')}
    def r2(x): return round(float(x or 0), 2)
    def fm(v):
        if v is None: return ''
        return '–' if abs(v) < 0.005 else ('-' if v < 0 else '') + '{:,.2f}'.format(abs(v))
    app.jinja_env.filters['fm'] = fm

    # ------------------------------------------------------------------ posting
    def build_lines(lines):
        """[(code, debit, credit)] -> merged, balanced list; None when it cannot be balanced"""
        out = []
        for code, dr, cr in lines:
            dr, cr = r2(dr), r2(cr)
            n = round(dr - cr, 2)
            if abs(n) < 0.005: continue
            out.append((code, n if n > 0 else 0.0, -n if n < 0 else 0.0))
        diff = round(sum(x[1] for x in out) - sum(x[2] for x in out), 2)
        if abs(diff) > 0.05: return None
        if abs(diff) >= 0.005: out.append(('6600', -diff if diff < 0 else 0.0, diff if diff > 0 else 0.0))     # sub-5-cent rounding
        return out

    def insert_journal(d, memo, party, ref, source, sid, L, ids, h='', uid=None):
        jid = A.db().execute('INSERT INTO ac_journal(date,memo,party,ref,source,sid,h,created_by,created_at) VALUES(?,?,?,?,?,?,?,?,?)',
                             (d, memo, party or '', ref or '', source, sid, h, uid, datetime.now().isoformat(timespec='seconds'))).lastrowid
        for code, dr, cr in L:
            A.db().execute('INSERT INTO ac_lines(journal_id,account_id,debit,credit) VALUES(?,?,?,?)', (jid, ids[code], dr, cr))
        return jid

    def sync():
        """turn the portal's records into journal entries; safe to run any number of times"""
        ids = acc_ids(); start = books_start(); lk = lock()
        ex_map = {(r['source'], r['sid']): (r['id'], r['h'], r['date']) for r in q('SELECT id,source,sid,h,date FROM ac_journal WHERE source IN (%s)' % ','.join('?' * len(AUTO)), *AUTO)}
        seen = set(); st = dict(new=0, upd=0, gone=0, locked=0, miss_fx=set(), undated=0, nocost=set(), unbalanced=0, at=datetime.now().isoformat(timespec='seconds'))

        def put(src, sid, d, memo, lines, party='', ref=''):
            sid = str(sid); key = (src, sid)
            d = (d or '')[:10]
            if not d: st['undated'] += 1; return
            if d < start: return
            L = build_lines(lines)
            if L is None: st['unbalanced'] += 1; return
            if not L: return
            seen.add(key)
            h = hashlib.md5(json.dumps([d, memo, party, ref, L], sort_keys=True).encode(), usedforsecurity=False).hexdigest()
            old = ex_map.get(key)
            if old:
                if old[1] == h: return
                if (lk and (old[2] <= lk or d <= lk)): st['locked'] += 1; return
                A.db().execute('DELETE FROM ac_lines WHERE journal_id=?', (old[0],)); A.db().execute('DELETE FROM ac_journal WHERE id=?', (old[0],))
                st['upd'] += 1
            else:
                if lk and d <= lk: st['locked'] += 1; seen.discard(key); return
                st['new'] += 1
            insert_journal(d, memo, party, ref, src, sid, L, ids, h)

        partners = {p['id']: p for p in q('SELECT * FROM partners')}
        # 1. batch costs
        orders = {o['id']: o for o in q('SELECT * FROM orders WHERE COALESCE(is_test,0)=0')}
        cost_cad = {}
        for c in q('SELECT * FROM costs'):
            o = orders.get(c['order_id'])
            if not o or c['amount'] is None: continue
            v = A.to_base(o, c['amount'], c['currency'])
            if v is None: st['miss_fx'].add(c['currency']); continue
            v = r2(v); cost_cad[c['id']] = v
            sup = partners.get(o['supplier_id'])
            put('cost', c['id'], c['date'], '%s · %s' % (o['code'], c['label'] or c['step_key']),
                [('6100' if c['step_key'] == 'warehouse' else '1200', v, 0), ('2000', 0, v)], c['vendor'] or (sup['name'] if sup else ''), o['code'])
        # 2. supplier payments and their reimbursements
        pays = {}
        try:
            for p in q('SELECT * FROM payments'):
                pays[p['id']] = p; r = rate(p['currency'], p['fx_rate'])
                if r is None: st['miss_fx'].add(p['currency']); continue
                cad = r2((p['amount'] or 0) * r); fee = r2((p['fee'] or 0) * r); ap = cost_cad.get(p['cost_id'], cad)
                src_code = {'shareholder': '2200', 'staff': '2210'}.get(p['scenario'], '1000')
                sup = partners.get(p['supplier_id'])
                put('pay', p['id'], p['pay_date'], '%s · %s' % (p['code'], p['recipient'] or (sup['name'] if sup else '')),
                    [('2000', ap, 0), ('6500', fee, 0), (src_code, 0, cad + fee), ('6600', max(cad - ap, 0), max(ap - cad, 0))],
                    sup['name'] if sup else (p['recipient'] or ''), p['code'])
            kinds = {a['id']: a['kind'] for a in q('SELECT id, kind FROM pay_accounts')}
            for m in q('SELECT * FROM reimbursements'):
                p = pays.get(m['payment_id']); r = rate(m['currency']); pr = rate(p['currency'], p['fx_rate']) if p else None
                if r is None: st['miss_fx'].add(m['currency']); continue
                cash = r2((m['amount'] or 0) * r)
                clear = r2((m['covers'] if m['covers'] is not None else m['amount'] or 0) * pr) if pr else cash
                liab = '2200' if kinds.get(m['person_acct']) == 'shareholder' else '2210'
                put('reimb', m['id'], m['reimb_date'], '报销 · %s' % (p['code'] if p else m['payment_id']),
                    [(liab, clear, 0), (('1000'), 0, cash), ('6600', max(cash - clear, 0), max(clear - cash, 0))], '', p['code'] if p else '')
        except sqlite3.OperationalError: pass                     # payments not set up for this company yet
        # 3. sales outside Amazon (stock movements that carry a price)
        prods = {p['id']: p for p in q('SELECT * FROM products')}
        prov0 = S('sale_prov', 'QC')
        for m in q("SELECT * FROM moves WHERE type='sale' AND COALESCE(lower(channel),'') NOT LIKE 'amazon%' AND COALESCE(is_test,0)=0"):
            p = prods.get(m['product_id']); qty = abs(m['qty'] or 0)
            if not p or not qty: continue
            pt = partners.get(m['partner_id']); name = pt['name'] if pt else ''
            uc = A.landed_cached(p)
            if uc is None: st['nocost'].add(p['sku'])
            else: put('cogs', m['id'], m['date'], 'COGS · %s × %d' % (p['sku'], qty), [('5000', qty * uc, 0), ('1200', 0, qty * uc)], name, m['ref'] or '')
            if m['price'] is None: continue
            rev = r2(qty * m['price'])
            export = bool(pt and (pt['country'] or '').strip().lower() not in CA)
            g_, s_ = RATES['EXP' if export else prov0]
            gst, qst = r2(rev * g_), r2(rev * s_)
            ch = (m['channel'] or '').lower()
            revc = '4010' if (pt and pt['type'] == 'distributor') or ch in ('distributor', 'wholesale') else '4020'
            put('sale', m['id'], m['date'], '销售 · %s × %d%s' % (p['sku'], qty, (' · ' + m['ref']) if m['ref'] else ''),
                [('1100', rev + gst + qst, 0), (revc, 0, rev), ('2100', 0, gst), ('2110', 0, qst)], name, m['ref'] or '')
        # 4. Amazon settlements
        seller_tax = S('amz_tax', 'amazon') == 'seller'
        gshare = RATES['QC'][0] / (RATES['QC'][0] + RATES['QC'][1])
        for r in q('SELECT * FROM amz_tx'):
            tax = r['tax'] or 0; total = r['total'] or 0
            clearing = total if seller_tax else total - tax
            comps = []
            if r['sales']: comps.append(('4000', r['sales']))
            if r['promo']: comps.append(('4090', r['promo']))
            if r['fees']: comps.append(('6000', r['fees']))
            if r['other']: comps.append(('6000', r['other']))
            if seller_tax and tax: comps += [('2100', tax * gshare), ('2110', tax * (1 - gshare))]
            if not r['sku'] and not r['product_id'] and not comps:
                t = ((r['descr'] or '') + ' ' + (r['type'] or '')).lower()
                comps.append(('6010' if any(k in t for k in ('advert', 'sponsor', '广告', 'publicit')) else '6100' if any(k in t for k in ('storage', 'stockage', 'inventory fee', '仓储')) else
                              '6300' if any(k in t for k in ('subscription', 'abonnement', '订阅')) else '6000', clearing))
            resid = clearing - sum(a for _c, a in comps)
            if abs(resid) > 0.004: comps.append(('6000', resid))
            lines = [('1010', clearing, 0)] + [(c, -a if a < 0 else 0, a if a > 0 else 0) for c, a in comps]
            chn = (r['channel'] if 'channel' in r.keys() else '') or 'Amazon'
            put('amz', r['id'], r['date'], '%s · %s %s' % (chn, r['type'] or '', r['sku'] or r['descr'] or ''), lines, chn, r['order_ref'] or '')
            if r['product_id'] and r['qty']:
                p = prods.get(r['product_id']); t = (r['type'] or '').lower()
                sign = 1 if ('order' in t or 'commande' in t) else -1 if ('refund' in t or 'rembours' in t) else 0
                if not p or not sign: continue
                uc = A.landed_cached(p)
                if uc is None: st['nocost'].add(p['sku']); continue
                v = sign * (r['qty'] or 0) * uc
                put('amzcogs', r['id'], r['date'], 'COGS · %s · %s × %s' % (chn, p['sku'], r['qty'] * sign), [('5000', v, 0), ('1200', 0, v)], chn, r['order_ref'] or '')
        # 5. entries whose source disappeared
        for key, (jid, _h, d) in ex_map.items():
            if key in seen or (lk and d <= lk): continue
            A.db().execute('DELETE FROM ac_lines WHERE journal_id=?', (jid,)); A.db().execute('DELETE FROM ac_journal WHERE id=?', (jid,)); st['gone'] += 1
        A.db().commit()
        st['miss_fx'] = sorted(x for x in st['miss_fx'] if x); st['nocost'] = sorted(st['nocost'])
        S_set('last_sync', st['at']); S_set('sync_info', json.dumps(st))
        return st

    def auto_sync(force=False):
        ensure()
        last = S('last_sync')
        if force or not last or (datetime.now() - datetime.fromisoformat(last)).total_seconds() > 300:
            try: return sync()
            except Exception as e:
                A.db().rollback(); app.logger.warning('accounting sync failed: %s', e)

    # ------------------------------------------------------------------ queries
    def accts(): return q('SELECT * FROM ac_accounts ORDER BY code')

    def sums(a=None, b=None, excl=()):
        sql = 'SELECT l.account_id, SUM(l.debit) d, SUM(l.credit) c FROM ac_lines l JOIN ac_journal j ON j.id=l.journal_id WHERE 1=1'; par = []
        if a: sql += ' AND j.date>=?'; par.append(a)
        if b: sql += ' AND j.date<=?'; par.append(b)
        if excl: sql += ' AND j.source NOT IN (%s)' % ','.join('?' * len(excl)); par += list(excl)
        return {r['account_id']: (r['d'] or 0, r['c'] or 0) for r in q(sql + ' GROUP BY l.account_id', *par)}

    def bal_of(acct, dc):
        d, c = dc.get(acct['id'], (0, 0))
        return (d - c) if acct['type'] in DEBIT_NORMAL else (c - d)

    def balance(code, a=None, b=None, excl=()):
        r = q1('SELECT * FROM ac_accounts WHERE code=?', code)
        return bal_of(r, sums(a, b, excl)) if r else 0.0

    def madd(d, n):
        y, m = d.year + (d.month - 1 + n) // 12, (d.month - 1 + n) % 12 + 1
        return date(y, m, 1)

    def period(key, start=None, end=None, default='month'):
        t = date.today(); m0 = t.replace(day=1); qs = date(t.year, (t.month - 1) // 3 * 3 + 1, 1)
        key = key or default
        if key == 'last_month': a, b = madd(m0, -1), m0 - timedelta(days=1)
        elif key == 'quarter': a, b = qs, madd(qs, 3) - timedelta(days=1)
        elif key == 'last_quarter': a, b = madd(qs, -3), qs - timedelta(days=1)
        elif key == 'ytd': a, b = date(t.year, 1, 1), t
        elif key == 'last_year': a, b = date(t.year - 1, 1, 1), date(t.year - 1, 12, 31)
        elif key == 'custom' and start and end:
            try: a, b = date.fromisoformat(start), date.fromisoformat(end)
            except ValueError: key, a, b = 'month', m0, t
        else: key, a, b = 'month', m0, t
        return key, a, b

    QUICK = [('month', '本月'), ('last_month', '上月'), ('quarter', '本季'), ('last_quarter', '上季'), ('ytd', '今年'), ('last_year', '去年')]

    # ------------------------------------------------------------------ generic report page
    def show(R, csv_name=None):
        cols, rows = R['cols'], R['rows']
        if request.args.get('csv'):
            buf = io.StringIO(); w = csv.writer(buf); w.writerow([c[1] for c in cols])
            for r in rows:
                if r.get('kind') == 'blank': continue
                w.writerow([(round(v, 2) if isinstance(v, float) else (v[0] if isinstance(v, tuple) else v)) for v in r['cells']])
            return Response('﻿' + buf.getvalue(), mimetype='text/csv', headers={'Content-Disposition': 'attachment; filename=%s.csv' % (csv_name or 'accounting')})
        qs = request.query_string.decode(); R['csvurl'] = request.path + '?' + (qs + '&' if qs else '') + 'csv=1'
        return render_template('ac_report.html', R=R, QUICK=QUICK, args=request.args)

    def aname(a):
        """an account's name in the page language: Chinese as entered, English from name_en, French from the shared translations"""
        lg = A.cur_lang(); n = a['name']; en = (a['name_en'] if 'name_en' in a.keys() else '') or ''
        if lg == 'zh': return n
        if lg == 'fr': return (A.TR.get(n) or {}).get('fr') or A.TR.get(en, {}).get('fr') or en or n
        return en or n
    app.jinja_env.globals['aname'] = aname
    def acct_label(a): return '%s %s' % (a['code'], aname(a))

    # ------------------------------------------------------------------ overview
    def ops_inventory():
        inv = A.inv_map(); v = 0.0
        for p in q('SELECT * FROM products WHERE COALESCE(is_test,0)=0'):
            st = sum(max(x, 0) for x in inv.get(p['id'], {}).values()); uc = A.landed_cached(p)
            if st and uc: v += st * uc
        return v

    def pl_numbers(a, b):
        s = sums(a, b); out = dict(rev=0.0, cogs=0.0, exp=0.0)
        for ac in accts():
            v = bal_of(ac, s)
            if ac['type'] == 'revenue': out['rev'] += v
            elif ac['type'] == 'cogs': out['cogs'] += v
            elif ac['type'] == 'expense': out['exp'] += v
        out['gp'] = out['rev'] - out['cogs']; out['net'] = out['gp'] - out['exp']
        return out

    @app.route('/accounting')
    def ac_home():
        ensure(); auto_sync()
        t = date.today(); ytd = pl_numbers(date(t.year, 1, 1).isoformat(), t.isoformat())
        m0 = t.replace(day=1); month = pl_numbers(m0.isoformat(), t.isoformat())
        trend = []
        for i in range(5, -1, -1):
            ma = madd(m0, -i); mb = madd(ma, 1) - timedelta(days=1); n = pl_numbers(ma.isoformat(), mb.isoformat())
            trend.append(dict(m=ma.strftime('%Y-%m'), rev=n['rev'], exp=n['cogs'] + n['exp'], net=n['net']))
        top = max([max(x['rev'], x['exp']) for x in trend] + [1])
        for x in trend: x['hr'] = max(x['rev'], 0) / top * 100; x['he'] = max(x['exp'], 0) / top * 100
        B = lambda c: balance(c)
        tax = dict(gst=B('2100') - B('1300'), qst=B('2110') - B('1310'))
        led_inv = B('1200'); ops_inv = ops_inventory()
        try: info = json.loads(S('sync_info', '{}'))
        except Exception: info = {}
        unb = q1('SELECT COUNT(*) n FROM (SELECT journal_id FROM ac_lines GROUP BY journal_id HAVING ABS(SUM(debit)-SUM(credit))>0.01) ub')['n']
        warns = []
        if info.get('miss_fx'): warns.append(_('缺汇率，这些币种的记录没有入账：') + '、'.join(info['miss_fx']))
        if info.get('undated'): warns.append(_('%d 条记录没有日期，没有入账。') % info['undated'])
        if info.get('nocost'): warns.append(_('这些 SKU 没有落地成本，销货成本没有入账：') + '、'.join(info['nocost'][:10]))
        if info.get('unbalanced'): warns.append(_('%d 条自动分录借贷不平，没有入账。') % info['unbalanced'])
        if info.get('locked'): warns.append(_('%d 条记录在已锁账期间，变化没有同步。') % info['locked'])
        if unb: warns.append(_('有 %d 张分录借贷不平，请检查。') % unb)
        if abs(led_inv - ops_inv) > 1: warns.append(_('总账库存 %s 和库存页按落地成本算的 %s 不一致（差 %s）：多半是库存里有还没记费用的货，或费用日期早于账本起始日。') % (fm(led_inv), fm(ops_inv), fm(led_inv - ops_inv)))
        if not S('gst_no') or not S('qst_no'): warns.append(_('还没填 GST/HST 和 QST 注册号，到“设置”里补上。'))
        recent = q('SELECT j.*, (SELECT SUM(debit) FROM ac_lines WHERE journal_id=j.id) amt FROM ac_journal j ORDER BY j.date DESC, j.id DESC LIMIT 8')
        return render_template('ac_home.html', ytd=ytd, month=month, trend=trend, tax=tax, led_inv=led_inv, ops_inv=ops_inv, warns=warns, info=info, recent=recent, SRC=SRC,
                               bank=B('1000'), amz=B('1010'), ar=B('1100'), ap=B('2000'), owners=B('2200') + B('2210'), lockd=lock(), start=books_start(), njr=q1('SELECT COUNT(*) n FROM ac_journal')['n'])

    @app.route('/accounting/sync', methods=['POST'])
    def ac_sync():
        ensure(); st = sync()
        flash(A._('已同步：新增 {n} 张分录，更新 {u} 张，移除 {g} 张。').format(n=st['new'], u=st['upd'], g=st['gone']))
        return redirect(request.form.get('next') or '/accounting')

    # ------------------------------------------------------------------ journal list / view / delete
    def origin(j):
        s, sid = j['source'], j['sid']
        try:
            if s == 'cost':
                c = q1('SELECT order_id FROM costs WHERE id=?', int(sid)); return '/orders/%d' % c['order_id'] if c else None
            if s == 'pay': return '/payments/%s' % sid
            if s == 'reimb':
                m = q1('SELECT payment_id FROM reimbursements WHERE id=?', int(sid)); return '/payments/%d' % m['payment_id'] if m else None
            if s in ('sale', 'cogs'): return '/inventory'
            if s in ('amz', 'amzcogs'): return '/profit'
        except Exception: return None
        return None

    @app.route('/accounting/journal')
    def ac_journal():
        ensure(); auto_sync(); a = request.args
        key, d1, d2 = period(a.get('p'), a.get('start'), a.get('end'), 'ytd')
        sql = 'SELECT j.*, (SELECT SUM(debit) FROM ac_lines WHERE journal_id=j.id) amt FROM ac_journal j WHERE j.date>=? AND j.date<=?'; par = [d1.isoformat(), d2.isoformat()]
        if a.get('src'): sql += ' AND j.source=?'; par.append(a['src'])
        if a.get('acct'): sql += ' AND j.id IN (SELECT journal_id FROM ac_lines WHERE account_id=?)'; par.append(inum(a['acct']))
        if a.get('q'): sql += ' AND (j.memo LIKE ? OR j.party LIKE ? OR j.ref LIKE ?)'; par += ['%' + a['q'] + '%'] * 3
        rows = q(sql + ' ORDER BY j.date DESC, j.id DESC LIMIT 600', *par)
        R = dict(title='日记账 Journal', sub=_('%s → %s · 最多显示 600 条') % (d1, d2), quick=True, key=key, a=d1, b=d2,
                 filters=[dict(name='src', label='来源', type='select', value=a.get('src', ''), opts=[('', '全部')] + list(SRC.items())),
                          dict(name='acct', label='科目', type='select', value=a.get('acct', ''), opts=[('', '全部')] + [(str(x['id']), acct_label(x)) for x in accts()]),
                          dict(name='q', label='搜索', type='text', value=a.get('q', ''))],
                 acts=[('+ 支出单', '/accounting/bill'), ('+ 销售发票', '/accounting/invoice'), ('+ 收付款', '/accounting/settle'), ('+ 手工分录', '/accounting/journal/new')],
                 cols=[('date', '日期', ''), ('src', '来源', ''), ('memo', '摘要', ''), ('party', '往来方', ''), ('amt', '金额', 'r')],
                 rows=[dict(cells=[j['date'], SRC.get(j['source'], j['source']), ('%s' % (j['memo'] or '—'), '/accounting/journal/%d' % j['id']), j['party'], float(j['amt'] or 0)]) for j in rows])
        return show(R, 'journal')

    @app.route('/accounting/journal/<int:jid>', methods=['GET', 'POST'])
    def ac_journal_view(jid):
        ensure(); j = q1('SELECT * FROM ac_journal WHERE id=?', jid) or abort(404)
        if request.method == 'POST':
            if j['source'] in AUTO: flash(A._('这是系统自动生成的分录，改源数据（批次费用、付款、销售等）它会自己更新。')); return redirect('/accounting/journal/%d' % jid)
            if lock() and j['date'] <= lock(): flash(A._('这笔在已锁账期间，不能删除。')); return redirect('/accounting/journal/%d' % jid)
            if j['source'] == 'taxpay': ex('UPDATE ac_tax_filings SET journal_id=NULL, paid_on=NULL WHERE journal_id=?', jid)
            ex('DELETE FROM ac_lines WHERE journal_id=?', jid); ex('DELETE FROM ac_journal WHERE id=?', jid)
            flash(A._('已删除。')); return redirect('/accounting/journal')
        lines = q('SELECT l.*, a.code, a.name, a.name_en FROM ac_lines l JOIN ac_accounts a ON a.id=l.account_id WHERE l.journal_id=? ORDER BY l.id', jid)
        return render_template('ac_journal_view.html', j=j, lines=lines, src=SRC.get(j['source'], j['source']), auto=j['source'] in AUTO, origin=origin(j), locked=bool(lock() and j['date'] <= lock()),
                               td=sum(x['debit'] for x in lines), tc=sum(x['credit'] for x in lines))

    def manual(src, d, memo, lines, party='', ref=''):
        """post one hand-made entry; returns the journal id or None (and flashes why)"""
        if not d: flash(A._('请填写日期。')); return None
        if lock() and d <= lock(): flash(A._('这个日期在已锁账期间（锁账到 {d}），不能再记。').format(d=lock())); return None
        L = build_lines(lines)
        if not L: flash(A._('借贷不平，或者金额为 0。')); return None
        jid = insert_journal(d, memo, party, ref, src, uuid.uuid4().hex[:12], L, acc_ids(), '', session.get('uid')); A.db().commit(); return jid

    @app.route('/accounting/journal/new', methods=['GET', 'POST'])
    def ac_journal_new():
        ensure()
        if request.method == 'POST':
            f = request.form; ids = {str(r['id']): r['code'] for r in accts()}; lines = []
            for ac_, dr, cr in zip(f.getlist('acct'), f.getlist('debit'), f.getlist('credit')):
                if ac_ in ids and (num(dr, 0) or num(cr, 0)): lines.append((ids[ac_], num(dr, 0) or 0, num(cr, 0) or 0))
            tot_d, tot_c = sum(x[1] for x in lines), sum(x[2] for x in lines)
            if len(lines) < 2 or abs(tot_d - tot_c) > 0.005: flash(A._('至少两行，并且借方合计必须等于贷方合计。'))
            else:
                jid = manual('journal', f.get('date'), f.get('memo', '').strip() or A._('手工分录'), lines, f.get('party', '').strip(), f.get('ref', '').strip())
                if jid: return redirect('/accounting/journal/%d' % jid)
        return render_template('ac_journal_new.html', accts=accts(), today=date.today().isoformat(), f=request.form)

    # ------------------------------------------------------------------ bill / invoice / settle
    def tax_amounts(f, prefix):
        sub = num(f.get('subtotal'), 0) or 0
        prov = f.get('prov') if f.get('prov') in RATES else S('sale_prov', 'QC')
        g_, s_ = RATES[prov]
        gst = num(f.get('gst')); qst = num(f.get('qst'))
        if f.get('inclusive'):                                     # the typed amount already includes tax
            sub = round(sub / (1 + g_ + s_), 2)
        if gst is None: gst = round(sub * g_, 2)
        if qst is None: qst = round(sub * s_, 2)
        return sub, gst, qst, prov

    def tx_form(mode, title):
        ensure()
        if request.method == 'POST':
            f = request.form; sub, gst, qst, prov = tax_amounts(f, mode); d = f.get('date'); party = f.get('party', '').strip(); ref = f.get('ref', '').strip()
            code = (q1('SELECT code FROM ac_accounts WHERE id=?', inum(f.get('acct'))) or {'code': None})['code']
            if not code or sub <= 0: flash(A._('请选择科目并填写金额。'))
            else:
                total = round(sub + gst + qst, 2)
                if mode == 'bill':
                    itc = bool(f.get('itc'))
                    pay = {'ap': '2000', 'bank': '1000', 'shr': '2200', 'emp': '2210'}.get(f.get('via'), '2000')
                    lines = [(code, sub + (0 if itc else gst + qst), 0), ('1300', gst if itc else 0, 0), ('1310', qst if itc else 0, 0), (pay, 0, total)]
                    jid = manual('bill', d, f.get('memo', '').strip() or party or A._('支出'), lines, party, ref)
                else:
                    to = {'ar': '1100', 'bank': '1000', 'amz': '1010'}.get(f.get('via'), '1100')
                    lines = [(to, total, 0), (code, 0, sub), ('2100', 0, gst), ('2110', 0, qst)]
                    jid = manual('invoice', d, f.get('memo', '').strip() or party or A._('销售'), lines, party, ref)
                if jid: flash(A._('已记账。')); return redirect('/accounting/journal/%d' % jid)
        types = ('expense', 'cogs', 'asset') if mode == 'bill' else ('revenue',)
        choices = [x for x in accts() if x['type'] in types and (mode == 'invoice' or x['code'] not in ('1000', '1010', '1100', '1300', '1310'))]
        sups = [p['name'] for p in q("SELECT name FROM partners WHERE type=? ORDER BY name", 'supplier' if mode == 'bill' else 'distributor')]
        return render_template('ac_tx.html', mode=mode, title=title, choices=choices, parties=sups, prov=S('sale_prov', 'QC'), PROV=PROV_NAME, RATES=RATES, today=date.today().isoformat(), f=request.form)

    @app.route('/accounting/bill', methods=['GET', 'POST'])
    def ac_bill(): return tx_form('bill', '记一笔支出 / 供应商账单')

    @app.route('/accounting/invoice', methods=['GET', 'POST'])
    def ac_invoice(): return tx_form('invoice', '开一张销售发票 / 记一笔收入')

    @app.route('/accounting/settle', methods=['GET', 'POST'])
    def ac_settle():
        ensure()
        if request.method == 'POST':
            f = request.form; k = SETTLE.get(f.get('kind')); amt = num(f.get('amount'), 0) or 0
            if not k or amt <= 0: flash(A._('请选择类型并填写金额。'))
            else:
                jid = manual('settle', f.get('date'), f.get('memo', '').strip() or k[0], [(k[1], amt, 0), (k[2], 0, amt)], f.get('party', '').strip(), f.get('ref', '').strip())
                if jid: flash(A._('已记账。')); return redirect('/accounting/journal/%d' % jid)
        return render_template('ac_tx.html', mode='settle', title='记一笔收付款 / 资金进出', SETTLE=SETTLE, today=date.today().isoformat(), f=request.form,
                               parties=[p['name'] for p in q('SELECT name FROM partners ORDER BY name')])

    # ------------------------------------------------------------------ reports
    @app.route('/accounting/ledger')
    def ac_ledger():
        ensure(); auto_sync(); a = request.args; key, d1, d2 = period(a.get('p'), a.get('start'), a.get('end'), 'ytd')
        ac = q1('SELECT * FROM ac_accounts WHERE id=?', inum(a.get('acct'))) if a.get('acct') else None
        rows = []; sub = '先选一个科目'
        if ac:
            dc = sums(None, (d1 - timedelta(days=1)).isoformat()); run = bal_of(ac, dc)
            rows.append(dict(kind='sub', cells=['', '', '期初余额', '', '', '', run]))
            for l in q('SELECT j.id, j.date, j.memo, j.party, j.source, l.debit, l.credit FROM ac_lines l JOIN ac_journal j ON j.id=l.journal_id '
                       'WHERE l.account_id=? AND j.date>=? AND j.date<=? ORDER BY j.date, j.id, l.id', ac['id'], d1.isoformat(), d2.isoformat()):
                run += (l['debit'] - l['credit']) if ac['type'] in DEBIT_NORMAL else (l['credit'] - l['debit'])
                rows.append(dict(cells=[l['date'], SRC.get(l['source'], l['source']), (l['memo'] or '—', '/accounting/journal/%d' % l['id']), l['party'], l['debit'] or None, l['credit'] or None, run]))
            rows.append(dict(kind='total', cells=['', '', '期末余额', '', None, None, run]))
            sub = '%s · %s → %s' % (acct_label(ac), d1, d2)
        R = dict(title='总账明细 General ledger', sub=sub, quick=True, key=key, a=d1, b=d2,
                 filters=[dict(name='acct', label='科目', type='select', value=a.get('acct', ''), opts=[('', '选择科目')] + [(str(x['id']), acct_label(x)) for x in accts()])],
                 cols=[('date', '日期', ''), ('src', '来源', ''), ('memo', '摘要', ''), ('party', '往来方', ''), ('d', '借方', 'r'), ('c', '贷方', 'r'), ('bal', '余额', 'r')], rows=rows)
        return show(R, 'ledger')

    @app.route('/accounting/trial')
    def ac_trial():
        ensure(); auto_sync(); asof = request.args.get('asof') or date.today().isoformat(); s = sums(None, asof); rows = []; td = tc = 0.0
        for ac in accts():
            d, c = s.get(ac['id'], (0, 0)); n = d - c
            if abs(n) < 0.005 and not d and not c: continue
            dd, cc = (n if n > 0 else 0.0), (-n if n < 0 else 0.0); td += dd; tc += cc
            rows.append(dict(cells=[(acct_label(ac), '/accounting/ledger?acct=%d' % ac['id']), dict(TYPES)[ac['type']], dd, cc]))
        rows.append(dict(kind='grand', cells=[_('合计'), '', td, tc]))
        R = dict(title='试算表 Trial balance', sub=_('截至 %s · 借方合计 %s / 贷方合计 %s %s') % (asof, fm(td), fm(tc), _('✓ 平衡') if abs(td - tc) < 0.01 else _('✗ 不平')), asof=asof,
                 cols=[('a', '科目', ''), ('t', '类别', ''), ('d', '借方', 'r'), ('c', '贷方', 'r')], rows=rows)
        return show(R, 'trial_balance')

    @app.route('/accounting/pl')
    def ac_pl():
        ensure(); auto_sync(); a = request.args; key, d1, d2 = period(a.get('p'), a.get('start'), a.get('end'), 'ytd')
        n = (d2 - d1).days + 1; pb = d1 - timedelta(days=1); pa = pb - timedelta(days=n - 1)
        cur, prv = sums(d1.isoformat(), d2.isoformat()), sums(pa.isoformat(), pb.isoformat()); rows = []
        def block(t, label):
            tot = [0.0, 0.0]; rows.append(dict(kind='head', cells=[label, None, None]))
            for ac in accts():
                if ac['type'] != t: continue
                x, y = bal_of(ac, cur), bal_of(ac, prv)
                if abs(x) < 0.005 and abs(y) < 0.005: continue
                rows.append(dict(cells=[(acct_label(ac), '/accounting/ledger?acct=%d&p=custom&start=%s&end=%s' % (ac['id'], d1, d2)), x, y])); tot[0] += x; tot[1] += y
            rows.append(dict(kind='total', cells=[_('合计') + ' ' + _(label), tot[0], tot[1]])); return tot
        rev = block('revenue', '收入 Revenue'); cg = block('cogs', '销货成本 COGS')
        gp = [rev[0] - cg[0], rev[1] - cg[1]]; rows.append(dict(kind='grand', cells=['毛利 Gross profit', gp[0], gp[1]]))
        ex_ = block('expense', '费用 Expenses'); net = [gp[0] - ex_[0], gp[1] - ex_[1]]
        rows.append(dict(kind='grand', cells=['净利润 Net income', net[0], net[1]]))
        rows.append(dict(kind='sub', cells=['毛利率 / 净利率', '%s / %s' % (('%.1f%%' % (gp[0] / rev[0] * 100)) if rev[0] else '—', ('%.1f%%' % (net[0] / rev[0] * 100)) if rev[0] else '—'), '']))
        R = dict(title='利润表 Income statement', sub=_('%s → %s，对比上一期 %s → %s · 权责发生制，CAD') % (d1, d2, pa, pb), quick=True, key=key, a=d1, b=d2,
                 cols=[('a', '科目', ''), ('c', '本期', 'r'), ('p', '上一期', 'r')], rows=rows)
        return show(R, 'income_statement')

    def bs_data(asof):
        s = sums(None, asof); out = {t: [] for t in ('asset', 'liability', 'equity')}; earn = 0.0
        for ac in accts():
            v = bal_of(ac, s)
            if ac['type'] in out:
                if abs(v) >= 0.005: out[ac['type']].append((ac, v))
            elif ac['type'] == 'revenue': earn += v
            else: earn -= v
        return out, earn

    @app.route('/accounting/bs')
    def ac_bs():
        ensure(); auto_sync(); asof = request.args.get('asof') or date.today().isoformat(); out, earn = bs_data(asof); rows = []
        def sect(t, label, extra=None):
            tot = 0.0; rows.append(dict(kind='head', cells=[label, None]))
            for ac, v in out[t]: rows.append(dict(cells=[(acct_label(ac), '/accounting/ledger?acct=%d' % ac['id']), v])); tot += v
            if extra: rows.append(dict(cells=[extra[0], extra[1]])); tot += extra[1]
            rows.append(dict(kind='total', cells=[_('合计') + ' ' + _(label), tot])); return tot
        A_ = sect('asset', '资产 Assets'); L_ = sect('liability', '负债 Liabilities'); E_ = sect('equity', '权益 Equity', ('累计利润（开账至今）Earnings to date', earn))
        rows.append(dict(kind='grand', cells=['负债 + 权益', L_ + E_]))
        R = dict(title='资产负债表 Balance sheet', sub=_('截至 %s · 资产 %s = 负债 + 权益 %s %s') % (asof, fm(A_), fm(L_ + E_), '✓' if abs(A_ - L_ - E_) < 0.01 else _('✗ 不平')), asof=asof,
                 cols=[('a', '科目', ''), ('v', '金额 CAD', 'r')], rows=rows)
        return show(R, 'balance_sheet')

    @app.route('/accounting/cash')
    def ac_cash():
        ensure(); auto_sync(); a = request.args; key, d1, d2 = period(a.get('p'), a.get('start'), a.get('end'), 'ytd')
        ac = q1("SELECT id FROM ac_accounts WHERE code='1000'")
        opening = balance('1000', None, (d1 - timedelta(days=1)).isoformat()); rows = [dict(kind='sub', cells=['期初现金', None, None, opening])]
        grp = {}
        for l in q('SELECT j.source, SUM(l.debit) d, SUM(l.credit) c FROM ac_lines l JOIN ac_journal j ON j.id=l.journal_id WHERE l.account_id=? AND j.date>=? AND j.date<=? GROUP BY j.source',
                   ac['id'], d1.isoformat(), d2.isoformat()): grp[l['source']] = (l['d'] or 0, l['c'] or 0)
        tin = tout = 0.0
        for s_, (d, c) in sorted(grp.items(), key=lambda kv: -(kv[1][0] + kv[1][1])):
            rows.append(dict(cells=[SRC.get(s_, s_), d, c, d - c])); tin += d; tout += c
        rows.append(dict(kind='total', cells=['本期净变化', tin, tout, tin - tout])); rows.append(dict(kind='grand', cells=['期末现金', None, None, opening + tin - tout]))
        R = dict(title='现金流 Cash flow（银行科目）', sub=_('%s → %s · 按来源汇总银行存款的流入和流出') % (d1, d2), quick=True, key=key, a=d1, b=d2,
                 cols=[('s', '来源', ''), ('i', '流入', 'r'), ('o', '流出', 'r'), ('n', '净额', 'r')], rows=rows)
        return show(R, 'cash_flow')

    @app.route('/accounting/parties')
    def ac_parties():
        ensure(); auto_sync(); code = request.args.get('kind', '1100'); asof = request.args.get('asof') or date.today().isoformat()
        ac = q1('SELECT * FROM ac_accounts WHERE code=?', code) or abort(404); rows = []; tot = 0.0
        for r in q('SELECT COALESCE(NULLIF(j.party,\'\'),\'（未填往来方）\') p, SUM(l.debit) d, SUM(l.credit) c, MIN(j.date) first FROM ac_lines l JOIN ac_journal j ON j.id=l.journal_id '
                   'WHERE l.account_id=? AND j.date<=? GROUP BY p ORDER BY p', ac['id'], asof):
            v = (r['d'] - r['c']) if ac['type'] in DEBIT_NORMAL else (r['c'] - r['d'])
            if abs(v) < 0.005: continue
            rows.append(dict(cells=[r['p'], r['first'], v])); tot += v
        rows.append(dict(kind='grand', cells=[_('合计'), '', tot]))
        R = dict(title=_('往来明细 · %s') % acct_label(ac), sub=_('截至 %s · 每个往来方的未结余额') % asof, asof=asof,
                 filters=[dict(name='kind', label='账户', type='select', value=code, opts=[('1100', '应收账款（客户欠我们）'), ('2000', '应付账款（欠供应商）'), ('2200', '欠股东款'), ('2210', '欠员工款'), ('1010', '亚马逊待结算款')])],
                 cols=[('p', '往来方', ''), ('f', '最早一笔', ''), ('v', '余额', 'r')], rows=rows)
        return show(R, 'parties')

    # ------------------------------------------------------------------ GST / QST
    def tax_calc(a, b):
        s = sums(a, b, ('taxpay',)); ids = acc_ids(); g = lambda code: s.get(ids[code], (0, 0))
        gc, gi = g('2100'), g('1300'); qc, qi = g('2110'), g('1310')
        rev = sum(bal_of(x, s) for x in accts() if x['type'] == 'revenue')
        amz = q1("SELECT COALESCE(SUM(l.credit-l.debit),0) v FROM ac_lines l JOIN ac_journal j ON j.id=l.journal_id JOIN ac_accounts x ON x.id=l.account_id WHERE x.type='revenue' AND j.source='amz' AND j.date>=? AND j.date<=?", a, b)['v']
        out = dict(rev=rev, amz=amz, own=rev - amz, gst_c=gc[1] - gc[0], gst_i=gi[0] - gi[1], qst_c=qc[1] - qc[0], qst_i=qi[0] - qi[1])
        out['gst_n'] = out['gst_c'] - out['gst_i']; out['qst_n'] = out['qst_c'] - out['qst_i']; out['net'] = out['gst_n'] + out['qst_n']
        return out

    @app.route('/accounting/tax')
    def ac_tax():
        ensure(); auto_sync(); a = request.args
        key, d1, d2 = period(a.get('p'), a.get('start'), a.get('end'), 'last_quarter'); T = tax_calc(d1.isoformat(), d2.isoformat())
        det = q("SELECT j.id, j.date, j.source, j.party, j.memo, "
                "SUM(CASE WHEN x.code='2100' THEN l.credit-l.debit ELSE 0 END) gc, SUM(CASE WHEN x.code='1300' THEN l.debit-l.credit ELSE 0 END) gi, "
                "SUM(CASE WHEN x.code='2110' THEN l.credit-l.debit ELSE 0 END) qc, SUM(CASE WHEN x.code='1310' THEN l.debit-l.credit ELSE 0 END) qi "
                "FROM ac_lines l JOIN ac_journal j ON j.id=l.journal_id JOIN ac_accounts x ON x.id=l.account_id "
                "WHERE x.code IN ('2100','1300','2110','1310') AND j.source<>'taxpay' AND j.date>=? AND j.date<=? GROUP BY j.id ORDER BY j.date, j.id", d1.isoformat(), d2.isoformat())
        fl = q('SELECT * FROM ac_tax_filings ORDER BY period_to DESC, id DESC')
        due = madd(d2.replace(day=1), 2) - timedelta(days=1)          # last day of the month after the period ends
        owing = dict(gst=balance('2100') - balance('1300'), qst=balance('2110') - balance('1310'))
        return render_template('ac_tax.html', T=T, det=det, fl=fl, key=key, a=d1, b=d2, QUICK=QUICK, SRC=SRC, due=due, owing=owing, gst_no=S('gst_no'), qst_no=S('qst_no'), freq=S('freq', 'quarterly'), today=date.today().isoformat())

    @app.route('/accounting/tax/file', methods=['POST'])
    def ac_tax_file():
        ensure(); f = request.form
        try: d1, d2 = date.fromisoformat(f.get('from')), date.fromisoformat(f.get('to'))
        except (TypeError, ValueError): flash(A._('日期不对。')); return redirect('/accounting/tax')
        if q1('SELECT 1 FROM ac_tax_filings WHERE period_from<=? AND period_to>=?', d2.isoformat(), d1.isoformat()):
            flash(A._('这个期间和已记录的申报重叠，先删除旧的申报再记。')); return redirect('/accounting/tax')
        T = tax_calc(d1.isoformat(), d2.isoformat()); paid = f.get('paid_on') or ''; filed = f.get('filed_on') or date.today().isoformat()
        fid = ex('INSERT INTO ac_tax_filings(period_from,period_to,gst_coll,gst_itc,qst_coll,qst_itc,net,filed_on,paid_on,ref,notes,created_at) VALUES(?,?,?,?,?,?,?,?,?,?,?,?)',
                 d1.isoformat(), d2.isoformat(), r2(T['gst_c']), r2(T['gst_i']), r2(T['qst_c']), r2(T['qst_i']), r2(T['net']), filed, paid or None, f.get('ref', '').strip(), f.get('notes', '').strip(),
                 datetime.now().isoformat(timespec='seconds')).lastrowid
        # settle: clear the collected / recoverable balances and move the net to the bank
        d = paid or filed
        lines = [('2100', r2(T['gst_c']), 0), ('1300', 0, r2(T['gst_i'])), ('2110', r2(T['qst_c']), 0), ('1310', 0, r2(T['qst_i'])), ('1000', 0, r2(T['net']))]
        jid = manual('taxpay', d, 'GST/QST %s → %s' % (d1, d2), lines, 'Revenu Québec / CRA', f.get('ref', '').strip())
        if jid: ex('UPDATE ac_tax_filings SET journal_id=? WHERE id=?', jid, fid)
        if f.get('lock'):
            if not lock() or d2.isoformat() > lock(): S_set('lock', d2.isoformat())
        flash(A._('已记录这期申报，并生成了结算分录。') if jid else A._('已记录申报，但结算分录没有生成（日期在锁账期间？）。')); return redirect('/accounting/tax')

    @app.route('/accounting/tax/<int:fid>/delete', methods=['POST'])
    def ac_tax_del(fid):
        ensure(); r = q1('SELECT * FROM ac_tax_filings WHERE id=?', fid) or abort(404)
        if r['journal_id']:
            j = q1('SELECT date FROM ac_journal WHERE id=?', r['journal_id'])
            if j and lock() and j['date'] <= lock(): flash(A._('这期申报在已锁账期间，先在“设置”里改锁账日期。')); return redirect('/accounting/tax')
            ex('DELETE FROM ac_lines WHERE journal_id=?', r['journal_id']); ex('DELETE FROM ac_journal WHERE id=?', r['journal_id'])
        ex('DELETE FROM ac_tax_filings WHERE id=?', fid); flash(A._('已删除申报记录和它的结算分录。')); return redirect('/accounting/tax')

    # ------------------------------------------------------------------ chart of accounts / settings
    @app.route('/accounting/accounts', methods=['GET', 'POST'])
    def ac_accounts():
        ensure()
        if request.method == 'POST':
            f = request.form; act = f.get('act')
            if act == 'add':
                code = f.get('code', '').strip(); name = f.get('name', '').strip(); t = f.get('type')
                if not code or not name or t not in dict(TYPES): flash(A._('请填写编号、名称和类别。'))
                elif q1('SELECT 1 FROM ac_accounts WHERE code=?', code): flash(A._('这个编号已经有了。'))
                else: ex('INSERT INTO ac_accounts(code,name,name_en,type,system) VALUES(?,?,?,?,0)', code, name, f.get('name_en', '').strip(), t); flash(A._('已添加科目。'))
            elif act == 'rename':
                ex('UPDATE ac_accounts SET name=?, name_en=? WHERE id=?', f.get('name', '').strip(), f.get('name_en', '').strip(), inum(f.get('id')))
            elif act == 'toggle':
                r = q1('SELECT * FROM ac_accounts WHERE id=?', inum(f.get('id')))
                if r and r['code'] in SYSTEM: flash(A._('系统科目不能停用。'))
                elif r: ex('UPDATE ac_accounts SET active=1-COALESCE(active,1) WHERE id=?', r['id'])
            elif act == 'delete':
                r = q1('SELECT * FROM ac_accounts WHERE id=?', inum(f.get('id')))
                if r and r['code'] not in SYSTEM and not q1('SELECT 1 FROM ac_lines WHERE account_id=?', r['id']): ex('DELETE FROM ac_accounts WHERE id=?', r['id'])
                else: flash(A._('系统科目或已有分录的科目不能删除。'))
            return redirect('/accounting/accounts')
        s = sums(); rows = [dict(a=a, bal=bal_of(a, s), n=q1('SELECT COUNT(*) n FROM ac_lines WHERE account_id=?', a['id'])['n']) for a in accts()]
        return render_template('ac_accounts.html', rows=rows, TYPES=TYPES, TN=dict(TYPES), SYSTEM=SYSTEM)

    @app.route('/accounting/settings', methods=['GET', 'POST'])
    def ac_settings():
        ensure()
        if request.method == 'POST':
            f = request.form
            for k in ('gst_no', 'qst_no'): S_set(k, f.get(k, '').strip())
            S_set('freq', f.get('freq') if f.get('freq') in ('monthly', 'quarterly', 'annual') else 'quarterly')
            S_set('sale_prov', f.get('sale_prov') if f.get('sale_prov') in RATES else 'QC')
            S_set('amz_tax', 'seller' if f.get('amz_tax') == 'seller' else 'amazon')
            S_set('fy_end', f.get('fy_end') if (f.get('fy_end') or '').isdigit() and 1 <= int(f.get('fy_end')) <= 12 else '12')
            for k in ('start', 'lock'):
                v = f.get(k, '').strip()
                try: date.fromisoformat(v) if v else None; S_set(k, v)
                except ValueError: flash(A._('日期格式不对：') + k)
            flash(A._('已保存。')); st = sync(); return redirect('/accounting/settings')
        return render_template('ac_settings.html', v=dict(gst_no=S('gst_no'), qst_no=S('qst_no'), freq=S('freq', 'quarterly'), sale_prov=S('sale_prov', 'QC'), amz_tax=S('amz_tax', 'amazon'), fy_end=S('fy_end', '12'), start=books_start(), lock=lock()), PROV=PROV_NAME)

    A.FIN_ENDPOINTS |= {'ac_home', 'ac_sync', 'ac_journal', 'ac_journal_view', 'ac_journal_new', 'ac_bill', 'ac_invoice', 'ac_settle', 'ac_ledger', 'ac_trial', 'ac_pl', 'ac_bs',
                        'ac_cash', 'ac_parties', 'ac_tax', 'ac_tax_file', 'ac_tax_del', 'ac_accounts', 'ac_settings'}
