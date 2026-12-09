<?php

namespace App\Http\Controllers;

use App\Domain\Batches;
use App\Domain\Eta;
use App\Domain\Fx;
use App\Domain\Stock;
use App\Domain\Warehouses;
use App\Support\Portal;
use Illuminate\Http\Request;
use Illuminate\Support\Str;

/**
 * Purchase batches: /shipments (all batches), /orders/new, /orders/{id} (one batch: steps, costs, files, SKUs, exchange
 * rates, receiving into stock, storage estimate) and the small actions on them.
 * Rights as in the Python portal: looking needs nothing special (staff included); changes need 'ops' write rights;
 * money (costs, receipts, exchange rates, CSV, storage estimate) needs the cost right; deleting a batch is for admins.
 * Still on the Python side, which has the PDF / photo reader and the quick-add pop-ups: creating a batch (/orders/new, /orders/import)
 * and uploading a document to a step (/orders/{id}/file).
 */
class BatchController extends Controller
{
    private function guard(Portal $me, bool $write = false, bool $money = false): void
    {
        abort_if($me->isPartner() || $me->role === 'warehouse', 403);
        abort_if($write && ! $me->can('ops', 2), 403);
        abort_if($money && ! $me->cost, 403);
    }

    private static function inum($v): ?int
    {
        return is_numeric($v) ? (int) $v : null;
    }

    private static function num($v): ?float
    {
        $v = is_string($v) ? str_replace([',', ' '], '', $v) : $v;

        return is_numeric($v) ? (float) $v : null;
    }

    private static function date($v): ?string
    {
        return (is_string($v) && preg_match('/^\d{4}-\d{2}-\d{2}$/', $v)) ? $v : null;
    }

    private static function partners(string $t): array
    {
        return Batches::db()->select('SELECT * FROM partners WHERE type=? ORDER BY name', [$t]);
    }

    public function index(Portal $me)
    {
        $this->guard($me);
        $pn = [];
        foreach (Batches::db()->select('SELECT id, name FROM partners') as $p) {
            $pn[$p->id] = $p->name;
        }
        $comps = array_map(fn ($o) => Batches::compute($o), Batches::db()->select('SELECT * FROM orders ORDER BY order_date DESC, id DESC'));
        $tot = ['n' => count($comps), 'qty' => array_sum(array_column($comps, 'qty')), 'total' => array_sum(array_column($comps, 'total'))];
        foreach (['goods', 'freight', 'duty', 'storage'] as $k) {
            $tot[$k] = array_sum(array_map(fn ($c) => $c['brk'][$k], $comps));
        }

        return view('batches.index', ['me' => $me, 'comps' => $comps, 'pn' => $pn, 'tot' => $tot, 'ov' => Batches::overview($comps)]);
    }

    public function show(int $oid, Portal $me)
    {
        $this->guard($me);
        $o = Batches::get($oid);
        $c = Batches::compute($o);
        $rates = [];
        foreach (Fx::CURRENCIES as $cur) {
            if ($cur !== Fx::BASE) {
                $rates[$cur] = Fx::rate($cur);
            }
        }
        $payments = [];
        if ($me->cost) {
            try {
                $payments = Batches::db()->select('SELECT * FROM payments WHERE order_id=? ORDER BY pay_date', [$oid]);
            } catch (\Throwable) {
            }
        }

        return view('batches.show', ['me' => $me, 'o' => $o, 'c' => $c, 'rates' => $rates, 'custom' => json_decode($o->custom_rates ?: '{}', true) ?: [],
            'status' => Batches::statusLabel($c), 'payments' => $payments, 'today' => date('Y-m-d'), 'locn' => Stock::locNames(),
            'allp' => Batches::db()->select('SELECT id, sku, name, variant FROM products ORDER BY brand, id'),
            'sups' => self::partners('supplier'), 'fwds' => self::partners('forwarder'), 'whs' => Batches::db()->select('SELECT id, code FROM warehouses ORDER BY id'),
            'recv' => Batches::db()->select('SELECT moves.*, products.sku FROM moves JOIN products ON products.id=moves.product_id WHERE order_id=? ORDER BY moves.id', [$oid])]);
    }

