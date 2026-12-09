"""Channels (渠道): every place we sell — each Amazon store, each website, distributors — with the same layout per kind of channel.
An Amazon store is one company in the portal (its keys live in that company's settings), so stores never mix.

What works today:
  - FBM shipping desk for the warehouse: Amazon orders we ship ourselves come in every 5 minutes; the warehouse is told about new
    ones; in the evening labels are printed for all of them (with a pick list and packing slips); in the morning each parcel is packed
    and checked; then the tracking numbers go back to Amazon as a shipment confirmation.
  - Approval queue: changes that reach Amazon are proposals first; low-risk ones (shipment confirmations) can be set to go through
    without waiting. A refusal from Amazon stops and is kept word for word, never retried with other values.
  - Manual to-dos: things Amazon has no API for (buyer messages, refunds, A-to-z, account verification).
  - Every other page of the channel says what it will show and where the data will come from, until that data is connected.
A new role, warehouse (仓库发货), sees only the shipping desk and orders: no prices, costs or other pages."""
import json, re
from datetime import datetime, date

SCHEMA = '''
CREATE TABLE IF NOT EXISTS ch_channels(id INTEGER PRIMARY KEY, kind TEXT, name TEXT, active INTEGER DEFAULT 1, created_at TEXT);
CREATE TABLE IF NOT EXISTS ch_orders(id INTEGER PRIMARY KEY, channel_id INTEGER, env TEXT, order_id TEXT, status TEXT, market TEXT,
  purchased_at TEXT, ship_by TEXT, city TEXT, region TEXT, postal TEXT, country TEXT, total REAL, currency TEXT, items TEXT,
  first_seen TEXT, synced_at TEXT, label_at TEXT, label_by INTEGER, packed_at TEXT, packed_by INTEGER, carrier TEXT, tracking TEXT,
  confirm_status TEXT, confirm_at TEXT, confirm_err TEXT, UNIQUE(channel_id, env, order_id));
CREATE TABLE IF NOT EXISTS ch_props(id INTEGER PRIMARY KEY, channel_id INTEGER, kind TEXT, risk TEXT, title TEXT, why TEXT, ref TEXT,
  payload TEXT, checks TEXT, status TEXT, created_by INTEGER, created_at TEXT, decided_by INTEGER, decided_at TEXT, result TEXT);
CREATE TABLE IF NOT EXISTS ch_tasks(id INTEGER PRIMARY KEY, channel_id INTEGER, title TEXT, due TEXT, why TEXT, link TEXT,
  created_by INTEGER, created_at TEXT, done_at TEXT, done_by INTEGER);
'''

# the menu of each kind of channel: (group, [(page, label)])
MENU = {
    'amazon': [('总览', [('ov', '店铺总览')]),
               ('销售与流量', [('biz', '业务报告'), ('terms', '搜索词'), ('comp', '竞品对比'), ('rank', '关键词排名')]),
               ('运营', [('ship', 'FBM 发货'), ('orders', '订单'), ('listing', '商品与 Listing'), ('inv', '库存与 FBA')]),
               ('定价与促销', [('price', '价格与利润'), ('promo', '促销与大促')]),
               ('广告', [('ads', '广告活动'), ('sterms', '广告搜索词与否词')]),
               ('评论', [('rev', '评论请求'), ('revs', '星级与差评')]),
               ('售后与健康', [('health', '账户健康'), ('returns', '退货'), ('atoz', 'A-to-z 与索赔')]),
               ('财务', [('profit', '利润'), ('settle', '结算与费用')]),
               ('控制', [('appr', '待批准'), ('todo', '人工待办'), ('sync', '数据来源与同步'), ('set', '设置')])],
    'website': [('总览', [('ov', '网站总览')]), ('运营', [('orders', '订单'), ('listing', '商品'), ('inv', '库存')]),
                ('增长', [('promo', '折扣')]), ('财务', [('profit', '利润')]), ('控制', [('todo', '人工待办'), ('set', '设置')])],
    'dist': [('总览', [('ov', '经销商总览')])],
}
KINDS = [('amazon', '亚马逊店铺'), ('website', '网站'), ('dist', '经销商')]
WH_PAGES = ('ship', 'orders')            # all the warehouse role may open

