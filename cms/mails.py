"""E-mails the website admin sends, fully in one language: subject, header, body, button and footer.
- To someone who filled in a form on the website: the language of the page they used (9 languages).
- To the team (new message alert, account set-up): the admin language (CMS_LANG, default Chinese)."""
import html as H

LANGS9 = ('en', 'fr', 'zh', 'zh-hant', 'es', 'it', 'de', 'ja', 'pt')
SITE = 'https://www.24consultant.ca'

# subject, greeting, contact body, application body, "your message" label, footer, button
CONFIRM = {
 'en': ('We received your message — 24 Consultant', 'Hello {name},',
        'Thank you for contacting 24 Consultant. We have received your message and will reply within 24 hours on business days.',
        'Thank you for applying for {role}. We have received your application and CV. If your profile matches the role, we will contact you to arrange a conversation.',
        'Your message', 'You receive this e-mail because this address was entered in a form on 24consultant.ca. If it was not you, you can ignore it.', 'Visit our website'),
 'fr': ('Nous avons bien reçu votre message — 24 Consultant', 'Bonjour {name},',
        'Merci d’avoir communiqué avec 24 Consultant. Nous avons bien reçu votre message et vous répondrons dans les 24 heures ouvrables.',
        'Merci d’avoir postulé au poste {role}. Nous avons bien reçu votre candidature et votre CV. Si votre profil correspond au poste, nous vous contacterons pour organiser un échange.',
        'Votre message', 'Vous recevez ce courriel parce que cette adresse a été saisie dans un formulaire sur 24consultant.ca. Si ce n’était pas vous, vous pouvez l’ignorer.', 'Visiter notre site'),
 'zh': ('我们已收到你的留言 — 24 Consultant', '{name}，你好：',
        '感谢你联系 24 Consultant。我们已经收到你的留言，会在工作日 24 小时内回复你。',
        '感谢你申请「{role}」职位。我们已经收到你的申请和简历。如果你的背景和职位匹配，我们会联系你安排面谈。',
        '你的留言', '你收到这封邮件，是因为有人在 24consultant.ca 的表单里填写了这个邮箱。如果不是你本人，请忽略。', '访问我们的网站'),
 'zh-hant': ('我們已收到你的留言 — 24 Consultant', '{name}，你好：',
        '感謝你聯絡 24 Consultant。我們已經收到你的留言，會在工作日 24 小時內回覆你。',
        '感謝你應徵「{role}」職位。我們已經收到你的申請和履歷。如果你的背景和職位相符，我們會聯絡你安排面談。',
        '你的留言', '你收到這封郵件，是因為有人在 24consultant.ca 的表單裡填寫了這個電子郵件地址。如果不是你本人，請忽略。', '瀏覽我們的網站'),
 'es': ('Hemos recibido su mensaje — 24 Consultant', 'Hola, {name}:',
        'Gracias por contactar con 24 Consultant. Hemos recibido su mensaje y le responderemos en un plazo de 24 horas hábiles.',
        'Gracias por su candidatura al puesto de {role}. Hemos recibido su solicitud y su CV. Si su perfil encaja con el puesto, nos pondremos en contacto para organizar una conversación.',
        'Su mensaje', 'Recibe este correo porque esta dirección se introdujo en un formulario de 24consultant.ca. Si no fue usted, puede ignorarlo.', 'Visitar nuestro sitio'),
 'it': ('Abbiamo ricevuto il tuo messaggio — 24 Consultant', 'Gentile {name},',
        'grazie per aver contattato 24 Consultant. Abbiamo ricevuto il tuo messaggio e ti risponderemo entro 24 ore lavorative.',
        'grazie per esserti candidato/a per il ruolo di {role}. Abbiamo ricevuto la tua candidatura e il tuo CV. Se il tuo profilo è in linea con il ruolo, ti contatteremo per fissare un colloquio.',
        'Il tuo messaggio', 'Ricevi questa e-mail perché questo indirizzo è stato inserito in un modulo su 24consultant.ca. Se non sei stato tu, puoi ignorarla.', 'Visita il nostro sito'),
 'de': ('Wir haben Ihre Nachricht erhalten — 24 Consultant', 'Guten Tag {name},',
        'vielen Dank für Ihre Nachricht an 24 Consultant. Wir haben sie erhalten und antworten Ihnen an Werktagen innerhalb von 24 Stunden.',
        'vielen Dank für Ihre Bewerbung als {role}. Wir haben Ihre Bewerbung und Ihren Lebenslauf erhalten. Wenn Ihr Profil zur Stelle passt, melden wir uns, um ein Gespräch zu vereinbaren.',
        'Ihre Nachricht', 'Sie erhalten diese E-Mail, weil diese Adresse in ein Formular auf 24consultant.ca eingegeben wurde. Falls Sie das nicht waren, können Sie sie ignorieren.', 'Zu unserer Website'),
 'ja': ('メッセージを受け付けました — 24 Consultant', '{name} 様',
        '24 Consultant へのお問い合わせありがとうございます。メッセージを受け付けました。営業日の 24 時間以内にご返信いたします。',
        '「{role}」へのご応募ありがとうございます。応募内容と履歴書を受け付けました。ご経歴がポジションに合う場合は、面談の日程調整のためご連絡いたします。',
        'お問い合わせ内容', 'このメールは、24consultant.ca のフォームにこのアドレスが入力されたため送信されています。お心当たりがない場合は破棄してください。', 'ウェブサイトを見る'),
 'pt': ('Recebemos sua mensagem — 24 Consultant', 'Olá, {name},',
        'obrigado por entrar em contato com a 24 Consultant. Recebemos sua mensagem e responderemos em até 24 horas úteis.',
        'obrigado por se candidatar à vaga de {role}. Recebemos sua candidatura e seu currículo. Se o seu perfil corresponder à vaga, entraremos em contato para agendar uma conversa.',
        'Sua mensagem', 'Você recebeu este e-mail porque este endereço foi informado em um formulário em 24consultant.ca. Se não foi você, pode ignorá-lo.', 'Visitar nosso site'),
}
HTML_LANG = {'zh': 'zh-Hans', 'zh-hant': 'zh-Hant'}
SITE_PATH = {'en': ''}

