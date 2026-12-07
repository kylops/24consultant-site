"""Stock planning (备货计划): pick a sales event and how many you want to sell, and work backwards to the last day you can order
from the factory on each shipping lane (slow boat, fast boat, air), using the same lane model as the batch timelines
and this company's own past batches. Also: how much is already in stock or on the way, the gap, and the freight per lane."""
import json, math
from datetime import date, timedelta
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
            return ch * rates['air'], '%.0f kg（计费重）' % ch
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

    A.RO_PAGES |= {'plan', 'plan_settings'}
