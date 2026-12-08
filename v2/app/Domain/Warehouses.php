<?php

namespace App\Domain;

use App\Http\Middleware\AuditLog;
use Illuminate\Http\Request;
use Illuminate\Support\Facades\Http;
use Illuminate\Support\Str;

/**
 * Warehouses: space, rent, what is stored where, the cost per cubic metre, transfers between warehouses.
 * Ported from the Python portal (app.py: warehouse_stats, wh_month_cost, wh_rate, wh_iso, save_wh, save_transfer...).
 */
class Warehouses
{
    public const FT = 0.3048;

    public const COLORS = ['#d6224a', '#2b6cb0', '#2f855a', '#b7791f', '#6b46c1', '#c05621', '#2c7a7b', '#718096'];

    public const VENDOR_DEFAULTS = ['FedEx', 'UPS', 'Canada Post', 'Purolator', 'DHL', 'Canpar', 'Loomis', 'Intelcom', 'U-Haul', 'Budget Truck Rental'];

    public static function trKinds(): array
    {
        return ['courier' => __('快递（FedEx / UPS / Canada Post 等）'), 'truck' => __('租车 / 卡车运费'), 'labor' => __('搬运工人'), 'pallet' => __('托盘 / 包材'),
            'fuel' => __('油费 / 过路费'), 'equip' => __('叉车 / 设备租用'), 'handling' => __('仓库进出库费'), 'other' => __('其他')];
    }

    private static function db()
    {
        return Stock::db();
    }

    /** what the unit costs per month on a date: rent (with the opening discount) + monthly admin fee, in CAD */
    public static function monthCost(?object $w, ?string $on = null): ?array
    {
        if (! $w || ! $w->rent) {
            return null;
        }
        $on = $on ?: date('Y-m-d');
        $r = Fx::rate($w->currency ?: Fx::BASE)[0];
        if ($r === null) {
            return null;
        }
        $rent = (float) $w->rent;
        $promo = false;
        if ($w->start_date && $w->promo_pct && $w->promo_months) {
            $d0 = \DateTime::createFromFormat('Y-m-d', $w->start_date);
            $d1 = \DateTime::createFromFormat('Y-m-d', $on);
            if ($d0 && $d1) {
                $idx = ((int) $d1->format('Y') - (int) $d0->format('Y')) * 12 + (int) $d1->format('n') - (int) $d0->format('n') - ((int) $d1->format('j') < (int) $d0->format('j') ? 1 : 0);
                if ($idx >= 0 && $idx < $w->promo_months) {
                    $rent *= (1 - $w->promo_pct);
                    $promo = true;
                }
            }
        }
        $admin = (float) ($w->admin_fee ?? 0);

        return ['rent' => $rent * $r, 'admin' => $admin * $r, 'total' => ($rent + $admin) * $r, 'promo' => $promo];
    }

    /** CAD per cubic metre of usable space per month */
    public static function rate(?object $w, ?string $on = null): ?float
    {
        if (! $w || ! $w->volume) {
            return null;
        }
        $mc = self::monthCost($w, $on);

        return $mc ? $mc['total'] / ($w->volume * ($w->usable ?: 1)) : null;
    }

