<?php

namespace App\Domain;

/**
 * Reference timeline (参考线): when each step of a shipment should finish. A line-for-line port of eta.py.
 * Not a live feed: baselines are typical China -> Canada (Montreal) ranges, adjusted by seasons, years, events and this
 * company's own finished batches. Every rule that moves a date is reported back as a reason.
 *
 * Dates are whole days counted from 1970-01-01 (ints) inside this class; d() and iso() convert from and to 'Y-m-d'.
 * Python's round() rounds halves to even, so pyRound() does the same to give identical dates.
 */
class Eta
{
    public const LANES = [
        'express' => ['name' => '快线（海运快船 + 铁路/卡车，目的地蒙特利尔）', 'overlap' => 2, 'west' => true, 'east' => false, 'rail' => true, 'steps' => [
            'order' => [2, 4], 'production' => [28, 38], 'loading' => [5, 10], 'ocean' => [18, 23], 'customs' => [3, 6], 'inland' => [10, 14], 'warehouse' => [1, 3]]],
        'standard' => ['name' => '标准（太平洋西岸 + 铁路/卡车）', 'overlap' => 0, 'west' => true, 'east' => false, 'rail' => true, 'steps' => [
            'order' => [2, 4], 'production' => [28, 38], 'loading' => [5, 10], 'ocean' => [24, 32], 'customs' => [3, 7], 'inland' => [8, 14], 'warehouse' => [1, 3]]],
        'fcl-west-rail' => ['name' => '整柜走西岸，铁路直达蒙特利尔', 'overlap' => 0, 'west' => true, 'east' => false, 'rail' => true, 'steps' => [
            'order' => [2, 4], 'production' => [28, 38], 'loading' => [5, 10], 'ocean' => [17, 24], 'customs' => [3, 7], 'inland' => [9, 15], 'warehouse' => [1, 3]]],
        'fcl-east-panama' => ['name' => '整柜经巴拿马/苏伊士到东岸（蒙特利尔港）', 'overlap' => 0, 'west' => false, 'east' => true, 'rail' => false, 'steps' => [
            'order' => [2, 4], 'production' => [28, 38], 'loading' => [5, 10], 'ocean' => [33, 45], 'customs' => [3, 7], 'inland' => [2, 5], 'warehouse' => [1, 3]]],
    ];

    public const DEFAULT_LANE = 'standard';

    public const CNY = ['2023-01-22', '2024-02-10', '2025-01-29', '2026-02-17', '2027-02-06', '2028-01-26', '2029-02-13',
        '2030-02-03', '2031-01-23', '2032-02-11', '2033-01-31', '2034-02-19'];

    private const DRAGON = [2023 => '06-22', 2024 => '06-10', 2025 => '05-31', 2026 => '06-19', 2027 => '06-09', 2028 => '05-28', 2029 => '06-16', 2030 => '06-05', 2031 => '06-24', 2032 => '06-12'];

    private const MIDAUT = [2023 => '09-29', 2024 => '09-17', 2025 => '10-06', 2026 => '09-25', 2027 => '09-15', 2028 => '10-03', 2029 => '09-22', 2030 => '09-12', 2031 => '10-01', 2032 => '09-19'];

    private const GOODFRI = [2023 => '04-07', 2024 => '03-29', 2025 => '04-18', 2026 => '04-03', 2027 => '03-26', 2028 => '04-14', 2029 => '03-30', 2030 => '04-19', 2031 => '04-11', 2032 => '03-26'];

    public const DEST_STEPS = ['customs', 'inland', 'warehouse'];

    private const YEAR_OCEAN = [2020 => 1.15, 2021 => 1.35, 2022 => 1.25, 2023 => 1.05, 2024 => 1.10, 2025 => 1.06];

