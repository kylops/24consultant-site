<?php

namespace App\Domain;

use App\Support\Portal;
use Illuminate\Support\Facades\DB;

/**
 * Purchase batches (进货批次): one factory order from order to warehouse. The PHP twin of compute(), smart_timeline()
 * and batches_overview() in the Python portal.
 *
 * compute() gives, for one batch: each step with its costs converted to CAD (with the batch's own exchange-rate setting),
 * the split of all costs over the SKUs (by value or by units) -> landed cost per unit, the cost breakdown
 * (goods / freight / duty / storage), arrival dates and slip, and the timeline (plan, actual, forecast from Eta, holidays,
 * payments, stock-out risk, next action).
 * Dates inside the timeline are worked out as day numbers (Eta::d) and handed to views as 'Y-m-d' strings or % positions.
 */
class Batches
{
    public const TEMPLATES = ['snow-melt-mat' => ['name' => '融雪垫进口', 'steps' => [
        ['order', '订货', '货款、定金、尾款'], ['production', '生产', '工厂生产与验货'], ['loading', '装柜 / 发货', '货代、柜号、提单、装柜日期'],
        ['ocean', '海运', '海上天数与运费'], ['customs', '到港清关', '关税、清关费、港口费'], ['inland', '内陆转运', '港口到仓库的运输'],
        ['warehouse', '仓库', '到仓日期、仓储天数与仓储费']]]];

    public const GROUPS = ['goods' => ['order', 'production'], 'freight' => ['loading', 'ocean', 'inland'], 'duty' => ['customs'], 'storage' => ['warehouse']];

    public const STEP_FIELDS = ['plan_start', 'plan_end', 'start_date', 'end_date', 'done', 'confirmed'];

    public static function db()
    {
        return DB::connection('company');
    }

    // ---------------- templates ----------------
    public static function allTemplates(): array
    {
        $out = self::TEMPLATES;
        try {
            foreach (self::db()->select('SELECT * FROM tpls ORDER BY created_at') as $r) {
                $out[$r->key] = ['name' => $r->name, 'steps' => json_decode($r->steps, true) ?: [], 'custom' => true];
            }
        } catch (\Throwable) {
        }

        return $out;
    }

    public static function tpl(?string $key): array
    {
        return self::allTemplates()[$key] ?? self::TEMPLATES['snow-melt-mat'];
    }

    public static function stepKeys(object $o): array
    {
        return array_map(fn ($s) => $s[0], self::tpl($o->template)['steps']);
    }

    // ---------------- money ----------------
    public static function orderRate(object $o, ?string $cur): ?float
    {
        if (! $cur || $cur === Fx::BASE) {
            return 1.0;
        }
        if ($o->fx_mode === 'custom') {
            $cr = json_decode($o->custom_rates ?: '{}', true) ?: [];
            if (! empty($cr[$cur])) {
                return (float) $cr[$cur];
            }
        }

        return Fx::rate($cur)[0];
    }

    public static function toBase(object $o, $amount, ?string $cur): ?float
    {
        $r = self::orderRate($o, $cur);

        return ($r === null || $amount === null) ? null : (float) $amount * $r;
    }

    // ---------------- step state ----------------
    public static function daysBetween(?string $a, ?string $b): ?int
    {
        if (! $a || ! $b || ! preg_match('/^\d{4}-\d{2}-\d{2}$/', substr($a, 0, 10)) || ! preg_match('/^\d{4}-\d{2}-\d{2}$/', substr($b, 0, 10))) {
            return null;
        }

        return Eta::d(substr($b, 0, 10)) - Eta::d(substr($a, 0, 10));
    }

    /** planned vs actual for one step: [code, days, text]; code: ok late early overdue due plan none */
    public static function stepState(?array $s, bool $done, ?string $today = null): array
    {
        $today ??= date('Y-m-d');
        if (! $s) {
            return ['none', null, ''];
        }
        [$pe, $ps, $ae, $as] = [$s['plan_end'] ?? null, $s['plan_start'] ?? null, $s['end_date'] ?? null, $s['start_date'] ?? null];
        if ($ae && $pe) {
            $d = self::daysBetween($pe, $ae);
            if ($d > 0) {
                return ['late', $d, Portal::tr('晚了 {n} 天', ['n' => $d])];
            }
            if ($d < 0) {
                return ['early', -$d, Portal::tr('提前 {n} 天', ['n' => -$d])];
            }

            return ['ok', 0, __('按时')];
        }
        if ($done) {
            return ['ok', null, __('已完成')];
        }
        if ($pe && $today > $pe) {
            $n = self::daysBetween($pe, $today);

            return ['overdue', $n, Portal::tr('已超过预计 {n} 天', ['n' => $n])];
        }
        if ($ps && ! $as && $today > $ps) {
            return ['overdue', self::daysBetween($ps, $today), Portal::tr('预计 {d} 开始，还没开始', ['d' => $ps])];
        }
        if ($as && $ps && $as > $ps && ! $ae) {
            $n = self::daysBetween($ps, $as);

            return ['late', $n, Portal::tr('晚开始 {n} 天', ['n' => $n])];
        }
        if ($pe) {
            $left = self::daysBetween($today, $pe);

            return $left <= 7 ? ['due', $left, Portal::tr('还有 {n} 天', ['n' => $left])] : ['plan', $left, Portal::tr('预计 {d}', ['d' => $pe])];
        }

        return ['none', null, ''];
    }

