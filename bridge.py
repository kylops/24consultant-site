"""Bridge between this portal (Python) and the new Laravel portal (/opt/24portal/app/v2) while modules move over one by one.

/_bridge/whoami  nginx asks this before handing a page to Laravel (auth_request). It goes through every normal
                 check (signed in, 2-step verification, password renewal, partner vs staff). If any of them would
                 send the person elsewhere, the answer is 401 with X-Portal-Redirect = where they must go; otherwise
                 200 with who they are in X-Portal-* headers, which nginx hands to Laravel as server variables.
/_bridge/shell   the page frame (side menu, top bar, company switcher, languages, to-do count) for the signed-in
                 person, with a marker where Laravel puts its own page. One menu, one look, one translation file.
"""
import json
from urllib.parse import quote


def register(A):
    app = A.app
    from flask import request, session, Response, render_template, g

    @app.route('/_bridge/whoami')
    def bridge_whoami():
        u = A.me()
        if not u: return Response('', 401, {'X-Portal-Redirect': '/login'})
        try: perms = A.perms_of(u)
        except Exception: perms = {}
        h = {
            'X-Portal-Uid': str(u['id']),
            'X-Portal-Cid': str(session.get('cid') or ''),
            'X-Portal-Role': u['role'] or '',
            'X-Portal-Lang': A.cur_lang(),                                   # the page language (cookie), same as the old pages
            'X-Portal-Name': quote(u['display_name'] or u['username'] or ''),
            'X-Portal-Fin': '1' if A.can_fin() else '0',
            'X-Portal-Cost': '1' if A.can_cost() else '0',
            'X-Portal-Perms': quote(json.dumps(perms, separators=(',', ':'))),
            'X-Portal-Imp': str(session.get('imp_from') or ''),
            'Cache-Control': 'no-store',
        }
        return Response('', 200, h)

    @app.after_request
    def _bridge_redirects(resp):
        # a guard sent the person somewhere (sign in, verify, renew password, partner home): tell nginx where
        if request.endpoint == 'bridge_whoami' and resp.status_code in (301, 302, 303, 307, 308):
            loc = resp.headers.get('Location', '/login')
            nxt = request.headers.get('X-Original-URI', '')
            if nxt and 'next=' in loc:                                  # come back to the Laravel page, not to this check
                import re as _re
                loc = _re.sub(r'next=[^&]*', 'next=' + quote(nxt, safe='/'), loc)
            elif nxt and loc.startswith('/login'):
                loc += ('&' if '?' in loc else '?') + 'next=' + quote(nxt, safe='/')
            return Response('', 401, {'X-Portal-Redirect': loc, 'Cache-Control': 'no-store'})
        if request.endpoint == 'bridge_whoami' and resp.status_code == 403:
            return Response('', 403, {'Cache-Control': 'no-store'})
        return resp

    @app.route('/_bridge/shell')
    def bridge_shell():
        """base.html around an empty body; Laravel fills the marker. ep = the old page name, for the menu highlight."""
        ep = request.args.get('ep', '')
        path = request.args.get('path', '/')
        if not path.startswith('/'): path = '/'
        html = render_template('bridge_shell.html', shell_ep=ep, shell_path=path)
        return Response(html, 200, {'Cache-Control': 'no-store', 'Content-Type': 'text/html; charset=utf-8'})

    A.RO_PAGES |= {'bridge_whoami', 'bridge_shell'}