    /** per warehouse: space, use, rent, and every product stored in it */
    public static function stats(): array
    {
        $whs = self::db()->select('SELECT * FROM warehouses ORDER BY code, id');
        $inv = Stock::invMap();
        $prods = $whs ? self::db()->select('SELECT * FROM products ORDER BY brand, id') : [];
        $out = [];
        foreach ($whs as $w) {
            $loc = Stock::whLoc($w);
            $rt = self::rate($w);
            $o = ['w' => $w, 'loc' => $loc, 'rate' => $rt, 'occ' => 0.0, 'units' => 0, 'items' => [], 'nodim' => 0];
            foreach ($prods as $p) {
                $st = $inv[$p->id][$loc] ?? 0;
                if ($st <= 0) {
                    continue;
                }
                $v = Stock::unitM3($p);
                $o['units'] += $st;
                if ($v === null) {
                    $o['nodim']++;
                } else {
                    $o['occ'] += $v * $st;
                }
                $o['items'][] = ['p' => $p, 'stock' => $st, 'v' => $v, 'm3' => $v ? $v * $st : null,
                    'cost' => ($v && $rt) ? $v * $st * $rt : null, 'per_unit' => ($v && $rt) ? $v * $rt : null];
            }
            $cap = ($w->volume ?: 0) * ($w->usable ?: 1);
            $o['cap'] = $cap;
            $o['pct'] = $cap ? $o['occ'] / $cap : null;
            $o['rent_cad'] = $rt ? $rt * $cap : null;
            $o['used_cost'] = $rt ? $o['occ'] * $rt : null;
            $o['idle'] = $o['rent_cad'] !== null ? $o['rent_cad'] - $o['used_cost'] : null;
            $out[$w->id] = $o;
        }

        return $out;
    }

    // ------------------------------------------------------------------ 2-D drawing (isometric box with the stock inside)
    private static function shade(string $hex, float $k): string
    {
        [$r, $g, $b] = [hexdec(substr($hex, 1, 2)), hexdec(substr($hex, 3, 2)), hexdec(substr($hex, 5, 2))];

        return sprintf('#%02x%02x%02x', ...array_map(fn ($c) => max(0, min(255, (int) ($c * $k))), [$r, $g, $b]));
    }

