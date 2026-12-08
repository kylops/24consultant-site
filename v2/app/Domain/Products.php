<?php

namespace App\Domain;

/**
 * Products and their numbers. calc() is the PHP twin of pcalc() in the Python portal: stock, units sold in 30 days,
 * landed cost, gross / net margin, wholesale margin and the alerts shown next to a product.
 * Money figures are only shown to people who may see costs; views check Portal::$cost / $fin before printing them.
 */
class Products
{
    public const STATUS = ['active' => '在售', 'paused' => '暂停', 'planned' => '计划中'];

    public const CHANNELS = ['amazon_fba' => '亚马逊 FBA', 'amazon_fbm' => '亚马逊自发货', 'website' => '网站', 'distributor' => '经销商', 'other' => '其他'];

    public const MTYPE = ['opening' => '期初', 'receive' => '入库', 'transfer' => '调拨', 'sale' => '售出', 'adjust' => '盘点调整'];

    public static function db()
    {
        return Stock::db();
    }

    public static function calc(object $row, array $inv, array $sold, bool $fin): object
    {
        $d = clone $row;
        $iv = $inv[$d->id] ?? [];
        $d->wh = $iv['local'] ?? ($iv['warehouse'] ?? 0);
        $d->fba = $iv['fba'] ?? 0;
        $d->stock = $d->wh + $d->fba;
        $d->sold30 = $sold[$d->id] ?? 0;
        $price = $d->price !== null ? (float) $d->price : null;
        $cost = $d->cost !== null ? (float) $d->cost : null;
        $msrp = $d->msrp !== null ? (float) $d->msrp : null;
        $ws = $d->wholesale !== null ? (float) $d->wholesale : null;
        $fee = $d->fee_pct !== null ? (float) $d->fee_pct : 0.15;
        $d->landed = $cost !== null ? $cost + (float) ($d->ship ?? 0) : null;
        $d->gross = ($price !== null && $d->landed !== null) ? $price - $d->landed : null;
        $d->gross_pct = ($d->gross !== null && $price) ? $d->gross / $price : null;
        $d->net = $d->gross !== null ? $price * (1 - $fee) - $d->landed : null;
        $d->net_pct = ($d->net !== null && $price) ? $d->net / $price : null;
        $d->disc = ($price && $msrp) ? 1 - $price / $msrp : null;
        $d->ws_profit = ($ws !== null && $cost !== null) ? $ws - $cost : null;
        $d->ws_pct = ($d->ws_profit !== null && $ws) ? $d->ws_profit / $ws : null;
        $al = [];
        if ($fin && $d->gross !== null && $d->gross < 0) {
            $al[] = ['bad', \App\Support\Portal::tr('按现价每件亏 ${v}（未扣佣金）', ['v' => sprintf('%.2f', -$d->gross)])];
        } elseif ($fin && $d->net !== null && $d->net < 0) {
            $al[] = ['warn', \App\Support\Portal::tr('扣 {f}% 佣金后每件亏 ${v}', ['f' => sprintf('%.0f', $fee * 100), 'v' => sprintf('%.2f', -$d->net)])];
        }
        if ($fin && $ws && $price && $ws > $price) {
            $al[] = ['bad', \App\Support\Portal::tr('批发价 ${w} 高于零售现价 ${p}', ['w' => sprintf('%.2f', $ws), 'p' => sprintf('%.2f', $price)])];
        }
        if ($fin && $d->ws_pct !== null && $d->ws_pct >= 0 && $d->ws_pct < 0.08) {
            $al[] = ['warn', \App\Support\Portal::tr('批发毛利只有 {v}%', ['v' => sprintf('%.1f', $d->ws_pct * 100)])];
        }
        if ($d->reorder_point !== null && $d->stock <= $d->reorder_point && $d->status === 'active') {
            $al[] = ['warn', \App\Support\Portal::tr('总库存 {s} 已到补货点 {r}', ['s' => $d->stock, 'r' => $d->reorder_point])];
        } elseif ($d->stock == 0 && $d->status === 'active') {
            $al[] = ['info', __('在售但库存为 0')];
        }
        $d->alerts = $al;

        return $d;
    }

    /** every product (or one brand's) with calc() applied */
    public static function all(?string $brand, bool $fin): array
    {
        $rows = $brand !== null && $brand !== ''
            ? self::db()->select('SELECT * FROM products WHERE brand=? ORDER BY category, id', [$brand])
            : self::db()->select('SELECT * FROM products ORDER BY brand, category, id');
        $inv = Stock::invMap();
        $sold = Stock::soldMap();

        return array_map(fn ($r) => self::calc($r, $inv, $sold, $fin), $rows);
    }

    public static function brands(): array
    {
        return array_map(fn ($r) => $r->brand, self::db()->select('SELECT DISTINCT brand FROM products ORDER BY brand'));
    }

    /** per brand: count, active, losing SKUs, average gross / net margin, stock, alerts */
    public static function brandStats(array $ps): array
    {
        $out = [];
        foreach ($ps as $p) {
            $k = $p->brand ?: __('未分类');
            $b = &$out[$k];
            $b ??= ['n' => 0, 'active' => 0, 'loss' => 0, 'gp' => [], 'np' => [], 'stock' => 0, 'alerts' => 0];
            $b['n']++;
            $b['active'] += $p->status === 'active' ? 1 : 0;
            $b['loss'] += ($p->gross !== null && $p->gross < 0) ? 1 : 0;
            if ($p->gross_pct !== null) {
                $b['gp'][] = $p->gross_pct;
            }
            if ($p->net_pct !== null) {
                $b['np'][] = $p->net_pct;
            }
            $b['stock'] += $p->stock;
            $b['alerts'] += count(array_filter($p->alerts, fn ($a) => $a[0] !== 'info'));
            unset($b);
        }
        foreach ($out as &$b) {
            $b['gp'] = $b['gp'] ? array_sum($b['gp']) / count($b['gp']) : null;
            $b['np'] = $b['np'] ? array_sum($b['np']) / count($b['np']) : null;
        }

        return $out;
    }

    /** groups for the product list: by brand › category (default), factory, brand or status */
    public static function groups(array $ps, string $by): array
    {
        $sn = [];
        foreach (self::db()->select('SELECT id, name FROM partners') as $r) {
            $sn[$r->id] = $r->name;
        }
        $key = match ($by) {
            'brand' => fn ($p) => $p->brand ?: __('未分类'),
            'supplier' => fn ($p) => $sn[$p->supplier_id] ?? __('未指定供应商'),
            'status' => fn ($p) => isset(self::STATUS[$p->status]) ? __(self::STATUS[$p->status]) : ($p->status ?: '—'),
            default => fn ($p) => ($p->brand ?: __('未分类')).' › '.($p->category ?: __('未分类')),
        };
        $g = [];
        foreach ($ps as $p) {
            $g[$key($p)][] = $p;
        }
        $out = [];
        foreach ($g as $name => $items) {
            $gp = array_values(array_filter(array_map(fn ($x) => $x->gross_pct, $items), fn ($v) => $v !== null));
            $out[] = ['name' => $name, 'items' => $items, 'n' => count($items),
                'stock' => array_sum(array_map(fn ($x) => $x->stock, $items)),
                'sold' => array_sum(array_map(fn ($x) => $x->sold30, $items)),
                'value' => array_sum(array_map(fn ($x) => $x->cost !== null ? $x->stock * $x->cost : 0, $items)),
                'gp' => $gp ? array_sum($gp) / count($gp) : null,
                'loss' => count(array_filter($items, fn ($x) => $x->gross !== null && $x->gross < 0))];
        }

        return $out;
    }
}
