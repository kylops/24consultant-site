<?php

namespace App\Support;

use Illuminate\Http\Request;
use Illuminate\Support\Facades\Http;

/**
 * The page frame (side menu, top bar, company switcher, languages, to-do count) from the Python portal,
 * for the same signed-in person, so old and new pages look and behave the same. The frame has two markers:
 * <!--V2-TITLE--> for the page title and <!--V2-BODY--> for the page itself.
 *
 * When every module has moved, this is replaced by a Blade layout.
 */
class Shell
{
    /** @return array{0:string,1:string} the frame before and after the page body */
    public static function parts(Request $request, string $oldEndpoint, string $title): array
    {
        $path = '/'.ltrim(preg_replace('#^v2/?#', '', $request->path()), '/');
        $resp = Http::withHeaders(['Cookie' => (string) $request->header('Cookie'), 'Host' => parse_url(config('portal.base_url'), PHP_URL_HOST)])
            ->timeout(10)
            ->get(config('portal.legacy_url').'/_bridge/shell', ['ep' => $oldEndpoint, 'path' => $path]);

        $html = $resp->successful() ? $resp->body() : '<!doctype html><html><body><!--V2-BODY--></body></html>';
        $html = str_replace('<!--V2-TITLE-->', e($title), $html);
        $cut = strpos($html, '<!--V2-BODY-->');
        if ($cut === false) {
            return ['', ''];
        }

        return [substr($html, 0, $cut), substr($html, $cut + strlen('<!--V2-BODY-->'))];
    }
}
