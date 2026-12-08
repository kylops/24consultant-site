"""Distributor orders (经销商下单): a distributor or customer signs in to their partner portal, picks products and quantities,
and says where the goods go (to them, picked up, or drop-shipped straight to their own customer). Our team confirms the order,
ships it from a warehouse (stock goes down, the sale is recorded against that partner) and adds the tracking number.
The partner sees the status and tracking in their portal and gets a message, in their own language, at each step."""
import json
from datetime import date, datetime

SCHEMA = '''
CREATE TABLE IF NOT EXISTS porders(id INTEGER PRIMARY KEY, code TEXT, partner_id INTEGER, status TEXT DEFAULT 'submitted', ship_mode TEXT,
  ship_name TEXT, ship_addr TEXT, ship_phone TEXT, po_ref TEXT, notes TEXT, created_by INTEGER, created_at TEXT, confirmed_at TEXT,
  shipped_at TEXT, carrier TEXT, tracking TEXT, wh_loc TEXT, cancel_reason TEXT, internal_note TEXT);
CREATE TABLE IF NOT EXISTS porder_lines(id INTEGER PRIMARY KEY, order_id INTEGER, product_id INTEGER, qty INTEGER, price REAL);
'''
ORDER_TYPES = ('distributor', 'customer')            # partner types that may order
STATUS = [('submitted', '待确认'), ('confirmed', '已确认，备货中'), ('shipped', '已发货'), ('cancelled', '已取消')]
MODES = [('to_us', '发到我们公司'), ('pickup', '到仓库自提'), ('dropship', '一件代发到我的客户')]

MSG = {
    'new': ('新经销商订单：%s（%s）', 'New distributor order: %s (%s)', 'Nouvelle commande distributeur : %s (%s)'),
    'confirmed': ('订单 %s 已确认，我们正在备货。', 'Order %s is confirmed and being prepared.', 'La commande %s est confirmée et en préparation.'),
    'shipped': ('订单 %s 已发货。', 'Order %s has shipped.', 'La commande %s a été expédiée.'),
    'cancelled': ('订单 %s 已取消。', 'Order %s was cancelled.', 'La commande %s a été annulée.'),
    'track': ('承运商：%s\n运单号：%s', 'Carrier: %s\nTracking: %s', 'Transporteur : %s\nSuivi : %s'),
    'why': ('原因：%s', 'Reason: %s', 'Raison : %s'),
    'see': ('在伙伴门户里可以看到订单详情。', 'See the order in your partner portal.', 'Voir la commande dans votre portail partenaire.'),
}
def say(key, *a):
    z, e, f = MSG[key]; return dict(zh=z % a if a else z, en=e % a if a else e, fr=f % a if a else f)


