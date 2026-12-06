"""Reference timeline (参考线) – estimates when each step of a shipment *should* finish.

Not a live feed: baselines are typical industry ranges for China -> Canada (Montreal) freight,
adjusted by seasonal / yearly / event rules and by this company's own completed batches.
Every rule that moves a date is reported back as a human-readable reason.
"""
from datetime import date, timedelta
import json

# lanes: step -> (P50 days, P80 days); 'overlap' = days customs may start before the ocean leg ends (pre-clearance)
LANES = {
    'express': dict(name='快线（海运快船 + 铁路/卡车，目的地蒙特利尔）', overlap=2, west=True, east=False, rail=True, steps=dict(
        order=(2, 4), production=(28, 38), loading=(5, 10), ocean=(18, 23), customs=(3, 6), inland=(10, 14), warehouse=(1, 3))),
    'standard': dict(name='标准（太平洋西岸 + 铁路/卡车）', overlap=0, west=True, east=False, rail=True, steps=dict(
        order=(2, 4), production=(28, 38), loading=(5, 10), ocean=(24, 32), customs=(3, 7), inland=(8, 14), warehouse=(1, 3))),
    'fcl-west-rail': dict(name='整柜走西岸，铁路直达蒙特利尔', overlap=0, west=True, east=False, rail=True, steps=dict(
        order=(2, 4), production=(28, 38), loading=(5, 10), ocean=(17, 24), customs=(3, 7), inland=(9, 15), warehouse=(1, 3))),
    'fcl-east-panama': dict(name='整柜经巴拿马/苏伊士到东岸（蒙特利尔港）', overlap=0, west=False, east=True, rail=False, steps=dict(
        order=(2, 4), production=(28, 38), loading=(5, 10), ocean=(33, 45), customs=(3, 7), inland=(2, 5), warehouse=(1, 3))),
}
DEFAULT_LANE = 'standard'

CNY = ['2023-01-22', '2024-02-10', '2025-01-29', '2026-02-17', '2027-02-06', '2028-01-26', '2029-02-13',
       '2030-02-03', '2031-01-23', '2032-02-11', '2033-01-31', '2034-02-19']

# ---- public holidays: origin (China, factory side) and destination (Canada / Quebec / US, customs-trucking-warehouse side) ----
DRAGON = {2023: '06-22', 2024: '06-10', 2025: '05-31', 2026: '06-19', 2027: '06-09', 2028: '05-28', 2029: '06-16', 2030: '06-05', 2031: '06-24', 2032: '06-12'}
MIDAUT = {2023: '09-29', 2024: '09-17', 2025: '10-06', 2026: '09-25', 2027: '09-15', 2028: '10-03', 2029: '09-22', 2030: '09-12', 2031: '10-01', 2032: '09-19'}
GOODFRI = {2023: '04-07', 2024: '03-29', 2025: '04-18', 2026: '04-03', 2027: '03-26', 2028: '04-14', 2029: '03-30', 2030: '04-19', 2031: '04-11', 2032: '03-26'}

def _nth_wd(y, m, wd, n):
    """n-th weekday (0=Mon) of a month; n=-1 = last"""
    if n > 0:
        d = date(y, m, 1); d += timedelta(days=(wd - d.weekday()) % 7); return d + timedelta(weeks=n - 1)
    d = date(y + (m == 12), m % 12 + 1, 1) - timedelta(days=1); return d - timedelta(days=(d.weekday() - wd) % 7)

