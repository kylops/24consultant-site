"""Channels (渠道): every place we sell — each Amazon store, each website, distributors — with the same layout per kind of channel.
An Amazon store is one company in the portal (its keys live in that company's settings), so stores never mix.

What works today:
  - FBM shipping desk for the warehouse: Amazon orders we ship ourselves come in every 6 hours (or at once with 立即同步); the warehouse is told about new
    ones; in the evening labels are printed for all of them (with a pick list and packing slips); in the morning each parcel is packed
    and checked; then the tracking numbers go back to Amazon as a shipment confirmation.
  - Approval queue: changes that reach Amazon are proposals first; low-risk ones (shipment confirmations) can be set to go through
    without waiting. A refusal from Amazon stops and is kept word for word, never retried with other values.
  - Manual to-dos: things Amazon has no API for (buyer messages, refunds, A-to-z, account verification).
  - Every other page of the channel says what it will show and where the data will come from, until that data is connected.
A new role, warehouse (仓库发货), sees only the shipping desk and orders: no prices, costs or other pages.

Best Buy Canada (Mirakl seller API, one API key kept encrypted in the company's settings):
  - orders every 6 hours (or at once); new ones wait for acceptance (Best Buy asks the shop to accept each order), optionally accepted on their own
    when every line is mapped to a product with enough stock; then the same shipping desk as Amazon FBM (labels, packing, tracking);
    tracking + shipped go back to Best Buy; stock leaves the chosen warehouse when the order is confirmed shipped.
  - offers and stock: each Best Buy offer mapped to a portal product; the quantity to show on Best Buy is local stock minus a safety
    stock; pushing it is a proposal (or goes straight through if set); price changes are always for the owner to approve.
  - the recipient's name, street and phone are kept sealed (encrypted) only while the order needs shipping, and erased
    30 days after it has shipped or been cancelled (Amazon's data protection rules)."""
import json, re
from datetime import datetime, date, timedelta

OSZ = {'Pending': '待付款', 'Unshipped': '待发货', 'PartiallyShipped': '部分发货', 'Shipped': '已发货', 'Canceled': '已取消',
       'Unfulfillable': '无法配送', 'InvoiceUnconfirmed': '发票待确认', 'PendingAvailability': '预售'}
SVZ = {'Expedited': '加急', 'Standard': '标准', 'NextDay': '次日达', 'SameDay': '当日达', 'SecondDay': '两日达', 'Scheduled': '预约配送', 'FreeEconomy': '经济免运费', 'Priority': '优先'}

