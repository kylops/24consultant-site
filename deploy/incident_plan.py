"""Builds the security incident response plan PDFs (zh / en / fr) for the portal's document centre."""
import html, sys
from playwright.sync_api import sync_playwright

OUT = sys.argv[1] if len(sys.argv) > 1 else '/home/claude/portal/docs'
TODAY, NEXT = '2026-12-07', '2027-06-07'

P = {
'en': dict(file='incident-response-en.pdf', title='Security Incident Response Plan', org='Deux-Quatre Consultant Inc. (24 Consultant)',
 meta=[('Version', '1.0'), ('Effective', TODAY), ('Next review', NEXT + ' (every 6 months)'), ('Owner', 'Incident Lead')],
 sections=[
  ('1. Purpose and scope', ['This plan explains how we detect, contain, investigate, report and recover from security incidents that affect our systems or the data we hold, including Amazon Information obtained through the Selling Partner API and Advertising API.',
    'It covers the portal (portal.24consultant.ca), the website and its admin (24consultant.ca, cms.24consultant.ca), the server that hosts them, staff accounts, and any device used to access them.']),
  ('2. What counts as an incident', ['Any event that may compromise the confidentiality, integrity or availability of our data or systems, for example:',
    '- unauthorized access to an account, the server or a database;', '- loss or theft of a device used to access the portal;', '- leaked passwords, API keys, tokens or credentials;',
    '- malware found on the server or a staff device;', '- Amazon buyer information or other personal information disclosed, altered or lost;', '- unexpected outage or data loss.']),
  ('3. Roles', ['Incident Lead — Kyle Liu (company administrator): decides severity, coordinates the response, approves external notifications, keeps the incident record.',
    'Technical Responder — the system administrator (Kyle Liu, or the technical contractor he appoints): investigates, contains and fixes; preserves evidence.',
    'Communications — the Incident Lead: notifies Amazon, affected people and authorities; informs staff.',
    'All staff: report any suspected incident to the Incident Lead immediately (e-mail info@24consultant.ca and phone), and do not try to investigate on their own.']),
  ('4. Response steps', ['1) Detect and report — sources: staff reports, new-device sign-in alerts, the portal activity log, fail2ban and server logs, ClamAV scans, Amazon or provider notices.',
    '2) Triage (within 2 hours) — confirm the event, decide severity: High = Amazon Information or personal information involved, or attacker access; Medium = attempted access or malware contained; Low = no data affected.',
    '3) Contain — disable affected accounts and sessions, rotate passwords and API credentials (LWA client secret, refresh tokens), block offending IPs, isolate the server if needed.',
    '4) Investigate and eradicate — find the cause and scope using logs; remove malware; patch the weakness. Preserve logs and copies before changing anything.',
    '5) Recover — restore from clean backups, verify integrity, re-enable access step by step, watch closely for 14 days.',
    '6) Review (within 14 days) — written lessons learned, actions with owners and dates, and updates to this plan.']),
  ('5. Notification', ['Amazon: any security incident involving Amazon Information is reported to security@amazon.com within 24 hours of detection, with what is known so far, followed by updates.',
    'Individuals and authorities: when personal information is involved and there is a risk of serious injury, we notify the people concerned and the Commission d’accès à l’information du Québec (Law 25) and/or the Office of the Privacy Commissioner of Canada (PIPEDA), as soon as possible.',
    'Other platforms and partners (e.g. Best Buy, payment or hosting providers) are notified as their agreements require.',
    'Every incident, including those not reported externally, is recorded in the incident register (date, description, data affected, actions, notifications, outcome) and kept for at least 2 years.']),
  ('6. Contacts', ['Incident Lead: Kyle Liu — info@24consultant.ca', 'Amazon security: security@amazon.com', 'Hosting: DigitalOcean support (cloud.digitalocean.com)',
    'Quebec privacy regulator: Commission d’accès à l’information du Québec', 'Federal privacy regulator: Office of the Privacy Commissioner of Canada']),
  ('7. Prevention in place', ['Two-step sign-in for every portal account (passkey, or password plus one-time code); passwords of at least 12 characters with letters, digits and a special character, changed every 365 days.',
    'Role-based access: staff only see the data their job needs; financial data is limited to owners and administrators.',
    'HTTPS for all traffic; Amazon API credentials stored encrypted on the server and never in code or public repositories.',
    'Server: firewall allowing only web and SSH traffic, fail2ban intrusion prevention, ClamAV malware scans, cloud firewall in front of the server, services bound to the local network only, regular security updates.',
    'Activity log of every change in the portal; alerts for sign-ins from new devices.']),
  ('8. Review and testing', ['This plan is reviewed every 6 months and after every High incident. A tabletop exercise is run once a year. Changes are recorded below.']),
 ],
 hist=('Revision history', [('1.0', TODAY, 'First version', 'Kyle Liu')]), cols=('Version', 'Date', 'Change', 'Approved by')),
'zh': dict(file='incident-response-zh.pdf', title='安全事件应急预案', org='Deux-Quatre Consultant Inc.（24 Consultant）',
 meta=[('版本', '1.0'), ('生效日期', TODAY), ('下次复查', NEXT + '（每 6 个月）'), ('负责人', '事件负责人')],
 sections=[
  ('1. 目的和范围', ['本预案说明我们如何发现、控制、调查、报告并从安全事件中恢复，范围包括我们的系统和保存的数据，以及通过亚马逊 Selling Partner API 和广告 API 获得的亚马逊信息。',
    '适用于 Portal（portal.24consultant.ca）、官网和官网后台（24consultant.ca、cms.24consultant.ca）、托管它们的服务器、员工账户，以及用来访问这些系统的任何设备。']),
  ('2. 什么算安全事件', ['任何可能破坏数据或系统的保密性、完整性或可用性的事件，例如：', '- 账户、服务器或数据库被未授权访问；', '- 用来登录 Portal 的设备丢失或被盗；', '- 密码、API 密钥、令牌等凭据泄露；',
    '- 服务器或员工设备上发现恶意软件；', '- 亚马逊买家信息或其他个人信息被泄露、篡改或丢失；', '- 意外停机或数据丢失。']),
  ('3. 分工', ['事件负责人 — Kyle Liu（公司管理员）：判定严重程度，协调处理，批准对外通知，保管事件记录。',
    '技术处理人 — 系统管理员（Kyle Liu，或他指定的技术外包）：调查、控制、修复，保全证据。',
    '对外沟通 — 事件负责人：通知亚马逊、受影响的人和监管机构，告知员工。',
    '全体员工：发现可疑情况立即报告事件负责人（发邮件到 info@24consultant.ca 并电话联系），不要自己调查。']),
  ('4. 处理步骤', ['1) 发现和报告 — 来源：员工报告、新设备登录提醒、Portal 操作日志、fail2ban 和服务器日志、ClamAV 扫描、亚马逊或服务商通知。',
    '2) 初判（2 小时内）— 确认事件，判定严重程度：高 = 涉及亚马逊信息或个人信息，或攻击者已获得访问；中 = 有入侵尝试或已控制住的恶意软件；低 = 没有数据受影响。',
    '3) 控制 — 停用受影响账户和登录会话，更换密码和 API 凭据（LWA Client Secret、Refresh Token），封锁可疑 IP，必要时隔离服务器。',
    '4) 调查和清除 — 用日志查明原因和范围；清除恶意软件；修补漏洞。改动前先保存日志和副本。',
    '5) 恢复 — 从干净的备份恢复，核对数据完整，逐步恢复访问，之后 14 天重点监控。',
    '6) 复盘（14 天内）— 书面总结，列出改进措施、负责人和日期，并更新本预案。']),
  ('5. 通知', ['亚马逊：任何涉及亚马逊信息的安全事件，在发现后 24 小时内报告 security@amazon.com，先报告已知情况，之后持续更新。',
    '个人和监管机构：涉及个人信息且可能造成严重伤害时，尽快通知当事人，并按魁北克第 25 号法律通知 Commission d’accès à l’information du Québec，和 / 或按 PIPEDA 通知加拿大隐私专员办公室。',
    '其他平台和合作方（例如 Best Buy、支付或托管服务商）按各自协议要求通知。',
    '每一起事件（包括不需要对外报告的）都记入事件登记表（日期、描述、受影响数据、处理措施、通知情况、结果），至少保存 2 年。']),
  ('6. 联系方式', ['事件负责人：Kyle Liu — info@24consultant.ca', '亚马逊安全团队：security@amazon.com', '托管服务商：DigitalOcean 支持（cloud.digitalocean.com）',
    '魁北克隐私监管机构：Commission d’accès à l’information du Québec', '联邦隐私监管机构：加拿大隐私专员办公室（Office of the Privacy Commissioner of Canada）']),
  ('7. 已有的防范措施', ['所有 Portal 账户两步登录（通行密钥，或密码加一次性验证码）；密码至少 12 位，含字母、数字和特殊字符，每 365 天更换。',
    '按岗位分配权限：员工只能看到工作需要的数据；财务数据只限老板和管理员。',
    '全部流量走 HTTPS；亚马逊 API 凭据在服务器上加密保存，不写在代码里，也不放在公开代码库。',
    '服务器：防火墙只开放网页和 SSH；fail2ban 入侵防护；ClamAV 恶意软件扫描；服务器前面加云防火墙；内部服务只监听本机；定期安装安全更新。',
    'Portal 记录每一次修改的操作日志；新设备登录会发提醒。']),
  ('8. 复查和演练', ['本预案每 6 个月复查一次，每次发生"高"级事件后也要复查。每年做一次桌面演练。修改记录如下。']),
 ],
 hist=('修订记录', [('1.0', TODAY, '第一版', 'Kyle Liu')]), cols=('版本', '日期', '修改内容', '批准人')),
'fr': dict(file='incident-response-fr.pdf', title='Plan de réponse aux incidents de sécurité', org='Deux-Quatre Consultant Inc. (24 Consultant)',
 meta=[('Version', '1.0'), ('En vigueur', TODAY), ('Prochaine révision', NEXT + ' (tous les 6 mois)'), ('Responsable', 'Responsable des incidents')],
 sections=[
  ('1. Objet et portée', ['Ce plan décrit comment nous détectons, contenons, analysons, signalons et réglons les incidents de sécurité touchant nos systèmes ou nos données, y compris les informations Amazon obtenues par la Selling Partner API et l’Advertising API.',
    'Il couvre le portail (portal.24consultant.ca), le site et son administration (24consultant.ca, cms.24consultant.ca), le serveur qui les héberge, les comptes du personnel et tout appareil servant à y accéder.']),
  ('2. Ce qui constitue un incident', ['Tout événement pouvant compromettre la confidentialité, l’intégrité ou la disponibilité de nos données ou systèmes, par exemple :',
    '- accès non autorisé à un compte, au serveur ou à une base de données;', '- perte ou vol d’un appareil servant à accéder au portail;', '- fuite de mots de passe, clés d’API, jetons ou identifiants;',
    '- logiciel malveillant détecté sur le serveur ou un appareil du personnel;', '- informations d’acheteurs Amazon ou autres renseignements personnels divulgués, modifiés ou perdus;', '- panne ou perte de données inattendue.']),
  ('3. Rôles', ['Responsable des incidents — Kyle Liu (administrateur de l’entreprise) : détermine la gravité, coordonne la réponse, approuve les avis externes, tient le registre.',
    'Intervenant technique — l’administrateur système (Kyle Liu, ou le prestataire technique qu’il désigne) : analyse, contient et corrige; préserve les preuves.',
    'Communications — le responsable des incidents : avise Amazon, les personnes touchées et les autorités; informe le personnel.',
    'Tout le personnel : signaler immédiatement tout incident soupçonné au responsable (courriel info@24consultant.ca et téléphone), sans enquêter seul.']),
  ('4. Étapes de la réponse', ['1) Détecter et signaler — sources : signalements du personnel, alertes de connexion depuis un nouvel appareil, journal d’activité du portail, fail2ban et journaux du serveur, analyses ClamAV, avis d’Amazon ou des fournisseurs.',
    '2) Évaluer (dans les 2 heures) — confirmer l’événement et fixer la gravité : Élevée = informations Amazon ou renseignements personnels touchés, ou accès d’un attaquant; Moyenne = tentative d’accès ou logiciel malveillant contenu; Faible = aucune donnée touchée.',
    '3) Contenir — désactiver les comptes et sessions touchés, changer les mots de passe et identifiants d’API (secret client LWA, jetons d’actualisation), bloquer les adresses IP en cause, isoler le serveur au besoin.',
    '4) Analyser et éliminer — trouver la cause et l’étendue à l’aide des journaux; retirer le logiciel malveillant; corriger la faille. Conserver journaux et copies avant toute modification.',
    '5) Rétablir — restaurer à partir de sauvegardes saines, vérifier l’intégrité, rétablir l’accès graduellement, surveiller de près pendant 14 jours.',
    '6) Bilan (dans les 14 jours) — leçons apprises par écrit, actions avec responsables et échéances, mise à jour du plan.']),
  ('5. Avis', ['Amazon : tout incident touchant des informations Amazon est signalé à security@amazon.com dans les 24 heures suivant sa détection, avec ce qui est connu, puis des mises à jour.',
    'Personnes et autorités : lorsqu’un incident touche des renseignements personnels et présente un risque de préjudice sérieux, nous avisons les personnes concernées ainsi que la Commission d’accès à l’information du Québec (Loi 25) et/ou le Commissariat à la protection de la vie privée du Canada (LPRPDE), dès que possible.',
    'Les autres plateformes et partenaires (p. ex. Best Buy, fournisseurs de paiement ou d’hébergement) sont avisés selon leurs ententes.',
    'Chaque incident, même non signalé à l’externe, est inscrit au registre des incidents (date, description, données touchées, mesures, avis, résultat) et conservé au moins 2 ans.']),
  ('6. Coordonnées', ['Responsable des incidents : Kyle Liu — info@24consultant.ca', 'Sécurité Amazon : security@amazon.com', 'Hébergement : soutien DigitalOcean (cloud.digitalocean.com)',
    'Autorité québécoise : Commission d’accès à l’information du Québec', 'Autorité fédérale : Commissariat à la protection de la vie privée du Canada']),
  ('7. Mesures de prévention en place', ['Connexion en deux étapes pour tous les comptes du portail (clé d’accès, ou mot de passe plus code à usage unique); mots de passe d’au moins 12 caractères avec lettres, chiffres et caractère spécial, changés tous les 365 jours.',
    'Accès selon le rôle : le personnel ne voit que les données nécessaires à son travail; les données financières sont réservées aux propriétaires et administrateurs.',
    'HTTPS pour tout le trafic; identifiants d’API Amazon chiffrés sur le serveur, jamais dans le code ni dans un dépôt public.',
    'Serveur : pare-feu n’autorisant que le trafic Web et SSH, prévention d’intrusion fail2ban, analyses ClamAV, pare-feu infonuagique devant le serveur, services liés au réseau local seulement, mises à jour de sécurité régulières.',
    'Journal d’activité de chaque modification dans le portail; alertes de connexion depuis un nouvel appareil.']),
  ('8. Révision et exercices', ['Ce plan est révisé tous les 6 mois et après chaque incident de gravité élevée. Un exercice de simulation a lieu une fois par an. Les modifications sont notées ci-dessous.']),
 ],
 hist=('Historique des révisions', [('1.0', TODAY, 'Première version', 'Kyle Liu')]), cols=('Version', 'Date', 'Modification', 'Approuvé par')),
}