# pages whose data is not connected yet: what they will show, where it comes from, how often
SPEC = {
    'biz': ('按 ASIN：访问量、转化率、Buy Box 占有率、销量、销售额，和上周、上月比；自动判断是流量问题还是转化问题。', 'Reports API（销售与流量报表）', '每天'),
    'terms': ('顾客用哪些搜索词找到你、你的点击和购买份额、点击第一的商品。', 'Brand Analytics 报表（要品牌备案）', '每周'),
    'comp': ('你要盯的竞品 ASIN：价格及变化、类目排名、评论数、星级。', 'Catalog Items + Product Pricing API', '每天'),
    'rank': ('核心关键词下的自然排名和广告排名。', '亚马逊没有排名 API，要接第三方工具或读取搜索结果页', '每天'),
    'listing': ('标题、五点、图片数、A+、后台关键词是否完整；有没有被压制、缺属性。改文案先进待批准。', 'Listings Items API', '每天'),
    'inv': ('可售、在途、可卖天数、补货建议（和补货预警同一套数）；IPI、仓储额度、长期仓储费、超过 180 天的库存；入库货件。', 'FBA Inventory、Fulfillment Inbound、Reports API', '每小时 / 每周'),
    'price': ('现价、保本价、Buy Box 价、最低竞品价、价格过高警告、价格历史。改价先进待批准，低于保本价的不能批准。', 'Product Pricing、Product Fees API；成本来自进货批次', '每小时'),
    'promo': ('优惠券、Deal、Prime 专享折扣：资格、费用、带来的销量；大促报名日历。', 'Promotions API（目前只能读）+ 手动录入', '每天'),
    'ads': ('每个活动的日预算、花费、ACOS、ROAS、点击率、转化率、预算几点用完；预算改动记录；库存低时提醒暂停。', 'Ads API（要单独申请）', '每天'),
    'sterms': ('广告搜索词的点击、花费、订单、ACOS；建议加投或加否词。', 'Ads API 搜索词报告', '每天'),
    'rev': ('可以发 Request a Review 的订单（送达 5–30 天、没有退货、没有发过）。', 'Solicitations API', '每天'),
    'revs': ('星级趋势；差评按问题归类（尺寸、质量、包装、物流）。', '没有评论 API，要读取商品页', '每天'),
    'health': ('订单缺陷率、迟发率、有效追踪率、回复率；账户健康评级、政策警告。', '卖家绩效报表（每天请求一次，不是实时）；警告没有 API', '每天'),
    'returns': ('退货列表、退货率、按原因归类。授权退货和退款要去后台做，会放进人工待办。', '退货报表（一次最多 60 天）', '每天'),
    'atoz': ('A-to-z、拒付、SAFE-T 索赔和截止日。', '没有 API，放进人工待办', '—'),
    'profit': ('按 SKU：销量、销售额、平台费用、广告、落地成本、利润。', 'Finances API + 结算报告 + 进货批次成本', '每天'),
    'settle': ('每期销售、退款、佣金、FBA 费用、仓储费、广告扣款、到账；费用标准变化提醒。', '结算报告、Finances API', '每两周'),
}
CARRIERS = ['Canada Post', 'Purolator', 'UPS', 'FedEx', 'Canpar', 'DHL', 'Intelcom', 'USPS', 'Other']
OPEN = ('Pending', 'Unshipped', 'PartiallyShipped')      # still to go out (Pending = not paid yet: shown, not shipped)


