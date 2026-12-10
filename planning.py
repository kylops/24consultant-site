"""Stock planning (备货计划): pick a sales event and how many you want to sell, and work backwards to the last day you can order
from the factory on each shipping lane (slow boat, fast boat, air), using the same lane model as the batch timelines
and this company's own past batches. Also: how much is already in stock or on the way, the gap, and the freight per lane."""
import json, math, os
from datetime import date, datetime, timedelta
import eta as E

CAT = [('amazon', '亚马逊大促'), ('retail', '零售商大促'), ('holiday', '节日'), ('season', '季节')]

def _nth(y, m, wd, n): return E._nth_wd(y, m, wd, n)

def events_for(y):
    """(key, name, category, start, end, note). Fixed dates are computed; retailer and Prime dates are typical windows, marked as estimates."""
    bf = _nth(y, 11, 4, 4)                          # Black Friday: the 4th Friday of November
    ev = [
        ('primeday', '亚马逊 Prime Day', 'amazon', _nth(y, 7, 1, 2), _nth(y, 7, 1, 2) + timedelta(days=3), '估计：通常 7 月中旬，亚马逊约提前 1 个月公布'),
        ('pbdd', '亚马逊 Prime Big Deal Days（秋季 Prime）', 'amazon', _nth(y, 10, 1, 2) - timedelta(days=1), _nth(y, 10, 1, 2) + timedelta(days=1), '估计：通常 10 月上旬'),
        ('bfweek', '亚马逊黑五周', 'amazon', bf - timedelta(days=8), bf + timedelta(days=3), '黑五前一周开始'),
        ('bf', '黑色星期五', 'amazon', bf, bf, ''),
        ('cm', '网络星期一 Cyber Monday', 'amazon', bf + timedelta(days=3), bf + timedelta(days=3), ''),
        ('boxing', 'Boxing Day / Boxing Week', 'retail', date(y, 12, 26), date(y, 12, 31), '加拿大年末大促'),
        ('ct_spring', 'Canadian Tire 春季促销', 'retail', date(y, 4, 15), date(y, 5, 20), '估计：春季园艺和户外季'),
        ('ct_winter', 'Canadian Tire 冬季用品季', 'retail', date(y, 10, 15), date(y, 12, 15), '估计：除雪、融雪类旺季'),
        ('hd_spring', 'Home Depot 春季黑五（Spring Black Friday）', 'retail', date(y, 4, 10), date(y, 4, 30), '估计：通常 4 月'),
        ('bb_bf', 'Best Buy 黑五', 'retail', bf - timedelta(days=7), bf + timedelta(days=3), '估计'),
        ('bts', '返校季 Back to School', 'retail', date(y, 7, 25), date(y, 9, 5), ''),
        ('xmas', '圣诞节（送礼最后下单期）', 'holiday', date(y, 12, 1), date(y, 12, 20), '买家大多在 12 月 20 日前下单'),
        ('valentine', '情人节', 'holiday', date(y, 2, 1), date(y, 2, 14), ''),
        ('mother', '母亲节', 'holiday', _nth(y, 5, 6, 2) - timedelta(days=14), _nth(y, 5, 6, 2), ''),
        ('father', '父亲节', 'holiday', _nth(y, 6, 6, 3) - timedelta(days=14), _nth(y, 6, 6, 3), ''),
        ('halloween', '万圣节', 'holiday', date(y, 10, 1), date(y, 10, 31), ''),
        ('canada', '加拿大国庆 Canada Day', 'holiday', date(y, 6, 20), date(y, 7, 1), ''),
        ('thanks', '加拿大感恩节', 'holiday', _nth(y, 10, 0, 2) - timedelta(days=7), _nth(y, 10, 0, 2), ''),
        ('winter', '冬季旺季（融雪、取暖类）', 'season', date(y, 11, 1), date(y + 1, 2, 28), '第一场雪前要到货'),
        ('spring', '春季旺季（园艺、户外）', 'season', date(y, 4, 1), date(y, 6, 15), ''),
        ('summer', '夏季旺季（户外、降温）', 'season', date(y, 6, 1), date(y, 8, 31), ''),
    ]
    return [dict(key='%s-%d' % (k, y), name=n, cat=c, start=s, end=e, note=nt) for k, n, c, s, e, nt in ev]

