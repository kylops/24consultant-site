<?php

use App\Http\Controllers\DocsController;
use Illuminate\Support\Facades\Route;

/*
| Pages served by the new portal. nginx decides which addresses come here (see deploy/nginx-v2.conf);
| everything else is still the Python portal. Each module is also reachable under /v2/... for a
| super-admin preview before its real address is switched over.
*/

$pages = function () {
    Route::get('/docs', [DocsController::class, 'index']);
    Route::get('/docs/{key}/{lang}', [DocsController::class, 'file'])->where(['key' => '[a-z0-9_-]+', 'lang' => 'zh|en|fr']);
};

Route::middleware('portal')->group($pages);
Route::middleware('portal')->prefix('v2')->group($pages);
