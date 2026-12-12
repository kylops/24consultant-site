"""Amazon Selling Partner API (SP-API) and Amazon Ads API: credentials, tokens and a few read calls.
Credentials are stored per company, encrypted with a key derived from the portal's secret key."""
import json, time, base64, hashlib, urllib.request, urllib.parse, urllib.error
from cryptography.fernet import Fernet, InvalidToken

LWA_TOKEN = 'https://api.amazon.com/auth/o2/token'
SP_HOST = {'na': 'https://sellingpartnerapi-na.amazon.com', 'eu': 'https://sellingpartnerapi-eu.amazon.com', 'fe': 'https://sellingpartnerapi-fe.amazon.com'}
SP_SANDBOX_HOST = {'na': 'https://sandbox.sellingpartnerapi-na.amazon.com', 'eu': 'https://sandbox.sellingpartnerapi-eu.amazon.com', 'fe': 'https://sandbox.sellingpartnerapi-fe.amazon.com'}
ADS_HOST = {'na': 'https://advertising-api.amazon.com', 'eu': 'https://advertising-api-eu.amazon.com', 'fe': 'https://advertising-api-fe.amazon.com'}
ADS_AUTH = {'na': 'https://www.amazon.com/ap/oa', 'eu': 'https://eu.account.amazon.com/ap/oa', 'fe': 'https://apac.account.amazon.com/ap/oa'}
MARKETPLACES = {'A2EUQ1WTGCTBG2': 'Amazon.ca', 'ATVPDKIKX0DER': 'Amazon.com', 'A1AM78C64UM0Y8': 'Amazon.com.mx'}

_cache = {}


def _fernet(secret_key):
    return Fernet(base64.urlsafe_b64encode(hashlib.sha256(('amz:' + secret_key).encode()).digest()))

def seal(secret_key, data): return _fernet(secret_key).encrypt(json.dumps(data).encode()).decode()

def unseal(secret_key, blob):
    try: return json.loads(_fernet(secret_key).decrypt(blob.encode()))
    except (InvalidToken, ValueError, AttributeError): return {}

def keyring(keys, legacy_secret):
    """data keys (newest first) plus the old key derived from the app secret, so data sealed before still opens"""
    from cryptography.fernet import MultiFernet
    fs = []
    for k in keys:
        try: fs.append(Fernet(k.encode() if isinstance(k, str) else k))
        except Exception: pass
    return MultiFernet(fs + [_fernet(legacy_secret)])


def mask(s): return (s[:6] + '…' + s[-4:]) if s and len(s) > 12 else ('•••' if s else '')


def _req(url, data=None, headers=None, method=None, timeout=20):
    body = urllib.parse.urlencode(data).encode() if isinstance(data, dict) else data
    h = {'User-Agent': '24Portal/1.0 (Language=Python)'}
    if isinstance(data, dict): h['Content-Type'] = 'application/x-www-form-urlencoded'
    h.update(headers or {})
    try:
        with urllib.request.urlopen(urllib.request.Request(url, data=body, headers=h, method=method), timeout=timeout) as r:
            return r.status, json.loads(r.read() or b'{}')
    except urllib.error.HTTPError as e:
        try: return e.code, json.loads(e.read() or b'{}')
        except ValueError: return e.code, {}


def lwa_access_token(client_id, client_secret, refresh_token):
    key = hashlib.sha256((client_id + refresh_token).encode()).hexdigest()
    tok = _cache.get(key)
    if tok and tok[1] > time.time() + 60: return tok[0]
    st, j = _req(LWA_TOKEN, {'grant_type': 'refresh_token', 'refresh_token': refresh_token, 'client_id': client_id, 'client_secret': client_secret})
    if st != 200 or 'access_token' not in j:
        raise RuntimeError(j.get('error_description') or j.get('error') or ('HTTP %s' % st))
    _cache[key] = (j['access_token'], time.time() + int(j.get('expires_in', 3600)))
    return j['access_token']

def exchange_code(client_id, client_secret, code, redirect_uri):
    st, j = _req(LWA_TOKEN, {'grant_type': 'authorization_code', 'code': code, 'redirect_uri': redirect_uri, 'client_id': client_id, 'client_secret': client_secret})
    if st != 200 or 'refresh_token' not in j: raise RuntimeError(j.get('error_description') or j.get('error') or ('HTTP %s' % st))
    return j['refresh_token']