    public const HIST_EVENTS = [
        ['name' => '2023 BC 港口罢工', 'start' => '2023-07-01', 'end' => '2023-07-14', 'steps' => ['ocean', 'customs', 'inland'], 'add' => 6, 'note' => '温哥华/鲁珀特王子港罢工'],
        ['name' => '2024 CN/CPKC 铁路停工', 'start' => '2024-08-22', 'end' => '2024-08-26', 'steps' => ['inland'], 'add' => 6, 'note' => '两大铁路公司停工'],
        ['name' => '2024 BC/蒙特利尔港口停工', 'start' => '2024-11-04', 'end' => '2024-11-20', 'steps' => ['ocean', 'customs', 'inland'], 'add' => 5, 'note' => '港口停工令'],
    ];

    // ---- day arithmetic ----
    public static function d($s): ?int
    {
        if ($s === null || $s === '') {
            return null;
        }
        if (is_int($s)) {
            return $s;
        }

        return intdiv(gmmktime(0, 0, 0, (int) substr($s, 5, 2), (int) substr($s, 8, 2), (int) substr($s, 0, 4)), 86400);
    }

    public static function iso(?int $n): ?string
    {
        return $n === null ? null : gmdate('Y-m-d', $n * 86400);
    }

    public static function mk(int $y, int $m, int $d): int
    {
        return intdiv(gmmktime(0, 0, 0, $m, $d, $y), 86400);
    }

    public static function year(int $n): int
    {
        return (int) gmdate('Y', $n * 86400);
    }

    public static function month(int $n): int
    {
        return (int) gmdate('n', $n * 86400);
    }

    public static function dom(int $n): int
    {
        return (int) gmdate('j', $n * 86400);
    }

    /** Monday = 0, like Python's date.weekday() */
    public static function weekday(int $n): int
    {
        return ($n + 3) % 7;
    }

    public static function today(): int
    {
        return self::d(date('Y-m-d'));
    }

    public static function pyRound(float $x, int $p = 0): float
    {
        return (float) sprintf('%.'.$p.'f', $x);      // rounds the exact binary value, halves to even: same as Python's round()
    }

    private static function nthWd(int $y, int $m, int $wd, int $n): int
    {
        if ($n > 0) {
            $d = self::mk($y, $m, 1);
            $d += (($wd - self::weekday($d)) % 7 + 7) % 7;

            return $d + 7 * ($n - 1);
        }
        $d = self::mk($y + ($m == 12 ? 1 : 0), $m % 12 + 1, 1) - 1;

        return $d - ((self::weekday($d) - $wd) % 7 + 7) % 7;
    }

    /** -> [[start, end, name]] public holidays of one year. region: CN, CA, QC, US */
    public static function holidays(string $region, int $y): array
    {
        $H = [];
        if ($region === 'CN') {
            $H[] = [self::mk($y, 1, 1), self::mk($y, 1, 1), '元旦'];
            foreach (self::CNY as $c) {
                $c = self::d($c);
                if (self::year($c) == $y) {
                    $H[] = [$c - 1, $c + 7, '春节法定假'];
                }
            }
            $H[] = [self::mk($y, 4, 4), self::mk($y, 4, 6), '清明节'];
            $H[] = [self::mk($y, 5, 1), self::mk($y, 5, 5), '劳动节'];
            if (isset(self::DRAGON[$y])) {
                $d = self::d($y.'-'.self::DRAGON[$y]);
                $H[] = [$d, $d + 2, '端午节'];
            }
            if (isset(self::MIDAUT[$y])) {
                $d = self::d($y.'-'.self::MIDAUT[$y]);
                $H[] = [$d, $d + 2, '中秋节'];
            }
            $H[] = [self::mk($y, 10, 1), self::mk($y, 10, 7), '国庆节'];

            return $H;
        }
        $one = function ($d, $n) use (&$H) { $H[] = [$d, $d, $n]; };
        $one(self::mk($y, 1, 1), $region === 'US' ? 'New Year' : '元旦 New Year');
        if (in_array($region, ['CA', 'QC'], true)) {
            if (isset(self::GOODFRI[$y])) {
                $one(self::d($y.'-'.self::GOODFRI[$y]), '耶稣受难日 Good Friday');
            }
            $vd = self::mk($y, 5, 24);
            $vd -= self::weekday($vd);
            $one($vd, '维多利亚日 / 爱国者日');
            if ($region === 'QC') {
                $one(self::mk($y, 6, 24), '魁北克国庆 Fête nationale');
            }
            $one(self::mk($y, 7, 1), '加拿大国庆 Canada Day');
            if ($region === 'CA') {
                $one(self::nthWd($y, 2, 0, 3), 'Family Day');
                $one(self::nthWd($y, 8, 0, 1), 'Civic Holiday');
            }
            $one(self::nthWd($y, 9, 0, 1), '劳动节 Labour Day');
            $one(self::nthWd($y, 10, 0, 2), '感恩节 Thanksgiving');
            $one(self::mk($y, 11, 11), '国殇日 Remembrance Day');
            $one(self::mk($y, 12, 25), '圣诞 Christmas');
            $one(self::mk($y, 12, 26), 'Boxing Day');
        }
        if ($region === 'US') {
            $one(self::nthWd($y, 1, 0, 3), 'MLK Day');
            $one(self::nthWd($y, 2, 0, 3), "Presidents' Day");
            $one(self::nthWd($y, 5, 0, -1), 'Memorial Day');
            $one(self::mk($y, 6, 19), 'Juneteenth');
            $one(self::mk($y, 7, 4), 'Independence Day');
            $one(self::nthWd($y, 9, 0, 1), 'Labor Day');
            $one(self::nthWd($y, 10, 0, 2), 'Columbus Day');
            $one(self::mk($y, 11, 11), 'Veterans Day');
            $tg = self::nthWd($y, 11, 3, 4);
            $H[] = [$tg, $tg + 1, 'Thanksgiving'];
            $one(self::mk($y, 12, 25), 'Christmas');
        }

        return $H;
    }