    public static function iso(array $o): ?array
    {
        $w = $o['w'];
        if ($w->dim_l && $w->dim_w && $w->dim_h) {
            [$L, $W, $H] = [$w->dim_l * self::FT, $w->dim_w * self::FT, $w->dim_h * self::FT];
        } elseif ($w->volume) {
            $H = 2.4;
            $L = sqrt($w->volume / $H * 1.5);
            $W = $w->volume / $H / $L;
        } else {
            return null;
        }
        $c30 = 0.92;
        $s30 = 0.3;
        $k = min(300 / (($L + $W) * $c30), 210 / (($L + $W) * $s30 + $H));
        $ox = 56 + $W * $c30 * $k;
        $oy = 20 + $H * $k;
        $P = fn ($a, $b, $z) => [$ox + ($a - $b) * $c30 * $k, $oy + ($a + $b) * $s30 * $k - $z * $k];
        $poly = fn ($pts, $fill, $stroke = 'none', $sw = 1) => sprintf('<polygon points="%s" fill="%s" stroke="%s" stroke-width="%s" stroke-linejoin="round"/>',
            implode(' ', array_map(fn ($p) => sprintf('%.1f,%.1f', $p[0], $p[1]), $pts)), $fill, $stroke, $sw);
        $line = fn ($p1, $p2, $dash = false) => sprintf('<line x1="%.1f" y1="%.1f" x2="%.1f" y2="%.1f" stroke="#8d96a0" stroke-width="1.3" %s/>',
            $p1[0], $p1[1], $p2[0], $p2[1], $dash ? 'stroke-dasharray="3 3"' : '');
        $lab = fn ($p, $t, $anc = 'middle') => sprintf('<text x="%.1f" y="%.1f" font-size="12" fill="#5d6670" text-anchor="%s">%s</text>', $p[0], $p[1], $anc, e($t));
        $ft = fn ($m) => sprintf('%.1f ft', $m / self::FT);
        $line2 = fn ($p1, $p2) => sprintf('<line x1="%.1f" y1="%.1f" x2="%.1f" y2="%.1f" stroke="#fff" stroke-opacity=".55" stroke-width=".7"/>', $p1[0], $p1[1], $p2[0], $p2[1]);

        $s = [$poly([$P(0, 0, 0), $P($L, 0, 0), $P($L, $W, 0), $P(0, $W, 0)], '#eef0f2'),
            $poly([$P(0, 0, 0), $P(0, $W, 0), $P(0, $W, $H), $P(0, 0, $H)], '#f6f7f8', '#cfd4d9'),
            $poly([$P(0, 0, 0), $P($L, 0, 0), $P($L, 0, $H), $P(0, 0, $H)], '#f1f3f4', '#cfd4d9')];

        $blocks = [];
        $legend = [];
        $over = false;
        $i = 0;
        foreach (array_values(array_filter($o['items'], fn ($x) => $x['m3'])) as $it) {
            $p = $it['p'];
            $col = self::COLORS[$i++ % count(self::COLORS)];
            if ($p->ctn_qty && $p->ctn_l && $p->ctn_w && $p->ctn_h) {
                $dims = [$p->ctn_l, $p->ctn_w, $p->ctn_h];
                $per = (int) $p->ctn_qty;
            } else {
                $dims = [$p->unit_l, $p->unit_w, $p->unit_h];
                $per = 1;
            }
            rsort($dims);
            [$cl, $cw, $ch] = array_map(fn ($d) => $d / 100.0, $dims);
            [$ch, $cw] = [min($ch, $cw), max($ch, $cw)];
            $n = max(1, (int) ceil($it['stock'] / $per));
            $zmax = max(1, (int) (min($H, 2.0) / $ch));
            $ymax = max(1, (int) ($W / $cw));
            $xmax = max(1, (int) ($L / $cl));
            $best = null;
            for ($nz = 1; $nz <= min($zmax, $n); $nz++) {
                for ($ny = 1; $ny <= min($ymax, $n); $ny++) {
                    $nx = (int) ceil($n / ($nz * $ny));
                    if ($nx > $xmax) {
                        continue;
                    }
                    $d = [$nx * $cl, $ny * $cw, $nz * $ch];
                    $sc = max($d) / min($d) + 3.0 * ($nx * $ny * $nz - $n) / $n;
                    if ($best === null || $sc < $best[0]) {
                        $best = [$sc, $nx, $ny, $nz];
                    }
                }
            }
            if ($best === null) {
                $best = [0, $xmax, $ymax, $zmax];
                $over = true;
            }
            [, $nx, $ny, $nz] = $best;
            $blocks[] = ['nx' => $nx, 'ny' => $ny, 'nz' => $nz, 'la' => $nx * $cl, 'lb' => $ny * $cw, 'lh' => $nz * $ch, 'col' => $col];
            $legend[] = ['sku' => $p->sku, 'color' => $col, 'm3' => $it['m3'], 'stock' => $it['stock'], 'n' => $n, 'per' => $per,
                'dims' => implode(' × ', array_map(fn ($d) => sprintf('%g', $d), $dims))];
        }
        $placed = [];
        [$ra, $rb, $rlen, $gap] = [0.0, 0.0, 0.0, 0.03];
        foreach ($blocks as $bk) {
            if ($rb + $bk['lb'] > $W + 1e-6) {
                [$rb, $ra, $rlen] = [0.0, $ra + $rlen + $gap, 0.0];
            }
            if ($ra + $bk['la'] > $L + 1e-6) {
                $over = true;
                continue;
            }
            $placed[] = [$ra, $rb, $bk];
            $rb += $bk['lb'] + $gap;
            $rlen = max($rlen, $bk['la']);
        }
        usort($placed, fn ($x, $y) => (($x[0] + $x[2]['la']) + ($x[1] + $x[2]['lb'])) <=> (($y[0] + $y[2]['la']) + ($y[1] + $y[2]['lb'])));
        foreach ($placed as [$a0, $b0, $bk]) {
            [$a1, $b1, $h, $col] = [$a0 + $bk['la'], $b0 + $bk['lb'], $bk['lh'], $bk['col']];
            $s[] = $poly([$P($a0, $b1, 0), $P($a1, $b1, 0), $P($a1, $b1, $h), $P($a0, $b1, $h)], self::shade($col, .88), '#fff', .8);
            $s[] = $poly([$P($a1, $b0, 0), $P($a1, $b1, 0), $P($a1, $b1, $h), $P($a1, $b0, $h)], self::shade($col, .68), '#fff', .8);
            $s[] = $poly([$P($a0, $b0, $h), $P($a1, $b0, $h), $P($a1, $b1, $h), $P($a0, $b1, $h)], self::shade($col, 1.14), '#fff', .8);
            for ($i = 1; $i < $bk['nx']; $i++) {
                $x = $a0 + ($a1 - $a0) * $i / $bk['nx'];
                $s[] = $line2($P($x, $b1, 0), $P($x, $b1, $h));
                $s[] = $line2($P($x, $b0, $h), $P($x, $b1, $h));
            }
            for ($j = 1; $j < $bk['ny']; $j++) {
                $y = $b0 + ($b1 - $b0) * $j / $bk['ny'];
                $s[] = $line2($P($a1, $y, 0), $P($a1, $y, $h));
                $s[] = $line2($P($a0, $y, $h), $P($a1, $y, $h));
            }
            for ($kk = 1; $kk < $bk['nz']; $kk++) {
                $z = $h * $kk / $bk['nz'];
                $s[] = $line2($P($a0, $b1, $z), $P($a1, $b1, $z));
                $s[] = $line2($P($a1, $b0, $z), $P($a1, $b1, $z));
            }
        }
        array_push($s, $line($P(0, $W, 0), $P($L, $W, 0)), $line($P($L, 0, 0), $P($L, $W, 0)), $line($P(0, 0, 0), $P(0, 0, $H), true),
            $line($P($L, 0, 0), $P($L, 0, $H)), $line($P($L, $W, 0), $P($L, $W, $H)), $line($P(0, $W, 0), $P(0, $W, $H)),
            $line($P(0, 0, $H), $P($L, 0, $H)), $line($P($L, 0, $H), $P($L, $W, $H)), $line($P(0, $W, $H), $P($L, $W, $H)), $line($P(0, 0, $H), $P(0, $W, $H), true));
        [$pl, $pw, $ph] = [$P($L / 2, $W, 0), $P($L, $W / 2, 0), $P(0, $W, $H / 2)];
        array_push($s, $lab([$pl[0] - 8, $pl[1] + 24], $ft($L)), $lab([$pw[0] + 14, $pw[1] + 16], $ft($W), 'start'), $lab([$ph[0] - 8, $ph[1] + 4], $ft($H), 'end'));
        $py = null;
        if ($w->dim_l && $w->dim_w && $w->dim_h) {        // a 1.75 m person beside the near corner, for scale
            [$px, $py] = $P($L + 0.7, $W * 0.12, 0);
            $hh = 1.75 * $k;
            $s[] = sprintf('<g fill="#9aa3ad" opacity=".9"><circle cx="%.1f" cy="%.1f" r="%.1f"/><rect x="%.1f" y="%.1f" width="%.1f" height="%.1f" rx="%.1f"/></g>',
                $px, $py - $hh + 0.13 * $k, 0.13 * $k, $px - 0.21 * $k, $py - $hh + 0.3 * $k, 0.42 * $k, $hh - 0.3 * $k, 0.12 * $k);
            $s[] = sprintf('<text x="%.1f" y="%.1f" font-size="11" fill="#8a9099" text-anchor="middle">%s</text>', $px, $py - $hh - 6, e(__('人 1.75 m')));
        }
        $wd = (int) (($L + $W) * $c30 * $k + 130);
        $ht = (int) ($oy + ($L + $W) * $s30 * $k + 30);
        if ($py !== null) {
            $ht = max($ht, (int) ($py + 24));
        }

        return ['svg' => sprintf('<svg viewBox="0 0 %d %d" class="whiso" role="img">%s</svg>', $wd, $ht, implode('', $s)), 'legend' => $legend, 'over' => $over];
    }