def holidays(region, y):
    """-> list of (start, end, name) public holidays for one year. region: CN, CA, QC, US"""
    H = []
    if region == 'CN':
        H.append((date(y, 1, 1), date(y, 1, 1), '元旦'))
        for c in CNY:
            c = _d(c)
            if c.year == y: H.append((c - timedelta(days=1), c + timedelta(days=7), '春节法定假'))
        H.append((date(y, 4, 4), date(y, 4, 6), '清明节'))
        H.append((date(y, 5, 1), date(y, 5, 5), '劳动节'))
        if y in DRAGON: d = date.fromisoformat('%d-%s' % (y, DRAGON[y])); H.append((d, d + timedelta(days=2), '端午节'))
        if y in MIDAUT: d = date.fromisoformat('%d-%s' % (y, MIDAUT[y])); H.append((d, d + timedelta(days=2), '中秋节'))
        H.append((date(y, 10, 1), date(y, 10, 7), '国庆节'))
        return H
    one = lambda d, n: H.append((d, d, n))
    one(date(y, 1, 1), 'New Year' if region == 'US' else '元旦 New Year')
    if region in ('CA', 'QC'):
        if y in GOODFRI: one(date.fromisoformat('%d-%s' % (y, GOODFRI[y])), '耶稣受难日 Good Friday')
        vd = date(y, 5, 24); vd -= timedelta(days=vd.weekday()); one(vd, '维多利亚日 / 爱国者日')
        if region == 'QC': one(date(y, 6, 24), '魁北克国庆 Fête nationale')
        one(date(y, 7, 1), '加拿大国庆 Canada Day')
        if region == 'CA': one(_nth_wd(y, 2, 0, 3), 'Family Day'); one(_nth_wd(y, 8, 0, 1), 'Civic Holiday')
        one(_nth_wd(y, 9, 0, 1), '劳动节 Labour Day'); one(_nth_wd(y, 10, 0, 2), '感恩节 Thanksgiving')
        one(date(y, 11, 11), '国殇日 Remembrance Day'); one(date(y, 12, 25), '圣诞 Christmas'); one(date(y, 12, 26), 'Boxing Day')
    if region == 'US':
        one(_nth_wd(y, 1, 0, 3), 'MLK Day'); one(_nth_wd(y, 2, 0, 3), "Presidents' Day"); one(_nth_wd(y, 5, 0, -1), 'Memorial Day')
        one(date(y, 6, 19), 'Juneteenth'); one(date(y, 7, 4), 'Independence Day'); one(_nth_wd(y, 9, 0, 1), 'Labor Day')
        one(_nth_wd(y, 10, 0, 2), 'Columbus Day'); one(date(y, 11, 11), 'Veterans Day'); tg = _nth_wd(y, 11, 3, 4)
        H.append((tg, tg + timedelta(days=1), 'Thanksgiving')); one(date(y, 12, 25), 'Christmas')
    return H

def holidays_between(region, a, b):
    out = []
    for y in range(a.year, b.year + 1):
        for s, e, n in holidays(region, y):
            if e >= a and s <= b: out.append((max(s, a), min(e, b), n))
    return out

def _workdays_lost(region, a, b, weekends=True):
    """holiday weekdays inside [a, b) that stop work; weekends counted separately"""
    lost, names = 0, []
    for s, e, n in holidays_between(region, a, b - timedelta(days=1) if b > a else b):
        k = sum(1 for i in range((e - s).days + 1) if (s + timedelta(days=i)).weekday() < 5)
        if k: lost += k; names.append(n)
    return lost, names

ORIGIN_STEPS = ('order', 'production', 'loading')
DEST_STEPS = ('customs', 'inland', 'warehouse')

# average ocean-schedule disruption by year (rough, from public schedule-reliability trends); later years default to 1.05
YEAR_OCEAN = {2020: 1.15, 2021: 1.35, 2022: 1.25, 2023: 1.05, 2024: 1.10, 2025: 1.06}

# approximate historic disruptions (public news); only matter when a step overlaps them. Editable list is merged on top.
HIST_EVENTS = [
    dict(name='2023 BC 港口罢工', start='2023-07-01', end='2023-07-14', steps=['ocean', 'customs', 'inland'], add=6, note='温哥华/鲁珀特王子港罢工'),
    dict(name='2024 CN/CPKC 铁路停工', start='2024-08-22', end='2024-08-26', steps=['inland'], add=6, note='两大铁路公司停工'),
    dict(name='2024 BC/蒙特利尔港口停工', start='2024-11-04', end='2024-11-20', steps=['ocean', 'customs', 'inland'], add=5, note='港口停工令'),
]

def _d(s):
    return date.fromisoformat(s) if isinstance(s, str) else s

def _overlap(a, b, w0, w1):
    """fraction (0..1) of [a,b] that lies in [w0,w1]; a==b -> point test"""
    if b <= a: return 1.0 if w0 <= a <= w1 else 0.0
    lo, hi = max(a, w0), min(b, w1)
    return max((hi - lo).days, 0) / (b - a).days

def _yearly(a, b, m0, d0, m1, d1):
    """overlap fraction with a window recurring every year (may cross New Year)"""
    best = 0.0
    for y in range(a.year - 1, b.year + 2):
        w0 = date(y, m0, d0)
        w1 = date(y + (1 if (m1, d1) < (m0, d0) else 0), m1, d1)
        best = max(best, _overlap(a, b, w0, w1))
    return best

def _cny_overlap(a, b, before, after):
    best = 0.0
    for c in CNY:
        c = _d(c); best = max(best, _overlap(a, b, c - timedelta(days=before), c + timedelta(days=after)))
    return best