def register(A):
    app, q, q1, ex, _ = A.app, A.q, A.q1, A.ex, A._
    from flask import request, redirect, render_template, abort, flash, session, g, url_for
    import amazon_api as AMZ
    import audit as _audit
    _audit.AREA.insert(0, ('/channels', '渠道'))

    # ---- role and rights: two new modules, chan (channel pages) and ship (FBM shipping desk), and the warehouse role ----
    A.PERM_MODS += [('chan', A.N_('渠道运营'), A.N_('亚马逊等渠道的数据、待批准、人工待办')), ('ship', A.N_('FBM 发货'), A.N_('自发货订单、面单、打包、确认发货'))]
    A.MOD_RANK.update(chan=6, ship=7)
    defaults = dict(super=(2, 2), admin=(2, 2), executive=(1, 1), finance=(1, 0), operator=(1, 2), buyer=(0, 0))
    for r, (c_, s_) in defaults.items():
        A.ROLE_PERMS.setdefault(r, {}).update(chan=c_, ship=s_)
    A.ROLES.insert(len(A.ROLES) - 2, ('warehouse', A.N_('仓库发货')))
    A.ROLE_DESC['warehouse'] = A.N_('只进 FBM 发货：看订单、打面单、打包、确认发货；看不到价格和其他页面')
    A.ROLE_PERMS['warehouse'] = dict(ops=0, inv=0, cost=0, fin=0, amz=0, users=0, chan=0, ship=2)
    A.STAFF_ROLES = tuple(A.STAFF_ROLES) + ('warehouse',)
    CHAN_EPS = {'ch_hub', 'ch_page', 'ch_add'}
    SHIP_EPS = {'ch_ship_home', 'ch_ship_print'}
    _wm = A.write_mod
    def write_mod(ep):
        if ep in SHIP_EPS: return 'ship'
        if ep == 'ch_page':
            try: return 'ship' if (request.view_args or {}).get('page') in WH_PAGES else 'chan'
            except RuntimeError: return 'chan'
        if ep in CHAN_EPS: return 'chan'
        return _wm(ep)
    A.write_mod = write_mod
    A.RO_PAGES |= CHAN_EPS

    @app.before_request
    def _warehouse_guard():
        """the warehouse role only reaches the shipping desk and its own account pages"""
        if not session.get('uid'): return
        u = A.me()
        if not u or u['role'] != 'warehouse': return
        ep = request.endpoint
        if ep in SHIP_EPS or ep in A.PERSONAL_EPS or ep in ('mfa_verify', 'pw_renew', 'set_lang', 'static'): return
        if ep == 'ch_page' and (request.view_args or {}).get('page') in WH_PAGES: return
        if request.method == 'POST': abort(403)
        return redirect('/channels/ship')

    _inited = set()
    def ensure():
        cid = A.cur_cid()
        if cid in _inited: return
        A.db().executescript(SCHEMA); A.db().commit(); _inited.add(cid)
        # an Amazon store with keys gets its channel; distributors always have one
        c = A.amz_get()
        if (c.get('sp') or c.get('sp_sandbox')) and not q1("SELECT id FROM ch_channels WHERE kind='amazon'"):
            co = A.mq1('SELECT name FROM companies WHERE id=?', cid)
            ex('INSERT INTO ch_channels(kind,name,created_at) VALUES(?,?,?)', 'amazon', 'Amazon · %s' % (co['name'] if co else ''), now())
        if not q1("SELECT id FROM ch_channels WHERE kind='dist'"):
            ex('INSERT INTO ch_channels(kind,name,created_at) VALUES(?,?,?)', 'dist', '经销商', now())

    def now(): return datetime.now().isoformat(timespec='seconds')
    def P(mod): return A.perm(mod)
    def chan(chid):
        c = q1('SELECT * FROM ch_channels WHERE id=?', chid)
        if not c: abort(404)
        return c
    def env(): return A.amz_env()
    def cset(k, default=''):
        r = q1('SELECT v FROM settings WHERE k=?', 'ch_' + k)
        return r['v'] if r else default
    def cput(k, v): ex('INSERT OR REPLACE INTO settings(k,v) VALUES(?,?)', 'ch_' + k, str(v))

    def counts(chid=None):
        w, a = ('WHERE channel_id=?', [chid]) if chid else ('', [])
        props = q1("SELECT COUNT(*) n FROM ch_props %s %s status='open'" % (w, 'AND' if w else 'WHERE'), *a)['n']
        tasks = q1("SELECT COUNT(*) n FROM ch_tasks %s %s done_at IS NULL" % (w, 'AND' if w else 'WHERE'), *a)['n']
        ships = q1("SELECT COUNT(*) n FROM ch_orders %s %s env=? AND status IN ('Unshipped','PartiallyShipped') AND COALESCE(confirm_status,'')<>'done'"
                   % (w, 'AND' if w else 'WHERE'), *(a + [env()]))['n']
        return dict(props=props, tasks=tasks, ships=ships)

    # ---------------- Amazon FBM orders ----------------
    def items_of(o):
        try: return json.loads(o['items'] or '[]')
        except ValueError: return []

    def sync(chid):
        """pull the store's FBM orders of the last week; returns the ids seen for the first time"""
        c = A.amz_get(); cred = A.amz_sp(c)
        if not cred.get('client_id') or not cred.get('refresh_token'): raise RuntimeError(_('还没有连接亚马逊卖家账号（SP-API）。'))
        e = 'sandbox' if cred.get('sandbox') else 'prod'
        markets = [m[0] for m in (cred.get('markets') or [])]
        new = []
        sku_name = {r['sku']: r['name'] for r in q('SELECT sku, name FROM products')}
        for o in AMZ.sp_mfn_orders(cred, markets):
            oid = o.get('AmazonOrderId')
            if not oid or (o.get('FulfillmentChannel') not in (None, 'MFN')): continue
            ad = o.get('ShippingAddress') or {}
            tot = o.get('OrderTotal') or {}
            row = q1('SELECT * FROM ch_orders WHERE channel_id=? AND env=? AND order_id=?', chid, e, oid)
            items = items_of(row) if row else []
            if not items:
                try:
                    items = [dict(id=i.get('OrderItemId'), sku=i.get('SellerSKU') or '', asin=i.get('ASIN') or '', qty=int(i.get('QuantityOrdered') or 0),
                                  title=sku_name.get(i.get('SellerSKU') or '') or (i.get('Title') or '')[:80]) for i in AMZ.sp_order_items(cred, oid)]
                except Exception as e_:
                    app.logger.warning('order items %s: %s', oid, e_)
            vals = (o.get('OrderStatus') or '', o.get('MarketplaceId') or '', (o.get('PurchaseDate') or '')[:16], (o.get('LatestShipDate') or '')[:16],
                    ad.get('City') or '', ad.get('StateOrRegion') or '', ad.get('PostalCode') or '', ad.get('CountryCode') or '',
                    float(tot['Amount']) if tot.get('Amount') else None, tot.get('CurrencyCode') or '', json.dumps(items), now())
            if row:
                ex('UPDATE ch_orders SET status=?,market=?,purchased_at=?,ship_by=?,city=?,region=?,postal=?,country=?,total=?,currency=?,items=?,synced_at=? WHERE id=?',
                   *vals, row['id'])
            else:
                ex('INSERT INTO ch_orders(status,market,purchased_at,ship_by,city,region,postal,country,total,currency,items,synced_at,channel_id,env,order_id,first_seen) '
                   'VALUES(?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)', *vals, chid, e, oid, now())
                if o.get('OrderStatus') in OPEN: new.append(oid)
        cput('last_sync_%d' % chid, now()); cput('last_err_%d' % chid, '')
        if new and e == 'prod': tell_warehouse(chid, new)          # Amazon's sandbox sample orders are not real: nobody is told
        return new

    def tell_warehouse(chid, new):
        """new FBM orders: tell the people who ship them, each in their own language"""
        cid = A.cur_cid()
        users = [u for u in A.mq('SELECT u.* FROM users u JOIN memberships m ON m.user_id=u.id WHERE m.company_id=?', cid)
                 if u['role'] == 'warehouse' or (cset('notify_admins', '1') == '1' and u['role'] == 'admin')]
        if not users: return
        n = len(new)
        A.NT.deliver_async(users, {'zh': '新 FBM 订单（%d）' % n, 'en': 'New FBM orders (%d)' % n, 'fr': 'Nouvelles commandes FBM (%d)' % n},
                           lambda lg: '\n'.join(new[:20]) + '\n\n' + {'zh': '在“FBM 发货”里打面单、打包、确认发货。', 'en': 'Print labels, pack and confirm shipment on the FBM shipping page.',
                                                                     'fr': 'Imprimez les étiquettes, emballez et confirmez l’expédition sur la page Expédition FBM.'}[lg],
                           A.BASE_URL + '/channels/%d/ship' % chid)

    def confirm(o):
        """send one order's shipment confirmation to Amazon; stops on any refusal and keeps Amazon's words"""
        c = A.amz_get(); cred = A.amz_sp(c)
        items = [(i['id'], i['qty']) for i in items_of(o) if i.get('id') and i.get('qty')]
        try:
            if not items: raise RuntimeError(_('这个订单没有商品明细，先同步一次。'))
            AMZ.sp_confirm_shipment(cred, o['order_id'], o['market'] or 'A2EUQ1WTGCTBG2', items, o['carrier'], o['tracking'],
                                    datetime.now().astimezone().isoformat(timespec='seconds'))
            ex("UPDATE ch_orders SET confirm_status='done', confirm_at=?, confirm_err=NULL WHERE id=?", now(), o['id'])
            return True, ''
        except Exception as e_:
            ex("UPDATE ch_orders SET confirm_status='error', confirm_err=? WHERE id=?", str(e_)[:300], o['id'])
            return False, str(e_)[:300]

    def propose_confirm(chid, o):
        checks = [['订单属于这个店铺', int(o['channel_id'] == chid)], ['有承运商和运单号', int(bool(o['carrier'] and o['tracking']))], ['已打包', int(bool(o['packed_at']))]]
        ok = all(c_[1] for c_ in checks)
        ex('INSERT INTO ch_props(channel_id,kind,risk,title,why,ref,payload,checks,status,created_by,created_at) VALUES(?,?,?,?,?,?,?,?,?,?,?)',
           chid, 'confirm_ship', 'low', '确认发货：%s' % o['order_id'], '%s %s' % (o['carrier'] or '', o['tracking'] or ''), str(o['id']), '{}',
           json.dumps(checks, ensure_ascii=False), 'open' if ok else 'blocked', session.get('uid'), now())
        ex("UPDATE ch_orders SET confirm_status='pending' WHERE id=?", o['id'])

    # ---------------- pages ----------------
    @app.route('/channels', methods=['GET', 'POST'])
    def ch_hub():
        ensure()
        if P('chan') < 1: abort(403)
        rows = []
        for c in q('SELECT * FROM ch_channels WHERE active=1 ORDER BY id'):
            rows.append(dict(c=c, n=counts(c['id'])))
        return render_template('channels_hub.html', rows=rows, n=counts(), env=env(), KINDS=dict(KINDS),
                               props=q("SELECT p.*, c.name cname FROM ch_props p JOIN ch_channels c ON c.id=p.channel_id WHERE p.status='open' ORDER BY p.id DESC LIMIT 20"),
                               tasks=q("SELECT t.*, c.name cname FROM ch_tasks t JOIN ch_channels c ON c.id=t.channel_id WHERE t.done_at IS NULL ORDER BY COALESCE(t.due,'9999'), t.id"))

    @app.route('/channels/add', methods=['POST'])
    def ch_add():
        ensure()
        k = request.form.get('kind'); nm = (request.form.get('name') or '').strip()[:80]
        if k != 'website' or not nm: abort(400)          # Amazon stores come from their keys, distributors exist already
        ex('INSERT INTO ch_channels(kind,name,created_at) VALUES(?,?,?)', k, nm, now())
        return redirect('/channels')

    @app.route('/channels/ship')
    def ch_ship_home():
        ensure()
        if P('ship') < 1: abort(403)
        c = q1("SELECT id FROM ch_channels WHERE kind='amazon' AND active=1 ORDER BY id")
        if not c: return render_template('channel.html', c=None, page='ship', menu=[], nothing=True, **base_ctx())
        return redirect('/channels/%d/ship' % c['id'])

    def base_ctx():
        return dict(env=env(), SPEC=SPEC, CARRIERS=CARRIERS, wh=A.me()['role'] == 'warehouse')

    @app.route('/channels/<int:chid>/<page>', methods=['GET', 'POST'])
    def ch_page(chid, page):
        ensure(); c = chan(chid)
        wh = A.me()['role'] == 'warehouse'
        menu = [('仓库发货', [('ship', 'FBM 发货'), ('orders', '订单')])] if wh else MENU.get(c['kind'], MENU['dist'])
        if page not in [p for _g, items in menu for p, _l in items]: abort(404)
        need = 'ship' if page in WH_PAGES else 'chan'
        if P(need) < 1: abort(403)
        if c['kind'] == 'dist': return redirect('/porders')
        if request.method == 'POST':
            if P(need) < 2: abort(403)
            msg = post(c, page)
            if msg: flash(msg)
            return redirect(request.path + ('#' + request.form.get('back') if request.form.get('back') else ''))
        ctx = dict(c=c, page=page, menu=menu, n=counts(chid), **base_ctx())
        e = env()
        if page in ('ship', 'orders', 'ov'):
            os_ = [dict(r) for r in q('SELECT * FROM ch_orders WHERE channel_id=? AND env=? ORDER BY COALESCE(ship_by,purchased_at), id', chid, e)]
            for o in os_: o['it'] = items_of(o)
            todo_ = [o for o in os_ if o['status'] in ('Unshipped', 'PartiallyShipped') and o['confirm_status'] != 'done']
            pick = {}
            for o in todo_:
                for i in o['it']:
                    k = i.get('sku') or i.get('asin')
                    pick.setdefault(k, [i.get('title') or '', 0]); pick[k][1] += i.get('qty') or 0
            today = date.today().isoformat()
            ctx.update(todo=todo_, pick=sorted(pick.items()), all_orders=list(reversed(os_))[:200], today=today,
                       late=[o for o in todo_ if o['ship_by'] and o['ship_by'][:10] < today], due_today=[o for o in todo_ if (o['ship_by'] or '')[:10] == today],
                       pending=[o for o in os_ if o['status'] == 'Pending'],
                       last_sync=cset('last_sync_%d' % chid), last_err=cset('last_err_%d' % chid), fin=A.can_fin())
        if page == 'appr':
            ctx['props'] = [dict(r) for r in q('SELECT * FROM ch_props WHERE channel_id=? ORDER BY CASE status WHEN \'open\' THEN 0 ELSE 1 END, id DESC LIMIT 100', chid)]
            for p in ctx['props']:
                try: p['ck'] = json.loads(p['checks'] or '[]')
                except ValueError: p['ck'] = []
                p['ref_order'] = p['title'].split('：')[-1]
        if page == 'todo':
            ctx['tasks'] = q('SELECT * FROM ch_tasks WHERE channel_id=? ORDER BY done_at IS NOT NULL, COALESCE(due,\'9999\'), id', chid)
        if page in ('set', 'sync'):
            ctx.update(auto_low=cset('auto_low', '0') == '1', notify_admins=cset('notify_admins', '1') == '1',
                       last_sync=cset('last_sync_%d' % chid), last_err=cset('last_err_%d' % chid), amz=A.amz_get(), ship_users=A.mq(
                           "SELECT u.* FROM users u JOIN memberships m ON m.user_id=u.id WHERE m.company_id=? AND u.role='warehouse'", A.cur_cid()))
        return render_template('channel.html', **ctx)

    def post(c, page):
        f = request.form; act = f.get('act'); chid = c['id']
        def order(oid_):
            o = q1('SELECT * FROM ch_orders WHERE id=? AND channel_id=?', oid_, chid)
            if not o: abort(404)
            return o
        if act == 'sync':
            try:
                new = sync(chid)
                return _('同步完成，新订单 {n} 个。').format(n=len(new))
            except Exception as e_:
                cput('last_err_%d' % chid, str(e_)[:300])
                return _('同步没有成功：{e}').format(e=str(e_)[:200])
        if act == 'labels':          # labels for every open order printed by hand (Seller Central Buy Shipping or the carrier's site)
            ids = [int(x) for x in f.getlist('oid') if x.isdigit()]
            for o in q("SELECT * FROM ch_orders WHERE channel_id=? AND env=? AND status IN ('Unshipped','PartiallyShipped') AND label_at IS NULL", chid, env()):
                if not ids or o['id'] in ids: ex('UPDATE ch_orders SET label_at=?, label_by=? WHERE id=?', now(), session.get('uid'), o['id'])
            return _('已标记面单已打。')
        if act == 'pack':
            o = order(int(f.get('id', 0)))
            ex('UPDATE ch_orders SET packed_at=?, packed_by=? WHERE id=?', now(), session.get('uid'), o['id'])
            return None
        if act == 'unpack':
            o = order(int(f.get('id', 0)))
            if o['confirm_status'] == 'done': abort(400)
            ex('UPDATE ch_orders SET packed_at=NULL, packed_by=NULL WHERE id=?', o['id'])
            return None
        if act == 'track':          # one order, or pasted lines: order-id carrier tracking
            n = 0
            if f.get('id'):
                o = order(int(f.get('id')))
                cr = f.get('carrier') if f.get('carrier') in CARRIERS else 'Other'
                ex('UPDATE ch_orders SET carrier=?, tracking=? WHERE id=?', cr, (f.get('tracking') or '').strip()[:60], o['id']); n = 1
            bad = []
            for line in (f.get('bulk') or '').splitlines():
                parts = [p for p in re.split(r'[\s,;\t]+', line.strip()) if p]
                if len(parts) < 2: continue
                oid_, trk = parts[0], parts[-1]
                cr = next((x for x in CARRIERS if x.lower().replace(' ', '') in ''.join(parts[1:-1]).lower().replace(' ', '')), 'Other') if len(parts) > 2 else 'Canada Post'
                o = q1('SELECT * FROM ch_orders WHERE channel_id=? AND env=? AND order_id=?', chid, env(), oid_)
                if not o: bad.append(oid_); continue
                ex('UPDATE ch_orders SET carrier=?, tracking=? WHERE id=?', cr, trk[:60], o['id']); n += 1
            return _('已填运单号 {n} 个。').format(n=n) + (' ' + _('找不到这些订单：') + ', '.join(bad[:10]) if bad else '')
        if act == 'confirm':        # every packed order with a tracking number: straight to Amazon if low-risk changes go through, else a proposal
            auto = cset('auto_low', '0') == '1'
            done = err = prop = 0
            for o in q("SELECT * FROM ch_orders WHERE channel_id=? AND env=? AND status IN ('Unshipped','PartiallyShipped') AND packed_at IS NOT NULL "
                       "AND tracking IS NOT NULL AND tracking<>'' AND COALESCE(confirm_status,'') IN ('','error')", chid, env()):
                if auto:
                    ok, _m = confirm(o); done += ok; err += (not ok)
                else:
                    propose_confirm(chid, o); prop += 1
            if auto: return _('已确认发货 {n} 个；没成功 {e} 个（原因写在订单上）。').format(n=done, e=err)
            return _('已放进待批准 {n} 个。').format(n=prop)
        if act in ('approve', 'reject') and page == 'appr':
            if A.me()['role'] not in ('admin', 'super') and P('chan') < 2: abort(403)
            p = q1("SELECT * FROM ch_props WHERE id=? AND channel_id=? AND status='open'", int(f.get('id', 0)), chid)
            if not p: abort(404)
            if act == 'reject':
                ex("UPDATE ch_props SET status='rejected', decided_by=?, decided_at=? WHERE id=?", session.get('uid'), now(), p['id'])
                if p['kind'] == 'confirm_ship': ex("UPDATE ch_orders SET confirm_status='' WHERE id=?", int(p['ref']))
                return _('已拒绝。')
            if p['kind'] == 'confirm_ship':
                ok, m = confirm(order(int(p['ref'])))
                ex('UPDATE ch_props SET status=?, decided_by=?, decided_at=?, result=? WHERE id=?', 'done' if ok else 'failed', session.get('uid'), now(),
                   _('亚马逊已收到发货确认。') if ok else m, p['id'])
                return _('已执行。') if ok else _('亚马逊没有接受：{e}').format(e=m)
            abort(400)
        if act == 'task_add' and page == 'todo':
            t = (f.get('title') or '').strip()[:200]
            if not t: return _('请写清要做的事。')
            due = f.get('due') if re.match(r'^\d{4}-\d{2}-\d{2}$', f.get('due') or '') else None
            ex('INSERT INTO ch_tasks(channel_id,title,due,why,link,created_by,created_at) VALUES(?,?,?,?,?,?,?)', chid, t, due,
               (f.get('why') or '').strip()[:200], 'https://sellercentral.amazon.ca', session.get('uid'), now())
            return None
        if act == 'task_done' and page == 'todo':
            ex('UPDATE ch_tasks SET done_at=?, done_by=? WHERE id=? AND channel_id=?', now(), session.get('uid'), int(f.get('id', 0)), chid)
            return None
        if act == 'settings' and page == 'set':
            if A.me()['role'] not in ('admin', 'super'): abort(403)
            cput('auto_low', '1' if f.get('auto_low') else '0'); cput('notify_admins', '1' if f.get('notify_admins') else '0')
            return _('已保存。')
        abort(400)

    @app.route('/channels/<int:chid>/ship/print')
    def ch_ship_print(chid):
        """pick list or packing slips for every open order, to print"""
        ensure(); c = chan(chid)
        if P('ship') < 1: abort(403)
        kind = 'slip' if request.args.get('k') == 'slip' else 'pick'
        os_ = [dict(o) for o in q("SELECT * FROM ch_orders WHERE channel_id=? AND env=? AND status IN ('Unshipped','PartiallyShipped') AND COALESCE(confirm_status,'')<>'done' "
                            "ORDER BY ship_by, id", chid, env())]
        for o in os_: o['it'] = items_of(o)
        pick = {}
        for o in os_:
            for i in o['it']:
                k = i.get('sku') or i.get('asin'); pick.setdefault(k, [i.get('title') or '', 0, []]); pick[k][1] += i.get('qty') or 0; pick[k][2].append(o['order_id'])
        return render_template('channel_print.html', c=c, kind=kind, orders=os_, pick=sorted(pick.items()), at=now()[:16].replace('T', ' '))

    # ---- every 5 minutes: FBM orders of each company whose channel is on ----
    def _loop():
        import time as _t, os
        _t.sleep(90)
        while True:
            try:
                m = A._raw(A.MASTER)
                slot = datetime.now().strftime('%Y%m%d%H') + '%02d' % (datetime.now().minute // 5 * 5)
                mine = []
                for r in m.execute('SELECT id FROM companies').fetchall():
                    if m.execute('INSERT OR IGNORE INTO settings(k,v) VALUES(?,?)', ('chsync:%s:%s' % (r['id'], slot), date.today().isoformat())).rowcount == 1: mine.append(r['id'])
                m.execute("DELETE FROM settings WHERE k LIKE 'chsync:%' AND v < ?", (date.today().isoformat(),))
                m.commit(); m.close()
                for cid in mine:
                    if not A.dbx.exists(A.comp_path(cid)): continue
                    with app.test_request_context('/channels'):
                        g.cid = cid
                        try:
                            A.db().executescript(SCHEMA)
                            ac = A.amz_get(); cred = A.amz_sp(ac)
                            if not (cred.get('client_id') and cred.get('refresh_token')): continue
                            for ch in q("SELECT id FROM ch_channels WHERE kind='amazon' AND active=1"):
                                try: sync(ch['id'])
                                except Exception as e_: cput('last_err_%d' % ch['id'], str(e_)[:300])
                        except Exception as e_: app.logger.warning('channel sync %s: %s', cid, e_)
            except Exception as e_: app.logger.warning('channel loop: %s', e_)
            _t.sleep(300)
    import os as _os
    if _os.environ.get('PORTAL_CHSYNC', '1') == '1':
        import threading
        threading.Thread(target=_loop, daemon=True).start()
