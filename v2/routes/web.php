<?php

use App\Http\Controllers\DocsController;
use App\Http\Controllers\InventoryController;
use App\Http\Controllers\ProductController;
use App\Http\Controllers\PartnerController;
use App\Http\Controllers\WarehouseController;
use Illuminate\Support\Facades\Route;

/*
| Pages served by the new portal. nginx decides which addresses come here (see deploy/nginx-v2.conf);
| everything else is still the Python portal. Each module is also reachable under /v2/... for a
| super-admin preview before its real address is switched over.
*/

$pages = function () {
    Route::get('/docs', [DocsController::class, 'index']);
    Route::get('/docs/{key}/{lang}', [DocsController::class, 'file'])->where(['key' => '[a-z0-9_-]+', 'lang' => 'zh|en|fr']);

    // warehouses and storage cost; 'ep' = the old page name (activity log, menu highlight)
    Route::get('/warehouses', [WarehouseController::class, 'index'])->defaults('ep', 'warehouses');
    Route::post('/warehouses', [WarehouseController::class, 'post'])->defaults('ep', 'warehouses');
    Route::get('/warehouses/{wid}/photo', [WarehouseController::class, 'photo'])->whereNumber('wid')->defaults('ep', 'wh_photo');
    Route::post('/api/warehouse/sizes', [WarehouseController::class, 'sizes'])->defaults('ep', 'wh_sizes');
    Route::post('/api/warehouse/vendor/delete', [WarehouseController::class, 'vendorDelete'])->defaults('ep', 'wh_vendor_delete');

    // partner list (the partner page /partners/{id} is still Python)
    Route::get('/partners', [PartnerController::class, 'index'])->defaults('ep', 'partners');
    Route::post('/partners', [PartnerController::class, 'post'])->defaults('ep', 'partners');

    // product list (adding / editing a product is still the Python page /products/{id}) and the stock ledger
    Route::get('/products', [ProductController::class, 'index'])->defaults('ep', 'products');
    Route::get('/inventory', [InventoryController::class, 'index'])->defaults('ep', 'inventory');
    Route::post('/inventory', [InventoryController::class, 'post'])->defaults('ep', 'inventory');
};

Route::middleware(['portal', 'audit'])->group($pages);
Route::middleware(['portal', 'audit'])->prefix('v2')->group($pages);
