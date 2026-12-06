"""Outgoing notifications: e-mail, SMS (Twilio, works worldwide) and WeChat.

All credentials come from /etc/24portal.env — nothing is stored in the repository:
  SMTP_HOST, SMTP_PORT, SMTP_USER, SMTP_PASS, SMTP_FROM   e-mail
  TWILIO_SID, TWILIO_TOKEN, TWILIO_FROM (or TWILIO_MSG_SID) SMS notifications
  TWILIO_VERIFY_SID                                         SMS sign-in codes via Twilio Verify (optional)
WeChat needs no server credential: each person pastes their own key on /me/notify
  - PushPlus token (pushplus.plus, follow the official account, copy token)  -> personal WeChat
  - ServerChan SendKey (sct.ftqq.com, starts with SCT)                        -> personal WeChat
  - WeCom group-bot webhook URL (qyapi.weixin.qq.com/...webhook/send?key=...) -> 企业微信 group
"""
import os, re, json, threading, smtplib, base64, logging, urllib.request, urllib.parse, urllib.error
from email.message import EmailMessage

log = logging.getLogger('notify')

def env(k, d=None): return os.environ.get(k, d)

def has_email(): return bool(env('SMTP_HOST') and env('SMTP_USER'))
def has_verify(): return bool(env('TWILIO_SID') and env('TWILIO_TOKEN') and env('TWILIO_VERIFY_SID'))
def has_sms(): return bool(env('TWILIO_SID') and env('TWILIO_TOKEN') and (env('TWILIO_FROM') or env('TWILIO_MSG_SID')))

def norm_phone(p):
    """E.164: '+' and 8-15 digits. Accepts spaces, dashes, brackets, a leading 00."""
    p = re.sub(r'[\s\-().]', '', p or '')
    if p.startswith('00'): p = '+' + p[2:]
    return p if re.fullmatch(r'\+[1-9]\d{7,14}', p) else None

def mask_phone(p): return (p[:3] + '•' * max(0, len(p) - 7) + p[-4:]) if p else ''

def _post(url, data=None, js=None, headers=None, timeout=12):
    body = json.dumps(js).encode() if js is not None else urllib.parse.urlencode(data or {}).encode()
    h = {'Content-Type': 'application/json' if js is not None else 'application/x-www-form-urlencoded'}
    h.update(headers or {})
    with urllib.request.urlopen(urllib.request.Request(url, data=body, headers=h), timeout=timeout) as r:
        return r.status, r.read(2000).decode('utf-8', 'replace')

def send_email(to, subject, text, attachments=None, reply_to=None):
    """attachments: list of (filename, bytes, 'type/subtype')"""
    if not (has_email() and to): return False
    m = EmailMessage(); m['From'] = env('SMTP_FROM') or env('SMTP_USER'); m['To'] = to; m['Subject'] = subject
    if reply_to: m['Reply-To'] = reply_to
    m.set_content(text)
    for fn, data, mime in attachments or []:
        mt, st = mime.split('/', 1); m.add_attachment(data, maintype=mt, subtype=st, filename=fn)
    with smtplib.SMTP(env('SMTP_HOST'), int(env('SMTP_PORT', '587')), timeout=15) as s:
        s.ehlo(env('SMTP_HELO', 'portal.24consultant.ca')); s.starttls(); s.ehlo(env('SMTP_HELO', 'portal.24consultant.ca'))
        if env('SMTP_PASS'): s.login(env('SMTP_USER'), env('SMTP_PASS'))   # no password = Google Workspace SMTP relay (IP allow-list)
        s.send_message(m)
    return True

def send_sms(phone, text):
    phone = norm_phone(phone)
    if not (has_sms() and phone): return False
    sid = env('TWILIO_SID')
    d = {'To': phone, 'Body': text[:600]}
    if env('TWILIO_MSG_SID'): d['MessagingServiceSid'] = env('TWILIO_MSG_SID')
    else: d['From'] = env('TWILIO_FROM')
    auth = base64.b64encode(f"{sid}:{env('TWILIO_TOKEN')}".encode()).decode()
    st, _ = _post(f'https://api.twilio.com/2010-04-01/Accounts/{sid}/Messages.json', d, headers={'Authorization': 'Basic ' + auth})
    return st < 300

