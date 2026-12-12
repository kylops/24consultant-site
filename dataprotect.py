"""Amazon data protection: everyone who can see Amazon data (channels, FBM shipping, Amazon pages) must read and accept the
data handling rules once (and again when they change). The acceptance is kept with the user (version + time) and in the activity log."""
from datetime import datetime

VERSION = 'DP-1.0 (2026-12-12)'
EPS_OPEN = {'static', 'logout', 'mfa_verify', 'pw_renew', 'set_lang', 'web_form', 'web_jobs', 'avatar_file', 'health', 'manifest', 'login',
            'setup_link', 'dp_policy', 'password'}
RULES = {
 'zh': ['亚马逊买家的姓名、地址、电话只用来发货（打面单、装箱单、寄出），不做任何别的用途。',
        '只在 Portal 里查看。不截图、不拍照、不下载、不复制到 Excel、U 盘、手机或个人邮箱、微信。',
        '打印出来的面单和装箱单只用于包裹；多余或作废的要撕碎。',
        '账号只给自己用，不借给别人；离开电脑要锁屏；发现账号异常或数据可能泄露，马上告诉管理员（info@24consultant.ca）。',
        '每一次查看买家信息都会被记录（谁、什么时候、哪个订单）。买家信息在订单完成 30 天后自动删除。'],
 'en': ['Amazon buyers’ names, addresses and phone numbers are used only to ship orders (labels, packing slips, dispatch) and for nothing else.',
        'View them only inside the portal. No screenshots, photos, downloads, or copying to spreadsheets, USB drives, phones, personal e-mail or messaging apps.',
        'Printed labels and packing slips are used only on parcels; spare or void copies are shredded.',
        'Your account is yours alone; lock your screen when you step away; report anything unusual or any possible leak to the administrator at once (info@24consultant.ca).',
        'Every view of buyer details is recorded (who, when, which order). Buyer details are deleted automatically 30 days after the order is completed.'],
 'fr': ['Les nom, adresse et téléphone des acheteurs Amazon servent uniquement à expédier les commandes (étiquettes, bordereaux, envoi) et à rien d’autre.',
        'Consultez-les seulement dans le portail. Pas de captures d’écran, photos, téléchargements, ni de copie dans un tableur, une clé USB, un téléphone, un courriel personnel ou une messagerie.',
        'Les étiquettes et bordereaux imprimés servent uniquement aux colis; les copies en trop ou annulées sont déchiquetées.',
        'Votre compte est personnel; verrouillez votre écran quand vous vous absentez; signalez immédiatement toute anomalie ou fuite possible à l’administrateur (info@24consultant.ca).',
        'Chaque consultation des coordonnées d’acheteur est consignée (qui, quand, quelle commande). Elles sont supprimées automatiquement 30 jours après la commande.']}


def register(A):
    app = A.app
    from flask import request, session, redirect, render_template, flash
    import sqlite3
    c = A.dbx.connect(A.MASTER)
    for col in ('dp_ack', 'dp_ack_at'):
        try: c.execute('ALTER TABLE users ADD COLUMN %s TEXT' % col)
        except sqlite3.OperationalError: pass
    c.commit(); c.close()

    def needs(u):
        if not u or session.get('imp_from'): return False
        return (A.perm('chan') >= 1 or A.perm('ship') >= 1 or A.perm('amz') >= 1) and (u['dp_ack'] or '') != VERSION

    @app.before_request
    def _dp_guard():
        if not session.get('uid') or not session.get('mfa_ok') or request.endpoint in EPS_OPEN or (request.endpoint or '').startswith('static'): return
        try: u = A.me()
        except Exception: return
        if needs(u): return redirect('/policy/data?next=' + (request.full_path.rstrip('?') if request.method == 'GET' else '/'))

    @app.route('/policy/data', methods=['GET', 'POST'])
    def dp_policy():
        if not session.get('uid'): return redirect('/login')
        u = A.me()
        if request.method == 'POST':
            if request.form.get('agree') != '1':
                flash(A._('请勾选“我已阅读并会遵守”。')); return redirect(request.full_path)
            A.mex('UPDATE users SET dp_ack=?, dp_ack_at=? WHERE id=?', VERSION, datetime.now().isoformat(timespec='seconds'), u['id'])
            return redirect(A.safe_next(request.args.get('next')))
        lang = A.cur_lang()
        return render_template('dp_policy.html', rules=RULES.get(lang, RULES['zh']), version=VERSION, done=(u['dp_ack'] or '') == VERSION, at=u['dp_ack_at'])