    // ------------------------------------------------------------------ add / edit
    private static function num($v, $default = null): ?float
    {
        $v = str_replace(',', '', trim((string) $v));

        return $v === '' || ! is_numeric($v) ? $default : (float) $v;
    }

    private static function inum($v): ?int
    {
        $n = self::num($v);

        return $n === null ? null : (int) $n;
    }

    public static function save(Request $r): int
    {
        $code = trim((string) $r->input('code'));
        $name = trim((string) $r->input('name'));
        if ($code === '' && $name === '') {
            throw new \InvalidArgumentException(__('请填写仓库编号或名称。'));
        }
        $us = self::num($r->input('usable'), 100);
        $us = $us > 1 ? $us / 100 : $us;
        $vol = self::num($r->input('volume'));
        if (! $vol && self::num($r->input('len')) && self::num($r->input('wid')) && self::num($r->input('hgt'))) {
            $vol = self::num($r->input('len')) * self::num($r->input('wid')) * self::num($r->input('hgt')) * 0.0283168;   // feet in, cubic metres stored
        }
        $pp = self::num($r->input('promo_pct'));
        $pp = $pp && $pp > 1 ? $pp / 100 : $pp;
        $vals = [$code ?: $name, $name ?: $code, trim((string) $r->input('address')), self::num($r->input('rent')),
            in_array($r->input('currency'), Fx::CURRENCIES, true) ? $r->input('currency') : 'CAD', $vol, $us, trim((string) $r->input('notes')),
            $r->input('start_date') ?: null, $pp, self::inum($r->input('promo_months')), self::num($r->input('admin_fee'))];
        if ($wid = self::inum($r->input('id'))) {
            self::db()->update('UPDATE warehouses SET code=?,name=?,address=?,rent=?,currency=?,volume=?,usable=?,notes=?,start_date=?,promo_pct=?,promo_months=?,admin_fee=? WHERE id=?', [...$vals, $wid]);
        } else {
            self::db()->insert('INSERT INTO warehouses(code,name,address,rent,currency,volume,usable,notes,start_date,promo_pct,promo_months,admin_fee,created_at) VALUES(?,?,?,?,?,?,?,?,?,?,?,?,?)',
                [...$vals, date('Y-m-d\TH:i:s')]);
            $wid = (int) self::db()->getPdo()->lastInsertId();
        }
        self::extra($wid, $r);

        return $wid;
    }