    private function back(int $oid, string $anchor = '')
    {
        return redirect(Portal::url('orders/'.$oid).($anchor ? '#'.$anchor : ''));
    }

    public function edit(Request $r, int $oid, Portal $me)
    {
        $this->guard($me, true);
        $o = Batches::get($oid);
        $db = Batches::db();
        $fin = $me->cost;
        $sp = $db->selectOne('SELECT * FROM partners WHERE id=?', [self::inum($r->input('supplier_id'))]);
        $db->update('UPDATE orders SET code=?,supplier=?,product=?,sku=?,qty=?,unit_price=?,price_currency=?,order_date=?,notes=?,supplier_id=?,forwarder_id=?,alloc=?,'
            .'contract_no=?,warehouse_id=?,lane=? WHERE id=?', [
                trim((string) $r->input('code')) ?: $o->code, $sp ? $sp->name : trim((string) $r->input('supplier')), trim((string) $r->input('product')),
                trim((string) $r->input('sku')), self::inum($r->input('qty')) ?? 0,
                $fin ? (self::num($r->input('unit_price')) ?? 0) : $o->unit_price, $fin && in_array($r->input('price_currency'), Fx::CURRENCIES, true) ? $r->input('price_currency') : $o->price_currency,
                self::date($r->input('order_date')) ?? $o->order_date, (string) $r->input('notes'), $sp?->id, self::inum($r->input('forwarder_id')),
                $fin ? ($r->input('alloc') === 'qty' ? 'qty' : 'value') : $o->alloc, trim((string) $r->input('contract_no')) ?: null,
                self::inum($r->input('warehouse_id')), isset(Eta::LANES[$r->input('lane')]) ? $r->input('lane') : null, $oid]);

        return $this->back($oid);
    }

    public function line(Request $r, int $oid, Portal $me)
    {
        $this->guard($me, true);
        Batches::get($oid);
        $db = Batches::db();
        if ($r->input('act') === 'delete') {
            $db->delete('DELETE FROM order_lines WHERE id=? AND order_id=?', [self::inum($r->input('id')), $oid]);
        } elseif (($pid = self::inum($r->input('product_id'))) && ($q = self::inum($r->input('qty')))) {
            $price = $me->cost ? (self::num($r->input('unit_price')) ?? 0) : (float) ($db->selectOne('SELECT cost FROM products WHERE id=?', [$pid])->cost ?? 0);
            $db->insert('INSERT INTO order_lines(order_id,product_id,qty,unit_price) VALUES(?,?,?,?)', [$oid, $pid, $q, $price]);
        } else {
            return $this->back($oid, 'lines')->with('flash', __('请选择产品并填写数量。'));
        }

        return $this->back($oid, 'lines');
    }

    public function destroy(int $oid, Portal $me)
    {
        $this->guard($me, true);
        abort_unless($me->isAdmin(), 403);
        Batches::get($oid);
        $db = Batches::db();
        $dir = config('portal.uploads_dir');
        foreach ($db->select('SELECT receipt FROM costs WHERE order_id=? AND receipt IS NOT NULL', [$oid]) as $c) {
            @unlink($dir.'/'.basename($c->receipt));
        }
        foreach ($db->select('SELECT fn FROM files WHERE order_id=?', [$oid]) as $x) {
            @unlink($dir.'/'.basename($x->fn));
        }
        $db->transaction(function () use ($db, $oid) {
            foreach (['costs', 'steps', 'outbound', 'files', 'step_log', 'order_lines'] as $t) {
                $db->delete("DELETE FROM $t WHERE order_id=?", [$oid]);
            }
            $db->delete('DELETE FROM orders WHERE id=?', [$oid]);
        });

        return redirect(Portal::url('shipments'));
    }