    // ---------------- learning from finished batches ----------------
    /** completed steps with real dates -> residual ratios per step, for one company connection */
    public static function doneSteps($conn, ?int $excludeId = null): array
    {
        $out = [];
        try {
            $rs = $conn->select('SELECT st.`key` k, st.start_date a, st.end_date b, o.lane l FROM steps st JOIN orders o ON o.id=st.order_id '
                .'WHERE st.done=1 AND st.start_date IS NOT NULL AND st.end_date IS NOT NULL AND COALESCE(o.is_test,0)=0 AND o.id<>?', [$excludeId ?? -1]);
        } catch (\Throwable) {
            return $out;
        }
        foreach ($rs as $r) {
            try {
                $x = Eta::residual($r->l, $r->k, Eta::d(substr($r->a, 0, 10)), Eta::d(substr($r->b, 0, 10)));
            } catch (\Throwable) {
                $x = null;
            }
            if ($x) {
                $out[$r->k][] = $x;
            }
        }

        return $out;
    }

    /** pooled ratios of all companies (only aggregated numbers are stored); refreshed weekly */
    public static function etaPrior(): array
    {
        $m = DB::connection('master');
        $row = $m->selectOne("SELECT v FROM settings WHERE k='eta_prior'");
        $d = $row ? (json_decode($row->v, true) ?: []) : [];
        if (empty($d['at']) || (Eta::today() - Eta::d($d['at'])) >= 7) {
            try {
                return self::etaCalibrate();
            } catch (\Throwable $e) {
                report($e);
            }
        }

        return $d['prior'] ?? [];
    }

    public static function etaCalibrate(): array
    {
        $m = DB::connection('master');
        $pool = [];
        foreach ($m->select('SELECT id FROM companies WHERE COALESCE(is_test,0)=0') as $c) {
            $name = 'calib_'.$c->id;
            config(["database.connections.$name" => array_merge(config('database.connections.company'), ['database' => config('portal.db_prefix').'c'.$c->id])]);
            try {
                foreach (self::doneSteps(DB::connection($name)) as $k => $v) {
                    $pool[$k] = array_merge($pool[$k] ?? [], $v);
                }
            } catch (\Throwable) {
            }
            DB::purge($name);
        }
        $prior = [];
        foreach ($pool as $k => $v) {
            if ($v) {
                $prior[$k] = [round(array_sum($v) / count($v), 4), count($v)];
            }
        }
        $m->statement("INSERT INTO settings(k,v) VALUES('eta_prior',?) ON DUPLICATE KEY UPDATE v=VALUES(v)", [json_encode(['at' => date('Y-m-d'), 'prior' => $prior])]);

        return $prior;
    }

    public static function etaEvents(): array
    {
        $r = self::db()->selectOne("SELECT v FROM settings WHERE k='eta_events'");

        return $r ? (json_decode($r->v, true) ?: []) : [];
    }

    // ---------------- one batch ----------------
    public static function get(int $oid): object
    {
        $o = self::db()->selectOne('SELECT * FROM orders WHERE id=?', [$oid]);
        abort_unless($o, 404);

        return $o;
    }