    public static function holidaysBetween(string $region, int $a, int $b): array
    {
        $out = [];
        for ($y = self::year($a); $y <= self::year($b); $y++) {
            foreach (self::holidays($region, $y) as [$s, $e, $n]) {
                if ($e >= $a && $s <= $b) {
                    $out[] = [max($s, $a), min($e, $b), $n];
                }
            }
        }

        return $out;
    }

    private static function weekdaysIn(int $s, int $e): int
    {
        $k = 0;
        for ($i = $s; $i <= $e; $i++) {
            if (self::weekday($i) < 5) {
                $k++;
            }
        }

        return $k;
    }

    private static function workdaysLost(string $region, int $a, int $b): array
    {
        $lost = 0;
        $names = [];
        foreach (self::holidaysBetween($region, $a, $b > $a ? $b - 1 : $b) as [$s, $e, $n]) {
            $k = self::weekdaysIn($s, $e);
            if ($k) {
                $lost += $k;
                $names[] = $n;
            }
        }

        return [$lost, $names];
    }

    private static function overlap(int $a, int $b, int $w0, int $w1): float
    {
        if ($b <= $a) {
            return ($w0 <= $a && $a <= $w1) ? 1.0 : 0.0;
        }
        $lo = max($a, $w0);
        $hi = min($b, $w1);

        return max($hi - $lo, 0) / ($b - $a);
    }

    private static function yearly(int $a, int $b, int $m0, int $d0, int $m1, int $d1): float
    {
        $best = 0.0;
        for ($y = self::year($a) - 1; $y <= self::year($b) + 1; $y++) {
            $w0 = self::mk($y, $m0, $d0);
            $w1 = self::mk($y + ([$m1, $d1] < [$m0, $d0] ? 1 : 0), $m1, $d1);
            $best = max($best, self::overlap($a, $b, $w0, $w1));
        }

        return $best;
    }

    private static function cnyOverlap(int $a, int $b, int $before, int $after): float
    {
        $best = 0.0;
        foreach (self::CNY as $c) {
            $c = self::d($c);
            $best = max($best, self::overlap($a, $b, $c - $before, $c + $after));
        }

        return $best;
    }