    /** dimensions (feet), website, sizes, map position and photo */
    private static function extra(int $wid, Request $r): void
    {
        [$l, $w_, $h] = [self::num($r->input('len')), self::num($r->input('wid')), self::num($r->input('hgt'))];
        if ($l && $w_ && $h) {
            self::db()->update('UPDATE warehouses SET dim_l=?,dim_w=?,dim_h=? WHERE id=?', [$l, $w_, $h, $wid]);
        }
        foreach (['site_url', 'phone', 'hours'] as $col) {
            if ($r->has($col)) {
                self::db()->update("UPDATE warehouses SET $col=? WHERE id=?", [mb_substr(trim((string) $r->input($col)), 0, 300) ?: null, $wid]);
            }
        }
        if ($r->has('sizes')) {
            self::db()->update('UPDATE warehouses SET sizes=? WHERE id=?', [$r->input('sizes') ?: null, $wid]);
        }
        $w = self::db()->selectOne('SELECT * FROM warehouses WHERE id=?', [$wid]);
        if ($w->address && (! $w->lat || $r->input('regeo') === '1')) {
            if ($pos = self::geocode($w->address)) {
                self::db()->update('UPDATE warehouses SET lat=?,lng=? WHERE id=?', [$pos[0], $pos[1], $wid]);
            }
        }
        if (! $w->address) {
            self::db()->update('UPDATE warehouses SET lat=NULL,lng=NULL WHERE id=?', [$wid]);
        }
        $dir = config('portal.uploads_dir');
        $fl = $r->file('photo');
        if ($fl && $fl->isValid() && str_starts_with((string) $fl->getMimeType(), 'image/')) {
            $ext = strtolower(substr(preg_replace('/[^a-z0-9.]/i', '', '.'.$fl->getClientOriginalExtension()), 0, 6));
            $fn = sprintf('wh%d_%s%s', $wid, Str::lower(Str::random(8)), $ext);
            $fl->move($dir, $fn);
            if ($w->photo) {
                @unlink($dir.'/'.$w->photo);
            }
            self::db()->update('UPDATE warehouses SET photo=? WHERE id=?', [$fn, $wid]);
        } elseif ($r->input('del_photo') && $w->photo) {
            @unlink($dir.'/'.$w->photo);
            self::db()->update('UPDATE warehouses SET photo=NULL WHERE id=?', [$wid]);
        }
    }