    public function fx(Request $r, int $oid, Portal $me)
    {
        $this->guard($me, true, true);
        Batches::get($oid);
        $rates = [];
        foreach (Fx::CURRENCIES as $c) {
            if ($c !== Fx::BASE && ($v = self::num($r->input('rate_'.$c)))) {
                $rates[$c] = $v;
            }
        }
        Batches::db()->update('UPDATE orders SET fx_mode=?, custom_rates=? WHERE id=?', [$r->input('mode') === 'custom' ? 'custom' : 'live', json_encode($rates ?: new \stdClass), $oid]);

        return $this->back($oid, 'fx');
    }

    public function step(Request $r, int $oid, string $key, Portal $me)
    {
        $this->guard($me, true);
        $o = Batches::get($oid);
        abort_unless(in_array($key, Batches::stepKeys($o), true), 404);
        $vals = ['plan_start' => self::date($r->input('plan_start')), 'plan_end' => self::date($r->input('plan_end')), 'start_date' => self::date($r->input('start_date')),
            'end_date' => self::date($r->input('end_date')), 'days' => self::inum($r->input('days')), 'vendor' => trim((string) $r->input('vendor')),
            'ref' => trim((string) $r->input('ref')), 'notes' => (string) $r->input('notes'), 'done' => $r->boolean('done') ? 1 : 0, 'confirmed' => $r->boolean('confirmed') ? 1 : 0];
        Batches::setStep($oid, $key, $vals, 'manual', $me->uid);
        if ($key === 'order' && $vals['ref'] && ! $o->contract_no) {
            Batches::db()->update('UPDATE orders SET contract_no=? WHERE id=?', [$vals['ref'], $oid]);
        }

        return $this->back($oid, 's-'.$key);
    }

    private static function saveUpload($file): ?array
    {
        if (! $file || ! $file->isValid()) {
            return null;
        }
        $ext = strtolower($file->getClientOriginalExtension());
        if (! in_array($ext, config('portal.allowed_uploads'), true)) {
            throw new \InvalidArgumentException(__('不支持的文件类型。'));
        }
        $fn = Str::lower(str_replace('-', '', (string) Str::uuid())).'.'.$ext;
        $file->move(config('portal.uploads_dir'), $fn);
        $orig = preg_replace('/[^A-Za-z0-9._-]+/', '_', $file->getClientOriginalName()) ?: 'file.'.$ext;

        return [$fn, trim($orig, '._') ?: 'file.'.$ext];
    }

    public function costAdd(Request $r, int $oid, Portal $me)
    {
        $this->guard($me, true, true);
        $o = Batches::get($oid);
        $key = (string) $r->input('step_key');
        abort_unless(in_array($key, Batches::stepKeys($o), true), 404);
        $amt = self::num($r->input('amount'));
        if ($amt === null) {
            return $this->back($oid, 's-'.$key)->with('flash', __('请填写金额。'));
        }
        try {
            [$fn, $orig] = self::saveUpload($r->file('receipt')) ?? [null, null];
        } catch (\InvalidArgumentException $e) {
            return $this->back($oid, 's-'.$key)->with('flash', $e->getMessage());
        }
        Batches::db()->insert('INSERT INTO costs(order_id,step_key,label,vendor,amount,currency,date,receipt,receipt_orig) VALUES(?,?,?,?,?,?,?,?,?)',
            [$oid, $key, trim((string) $r->input('label')) ?: '费用', trim((string) $r->input('vendor')), $amt,
                in_array($r->input('currency'), Fx::CURRENCIES, true) ? $r->input('currency') : 'CNY', self::date($r->input('date')) ?: date('Y-m-d'), $fn, $orig]);

        return $this->back($oid, 's-'.$key);
    }

    public function costDelete(int $cid, Portal $me)
    {
        $this->guard($me, true, true);
        $c = Batches::db()->selectOne('SELECT * FROM costs WHERE id=?', [$cid]);
        abort_unless($c, 404);
        if ($c->receipt) {
            @unlink(config('portal.uploads_dir').'/'.basename($c->receipt));
        }
        Batches::db()->delete('DELETE FROM costs WHERE id=?', [$cid]);

        return $this->back($c->order_id, 's-'.$c->step_key);
    }