def _tw_auth():
    return {'Authorization': 'Basic ' + base64.b64encode(f"{env('TWILIO_SID')}:{env('TWILIO_TOKEN')}".encode()).decode()}

def verify_start(phone, lang='zh'):
    """Twilio Verify sends the code itself (own sender pool, works in China / everywhere, no number needed)"""
    loc = {'zh': 'zh-CN', 'en': 'en', 'fr': 'fr'}.get(lang, 'en')
    st, _ = _post(f"https://verify.twilio.com/v2/Services/{env('TWILIO_VERIFY_SID')}/Verifications", {'To': phone, 'Channel': 'sms', 'Locale': loc}, headers=_tw_auth())
    return st < 300

def verify_check(phone, code):
    try:
        st, r = _post(f"https://verify.twilio.com/v2/Services/{env('TWILIO_VERIFY_SID')}/VerificationCheck", {'To': phone, 'Code': code}, headers=_tw_auth())
    except urllib.error.HTTPError: return False
    return st < 300 and '"status":"approved"' in r.replace(' ', '')

def wechat_kind(key):
    key = (key or '').strip()
    if key.startswith('https://qyapi.weixin.qq.com/cgi-bin/webhook/send?key='): return 'wecom'
    if re.fullmatch(r'sctp\d+t\w{6,}', key): return 'serverchan3'
    if re.fullmatch(r'SCT\w{10,}', key): return 'serverchan'
    if re.fullmatch(r'[0-9a-zA-Z]{24,40}', key): return 'pushplus'
    return None

def send_wechat(key, title, text, link=None):
    """returns True when the WeChat service accepted the message"""
    import html as _h
    key = (key or '').strip(); k = wechat_kind(key)
    if not k: return False
    if k == 'pushplus':
        body = '<div style="font-size:15px;line-height:1.6">' + _h.escape(text).replace('\n', '<br>') + '</div>'
        if link: body += '<p><a href="%s">%s</a></p>' % (_h.escape(link, quote=True), _h.escape(link))
        st, r = _post('https://www.pushplus.plus/send', js={'token': key, 'title': title[:100], 'content': body, 'template': 'html', 'channel': 'wechat'})
        try: return st < 300 and json.loads(r).get('code') == 200
        except ValueError: return False
    md = text.replace('\n', '\n\n') + (f'\n\n[{link}]({link})' if link else '')
    if k == 'serverchan3':
        uid = re.match(r'sctp(\d+)t', key).group(1)
        st, r = _post(f'https://{uid}.push.ft07.com/send/{key}.send', js={'title': title[:32], 'desp': md})
        try: return st < 300 and json.loads(r).get('code') == 0
        except ValueError: return False
    if k == 'serverchan':
        st, r = _post(f'https://sctapi.ftqq.com/{key}.send', {'title': title[:32], 'desp': md})
        try: return st < 300 and json.loads(r).get('code') == 0
        except ValueError: return st < 300
    st, r = _post(key, js={'msgtype': 'text', 'text': {'content': f'{title}\n{text}' + (f'\n{link}' if link else '')}})
    return st < 300 and '"errcode":0' in r.replace(' ', '')

CHANNELS = ('email', 'sms', 'wechat')

def deliver(u, title, text, link=None):
    """u: dict with username, notify_email, phone, wechat_key, notify_ch. Returns {channel: ok/None}."""
    u = dict(u)
    want = set((u.get('notify_ch') or 'email,sms,wechat').split(','))
    res = {}
    jobs = [('email', lambda: send_email(u.get('notify_email') or (u.get('username') if '@' in (u.get('username') or '') else None), title, text + (f'\n\n{link}' if link else ''))),
            ('sms', lambda: send_sms(u.get('phone'), f'{title}\n{text[:300]}' + (f'\n{link}' if link else ''))),
            ('wechat', lambda: send_wechat(u.get('wechat_key'), title, text, link))]
    for ch, fn in jobs:
        if ch not in want: continue
        try: res[ch] = fn()
        except Exception as e_:
            res[ch] = False; log.warning('notify %s to %s failed: %s', ch, u.get('username'), e_)
    return res

def deliver_async(users, title, text, link=None):
    users = [dict(u) for u in users]
    def run():
        for u in users: deliver(u, title, text, link)
    threading.Thread(target=run, daemon=True).start()
