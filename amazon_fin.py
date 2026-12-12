"""Amazon sales and fees history through the SP-API Finances API (listFinancialEvents, v0).

Each financial event becomes one row of amz_tx, the same table the "Date Range Report" CSV import fills, so the Amazon profit page,
the management P&L and the accounting entries read API and CSV rows alike. Every row carries its sales channel (the marketplace,
e.g. Amazon.ca). Amounts are kept only for one currency (CAD by default); events in other currencies are counted and skipped.
"""
import hashlib, json, time
from datetime import datetime, timedelta, timezone

import amazon_api as AMZ

SALE_CHARGES = ('Principal', 'ShippingCharge', 'GiftWrap', 'ExportCharge')


def _amt(x):
    """CurrencyAmount of a money object -> (amount, currency)"""
    if not isinstance(x, dict): return 0.0, None
    try: return float(x.get('CurrencyAmount') or 0), x.get('CurrencyCode')
    except (TypeError, ValueError): return 0.0, x.get('CurrencyCode')


def _iso(d):
    return d.strftime('%Y-%m-%dT%H:%M:%SZ')


def fetch(cred, start, end, progress=None, pause=2.1):
    """every financial event posted in [start, end) as one merged dict of lists; asks in 30-day windows, one page every ~2 s
    (Amazon allows 0.5 requests a second). A 429 waits and asks the same page again; any other refusal stops with Amazon's words."""
    out = {}
    a = start
    now = datetime.now(timezone.utc) - timedelta(minutes=3)
    end = min(end, now)
    windows = []
    while a < end:
        b = min(a + timedelta(days=30), end); windows.append((a, b)); a = b
    for wi, (a, b) in enumerate(windows):
        token = None
        while True:
            params = {'MaxResultsPerPage': 100}
            if token: params['NextToken'] = token
            else: params.update(PostedAfter=_iso(a), PostedBefore=_iso(b))
            for attempt in range(6):
                try:
                    j = AMZ.sp_call(cred, 'GET', '/finances/v0/financialEvents', params); break
                except RuntimeError as e:
                    if str(e).startswith('429') and attempt < 5: time.sleep(5 * (attempt + 1)); continue
                    raise
            p = j.get('payload') or {}
            for k, v in (p.get('FinancialEvents') or {}).items():
                if isinstance(v, list): out.setdefault(k, []).extend(v)
            token = p.get('NextToken')
            if progress: progress(wi + 1, len(windows), a, b)
            if not token: break
            time.sleep(pause)
        time.sleep(pause)
    return out


