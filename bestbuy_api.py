"""Best Buy Canada marketplace (Mirakl seller API). One shop API key, sent in the Authorization header.
Only the calls the portal uses: account (connection test), orders (OR11), accept / refuse (OR21), tracking (OR23), ship (OR24),
carriers (SH21), offers (OF21), stock import (STO01) and its status (STO02).
A refusal from Best Buy raises with Best Buy's own words; nothing here retries with other values."""
import csv, io, json, os, uuid, urllib.request, urllib.parse, urllib.error

BASES = {'prod': 'https://marketplace.bestbuy.ca', 'test': 'https://bby-dev.mirakl.net'}
STATES = {  # Mirakl order state -> what the shipping desk does with it
    'STAGING': 'Pending', 'WAITING_ACCEPTANCE': 'ToAccept', 'WAITING_DEBIT': 'Pending', 'WAITING_DEBIT_PAYMENT': 'Pending',
    'SHIPPING': 'Unshipped', 'SHIPPED': 'Shipped', 'TO_COLLECT': 'Shipped', 'RECEIVED': 'Delivered', 'CLOSED': 'Delivered',
    'REFUSED': 'Refused', 'CANCELED': 'Canceled'}
STATE_ZH = {'STAGING': '处理中', 'WAITING_ACCEPTANCE': '待接单', 'WAITING_DEBIT': '待扣款', 'WAITING_DEBIT_PAYMENT': '待扣款', 'SHIPPING': '待发货',
            'SHIPPED': '已发货', 'TO_COLLECT': '待取件', 'RECEIVED': '已收货', 'CLOSED': '已关闭', 'REFUSED': '已拒绝', 'CANCELED': '已取消'}


def base_of(cred):
    """the shop's API address: Best Buy's live or test instance only (a local stand-in only when the server says so, for tests)"""
    over = os.environ.get('BESTBUY_BASE_OVERRIDE')
    if over: return over.rstrip('/')
    return BASES.get(cred.get('mode'), BASES['prod'])


class BBError(RuntimeError):
    pass


def _call(cred, method, path, params=None, body=None, files=None, raw=False):
    if not cred.get('key'): raise BBError('还没有保存 Best Buy API Key。')
    p = dict(params or {})
    if cred.get('shop_id'): p.setdefault('shop_id', cred['shop_id'])
    url = base_of(cred) + path + ('?' + urllib.parse.urlencode(p) if p else '')
    h = {'Authorization': cred['key'], 'Accept': 'application/json'}
    data = b''                                   # Mirakl wants Content-Length: 0 on empty PUTs (OR24)
    if files is not None:
        bnd = uuid.uuid4().hex; parts = []
        for name, (fn, content, ctype) in files.items():
            parts.append(('--%s\r\nContent-Disposition: form-data; name="%s"; filename="%s"\r\nContent-Type: %s\r\n\r\n' % (bnd, name, fn, ctype)).encode() + content + b'\r\n')
        data = b''.join(parts) + ('--%s--\r\n' % bnd).encode(); h['Content-Type'] = 'multipart/form-data; boundary=' + bnd
    elif body is not None:
        data = json.dumps(body).encode(); h['Content-Type'] = 'application/json'
    req = urllib.request.Request(url, data=data if method in ('PUT', 'POST') else None, headers=h, method=method)
    try:
        with urllib.request.urlopen(req, timeout=40) as r: content = r.read()
    except urllib.error.HTTPError as e:
        txt = e.read().decode('utf-8', 'replace'); msg = txt[:400]
        try:
            j = json.loads(txt); msg = j.get('message') or json.dumps(j, ensure_ascii=False)[:400]
        except ValueError: pass
        raise BBError('Best Buy %s：%s' % (e.code, msg))
    except urllib.error.URLError as e:
        raise BBError('连不上 Best Buy：%s' % e.reason)
    if raw: return content
    if not content: return {}
    try: return json.loads(content)
    except ValueError: return {}


def account(cred):
    """A01: the shop behind the key"""
    return _call(cred, 'GET', '/api/account')


def orders(cred, since=None, max_pages=20):
    """OR11: orders created or changed since `since` (ISO), oldest pages first; at most max_pages x 100"""
    out, off = [], 0
    for _ in range(max_pages):
        p = dict(max=100, offset=off, sort='dateCreated')
        if since: p['start_update_date'] = since
        j = _call(cred, 'GET', '/api/orders', params=p)
        got = j.get('orders') or []
        out += got; off += len(got)
        if not got or off >= int(j.get('total_count') or 0): break
    return out