    /** -> [[step, label, fraction, mult, add]] for the interval a..b */
    public static function rules(string $lane, int $a, int $b): array
    {
        $L = self::LANES[$lane];
        $out = [];
        $add = function (array $steps, string $label, float $frac, float $mult = 1.0, float $plus = 0.0) use (&$out) {
            if ($frac > 0.01) {
                foreach ($steps as $s) {
                    $out[] = [$s, $label, $frac, $mult, $plus];
                }
            }
        };
        $Y = fn ($m0, $d0, $m1, $d1) => self::yearly($a, $b, $m0, $d0, $m1, $d1);
        $add(['production', 'loading'], '春节停工（工厂放假约3周）', self::cnyOverlap($a, $b, 7, 21), 1.55, 4);
        $add(['production', 'loading', 'ocean'], '春节前赶货高峰', self::cnyOverlap($a, $b, 35, 0), 1.12, 1);
        $add(['production', 'loading'], '十一黄金周工厂放假', $Y(10, 1, 10, 7), 1.0, 4);
        $add(['production'], '端午/中秋放假', max($Y(6, 8, 6, 12), $Y(9, 15, 9, 19)), 1.0, 2);
        $add(['loading', 'ocean'], '华南/华东台风季（7–10月中）', $Y(7, 1, 10, 15), 1.08, 1.5);
        $add(['loading', 'ocean', 'customs'], '旺季港口拥堵（8月中–10月）', $Y(8, 15, 10, 31), 1.10, 1.5);
        $add(['loading', 'ocean', 'customs'], '圣诞/年终出货高峰（11–12月）', $Y(11, 1, 12, 20), 1.07, 1);
        if ($L['west']) {
            $add(['ocean'], '北太平洋冬季风暴（11月中–2月中）', $Y(11, 15, 2, 15), 1.07, 1.2);
            $add(['inland'], '西部山火影响铁路/公路（7–9月）', $Y(7, 1, 9, 30), 1.10, 1.5);
            $add(['inland'], '落基山/大草原暴雪与极寒（12月–3月中）', $Y(12, 1, 3, 15), 1.15, 1.5);
            $add(['inland'], '极寒期铁路限速/限长（1月中–2月中）', $Y(1, 15, 2, 15), 1.10, 1);
        }
        if ($L['east']) {
            $add(['ocean'], '大西洋飓风季（6–11月，8–10月最强）', max($Y(6, 1, 11, 30) * 0.5, $Y(8, 15, 10, 15)), 1.10, 1.5);
            $add(['ocean', 'inland'], '圣劳伦斯河冬季结冰/破冰航行（12月–4月）', $Y(12, 15, 4, 15), 1.12, 1.5);
            $add(['ocean'], '巴拿马运河水位限行（4–6月旱季末）', $Y(4, 1, 6, 15), 1.05, 1);
        }
        $add(['inland', 'customs'], '东部/魁北克山火影响铁路与高速（5月中–9月中）', $Y(5, 15, 9, 15), ! $L['east'] ? 1.06 : 1.03, 1);
        $add(['customs', 'inland', 'warehouse'], '年终假期（12/24–1/2）关闭和减班', $Y(12, 24, 1, 2), 1.0, 3);
        $add(['customs'], 'CBSA 抽查/查验高发（旺季）', $Y(9, 1, 11, 30), 1.10, 0.5);
        if (($L['dest'] ?? 'QC') === 'QC') {
            $add(['inland'], '魁北克建筑假期（7月下旬–8月初）', $Y(7, 20, 8, 4), 1.0, 1);
        }
        $yrs = [];
        foreach ([$a, $b] as $dd) {
            $yrs[self::year($dd)] = self::YEAR_OCEAN[self::year($dd)] ?? 1.05;
        }
        $f = array_sum($yrs) / count($yrs);
        if ($f > 1.0) {
            $out[] = ['ocean', '当年全球船期准点率偏低', 1.0, $f, 0.0];
        }

        return $out;
    }

    private static function stepEvents(array $events, string $step, int $a, int $b): array
    {
        $out = [];
        foreach ($events as $e) {
            if (! in_array($step, $e['steps'] ?? [], true)) {
                continue;
            }
            $s = self::d($e['start'] ?? null);
            $en = self::d($e['end'] ?? null);
            if ($s === null || $en === null) {
                continue;
            }
            $fr = self::overlap($a, $b, $s, $en);
            if ($fr > 0 || ($s <= $b && $en >= $a)) {
                $out[] = [$e['name'] ?? '事件', max($fr, 0.34), (float) ($e['mult'] ?? 1) ?: 1.0, (float) ($e['add'] ?? 0)];
            }
        }

        return $out;
    }

