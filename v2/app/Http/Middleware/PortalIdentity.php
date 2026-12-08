<?php

namespace App\Http\Middleware;

use App\Support\Portal;
use Closure;
use Illuminate\Http\Request;
use Illuminate\Support\Facades\App;
use Illuminate\Support\Facades\DB;
use Symfony\Component\HttpFoundation\Response;

/**
 * Reads who is signed in from the server variables that nginx sets after asking the Python portal
 * (location /_auth -> /_bridge/whoami). Browsers cannot set these: they are FastCGI parameters, not headers.
 * Without them (someone reaching PHP some other way) the request is refused.
 *
 * Also points the 'company' database connection at the current company's database (portal_c<id>)
 * and sets the page language.
 */
class PortalIdentity
{
    public function handle(Request $request, Closure $next): Response
    {
        $s = fn (string $k) => $request->server('PORTAL_'.$k);

        if (! ctype_digit((string) $s('UID'))) {
            abort(403);
        }

        $perms = json_decode(rawurldecode((string) $s('PERMS')), true);
        $portal = new Portal(
            uid: (int) $s('UID'),
            cid: ctype_digit((string) $s('CID')) ? (int) $s('CID') : null,
            role: (string) $s('ROLE'),
            lang: in_array($s('LANG'), ['zh', 'en', 'fr'], true) ? $s('LANG') : 'zh',
            name: rawurldecode((string) $s('NAME')),
            perms: is_array($perms) ? $perms : [],
            fin: $s('FIN') === '1',
            cost: $s('COST') === '1',
            viewingAsFrom: ctype_digit((string) $s('IMP')) ? (int) $s('IMP') : null,
        );
        app()->instance(Portal::class, $portal);

        // the /v2/... preview of a module that is not switched over yet: super admin only
        if ($request->is('v2', 'v2/*') && $portal->role !== 'super') {
            abort(404);
        }

        App::setLocale($portal->lang);

        if ($portal->cid) {
            config(['database.connections.company.database' => config('portal.db_prefix').'c'.$portal->cid]);
            DB::purge('company');
        }

        return $next($request);
    }
}
