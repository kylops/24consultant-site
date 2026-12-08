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

setting = lambda k: None      # the app plugs in its settings table (Twilio keys entered in the portal)
def env(k, d=None):
    v = os.environ.get(k)
    if v: return v
    try: v = setting(k.lower())
    except Exception: v = None
    return v or d

def has_email(): return bool(env('SMTP_HOST') and env('SMTP_USER'))
def has_verify(): return bool(env('TWILIO_SID') and env('TWILIO_TOKEN') and env('TWILIO_VERIFY_SID'))
def has_sms(): return bool(env('TWILIO_SID') and env('TWILIO_TOKEN') and (env('TWILIO_FROM') or env('TWILIO_MSG_SID')))

def norm_phone(p):
    """E.164: '+' and 8-15 digits. Accepts spaces, dashes, brackets, a leading 00."""
    p = re.sub(r'[\s\-().]', '', p or '')
    if p.startswith('00'): p = '+' + p[2:]
    if re.fullmatch(r'[2-9]\d{9}', p): p = '+1' + p                 # 514 969 9517 -> North American number
    elif re.fullmatch(r'1[2-9]\d{9}', p): p = '+' + p                # 1 514 969 9517
    return p if re.fullmatch(r'\+[1-9]\d{7,14}', p) else None

def mask_phone(p): return (p[:3] + '•' * max(0, len(p) - 7) + p[-4:]) if p else ''

def _post(url, data=None, js=None, headers=None, timeout=12):
    body = json.dumps(js).encode() if js is not None else urllib.parse.urlencode(data or {}).encode()
    h = {'Content-Type': 'application/json' if js is not None else 'application/x-www-form-urlencoded'}
    h.update(headers or {})
    with urllib.request.urlopen(urllib.request.Request(url, data=body, headers=h), timeout=timeout) as r:
        return r.status, r.read(2000).decode('utf-8', 'replace')

RED, INK, MUTED = '#e31937', '#111111', '#6b7280'

def email_html(title, text, link=None, button=None, lang='zh'):
    """Branded HTML version of a notification: black header with the 24consultant wordmark, red accent,
    'Label: value' lines as a neat table, '- ' lines as a list, and a red button to the portal."""
    import html as H
    e = lambda s: H.escape(s or '')
    out, rows, items = [], [], []
    def flush():
        if rows:
            out.append('<table role="presentation" cellpadding="0" cellspacing="0" style="width:100%%;background:#f8f9fb;border-left:3px solid %s;border-radius:6px;margin:6px 0 16px">%s</table>' % (RED, ''.join(rows))); rows.clear()
        if items:
            out.append('<table role="presentation" cellpadding="0" cellspacing="0" style="width:100%%;border:1px solid #eee;border-radius:6px;margin:6px 0 16px">%s</table>'
                       % ''.join('<tr><td style="padding:8px 14px;border-bottom:1px solid #f1f1f1;font-size:14px;color:%s">%s</td></tr>' % (INK, e(i)) for i in items)); items.clear()
    for n, ln in enumerate((text or '').split('\n')):
        s = ln.strip()
        if not s: flush(); continue
        if s.startswith('- '): items.append(s[2:]); continue
        k, sep, v = s.partition(': ')
        if not sep: k, sep, v = s.partition('：')
        if sep and 0 < len(k) <= 28 and v:
            if items: flush()
            rows.append('<tr><td style="padding:8px 14px;color:%s;font-size:12px;white-space:nowrap;vertical-align:top;width:1%%">%s</td><td style="padding:8px 14px 8px 0;color:%s;font-size:14px;font-weight:600">%s</td></tr>' % (MUTED, e(k), INK, e(v)))
            continue
        flush()
        out.append('<p style="margin:0 0 10px;color:#333;font-size:14px;line-height:1.65">%s</p>' % e(s))
    flush()
    table, paras = '', out
    btn = ('<a href="%s" style="display:inline-block;background:%s;color:#ffffff;text-decoration:none;font-weight:700;font-size:14px;padding:12px 22px;border-radius:8px">%s</a>'
           % (e(link), RED, e(button or {'zh': '打开 Portal', 'en': 'Open the portal', 'fr': 'Ouvrir le portail'}.get(lang, 'Open the portal')))) if link else ''
    return ('<!doctype html><html lang="%(lg)s"><body style="margin:0;padding:0;background:#f3f4f6">'
            '<table role="presentation" width="100%%" cellpadding="0" cellspacing="0" style="background:#f3f4f6;padding:24px 12px"><tr><td align="center">'
            '<table role="presentation" width="100%%" cellpadding="0" cellspacing="0" style="max-width:600px;background:#ffffff;border-radius:12px;overflow:hidden;font-family:-apple-system,BlinkMacSystemFont,\'Segoe UI\',\'PingFang SC\',\'Microsoft YaHei\',Arial,sans-serif">'
            '<tr><td style="background:#000;border-top:4px solid %(r)s;padding:18px 28px"><span style="font-size:24px;font-weight:300;color:%(r)s;letter-spacing:.3px">24</span><span style="font-size:24px;font-weight:300;color:#fff;letter-spacing:.3px">consultant</span>'
            '<span style="font-size:10px;color:#9ca3af;letter-spacing:3px;margin-left:10px;vertical-align:4px">PORTAL</span></td></tr>'
            '<tr><td style="padding:26px 28px 8px"><h1 style="margin:0 0 14px;font-size:20px;line-height:1.35;color:%(k)s">%(t)s</h1>%(tb)s%(p)s<div style="margin:18px 0 8px">%(b)s</div></td></tr>'
            '<tr><td style="padding:16px 28px 22px;border-top:1px solid #f0f0f0;color:#9ca3af;font-size:11px;line-height:1.6">Deux-Quatre Consultant · portal.24consultant.ca<br>'
            '%(f)s</td></tr>'
            '</table></td></tr></table></body></html>') % dict(r=RED, k=INK, t=e(title), tb=table, p=''.join(paras), b=btn, f=FOOT.get(lang, FOOT['en']), lg=lang)