    public static function compute(object $o, bool $withTimeline = true): array
    {
        $db = self::db();
        $tpl = self::tpl($o->template);
        $steps = [];
        foreach ($db->select('SELECT * FROM steps WHERE order_id=?', [$o->id]) as $s) {
            $steps[$s->key] = (array) $s;
        }
        $costs = array_map(fn ($r) => (array) $r, $db->select('SELECT * FROM costs WHERE order_id=? ORDER BY date, id', [$o->id]));
        $outs = $db->select('SELECT * FROM outbound WHERE order_id=? ORDER BY date DESC, id DESC', [$o->id]);
        $files = $db->select('SELECT * FROM files WHERE order_id=? ORDER BY id', [$o->id]);
        $logs = $db->select('SELECT * FROM step_log WHERE order_id=? ORDER BY id', [$o->id]);
        $rows = [];
        $total = 0.0;
        $missing = false;
        $curStep = null;
        foreach ($tpl['steps'] as [$key, $name, $hint]) {
            $s = $steps[$key] ?? null;
            $sc = [];
            $sub = 0.0;
            foreach ($costs as $c) {
                if ($c['step_key'] !== $key) {
                    continue;
                }
                $v = self::toBase($o, $c['amount'], $c['currency']);
                if ($v === null) {
                    $missing = true;
                } else {
                    $sub += $v;
                }
                $sc[] = $c + ['conv' => $v];
            }
            $total += $sub;
            $days = null;
            if ($s) {
                $days = $s['days'] !== null ? (int) $s['days'] : self::daysBetween($s['start_date'], $s['end_date']);
            }
            $done = (bool) ($s && $s['done']);
            if (! $done && $curStep === null) {
                $curStep = $key;
            }
            $rows[] = ['key' => $key, 'name' => __($name), 'hint' => __($hint), 's' => $s, 'costs' => $sc, 'sub' => $sub, 'days' => $days, 'done' => $done,
                'state' => self::stepState($s, $done), 'files' => array_values(array_filter($files, fn ($f) => $f->step_key === $key)),
                'log' => array_values(array_filter($logs, fn ($l) => $l->step_key === $key))];
        }
        $sent = array_sum(array_map(fn ($x) => (int) $x->qty, $outs));
        $wh = $steps['warehouse'] ?? null;
        $received = (bool) ($wh && $wh['done']);
        $lines = array_map(fn ($r) => (array) $r, $db->select('SELECT order_lines.*, products.sku, products.name, products.variant FROM order_lines '
            .'JOIN products ON products.id=order_lines.product_id WHERE order_id=? ORDER BY order_lines.id', [$o->id]));
        $qty = $lines ? array_sum(array_map(fn ($l) => (int) $l['qty'], $lines)) : (int) $o->qty;
        $contract = $lines ? array_sum(array_map(fn ($l) => (int) $l['qty'] * (float) $l['unit_price'], $lines)) : $qty * (float) $o->unit_price;
        $byValue = $o->alloc !== 'qty' && $contract > 0;
        foreach ($lines as &$l) {
            $share = $byValue ? ((int) $l['qty'] * (float) $l['unit_price'] / $contract) : ($qty ? (int) $l['qty'] / $qty : 0);
            $l['share'] = $share;
            $l['alloc_cost'] = $total * $share;
            $l['unit_landed'] = $l['qty'] ? $l['alloc_cost'] / $l['qty'] : null;
            $l['received'] = (int) $db->selectOne("SELECT COALESCE(SUM(qty),0) n FROM moves WHERE order_id=? AND product_id=? AND type='receive'", [$o->id, $l['product_id']])->n;
        }
        unset($l);
        $std = array_map(fn ($s) => $s[0], self::TEMPLATES['snow-melt-mat']['steps']);
        $brk = [];
        foreach (self::GROUPS as $g => $ks) {
            $brk[$g] = array_sum(array_map(fn ($r) => in_array($r['key'], $ks, true) ? $r['sub'] : 0, $rows));
        }
        $brk['goods'] += array_sum(array_map(fn ($r) => in_array($r['key'], $std, true) ? 0 : $r['sub'], $rows));
        $orig = ['goods' => [], 'freight' => [], 'duty' => [], 'storage' => [], 'total' => []];
        foreach ($rows as $r) {
            $g_ = 'goods';
            foreach (self::GROUPS as $g => $ks) {
                if (in_array($r['key'], $ks, true)) {
                    $g_ = $g;
                    break;
                }
            }
            foreach ($r['costs'] as $x) {
                if ($x['currency'] !== Fx::BASE) {
                    foreach ([$g_, 'total'] as $gg) {
                        $orig[$gg][$x['currency']] = ($orig[$gg][$x['currency']] ?? 0.0) + (float) $x['amount'];
                    }
                }
            }
        }
        $leadDays = ($o->order_date && $wh && $wh['start_date']) ? self::daysBetween($o->order_date, $wh['start_date']) : null;
        $arrKey = null;
        foreach (['warehouse', 'inland', 'customs', 'ocean'] as $k) {
            if (isset($steps[$k])) {
                $arrKey = $k;
                break;
            }
        }
        $arrival = $arrPlan = $arrFirst = null;
        if ($arrKey) {
            $st = $steps[$arrKey];
            $fld = $arrKey === 'warehouse' ? 'plan_start' : 'plan_end';
            $arrival = $arrKey === 'warehouse' ? $st['start_date'] : $st['end_date'];
            $arrPlan = $st[$fld];
            $first = null;
            foreach ($logs as $lg) {
                if ($lg->step_key === $arrKey && $lg->field === $fld && $lg->old) {
                    $first = $lg->old;
                    break;
                }
            }
            $arrFirst = $first ?: $arrPlan;
        }
        $arrSlip = ($arrFirst && ($arrival ?: $arrPlan)) ? self::daysBetween($arrFirst, $arrival ?: $arrPlan) : null;
        $c = ['order' => $o, 'rows' => $rows, 'total' => $total, 'unit' => $qty ? $total / $qty : null, 'missing' => $missing, 'lines' => $lines, 'qty' => $qty,
            'brk' => $brk, 'cur_step' => $curStep, 'outs' => $outs, 'sent' => $sent, 'stock' => $received ? $qty - $sent : 0, 'files' => $files,
            'received' => $received, 'contract' => $contract, 'lead_days' => $leadDays, 'arrival' => $arrival, 'arr_plan' => $arrPlan, 'arr_first' => $arrFirst,
            'arr_slip' => $arrSlip, 'orig' => $orig, 'ref' => null, 'tl' => null,
            'issues' => array_values(array_filter($rows, fn ($r) => in_array($r['state'][0], ['late', 'overdue'], true))),
            'transit_days' => array_sum(array_map(fn ($r) => in_array($r['key'], ['production', 'loading', 'ocean', 'customs', 'inland', 'warehouse'], true) ? (int) $r['days'] : 0, $rows))];
        if ($withTimeline) {
            self::timeline($c);
        }

        return $c;
    }