def rules(lane, a, b):
    """-> list of (step, key, label, fraction, mult, add) for the interval a..b of one step; step filtered by caller"""
    L = LANES[lane]; out = []
    def add(steps, label, frac, mult=1.0, plus=0.0):
        if frac > 0.01:
            for s in steps: out.append((s, label, frac, mult, plus))
    add(['production', 'loading'], '春节停工（工厂放假约3周）', _cny_overlap(a, b, 7, 21), 1.55, 4)
    add(['production', 'loading', 'ocean'], '春节前赶货高峰', _cny_overlap(a, b, 35, 0), 1.12, 1)
    add(['production', 'loading'], '十一黄金周工厂放假', _yearly(a, b, 10, 1, 10, 7), 1.0, 4)
    add(['production'], '端午/中秋放假', max(_yearly(a, b, 6, 8, 6, 12), _yearly(a, b, 9, 15, 9, 19)), 1.0, 2)
    if L['west'] or True:
        add(['loading', 'ocean'], '华南/华东台风季（7–10月中）', _yearly(a, b, 7, 1, 10, 15), 1.08, 1.5)
    add(['loading', 'ocean', 'customs'], '旺季港口拥堵（8月中–10月）', _yearly(a, b, 8, 15, 10, 31), 1.10, 1.5)
    add(['loading', 'ocean', 'customs'], '圣诞/年终出货高峰（11–12月）', _yearly(a, b, 11, 1, 12, 20), 1.07, 1)
    if L['west']:
        add(['ocean'], '北太平洋冬季风暴（11月中–2月中）', _yearly(a, b, 11, 15, 2, 15), 1.07, 1.2)
        add(['inland'], '西部山火影响铁路/公路（7–9月）', _yearly(a, b, 7, 1, 9, 30), 1.10, 1.5)
        add(['inland'], '落基山/大草原暴雪与极寒（12月–3月中）', _yearly(a, b, 12, 1, 3, 15), 1.15, 1.5)
        add(['inland'], '极寒期铁路限速/限长（1月中–2月中）', _yearly(a, b, 1, 15, 2, 15), 1.10, 1)
    if L['east']:
        add(['ocean'], '大西洋飓风季（6–11月，8–10月最强）', max(_yearly(a, b, 6, 1, 11, 30) * 0.5, _yearly(a, b, 8, 15, 10, 15)), 1.10, 1.5)
        add(['ocean', 'inland'], '圣劳伦斯河冬季结冰/破冰航行（12月–4月）', _yearly(a, b, 12, 15, 4, 15), 1.12, 1.5)
        add(['ocean'], '巴拿马运河水位限行（4–6月旱季末）', _yearly(a, b, 4, 1, 6, 15), 1.05, 1)
    add(['inland', 'customs'], '东部/魁北克山火影响铁路与高速（5月中–9月中）', _yearly(a, b, 5, 15, 9, 15), 1.06 if not L['east'] else 1.03, 1)
    add(['customs', 'inland', 'warehouse'], '年终假期（12/24–1/2）关闭和减班', _yearly(a, b, 12, 24, 1, 2), 1.0, 3)
    add(['customs'], 'CBSA 抽查/查验高发（旺季）', _yearly(a, b, 9, 1, 11, 30), 1.10, 0.5)
    if L.get('dest', 'QC') == 'QC': add(['inland'], '魁北克建筑假期（7月下旬–8月初）', _yearly(a, b, 7, 20, 8, 4), 1.0, 1)
    # yearly ocean factor
    yrs = {}
    for dd in (a, b): yrs[dd.year] = YEAR_OCEAN.get(dd.year, 1.05)
    f = sum(yrs.values()) / len(yrs)
    if f > 1.0: out.append(('ocean', '当年全球船期准点率偏低', 1.0, f, 0.0))
    return out

def step_events(events, step, a, b):
    out = []
    for e in events:
        if step not in (e.get('steps') or []): continue
        try: fr = _overlap(a, b, _d(e['start']), _d(e['end']))
        except Exception: continue
        if fr > 0 or (e.get('start') and _d(e['start']) <= b and _d(e['end']) >= a):
            out.append((e.get('name') or '事件', max(fr, 0.34), float(e.get('mult') or 1), float(e.get('add') or 0)))
    return out

