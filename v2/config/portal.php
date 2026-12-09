<?php

/*
| Settings for the new portal pages. While modules move over from the Python portal (/opt/24portal/app),
| sign-in and the page frame still come from it: see app/Http/Middleware/PortalIdentity.php and app/Support/Shell.php.
*/

return [

    // the Python portal, reached directly on the server (not through the internet)
    'legacy_url' => env('PORTAL_LEGACY_URL', 'http://127.0.0.1:8090'),

    // the public address, used in links and e-mails
    'base_url' => env('PORTAL_BASE_URL', 'https://portal.24consultant.ca'),

    // MariaDB database names: people and companies in <prefix>master, each company's data in <prefix>c<id>
    'db_prefix' => env('PORTAL_DB_PREFIX', 'portal_'),

    // uploaded files (warehouse photos, receipts...), shared with the Python portal
    'allowed_uploads' => ['pdf', 'png', 'jpg', 'jpeg', 'webp', 'heic', 'gif', 'xlsx', 'xls', 'csv', 'docx'],
    'secret_file' => env('PORTAL_SECRET_FILE', '/var/lib/24portal/secret.key'),
    'uploads_dir' => env('PORTAL_UPLOADS_DIR', '/var/lib/24portal/uploads'),

    // folder with the PDF guides (shared with the Python portal)
    'docs_dir' => env('PORTAL_DOCS_DIR', base_path('../docs')),

    // translations: the Python portal's i18n.json (Chinese text as the key); `php artisan portal:lang` builds lang/en.json and lang/fr.json
    'i18n_file' => env('PORTAL_I18N_FILE', base_path('../i18n.json')),

    'langs' => ['zh' => '中文', 'en' => 'English', 'fr' => 'Français'],

    'partner_roles' => ['partner_admin', 'partner_user'],

    /*
    | Document centre. Same list as DOCS in the Python app.py; roles = who sees it (admin and super see everything).
    | files: language => [file in docs_dir, name the browser saves it as]
    */
    'docs' => [
        [
            'key' => 'buyer',
            'roles' => ['buyer'],
            'title' => '采购与物流专员使用指南',
            'desc' => '订货、发货、海运、费用与收据；登录、微信通知、通行密钥、待办。',
            'files' => [
                'zh' => ['guide-buyer-zh.pdf', '24 Portal 使用指南 - 采购与物流专员.pdf'],
                'en' => ['guide-buyer-en.pdf', '24 Portal guide - Purchasing and logistics.pdf'],
                'fr' => ['guide-buyer-fr.pdf', 'Guide 24 Portal - Achats et logistique.pdf'],
            ],
        ],
        [
            'key' => 'incident',
            'roles' => ['executive'],
            'title' => '安全事件应急预案',
            'desc' => '发现、控制、调查、报告（24 小时内通知亚马逊）和恢复的步骤、分工与联系方式；每 6 个月复查。',
            'files' => [
                'zh' => ['incident-response-zh.pdf', '安全事件应急预案 - Deux-Quatre Consultant.pdf'],
                'en' => ['incident-response-en.pdf', 'Security incident response plan - Deux-Quatre Consultant.pdf'],
                'fr' => ['incident-response-fr.pdf', 'Plan de réponse aux incidents - Deux-Quatre Consultant.pdf'],
            ],
        ],
    ],
];