def sp_get(cred, path, params=None):
    tok = lwa_access_token(cred['client_id'], cred['client_secret'], cred['refresh_token'])
    hosts = SP_SANDBOX_HOST if cred.get('sandbox') else SP_HOST          # the sandbox answers with Amazon's fixed sample data
    url = hosts.get(cred.get('region', 'na'), hosts['na']) + path + ('?' + urllib.parse.urlencode(params, doseq=True) if params else '')
    st, j = _req(url, headers={'x-amz-access-token': tok, 'Accept': 'application/json'})
    if st >= 300:
        errs = j.get('errors') or [{}]
        raise RuntimeError('%s %s' % (st, errs[0].get('message') or errs[0].get('code') or ''))
    return j

def sp_test(cred):
    """returns list of (marketplace id, name, country) the seller participates in"""
    j = sp_get(cred, '/sellers/v1/marketplaceParticipations')
    out = []
    for p in j.get('payload', []):
        m = p.get('marketplace', {})
        if p.get('participation', {}).get('isParticipating'): out.append((m.get('id'), m.get('name') or MARKETPLACES.get(m.get('id'), ''), m.get('countryCode')))
    return out


def sp_orders(cred, marketplaces, days=30):
    """recent orders; in the sandbox Amazon only answers its own test case, so ask for that"""
    from datetime import datetime, timedelta, timezone
    if cred.get('sandbox'):
        params = {'MarketplaceIds': 'ATVPDKIKX0DER', 'CreatedAfter': 'TEST_CASE_200'}
    else:
        params = {'MarketplaceIds': ','.join(marketplaces) or 'A2EUQ1WTGCTBG2',
                  'CreatedAfter': (datetime.now(timezone.utc) - timedelta(days=days)).strftime('%Y-%m-%dT%H:%M:%SZ')}
    j = sp_get(cred, '/orders/v0/orders', params)
    return (j.get('payload') or {}).get('Orders') or []


def sp_call(cred, method, path, params=None, body=None):
    """any SP-API call; body is sent as JSON. Raises with Amazon's own error text."""
    tok = lwa_access_token(cred['client_id'], cred['client_secret'], cred['refresh_token'])
    hosts = SP_SANDBOX_HOST if cred.get('sandbox') else SP_HOST
    url = hosts.get(cred.get('region', 'na'), hosts['na']) + path + ('?' + urllib.parse.urlencode(params, doseq=True) if params else '')
    h = {'x-amz-access-token': tok, 'Accept': 'application/json'}
    data = None
    if body is not None:
        data = json.dumps(body).encode(); h['Content-Type'] = 'application/json'
    st, j = _req(url, data=data, headers=h, method=method)
    if st >= 300:
        errs = (j or {}).get('errors') or [{}]
        raise RuntimeError('%s %s' % (st, errs[0].get('message') or errs[0].get('code') or ''))
    return j or {}


def sp_rdt(cred, resources):
    """a Restricted Data Token for buyer names, addresses and phones (needs the Direct-to-Consumer Shipping role)"""
    tok = lwa_access_token(cred['client_id'], cred['client_secret'], cred['refresh_token'])
    hosts = SP_SANDBOX_HOST if cred.get('sandbox') else SP_HOST
    url = hosts.get(cred.get('region', 'na'), hosts['na']) + '/tokens/2021-03-01/restrictedDataToken'
    st, j = _req(url, data=json.dumps({'restrictedResources': resources}).encode(),
                 headers={'x-amz-access-token': tok, 'Accept': 'application/json', 'Content-Type': 'application/json'}, method='POST')
    if st >= 300:
        errs = (j or {}).get('errors') or [{}]
        raise RuntimeError('%s %s' % (st, errs[0].get('message') or errs[0].get('code') or ''))
    return j['restrictedDataToken']