    /** free OpenStreetMap lookup (no key) -> [lat, lng] or null */
    public static function geocode(string $addr): ?array
    {
        try {
            $d = Http::withHeaders(['User-Agent' => 'consultant-portal/1.0'])->timeout(6)
                ->get('https://nominatim.openstreetmap.org/search', ['q' => $addr, 'format' => 'json', 'limit' => 1])->json();

            return $d ? [(float) $d[0]['lat'], (float) $d[0]['lon']] : null;
        } catch (\Throwable) {
            return null;
        }
    }

    public static function delete(int $wid): void
    {
        $w = self::db()->selectOne('SELECT code, name FROM warehouses WHERE id=?', [$wid]);
        if ($w) {
            AuditLog::extra(['_deleted' => $w->name ?: $w->code]);
        }
        self::db()->update('UPDATE products SET warehouse_id=NULL WHERE warehouse_id=?', [$wid]);
        self::db()->update('UPDATE orders SET warehouse_id=NULL WHERE warehouse_id=?', [$wid]);
        self::db()->delete('DELETE FROM warehouses WHERE id=?', [$wid]);
    }

    // ------------------------------------------------------------------ storage company page -> unit sizes
    /** read a storage company's web page and list the unit sizes (feet) it shows, with a nearby price */
    public static function sizesFromPage(string $url): array
    {
        $u = parse_url($url);
        if (! in_array($u['scheme'] ?? '', ['http', 'https'], true) || empty($u['host'])) {
            throw new \InvalidArgumentException(__('请填写以 http 或 https 开头的网址。'));
        }
        $ips = gethostbynamel($u['host']) ?: [];
        if (! $ips) {
            throw new \InvalidArgumentException(__('这个网址不能访问。'));
        }
        foreach ($ips as $ip) {        // never let the server be pointed at itself or the private network
            if (! filter_var($ip, FILTER_VALIDATE_IP, FILTER_FLAG_NO_PRIV_RANGE | FILTER_FLAG_NO_RES_RANGE)) {
                throw new \InvalidArgumentException(__('这个网址不能访问。'));
            }
        }
        $html = Http::withHeaders(['User-Agent' => 'Mozilla/5.0 (compatible; consultant-portal)', 'Accept-Language' => 'en'])
            ->withOptions(['allow_redirects' => false])->timeout(10)->get($url)->body();
        $html = substr($html, 0, 1500000);
        $txt = preg_replace('/\s+/', ' ', preg_replace('/<[^>]+>/', ' ', preg_replace('#<(script|style)\b.*?</\1>#is', ' ', $html)));
        preg_match_all("/(\d{1,2}(?:\.\d)?)\s*(?:'|ft\.?|feet|′|’)?\s*(?:x|×|X|by)\s*(\d{1,2}(?:\.\d)?)\s*(?:'|ft\.?|feet|′|’)?/u", $txt, $m, PREG_SET_ORDER | PREG_OFFSET_CAPTURE);
        $seen = [];
        $out = [];
        foreach ($m as $g) {
            [$a, $b] = [(float) $g[1][0], (float) $g[2][0]];
            if (! ($a >= 2 && $a <= 40 && $b >= 2 && $b <= 60)) {
                continue;
            }
            $key = max($a, $b).'x'.min($a, $b);
            if (isset($seen[$key])) {
                continue;
            }
            $seen[$key] = 1;
            $end = $g[0][1] + strlen($g[0][0]);
            $price = preg_match('/\$\s?(\d{2,4}(?:\.\d\d)?)/', substr($txt, $end, 120), $pm) ? (float) $pm[1] : null;
            $out[] = ['l' => max($a, $b), 'w' => min($a, $b), 'price' => $price];
        }
        usort($out, fn ($x, $y) => $x['l'] * $x['w'] <=> $y['l'] * $y['w']);

        return array_slice($out, 0, 40);
    }