def register(A):
    app, q, q1, ex, inum, num, _ = A.app, A.q, A.q1, A.ex, A.inum, A.num, A._
    from flask import request, redirect, render_template, abort, flash, session

    _inited = set()
    def ensure():
        cid = A.cur_cid()
        if cid in _inited: return
        A.db().executescript(SCHEMA); A.db().commit(); _inited.add(cid)

    def partner_of_me():
        u = A.me()
        if not u or u['role'] not in A.PARTNER_ROLES: abort(403)
        p = q1('SELECT * FROM partners WHERE id=?', u['partner_id'])
        if not p: abort(403)
        return u, p

    def can_order(p): return p['type'] in ORDER_TYPES
    def STL(): return [(k, _(v)) for k, v in STATUS]
    def MDL(): return [(k, _(v)) for k, v in MODES]

    def avail_map():
        inv = A.inv_map()
        return {pid: v.get('local', 0) for pid, v in inv.items()}

    def lines_of(oid):
        return q('SELECT l.*, p.sku, p.name, p.variant FROM porder_lines l LEFT JOIN products p ON p.id=l.product_id WHERE l.order_id=? ORDER BY l.id', oid)

    def totals(lines):
        return sum(l['qty'] or 0 for l in lines), sum((l['qty'] or 0) * (l['price'] or 0) for l in lines)

    def partner_users(pid):
        return A.mq("SELECT * FROM users WHERE partner_id=? AND company_id=? AND role IN ('partner_admin','partner_user')", pid, A.cur_cid())

    def staff_users():
        return A.mq("SELECT u.* FROM users u JOIN memberships mb ON mb.user_id=u.id WHERE mb.company_id=? AND u.role IN ('admin','operator')", A.cur_cid())

    def tell_partner(o, key, extra=None):
        title = say(key, o['code'])
        def body(lg):
            b = [title[lg]]
            if extra: b += ['', extra[lg]]
            return '\n'.join(b + ['', say('see')[lg]])
        try: A.NT.deliver_async(partner_users(o['partner_id']), title, body, A.BASE_URL + '/p/orders/%d' % o['id'])
        except Exception as e_: app.logger.warning('porder notify failed: %s', e_)

    # ---------------- partner side ----------------
    @app.route('/p/order', methods=['GET', 'POST'])
    def p_order_new():
        ensure(); u, p = partner_of_me()
        if not can_order(p): abort(403)
        prods = q("SELECT * FROM products WHERE COALESCE(status,'active')='active' ORDER BY brand, category, id")
        av = avail_map()
        if request.method == 'POST':
            f = request.form
            want = [(pr, inum(f.get('q_%d' % pr['id']))) for pr in prods]
            want = [(pr, n) for pr, n in want if n and n > 0]
            mode = f.get('mode') if f.get('mode') in dict(MODES) else 'to_us'
            err = None
            if not want: err = _('请至少填一个产品的数量。')
            elif mode == 'dropship' and not (f.get('ship_name', '').strip() and f.get('ship_addr', '').strip()):
                err = _('一件代发要填收件人和地址。')
            if err:
                flash(err); return render_template('p_order_new.html', p=p, prods=prods, av=av, MODES=MDL(), f=f)
            n = (q1('SELECT COUNT(*) n FROM porders')['n'] or 0) + 1
            code = 'DO-%s-%03d' % (date.today().strftime('%y%m'), n)
            oid = ex('INSERT INTO porders(code,partner_id,status,ship_mode,ship_name,ship_addr,ship_phone,po_ref,notes,created_by,created_at) VALUES(?,?,?,?,?,?,?,?,?,?,?)',
                     code, p['id'], 'submitted', mode, f.get('ship_name', '').strip()[:120], f.get('ship_addr', '').strip()[:400], f.get('ship_phone', '').strip()[:40],
                     f.get('po_ref', '').strip()[:60], f.get('notes', '').strip()[:1000], u['id'], datetime.now().isoformat(timespec='seconds')).lastrowid
            for pr, k in want:
                ex('INSERT INTO porder_lines(order_id,product_id,qty,price) VALUES(?,?,?,?)', oid, pr['id'], k, pr['wholesale'])
            # our team: a to-do and a message
            nq = sum(k for _pr, k in want)
            A.todo_add(A.mdb(), A.cur_cid(), 'porder', oid, '经销商订单待确认 · Distributor order to confirm: %s (%s)' % (code, p['name']), '/porders/%d' % oid, role='admin')
            t = say('new', code, p['name'])
            A.NT.deliver_async(staff_users(), t, lambda lg: t[lg] + '\n' + '\n'.join('- %s × %d' % (pr['sku'], k) for pr, k in want), A.BASE_URL + '/porders/%d' % oid)
            flash(_('订单 {c} 已提交，共 {n} 件。我们确认后会通知你。').format(c=code, n=nq))
            return redirect('/p/orders/%d' % oid)
        return render_template('p_order_new.html', p=p, prods=prods, av=av, MODES=MDL(), f={})

    @app.route('/p/orders')
    def p_orders():
        ensure(); u, p = partner_of_me()
        rows = [dict(o=o, n=totals(lines_of(o['id']))) for o in q('SELECT * FROM porders WHERE partner_id=? ORDER BY id DESC', p['id'])]
        return render_template('p_orders.html', p=p, rows=rows, ST=dict(STL()), can=can_order(p))

    @app.route('/p/orders/<int:oid>', methods=['GET', 'POST'])
    def p_order_view(oid):
        ensure(); u, p = partner_of_me()
        o = q1('SELECT * FROM porders WHERE id=? AND partner_id=?', oid, p['id']) or abort(404)
        if request.method == 'POST' and request.form.get('act') == 'cancel' and o['status'] == 'submitted':
            ex("UPDATE porders SET status='cancelled', cancel_reason=? WHERE id=?", _('客户自己取消'), oid)
            A.NT.deliver_async(staff_users(), say('cancelled', o['code']), say('cancelled', o['code']), A.BASE_URL + '/porders/%d' % oid)
            flash(_('订单已取消。')); return redirect('/p/orders/%d' % oid)
        ls = lines_of(oid)
        return render_template('p_order_view.html', p=p, o=o, lines=ls, tot=totals(ls), ST=dict(STL()), MD=dict(MDL()))

    A.PARTNER_EPS |= {'p_order_new', 'p_orders', 'p_order_view'}

    # ---------------- our side ----------------
    def staff_only():
        u = A.me()
        if not u or u['role'] in A.PARTNER_ROLES: abort(403)
        return u

    @app.route('/porders')
    def porders():
        ensure(); staff_only()
        st = request.args.get('st', '')
        sql = 'SELECT o.*, p.name pname FROM porders o LEFT JOIN partners p ON p.id=o.partner_id'
        rows = q(sql + (' WHERE o.status=?' if st else '') + ' ORDER BY o.id DESC', *([st] if st else []))
        rows = [dict(o=o, n=totals(lines_of(o['id']))) for o in rows]
        cnt = {s: q1('SELECT COUNT(*) n FROM porders WHERE status=?', s)['n'] for s, _n in STATUS}
        return render_template('porders.html', rows=rows, st=st, ST=STL(), STD=dict(STL()), cnt=cnt, MD=dict(MDL()), showp=A.can_fin() or A.can_cost())

    @app.route('/porders/<int:oid>', methods=['GET', 'POST'])
    def porder_view(oid):
        ensure(); u = staff_only()
        o = q1('SELECT * FROM porders WHERE id=?', oid) or abort(404)
        p = q1('SELECT * FROM partners WHERE id=?', o['partner_id'])
        ls = lines_of(oid); av = avail_map(); LN = A.loc_names()
        locs = [(k, v) for k, v in A.loc_list(with_fba=False)]
        inv = A.inv_map()
        if request.method == 'POST':
            f = request.form; act = f.get('act'); now = datetime.now().isoformat(timespec='seconds')
            if act == 'confirm' and o['status'] == 'submitted':
                for l in ls:
                    pr = num(f.get('price_%d' % l['id']))
                    if pr is not None and (A.can_fin() or A.can_cost()): ex('UPDATE porder_lines SET price=? WHERE id=?', pr, l['id'])
                ex("UPDATE porders SET status='confirmed', confirmed_at=?, internal_note=? WHERE id=?", now, f.get('internal_note', '').strip()[:500] or o['internal_note'], oid)
                tell_partner(o, 'confirmed'); flash(_('已确认，已通知客户。'))
            elif act == 'ship' and o['status'] in ('submitted', 'confirmed'):
                loc = f.get('loc') if f.get('loc') in dict(locs) else (locs[0][0] if locs else 'warehouse')
                short = [l for l in ls if inv.get(l['product_id'], {}).get(loc, 0) < (l['qty'] or 0)]
                if short:
                    flash(_('{loc}库存不够：{s}').format(loc=LN.get(loc, loc), s='; '.join(_('{s}（有 {h}，要 {n}）').format(s=l['sku'], h=inv.get(l['product_id'], {}).get(loc, 0), n=l['qty']) for l in short)))
                    return redirect('/porders/%d' % oid)
                for l in ls:
                    A.add_move(l['product_id'], 'sale', l['qty'], from_loc=loc, d=date.today().isoformat(), channel='distributor', ref=o['code'], price=l['price'],
                               notes=(p['name'] if p else '') + (' · ' + _('一件代发') if o['ship_mode'] == 'dropship' else ''))
                    ex('UPDATE moves SET partner_id=? WHERE id=(SELECT MAX(id) FROM moves)', o['partner_id'])
                ex("UPDATE porders SET status='shipped', shipped_at=?, confirmed_at=COALESCE(confirmed_at, ?), carrier=?, tracking=?, wh_loc=? WHERE id=?",
                   now, now, f.get('carrier', '').strip()[:60], f.get('tracking', '').strip()[:120], loc, oid)
                o = q1('SELECT * FROM porders WHERE id=?', oid)
                tell_partner(o, 'shipped', say('track', o['carrier'] or '—', o['tracking'] or '—') if (o['carrier'] or o['tracking']) else None)
                flash(_('已发货：库存已扣减，客户已收到通知。'))
            elif act == 'tracking' and o['status'] == 'shipped':
                ex('UPDATE porders SET carrier=?, tracking=? WHERE id=?', f.get('carrier', '').strip()[:60], f.get('tracking', '').strip()[:120], oid)
                o = q1('SELECT * FROM porders WHERE id=?', oid)
                tell_partner(o, 'shipped', say('track', o['carrier'] or '—', o['tracking'] or '—')); flash(_('运单号已更新，已通知客户。'))
            elif act == 'cancel' and o['status'] in ('submitted', 'confirmed'):
                why = f.get('reason', '').strip()[:300]
                ex("UPDATE porders SET status='cancelled', cancel_reason=? WHERE id=?", why, oid)
                tell_partner(o, 'cancelled', say('why', why) if why else None); flash(_('订单已取消，已通知客户。'))
            elif act == 'note':
                ex('UPDATE porders SET internal_note=? WHERE id=?', f.get('internal_note', '').strip()[:500], oid)
            if o['status'] != 'submitted' or act in ('confirm', 'ship', 'cancel'):
                A.mex("UPDATE todos SET done_at=?, done_by=? WHERE company_id=? AND kind='porder' AND ref=? AND done_at IS NULL", now, u['id'], A.cur_cid(), str(oid))
            return redirect('/porders/%d' % oid)
        return render_template('porder_view.html', o=o, p=p, lines=ls, tot=totals(ls), av=av, inv=inv, locs=locs, STD=dict(STL()), MD=dict(MDL()),
                               showp=A.can_fin() or A.can_cost())

    A.RO_PAGES |= {'porders', 'porder_view'}