    public static function statusLabel(array $c): array
    {
        if (! $c['cur_step']) {
            return $c['received'] ? [__('已完成'), 'ok'] : [__('进行中'), 'go'];
        }
        foreach (self::tpl($c['order']->template)['steps'] as [$k, $n]) {
            if ($k === $c['cur_step']) {
                return [__($n), 'go'];
            }
        }

        return [__('进行中'), 'go'];
    }

    // ---------------- timeline ----------------
    private static function timeline(array &$c): void
    {
        $o = $c['order'];
        $rows = $c['rows'];
        try {
            $ref = Eta::estimate(array_map(fn ($r) => ['key' => $r['key'], 'done' => $r['done'], 's' => $r['s']], $rows), $o, null,
                self::etaEvents(), self::doneSteps(self::db(), $o->id), self::etaPrior());
        } catch (\Throwable $e) {
            report($e);
            $ref = null;
        }
        $c['ref'] = $ref;
        $today = Eta::today();
        $pts = [];
        if ($o->order_date) {
            $pts[] = Eta::d(substr($o->order_date, 0, 10));
        }
        foreach ($ref['steps'] ?? [] as $i) {
            if ($i && empty($i['actual'])) {
                foreach (['s50', 'e80'] as $k) {
                    if (isset($i[$k])) {
                        $pts[] = $i[$k];
                    }
                }
            }
        }
        foreach ($rows as $r) {
            if ($r['s']) {
                foreach (['plan_start', 'plan_end', 'start_date', 'end_date'] as $f) {
                    if (! empty($r['s'][$f])) {
                        $pts[] = Eta::d(substr($r['s'][$f], 0, 10));
                    }
                }
            }
        }
        sort($pts);
        $d0 = ($pts ? $pts[0] : $today) - 3;
        $d1 = ($pts ? end($pts) : $today) + 3;
        if ($d1 - $d0 < 45) {
            $d1 = $d0 + 45;
        }
        $span = max($d1 - $d0, 1);
        $pos = fn (int $d) => ($d - $d0) / $span * 100;
        $bar = function (?string $a, ?string $b) use ($pos) {
            if (! $a && ! $b) {
                return null;
            }
            $a = $a ?: $b;
            $b = $b ?: $a;

            return ['l' => $pos(Eta::d($a)), 'w' => max($pos(Eta::d($b)) - $pos(Eta::d($a)), 0.9), 'a' => $a, 'b' => $b, 'd' => self::daysBetween($a, $b)];
        };
        $tdy = Eta::iso($today);
        $step = $span <= 120 ? 7 : ($span <= 240 ? 14 : 30);
        $ticks = [];
        for ($cur = $d0; $cur <= $d1; $cur += $step) {
            $ticks[] = ['p' => ($cur - $d0) / $span * 100, 'label' => gmdate('m-d', $cur * 86400), 'month' => Eta::dom($cur) <= 7, 'm' => gmdate('Y-m', $cur * 86400)];
        }
        $months = [];
        $cm = Eta::mk(Eta::year($d0), Eta::month($d0), 1);
        while ($cm <= $d1) {
            $nm = Eta::mk(Eta::year($cm) + (Eta::month($cm) == 12 ? 1 : 0), Eta::month($cm) % 12 + 1, 1);
            $l_ = max($cm, $d0);
            $r_ = min($nm, $d1);
            $months[] = ['l' => ($l_ - $d0) / $span * 100, 'w' => ($r_ - $l_) / $span * 100, 'label' => gmdate('Y-m', $cm * 86400)];
            $cm = $nm;
        }
        $tlRows = [];
        foreach ($rows as $r) {
            $s = $r['s'];
            $refb = null;
            $i_ = $ref['steps'][$r['key']] ?? null;
            if ($i_ && empty($i_['actual']) && isset($i_['e50'])) {
                $refb = $bar(Eta::iso($i_['s50']), Eta::iso($i_['e50']));
                $refb['hi'] = Eta::iso($i_['e80']);
                $refb['w80'] = max($pos($i_['e80']) - $pos($i_['e50']), 0);
                $refb['reasons'] = array_map(fn ($x) => [__($x[0]), $x[1]], $i_['reasons'] ?? []);
                $refb['note'] = ! empty($i_['note']) ? __($i_['note']) : '';
            }
            $tlRows[] = ['name' => $r['name'], 'key' => $r['key'], 'state' => $r['state'], 'done' => $r['done'],
                'plan' => $s ? $bar($s['plan_start'], $s['plan_end']) : null,
                'act' => $s ? $bar($s['start_date'], $s['end_date'] ?: (($s['start_date'] && ! $r['done']) ? $tdy : null)) : null,
                'ongoing' => (bool) ($s && $s['start_date'] && ! $s['end_date'] && ! $r['done']),
                'empty' => ! ($s && ($s['plan_start'] || $s['plan_end'] || $s['start_date'] || $s['end_date'])), 'ref' => $refb];
        }
        $tl = ['start' => Eta::iso($d0), 'end' => Eta::iso($d1), 'ticks' => $ticks, 'months' => $months,
            'today' => ($d0 <= $today && $today <= $d1) ? $pos($today) : null, 'today_label' => $tdy, 'rows' => $tlRows];
        try {
            $tl = array_merge($tl, self::smart($c, $ref, $tl, $d0, $d1, $span, $pos));
        } catch (\Throwable $e) {
            report($e);
        }
        $c['tl'] = $tl;
    }