CSS = '''@page{size:Letter;margin:18mm 16mm}body{font-family:"Noto Sans CJK SC","Noto Sans",Arial,sans-serif;color:#111;font-size:10.5pt;line-height:1.55}
.bar{border-top:5px solid #e31937;padding-top:10px;margin-bottom:6px}.brand{font-size:20pt;font-weight:300}.brand b{color:#e31937;font-weight:300}
h1{font-size:19pt;margin:14px 0 2px}.org{color:#555;margin:0 0 12px}table.meta{border-collapse:collapse;margin:0 0 16px}table.meta td{padding:3px 14px 3px 0;font-size:9.5pt}table.meta td:first-child{color:#666}
h2{font-size:12.5pt;margin:16px 0 6px;color:#111;border-bottom:1px solid #e5e7eb;padding-bottom:3px;break-after:avoid}p{margin:0 0 6px}p.li{margin-left:14px}
table.hist{border-collapse:collapse;width:100%;font-size:9.5pt}table.hist th,table.hist td{border:1px solid #ddd;padding:5px 8px;text-align:left}table.hist th{background:#f5f5f5}'''

def page(d, lang):
    e = html.escape
    meta = ''.join('<tr><td>%s</td><td><b>%s</b></td></tr>' % (e(k), e(v)) for k, v in d['meta'])
    body = ''
    for h, ps in d['sections']:
        body += '<h2>%s</h2>' % e(h) + ''.join('<p class="%s">%s</p>' % ('li' if x.startswith('- ') else '', e(x)) for x in ps)
    hh, rows = d['hist']
    body += '<h2>%s</h2><table class="hist"><tr>%s</tr>%s</table>' % (e(hh), ''.join('<th>%s</th>' % e(c) for c in d['cols']), ''.join('<tr>%s</tr>' % ''.join('<td>%s</td>' % e(c) for c in r) for r in rows))
    lg = {'zh': 'zh-Hans'}.get(lang, lang)
    return '<!doctype html><html lang="%s"><head><meta charset="utf-8"><style>%s</style></head><body><div class="bar"><span class="brand"><b>24</b>consultant</span></div><h1>%s</h1><p class="org">%s</p><table class="meta">%s</table>%s</body></html>' % (lg, CSS, e(d['title']), e(d['org']), meta, body)

with sync_playwright() as p:
    b = p.chromium.launch(); pg = b.new_page()
    for lang, d in P.items():
        pg.set_content(page(d, lang)); pg.pdf(path='%s/%s' % (OUT, d['file']), format='Letter', print_background=True,
                                            display_header_footer=True, header_template='<span></span>',
                                            footer_template='<div style="font-size:8px;color:#888;width:100%;text-align:center"><span class="pageNumber"></span> / <span class="totalPages"></span></div>',
                                            margin=dict(top='16mm', bottom='16mm', left='16mm', right='16mm'))
        print(d['file'])
    b.close()