SCHEMA = '''
CREATE TABLE IF NOT EXISTS ch_channels(id INTEGER PRIMARY KEY, kind TEXT, name TEXT, active INTEGER DEFAULT 1, created_at TEXT);
CREATE TABLE IF NOT EXISTS ch_orders(id INTEGER PRIMARY KEY, channel_id INTEGER, env TEXT, order_id TEXT, status TEXT, market TEXT,
  purchased_at TEXT, ship_by TEXT, city TEXT, region TEXT, postal TEXT, country TEXT, total REAL, currency TEXT, items TEXT,
  first_seen TEXT, synced_at TEXT, label_at TEXT, label_by INTEGER, packed_at TEXT, packed_by INTEGER, carrier TEXT, tracking TEXT,
  confirm_status TEXT, confirm_at TEXT, confirm_err TEXT, UNIQUE(channel_id, env, order_id));
CREATE TABLE IF NOT EXISTS ch_props(id INTEGER PRIMARY KEY, channel_id INTEGER, kind TEXT, risk TEXT, title TEXT, why TEXT, ref TEXT,
  payload TEXT, checks TEXT, status TEXT, created_by INTEGER, created_at TEXT, decided_by INTEGER, decided_at TEXT, result TEXT);
CREATE TABLE IF NOT EXISTS bb_offers(id INTEGER PRIMARY KEY, channel_id INTEGER, env TEXT, offer_sku TEXT, product_sku TEXT, upc TEXT, title TEXT,
  price REAL, disc_price REAL, qty INTEGER, active INTEGER, state TEXT, product_id INTEGER, safety INTEGER, pushed_qty INTEGER, pushed_at TEXT,
  synced_at TEXT, UNIQUE(channel_id, env, offer_sku));
CREATE TABLE IF NOT EXISTS ch_jobs(id INTEGER PRIMARY KEY, channel_id INTEGER, env TEXT, kind TEXT, ref TEXT, status TEXT, detail TEXT,
  created_by INTEGER, created_at TEXT, checked_at TEXT);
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
               ('财务', [('rep', '财报'), ('profit', '利润与交易明细'), ('settle', '结算与费用')]),
               ('控制', [('appr', '待批准'), ('todo', '人工待办'), ('sync', '数据来源与同步'), ('api', 'API 连接'), ('set', '设置')])],
    'website': [('总览', [('ov', '网站总览')]), ('运营', [('orders', '订单'), ('listing', '商品'), ('inv', '库存')]),
                ('增长', [('promo', '折扣')]), ('财务', [('rep', '财报')]), ('控制', [('todo', '人工待办')])],
    'market': [('总览', [('ov', '渠道总览')]), ('财务', [('rep', '财报')]), ('控制', [('todo', '人工待办')])],
    'retail': [('总览', [('ov', '渠道总览')]), ('财务', [('rep', '财报')]), ('控制', [('todo', '人工待办')])],
    'dist': [('总览', [('ov', '经销商总览')])],
    'bestbuy': [('总览', [('ov', 'Best Buy 总览')]),
                ('运营', [('ship', '发货'), ('orders', '订单'), ('offers', '报价与库存')]),
                ('售后', [('bbret', '退货与事件'), ('bbmsg', '消息')]),
                ('财务', [('rep', '财报'), ('bbfin', '结算与利润')]),
                ('控制', [('appr', '待批准'), ('todo', '人工待办'), ('sync', '数据来源与同步'), ('set', '设置')])],
}
KINDS = [('amazon', '亚马逊店铺'), ('bestbuy', 'Best Buy'), ('market', '线上平台'), ('website', '网站'), ('retail', '零售商'), ('dist', '经销商')]
SHIP_KINDS = ('amazon', 'bestbuy')
# Common Canadian sales channels shown on the hub; ones not connected yet can be added from there.
# how: api = synced by the portal, edi = retailer EDI (orders through an EDI provider), manual = orders entered / imported as CSV
CATALOG = [
    ('online', 'amazon', 'Amazon.ca', 'api', '加拿大最大的线上平台。FBA 和自发货（FBM）订单、费用、结算都可以自动同步。', '/amazon/connect'),
    ('online', 'bestbuy', 'Best Buy Marketplace', 'api', 'Best Buy 加拿大的第三方卖家平台（Mirakl）。订单、接单、发货回传、库存都可以自动同步。', '#bestbuy'),
    ('online', 'market', 'Walmart.ca Marketplace', 'api', 'Walmart 加拿大的第三方卖家平台，有卖家 API。先添加，订单可以先用 CSV 导入，API 按项目接入。', ''),
    ('online', 'market', 'Canadian Tire Marketplace', 'api', 'Canadian Tire 的线上第三方卖家平台。先添加，订单可以先用 CSV 导入，API 按项目接入。', ''),
    ('online', 'market', 'Wayfair.ca', 'api', '家居类线上零售，按供应商（drop ship）合作。先添加，订单可以先用 CSV 导入。', ''),
    ('online', 'market', 'eBay.ca', 'api', '线上平台，有卖家 API。先添加，订单可以先用 CSV 导入。', ''),
    ('online', 'market', 'Etsy', 'api', '手工和设计类商品的线上平台，有卖家 API。先添加，订单可以先用 CSV 导入。', ''),
    ('own', 'website', 'Shopify 网站', 'api', '自己的 Shopify 店铺（比如 elpheco.ca）。订单、库存可以按项目接入。', ''),
    ('own', 'website', 'WooCommerce 网站', 'api', '自己的 WordPress / WooCommerce 店铺。订单、库存可以按项目接入。', ''),
    ('retail', 'retail', 'Costco Canada', 'edi', '大型会员制零售商，按供应商合作，订单和发票一般通过 EDI。先添加，订单可以手动录入或导入。', ''),
    ('retail', 'retail', 'Walmart Canada（门店）', 'edi', 'Walmart 门店供货，按供应商合作，订单一般通过 EDI。先添加，订单可以手动录入或导入。', ''),
    ('retail', 'retail', 'Canadian Tire（门店）', 'edi', 'Canadian Tire 门店供货，按供应商合作，订单一般通过 EDI。先添加，订单可以手动录入或导入。', ''),
    ('retail', 'retail', 'Home Depot Canada', 'edi', '家装零售商，按供应商合作，订单一般通过 EDI。先添加，订单可以手动录入或导入。', ''),
    ('retail', 'retail', 'RONA / Lowe’s', 'edi', '家装零售商，按供应商合作。先添加，订单可以手动录入或导入。', ''),
    ('retail', 'retail', 'Staples Canada', 'edi', '办公用品零售商，按供应商合作。先添加，订单可以手动录入或导入。', ''),
    ('retail', 'retail', 'London Drugs', 'edi', '西部加拿大的连锁零售商，按供应商合作。先添加，订单可以手动录入或导入。', ''),
    ('retail', 'retail', 'Giant Tiger', 'edi', '折扣连锁零售商，按供应商合作。先添加，订单可以手动录入或导入。', ''),
]
CAT_GROUPS = [('online', '线上平台'), ('own', '自有网站'), ('retail', '零售商（门店供货）')]
HOW = {'api': 'API 自动同步', 'edi': 'EDI / 手动', 'manual': '手动 / CSV'}
     # channels whose orders we ship ourselves from the shipping desk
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
    'bbret': ('Best Buy 退货、事件（买家投诉、未收到货）和截止日，自动进人工待办；退款要店主批准。', 'Mirakl RT11 退货、OR62 事件（第 3 期）', '每小时'),
    'bbmsg': ('买家和 Best Buy 运营的对话，按订单归类；回复草稿先进待批准。', 'Mirakl M11 / M12 消息（第 3 期）', '每 15 分钟'),
    'bbfin': ('每期销售、佣金、运费、退款、到账；按 SKU 的利润（成本来自进货批次）。', 'Mirakl IV01 账单、TL02 交易明细（第 3 期）', '每天'),
    'settle': ('每期销售、退款、佣金、FBA 费用、仓储费、广告扣款、到账；费用标准变化提醒。', '结算报告、Finances API', '每两周'),
}
CARRIERS = ['Canada Post', 'Purolator', 'UPS', 'FedEx', 'Canpar', 'DHL', 'Intelcom', 'USPS', 'Other']
OPEN = ('Pending', 'Unshipped', 'PartiallyShipped')      # still to go out (Pending = not paid yet: shown, not shipped)


def register(A):
    app, q, q1, ex, _ = A.app, A.q, A.q1, A.ex, A._
    from flask import request, redirect, render_template, abort, flash, session, g, url_for
    import amazon_api as AMZ
    import bestbuy_api as BB
    if 'bestbuy' not in dict(A.CHANNELS): A.CHANNELS.insert(2, ('bestbuy', A.N_('Best Buy')))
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
    CHAN_EPS = {'ch_hub', 'ch_page', 'ch_add', 'ch_bb_add'}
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

    @app.route('/channels/<int:chid>/sync', methods=['POST'])
    def ch_sync_now(chid):
        """立即同步 from any channel page: pull this channel's orders (and Best Buy offers) now, then back to the same page"""
        ensure(); c = chan(chid)
        if P('chan') < 1 and P('ship') < 1: abort(403)
        try:
            if c['kind'] == 'bestbuy':
                new = bb_sync(chid)
                try: bb_hourly(chid)
                except Exception as e_: app.logger.warning('bestbuy now %s: %s', chid, e_)
            elif c['kind'] == 'amazon': new = sync(chid)
            else: new = []
            flash(_('同步完成，新订单 {n} 个。').format(n=len(new)))
        except Exception as e_:
            cput('last_err_%d' % chid, str(e_)[:300]); flash(_('同步没有成功：{e}').format(e=str(e_)[:200]))
        back = request.form.get('next') or '/channels/%d/ov' % chid
        return redirect(back if back.startswith('/channels/') else '/channels/%d/ov' % chid)

    @app.template_filter('loct')
    def loct(v):
        """a UTC time from Amazon / Best Buy ('2026-12-12T16:22') shown in Eastern time (Toronto / Montréal)"""
        if not v: return ''
        try:
            from zoneinfo import ZoneInfo
            wds = {'en': ('Mon', 'Tue', 'Wed', 'Thu', 'Fri', 'Sat', 'Sun'), 'fr': ('lun', 'mar', 'mer', 'jeu', 'ven', 'sam', 'dim')}.get(
                A.cur_lang(), ('周一', '周二', '周三', '周四', '周五', '周六', '周日'))
            if len(v) <= 10: return '%s %s' % (v, wds[date.fromisoformat(v).weekday()])       # a date alone: no time zone to change
            d = datetime.fromisoformat(v[:16]).replace(tzinfo=ZoneInfo('UTC')).astimezone(ZoneInfo('America/Toronto'))
            wd = wds[d.weekday()]
            return '%s %s %s' % (d.strftime('%Y-%m-%d'), wd, d.strftime('%H:%M'))
        except Exception: return v.replace('T', ' ')

    @app.context_processor
    def _nav_channels():
        """each channel that is switched on gets its own line in the side menu; nav_on marks the one being looked at"""
        out, on = [], None
        try:
            if session.get('uid') and session.get('cid') and P('chan') >= 1:
                ensure()
                chs = q("SELECT * FROM ch_channels WHERE active=1 ORDER BY CASE kind WHEN 'dist' THEN 1 ELSE 0 END, id")
                for c_ in chs:
                    k_ = 'chx%d' % c_['id']
                    if c_['kind'] == 'dist': out.append(('/porders', 'users', '经销商', (k_, 'porders', 'porder_view')))
                    else: out.append(('/channels/%d/ov' % c_['id'], 'tag', c_['name'], (k_,)))
                m_ = re.match(r'/channels/(\d+)/', request.path)
                if m_: on = 'chx' + m_.group(1)
                elif request.endpoint == 'profit':
                    a_ = next((c_ for c_ in chs if c_['kind'] == 'amazon'), None)
                    if a_: on = 'chx%d' % a_['id']
        except Exception: out = []
        return dict(nav_chs=out, nav_on=on)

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
        have = {r['name'] for r in q('PRAGMA table_info(ch_orders)')}
        for col, typ in (('pstate', 'TEXT'), ('stock_at', 'TEXT'), ('accept_status', 'TEXT'), ('accept_err', 'TEXT'), ('pii', 'TEXT'), ('deliver_by', 'TEXT'), ('meta', 'TEXT'), ('note', 'TEXT')):
            if col not in have: A.db().execute('ALTER TABLE ch_orders ADD COLUMN %s %s' % (col, typ))
        A.db().commit()
        if bb_get().get('key') and not q1("SELECT id FROM ch_channels WHERE kind='bestbuy'"):
            ex('INSERT INTO ch_channels(kind,name,created_at) VALUES(?,?,?)', 'bestbuy', 'Best Buy · %s' % (bb_get().get('shop_name') or ''), now())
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

    def bb_get():
        r = q1("SELECT v FROM settings WHERE k='bestbuy_cred'")
        return A.open_data(r['v']) if r else {}
    def bb_put(d): ex("INSERT OR REPLACE INTO settings(k,v) VALUES('bestbuy_cred',?)", A.seal_data(d))
    def cenv(c):
        """orders of each channel are kept per environment: Amazon production / sandbox, Best Buy live / test"""
        if c['kind'] == 'bestbuy': return 'bb_' + (bb_get().get('mode') or 'prod')
        return env()
    def pname(c): return 'Best Buy' if c['kind'] == 'bestbuy' else '亚马逊'

    def counts(chid=None):
        if chid is None:
            out = dict(props=0, tasks=0, ships=0, accept=0)
            for c_ in q('SELECT * FROM ch_channels WHERE active=1'):
                for k_, v_ in counts(c_['id']).items(): out[k_] += v_
            return out
        c_ = q1('SELECT * FROM ch_channels WHERE id=?', chid)
        e_ = cenv(c_) if c_ else env()
        props = q1("SELECT COUNT(*) n FROM ch_props WHERE channel_id=? AND status='open'", chid)['n']
        tasks = q1("SELECT COUNT(*) n FROM ch_tasks WHERE channel_id=? AND done_at IS NULL", chid)['n']
        ships = q1("SELECT COUNT(*) n FROM ch_orders WHERE channel_id=? AND env=? AND status IN ('Unshipped','PartiallyShipped') AND COALESCE(confirm_status,'')<>'done'", chid, e_)['n']
        acc = q1("SELECT COUNT(*) n FROM ch_orders WHERE channel_id=? AND env=? AND status='ToAccept'", chid, e_)['n']
        return dict(props=props, tasks=tasks, ships=ships + acc, accept=acc)

    # ---------------- Amazon FBM orders ----------------
    def put_pii(chid, e, oid, pii, deliver_by):
        """keep the recipient sealed with the order (only what is needed to ship), and Amazon's latest delivery date"""
        if pii and any(pii.values()):
            ex('UPDATE ch_orders SET pii=? WHERE channel_id=? AND env=? AND order_id=?', A.pii_seal(pii), chid, e, oid)
        if deliver_by: ex('UPDATE ch_orders SET deliver_by=? WHERE channel_id=? AND env=? AND order_id=?', deliver_by, chid, e, oid)

    def purge_pii():
        """buyer and recipient details are erased once the order is done and 30 days old"""
        cut = (datetime.now() - timedelta(days=30)).isoformat(timespec='seconds')
        ex("UPDATE ch_orders SET pii=NULL WHERE pii IS NOT NULL AND (status NOT IN ('Unshipped','PartiallyShipped','Pending','ToAccept') OR confirm_status='done') "
           "AND COALESCE(purchased_at, first_seen) < ?", cut)

    def recipient(o):
        """the sealed buyer details of an order, for display; each order shown is written in the activity log (who saw it, when)"""
        if not o.get('pii'): return None
        try: r = A.pii_open(o['pii'])
        except Exception: return None
        try: g._pii_view = (getattr(g, '_pii_view', None) or []) + [o.get('order_id') or str(o.get('id'))]
        except Exception: pass
        return r

    def meta_of(o):
        try: return json.loads(o.get('meta') or '{}')
        except ValueError: return {}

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
        orders_, pii_err = AMZ.sp_mfn_orders(cred, markets, pii=True)
        backfill = [0]; img_new = [0]
        try: imgs = json.loads(cset('asin_img') or '{}')
        except ValueError: imgs = {}
        cput('pii_err_%d' % chid, pii_err[:300])
        for o in orders_:
            oid = o.get('AmazonOrderId')
            if not oid or (o.get('FulfillmentChannel') not in (None, 'MFN')): continue
            ad = o.get('ShippingAddress') or {}
            tot = o.get('OrderTotal') or {}
            row = q1('SELECT * FROM ch_orders WHERE channel_id=? AND env=? AND order_id=?', chid, e, oid)
            items = items_of(row) if row else []
            if not items or (not any('price' in i for i in items) and backfill[0] < 10):
                if items: backfill[0] += 1                                   # older orders get their prices a few at a time
                try:
                    amt = lambda d: float(d['Amount']) if (d or {}).get('Amount') not in (None, '') else None
                    items = [dict(id=i.get('OrderItemId'), sku=i.get('SellerSKU') or '', asin=i.get('ASIN') or '', qty=int(i.get('QuantityOrdered') or 0),
                                  title=sku_name.get(i.get('SellerSKU') or '') or (i.get('Title') or '')[:80], full=(i.get('Title') or '')[:300],
                                  price=amt(i.get('ItemPrice')), tax=amt(i.get('ItemTax')), promo=amt(i.get('PromotionDiscount')),
                                  ship=amt(i.get('ShippingPrice')), shiptax=amt(i.get('ShippingTax')), shipdisc=amt(i.get('ShippingDiscount')),
                                  cur=(i.get('ItemPrice') or {}).get('CurrencyCode') or '', cond=i.get('ConditionId') or '',
                                  tax_model=(i.get('TaxCollection') or {}).get('Model') or '', tax_party=(i.get('TaxCollection') or {}).get('ResponsibleParty') or '')
                             for i in AMZ.sp_order_items(cred, oid)]
                except Exception as e_:
                    app.logger.warning('order items %s: %s', oid, e_)
                    items = items or []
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
            bi = o.get('BuyerInfo') or {}
            put_pii(chid, e, oid, dict(name=ad.get('Name') or '', company=ad.get('CompanyName') or '', line1=ad.get('AddressLine1') or '',
                                       line2=' '.join(x for x in (ad.get('AddressLine2'), ad.get('AddressLine3')) if x), phone=ad.get('Phone') or '',
                                       buyer=bi.get('BuyerName') or ''), (o.get('LatestDeliveryDate') or '')[:16])
            ex('UPDATE ch_orders SET meta=? WHERE channel_id=? AND env=? AND order_id=?', json.dumps(dict(
                service=o.get('ShipmentServiceLevelCategory') or '', service_name=o.get('ShipServiceLevel') or '',
                ship_from=(o.get('EarliestShipDate') or '')[:16], deliver_from=(o.get('EarliestDeliveryDate') or '')[:16],
                sales_channel=o.get('SalesChannel') or AMZ.MARKETPLACES.get(o.get('MarketplaceId'), ''), prime=bool(o.get('IsPrime')),
                business=bool(o.get('IsBusinessOrder')), order_type=o.get('OrderType') or '', fulfil='Seller' if o.get('FulfillmentChannel') in (None, 'MFN') else 'Amazon')),
               chid, e, oid)
            for i in items:
                if i.get('asin') and i['asin'] not in imgs and img_new[0] < 5:
                    img_new[0] += 1
                    try: imgs[i['asin']] = AMZ.sp_catalog_image(cred, i['asin'])
                    except Exception as e_: imgs[i['asin']] = ''; app.logger.warning('catalog image %s: %s', i['asin'], e_)
        if img_new[0]: cput('asin_img', json.dumps(imgs))
        purge_pii()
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
        cn = (q1('SELECT name FROM ch_channels WHERE id=?', chid) or {'name': ''})['name']
        A.NT.deliver_async(users, {'zh': '新订单（%d）· %s' % (n, cn), 'en': 'New orders (%d) · %s' % (n, cn), 'fr': 'Nouvelles commandes (%d) · %s' % (n, cn)},
                           lambda lg: '\n'.join(new[:20]) + '\n\n' + {'zh': '在“发货”页打面单、打包、确认发货。', 'en': 'Print labels, pack and confirm shipment on the shipping page.',
                                                                     'fr': 'Imprimez les étiquettes, emballez et confirmez l’expédition sur la page Expédition.'}[lg],
                           A.BASE_URL + '/channels/%d/ship' % chid)

    def confirm(o):
        """send one order's shipment confirmation to Amazon; stops on any refusal and keeps Amazon's words"""
        c_ = q1('SELECT * FROM ch_channels WHERE id=?', o['channel_id'])
        if c_ and c_['kind'] == 'bestbuy': return bb_confirm(o)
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

    # ---------------- Best Buy (Mirakl) ----------------
    def bb_cred():
        c_ = bb_get()
        if not c_.get('key'): raise RuntimeError(_('还没有保存 Best Buy API Key。'))
        return c_

    def bb_product(sku):
        """the portal product behind a Best Buy offer sku: the mapping on the offers page first, else the same SKU"""
        m = q1('SELECT product_id FROM bb_offers WHERE offer_sku=? AND product_id IS NOT NULL ORDER BY id DESC', sku)
        if m: return m['product_id']
        r = q1('SELECT id FROM products WHERE sku=?', sku)
        return r['id'] if r else None

    def bb_loc(): return cset('bb_loc', 'warehouse') or 'warehouse'

    def bb_stock_ok(items):
        """every line mapped to a product with enough stock in the Best Buy warehouse"""
        inv = A.inv_map()
        for i in items:
            pid = bb_product(i.get('sku'))
            if not pid or inv.get(pid, {}).get(bb_loc(), 0) < (i.get('qty') or 0): return False
        return True

    def bb_sync(chid):
        """orders created or changed since the last pull (30 days the first time); returns ids seen for the first time"""
        cred = bb_cred(); e = 'bb_' + (cred.get('mode') or 'prod')
        last = cset('bb_since_%d' % chid)
        since = (datetime.fromisoformat(last) - timedelta(minutes=10)).strftime('%Y-%m-%dT%H:%M:%SZ') if last else (datetime.utcnow() - timedelta(days=30)).strftime('%Y-%m-%dT%H:%M:%SZ')
        started = datetime.utcnow().isoformat(timespec='seconds')
        new, to_accept = [], []
        for o in BB.orders(cred, since):
            r = BB.order_row(o)
            if not r['order_id']: continue
            row = q1('SELECT * FROM ch_orders WHERE channel_id=? AND env=? AND order_id=?', chid, e, r['order_id'])
            vals = (r['status'], r['pstate'], 'bestbuy.ca', r['purchased_at'], r['ship_by'], r['city'], r['region'], r['postal'], r['country'],
                    float(r['total']) if r['total'] is not None else None, r['currency'], json.dumps(r['items'], ensure_ascii=False), now())
            if row:
                ex('UPDATE ch_orders SET status=?,pstate=?,market=?,purchased_at=?,ship_by=?,city=?,region=?,postal=?,country=?,total=?,currency=?,items=?,synced_at=? WHERE id=?', *vals, row['id'])
                if r['pstate'] in ('SHIPPED', 'TO_COLLECT', 'RECEIVED', 'CLOSED') and row['confirm_status'] != 'done':     # shipped in Best Buy's own pages
                    ex("UPDATE ch_orders SET confirm_status='done', confirm_at=?, carrier=COALESCE(NULLIF(carrier,''),?), tracking=COALESCE(NULLIF(tracking,''),?) WHERE id=?",
                       now(), r['carrier'], r['tracking'], row['id'])
                    bb_take_stock(q1('SELECT * FROM ch_orders WHERE id=?', row['id']))
            else:
                ex('INSERT INTO ch_orders(status,pstate,market,purchased_at,ship_by,city,region,postal,country,total,currency,items,synced_at,channel_id,env,order_id,first_seen) '
                   'VALUES(?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)', *vals, chid, e, r['order_id'], now())
                if r['status'] in ('ToAccept', 'Unshipped', 'Pending'): new.append(r['order_id'])
            if r['status'] in ('Unshipped', 'PartiallyShipped', 'ToAccept'): put_pii(chid, e, r['order_id'], r.get('pii'), r.get('deliver_by'))
            if r['status'] == 'ToAccept': to_accept.append(r['order_id'])
        purge_pii()
        cput('bb_since_%d' % chid, started); cput('last_sync_%d' % chid, now()); cput('last_err_%d' % chid, '')
        if not cred.get('carriers') or (cred.get('carriers_at') or '') < (date.today() - timedelta(days=7)).isoformat():
            try:
                cred['carriers'] = BB.carriers(cred); cred['carriers_at'] = date.today().isoformat(); bb_put(cred)
            except Exception as e_: app.logger.warning('bestbuy carriers: %s', e_)
        if cset('bb_auto_accept', '0') == '1':          # accept on its own only when every line is mapped and in stock
            for oid in to_accept:
                o = q1('SELECT * FROM ch_orders WHERE channel_id=? AND env=? AND order_id=?', chid, e, oid)
                if o and not o['accept_status'] and bb_stock_ok(items_of(o)): bb_accept(o, True)
        if new: tell_warehouse(chid, new)
        return new

    def bb_accept(o, ok=True):
        """accept (or refuse) all lines of one order; Best Buy's refusal is kept on the order, nothing retried"""
        try:
            ids = [i['id'] for i in items_of(o) if i.get('id')]
            if not ids: raise RuntimeError(_('这个订单没有商品明细，先同步一次。'))
            BB.accept(bb_cred(), o['order_id'], ids, ok)
            ex('UPDATE ch_orders SET accept_status=?, accept_err=NULL, status=? WHERE id=?', 'accepted' if ok else 'refused', 'Pending' if ok else 'Refused', o['id'])
            return True, ''
        except Exception as e_:
            ex("UPDATE ch_orders SET accept_status='error', accept_err=? WHERE id=?", str(e_)[:300], o['id'])
            return False, str(e_)[:300]

    def bb_carrier(name):
        """Best Buy's carrier code for one of our carrier names (None: send it as an unregistered carrier by name)"""
        n = (name or '').lower().replace(' ', '')
        for cr in bb_get().get('carriers') or []:
            if n and n in ((cr.get('label') or '') + (cr.get('code') or '')).lower().replace(' ', ''): return cr['code']
        return None

    def bb_confirm(o):
        """tracking number, then shipped; on success the goods leave the Best Buy warehouse"""
        try:
            if not (o['carrier'] and o['tracking']): raise RuntimeError(_('还没有承运商和运单号。'))
            cred = bb_cred()
            BB.tracking(cred, o['order_id'], bb_carrier(o['carrier']), o['carrier'], o['tracking'])
            BB.ship(cred, o['order_id'])
            ex("UPDATE ch_orders SET confirm_status='done', confirm_at=?, confirm_err=NULL, status='Shipped', pstate='SHIPPED' WHERE id=?", now(), o['id'])
            bb_take_stock(q1('SELECT * FROM ch_orders WHERE id=?', o['id']))
            return True, ''
        except Exception as e_:
            ex("UPDATE ch_orders SET confirm_status='error', confirm_err=? WHERE id=?", str(e_)[:300], o['id'])
            return False, str(e_)[:300]

    def bb_take_stock(o):
        """once per order: each mapped line leaves the Best Buy warehouse as a sale on the Best Buy channel"""
        if not o or o['stock_at'] or not o['env'].endswith('prod'): return
        miss = []
        for i in items_of(o):
            pid = bb_product(i.get('sku'))
            if not pid or not i.get('qty'): miss.append(i.get('sku') or '?'); continue
            A.add_move(pid, 'sale', int(i['qty']), from_loc=bb_loc(), channel='bestbuy', ref=o['order_id'],
                       price=float(i['price']) / int(i['qty']) if i.get('price') else None, notes='Best Buy ' + o['order_id'])
        ex('UPDATE ch_orders SET stock_at=? WHERE id=?', now(), o['id'])
        if miss:
            ex('INSERT INTO ch_tasks(channel_id,title,due,why,link,created_by,created_at) VALUES(?,?,?,?,?,?,?)', o['channel_id'],
               '手动扣库存：Best Buy %s' % o['order_id'], date.today().isoformat(), '这些报价还没对应到 Portal 产品：' + ', '.join(miss),
               '/channels/%d/offers' % o['channel_id'], None, now())

    def bb_offers_sync(chid):
        cred = bb_cred(); e = 'bb_' + (cred.get('mode') or 'prod')
        seen = []
        for f in BB.offers(cred):
            sku = f.get('shop_sku') or f.get('offer_sku') or ''
            if not sku: continue
            seen.append(sku)
            refs = {(x.get('reference_type') or '').upper(): x.get('reference') for x in (f.get('product_references') or [])}
            disc = (f.get('discount') or {}).get('discount_price')
            vals = (f.get('product_sku') or '', refs.get('UPC') or refs.get('EAN') or '', (f.get('product_title') or '')[:120], f.get('price'), disc,
                    int(f.get('quantity') or 0), 1 if f.get('active', True) else 0, f.get('state_code') or '', now())
            row = q1('SELECT id, product_id FROM bb_offers WHERE channel_id=? AND env=? AND offer_sku=?', chid, e, sku)
            if row: ex('UPDATE bb_offers SET product_sku=?,upc=?,title=?,price=?,disc_price=?,qty=?,active=?,state=?,synced_at=? WHERE id=?', *vals, row['id'])
            else:
                pr = q1('SELECT id FROM products WHERE sku=?', sku)
                ex('INSERT INTO bb_offers(product_sku,upc,title,price,disc_price,qty,active,state,synced_at,channel_id,env,offer_sku,product_id) VALUES(?,?,?,?,?,?,?,?,?,?,?,?,?)',
                   *vals, chid, e, sku, pr['id'] if pr else None)
        cput('bb_offers_at_%d' % chid, now())
        return len(seen)

    def bb_offer_rows(chid):
        """each offer with the quantity Best Buy should show: stock in the Best Buy warehouse minus the safety stock"""
        e = 'bb_' + (bb_get().get('mode') or 'prod'); inv = A.inv_map(); dflt = int(cset('bb_safety', '0') or 0)
        out = []
        for r in q('SELECT o.*, p.sku psku, p.name pname FROM bb_offers o LEFT JOIN products p ON p.id=o.product_id WHERE o.channel_id=? AND o.env=? ORDER BY o.offer_sku', chid, e):
            d = dict(r); sf = d['safety'] if d['safety'] is not None else dflt
            d['have'] = inv.get(d['product_id'], {}).get(bb_loc(), 0) if d['product_id'] else None
            d['should'] = max(0, (d['have'] or 0) - sf) if d['product_id'] else None
            d['sf'] = sf; d['diff'] = d['should'] is not None and d['should'] != d['qty']
            out.append(d)
        return out

    def bb_push_stock(chid, rows):
        """send quantities to Best Buy as one stock import; the result is checked on the sync page"""
        cred = bb_cred(); e = 'bb_' + (cred.get('mode') or 'prod')
        imp = BB.stock_import(cred, rows)
        for sku, qty in rows: ex('UPDATE bb_offers SET pushed_qty=?, pushed_at=? WHERE channel_id=? AND env=? AND offer_sku=?', qty, now(), chid, e, sku)
        ex('INSERT INTO ch_jobs(channel_id,env,kind,ref,status,detail,created_by,created_at) VALUES(?,?,?,?,?,?,?,?)', chid, e, 'stock', imp, 'sent',
           json.dumps(rows), session.get('uid') if A.has_request_context() and session else None, now())
        return imp

    def bb_check_jobs(chid):
        cred = bb_get()
        for j in q("SELECT * FROM ch_jobs WHERE channel_id=? AND status IN ('sent','WAITING','RUNNING','QUEUED') AND ref<>''", chid):
            try:
                st = BB.stock_import_status(cred, j['ref']); s_ = st.get('status') or 'sent'
                det = j['detail']
                if st.get('has_error_report') or int(st.get('lines_in_error') or 0):
                    s_ = 'error'
                    try: det = BB.stock_error_report(cred, j['ref'])
                    except Exception as e_: det = str(e_)[:300]
                ex('UPDATE ch_jobs SET status=?, detail=?, checked_at=? WHERE id=?', s_, det, now(), j['id'])
            except Exception as e_: app.logger.warning('bestbuy job %s: %s', j['ref'], e_)

    def propose(chid, kind, risk, title, why, ref, payload, checks):
        ok = all(c_[1] for c_ in checks)
        ex('INSERT INTO ch_props(channel_id,kind,risk,title,why,ref,payload,checks,status,created_by,created_at) VALUES(?,?,?,?,?,?,?,?,?,?,?)',
           chid, kind, risk, title, why, ref, json.dumps(payload, ensure_ascii=False), json.dumps(checks, ensure_ascii=False), 'open' if ok else 'blocked', session.get('uid'), now())

    BB_PROPS = ('bb_accept', 'bb_refuse', 'bb_stock', 'bb_price')

    def bb_execute(c, p):
        """an approved Best Buy proposal: run it once; Best Buy's refusal is kept word for word"""
        uid = session.get('uid'); ok, m = True, ''
        if p['risk'] in ('money', 'high') and A.me()['role'] not in ('admin', 'super'): abort(403)
        if p['kind'] in ('bb_accept', 'bb_refuse'):
            o = q1('SELECT * FROM ch_orders WHERE id=? AND channel_id=?', int(p['ref']), c['id'])
            if not o: abort(404)
            ok, m = bb_accept(o, p['kind'] == 'bb_accept')
            res = (_('Best Buy 已收到接单。') if p['kind'] == 'bb_accept' else _('Best Buy 已收到拒单。')) if ok else m
        elif p['kind'] == 'bb_stock':
            try: res = _('已推送，导入号 {i}。').format(i=bb_push_stock(c['id'], [tuple(x) for x in json.loads(p['payload'] or '[]')]))
            except Exception as e_: ok, res = False, str(e_)[:300]
        else:      # price: the change is made in Best Buy's own pages, so the approval becomes a to-do with the exact value
            pl = json.loads(p['payload'] or '{}')
            ex('INSERT INTO ch_tasks(channel_id,title,due,why,link,created_by,created_at) VALUES(?,?,?,?,?,?,?)', c['id'],
               '在 Best Buy 后台把 %s 改成 $%.2f' % (p['title'].split('：')[-1], pl.get('price', 0)), date.today().isoformat(), '已批准的改价：' + (p['why'] or ''),
               'https://marketplace.bestbuy.ca/mmp/shop/offer', uid, now())
            res = _('已批准，已放进人工待办。')
        ex('UPDATE ch_props SET status=?, decided_by=?, decided_at=?, result=? WHERE id=?', 'done' if ok else 'failed', uid, now(), res, p['id'])
        return _('已执行。') if ok else _('Best Buy 没有接受：{e}').format(e=res)

    def bb_hourly(chid):
        bb_offers_sync(chid); bb_check_jobs(chid)
        if cset('bb_auto_stock', '0') == '1':
            rows = [(r_['offer_sku'], r_['should']) for r_ in bb_offer_rows(chid) if r_['diff']]
            if rows: bb_push_stock(chid, rows)

    def bb_connect(f):
        """save the shop API key (never shown again) and test it"""
        d = bb_get(); key = (f.get('key') or '').strip()
        if key: d['key'] = key
        if f.get('mode') in ('prod', 'test'): d['mode'] = f.get('mode')
        if not d.get('key'): return _('请粘贴 Best Buy API Key。')
        try:
            a_ = BB.account(d)
            d.update(ok=True, err=None, checked=now()[:16], shop_id=a_.get('shop_id') or d.get('shop_id'), shop_name=a_.get('shop_name') or '')
            try: d['carriers'] = BB.carriers(d); d['carriers_at'] = date.today().isoformat()
            except Exception as e_: app.logger.warning('bestbuy carriers: %s', e_)
            bb_put(d); ensure_bb()
            return _('已连接 Best Buy 店铺：{s}').format(s=d.get('shop_name') or d.get('shop_id'))
        except Exception as e_:
            d.update(ok=False, err=str(e_)[:300], checked=now()[:16]); bb_put(d); ensure_bb()
            return _('已保存，但连接测试没有通过：{e}').format(e=str(e_)[:200])

    def ensure_bb():
        c_ = q1("SELECT id FROM ch_channels WHERE kind='bestbuy'")
        if not c_:
            ex('INSERT INTO ch_channels(kind,name,created_at) VALUES(?,?,?)', 'bestbuy', 'Best Buy · %s' % (bb_get().get('shop_name') or ''), now())
            c_ = q1("SELECT id FROM ch_channels WHERE kind='bestbuy'")
        elif bb_get().get('shop_name'): ex('UPDATE ch_channels SET name=? WHERE id=?', 'Best Buy · %s' % bb_get()['shop_name'], c_['id'])
        return c_['id']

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
        if request.method == 'POST' and request.form.get('act') == 'toggle':      # switch a channel on or off; its data stays
            if P('chan') < 2: abort(403)
            c_ = chan(int(request.form.get('id') or 0)); on = 1 if request.form.get('on') == '1' else 0
            ex('UPDATE ch_channels SET active=? WHERE id=?', on, c_['id'])
            flash((_('已打开渠道：{n}') if on else _('已关闭渠道：{n}。数据都保留，随时可以再打开。')).format(n=_(c_['name'])))
            return redirect('/channels')
        if request.method == 'POST' and request.form.get('act') == 'delete':      # removed from the list; orders and sales already recorded stay in the data
            if P('chan') < 2: abort(403)
            c_ = chan(int(request.form.get('id') or 0))
            ex('UPDATE ch_channels SET active=-1 WHERE id=?', c_['id'])
            flash(_('已删除渠道：{n}。已经记录的订单和销售数据仍保留在报表里。').format(n=_(c_['name'])))
            return redirect('/channels')
        for c in q('SELECT * FROM ch_channels WHERE active>=0 ORDER BY active DESC, id'):
            rows.append(dict(c=c, n=counts(c['id']) if c['active'] else dict(props=0, tasks=0, ships=0, accept=0)))
        have = {(c['kind'], c['name']) for c in q('SELECT kind, name FROM ch_channels WHERE active>=0')}
        kinds_on = {k for k, _n in have}
        cat = []
        for g_, kind, name, how, why, link in CATALOG:
            on = (kind in ('amazon', 'bestbuy') and kind in kinds_on) or (kind, name) in have
            cat.append(dict(group=g_, kind=kind, name=name, how=how, why=why, link=link, on=on))
        gone = {r_['kind'] for r_ in q('SELECT kind FROM ch_channels WHERE active=-1')} - kinds_on
        return render_template('channels_hub.html', gone=gone, rows=rows, n=counts(), env=env(), KINDS=dict(KINDS), cat=cat, CAT_GROUPS=CAT_GROUPS, HOW=HOW,
                               props=q("SELECT p.*, c.name cname FROM ch_props p JOIN ch_channels c ON c.id=p.channel_id WHERE p.status='open' ORDER BY p.id DESC LIMIT 20"),
                               tasks=q("SELECT t.*, c.name cname FROM ch_tasks t JOIN ch_channels c ON c.id=t.channel_id WHERE t.done_at IS NULL ORDER BY COALESCE(t.due,'9999'), t.id"))

    @app.route('/channels/add', methods=['POST'])
    def ch_add():
        ensure()
        if P('chan') < 2: abort(403)
        k = request.form.get('kind'); nm = (request.form.get('name') or '').strip()[:80]
        if k in ('amazon', 'bestbuy', 'dist'):                                  # these exist once per company: adding again brings back the deleted one
            old = q1('SELECT id FROM ch_channels WHERE kind=? ORDER BY id LIMIT 1', k)
            if not old: abort(400)
            ex('UPDATE ch_channels SET active=1 WHERE id=?', old['id']); flash(_('已重新添加渠道。')); return redirect('/channels')
        if k not in ('website', 'market', 'retail') or not nm: abort(400)
        old = q1('SELECT id, active FROM ch_channels WHERE kind=? AND name=?', k, nm)
        if old:
            if old['active'] != 1: ex('UPDATE ch_channels SET active=1 WHERE id=?', old['id']); flash(_('已重新打开渠道：{n}').format(n=nm))
            else: flash(_('这个渠道已经添加过了。'))
            return redirect('/channels')
        ex('INSERT INTO ch_channels(kind,name,created_at) VALUES(?,?,?)', k, nm, now())
        flash(_('已添加渠道：{n}').format(n=nm))
        return redirect('/channels')

    @app.route('/channels/bestbuy', methods=['POST'])
    def ch_bb_add():
        ensure()
        if A.me()['role'] not in ('admin', 'super'): abort(403)
        flash(bb_connect(request.form))
        return redirect('/channels/%d/set' % ensure_bb())

    @app.route('/channels/ship')
    def ch_ship_home():
        ensure()
        if P('ship') < 1: abort(403)
        chs = q("SELECT * FROM ch_channels WHERE kind IN ('amazon','bestbuy') AND active=1 ORDER BY id")
        if not chs: return render_template('channel.html', c=None, page='ship', menu=[], nothing=True, **base_ctx())
        busy = [c for c in chs if counts(c['id'])['ships']]          # the first channel with orders waiting
        return redirect('/channels/%d/ship' % (busy or chs)[0]['id'])

    def base_ctx():
        return dict(env=env(), SPEC=SPEC, CARRIERS=CARRIERS, wh=A.me()['role'] == 'warehouse', OSZ=OSZ, SVZ=SVZ, imgs={}, od=None, cset=cset)

    @app.route('/channels/<int:chid>/<page>', methods=['GET', 'POST'])
    def ch_page(chid, page):
        ensure(); c = chan(chid)
        wh = A.me()['role'] == 'warehouse'
        if wh and c['kind'] not in SHIP_KINDS: return redirect('/channels/ship')
        menu = [('仓库发货', [('ship', 'FBM 发货' if c['kind'] == 'amazon' else '发货'), ('orders', '订单')])] if wh else MENU.get(c['kind'], MENU['dist'])
        if page not in [p for _g, items in menu for p, _l in items]: abort(404)
        need = 'ship' if page in WH_PAGES else 'chan'
        if P(need) < 1: abort(403)
        if c['kind'] == 'dist': return redirect('/porders')
        if c['kind'] == 'amazon' and page in ('profit', 'api'): return redirect('/profit' if page == 'profit' else '/amazon/connect')
        if page == 'rep':
            if not A.can_fin(): abort(403)
            k_ = request.args.get('p', 'month')
            R = A.finance_report(k_, request.args.get('start'), request.args.get('end'), A.channel_keys(c))
            return render_template('channel.html', c=c, page=page, menu=menu, n=counts(chid), pname=pname(c), R=R, CH=A.fin_ch_names(), KINDS=dict(KINDS), **base_ctx())
        if request.method == 'POST':
            if P(need) < 2: abort(403)
            msg = post(c, page)
            if msg: flash(msg)
            return redirect(request.path + ('#' + request.form.get('back') if request.form.get('back') else ''))
        ctx = dict(c=c, page=page, menu=menu, n=counts(chid), pname=pname(c), KINDS=dict(KINDS), fin=A.can_fin(), **base_ctx())
        e = cenv(c)
        if c['kind'] == 'bestbuy':
            b_ = bb_get(); ctx['env'] = 'sandbox' if b_.get('mode') == 'test' else 'prod'
            ctx['bb'] = dict(has_key=bool(b_.get('key')), mode=b_.get('mode') or 'prod', shop=b_.get('shop_name') or '', shop_id=b_.get('shop_id') or '',
                             ok=b_.get('ok'), checked=b_.get('checked') or '', err=b_.get('err') or '', carriers=b_.get('carriers') or [],
                             auto_accept=cset('bb_auto_accept', '0') == '1', auto_stock=cset('bb_auto_stock', '0') == '1', safety=cset('bb_safety', '0'),
                             loc=bb_loc(), offers_at=cset('bb_offers_at_%d' % chid))
            ctx['LOCS'] = A.loc_list(False)
        if page == 'ship':
            ctx['ship_chs'] = [dict(c=x, n=counts(x['id'])) for x in q("SELECT * FROM ch_channels WHERE kind IN ('amazon','bestbuy') AND active=1 ORDER BY id")]
        if page in ('ship', 'orders', 'ov'):
            os_ = [dict(r) for r in q('SELECT * FROM ch_orders WHERE channel_id=? AND env=? ORDER BY COALESCE(ship_by,purchased_at), id', chid, e)]
            for o in os_: o['it'] = items_of(o); o['to'] = recipient(o); o['mt'] = meta_of(o)
            try: ctx['imgs'] = json.loads(cset('asin_img') or '{}')
            except ValueError: ctx['imgs'] = {}
            if page == 'orders' and request.args.get('id'):
                od = next((o for o in os_ if str(o['id']) == request.args['id']), None)
                if not od: abort(404)
                ctx.update(od=od, STZ=BB.STATE_ZH, fin=A.can_fin(), wh=ctx.get('wh'))
                return render_template('channel.html', **ctx)
            todo_ = [o for o in os_ if o['status'] in ('Unshipped', 'PartiallyShipped') and o['confirm_status'] != 'done']
            pick = {}
            for o in todo_:
                for i in o['it']:
                    k = i.get('sku') or i.get('asin')
                    pick.setdefault(k, [i.get('title') or '', 0]); pick[k][1] += i.get('qty') or 0
            today = date.today().isoformat()
            ctx.update(todo=todo_, pick=sorted(pick.items()), all_orders=list(reversed(os_))[:200], today=today,
                       late=[o for o in todo_ if o['ship_by'] and o['ship_by'][:10] < today], due_today=[o for o in todo_ if (o['ship_by'] or '')[:10] == today],
                       pending=[o for o in os_ if o['status'] == 'Pending'], toaccept=[o for o in os_ if o['status'] == 'ToAccept'],
                       STZ=BB.STATE_ZH,
                       last_sync=cset('last_sync_%d' % chid), last_err=cset('last_err_%d' % chid), pii_err=cset('pii_err_%d' % chid), fin=A.can_fin())
        if page == 'appr':
            ctx['props'] = [dict(r) for r in q('SELECT * FROM ch_props WHERE channel_id=? ORDER BY CASE status WHEN \'open\' THEN 0 ELSE 1 END, id DESC LIMIT 100', chid)]
            for p in ctx['props']:
                try: p['ck'] = json.loads(p['checks'] or '[]')
                except ValueError: p['ck'] = []
                p['ref_order'] = p['title'].split('：')[-1]
        if page == 'todo':
            ctx['tasks'] = q('SELECT * FROM ch_tasks WHERE channel_id=? ORDER BY done_at IS NOT NULL, COALESCE(due,\'9999\'), id', chid)
        if page == 'offers':
            ctx['offers'] = bb_offer_rows(chid)
            ctx['prods'] = q('SELECT id, sku, name FROM products ORDER BY sku')
        if page == 'sync' and c['kind'] == 'bestbuy':
            ctx['jobs'] = q('SELECT * FROM ch_jobs WHERE channel_id=? ORDER BY id DESC LIMIT 20', chid)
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
        if act == 'note':                                                     # seller's own note on an order, never sent to the buyer
            o = order(int(f.get('id') or 0)); ex('UPDATE ch_orders SET note=? WHERE id=?', (f.get('note') or '')[:2000], o['id'])
            return _('备注已保存。')
        if act == 'sync':
            try:
                new = bb_sync(chid) if c['kind'] == 'bestbuy' else sync(chid)
                return _('同步完成，新订单 {n} 个。').format(n=len(new))
            except Exception as e_:
                cput('last_err_%d' % chid, str(e_)[:300])
                return _('同步没有成功：{e}').format(e=str(e_)[:200])
        if act == 'labels':          # labels for every open order printed by hand (Seller Central Buy Shipping or the carrier's site)
            ids = [int(x) for x in f.getlist('oid') if x.isdigit()]
            for o in q("SELECT * FROM ch_orders WHERE channel_id=? AND env=? AND status IN ('Unshipped','PartiallyShipped') AND label_at IS NULL", chid, cenv(c)):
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
                o = q1('SELECT * FROM ch_orders WHERE channel_id=? AND env=? AND order_id=?', chid, cenv(c), oid_)
                if not o: bad.append(oid_); continue
                ex('UPDATE ch_orders SET carrier=?, tracking=? WHERE id=?', cr, trk[:60], o['id']); n += 1
            return _('已填运单号 {n} 个。').format(n=n) + (' ' + _('找不到这些订单：') + ', '.join(bad[:10]) if bad else '')
        if act == 'confirm':        # every packed order with a tracking number: straight to Amazon if low-risk changes go through, else a proposal
            auto = cset('auto_low', '0') == '1'
            done = err = prop = 0
            for o in q("SELECT * FROM ch_orders WHERE channel_id=? AND env=? AND status IN ('Unshipped','PartiallyShipped') AND packed_at IS NOT NULL "
                       "AND tracking IS NOT NULL AND tracking<>'' AND COALESCE(confirm_status,'') IN ('','error')", chid, cenv(c)):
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
                if p['kind'] in ('bb_accept', 'bb_refuse'): ex("UPDATE ch_orders SET accept_status=NULL WHERE id=?", int(p['ref']))
                return _('已拒绝。')
            if p['kind'] in BB_PROPS: return bb_execute(c, p)
            if p['kind'] == 'confirm_ship':
                ok, m = confirm(order(int(p['ref'])))
                ex('UPDATE ch_props SET status=?, decided_by=?, decided_at=?, result=? WHERE id=?', 'done' if ok else 'failed', session.get('uid'), now(),
                   _('{p} 已收到发货确认。').format(p=pname(c)) if ok else m, p['id'])
                return _('已执行。') if ok else _('{p} 没有接受：{e}').format(p=pname(c), e=m)
            abort(400)
        # ---- Best Buy ----
        if c['kind'] == 'bestbuy' and act in ('accept', 'refuse', 'accept_all'):
            rows = [order(int(f.get('id', 0)))] if act != 'accept_all' else q("SELECT * FROM ch_orders WHERE channel_id=? AND env=? AND status='ToAccept' AND COALESCE(accept_status,'') IN ('','error')", chid, cenv(c))
            auto = cset('auto_low', '0') == '1'; done = err = prop = 0
            for o in rows:
                if o['status'] != 'ToAccept': continue
                stock = bb_stock_ok(items_of(o))
                if act == 'refuse':        # refusing hurts the shop's rating: always for the owner to decide
                    propose(chid, 'bb_refuse', 'high', '拒单：%s' % o['order_id'], (f.get('why') or '').strip()[:200] or '没有说明原因', str(o['id']), {},
                            [['订单还在待接单', 1]]); ex("UPDATE ch_orders SET accept_status='pending' WHERE id=?", o['id']); prop += 1
                elif auto:
                    ok, _m = bb_accept(o, True); done += ok; err += (not ok)
                else:
                    propose(chid, 'bb_accept', 'low', '接单：%s' % o['order_id'], '%d 件' % sum(i.get('qty') or 0 for i in items_of(o)), str(o['id']), {},
                            [['订单还在待接单', 1], ['每个商品都对应到 Portal 产品且仓库有货', int(stock)]])
                    ex("UPDATE ch_orders SET accept_status='pending' WHERE id=?", o['id']); prop += 1
            if act == 'refuse': return _('拒单已放进待批准，由管理员决定。')
            if auto: return _('已接单 {n} 个；没成功 {e} 个（原因写在订单上）。').format(n=done, e=err)
            return _('已放进待批准 {n} 个。').format(n=prop)
        if c['kind'] == 'bestbuy' and act == 'offers_sync':
            if P('chan') < 2: abort(403)
            try:
                n_ = bb_offers_sync(chid); bb_check_jobs(chid)
                return _('已读取 {n} 个报价。').format(n=n_)
            except Exception as e_: return _('读取没有成功：{e}').format(e=str(e_)[:200])
        if c['kind'] == 'bestbuy' and act in ('map', 'safety'):
            if P('chan') < 2: abort(403)
            r_ = q1('SELECT * FROM bb_offers WHERE id=? AND channel_id=?', int(f.get('id', 0)), chid)
            if not r_: abort(404)
            if act == 'map':
                pid = int(f.get('product_id') or 0)
                ex('UPDATE bb_offers SET product_id=? WHERE id=?', pid if pid and q1('SELECT id FROM products WHERE id=?', pid) else None, r_['id'])
            else:
                v = (f.get('safety') or '').strip()
                ex('UPDATE bb_offers SET safety=? WHERE id=?', int(v) if v.isdigit() else None, r_['id'])
            return _('已保存。')
        if c['kind'] == 'bestbuy' and act == 'push':
            if P('chan') < 2: abort(403)
            rows = [(r_['offer_sku'], r_['should']) for r_ in bb_offer_rows(chid) if r_['diff']]
            if not rows: return _('Best Buy 上的数量已经和 Portal 一致，不用推送。')
            if cset('bb_auto_stock', '0') == '1':
                try: return _('已推送 {n} 个报价的库存（导入号 {i}），结果在“数据来源与同步”里看。').format(n=len(rows), i=bb_push_stock(chid, rows))
                except Exception as e_: return _('Best Buy 没有接受：{e}').format(e=str(e_)[:200])
            propose(chid, 'bb_stock', 'low', '推送库存：%d 个报价' % len(rows), '，'.join('%s → %s' % r_ for r_ in rows[:8]), '', rows, [['数量来自 Portal 库存减安全库存', 1]])
            return _('已放进待批准。')
        if c['kind'] == 'bestbuy' and act == 'price':
            if P('chan') < 2: abort(403)
            r_ = q1('SELECT * FROM bb_offers WHERE id=? AND channel_id=?', int(f.get('id', 0)), chid)
            if not r_: abort(404)
            try: np_ = round(float(f.get('price')), 2)
            except (TypeError, ValueError): return _('请填写新价格。')
            pr = q1('SELECT cost, ship FROM products WHERE id=?', r_['product_id']) if r_['product_id'] else None
            landed = (pr['cost'] + (pr['ship'] or 0)) if pr and pr['cost'] is not None else None
            propose(chid, 'bb_price', 'money', '改价：%s' % r_['offer_sku'], '$%s → $%.2f' % (r_['price'], np_), str(r_['id']), {'price': np_},
                    [['价格大于 0', int(np_ > 0)], ['不低于落地成本', int(landed is None or np_ >= landed)]])
            return _('改价已放进待批准，由管理员决定。')
        if c['kind'] == 'bestbuy' and act == 'jobs_check':
            bb_check_jobs(chid); return _('已更新导入结果。')
        if c['kind'] == 'bestbuy' and act == 'bb_settings':
            if A.me()['role'] not in ('admin', 'super'): abort(403)
            cput('bb_auto_accept', '1' if f.get('auto_accept') else '0'); cput('bb_auto_stock', '1' if f.get('auto_stock') else '0')
            v = (f.get('safety') or '0').strip(); cput('bb_safety', v if v.isdigit() else '0')
            if f.get('loc') in dict(A.loc_list(False)): cput('bb_loc', f.get('loc'))
            return _('已保存。')
        if c['kind'] == 'bestbuy' and act == 'bb_connect':
            if A.me()['role'] not in ('admin', 'super'): abort(403)
            return bb_connect(f)
        if act == 'task_add' and page == 'todo':
            t = (f.get('title') or '').strip()[:200]
            if not t: return _('请写清要做的事。')
            due = f.get('due') if re.match(r'^\d{4}-\d{2}-\d{2}$', f.get('due') or '') else None
            ex('INSERT INTO ch_tasks(channel_id,title,due,why,link,created_by,created_at) VALUES(?,?,?,?,?,?,?)', chid, t, due,
               (f.get('why') or '').strip()[:200], '', session.get('uid'), now())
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
        if request.args.get('id'):
            os_ = [dict(o) for o in q('SELECT * FROM ch_orders WHERE channel_id=? AND id=?', chid, int(request.args['id']))]
        else: os_ = [dict(o) for o in q("SELECT * FROM ch_orders WHERE channel_id=? AND env=? AND status IN ('Unshipped','PartiallyShipped') AND COALESCE(confirm_status,'')<>'done' "
                            "ORDER BY ship_by, id", chid, cenv(c))]
        for o in os_: o['it'] = items_of(o); o['to'] = recipient(o)
        pick = {}
        for o in os_:
            for i in o['it']:
                k = i.get('sku') or i.get('asin'); pick.setdefault(k, [i.get('title') or '', 0, []]); pick[k][1] += i.get('qty') or 0; pick[k][2].append(o['order_id'])
        return render_template('channel_print.html', c=c, kind=kind, orders=os_, pick=sorted(pick.items()), at=now()[:16].replace('T', ' '))

    # ---- every 6 hours (00:00, 06:00, 12:00, 18:00 server time): orders of each company whose channel is on; any page can sync now ----
    def _loop():
        import time as _t, os
        _t.sleep(90)
        while True:
            try:
                m = A._raw(A.MASTER)
                slot = datetime.now().strftime('%Y%m%d') + '%02d' % (datetime.now().hour // 6 * 6)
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
                            ensure()
                            ac = A.amz_get(); cred = A.amz_sp(ac)
                            if cred.get('client_id') and cred.get('refresh_token'):
                                for ch in q("SELECT id FROM ch_channels WHERE kind='amazon' AND active=1"):
                                    try: sync(ch['id'])
                                    except Exception as e_: cput('last_err_%d' % ch['id'], str(e_)[:300])
                            if bb_get().get('key'):
                                for ch in q("SELECT id FROM ch_channels WHERE kind='bestbuy' AND active=1"):
                                    try: bb_sync(ch['id'])
                                    except Exception as e_: cput('last_err_%d' % ch['id'], str(e_)[:300])
                                    if True:                                 # with each run: offers, stock imports, stock to push
                                        try: bb_hourly(ch['id'])
                                        except Exception as e_: app.logger.warning('bestbuy hourly %s: %s', cid, e_)
                        except Exception as e_: app.logger.warning('channel sync %s: %s', cid, e_)
            except Exception as e_: app.logger.warning('channel loop: %s', e_)
            _t.sleep(300)
    import os as _os
    if _os.environ.get('PORTAL_CHSYNC', '1') == '1':
        import threading
        threading.Thread(target=_loop, daemon=True).start()
