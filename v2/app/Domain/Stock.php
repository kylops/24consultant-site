<?php

namespace App\Domain;

use Illuminate\Support\Facades\DB;

/**
 * Stock = the sum of stock moves (table moves: from_loc -> to_loc, qty). Same rules as the Python portal:
 *   location keys: 'warehouse' (the first warehouse), 'wh:<id>' (the others), 'fba' (Amazon), NULL (outside: factory, customer)
 *   'local' = all own warehouses together
 */
class Stock
{
    public static function db()
    {
        return DB::connection('company');
    }

    /** [product_id => [location => qty, 'local' => qty]] */
    public static function invMap(): array
    {
        $rows = self::db()->select('SELECT product_id, loc, SUM(x) n FROM (
                SELECT product_id, to_loc loc, qty x FROM moves WHERE to_loc IS NOT NULL
                UNION ALL SELECT product_id, from_loc, -qty FROM moves WHERE from_loc IS NOT NULL) mv GROUP BY product_id, loc');
        $m = [];
        foreach ($rows as $r) {
            $m[$r->product_id][$r->loc] = (int) ($r->n ?? 0);
        }
        foreach ($m as &$v) {
            $v['local'] = 0;
            foreach ($v as $k => $n) {
                if ($k === 'warehouse' || str_starts_with((string) $k, 'wh:')) {
                    $v['local'] += $n;
                }
            }
        }

        return $m;
    }

    public static function defaultWh(): ?object
    {
        return self::db()->selectOne('SELECT * FROM warehouses ORDER BY id LIMIT 1');
    }

    /** location key of a warehouse: the first one keeps the old key 'warehouse' */
    public static function whLoc(?object $w): string
    {
        if (! $w) {
            return 'warehouse';
        }
        $d = self::defaultWh();

        return (! $d || $w->id == $d->id) ? 'warehouse' : 'wh:'.$w->id;
    }

    /** [[key, label], ...] */
    public static function locList(bool $withFba = true): array
    {
        $out = [];
        foreach (self::db()->select('SELECT * FROM warehouses ORDER BY id') as $w) {
            $out[] = [self::whLoc($w), $w->code.(($w->name && $w->name !== $w->code) ? ' · '.$w->name : '')];
        }
        if (! $out) {
            $out[] = ['warehouse', __('本地总仓')];
        }
        if ($withFba) {
            $out[] = ['fba', __('亚马逊 FBA')];
        }

        return $out;
    }

    public static function locNames(): array
    {
        return collect(self::locList())->mapWithKeys(fn ($x) => [$x[0] => $x[1]])->all();
    }

    public static function addMove(int $pid, string $type, int $qty, ?string $from = null, ?string $to = null, ?string $date = null,
        ?string $channel = null, ?string $ref = null, ?float $price = null, ?string $notes = null, ?int $orderId = null, ?int $partnerId = null): int
    {
        self::db()->insert('INSERT INTO moves(product_id,date,type,from_loc,to_loc,qty,channel,ref,price,notes,order_id,partner_id,created_at) VALUES(?,?,?,?,?,?,?,?,?,?,?,?,?)',
            [$pid, $date ?: date('Y-m-d'), $type, $from, $to, $qty, $channel, $ref, $price, $notes, $orderId, $partnerId, date('Y-m-d\TH:i:s')]);

        return (int) self::db()->getPdo()->lastInsertId();
    }

    /** [product_id => units sold in the last N days] */
    public static function soldMap(int $days = 30): array
    {
        $since = date('Y-m-d', strtotime("-$days days"));
        $m = [];
        foreach (self::db()->select("SELECT product_id, SUM(qty) n FROM moves WHERE type='sale' AND date>=? GROUP BY product_id", [$since]) as $r) {
            $m[$r->product_id] = (int) $r->n;
        }

        return $m;
    }

    /** cubic metres one unit takes: carton size / units per carton, else the item's own size; null if unknown */
    public static function unitM3(object|array $p): ?float
    {
        $p = (object) $p;
        if (($p->ctn_qty ?? null) && ($p->ctn_l ?? null) && ($p->ctn_w ?? null) && ($p->ctn_h ?? null)) {
            return $p->ctn_l * $p->ctn_w * $p->ctn_h / 1e6 / $p->ctn_qty;
        }
        if (($p->unit_l ?? null) && ($p->unit_w ?? null) && ($p->unit_h ?? null)) {
            return $p->unit_l * $p->unit_w * $p->unit_h / 1e6;
        }

        return null;
    }
}