def calendar_days(lane, step, a, b):
    """Extra days from public holidays at the place this step happens, and from weekends for short office-hours steps.
    Big closures (Lunar New Year, Golden Week) are already in rules(); only the other holidays are counted here."""
    L = LANES[lane]; extra, why = 0.0, []
    if step in ('production', 'loading'):
        lost, names = 0, []
        for s, e, n in holidays_between('CN', a, b - timedelta(days=1) if b > a else b):
            if n in ('春节法定假', '国庆节'): continue             # already modelled as factory shutdowns in rules()
            k = sum(1 for i in range((e - s).days + 1) if (s + timedelta(days=i)).weekday() < 5)
            if k: lost += k; names.append(n)
        if lost > 0: extra += lost; why.append(('国内法定假期：' + '、'.join(dict.fromkeys(names)), float(lost)))
    if step in DEST_STEPS:
        dest = L.get('dest', 'QC')
        lost, names = _workdays_lost(dest, a, b)
        if step == 'customs' and lost: lost = max(lost, 1)
        if lost > 0: extra += lost; why.append(('目的地公众假期（%s）：' % {'QC': '魁北克', 'CA': '加拿大', 'US': '美国'}.get(dest, dest) + '、'.join(dict.fromkeys(names)), float(lost)))
        if step in ('customs', 'warehouse'):                       # CBSA brokers and warehouses work weekdays: count the weekend days in the window
            n = (b - a).days
            we = sum(1 for i in range(n) if (a + timedelta(days=i)).weekday() >= 5)
            exp = n * 2 / 7.0                                       # the baseline already assumes an average week
            if we - exp >= 0.8: extra += round(we - exp); why.append(('周末不清关 / 不收货（%d 个周末日）' % we, float(round(we - exp))))
    return extra, why

def duration(lane, step, a, base, events, learn=1.0, sd=0.0):
    """-> (days, reasons) for a step starting at a. base = (p50,p80); sd=0 for P50, 1 for P80"""
    b0 = base[1] if sd else base[0]
    b0 = b0 * learn
    d = b0; reasons = []
    for _ in range(3):                                # interval depends on the duration: iterate
        b = a + timedelta(days=max(int(round(d)), 1)); mult_add = 0.0; mult = 0.0; reasons = []
        cx, cw = calendar_days(lane, step, a, b)
        mult_add += cx; reasons += [(n, v) for n, v in cw]
        for s, label, fr, m, plus in rules(lane, a, b):
            if s != step: continue
            k = 1.25 if sd else 1.0
            dm = (m - 1) * fr * k; da = plus * fr * k
            mult += dm; mult_add += da
            if dm or da: reasons.append((label, round(b0 * dm + da, 1)))
        for label, fr, m, plus in step_events(events, step, a, b):
            dm = (m - 1) * fr; da = plus * fr
            mult += dm; mult_add += da; reasons.append((label, round(b0 * dm + da, 1)))
        d = b0 * (1 + mult) + mult_add
    return max(d, 1.0), [r for r in reasons if abs(r[1]) >= 0.3]

def residual(lane, step, a, b, events=None):
    """actual days / what the seasonal model alone predicted for the same dates (so seasons are not double counted)"""
    lane = lane if lane in LANES else DEFAULT_LANE
    if step not in LANES[lane]['steps']: return None
    act = (b - a).days
    if act <= 0: return None
    pred, _r = duration(lane, step, a, LANES[lane]['steps'][step], HIST_EVENTS + list(events or []), 1.0, 0)
    return min(max(act / pred, 0.3), 3.0)