# the team's alerts and account e-mails: subject templates, labels, footer, button
TEAM = {
 'zh': dict(contact='官网新留言：{name}', apply='新求职申请：{role} — {name}', labels=dict(name='姓名', email='邮箱', phone='电话', company='公司', role='职位', lang='页面语言'),
            foot='这是 24 Consultant 官网后台自动发出的通知。', button='打开官网后台', setup='设置你的 24 Consultant 官网后台账户', reset='重设 24 Consultant 官网后台密码',
            setup_text='点下面的按钮设置密码，48 小时内有效。', setup_btn='设置密码'),
 'en': dict(contact='New website message: {name}', apply='New job application: {role} — {name}', labels=dict(name='Name', email='Email', phone='Phone', company='Company', role='Position', lang='Page language'),
            foot='Automatic notification from the 24 Consultant website admin.', button='Open the website admin', setup='Set up your 24 Consultant website admin account', reset='Reset your 24 Consultant website admin password',
            setup_text='Use the button below to set your password. The link is valid for 48 hours.', setup_btn='Set password'),
 'fr': dict(contact='Nouveau message du site : {name}', apply='Nouvelle candidature : {role} — {name}', labels=dict(name='Nom', email='Courriel', phone='Téléphone', company='Entreprise', role='Poste', lang='Langue de la page'),
            foot='Notification automatique de l’administration du site 24 Consultant.', button='Ouvrir l’administration du site', setup='Configurez votre compte d’administration du site 24 Consultant', reset='Réinitialisez votre mot de passe d’administration du site 24 Consultant',
            setup_text='Utilisez le bouton ci-dessous pour choisir votre mot de passe. Le lien est valable 48 heures.', setup_btn='Choisir le mot de passe'),
}

RED, INK, MUTED = '#e31937', '#111111', '#6b7280'