    public function receipt(int $cid, Portal $me)
    {
        $this->guard($me, false, true);
        $c = Batches::db()->selectOne('SELECT * FROM costs WHERE id=?', [$cid]);
        abort_unless($c && $c->receipt, 404);

        return response()->file(config('portal.uploads_dir').'/'.basename($c->receipt), ['Content-Disposition' => 'inline; filename="'.addslashes($c->receipt_orig ?: $c->receipt).'"']);
    }

    public function receiptAttach(Request $r, int $cid, Portal $me)
    {
        $this->guard($me, true, true);
        $c = Batches::db()->selectOne('SELECT * FROM costs WHERE id=?', [$cid]);
        abort_unless($c, 404);
        try {
            if ($up = self::saveUpload($r->file('receipt'))) {
                if ($c->receipt) {
                    @unlink(config('portal.uploads_dir').'/'.basename($c->receipt));
                }
                Batches::db()->update('UPDATE costs SET receipt=?, receipt_orig=? WHERE id=?', [$up[0], $up[1], $cid]);
            }
        } catch (\InvalidArgumentException) {
        }
        $nx = (string) $r->input('next');

        return str_starts_with($nx, '/receipts') ? redirect($nx) : $this->back($c->order_id, 's-'.$c->step_key);
    }

    public function file(int $xid, Portal $me)
    {
        $this->guard($me);
        $f = Batches::db()->selectOne('SELECT * FROM files WHERE id=?', [$xid]);
        abort_unless($f, 404);
        abort_if($f->step_key === 'order' && ! $me->cost, 403);          // contracts and proforma invoices carry prices

        return response()->file(config('portal.uploads_dir').'/'.basename($f->fn), ['Content-Disposition' => 'inline; filename="'.addslashes($f->orig ?: $f->fn).'"']);
    }

    public function fileDelete(int $xid, Portal $me)
    {
        $this->guard($me, true);
        $f = Batches::db()->selectOne('SELECT * FROM files WHERE id=?', [$xid]);
        abort_unless($f, 404);
        abort_if($f->step_key === 'order' && ! $me->cost, 403);
        @unlink(config('portal.uploads_dir').'/'.basename($f->fn));
        Batches::db()->delete('DELETE FROM files WHERE id=?', [$xid]);

        return $this->back($f->order_id, 's-'.$f->step_key);
    }

    public function csv(int $oid, Portal $me)
    {
        $this->guard($me, false, true);
        $o = Batches::get($oid);
        $c = Batches::compute($o, false);
        $out = fopen('php://temp', 'w+');
        fputcsv($out, [__('步骤'), __('项目'), __('供应商/公司'), __('日期'), __('金额'), __('币种'), __('折合').Fx::BASE]);
        foreach ($c['rows'] as $r) {
            foreach ($r['costs'] as $x) {
                fputcsv($out, [$r['name'], $x['label'], $x['vendor'], $x['date'], $x['amount'], $x['currency'], round(Batches::toBase($o, $x['amount'], $x['currency']) ?? 0, 2)]);
            }
        }
        fputcsv($out, []);
        fputcsv($out, [__('合计'), '', '', '', '', '', round($c['total'], 2)]);
        rewind($out);

        return response("\u{FEFF}".stream_get_contents($out), 200, ['Content-Type' => 'text/csv; charset=utf-8',
            'Content-Disposition' => 'attachment; filename="'.preg_replace('/[^A-Za-z0-9._-]/', '_', $o->code).'.csv"']);
    }