    private static function calendarDays(string $lane, string $step, int $a, int $b): array
    {
        $L = self::LANES[$lane];
        $extra = 0.0;
        $why = [];
        if (in_array($step, ['production', 'loading'], true)) {
            $lost = 0;
            $names = [];
            foreach (self::holidaysBetween('CN', $a, $b > $a ? $b - 1 : $b) as [$s, $e, $n]) {
                if (in_array($n, ['春节法定假', '国庆节'], true)) {
                    continue;
                }
                $k = self::weekdaysIn($s, $e);
                if ($k) {
                    $lost += $k;
                    $names[] = $n;
                }
            }
            if ($lost > 0) {
                $extra += $lost;
                $why[] = ['国内法定假期：'.implode('、', array_values(array_unique($names))), (float) $lost];
            }
        }
        if (in_array($step, self::DEST_STEPS, true)) {
            $dest = $L['dest'] ?? 'QC';
            [$lost, $names] = self::workdaysLost($dest, $a, $b);
            if ($step === 'customs' && $lost) {
                $lost = max($lost, 1);
            }
            if ($lost > 0) {
                $extra += $lost;
                $why[] = ['目的地公众假期（'.(['QC' => '魁北克', 'CA' => '加拿大', 'US' => '美国'][$dest] ?? $dest).'）：'.implode('、', array_values(array_unique($names))), (float) $lost];
            }
            if (in_array($step, ['customs', 'warehouse'], true)) {
                $n = $b - $a;
                $we = 0;
                for ($i = 0; $i < $n; $i++) {
                    if (self::weekday($a + $i) >= 5) {
                        $we++;
                    }
                }
                $exp = $n * 2 / 7.0;
                if ($we - $exp >= 0.8) {
                    $extra += self::pyRound($we - $exp);
                    $why[] = ['周末不清关 / 不收货（'.$we.' 个周末日）', (float) self::pyRound($we - $exp)];
                }
            }
        }

        return [$extra, $why];
    }

    /** -> [days, reasons] for a step starting at a; base = [p50, p80]; sd = 0 for P50, 1 for P80 */
    public static function duration(string $lane, string $step, int $a, array $base, array $events, float $learn = 1.0, int $sd = 0): array
    {
        $b0 = ($sd ? $base[1] : $base[0]) * $learn;
        $d = $b0;
        $reasons = [];
        for ($it = 0; $it < 3; $it++) {
            $b = $a + max((int) self::pyRound($d), 1);
            $multAdd = 0.0;
            $mult = 0.0;
            $reasons = [];
            [$cx, $cw] = self::calendarDays($lane, $step, $a, $b);
            $multAdd += $cx;
            foreach ($cw as $w) {
                $reasons[] = $w;
            }
            foreach (self::rules($lane, $a, $b) as [$s, $label, $fr, $m, $plus]) {
                if ($s !== $step) {
                    continue;
                }
                $k = $sd ? 1.25 : 1.0;
                $dm = ($m - 1) * $fr * $k;
                $da = $plus * $fr * $k;
                $mult += $dm;
                $multAdd += $da;
                if ($dm || $da) {
                    $reasons[] = [$label, self::pyRound($b0 * $dm + $da, 1)];
                }
            }
            foreach (self::stepEvents($events, $step, $a, $b) as [$label, $fr, $m, $plus]) {
                $dm = ($m - 1) * $fr;
                $da = $plus * $fr;
                $mult += $dm;
                $multAdd += $da;
                $reasons[] = [$label, self::pyRound($b0 * $dm + $da, 1)];
            }
            $d = $b0 * (1 + $mult) + $multAdd;
        }

        return [max($d, 1.0), array_values(array_filter($reasons, fn ($r) => abs($r[1]) >= 0.3))];
    }