def upcoming(custom=(), months=11):
    t = date.today(); out = []
    for y in (t.year, t.year + 1):
        out += [e for e in events_for(y) if e['end'] >= t and e['start'] <= t + timedelta(days=months * 31)]
    for c in custom:
        try: s, e = date.fromisoformat(c['start']), date.fromisoformat(c.get('end') or c['start'])
        except (KeyError, ValueError): continue
        if e >= t: out.append(dict(key='c-' + c['id'], name=c['name'], cat=c.get('cat') or 'retail', start=s, end=e, note=c.get('note', ''), custom=True))
    return sorted(out, key=lambda e: e['start'])

# ---- lanes ----
DEFAULTS = dict(
    rates=dict(slow=250.0, fast=420.0, air=9.0),       # CAD per CBM for the boats, CAD per chargeable kg for air
    fba_days=10, buffer=7, ready_before=7,             # FBA check-in; safety; stock must be sellable this many days before the event starts
)
LANES = [('slow', '慢船（标准海运）', 'standard'), ('fast', '快船（海运快船 + 铁路）', 'express'), ('air', '空运', None)]
AIR = dict(loading=(2, 4), ocean=(5, 9), customs=(2, 4), inland=(2, 4), warehouse=(1, 2))
STEP_N = dict(order='下单确认', production='工厂生产', loading='订舱装柜 / 送货', ocean='海运 / 空运', customs='清关', inland='内陆运输', warehouse='入仓上架', fba='亚马逊入库')

def simulate(lane, start, prod_days=None, fba_days=0, learn=None, p80=True):
    """forward: order on `start`; -> list of (step, start, end)"""
    eta_lane = dict((k, v) for k, _n, v in LANES)[lane]
    base_lane = eta_lane or 'express'
    steps = E.LANES[base_lane]['steps']; ev = E.HIST_EVENTS; learn = learn or {}
    cur = start; out = []
    for k in ('order', 'production', 'loading', 'ocean', 'customs', 'inland', 'warehouse'):
        base = steps[k]
        if k == 'production' and prod_days: base = (prod_days, round(prod_days * 1.25))
        if lane == 'air' and k in AIR:
            d = AIR[k][1 if p80 else 0]
            d += E.calendar_days(base_lane, k, cur, cur + timedelta(days=d))[0] if k in ('customs', 'warehouse') else 0
        else:
            d, _r = E.duration(base_lane, k, cur, base, ev, learn.get(k, 1.0), 1 if p80 else 0)
        end = cur + timedelta(days=int(round(d)))
        out.append((k, cur, end)); cur = end
    if fba_days:
        out.append(('fba', cur, cur + timedelta(days=fba_days)))
    return out