    private static function smart(array $c, ?array $ref, array &$tl, int $d0, int $d1, int $span, \Closure $pos): array
    {
        $o = $c['order'];
        $rows = $c['rows'];
        $today = Eta::today();
        $tdy = Eta::iso($today);
        $R = $ref['steps'] ?? [];
        $eta50 = $ref['eta50'] ?? null;
        $eta80 = $ref['eta80'] ?? null;
        $planArrival = $c['arr_first'] ?: $c['arr_plan'];
        $arrival = $c['arrival'];
        $eta = $arrival ? Eta::d($arrival) : ($eta50 ?? ($planArrival ? Eta::d($planArrival) : null));
        $steps = [];
        $prevSlip = 0;
        foreach ($rows as $n => $r) {
            $t = &$tl['rows'][$n];
            $s = $r['s'] ?: [];
            $ri = $R[$r['key']] ?? null;
            if ($r['done'] && ! empty($s['end_date'])) {
                $fc = $s['end_date'];
                $kind = 'actual';
            } elseif ($ri && isset($ri['e50']) && empty($ri['actual'])) {
                $fc = Eta::iso($ri['e50']);
                $kind = 'forecast';
            } else {
                $fc = ($s['end_date'] ?? null) ?: ($s['plan_end'] ?? null);
                $kind = 'plan';
            }
            $pe = $s['plan_end'] ?? null;
            $slip = ($pe && $fc) ? self::daysBetween($pe, $fc) : null;
            $own = $slip !== null ? $slip - $prevSlip : null;
            if ($slip !== null) {
                $prevSlip = $slip;
            }
            $st = $r['done'] ? 'done' : (! empty($s['start_date']) ? 'now' : 'next');
            $daysIn = ($st === 'now' && ! empty($s['start_date'])) ? self::daysBetween($s['start_date'], $tdy) : null;
            $exp = null;
            if ($st === 'now' && $ri && isset($ri['e50']) && ! empty($s['start_date'])) {
                $exp = self::daysBetween($s['start_date'], Eta::iso($ri['e50']));
            } elseif ($st === 'now' && ! empty($s['plan_start']) && ! empty($s['plan_end'])) {
                $exp = self::daysBetween($s['plan_start'], $s['plan_end']);
            }
            $start = ($s['start_date'] ?? null) ?: (($s['plan_start'] ?? null) ?: (($ri && isset($ri['s50'])) ? Eta::iso($ri['s50']) : null));
            $t = array_merge($t, ['fc' => $fc, 'fc_kind' => $kind, 'slip' => $slip, 'own' => $own, 'status' => $st, 'days_in' => $daysIn, 'exp' => $exp, 'start' => $start]);
            $steps[] = &$t;
            unset($t);
        }
        $open = array_filter($steps, fn ($t) => $t['status'] !== 'done' && $t['own'] && $t['own'] > 0);
        $neck = null;
        foreach ($open as $t) {
            if ($neck === null || $t['own'] > $neck['own']) {
                $neck = $t;
            }
        }
        foreach ($steps as &$t) {
            $t['neck'] = $neck && $t['key'] === $neck['key'];
        }
        unset($t);
        $cur = null;
        foreach ($steps as $t) {
            if ($t['status'] === 'now') {
                $cur = $t;
                break;
            }
        }
        if (! $cur) {
            foreach ($steps as $t) {
                if ($t['status'] === 'next') {
                    $cur = $t;
                    break;
                }
            }
        }
        $slipTotal = ($planArrival && $eta !== null) ? self::daysBetween($planArrival, Eta::iso($eta)) : null;
        $neckName = null;
        foreach ($steps as $t) {
            if ($t['neck']) {
                $neckName = $t['name'];
                break;
            }
        }
        $head = ['eta' => Eta::iso($eta), 'eta80' => ($eta80 !== null && ! $arrival) ? Eta::iso($eta80) : null, 'arrived' => (bool) ($arrival && $c['received']),
            'plan' => $planArrival, 'slip' => $slipTotal, 'left' => $eta !== null ? $eta - $today : null,
            'cur' => $cur['name'] ?? null, 'cur_in' => $cur['days_in'] ?? null, 'cur_exp' => $cur['exp'] ?? null, 'neck' => $neckName];
        // holiday / seasonal bands
        $bands = [];
        $ORIG = ['order', 'production', 'loading'];
        $SEA = ['loading', 'ocean'];
        $DEST = ['customs', 'inland', 'warehouse'];
        $band = function (int $a, int $b, string $label, array $rws, string $kind = 'hol', bool $top = true) use (&$bands, $d0, $d1, $pos) {
            if ($b >= $d0 && $a <= $d1) {
                $a_ = max($a, $d0);
                $b_ = min($b, $d1);
                $bands[] = ['l' => $pos($a_), 'w' => max($pos($b_ + 1) - $pos($a_), 0.35), 'label' => $label, 'rows' => $rws, 'kind' => $kind, 'top' => $top,
                    'tip' => $label.'：'.Eta::iso($a).' → '.Eta::iso($b)];
            }
        };
        foreach (Eta::CNY as $cny) {
            $cd = Eta::d($cny);
            $band($cd - 7, $cd + 21, __('春节停工'), array_merge($ORIG, ['ocean']));
        }
        $lane = Eta::LANES[$o->lane ?? ''] ?? Eta::LANES[Eta::DEFAULT_LANE];
        $dest = $lane['dest'] ?? 'QC';
        foreach (Eta::holidaysBetween('CN', $d0, $d1) as [$s_, $e_, $n_]) {
            if ($n_ !== '春节法定假') {
                $band($s_, $e_, __('国内').' · '.__($n_), $ORIG, 'hol', ($e_ - $s_) >= 2);
            }
        }
        $lang = app()->getLocale();
        foreach (Eta::holidaysBetween($dest, $d0, $d1) as [$s_, $e_, $n_]) {
            $parts = explode(' ', $n_, 2);
            $en = $parts[1] ?? '';
            $label = $lang === 'zh' ? $n_ : (($en !== '' && ! preg_match('/[\x{4e00}-\x{9fff}]/u', $en)) ? $en : __($n_));
            $band($s_, $e_, $label, $DEST, 'dhol', false);
        }
        for ($y = Eta::year($d0) - 1; $y <= Eta::year($d1); $y++) {
            $band(Eta::mk($y, 7, 1), Eta::mk($y, 10, 15), __('台风季'), $SEA, 'sea', false);
            $band(Eta::mk($y, 8, 15), Eta::mk($y, 10, 31), __('旺季港口拥堵'), ['ocean', 'customs'], 'sea', false);
            $band(Eta::mk($y, 12, 1), Eta::mk($y + 1, 3, 15), __('冬季暴雪 / 极寒'), ['inland'], 'sea', false);
            $band(Eta::mk($y, 12, 24), Eta::mk($y + 1, 1, 2), __('年终假期减班'), $DEST, 'hol', true);
        }
        // stock-out risk
        $risk = [];
        if ($eta !== null && ! $c['received'] && $c['lines']) {
            $pm = [];
            foreach (Products::all(null, false) as $p) {
                $pm[$p->id] = $p;
            }
            $avail = $eta + 3;
            foreach ($c['lines'] as $l) {
                $p = $pm[$l['product_id']] ?? null;
                if (! $p || ! $p->sold30) {
                    continue;
                }
                $daily = abs($p->sold30) / 30.0;
                $stock = max($p->stock ?: 0, 0);
                $runout = $daily ? $today + (int) ($stock / $daily) : null;
                $gap = $runout !== null ? $avail - $runout : 0;
                $risk[] = ['sku' => $l['sku'], 'name' => $l['name'], 'stock' => $stock, 'daily' => round($daily, 1), 'runout' => Eta::iso($runout),
                    'gap' => max($gap, 0), 'air' => $gap > 0 ? (int) ($daily * $gap + 0.999) : 0, 'ok' => $gap <= 0,
                    'pr' => ($runout !== null && $d0 <= $runout && $runout <= $d1) ? $pos($runout) : null,
                    'pt' => $today <= $d1 ? $pos(max($today, $d0)) : null, 'pe' => ($runout !== null && $runout >= $d0) ? $pos(min($runout, $d1)) : null,
                    'pa' => $avail >= $d0 ? $pos(min($avail, $d1)) : null];
            }
            usort($risk, fn ($a, $b) => $b['gap'] <=> $a['gap']);
        }
        // payment milestones
        $pays = [];
        $paidSteps = [];
        $contract = array_sum(array_map(fn ($l) => (int) $l['qty'] * (float) $l['unit_price'], $c['lines']));
        $curr = $o->price_currency ?? '';
        foreach ($rows as $r) {
            foreach ($r['costs'] as $x) {
                if (! $x['date'] || ! preg_match('/^\d{4}-\d{2}-\d{2}/', $x['date'])) {
                    continue;
                }
                $dd = Eta::d(substr($x['date'], 0, 10));
                $paidSteps[$r['key']] = true;
                $pays[] = ['p' => ($d0 <= $dd && $dd <= $d1) ? $pos($dd) : null, 'd' => substr($x['date'], 0, 10), 'label' => $x['label'] ?: $r['name'],
                    'amt' => $x['amount'], 'cur' => $x['currency'], 'cad' => $x['conv'], 'done' => $dd <= $today, 'kind' => 'paid', 'step' => $r['key']];
            }
        }
        $by = [];
        foreach ($steps as $t) {
            $by[$t['key']] = $t;
        }
        foreach ([['order', 'start', __('定金（通常 30%）'), 0.3], ['production', 'fc', __('尾款（通常 70%，出货前）'), 0.7],
            ['loading', 'fc', __('海运费'), null], ['customs', 'fc', __('关税和清关费'), null], ['inland', 'fc', __('内陆运费'), null]] as [$k, $when, $lab, $share]) {
            $t = $by[$k] ?? null;
            if (! $t || isset($paidSteps[$k]) || $t['status'] === 'done') {
                continue;
            }
            $ds = $t[$when] ?: $t['fc'];
            if (! $ds) {
                continue;
            }
            $dd = Eta::d(substr($ds, 0, 10));
            $pays[] = ['p' => ($d0 <= $dd && $dd <= $d1) ? $pos($dd) : null, 'd' => substr($ds, 0, 10), 'label' => $lab,
                'amt' => ($share && $contract) ? $contract * $share : null, 'cur' => $curr, 'cad' => null, 'done' => false, 'kind' => 'due', 'step' => $k];
        }
        usort($pays, fn ($a, $b) => strcmp($a['d'], $b['d']));
        // next action
        $ACT = ['order' => __('向工厂下单，确认 PI，安排付定金'), 'production' => __('跟进生产进度，确认完工日期，安排验货'),
            'loading' => __('订舱、确认装柜日期，拿到提单（B/L）'), 'ocean' => __('跟踪船期，准备清关文件：商业发票、装箱单、提单'),
            'customs' => __('和报关行确认放行，安排付关税'), 'inland' => __('预约提柜、送仓时间'), 'warehouse' => __('收货点数，核对 SKU 和数量后入库')];
        $action = null;
        if ($cur && ! ($arrival && $c['received'])) {
            $due = $cur['fc'];
            $late = (bool) ($due && $due < $tdy && $cur['status'] === 'now');
            $todos = [];
            try {
                $todos = DB::connection('master')->select('SELECT * FROM todos WHERE company_id=? AND order_id=? AND done_at IS NULL ORDER BY id', [app(Portal::class)->cid, $o->id]);
            } catch (\Throwable) {
            }
            $action = ['step' => $cur['key'], 'name' => $cur['name'], 'text' => $ACT[$cur['key']] ?? __('更新这一步的日期和单据'), 'due' => $due, 'late' => $late, 'todos' => $todos];
        }

        return ['head' => $head, 'bands' => $bands, 'risk' => $risk, 'pays' => $pays, 'action' => $action,
            'eta_pos' => ($eta !== null && $d0 <= $eta && $eta <= $d1) ? $pos($eta) : null];
    }