FOOT = {'zh': '这是系统自动发出的通知，可以在“我的账户 → 通知与语言”里调整接收方式和语言。',
        'en': 'Automatic notification. Change how you receive these, and their language, in My account → Notifications &amp; language.',
        'fr': 'Notification automatique. Modifiez la réception et la langue dans Mon compte → Notifications et langue.'}

CODE_TXT = {'zh': ('你的验证码', '{m} 分钟内有效', '如果不是你本人操作，请忽略这封邮件；为了安全，建议修改密码。'),
            'en': ('Your code', 'Valid for {m} minutes', "If this wasn't you, ignore this email. To be safe, change your password."),
            'fr': ('Votre code', 'Valable {m} minutes', 'Si ce n’était pas vous, ignorez ce courriel. Par sécurité, changez votre mot de passe.')}

def code_email_html(title, intro, code, minutes, lang='zh'):
    """A one-time code, big and centred, with how long it lasts and what to do if it wasn't you."""
    import html as H
    e = lambda s: H.escape(s or '')
    lab, valid, note = CODE_TXT.get(lang, CODE_TXT['en'])
    spaced = ' '.join([code[:3], code[3:]]) if len(code) == 6 else code
    return ('<!doctype html><html lang="%(lg)s"><body style="margin:0;padding:0;background:#f3f4f6">'
            '<div style="display:none;max-height:0;overflow:hidden">%(lab)s: %(code)s</div>'
            '<table role="presentation" width="100%%" cellpadding="0" cellspacing="0" style="background:#f3f4f6;padding:24px 12px"><tr><td align="center">'
            '<table role="presentation" width="100%%" cellpadding="0" cellspacing="0" style="max-width:520px;background:#ffffff;border-radius:14px;overflow:hidden;font-family:-apple-system,BlinkMacSystemFont,\'Segoe UI\',\'PingFang SC\',\'Microsoft YaHei\',Arial,sans-serif">'
            '<tr><td style="background:#000;border-top:4px solid %(r)s;padding:18px 28px"><span style="font-size:24px;font-weight:300;color:%(r)s">24</span><span style="font-size:24px;font-weight:300;color:#fff">consultant</span>'
            '<span style="font-size:10px;color:#9ca3af;letter-spacing:3px;margin-left:10px;vertical-align:4px">PORTAL</span></td></tr>'
            '<tr><td align="center" style="padding:34px 28px 6px"><h1 style="margin:0 0 10px;font-size:21px;line-height:1.35;color:%(k)s;text-align:center">%(t)s</h1>'
            '%(intro)s</td></tr>'
            '<tr><td align="center" style="padding:10px 28px 4px"><div style="font-size:12px;letter-spacing:2px;text-transform:uppercase;color:%(m)s;margin-bottom:10px">%(lab)s</div>'
            '<table role="presentation" cellpadding="0" cellspacing="0" style="margin:0 auto"><tr><td style="background:#f8f9fb;border:1px solid #e5e7eb;border-radius:12px;padding:18px 30px;'
            'font-family:\'SF Mono\',Menlo,Consolas,monospace;font-size:38px;font-weight:700;letter-spacing:8px;color:%(k)s;text-align:center">%(sp)s</td></tr></table>'
            '<div style="font-size:13px;color:%(m)s;margin-top:12px">⏱ %(valid)s</div></td></tr>'
            '<tr><td style="padding:22px 36px 30px"><div style="border-top:1px solid #f0f0f0;padding-top:18px;font-size:13px;line-height:1.65;color:%(m)s;text-align:center">%(note)s</div></td></tr>'
            '<tr><td style="padding:14px 28px 20px;background:#fafafa;color:#9ca3af;font-size:11px;line-height:1.6;text-align:center">Deux-Quatre Consultant · portal.24consultant.ca</td></tr>'
            '</table></td></tr></table></body></html>') % dict(r=RED, k=INK, m=MUTED, t=e(title), lab=e(lab), code=e(code), sp=e(spaced),
                                                             valid=e(valid.format(m=minutes)), note=e(note), lg=lang,
                                                             intro=('<p style="margin:0;font-size:14px;line-height:1.6;color:#444;text-align:center">%s</p>' % e(intro)) if intro else '')