    // ------------------------------------------------------------------ transfers
    public static function saveTransfer(Request $r, int $uid): string
    {
        $LN = Stock::locNames();
        [$a, $b] = [$r->input('from_loc'), $r->input('to_loc')];
        if (! isset($LN[$a]) || ! isset($LN[$b]) || $a === $b) {
            throw new \InvalidArgumentException(__('请选择不同的调出仓库和调入仓库。'));
        }
        $lines = [];
        foreach ((array) $r->input('pid', []) as $i => $pid) {
            [$pid, $q] = [self::inum($pid), self::inum(((array) $r->input('qty', []))[$i] ?? null)];
            if ($pid && $q && $q > 0) {
                $lines[] = [$pid, $q];
            }
        }
        if (! $lines) {
            throw new \InvalidArgumentException(__('请至少填一个 SKU 和数量。'));
        }
        $inv = Stock::invMap();
        foreach ($lines as [$pid, $q]) {
            $h = $inv[$pid][$a] ?? 0;
            if ($h < $q) {
                $p = self::db()->selectOne('SELECT sku FROM products WHERE id=?', [$pid]);
                throw new \InvalidArgumentException(strtr(__('{sku} 在 {loc} 只有 {h} 件，不够 {n} 件。'), ['{sku}' => $p->sku ?? $pid, '{loc}' => $LN[$a], '{h}' => $h, '{n}' => $q]));
            }
        }
        $d = $r->input('date') ?: date('Y-m-d');
        $notes = mb_substr(trim((string) $r->input('notes')), 0, 500);
        return self::db()->transaction(function () use ($d, $a, $b, $notes, $uid, $lines, $r, $LN) {
            self::db()->insert('INSERT INTO wh_transfers(date,from_loc,to_loc,notes,created_by,created_at) VALUES(?,?,?,?,?,?)', [$d, $a, $b, $notes, $uid, date('Y-m-d\TH:i:s')]);
            $tid = (int) self::db()->getPdo()->lastInsertId();
            foreach ($lines as [$pid, $q]) {
                self::db()->insert('INSERT INTO wh_transfer_lines(transfer_id,product_id,qty) VALUES(?,?,?)', [$tid, $pid, $q]);
                Stock::addMove($pid, 'transfer', $q, $a, $b, $d, null, 'TR-'.$tid, null, mb_substr($notes, 0, 200) ?: null);
            }
            $nCost = 0;
            $kinds = self::trKinds();
            $c = fn ($k) => (array) $r->input($k, []);
            foreach ($c('ckind') as $i => $k) {
                $v = self::num($c('camount')[$i] ?? null);
                if (! $v) {
                    continue;
                }
                $ven = mb_substr(trim((string) ($c('cvendor')[$i] ?? '')), 0, 120);
                $cur = $c('ccur')[$i] ?? Fx::BASE;
                self::db()->insert('INSERT INTO wh_transfer_costs(transfer_id,kind,label,vendor,amount,currency) VALUES(?,?,?,?,?,?)',
                    [$tid, isset($kinds[$k]) ? $k : 'other', mb_substr(trim((string) ($c('clabel')[$i] ?? '')), 0, 120), $ven, $v, in_array($cur, Fx::CURRENCIES, true) ? $cur : Fx::BASE]);
                $nCost++;
                self::rememberVendor($ven, $uid);
            }

            return strtr(__('已调拨 {n} 个 SKU、共 {q} 件：{a} → {b}。'), ['{n}' => count($lines), '{q}' => array_sum(array_column($lines, 1)), '{a}' => $LN[$a], '{b}' => $LN[$b]])
                .($nCost ? strtr(__('记录了 {c} 笔费用。'), ['{c}' => $nCost]) : '');
        });
    }

