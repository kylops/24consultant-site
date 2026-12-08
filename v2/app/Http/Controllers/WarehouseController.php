<?php

namespace App\Http\Controllers;

use App\Domain\Fx;
use App\Domain\Stock;
use App\Domain\Warehouses;
use App\Support\Portal;
use Illuminate\Http\Request;

/**
 * Warehouses and storage cost (/warehouses). Rent and cost per cubic metre are company costs: only people who may
 * see costs open this page (staff never do), and only those with write rights on costs may change it.
 * Deleting a warehouse or undoing a transfer: admins only.
 */
class WarehouseController extends Controller
{
    private function guard(Portal $me, bool $write = false): void
    {
        abort_unless($me->cost && (! $write || $me->can('cost', 2)), 403);
    }

    public function index(Request $r, Portal $me)
    {
        $this->guard($me);
        $st = Warehouses::stats();
        $inv = Stock::invMap();
        $stockp = [];
        foreach (Stock::db()->select('SELECT id, sku, name FROM products ORDER BY brand, id') as $p) {
            $at = array_filter($inv[$p->id] ?? [], fn ($v, $k) => $v > 0 && $k !== 'local', ARRAY_FILTER_USE_BOTH);
            if ($at) {
                $stockp[] = ['id' => $p->id, 'sku' => $p->sku, 'name' => $p->name, 'at' => $at];
            }
        }
        $months = ['zh' => date('Y 年 n 月'), 'fr' => date('Y-m')];

        return view('warehouses.index', [
            'me' => $me, 'stats' => $st, 'iso' => array_map(fn ($o) => Warehouses::iso($o), $st),
            'vendors' => Warehouses::vendorList($me->uid), 'currencies' => Fx::CURRENCIES, 'base' => Fx::BASE,
            'locs' => Stock::locList(), 'trKinds' => Warehouses::trKinds(), 'trlog' => Warehouses::transferLog(), 'stockp' => $stockp,
            'today' => date('Y-m-d'), 'monthLabel' => $months[$me->lang] ?? date('F Y'),
            'edit' => ctype_digit((string) $r->query('edit')) ? Stock::db()->selectOne('SELECT * FROM warehouses WHERE id=?', [(int) $r->query('edit')]) : null,
        ]);
    }

    public function post(Request $r, Portal $me)
    {
        $this->guard($me, true);
        $back = \App\Support\Portal::url('warehouses');
        try {
            switch ($r->input('act')) {
                case 'delete':
                    abort_unless($me->isAdmin(), 403);
                    Warehouses::delete((int) $r->input('id'));
                    break;
                case 'assign':
                    Stock::db()->update('UPDATE products SET warehouse_id=? WHERE id=?', [(int) $r->input('warehouse_id') ?: null, (int) $r->input('product_id')]);
                    break;
                case 'transfer':
                    return redirect($back.'#transfer')->with('flash', Warehouses::saveTransfer($r, $me->uid));
                case 'transfer_delete':
                    abort_unless($me->isAdmin(), 403);
                    Warehouses::deleteTransfer((int) $r->input('id'));

                    return redirect($back.'#transfer')->with('flash', __('已撤销这次调拨，库存已还原。'));
                default:
                    Warehouses::save($r);
            }
        } catch (\InvalidArgumentException $e) {
            return redirect($back.($r->input('act') === 'transfer' ? '#transfer' : ''))->with('flash', $e->getMessage());
        }

        return redirect($back);
    }

    public function photo(Portal $me, int $wid)
    {
        $w = Stock::db()->selectOne('SELECT photo FROM warehouses WHERE id=?', [$wid]);
        abort_unless($w && $w->photo, 404);
        $path = realpath(config('portal.uploads_dir').'/'.$w->photo);
        abort_unless($path && str_starts_with($path, realpath(config('portal.uploads_dir'))), 404);

        return response()->file($path);
    }

    /** JSON for the "read sizes" button in the warehouse form */
    public function sizes(Request $r, Portal $me)
    {
        $this->guard($me, true);
        try {
            return response()->json(['ok' => true, 'sizes' => Warehouses::sizesFromPage(trim((string) $r->input('url')))]);
        } catch (\InvalidArgumentException $e) {
            return response()->json(['ok' => false, 'error' => $e->getMessage()], 400);
        } catch (\Throwable) {
            return response()->json(['ok' => false, 'error' => __('打不开这个网页，请检查网址。')], 400);
        }
    }

    public function vendorDelete(Request $r, Portal $me)
    {
        $this->guard($me, true);
        $vid = (int) $r->input('id');
        Stock::db()->delete('DELETE FROM wh_vendor_use WHERE vendor_id=?', [$vid]);
        Stock::db()->delete('DELETE FROM wh_vendors WHERE id=?', [$vid]);

        return response()->json(['ok' => true]);
    }
}