    // ---------------- all batches ----------------
    /** batches still on the way on one shared time axis, plus stock cover per SKU against the next arrival */
    public static function overview(array $comps): ?array
    {
        $live = array_values(array_filter($comps, fn ($c) => ! empty($c['tl']['head']) && ! $c['received']));
        if (! $live) {
            return null;
        }
        $today = Eta::today();
        $ds = [$today];
        foreach ($live as $c) {
            foreach ($c['tl']['rows'] as $t) {
                foreach (['start', 'fc'] as $f) {
                    if (! empty($t[$f]) && preg_match('/^\d{4}-\d{2}-\d{2}/', $t[$f])) {
                        $ds[] = Eta::d(substr($t[$f], 0, 10));
                    }
                }
            }
            if (! empty($c['tl']['head']['eta80'])) {
                $ds[] = Eta::d($c['tl']['head']['eta80']);
            }
        }
        $d0 = min($ds) - 3;
        $d1 = max($ds) + 5;
        $span = max($d1 - $d0, 1);
        $pos = fn ($d) => ($d - $d0) / $span * 100;
        usort($live, fn ($a, $b) => strcmp($a['tl']['head']['eta'] ?? '9999', $b['tl']['head']['eta'] ?? '9999'));
        $rows = [];
        foreach ($live as $c) {
            $segs = [];
            foreach ($c['tl']['rows'] as $t) {
                if (empty($t['start']) || empty($t['fc'])) {
                    continue;
                }
                $a = Eta::d(substr($t['start'], 0, 10));
                $b = Eta::d(substr($t['fc'], 0, 10));
                if ($b < $a) {
                    continue;
                }
                $segs[] = ['l' => $pos($a), 'w' => max($pos($b + 1) - $pos($a), 0.4), 'name' => $t['name'], 'st' => $t['status'],
                    'late' => (bool) ($t['own'] && $t['own'] > 0), 'tip' => $t['name'].'：'.Eta::iso($a).' → '.Eta::iso($b)];
            }
            $H = $c['tl']['head'];
            $rows[] = ['o' => $c['order'], 'segs' => $segs, 'eta' => $H['eta'], 'eta80' => $H['eta80'], 'slip' => $H['slip'], 'cur' => $H['cur'],
                'pe' => $H['eta'] ? $pos(Eta::d($H['eta'])) : null, 'risk' => array_values(array_filter($c['tl']['risk'], fn ($x) => ! $x['ok'])), 'c' => $c];
        }
        $months = [];
        $m = Eta::mk(Eta::year($d0), Eta::month($d0), 1);
        while ($m <= $d1) {
            $nm = Eta::mk(Eta::year($m) + (Eta::month($m) == 12 ? 1 : 0), Eta::month($m) % 12 + 1, 1);
            $a = max($m, $d0);
            $b = min($nm, $d1);
            $months[] = ['l' => $pos($a), 'w' => $pos($b) - $pos($a), 'label' => gmdate('Y-m', $m * 86400)];
            $m = $nm;
        }
        $cover = [];
        foreach ($rows as $r) {
            foreach ($r['c']['tl']['risk'] as $x) {
                $k = $x['sku'];
                if (! isset($cover[$k]) || strcmp($r['eta'] ?? '9999', $cover[$k]['eta'] ?? '9999') < 0) {
                    $cover[$k] = $x + ['eta' => $r['eta'], 'code' => $r['o']->code, 'oid' => $r['o']->id];
                }
            }
        }
        $cover = array_values($cover);
        usort($cover, fn ($a, $b) => $b['gap'] <=> $a['gap']);

        return ['rows' => $rows, 'months' => $months, 'today' => $pos($today), 'cover' => $cover];
    }