    public static function deleteTransfer(int $tid): void
    {
        self::db()->transaction(function () use ($tid) {
            self::db()->delete("DELETE FROM moves WHERE ref=? AND type='transfer'", ['TR-'.$tid]);
            self::db()->delete('DELETE FROM wh_transfer_lines WHERE transfer_id=?', [$tid]);
            self::db()->delete('DELETE FROM wh_transfer_costs WHERE transfer_id=?', [$tid]);
            self::db()->delete('DELETE FROM wh_transfers WHERE id=?', [$tid]);
        });
    }

    public static function transferLog(int $limit = 40): array
    {
        $LN = Stock::locNames();
        $out = [];
        foreach (self::db()->select('SELECT * FROM wh_transfers ORDER BY date DESC, id DESC LIMIT '.(int) $limit) as $t) {
            $ls = self::db()->select('SELECT l.qty, p.sku, p.name FROM wh_transfer_lines l LEFT JOIN products p ON p.id=l.product_id WHERE transfer_id=?', [$t->id]);
            $cs = self::db()->select('SELECT * FROM wh_transfer_costs WHERE transfer_id=?', [$t->id]);
            $cad = array_filter(array_map(fn ($c) => Fx::toCad((float) $c->amount, $c->currency), $cs), fn ($x) => $x !== null);
            $out[] = ['t' => $t, 'a' => $LN[$t->from_loc] ?? $t->from_loc, 'b' => $LN[$t->to_loc] ?? $t->to_loc, 'lines' => $ls, 'costs' => $cs,
                'total' => array_sum($cad), 'qty' => array_sum(array_map(fn ($l) => (int) $l->qty, $ls))];
        }

        return $out;
    }

    // ------------------------------------------------------------------ carriers / truck rental / helpers used on transfers
    public static function rememberVendor(string $name, int $uid): void
    {
        $name = mb_substr(trim($name), 0, 120);
        if ($name === '') {
            return;
        }
        $now = date('Y-m-d\TH:i:s');
        $r = self::db()->selectOne('SELECT id FROM wh_vendors WHERE name=?', [$name]);
        if ($r) {
            $vid = $r->id;
        } else {
            self::db()->insert('INSERT INTO wh_vendors(name,last_used) VALUES(?,?)', [$name, $now]);
            $vid = (int) self::db()->getPdo()->lastInsertId();
        }
        self::db()->update('UPDATE wh_vendors SET last_used=? WHERE id=?', [$now, $vid]);
        self::db()->statement('INSERT INTO wh_vendor_use(user_id,vendor_id,last_used) VALUES(?,?,?) ON DUPLICATE KEY UPDATE last_used=VALUES(last_used)', [$uid, $vid, $now]);
    }

    /** this company's saved names, the ones this person used most recently first */
    public static function vendorList(int $uid): array
    {
        if (! self::db()->selectOne('SELECT 1 x FROM wh_vendors LIMIT 1') && ! self::db()->selectOne("SELECT 1 x FROM settings WHERE k='wh_vendors_seeded'")) {
            foreach (self::VENDOR_DEFAULTS as $n) {
                self::db()->statement('INSERT IGNORE INTO wh_vendors(name) VALUES(?)', [$n]);
            }
            self::db()->statement("REPLACE INTO settings(k,v) VALUES('wh_vendors_seeded','1')");
        }

        return array_map(fn ($r) => ['id' => $r->id, 'name' => $r->name], self::db()->select(
            'SELECT v.id, v.name FROM wh_vendors v LEFT JOIN wh_vendor_use u ON u.vendor_id=v.id AND u.user_id=? '
            .'ORDER BY (u.last_used IS NULL), u.last_used DESC, (v.last_used IS NULL), v.last_used DESC, v.name', [$uid]));
    }
}