def latest_order(lane, need_by, prod_days=None, fba_days=0, learn=None):
    """latest order date whose P80 arrival is on or before need_by; None if even today is too late"""
    t = date.today()
    lo, hi = t - timedelta(days=1), need_by
    if simulate(lane, t, prod_days, fba_days, learn)[-1][2] > need_by: return None, simulate(lane, t, prod_days, fba_days, learn)
    while (hi - lo).days > 1:                          # arrival grows with the order date: bisect
        mid = lo + timedelta(days=(hi - lo).days // 2)
        if simulate(lane, mid, prod_days, fba_days, learn)[-1][2] <= need_by: lo = mid
        else: hi = mid
    d = max(lo, t)
    return d, simulate(lane, d, prod_days, fba_days, learn)


def register(A):
    app, q, q1, ex = A.app, A.q, A.q1, A.ex
    from flask import request, render_template, redirect, flash, session

    def cfg():
        try: c = json.loads((q1("SELECT v FROM settings WHERE k='plan_cfg'") or {'v': '{}'})['v'] or '{}')
        except Exception: c = {}
        out = json.loads(json.dumps(DEFAULTS)); out['rates'].update(c.get('rates', {}))
        for k in ('fba_days', 'buffer', 'ready_before'):
            if k in c: out[k] = c[k]
        out['custom'] = c.get('custom', [])
        return out

    def save_cfg(c):
        ex("INSERT OR REPLACE INTO settings(k,v) VALUES('plan_cfg',?)", json.dumps(c, ensure_ascii=False))

    def history_learn():
        """this company's own speed per step: actual / model, from finished steps (same ratios the batch timelines use)"""
        try: hist, prior = A.eta_hist(None), A.eta_prior()
        except Exception: return {}
        learn = {}
        for st in E.LANES[E.DEFAULT_LANE]['steps']:                 # same shrinkage as the batch timeline (eta.estimate)
            g, ng = (prior or {}).get(st, (1.0, 0)); pg = (g * ng + 5.0) / (ng + 5.0)
            own = [x for x in (hist or {}).get(st, []) if x]
            if own or ng: learn[st] = min(max((sum(own) + pg * 3.0) / (len(own) + 3.0), 0.6), 1.8)
        return learn

    def own_production_days(p):
        """production days from this product's past batches, if any"""
        ds = []
        for r in q("SELECT s.start_date, s.end_date FROM steps s JOIN order_lines l ON l.order_id=s.order_id WHERE l.product_id=? AND s.key='production' AND s.start_date IS NOT NULL AND s.end_date IS NOT NULL", p['id']):
            try: ds.append((date.fromisoformat(r['end_date']) - date.fromisoformat(r['start_date'])).days)
            except ValueError: pass
        ds = [d for d in ds if d > 0]
        return round(sum(ds) / len(ds)) if ds else None

    def stock_and_transit(p, need_by):
        iv = A.inv_map().get(p['id'], {})
        stock = iv.get('local', iv.get('warehouse', 0)) + iv.get('fba', 0)
        transit = []
        for o in q('SELECT * FROM orders'):
            c = A.compute(o)
            if c.get('received'): continue
            for ln in c['lines']:
                if ln['product_id'] != p['id']: continue
                left = (ln['qty'] or 0) - (ln.get('received') or 0)
                if left <= 0: continue
                H = (c.get('tl') or {}).get('head') or {}
                e = H.get('eta80') or H.get('eta')
                transit.append(dict(code=o['code'], oid=o['id'], qty=left, eta=e, ok=bool(e and e <= need_by.isoformat())))
        return stock, transit

    def freight(p, qty, lane, rates):
        """estimated freight for qty units on a lane, from the carton (or unit) size and weight"""
        if qty <= 0: return 0.0, ''
        if p['ctn_qty'] and p['ctn_l'] and p['ctn_w'] and p['ctn_h']:
            n = math.ceil(qty / p['ctn_qty']); cbm = n * p['ctn_l'] * p['ctn_w'] * p['ctn_h'] / 1e6; kg = n * (p['ctn_kg'] or 0)
        elif p['unit_l'] and p['unit_w'] and p['unit_h']:
            cbm = qty * p['unit_l'] * p['unit_w'] * p['unit_h'] / 1e6; kg = qty * (p['unit_kg'] or 0)
        else: return None, A._('产品没有尺寸，算不了运费')
        if lane == 'air':
            ch = max(kg, cbm * 1e6 / 6000.0)
            return ch * rates['air'], A._('%.0f kg（计费重）') % ch
        return max(cbm, 1.0) * rates[lane], '%.2f m³' % cbm

    @app.route('/plan', methods=['GET', 'POST'])
    def plan():
        c = cfg(); a = request.args
        evs = upcoming(c['custom'])
        for e in evs:
            if not e.get('custom'): e['name'], e['note'] = A._(e['name']), (A._(e['note']) if e['note'] else '')
        prods = q("SELECT * FROM products WHERE COALESCE(status,'active')<>'archived' ORDER BY brand, sku")
        res = None
        if a.get('pid') and (a.get('event') or a.get('date')):
            p = q1('SELECT * FROM products WHERE id=?', A.inum(a['pid']))
            ev = next((e for e in evs if e['key'] == a.get('event')), None)
            if a.get('date'):
                try: ev = dict(key='', name=A._('自定义日期'), start=date.fromisoformat(a['date']), end=date.fromisoformat(a['date']), cat='', note='')
                except ValueError: ev = None
            if p and ev:
                target = A.inum(a.get('qty')) or 0
                to_fba = a.get('dest', 'fba') == 'fba'
                need_by = ev['start'] - timedelta(days=int(c['ready_before']) + int(c['buffer']))
                stock, transit = stock_and_transit(p, need_by)
                arriving = sum(t['qty'] for t in transit if t['ok'])
                gap = max(target - stock - arriving, 0)
                pd_own = own_production_days(p)
                prod_days = A.inum(a.get('prod')) or pd_own
                lanes = []
                for k, nm, _e in LANES:
                    d, chain = latest_order(k, need_by, prod_days, int(c['fba_days']) if to_fba else 0, history_learn())
                    fr, basis = freight(p, gap, k, c['rates'])
                    arrive = chain[-1][2]
                    ship = next((s for kk, s, e in chain if kk == 'ocean'), None)
                    lanes.append(dict(key=k, name=A._(nm), order_by=d, ship_by=ship, arrive=arrive, ok=d is not None,
                                      late=(arrive - need_by).days if d is None else 0, left=(d - date.today()).days if d else None,
                                      chain=[(A._(STEP_N[kk]), s, e) for kk, s, e in chain], freight=fr, basis=basis,
                                      per_unit=(fr / gap) if fr and gap else None,
                                      todo=A._('{sku}：为「{ev}」走{lane}，最晚 {d} 向工厂下单 {n} 件').format(sku=p['sku'], ev=ev['name'], lane=A._(nm), d=d, n=gap) if d else ''))
                ok = [l for l in lanes if l['ok']]
                best = min(ok, key=lambda l: (l['freight'] if l['freight'] is not None else 1e12)) if ok else None
                # one time axis for the drawing
                d0 = min(l['chain'][0][1] for l in lanes) - timedelta(days=6); d1 = max([l['arrive'] for l in lanes] + [ev['end']])
                span = max((d1 - d0).days, 1)
                pos = lambda d: round((d - d0).days / span * 100, 2)
                res = dict(p=p, ev=ev, target=target, stock=stock, transit=transit, arriving=arriving, gap=gap, need_by=need_by, lanes=lanes,
                           best=best, to_fba=to_fba, prod_days=prod_days, pd_own=pd_own, pos=pos, d0=d0, d1=d1, today=date.today())
        return render_template('plan.html', evs=evs, CAT=[(k, A._(n)) for k, n in CAT], prods=prods, a=a, res=res, c=c)

    @app.route('/plan/remind', methods=['POST'])
    def plan_remind():
        f = request.form
        A.todo_add(A.mdb(), session.get('cid'), 'plan', f.get('ref', ''), f.get('title', '')[:200], f.get('link', '/plan'),
                   user_id=session.get('uid'), body=f.get('body', '')[:500], auto=0, by=session.get('uid'), due=f.get('due') or None)
        flash(A._('已加到待办，到期前会提醒你。'))
        return redirect(f.get('link') or '/plan')

    @app.route('/plan/settings', methods=['GET', 'POST'])
    def plan_settings():
        c = cfg()
        if request.method == 'POST':
            f = request.form
            if f.get('act') == 'cfg':
                for k in ('slow', 'fast', 'air'):
                    v = A.num(f.get('rate_' + k))
                    if v is not None and v >= 0: c['rates'][k] = v
                for k in ('fba_days', 'buffer', 'ready_before'):
                    v = A.inum(f.get(k))
                    if v is not None and 0 <= v <= 120: c[k] = v
            elif f.get('act') == 'event' and f.get('name', '').strip() and f.get('start'):
                c['custom'].append(dict(id=str(len(c['custom']) + 1) + '-' + f['start'], name=f['name'].strip(), cat=f.get('cat') or 'retail',
                                        start=f['start'], end=f.get('end') or f['start'], note=f.get('note', '').strip()))
            elif f.get('act') == 'event_del':
                c['custom'] = [e for e in c['custom'] if e['id'] != f.get('id')]
            save_cfg({k: c[k] for k in ('rates', 'fba_days', 'buffer', 'ready_before', 'custom')})
            flash(A._('已保存。')); return redirect('/plan/settings')
        return render_template('plan_settings.html', c=c, CAT=[(k, A._(n)) for k, n in CAT])

    # ---------------------------------------------------------------------------------------------------------
    # Restock watch: when will each product run out, can a new order still make it, and which batches are late
    # ---------------------------------------------------------------------------------------------------------
    WATCH = dict(window=60, cover=60, warn_days=14)     # days of sales history; days a reorder should cover; extra early-warning days

    def wcfg():
        c = cfg(); raw = {}
        try: raw = json.loads((q1("SELECT v FROM settings WHERE k='plan_cfg'") or {'v': '{}'})['v'] or '{}')
        except Exception: pass
        w = dict(WATCH); w.update({k: v for k, v in (raw.get('watch') or {}).items() if k in WATCH})
        return c, raw, w, {int(k): v for k, v in (raw.get('rate') or {}).items()}

    def sales_rate(window):
        """units sold per day per product over the last `window` days (sales recorded in inventory)"""
        since = (date.today() - timedelta(days=window)).isoformat()
        return {r['product_id']: max(r['n'] or 0, 0) / float(window) for r in q("SELECT product_id, SUM(qty) n FROM moves WHERE type='sale' AND date>=? GROUP BY product_id", since)}

    def open_batches():
        out = []
        for o in q('SELECT * FROM orders WHERE COALESCE(is_test,0)=0'):
            c = A.compute(o)
            if c.get('received'): continue
            H = (c.get('tl') or {}).get('head') or {}
            e = H.get('eta80') or H.get('eta')
            try: e = date.fromisoformat(e) if e else None
            except ValueError: e = None
            lines = [(ln['product_id'], (ln['qty'] or 0) - (ln.get('received') or 0)) for ln in c['lines']]
            out.append(dict(o=o, eta=e, lines=[(p, n) for p, n in lines if p and n > 0]))
        return out

    def run_out(stock, rate, arrivals, skip=None):
        """first day stock hits zero, counting arrivals (eta, qty) as they land; None if it never does within 2 years"""
        if rate <= 0: return None
        t = date.today(); have = float(stock)
        for e, n, key in sorted(a for a in arrivals if a[0] and a[2] != skip):
            if e < t: e = t
            end = t + timedelta(days=int(have / rate))
            if end < e: return end
            have -= rate * (e - t).days; t = e; have += n
        return t + timedelta(days=int(max(have, 0) / rate))

    def round_ctn(p, n):
        k = p['ctn_qty'] or 0
        return int(math.ceil(n / k) * k) if k else int(math.ceil(n))

    def watch():
        c, raw, w, manual = wcfg()
        learn = history_learn(); buf = int(c['buffer'])
        auto = sales_rate(int(w['window']))
        inv = A.inv_map(); batches = open_batches()
        arr = {}
        for b in batches:
            for pid, n in b['lines']: arr.setdefault(pid, []).append((b['eta'], n, b['o']['id']))
        rows, delays = [], []
        for p in q("SELECT * FROM products WHERE COALESCE(status,'active')<>'archived' ORDER BY brand, sku"):
            iv = inv.get(p['id'], {}); stock = iv.get('local', 0) + iv.get('fba', 0)
            rate = manual.get(p['id']) if manual.get(p['id']) is not None else auto.get(p['id'], 0)
            r = dict(p=p, stock=stock, rate=rate, auto=auto.get(p['id'], 0), manual=p['id'] in manual, transit=sum(n for _e, n, _k in arr.get(p['id'], [])),
                     out=None, days=None, status='none', lane=None, qty=None, order_by=None, lanes=[])
            if rate > 0:
                out = run_out(stock, rate, arr.get(p['id'], []))
                r['out'] = out; r['days'] = (out - date.today()).days
                fba = int(c['fba_days']) if iv.get('fba', 0) > 0 else 0
                need = out - timedelta(days=buf)
                for k, nm, _e in LANES:
                    d, chain = latest_order(k, need, own_production_days(p), fba, learn)
                    r['lanes'].append(dict(key=k, name=A._(nm), order_by=d, arrive=chain[-1][2], ok=d is not None))
                ok = [l for l in r['lanes'] if l['ok']]
                pick = ok[0] if ok else None                          # LANES runs cheapest first
                r['qty'] = round_ctn(p, rate * int(w['cover']))
                if not ok: r['status'] = 'late'
                elif pick['key'] != 'slow' or (pick['order_by'] - date.today()).days <= int(w['warn_days']): r['status'] = 'warn'
                else: r['status'] = 'ok'
                r['lane'] = pick; r['order_by'] = pick['order_by'] if pick else None
                # each batch that lands after the product has already run out: how many days without stock, and an air top-up
                for b in batches:
                    mine = [n for pid, n in b['lines'] if pid == p['id']]
                    if not mine or not b['eta']: continue
                    before = run_out(stock, rate, arr.get(p['id'], []), skip=b['o']['id'])
                    if before and before < b['eta']:
                        gap = (b['eta'] - before).days
                        air_d, air_chain = latest_order('air', before - timedelta(days=buf), own_production_days(p), fba, learn)
                        air_now = simulate('air', date.today(), own_production_days(p), fba, learn)[-1][2]
                        delays.append(dict(p=p, b=b['o'], eta=b['eta'], out=before, gap=gap, qty=min(sum(mine), round_ctn(p, rate * (gap + buf))),
                                           air_by=air_d, air_now=air_now, air_helps=air_now < b['eta']))
            rows.append(r)
        rank = dict(late=0, warn=1, ok=2, none=3)
        rows.sort(key=lambda r: (rank[r['status']], r['out'] or date.max))
        return dict(rows=rows, delays=delays, batches=batches, w=w)

    def wh_plan(batches):
        """for each batch still on its way: its volume, and the warehouses that have room for it, cheapest first"""
        st = A.warehouse_stats()
        if not st: return []
        prods = {p['id']: p for p in q('SELECT * FROM products')}
        coming = {}                                              # volume already heading to each warehouse
        out = []
        for b in sorted(batches, key=lambda b: b['eta'] or date.max):
            vol, nodim = 0.0, 0
            for pid, n in b['lines']:
                v = A.unit_m3(prods[pid]) if pid in prods else None
                if v is None: nodim += 1
                else: vol += v * n
            opts = []
            for wid, s in st.items():
                if s['w']['is_test']: continue
                free = (s['cap'] or 0) - s['occ'] - coming.get(wid, 0)
                opts.append(dict(w=s['w'], free=free, fits=free >= vol, rate=s['rate'], cost=(vol * s['rate']) if s['rate'] else None))
            opts.sort(key=lambda o: (not o['fits'], o['rate'] if o['rate'] is not None else 1e9))
            best = opts[0] if opts and opts[0]['fits'] else None
            cur = next((o for o in opts if o['w']['id'] == b['o']['warehouse_id']), None) if b['o']['warehouse_id'] else None
            tgt = cur or best
            if tgt: coming[tgt['w']['id']] = coming.get(tgt['w']['id'], 0) + vol
            out.append(dict(b=b['o'], eta=b['eta'], vol=vol, nodim=nodim, opts=opts, best=best, cur=cur, short=(cur is not None and not cur['fits'])))
        return out

    def wh_flags():
        """warehouses nearly full or nearly empty"""
        out = []
        for s in A.warehouse_stats().values():
            if s['w']['is_test'] or s['pct'] is None: continue
            if s['pct'] >= 0.9: out.append(dict(kind='full', s=s))
            elif s['pct'] <= 0.15 and s['rent_cad']: out.append(dict(kind='empty', s=s))
        return out

    @app.route('/plan/watch', methods=['GET', 'POST'])
    def plan_watch():
        if request.method == 'POST':
            c, raw, w, manual = wcfg(); f = request.form
            if f.get('act') == 'rate':
                pid = A.inum(f.get('pid')); v = A.num(f.get('rate'))
                rr = raw.get('rate') or {}
                if v is None or f.get('auto'): rr.pop(str(pid), None)
                elif v >= 0: rr[str(pid)] = v
                raw['rate'] = rr
            elif f.get('act') == 'cfg':
                ww = raw.get('watch') or {}
                for k in WATCH:
                    v = A.inum(f.get(k))
                    if v is not None and 1 <= v <= 365: ww[k] = v
                raw['watch'] = ww
            ex("INSERT OR REPLACE INTO settings(k,v) VALUES('plan_cfg',?)", json.dumps(raw, ensure_ascii=False))
            flash(A._('已保存。')); return redirect('/plan/watch' + ('#p%s' % f.get('pid') if f.get('pid') else ''))
        W = watch()
        return render_template('plan_watch.html', W=W, whp=wh_plan(W['batches']), whf=wh_flags(), today=date.today())

    # purchase draft: the batch form, already filled with the product, its factory, last price, quantity and lane
    @app.route('/plan/draft')
    def plan_draft():
        p = q1('SELECT * FROM products WHERE id=?', A.inum(request.args.get('pid'))) or A.abort(404)
        last = q1('SELECT l.unit_price, o.price_currency FROM order_lines l JOIN orders o ON o.id=l.order_id WHERE l.product_id=? ORDER BY o.id DESC LIMIT 1', p['id'])
        lane = dict(slow='standard', fast='express', air='express').get(request.args.get('lane'), 'standard')
        n = A.inum(request.args.get('qty')) or 0
        why = request.args.get('why', '')[:200]
        pre = dict(supplier_id=p['supplier_id'], lane=lane, currency=(last['price_currency'] if last else None),
                   lines=[dict(product_id=p['id'], qty=n, price=(last['unit_price'] if last and A.can_cost() else ''))],
                   notes=A._('备货计划生成的采购草稿') + ((' · ' + why) if why else ''))
        flash(A._('已按备货计划填好，请核对数量、单价和工厂后再创建；创建后会通知采购（Rachel）向工厂下单。'))
        return A.render_order_new(pre)

    def alerts_sync(cid):
        """turn the watch into to-dos (and a push to the company's admins) — called by the background job and by the page"""
        W = watch(); m = A.mdb(); new = []; live = set()
        LN = dict(slow=('慢船', 'slow boat', 'bateau lent'), fast=('快船', 'fast boat', 'bateau rapide'), air=('空运', 'air', 'avion'))
        def say(zh, en, fr): return dict(zh=zh, en=en, fr=fr)
        for r in W['rows']:
            if r['status'] not in ('late', 'warn'): continue
            p = r['p']; s, o = p['sku'], r['out']
            if r['status'] == 'late':
                t = say('⚠ %s：预计 %s 卖完，现在下单哪种运输都赶不上' % (s, o), '⚠ %s: sells out around %s; no shipping option can arrive in time' % (s, o),
                        '⚠ %s : rupture vers le %s ; aucun transport n’arrive à temps' % (s, o))
            else:
                z, e, f_ = LN[r['lane']['key']]; d, n = r['order_by'], r['qty']
                t = say('%s：预计 %s 卖完，最晚 %s 走%s下单 %d 件' % (s, o, d, z, n), '%s: sells out around %s; order %d by %s (%s)' % (s, o, n, d, e),
                        '%s : rupture vers le %s ; commander %d avant le %s (%s)' % (s, o, n, d, f_))
            live.add(('restock', '%s-%s' % (p['id'], r['status'])))
            if A.todo_add(m, cid, 'restock', '%s-%s' % (p['id'], r['status']), t['zh'] + ' · ' + t['en'], '/plan/watch#p%d' % p['id'], role='admin', due=(r['order_by'] or date.today()).isoformat()):
                new.append(t)
        for d in W['delays']:
            b, s = d['b']['code'], d['p']['sku']
            t = say('⏰ 批次 %s 预计 %s 到，%s 会在 %s 卖完，断货约 %d 天' % (b, d['eta'], s, d['out'], d['gap']),
                    '⏰ Batch %s arrives around %s, but %s sells out around %s: about %d days without stock' % (b, d['eta'], s, d['out'], d['gap']),
                    '⏰ Le lot %s arrive vers le %s, mais %s sera épuisé vers le %s : environ %d jours de rupture' % (b, d['eta'], s, d['out'], d['gap']))
            live.add(('delay', '%s-%s' % (d['b']['id'], d['p']['id'])))
            if A.todo_add(m, cid, 'delay', '%s-%s' % (d['b']['id'], d['p']['id']), t['zh'] + ' · ' + t['en'], '/plan/watch#delay', role='admin'):
                new.append(t)
        for f in wh_flags():
            w = f['s']['w']; nm, pc = w['name'] or w['code'], round(f['s']['pct'] * 100)
            t = say('仓库快满：%s 已用 %d%%' % (nm, pc), 'Warehouse nearly full: %s at %d%%' % (nm, pc), 'Entrepôt presque plein : %s à %d %%' % (nm, pc)) if f['kind'] == 'full' else \
                say('仓库几乎空了：%s 只用了 %d%%，可以考虑退租或缩小' % (nm, pc), 'Warehouse nearly empty: %s only %d%% used; consider ending or downsizing the lease' % (nm, pc),
                    'Entrepôt presque vide : %s utilisé à %d %% ; envisager de résilier ou réduire le bail' % (nm, pc))
            live.add(('wh_' + f['kind'], str(w['id'])))
            if A.todo_add(m, cid, 'wh_' + f['kind'], str(w['id']), t['zh'] + ' · ' + t['en'], '/warehouses', role='admin'):
                new.append(t)
        # alerts that have cleared (stock arrived, rate changed, batch landed) close themselves, so they can come back later if needed
        now = datetime.now().isoformat(timespec='seconds')
        for t_ in m.execute("SELECT id, kind, ref FROM todos WHERE company_id=? AND done_at IS NULL AND auto=1 AND kind IN ('restock','delay','wh_full','wh_empty')", (cid,)).fetchall():
            if (t_['kind'], t_['ref']) not in live: m.execute('UPDATE todos SET done_at=?, done_by=0 WHERE id=?', (now, t_['id']))
        m.commit()
        if new:
            rcp = A.mq("SELECT u.* FROM users u JOIN memberships mb ON mb.user_id=u.id WHERE mb.company_id=? AND u.role='admin'", cid) or \
                  A.mq("SELECT * FROM users WHERE role='super'")
            A.NT.deliver_async(rcp, {'zh': '备货提醒（%d）' % len(new), 'en': 'Restock alerts (%d)' % len(new), 'fr': 'Alertes de réapprovisionnement (%d)' % len(new)},
                               lambda lg: '\n'.join('- ' + x[lg] for x in new) + '\n\n' + {'zh': '详情见“补货预警”。', 'en': 'Details on the Restock watch page.', 'fr': 'Détails sur la page Alertes de stock.'}[lg],
                               A.BASE_URL + '/plan/watch')
        return len(new)
    A.plan_alerts_sync = alerts_sync

    def _alert_loop():
        """twice a day: check every company's stock against its sales and batches"""
        import time as _t
        _t.sleep(120)
        while True:
            try:
                m = A._raw(A.MASTER)
                cids = [r['id'] for r in m.execute('SELECT id FROM companies').fetchall()]
                slot = datetime.now().strftime('%Y-%m-%d-') + ('am' if datetime.now().hour < 12 else 'pm')
                mine = []
                for cid in cids:        # several server workers run this loop: only the first one to claim the half-day does the check
                    if m.execute('INSERT OR IGNORE INTO settings(k,v) VALUES(?,?)', ('alerts:%s:%s' % (cid, slot), '1')).rowcount == 1: mine.append(cid)
                m.commit(); m.close()
                for cid in mine:
                    if not A.dbx.exists(A.comp_path(cid)): continue
                    with app.test_request_context('/plan/watch'):
                        A.g.cid = cid
                        try: alerts_sync(cid)
                        except Exception as e_: app.logger.warning('restock alerts for %s failed: %s', cid, e_)
            except Exception as e_: app.logger.warning('restock loop: %s', e_)
            _t.sleep(3600)
    if os.environ.get('PORTAL_ALERTS', '1') == '1':
        import threading
        threading.Thread(target=_alert_loop, daemon=True).start()

    A.RO_PAGES |= {'plan', 'plan_settings', 'plan_watch'}