    /** actual days / what the seasonal model alone predicted for the same dates */
    public static function residual(?string $lane, string $step, int $a, int $b, array $events = []): ?float
    {
        $lane = isset(self::LANES[$lane]) ? $lane : self::DEFAULT_LANE;
        if (! isset(self::LANES[$lane]['steps'][$step])) {
            return null;
        }
        $act = $b - $a;
        if ($act <= 0) {
            return null;
        }
        [$pred] = self::duration($lane, $step, $a, self::LANES[$lane]['steps'][$step], array_merge(self::HIST_EVENTS, $events), 1.0, 0);

        return min(max($act / $pred, 0.3), 3.0);
    }

    /**
     * rows: the batch's steps in order, each ['key', 'done', 's' => step row or null]; order: the batch row.
     * hist / prior: step => list of residual ratios (this company) / [ratio, count] (all companies).
     * Returns ['lane', 'lane_name', 'steps' => key => info|null, 'eta50', 'eta80', 'learn'] with dates as day numbers.
     */
    public static function estimate(array $rows, object|array $order, ?int $today = null, array $events = [], array $hist = [], array $prior = []): array
    {
        $order = (array) $order;
        $today ??= self::today();
        $events = array_merge(self::HIST_EVENTS, $events);
        $lane = isset(self::LANES[$order['lane'] ?? '']) ? $order['lane'] : self::DEFAULT_LANE;
        $L = self::LANES[$lane];
        $baseAll = $L['steps'];
        $learn = [];
        foreach ($baseAll as $st => $_) {
            [$g, $ng] = $prior[$st] ?? [1.0, 0];
            $pg = ($g * $ng + 5.0) / ($ng + 5.0);
            $own = array_values(array_filter($hist[$st] ?? []));
            if ($own || $ng) {
                $learn[$st] = min(max((array_sum($own) + $pg * 3.0) / (count($own) + 3.0), 0.6), 1.8);
            }
        }
        $out = [];
        $od = $order['order_date'] ?? null;
        $keys = array_map(fn ($r) => $r['key'], $rows);
        $known = function ($r) {
            $s = $r['s'] ? (array) $r['s'] : null;
            $g = fn ($f) => ($s && ! empty($s[$f])) ? self::d($s[$f]) : null;
            $a = $g('start_date');
            $b = $g('end_date');

            return [$a ?? $g('plan_start'), $b ?? $g('plan_end'), (bool) ($a || $b)];
        };
        $ia = null;
        foreach ($rows as $n => $r) {
            if (isset($baseAll[$r['key']])) {
                [$ks, $ke] = $known($r);
                if ($ks !== null || $ke !== null) {
                    $ia = $n;
                    break;
                }
            }
        }
        $prev50 = $prev80 = null;
        $prevKey = null;
        if ($ia === null) {
            $prev50 = $prev80 = $od ? self::d($od) : null;
            $ia = 0;
        }
        for ($n = $ia; $n < count($rows); $n++) {
            $r = $rows[$n];
            $k = $r['key'];
            $s = $r['s'] ? (array) $r['s'] : null;
            $info = ['key' => $k, 'actual' => false, 'reasons' => [], 'note' => ''];
            [$ks, $ke] = $known($r);
            if (! isset($baseAll[$k])) {
                if ($r['done'] && $ke !== null) {
                    $prev50 = $prev80 = $ke;
                }
                $out[$k] = null;

                continue;
            }
            $base = $baseAll[$k];
            if ($r['done']) {
                $info = array_merge($info, ['actual' => true, 's50' => $ks, 'e50' => $ke, 'e80' => $ke]);
                if ($ke !== null) {
                    $prev50 = $prev80 = $ke;
                }
                $out[$k] = $info;
                $prevKey = $k;

                continue;
            }
            $fixedStart = ($n == $ia && $ks !== null) ? $ks : (($s && ! empty($s['start_date'])) ? self::d($s['start_date']) : null);
            if ($fixedStart !== null) {
                $st50 = $st80 = $fixedStart;
            } elseif ($prev50 === null && ! ($n == $ia && $ke !== null)) {
                $st50 = $st80 = $today;
            } elseif ($n == $ia && $ke !== null && $ks === null) {
                [$d_] = self::duration($lane, $k, $ke - (int) $base[0], $base, $events, $learn[$k] ?? 1.0, 0);
                $st50 = $st80 = $ke - (int) self::pyRound($d_);
                $info['note'] = '由你填的结束日期倒推';
            } else {
                $ov = ($k === 'customs' && $prevKey === 'ocean') ? $L['overlap'] : 0;
                $st50 = max($prev50 - $ov, $today);
                $st80 = max($prev80 - $ov, $today);
            }
            [$d50, $rs] = self::duration($lane, $k, $st50, $base, $events, $learn[$k] ?? 1.0, 0);
            [$d80] = self::duration($lane, $k, $st80, $base, $events, $learn[$k] ?? 1.0, 1);
            $e50 = $st50 + (int) self::pyRound($d50);
            $e80 = $st80 + (int) self::pyRound(max($d80, $d50 + 1));
            if ($n == $ia && $ke !== null) {
                $e50 = $e80 = $ke;
            } elseif ($s && ! empty($s['start_date']) && $e50 <= $today) {
                $e50 = $today + 1;
                $e80 = max($e80, $today + 3);
                $info['note'] = '已超过参考时长';
            }
            $info = array_merge($info, ['s50' => $st50, 's80' => $st80, 'e50' => $e50, 'e80' => $e80, 'reasons' => $rs, 'learn' => $learn[$k] ?? null,
                'd50' => (int) self::pyRound($d50), 'd80' => (int) self::pyRound($d80)]);
            $out[$k] = $info;
            [$prev50, $prev80, $prevKey] = [$e50, $e80, $k];
        }
        for ($n = $ia - 1; $n >= 0; $n--) {
            $r = $rows[$n];
            $k = $r['key'];
            if (! isset($baseAll[$k])) {
                $out[$k] = null;

                continue;
            }
            $nk = null;
            for ($m = $n + 1; $m < count($rows); $m++) {
                $o = $out[$rows[$m]['key']] ?? null;
                if ($o && ($o['s50'] ?? null) !== null) {
                    $nk = $rows[$m]['key'];
                    break;
                }
            }
            $end = $nk ? $out[$nk]['s50'] : null;
            [$ks, $ke, $kact] = $known($r);
            if ($r['done'] || $kact) {
                $out[$k] = $r['done'] ? ['key' => $k, 'actual' => true, 's50' => $ks, 'e50' => $ke, 'e80' => $ke, 'reasons' => [], 'note' => ''] : null;

                continue;
            }
            if ($end === null) {
                $out[$k] = null;

                continue;
            }
            $base = $baseAll[$k];
            [$d_] = self::duration($lane, $k, $end - (int) $base[0], $base, $events, $learn[$k] ?? 1.0, 0);
            [$d_, $rs] = self::duration($lane, $k, $end - (int) self::pyRound($d_), $base, $events, $learn[$k] ?? 1.0, 0);
            $dd = (int) self::pyRound($d_);
            $out[$k] = ['key' => $k, 'actual' => false, 's50' => $end - $dd, 's80' => $end - $dd, 'e50' => $end, 'e80' => $end,
                'reasons' => $rs, 'note' => '按后面的日期倒推', 'd50' => $dd, 'd80' => $dd];
        }
        $eta50 = $eta80 = null;
        $chain = [];
        foreach ($keys as $k) {
            if (! empty($out[$k]) && $k !== 'warehouse' && ($out[$k]['e50'] ?? null) !== null) {
                $chain[] = $out[$k];
            }
        }
        if ($chain) {
            $last = end($chain);
            $eta50 = $last['e50'] ?? null;
            $eta80 = $last['e80'] ?? null;
        }
        $wh = $out['warehouse'] ?? null;
        if ($wh && ! empty($wh['actual']) && ($wh['s50'] ?? null) !== null) {
            $eta50 = $eta80 = $wh['s50'];
        }

        return ['lane' => $lane, 'lane_name' => $L['name'], 'steps' => $out, 'eta50' => $eta50, 'eta80' => $eta80, 'learn' => $learn];
    }
}