def send_code_email(to, title, code, minutes=10, intro='', lang='zh'):
    lab, valid, note = CODE_TXT.get(lang, CODE_TXT['en'])
    text = '%s\n\n%s: %s\n%s\n\n%s' % (intro or title, lab, code, valid.format(m=minutes), note)
    return send_email(to, title, text, html=code_email_html(title, intro, code, minutes, lang), lang=lang)

def user_lang(u):
    """the language a person reads notifications in: their own setting, else Chinese for +86 numbers, else English"""
    u = dict(u) if u else {}
    return u.get('lang') if u.get('lang') in ('zh', 'en', 'fr') else ('zh' if (u.get('phone') or '').startswith('+86') else 'en')

def pick(v, lang):
    """a message part may be one string, {'zh':..,'en':..,'fr':..}, or a function of the language"""
    if callable(v): return v(lang)
    if isinstance(v, dict): return v.get(lang) or v.get('en') or v.get('zh') or ''
    return v

def send_email(to, subject, text, attachments=None, reply_to=None, html=None, link=None, button=None, lang='zh'):
    """attachments: list of (filename, bytes, 'type/subtype'); an HTML version is always added"""
    if not (has_email() and to): return False
    m = EmailMessage(); m['From'] = env('SMTP_FROM') or env('SMTP_USER'); m['To'] = to; m['Subject'] = subject
    if reply_to: m['Reply-To'] = reply_to
    m.set_content(text + (f'\n\n{link}' if link else ''))
    m.add_alternative(html or email_html(subject, text, link, button, lang), subtype='html')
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
sms_ok = lambda: True        # the app replaces this with its daily-allowance check

def deliver(u, title, text, link=None):
    """u: dict with username, notify_email, phone, wechat_key, notify_ch. Returns {channel: ok/None}."""
    u = dict(u); lang = user_lang(u)
    title, text = pick(title, lang), pick(text, lang)
    want = set((u.get('notify_ch') or 'email,sms').split(','))
    if 'sms' in want and not (has_sms() and sms_ok()):
        # no SMS provider that can send free text (Firebase only sends sign-in codes), or today's SMS allowance is
        # used up: the text goes out as an email instead, once
        want.discard('sms'); want.add('email')
    res = {}
    jobs = [('email', lambda: send_email(u.get('notify_email') or (u.get('username') if '@' in (u.get('username') or '') else None), title, text, link=link, lang=lang)),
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