def estimate(rows, order, today=None, events=None, hist=None, prior=None):
    """rows: compute() rows (each has key, done, s); returns dict(step -> info) and ETA summary.
    hist: dict step -> list of actual durations from this company's completed batches."""
    today = today or date.today(); events = HIST_EVENTS + list(events or [])
    lane = order['lane'] if 'lane' in order.keys() and order['lane'] in LANES else DEFAULT_LANE
    L = LANES[lane]; base_all = L['steps']
    learn = {}      # hist/prior hold residual ratios (actual / seasonal model); prior = all companies, hist = this company
    for st in base_all:
        g, ng = (prior or {}).get(st, (1.0, 0))
        pg = (g * ng + 5.0) / (ng + 5.0)                       # global ratio shrunk toward 1
        own = [x for x in (hist or {}).get(st, []) if x]
        if own or ng: learn[st] = min(max((sum(own) + pg * 3.0) / (len(own) + 3.0), 0.6), 1.8)
    out = {}
    od = order['order_date']
    keys = [r['key'] for r in rows]
    def known(r):
        s = r['s']; g = lambda f: (_d(s[f]) if s and s[f] else None)
        a, b = g('start_date'), g('end_date')
        act = bool(a or b)
        return (a or g('plan_start'), b or g('plan_end'), act)
    # anchor = the first modelled step that has ANY date (actual first, else plan); everything after is projected forward,
    # everything before it backward. No dates at all -> anchor on the order date (or today).
    ia = next((n for n, r in enumerate(rows) if r['key'] in base_all and (known(r)[0] or known(r)[1])), None)
    anchor_note = ''
    prev50 = prev80 = None; prev_key = None
    if ia is None:
        prev50 = prev80 = _d(od) if od else None; ia = 0
    start_n = ia
    for n in range(start_n, len(rows)):
        r = rows[n]; k = r['key']; s = r['s']
        info = dict(key=k, actual=False, reasons=[], note='')
        ks, ke, kact = known(r)
        if k not in base_all:                                   # custom step: no model, just carry the chain
            if r['done'] and ke: prev50 = prev80 = ke
            out[k] = None; continue
        base = base_all[k]
        if r['done']:
            info.update(actual=True, s50=ks, e50=ke, e80=ke)
            if ke: prev50 = prev80 = ke
            out[k] = info; prev_key = k; continue
        fixed_start = ks if (n == ia and ks) else (_d(s['start_date']) if s and s['start_date'] else None)
        if fixed_start: st50 = st80 = fixed_start
        else:
            if prev50 is None and not (n == ia and ke): st50 = st80 = today
            elif n == ia and ke and not ks:                      # only an end date known: work out the start backwards
                d_, _r = duration(lane, k, ke - timedelta(days=int(base[0])), base, events, learn.get(k, 1.0), 0)
                st50 = st80 = ke - timedelta(days=int(round(d_))); info['note'] = '由你填的结束日期倒推'
            else:
                ov = timedelta(days=L['overlap']) if (k == 'customs' and prev_key == 'ocean') else timedelta(0)
                st50, st80 = max(prev50 - ov, today), max(prev80 - ov, today)
        d50, rs = duration(lane, k, st50, base, events, learn.get(k, 1.0), 0)
        d80, _r = duration(lane, k, st80, base, events, learn.get(k, 1.0), 1)
        e50 = st50 + timedelta(days=int(round(d50))); e80 = st80 + timedelta(days=int(round(max(d80, d50 + 1))))
        if n == ia and ke: e50 = e80 = ke                         # the user gave the end of the anchor step: keep it
        elif s and s['start_date'] and e50 <= today:
            e50 = today + timedelta(days=1); e80 = max(e80, today + timedelta(days=3)); info['note'] = '已超过参考时长'
        info.update(s50=st50, s80=st80, e50=e50, e80=e80, reasons=rs, learn=learn.get(k), d50=int(round(d50)), d80=int(round(d80)))
        out[k] = info; prev50, prev80, prev_key = e50, e80, k
    # backward pass: steps before the anchor that have no actual dates end where the next step starts
    nxt = None
    for n in range(ia - 1, -1, -1):
        r = rows[n]; k = r['key']
        if k not in base_all: out[k] = None; continue
        nk = next((rows[m]['key'] for m in range(n + 1, len(rows)) if out.get(rows[m]['key']) and out[rows[m]['key']].get('s50')), None)
        end = out[nk]['s50'] if nk else None
        ks, ke, kact = known(r)
        if r['done'] or kact:                                     # real dates win; just report them
            out[k] = dict(key=k, actual=bool(r['done']), s50=ks, e50=ke, e80=ke, reasons=[], note='') if r['done'] else None
            continue
        if not end: out[k] = None; continue
        base = base_all[k]
        d_, rs = duration(lane, k, end - timedelta(days=int(base[0])), base, events, learn.get(k, 1.0), 0)
        d_, rs = duration(lane, k, end - timedelta(days=int(round(d_))), base, events, learn.get(k, 1.0), 0)
        out[k] = dict(key=k, actual=False, s50=end - timedelta(days=int(round(d_))), s80=end - timedelta(days=int(round(d_))), e50=end, e80=end,
                      reasons=rs, note='按后面的日期倒推', d50=int(round(d_)), d80=int(round(d_)))
    eta50 = eta80 = None
    chain = [out[k] for k in keys if out.get(k) and k != 'warehouse' and out[k].get('e50')]
    if chain: eta50, eta80 = chain[-1].get('e50'), chain[-1].get('e80')
    wh = out.get('warehouse')
    if wh and wh.get('actual') and wh.get('s50'): eta50 = eta80 = wh['s50']
    return dict(lane=lane, lane_name=L['name'], steps=out, eta50=eta50, eta80=eta80, learn=learn)