    public function receive(Request $r, int $oid, Portal $me)
    {
        $this->guard($me, true);
        $o = Batches::get($oid);
        $db = Batches::db();
        $p = $db->selectOne('SELECT * FROM products WHERE id=?', [self::inum($r->input('product_id'))]);
        $qty = self::inum($r->input('qty'));
        if (! $p) {
            return $this->back($oid, 'out')->with('flash', __('请选择产品。'));
        }
        if (! $qty || $qty <= 0) {
            return $this->back($oid, 'out')->with('flash', __('请填写入库数量。'));
        }
        $w = $db->selectOne('SELECT * FROM warehouses WHERE id=?', [self::inum($r->input('warehouse_id')) ?: ($o->warehouse_id ?: ($p->warehouse_id ?: 0))]) ?: Stock::defaultWh();
        Stock::addMove($p->id, 'receive', $qty, null, Stock::whLoc($w), self::date($r->input('date')), null, $o->code, null, '进货订单入库', $oid);
        if ($w && ! $o->warehouse_id) {
            $db->update('UPDATE orders SET warehouse_id=? WHERE id=?', [$w->id, $oid]);
        }
        if ($r->boolean('setcost') && $me->cost) {
            $c = Batches::compute($o, false);
            $ln = null;
            foreach ($c['lines'] as $l) {
                if ((int) $l['product_id'] === (int) $p->id) {
                    $ln = $l;
                    break;
                }
            }
            $cost = $ln && $ln['unit_landed'] !== null ? $ln['unit_landed'] : $c['unit'];
            if ($cost !== null) {
                $db->update('UPDATE products SET cost=?, updated_at=? WHERE id=?', [round($cost, 2), date('Y-m-d\TH:i:s'), $p->id]);
            }
        }

        return $this->back($oid, 'out')->with('flash', Portal::tr('{sku} 已入库 {n} 件到 {w}。', ['sku' => $p->sku, 'n' => $qty, 'w' => $w ? $w->code : __('本地总仓')]));
    }

    public function storage(Request $r, int $oid, Portal $me)
    {
        $this->guard($me, true, true);
        $o = Batches::get($oid);
        $db = Batches::db();
        $w = $db->selectOne('SELECT * FROM warehouses WHERE id=?', [self::inum($r->input('warehouse_id')) ?: ($o->warehouse_id ?: 0)]) ?: Stock::defaultWh();
        $stw = $db->selectOne("SELECT * FROM steps WHERE order_id=? AND `key`='warehouse'", [$oid]);
        $on = $stw ? ($stw->start_date ?: $stw->plan_start) : null;
        $rate = Warehouses::rate($w, $on ?: date('Y-m-d'));
        $months = self::num($r->input('months')) ?: 1;
        if (! $rate) {
            return $this->back($oid, 's-warehouse')->with('flash', __('先在"仓库"页建好仓库，填上月租金和容积。'));
        }
        $m3 = 0.0;
        $miss = [];
        foreach ($db->select('SELECT order_lines.qty lq, products.* FROM order_lines JOIN products ON products.id=order_lines.product_id WHERE order_id=?', [$oid]) as $l) {
            $v = Stock::unitM3($l);
            if ($v === null) {
                $miss[] = $l->sku;
            } else {
                $m3 += $v * (int) $l->lq;
            }
        }
        if (! $m3) {
            return $this->back($oid, 's-warehouse')->with('flash', __('这一批的产品都还没填尺寸，算不出体积。请先在产品页填写外箱尺寸和每箱件数。'));
        }
        $amt = round($m3 * $rate * $months, 2);
        $mg = rtrim(rtrim(sprintf('%.6f', $months), '0'), '.');
        $db->insert('INSERT INTO costs(order_id,step_key,label,vendor,amount,currency,date) VALUES(?,?,?,?,?,?,?)',
            [$oid, 'warehouse', sprintf('仓储费（按体积 %.2f m³ × %s 月）', $m3, $mg), $w->code, $amt, Fx::BASE, date('Y-m-d')]);
        $db->update('UPDATE orders SET warehouse_id=? WHERE id=?', [$w->id, $oid]);
        $msg = Portal::tr('已按体积 {m} m³、每立方米每月 ${r} 估算仓储费 ${a}。', ['m' => sprintf('%.2f', $m3), 'r' => sprintf('%.2f', $rate), 'a' => number_format($amt, 2)])
            .($miss ? __('这些 SKU 没有尺寸，没算进去：').implode(', ', $miss) : '');

        return $this->back($oid, 's-warehouse')->with('flash', $msg);
    }
}
