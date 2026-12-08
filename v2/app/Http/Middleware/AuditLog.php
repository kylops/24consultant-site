<?php

namespace App\Http\Middleware;

use App\Support\Portal;
use Closure;
use Illuminate\Http\Request;
use Illuminate\Support\Facades\DB;
use Symfony\Component\HttpFoundation\Response;

/**
 * Activity log: every change (POST) is written to portal_master.activity_log in the same format as the
 * Python portal (audit.py), so the "Activity" page shows changes from both portals together.
 * Secrets are masked; uploaded files are logged by name only. Controllers can add "_deleted" or
 * "_price_change" with AuditLog::extra([...]).
 * The log never breaks the action itself.
 */
class AuditLog
{
    private const SECRET = ['pass', 'pw', 'secret', 'token', 'key', 'code', 'otp', 'refresh', 'client_id', 'cred', 'card', 'account_no'];

    private static array $extra = [];

    public static function extra(array $data): void
    {
        self::$extra = array_merge(self::$extra, $data);
    }

    public function handle(Request $request, Closure $next): Response
    {
        $resp = $next($request);
        if ($request->method() !== 'POST') {
            return $resp;
        }
        try {
            $me = app(Portal::class);
            $out = [];
            foreach ($request->except(['_csrf', '_token']) as $k => $v) {
                if ($request->hasFile($k)) {
                    continue;
                }
                $lk = strtolower((string) $k);
                foreach (self::SECRET as $s) {
                    if (str_contains($lk, $s)) {
                        $out[$k] = '•••';
                        continue 2;
                    }
                }
                $cut = fn ($x) => is_string($x) && mb_strlen($x) > 80 ? mb_substr($x, 0, 80).'…' : $x;
                $out[$k] = is_array($v) ? array_map($cut, $v) : $cut($v);
            }
            foreach ($request->allFiles() as $k => $f) {
                $files = is_array($f) ? $f : [$f];
                $out[$k] = array_map(fn ($x) => '📎 '.$x->getClientOriginalName(), $files);
            }
            $out = array_merge($out, self::$extra);
            DB::connection('master')->insert(
                'INSERT INTO activity_log(company_id,user_id,imp_by,at,method,path,endpoint,status,summary,ip) VALUES(?,?,?,?,?,?,?,?,?,?)',
                [$me->cid, $me->uid, $me->viewingAsFrom, date('Y-m-d\TH:i:s'), 'POST', '/'.ltrim(preg_replace('#^v2/?#', '', $request->path()), '/'),
                    $request->route()?->defaults['ep'] ?? $request->route()?->uri(), $resp->getStatusCode(),
                    mb_substr(json_encode($out, JSON_UNESCAPED_UNICODE), 0, 2000), substr((string) ($request->header('X-Forwarded-For') ?: $request->ip()), 0, 60)]);
        } catch (\Throwable) {
        }
        self::$extra = [];

        return $resp;
    }
}
