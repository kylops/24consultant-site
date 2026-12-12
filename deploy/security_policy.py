"""Builds the Information Security and Data Protection Policy PDFs (en / zh) for the portal's document centre."""
import html, sys
from playwright.sync_api import sync_playwright

OUT = sys.argv[1] if len(sys.argv) > 1 else 'docs'
TODAY, NEXT = '2026-12-12', '2027-12-12'

P = {
'en': dict(file='security-policy-en.pdf', title='Information Security and Data Protection Policy', org='Deux-Quatre Consultant Inc. (24 Consultant)',
 meta=[('Version', '1.0'), ('Effective', TODAY), ('Next review', NEXT + ' (yearly, and after any major change)'), ('Owner', 'Kyle Liu, Security and Incident Lead')],
 sections=[
  ('1. Purpose and scope', ['This policy sets out how we protect the information we hold, in particular Amazon Information obtained through the Selling Partner API (orders, buyer shipping details, fees, inventory) and the personal information of buyers, staff and partners.',
    'It applies to the portal (portal.24consultant.ca), the website and its admin (cms.24consultant.ca), the server that hosts them, every staff and contractor account, and any device used to reach them. Related document: Security Incident Response Plan.']),
  ('2. Roles', ['Security and Incident Lead (Kyle Liu): owns this policy, approves access, reviews security reports, decides on incidents.',
    'System administrator (Kyle Liu or a contractor he appoints in writing): operates the server, deployments, backups and scans.',
    'All staff: follow this policy and the buyer data protection rules they accept in the portal; report anything unusual immediately.']),
  ('3. Data classification', ['Restricted — Amazon buyer name, address and phone; encryption keys; API credentials (LWA client secret, refresh tokens); bank account numbers. Encrypted at rest, need-to-know only, every view logged.',
    'Confidential — orders, costs, margins, financial statements, supplier terms, staff details. Role-based access; finance data only for owners and finance roles.',
    'Internal — product data, procedures, schedules. Signed-in staff.', 'Public — website content.']),
  ('4. Data handling (records of processing)', ['Amazon buyer shipping details — source: SP-API Orders with a Restricted Data Token; purpose: print labels and packing slips and ship seller-fulfilled orders; who: staff with shipping permission; storage: encrypted field in the portal database; retention: deleted automatically 30 days after the order is completed; sharing: none (not delegated to any other application, never used for marketing).',
    'Amazon orders, fees, settlements, inventory — purpose: fulfilment, accounting, tax filing, reporting; retention: as required for accounting records (7 years); sharing: our accountant when required by law.',
    'Staff and partner accounts — purpose: sign-in and notifications; retention: while the account is active, then disabled.',
    'Disposal: database records are deleted or overwritten; printed labels and slips are used only on parcels and spare copies are shredded; encrypted backups expire after 14 days on the server and 90 days off-site.']),
  ('5. Access control', ['Every person has a named personal account; shared accounts are not allowed.',
    'Two-step sign-in for all accounts: a passkey, or a password plus a one-time code by e-mail or SMS.',
    'Role-based access on a need-to-know basis; buyer shipping details only for shipping roles; finance only for owners and finance roles.',
    'New access is approved by the Security Lead; access is changed when a role changes and disabled the day a person leaves. Account lists are reviewed in every two-week security review.',
    'The server is reached only by the system administrator with SSH; databases are not reachable from the internet.']),
  ('6. Acceptable use and devices', ['Amazon buyer information is viewed only inside the portal. Screenshots, photos, downloads, and copying to spreadsheets, USB drives, phones, personal e-mail or messaging apps are prohibited.',
    'Screens are locked when unattended; devices use an up-to-date operating system and screen lock.',
    'Every person with access accepts the buyer data protection rules in the portal before seeing Amazon data, and again when the rules change; acceptance is recorded.']),
  ('7. Encryption and key management', ['All traffic uses HTTPS (TLS).',
    'Restricted fields are encrypted in the application before they are stored, with Fernet (AES-128-CBC with HMAC-SHA256).',
    'Data keys are kept in a separate file readable only by the portal service on the server, never in source code, the code repository or backups. Keys are rotated yearly and immediately if compromise is suspected; rotation re-encrypts all stored values.',
    'Backups are encrypted with AES-256 using a separate backup key held by the server root account and by the owner in a password manager.']),
  ('8. Logging and monitoring', ['The portal logs every change (who, when, IP, page, result) and every display of buyer shipping details (who, when, which orders). Secrets are masked. Logs are kept for at least 12 months.',
    'Sign-ins from a new device alert the account owner. Server: firewall, fail2ban, SSH and malware scan logs.',
    'A security review report is generated every two weeks (buyer data views, changes, new devices, blocked IPs, SSH sign-ins, malware results, accounts) and must be reviewed and signed off by the Security Lead in the portal.']),
  ('9. Change management', ['All code changes are recorded in a version-controlled repository with a description of each change.',
    'Changes are tested in a separate test environment with synthetic data before release; production data is never used for testing.',
    'Each release is scanned automatically before it goes live (Bandit for code, pip-audit for libraries); a high-severity finding blocks the release. Releases are logged.',
    'Only the Security Lead and the appointed system administrator may release to production. A faulty release is rolled back to the previous version.']),
  ('10. Vulnerability management', ['Operating system security updates install automatically every day.',
    'A vulnerability scan runs every month (libraries with known vulnerabilities, pending security updates, open ports, firewall, malware).',
    'Each finding is tracked as a to-do with an owner and due date: critical within 7 days, high within 30 days, medium within 90 days, and closed only after the fix is verified.',
    'An external penetration test is performed at least once a year (the first one within 12 months of this version).']),
  ('11. Backup and recovery', ['Nightly encrypted backups of all databases and uploaded files; kept 14 days on the server and 90 days in object storage in a separate region.',
    'Recovery objectives: RPO 24 hours, RTO 4 hours. A restore test is performed every quarter.']),
  ('12. Passwords and credentials', ['Passwords: at least 12 characters with a letter, a digit and a special character; changed every 365 days; weak passwords must be changed; stored only as salted hashes.',
    'API keys and server secrets are stored encrypted or in root-only files, never in code, chat or e-mail, masked in logs, and rotated if exposure is suspected.']),
  ('13. Incidents', ['Suspected incidents are handled under the Security Incident Response Plan. Incidents involving Amazon Information are reported to security@amazon.com within 24 hours of detection.']),
 ],
 hist=('Revision history', [('1.0', TODAY, 'First version', 'Kyle Liu')]), cols=('Version', 'Date', 'Change', 'Approved by')),
'zh': dict(file='security-policy-zh.pdf', title='信息安全与数据保护制度', org='Deux-Quatre Consultant Inc.（24 Consultant）',
 meta=[('版本', '1.0'), ('生效日期', TODAY), ('下次复查', NEXT + '（每年一次，重大变化后也复查）'), ('负责人', 'Kyle Liu，安全与事件负责人')],
 sections=[
  ('1. 目的和范围', ['本制度规定我们如何保护所持有的信息，特别是通过亚马逊 Selling Partner API 取得的亚马逊信息（订单、买家收件信息、费用、库存），以及买家、员工和合作方的个人信息。',
    '适用于 Portal（portal.24consultant.ca）、官网和官网后台（cms.24consultant.ca）、托管服务器、所有员工和外包账户，以及用来访问这些系统的任何设备。相关文件：《安全事件应急预案》。']),
  ('2. 分工', ['安全与事件负责人（Kyle Liu）：负责本制度，批准权限，检查安全报告，处理安全事件。', '系统管理员（Kyle Liu 或他书面指定的技术外包）：负责服务器、发布、备份和扫描。', '全体员工：遵守本制度和在 Portal 里同意的《买家信息保护规定》；发现异常立即报告。']),
  ('3. 数据分级', ['受限：亚马逊买家姓名、地址、电话；加密密钥；API 凭据（LWA Client Secret、Refresh Token）；银行账号。加密保存，只限需要的人，每次查看都记录。',
    '机密：订单、成本、利润、财务报表、供应商条款、员工资料。按岗位授权；财务数据只限老板和财务岗位。', '内部：产品资料、流程、计划。登录的员工可见。', '公开：官网内容。']),
  ('4. 数据处理（处理记录）', ['亚马逊买家收件信息 — 来源：SP-API Orders（受限数据令牌）；用途：打面单、装箱单、发自发货订单；可见人员：有发货权限的员工；存储：Portal 数据库中加密字段；保留：订单完成 30 天后自动删除；共享：无（不委托给任何其他应用，不用于营销）。',
    '亚马逊订单、费用、结算、库存 — 用途：发货、记账、报税、报表；保留：按会计记录要求（7 年）；共享：法律要求时提供给会计师。', '员工和合作方账户 — 用途：登录和通知；保留：账户有效期间，之后停用。',
    '销毁：数据库记录删除或覆盖；打印的面单和装箱单只用于包裹，多余的碎掉；加密备份在服务器上 14 天、异地 90 天后过期删除。']),
  ('5. 权限管理', ['每人一个实名账户，不允许共用账户。', '所有账户两步登录：通行密钥，或密码加邮件/短信一次性验证码。', '按岗位、按需授权；买家收件信息只给发货岗位；财务数据只给老板和财务岗位。',
    '新权限由安全负责人批准；岗位变动时调整权限，离职当天停用。每次两周安全检查都复核账户清单。', '服务器只有系统管理员通过 SSH 登录；数据库不对互联网开放。']),
  ('6. 使用规定和设备', ['亚马逊买家信息只在 Portal 里查看。禁止截图、拍照、下载，禁止复制到表格、U 盘、手机、个人邮箱或聊天软件。', '离开时锁屏；设备系统保持更新并设置锁屏。', '能看到亚马逊数据的人，必须先在 Portal 里同意《买家信息保护规定》，规定修改后重新同意；同意记录会保存。']),
  ('7. 加密和密钥管理', ['所有流量使用 HTTPS（TLS）。', '受限字段在程序里加密后才存进数据库，使用 Fernet（AES-128-CBC 加 HMAC-SHA256）。',
    '数据密钥单独存放在服务器上一个只有 Portal 服务能读的文件里，不放在代码、代码库或备份中。每年轮换一次，怀疑泄露时立即轮换；轮换时所有已存数据重新加密。', '备份用 AES-256 加密，备份密钥单独保存在服务器 root 账户下，并由老板保存在密码管理器中。']),
  ('8. 日志和监控', ['Portal 记录每一次修改（谁、何时、IP、页面、结果）和每一次显示买家收件信息（谁、何时、哪些订单），密钥类信息自动遮盖。日志至少保留 12 个月。',
    '新设备登录会提醒账户本人。服务器保留防火墙、fail2ban、SSH 和恶意软件扫描日志。', '每两周自动生成一份安全检查报告（买家信息查看、修改、新设备、被封 IP、SSH 登录、恶意软件结果、账户清单），由安全负责人在 Portal 里检查并确认。']),
  ('9. 变更管理', ['所有代码修改都记录在版本库中，每次修改写明内容。', '发布前先在独立的测试环境用测试数据验证；正式数据不用于测试。', '每次发布前自动扫描（代码用 Bandit，依赖库用 pip-audit），发现高危问题就阻止发布；每次发布都有记录。', '只有安全负责人和指定的系统管理员可以发布到正式环境。发布有问题时回退到上一版本。']),
  ('10. 漏洞管理', ['操作系统安全更新每天自动安装。', '每月做一次漏洞扫描（依赖库已知漏洞、未安装的安全更新、开放端口、防火墙、恶意软件）。', '每个问题建成待办，指定负责人和期限：严重 7 天内、高 30 天内、中 90 天内修复，修复验证后才关闭。', '每年至少做一次外部渗透测试（第一次在本版本生效后 12 个月内）。']),
  ('11. 备份和恢复', ['每晚加密备份所有数据库和上传文件；服务器上保留 14 天，另一地区的对象存储保留 90 天。', '恢复目标：RPO 24 小时，RTO 4 小时。每季度做一次恢复演练。']),
  ('12. 密码和凭据', ['密码至少 12 位，含字母、数字和特殊字符；每 365 天更换；弱密码必须更换；只保存加盐哈希。', 'API 密钥和服务器机密加密保存或放在只有 root 能读的文件中，不写在代码、聊天或邮件里，日志中遮盖，怀疑泄露时立即更换。']),
  ('13. 安全事件', ['可疑事件按《安全事件应急预案》处理。涉及亚马逊信息的事件在发现后 24 小时内报告 security@amazon.com。']),
 ],
 hist=('修订记录', [('1.0', TODAY, '第一版', 'Kyle Liu')]), cols=('版本', '日期', '修改内容', '批准人')),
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

