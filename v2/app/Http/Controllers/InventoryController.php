<?php

namespace App\Http\Controllers;

use App\Domain\Products;
use App\Domain\Stock;
use App\Support\Portal;
use Illuminate\Http\Request;

/**
 * Stock ledger (/inventory): stock per product in own warehouses and at Amazon FBA, and the stock operations
 * (send to FBA, sync FBA count, sale, receive, count adjustment, FBA removal, undo a line).
 * Looking: everyone in the company. Operations: write rights on inventory. Sale prices only from people who may see finance.
 */
class InventoryController extends Controller
{
    public function index(Request $r, Portal $me)
    {
        abort_if($me->isPartner(), 403);
        $brand = (string) $r->query('brand', '');
        $ps = Products::all($brand, $me->fin && $me->cost);
        $db = Stock::db();

        return view('inventory.index', [
            'me' => $me, 'ps' => $ps, 'brand' => $brand, 'brands' => Products::brands(), 'ro' => ! $me->can('inv', 2),
            'log' => $db->select('SELECT moves.*, products.sku, products.name, products.variant FROM moves JOIN products ON products.id=moves.product_id ORDER BY moves.id DESC LIMIT 60'),
            'tot' => ['wh' => array_sum(array_column($ps, 'wh')), 'fba' => array_sum(array_column($ps, 'fba')), 'all' => array_sum(array_column($ps, 'stock')),
                'sold' => array_sum(array_column($ps, 'sold30')), 'value' => array_sum(array_map(fn ($p) => $p->cost !== null ? $p->stock * $p->cost : 0, $ps))],
            'allp' => $db->select('SELECT id, sku, name, variant FROM products ORDER BY brand, id'),
            'locn' => Stock::locNames(), 'wlocs' => Stock::locList(false), 'today' => date('Y-m-d'),
            'buyers' => $db->select("SELECT * FROM partners WHERE type IN ('distributor','customer') ORDER BY name"),
        ]);
    }

    public function post(Request $r, Portal $me)
    {
        abort_if($me->isPartner() || ! $me->can('inv', 2), 403);
        $back = redirect(Portal::url('inventory').($r->query('brand') ? '?brand='.urlencode($r->query('brand')) : ''));
        try {
            $msg = $this->apply($r, $me);
        } catch (\InvalidArgumentException $e) {
            $msg = $e->getMessage();
        }

        return $msg ? $back->with('flash', $msg) : $back;
    }

    private function apply(Request $r, Portal $me): ?string
    {
        $db = Stock::db();
        $act = (string) $r->input('act');
        if ($act === 'delete') {
            $db->delete('DELETE FROM moves WHERE id=?', [(int) $r->input('id')]);

            return null;
        }
        $p = $db->selectOne('SELECT * FROM products WHERE id=?', [(int) $r->input('product_id')]);
        if (! $p) {
            throw new \InvalidArgumentException(__('请选择产品。'));
        }
        $have = Stock::invMap()[$p->id] ?? [];
        $d = $r->input('date') ?: null;
        if ($d !== null && ! preg_match('/^\d{4}-\d{2}-\d{2}$/', $d)) {
            $d = null;
        }
        $ref = trim((string) $r->input('ref')) ?: null;
        $notes = trim((string) $r->input('notes')) ?: null;
        $qty = filter_var($r->input('qty'), FILTER_VALIDATE_INT);
        $qty = $qty === false ? null : $qty;
        if ($act === 'fba_sync') {
            if ($qty === null || $qty < 0) {
                throw new \InvalidArgumentException(__('请填写亚马逊后台现在的 FBA 可售数量。'));
            }
            $diff = ($have['fba'] ?? 0) - $qty;
            if ($diff > 0) {
                Stock::addMove($p->id, 'sale', $diff, 'fba', null, $d, 'amazon_fba', null, null, '按亚马逊后台数量同步');
            } elseif ($diff < 0) {
                Stock::addMove($p->id, 'adjust', -$diff, null, 'fba', $d, null, null, null, '按亚马逊后台数量同步（多出）');
            }

            return Portal::tr('{sku}：FBA 库存已同步为 {n}', ['sku' => $p->sku, 'n' => $qty])
                .($diff > 0 ? Portal::tr('，记为售出 {n} 件。', ['n' => $diff]) : __('。'));
        }
        if (! $qty || ($qty < 0 && $act !== 'adjust')) {
            throw new \InvalidArgumentException(__('请填写数量。'));
        }
        $LN = Stock::locNames();
        $need = function (string $loc, int $n) use ($have, $LN) {
            if (($have[$loc] ?? 0) < $n) {
                throw new \InvalidArgumentException(Portal::tr('{loc}只有 {h} 件，不够 {n} 件。', ['loc' => $LN[$loc] ?? $loc, 'h' => $have[$loc] ?? 0, 'n' => $n]));
            }
        };
        $wl = $r->input('wloc');
        $wl = (isset($LN[$wl]) && $wl !== 'fba') ? $wl : 'warehouse';
        switch ($act) {
            case 'receive':
                Stock::addMove($p->id, 'receive', $qty, null, $wl, $d, null, $ref, null, $notes);
                break;
            case 'to_fba':
                $need($wl, $qty);
                Stock::addMove($p->id, 'transfer', $qty, $wl, 'fba', $d, null, $ref, null, $notes);
                break;
            case 'from_fba':
                $need('fba', $qty);
                Stock::addMove($p->id, 'transfer', $qty, 'fba', $wl, $d, null, $ref, null, $notes ?? 'FBA 移除/退回总仓');
                break;
            case 'sale':
                $ch = isset(Products::CHANNELS[$r->input('channel')]) ? $r->input('channel') : 'other';
                $loc = $ch === 'amazon_fba' ? 'fba' : $wl;
                $need($loc, $qty);
                $price = ($me->fin && is_numeric($r->input('price'))) ? (float) $r->input('price') : null;
                $buyer = (int) $r->input('partner_id') ?: null;
                if ($buyer && ! $db->selectOne("SELECT 1 x FROM partners WHERE id=? AND type IN ('distributor','customer')", [$buyer])) {
                    $buyer = null;
                }
                Stock::addMove($p->id, 'sale', $qty, $loc, null, $d, $ch, $ref, $price, $notes, null, $buyer);
                break;
            case 'adjust':
                $loc = isset($LN[$r->input('loc')]) ? $r->input('loc') : $wl;
                if ($qty > 0) {
                    Stock::addMove($p->id, 'adjust', $qty, null, $loc, $d, null, null, null, $notes ?? '盘点调整');
                } else {
                    $need($loc, -$qty);
                    Stock::addMove($p->id, 'adjust', -$qty, $loc, null, $d, null, null, null, $notes ?? '盘点调整');
                }
                break;
            default:
                abort(400);
        }

        return null;
    }
}
