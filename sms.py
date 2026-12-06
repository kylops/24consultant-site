"""SMS providers behind one small interface, so the provider can be swapped later.

Today: Firebase Phone Auth. Firebase only sends sign-in codes, and it sends them from the browser
(the Firebase JS SDK + reCAPTCHA); the server checks the Firebase ID token afterwards and counts
how many codes went out today, because only the first 10 SMS per day are free.
Notification texts need a provider that can send any message (Twilio and the like); until one is
configured, the 'SMS' notification channel is delivered by email instead.
"""
import base64, json, time, urllib.request
from datetime import date

PROVIDERS = {
    'firebase': dict(name='Google Firebase', login_codes=True, notifications=False),
    'twilio': dict(name='Twilio', login_codes=True, notifications=True),       # reserved for later
}

def provider(get):
    """get(key) -> setting value. Firebase is used when its web config is filled in."""
    p = (get('sms_provider') or '').strip()
    if p in PROVIDERS: return p
    return 'firebase' if firebase_config(get) else None

def firebase_config(get):
    c = dict(apiKey=(get('firebase_api_key') or '').strip(), authDomain=(get('firebase_auth_domain') or '').strip(),
             projectId=(get('firebase_project_id') or '').strip())
    if c['projectId'] and not c['authDomain']: c['authDomain'] = c['projectId'] + '.firebaseapp.com'
    return c if c['apiKey'] and c['projectId'] else None

def daily_limit(get):
    try: return max(int(get('sms_daily_limit') or 10), 0)
    except ValueError: return 10

def monthly_limit(get):
    try: return max(int(get('sms_monthly_limit') or 200), 0)
    except ValueError: return 200

def month_key(): return 'sms_month:' + date.today().strftime('%Y-%m')

def used_month(get):
    try: return int(get(month_key()) or 0)
    except ValueError: return 0

# ---- daily counter (stored in the settings table so every worker sees the same number) ----
def _key(): return 'sms_count:' + date.today().isoformat()

def used_today(get):
    try: return int(get(_key()) or 0)
    except ValueError: return 0

def take(get, put):
    """reserve one SMS for today. -> True if still inside the daily allowance."""
    n, m = used_today(get), used_month(get)
    if n >= daily_limit(get) or m >= monthly_limit(get): return False
    put(_key(), str(n + 1)); put(month_key(), str(m + 1)); return True

# ---- Firebase ID token check (RS256, Google's public certificates) ----
_CERT_URL = 'https://www.googleapis.com/robot/v1/metadata/x509/securetoken@system.gserviceaccount.com'
_certs = {'at': 0, 'keys': {}}

def _b64(s): return base64.urlsafe_b64decode(s + '=' * (-len(s) % 4))

def _google_certs():
    if time.time() - _certs['at'] > 3600 or not _certs['keys']:
        with urllib.request.urlopen(_CERT_URL, timeout=10) as r: _certs['keys'] = json.loads(r.read().decode())
        _certs['at'] = time.time()
    return _certs['keys']

def verify_firebase_token(token, project_id):
    """-> the verified phone number (E.164) from a Firebase ID token, or raises ValueError"""
    from cryptography import x509
    from cryptography.hazmat.primitives import hashes
    from cryptography.hazmat.primitives.asymmetric import padding
    try:
        h64, p64, s64 = token.split('.')
        head, body = json.loads(_b64(h64)), json.loads(_b64(p64))
    except Exception: raise ValueError('bad token')
    if head.get('alg') != 'RS256': raise ValueError('bad alg')
    pem = _google_certs().get(head.get('kid'))
    if not pem: raise ValueError('unknown key')
    pub = x509.load_pem_x509_certificate(pem.encode()).public_key()
    try: pub.verify(_b64(s64), (h64 + '.' + p64).encode(), padding.PKCS1v15(), hashes.SHA256())
    except Exception: raise ValueError('bad signature')
    now = time.time()
    if body.get('aud') != project_id or body.get('iss') != 'https://securetoken.google.com/' + project_id: raise ValueError('wrong project')
    if body.get('exp', 0) < now - 30 or body.get('iat', now) > now + 300 or body.get('auth_time', now) > now + 300: raise ValueError('expired')
    if body.get('firebase', {}).get('sign_in_provider') != 'phone' or not body.get('phone_number'): raise ValueError('not a phone sign-in')
    return body['phone_number']