def sp_mfn_orders(cred, marketplaces, days=7, pii=False):
    """orders we ship ourselves (FBM / MFN) changed in the last few days, whatever their status (so shipped and cancelled ones
    are seen too). Each comes back with city, province and postal code. With pii=True the call uses a Restricted Data Token,
    so the recipient's name, street and phone come too; returns (orders, error of the restricted token or '')."""
    from datetime import datetime, timedelta, timezone
    if cred.get('sandbox'):
        params = {'MarketplaceIds': 'ATVPDKIKX0DER', 'CreatedAfter': 'TEST_CASE_200'}
    else:
        params = {'MarketplaceIds': ','.join(marketplaces) or 'A2EUQ1WTGCTBG2', 'FulfillmentChannels': 'MFN',
                  'LastUpdatedAfter': (datetime.now(timezone.utc) - timedelta(days=days)).strftime('%Y-%m-%dT%H:%M:%SZ')}
    rdt, err = None, ''
    if pii:
        try: rdt = sp_rdt(cred, [{'method': 'GET', 'path': '/orders/v0/orders', 'dataElements': ['buyerInfo', 'shippingAddress']}])
        except Exception as e: err = str(e)
    hosts = SP_SANDBOX_HOST if cred.get('sandbox') else SP_HOST
    out, token = [], None
    for _ in range(10):                      # at most 10 pages of 100
        p = dict(params, NextToken=token) if token else params
        if rdt:
            url = hosts.get(cred.get('region', 'na'), hosts['na']) + '/orders/v0/orders?' + urllib.parse.urlencode(p, doseq=True)
            st, j = _req(url, headers={'x-amz-access-token': rdt, 'Accept': 'application/json'})
            if st >= 300:
                errs = (j or {}).get('errors') or [{}]
                raise RuntimeError('%s %s' % (st, errs[0].get('message') or errs[0].get('code') or ''))
        else:
            j = sp_call(cred, 'GET', '/orders/v0/orders', p)
        pl = (j or {}).get('payload') or {}
        out += pl.get('Orders') or []
        token = pl.get('NextToken')
        if not token: break
    return (out, err) if pii else out


def sp_catalog_image(cred, asin, marketplace='A2EUQ1WTGCTBG2'):
    """the main image of an ASIN from Amazon's catalog, or ''"""
    j = sp_call(cred, 'GET', '/catalog/2022-04-01/items/%s' % urllib.parse.quote(asin), {'marketplaceIds': marketplace, 'includedData': 'images'})
    for g in j.get('images') or []:
        for im in g.get('images') or []:
            if im.get('variant') == 'MAIN' and (im.get('height') or 0) <= 600: return im.get('link') or ''
        if g.get('images'): return g['images'][0].get('link') or ''
    return ''


def sp_order_items(cred, order_id):
    j = sp_call(cred, 'GET', '/orders/v0/orders/%s/orderItems' % urllib.parse.quote(order_id))
    return (j.get('payload') or {}).get('OrderItems') or []


def sp_confirm_shipment(cred, order_id, marketplace_id, items, carrier, tracking, ship_date, method=''):
    """tell Amazon an FBM order has gone out, with the tracking number. items: [(order_item_id, qty)]"""
    body = {'marketplaceId': marketplace_id, 'packageDetail': {
        'packageReferenceId': '1', 'carrierCode': carrier, 'carrierName': carrier, 'shippingMethod': method or carrier,
        'trackingNumber': tracking, 'shipDate': ship_date,
        'orderItems': [{'orderItemId': i, 'quantity': q} for i, q in items]}}
    sp_call(cred, 'POST', '/orders/v0/orders/%s/shipmentConfirmation' % urllib.parse.quote(order_id), body=body)
    return True


def ads_auth_url(cred, redirect_uri, state):
    return ADS_AUTH.get(cred.get('region', 'na'), ADS_AUTH['na']) + '?' + urllib.parse.urlencode(dict(
        client_id=cred['client_id'], scope='advertising::campaign_management', response_type='code', redirect_uri=redirect_uri, state=state))

def ads_profiles(cred):
    tok = lwa_access_token(cred['client_id'], cred['client_secret'], cred['refresh_token'])
    st, j = _req(ADS_HOST.get(cred.get('region', 'na'), ADS_HOST['na']) + '/v2/profiles',
                 headers={'Authorization': 'Bearer ' + tok, 'Amazon-Advertising-API-ClientId': cred['client_id']})
    if st >= 300: raise RuntimeError('%s %s' % (st, (j or {}).get('details') or (j or {}).get('message') or ''))
    return [(p.get('profileId'), p.get('countryCode'), (p.get('accountInfo') or {}).get('name'), (p.get('accountInfo') or {}).get('type')) for p in (j or [])]