    // ---------------- changes ----------------
    public static function setStep(int $oid, string $key, array $vals, string $src, ?int $uid): void
    {
        $db = self::db();
        $old = $db->selectOne('SELECT * FROM steps WHERE order_id=? AND `key`=?', [$oid, $key]);
        if (! $old) {
            $db->insert('INSERT INTO steps(order_id,`key`) VALUES(?,?)', [$oid, $key]);
            $old = $db->selectOne('SELECT * FROM steps WHERE order_id=? AND `key`=?', [$oid, $key]);
        }
        $old = (array) $old;
        $now = date('Y-m-d\TH:i:s');
        foreach (self::STEP_FIELDS as $k) {
            if (! array_key_exists($k, $vals)) {
                continue;
            }
            $a = $old[$k] ?: null;
            $b = $vals[$k] ?: null;
            if ((string) $a !== (string) $b && ! (in_array($k, ['done', 'confirmed'], true) && ! $old[$k] && ! $vals[$k])) {
                $db->insert('INSERT INTO step_log(order_id,step_key,field,old,new,at,uid,src) VALUES(?,?,?,?,?,?,?,?)', [$oid, $key, $k, $old[$k], $vals[$k], $now, $uid, $src]);
            }
        }
        $sets = implode(',', array_map(fn ($k) => "`$k`=?", array_keys($vals)));
        $db->update("UPDATE steps SET $sets WHERE order_id=? AND `key`=?", [...array_values($vals), $oid, $key]);
    }
}