def rows(events, currency='CAD'):
    """financial events -> amz_tx rows (dicts) plus a count of events skipped for their currency"""
    out, skipped = [], 0

    def add(kind, ev_key, date, typ, order, sku, qty, sales=0, promo=0, fees=0, other=0, tax=0, descr='', channel='Amazon', total=None):
        # account-level amounts (subscription, advertising, storage, adjustments) carry only a total, like the CSV report:
        # the ledger then files them by their description (advertising, storage, subscription, other fees)
        total = sales + promo + fees + other + tax if total is None else total
        if not any((sales, promo, fees, other, tax, total)): return
        h = 'api:' + hashlib.sha1(json.dumps([kind, ev_key, date, typ, order, sku, qty, round(total, 4), descr], sort_keys=True).encode(), usedforsecurity=False).hexdigest()
        out.append(dict(h=h, date=(date or '')[:10] or None, type=typ, order_ref=order or '', sku=sku or '', qty=int(qty or 0), fulfil='',
                        sales=sales, promo=promo, fees=fees, other=other, tax=tax, total=total, descr=(descr or '')[:200], channel=channel))

    def money_ok(cur):
        return cur in (None, currency)

    def items(kind, ev, item_key, charge_key, fee_key, promo_key, typ):
        nonlocal skipped
        ch = ev.get('MarketplaceName') or 'Amazon'
        for n, it in enumerate(ev.get(item_key) or []):
            sales = tax = fees = promo = 0.0; bad = False
            for c in it.get(charge_key) or []:
                v, cur = _amt(c.get('ChargeAmount')); bad |= not money_ok(cur)
                if c.get('ChargeType') in SALE_CHARGES: sales += v
                elif 'Tax' in (c.get('ChargeType') or ''): tax += v
                else: sales += v
            for f in it.get(fee_key) or []:
                v, cur = _amt(f.get('FeeAmount')); bad |= not money_ok(cur); fees += v
            for pr in it.get(promo_key) or []:
                v, cur = _amt(pr.get('PromotionAmount')); bad |= not money_ok(cur); promo += v
            for tw in it.get('ItemTaxWithheldList') or []:          # tax Amazon collects and remits itself (marketplace facilitator)
                for c in tw.get('TaxesWithheld') or []:
                    v, cur = _amt(c.get('ChargeAmount')); bad |= not money_ok(cur); tax += v
            if bad: skipped += 1; continue
            qty = it.get('QuantityShipped') or 0
            add(kind, '%s:%s:%d' % (ev.get('AmazonOrderId'), it.get('OrderItemId') or it.get('OrderAdjustmentItemId') or '', n), ev.get('PostedDate'), typ,
                ev.get('AmazonOrderId'), it.get('SellerSKU'), abs(qty or 0), sales, promo, fees, 0, tax, '', ch)

    for ev in events.get('ShipmentEventList') or []:
        items('ship', ev, 'ShipmentItemList', 'ItemChargeList', 'ItemFeeList', 'PromotionList', 'Order')
    for ev in events.get('RefundEventList') or []:
        items('refund', ev, 'ShipmentItemAdjustmentList', 'ItemChargeAdjustmentList', 'ItemFeeAdjustmentList', 'PromotionAdjustmentList', 'Refund')
    for ev in events.get('GuaranteeClaimEventList') or []:
        items('claim', ev, 'ShipmentItemAdjustmentList', 'ItemChargeAdjustmentList', 'ItemFeeAdjustmentList', 'PromotionAdjustmentList', 'A-to-z Guarantee Claim')
    for ev in events.get('ChargebackEventList') or []:
        items('chargeback', ev, 'ShipmentItemAdjustmentList', 'ItemChargeAdjustmentList', 'ItemFeeAdjustmentList', 'PromotionAdjustmentList', 'Chargeback Refund')
    for n, ev in enumerate(events.get('ServiceFeeEventList') or []):
        fees = 0.0; bad = False
        for f in ev.get('FeeList') or []:
            v, cur = _amt(f.get('FeeAmount')); bad |= not money_ok(cur); fees += v
        if bad: skipped += 1; continue
        d = ev.get('FeeDescription') or ', '.join(f.get('FeeType') or '' for f in ev.get('FeeList') or []) or ev.get('FeeReason') or ''
        add('svc', n, ev.get('PostedDate') or '', 'Service Fee', ev.get('AmazonOrderId'), ev.get('SellerSKU'), 0, total=fees, descr=d)
    for n, ev in enumerate(events.get('ProductAdsPaymentEventList') or []):
        v, cur = _amt(ev.get('transactionValue') or ev.get('baseValue'))
        if not money_ok(cur): skipped += 1; continue
        add('ads', ev.get('invoiceId') or n, ev.get('postedDate') or '', 'Service Fee', '', '', 0, total=v, descr='Cost of Advertising ' + (ev.get('transactionType') or ''))
    for n, ev in enumerate(events.get('AdjustmentEventList') or []):
        v, cur = _amt(ev.get('AdjustmentAmount'))
        if not money_ok(cur): skipped += 1; continue
        its = ev.get('AdjustmentItemList') or []
        sku = its[0].get('SellerSKU') if its else ''
        add('adj', n, ev.get('PostedDate') or '', 'Adjustment', '', sku, 0, total=v, descr=ev.get('AdjustmentType') or '')
    for name, typ in (('CouponPaymentEventList', 'Coupon fee'), ('SellerDealPaymentEventList', 'Deal fee'), ('SAFETReimbursementEventList', 'SAFE-T reimbursement'),
                      ('FBALiquidationEventList', 'Liquidations'), ('RemovalShipmentEventList', 'Removal'), ('RetrochargeEventList', 'Retrocharge')):
        for n, ev in enumerate(events.get(name) or []):
            v, cur = _amt(ev.get('TotalAmount') or ev.get('ReimbursedAmount') or ev.get('LiquidationProceedsAmount') or ev.get('BaseTax'))
            if not money_ok(cur): skipped += 1; continue
            add(name, n, ev.get('PostedDate') or '', typ, ev.get('AmazonOrderId') or '', '', 0, total=v,
                descr=ev.get('CouponId') or ev.get('DealDescription') or ev.get('RetrochargeEventType') or '', channel=ev.get('MarketplaceName') or 'Amazon')
    return out, skipped