def accept(cred, order_id, line_ids, ok=True):
    """OR21: accept (or refuse) every line given"""
    return _call(cred, 'PUT', '/api/orders/%s/accept' % order_id, body={'order_lines': [{'id': i, 'accepted': bool(ok)} for i in line_ids]})


def tracking(cred, order_id, carrier_code, carrier_name, number, carrier_url=None):
    """OR23: carrier and tracking number (a registered carrier by its code; any other by name and tracking address)"""
    b = {'tracking_number': number}
    if carrier_code: b['carrier_code'] = carrier_code
    else:
        b['carrier_name'] = carrier_name
        if carrier_url: b['carrier_url'] = carrier_url
    return _call(cred, 'PUT', '/api/orders/%s/tracking' % order_id, body=b)


def ship(cred, order_id):
    """OR24: the order is shipped"""
    return _call(cred, 'PUT', '/api/orders/%s/ship' % order_id)


def carriers(cred):
    """SH21: carriers Best Buy knows -> [{code, label, tracking_url}]"""
    j = _call(cred, 'GET', '/api/shipping/carriers')
    return [dict(code=c.get('code'), label=c.get('label') or c.get('code'), url=c.get('tracking_url') or '') for c in (j.get('carriers') or [])]


def offers(cred, max_pages=20):
    """OF21: every offer of the shop"""
    out, off = [], 0
    for _ in range(max_pages):
        j = _call(cred, 'GET', '/api/offers', params=dict(max=100, offset=off))
        got = j.get('offers') or []
        out += got; off += len(got)
        if not got or off >= int(j.get('total_count') or 0): break
    return out


def stock_import(cred, rows):
    """STO01: rows = [(offer_sku, quantity)] -> import id"""
    buf = io.StringIO(); w = csv.writer(buf, delimiter=';', quoting=csv.QUOTE_ALL, lineterminator='\n')
    w.writerow(['offer-sku', 'quantity']); [w.writerow([s, int(q)]) for s, q in rows]
    j = _call(cred, 'POST', '/api/offers/stock/imports', files={'file': ('stock.csv', buf.getvalue().encode('utf-8'), 'text/csv')})
    return str(j.get('import_id') or '')


def stock_import_status(cred, import_id):
    """STO02: status of one stock import (status, lines_in_error, has_error_report)"""
    return _call(cred, 'GET', '/api/offers/stock/imports/%s' % import_id)


def stock_error_report(cred, import_id):
    """STO03: the CSV of lines Best Buy did not take"""
    return _call(cred, 'GET', '/api/offers/stock/imports/%s/error_report' % import_id, raw=True).decode('utf-8', 'replace')[:4000]


def order_row(o):
    """the parts of a Best Buy order the portal keeps. Best Buy shows the recipient's name, street and phone once the order is
    accepted; they go in 'pii' and are kept sealed, only while the order needs shipping."""
    sh = ((o.get('customer') or {}).get('shipping_address') or {})
    nm = ' '.join(x for x in (sh.get('firstname'), sh.get('lastname')) if x).strip()
    pii = dict(name=nm, company=sh.get('company') or '', line1=sh.get('street_1') or '', line2=sh.get('street_2') or '',
               phone=sh.get('phone') or sh.get('phone_secondary') or '') if (nm or sh.get('street_1')) else None
    items = [dict(id=l.get('order_line_id'), sku=l.get('offer_sku') or '', psku=l.get('product_sku') or '', qty=int(l.get('quantity') or 0),
                  title=(l.get('product_title') or '')[:80], price=l.get('price'), state=l.get('order_line_state') or '',
                  fee=l.get('total_commission') if l.get('total_commission') is not None else l.get('commission_fee'))
             for l in (o.get('order_lines') or [])]
    st = o.get('order_state') or ''
    return dict(order_id=o.get('order_id'), pstate=st, status=STATES.get(st, st), purchased_at=(o.get('created_date') or '')[:16],
                ship_by=(o.get('shipping_deadline') or '')[:16], city=sh.get('city') or '', region=sh.get('state') or '',
                postal=sh.get('zip_code') or '', country=sh.get('country_iso_code') or sh.get('country') or '',
                total=o.get('total_price'), currency=o.get('currency_iso_code') or 'CAD', items=items,
                carrier=o.get('shipping_carrier_code') or '', tracking=o.get('shipping_tracking') or '',
                pii=pii, deliver_by='')