def shell(lang, title, body_html, foot, button=None, link=None):
    """the branded frame; every word in it comes from the caller, in one language"""
    e = H.escape
    btn = ('<div style="margin:22px 0 6px"><a href="%s" style="display:inline-block;background:%s;color:#fff;text-decoration:none;font-weight:700;font-size:14px;padding:12px 22px;border-radius:8px">%s</a></div>'
           % (e(link), RED, e(button))) if link and button else ''
    return ('<!doctype html><html lang="%s"><body style="margin:0;padding:0;background:#f3f4f6">'
            '<table role="presentation" width="100%%" cellpadding="0" cellspacing="0" style="background:#f3f4f6;padding:24px 12px"><tr><td align="center">'
            '<table role="presentation" width="100%%" cellpadding="0" cellspacing="0" style="max-width:600px;background:#fff;border-radius:12px;overflow:hidden;font-family:-apple-system,BlinkMacSystemFont,\'Segoe UI\',\'PingFang SC\',\'Hiragino Sans\',\'Microsoft YaHei\',Arial,sans-serif">'
            '<tr><td style="background:#000;border-top:4px solid %s;padding:18px 28px"><span style="font-size:24px;font-weight:300;color:%s">24</span><span style="font-size:24px;font-weight:300;color:#fff">consultant</span></td></tr>'
            '<tr><td style="padding:26px 28px 8px"><h1 style="margin:0 0 14px;font-size:20px;line-height:1.35;color:%s">%s</h1>%s%s</td></tr>'
            '<tr><td style="padding:16px 28px 22px;border-top:1px solid #f0f0f0;color:#9ca3af;font-size:11px;line-height:1.6">Deux-Quatre Consultant · 24consultant.ca<br>%s</td></tr>'
            '</table></td></tr></table></body></html>') % (HTML_LANG.get(lang, lang), RED, RED, INK, e(title), body_html, btn, e(foot))


def p(s): return '<p style="margin:0 0 12px;color:#333;font-size:14px;line-height:1.65">%s</p>' % H.escape(s)


def confirmation(row):
    """-> (subject, text, html) for the person who filled in the form, in the language of the page they used"""
    lang = row.get('lang') if row.get('lang') in CONFIRM else 'en'
    subj, hi, c_body, a_body, lab, foot, btn = CONFIRM[lang]
    body = (a_body if row['kind'] == 'apply' else c_body).format(role=row.get('role') or '', name=row['name'])
    parts = [hi.format(name=row['name']), body]
    html_ = p(parts[0]) + p(parts[1])
    text = '\n\n'.join(parts)
    if row.get('message'):
        html_ += ('<div style="margin:16px 0 4px;font-size:12px;color:%s">%s</div><div style="background:#f8f9fb;border-left:3px solid %s;border-radius:6px;padding:10px 14px;'
                  'white-space:pre-wrap;font-size:14px;color:#333">%s</div>') % (MUTED, H.escape(lab), RED, H.escape(row['message'][:3000]))
        text += '\n\n%s:\n%s' % (lab, row['message'][:3000])
    link = SITE + ('' if lang == 'en' else '/' + lang + '/')
    text += '\n\n' + link + '\n\n—\nDeux-Quatre Consultant · 24consultant.ca\n' + foot
    return subj, text, shell(lang, subj.split(' — ')[0], html_, foot, btn, link)


def team_alert(row, lang, link):
    """-> (subject, text, html) for the team's inbox"""
    t = TEAM.get(lang, TEAM['zh'])
    subj = (t['apply'] if row['kind'] == 'apply' else t['contact']).format(name=row['name'], role=row.get('role') or '')
    lines = [(t['labels'][k], row.get(k)) for k in ('name', 'email', 'phone', 'company', 'role', 'lang') if row.get(k)]
    rows = ''.join('<tr><td style="padding:8px 14px;color:%s;font-size:12px;white-space:nowrap;width:1%%">%s</td><td style="padding:8px 14px 8px 0;color:%s;font-size:14px;font-weight:600">%s</td></tr>'
                   % (MUTED, H.escape(k), INK, H.escape(v)) for k, v in lines)
    html_ = '<table role="presentation" cellpadding="0" cellspacing="0" style="width:100%%;background:#f8f9fb;border-left:3px solid %s;border-radius:6px;margin:6px 0 16px">%s</table>' % (RED, rows)
    if row.get('message'): html_ += '<div style="white-space:pre-wrap;font-size:14px;color:#333;line-height:1.6">%s</div>' % H.escape(row['message'][:5000])
    text = '\n'.join('%s: %s' % kv for kv in lines) + (('\n\n' + row['message']) if row.get('message') else '') + '\n\n' + link + '\n\n—\n' + t['foot']
    return subj, text, shell(lang, subj, html_, t['foot'], t['button'], link)


def account_mail(kind, lang, link):
    t = TEAM.get(lang, TEAM['zh'])
    subj = t['setup'] if kind == 'setup' else t['reset']
    text = t['setup_text'] + '\n\n' + link + '\n\n—\n' + t['foot']
    return subj, text, shell(lang, subj, p(t['setup_text']), t['foot'], t['setup_btn'], link)
