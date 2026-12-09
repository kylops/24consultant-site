<?php

namespace App\Support;

use Illuminate\Support\Facades\Http;

/**
 * Asks the Python portal to do something only it can do yet (send messages through its e-mail / SMS / WeChat setup, in each
 * person's language). The request is signed with the portal's secret key and is only good for 2 minutes.
 * Never breaks the page: returns null when the Python side cannot be reached.
 */
class Bridge
{
    public static function call(string $kind, array $data = [])
    {
        try {
            $key = trim((string) @file_get_contents(config('portal.secret_file')));
            if ($key === '') {
                return null;
            }
            $me = app(Portal::class);
            $body = json_encode(['kind' => $kind, 'data' => $data, 'cid' => $me->cid, 'uid' => $me->uid, 'ts' => time()]);
            $r = Http::timeout(10)->withHeaders(['X-Bridge-Sig' => hash_hmac('sha256', $body, $key), 'Content-Type' => 'application/json'])
                ->withBody($body, 'application/json')->post(rtrim(config('portal.legacy_url'), '/').'/_bridge/call');

            return $r->successful() ? ($r->json('result')) : null;
        } catch (\Throwable $e) {
            report($e);

            return null;
        }
    }
}
