<?php

namespace App\Support;

/**
 * Number formats used in the pages, the same as the Python portal's money / pct / orig filters:
 * anyone who may not see costs gets '—' instead of the figure.
 */
class Fmt
{
    public const CUR_SYM = ['CNY' => '¥', 'USD' => 'US$', 'EUR' => '€', 'GBP' => '£', 'JPY' => 'JP¥', 'HKD' => 'HK$', 'CAD' => 'CA$'];

    private static function ok(): bool
    {
        return app(Portal::class)->cost;
    }

    public static function money($v, int $d = 2): string
    {
        if (! self::ok()) {
            return '—';
        }

        return $v === null ? '—' : number_format((float) $v, $d);
    }

    public static function pct($v, int $d = 1): string
    {
        if (! self::ok()) {
            return '—';
        }

        return $v === null ? '—' : number_format($v * 100, $d).'%';
    }

    /** ['CNY' => 17400] -> '(¥17,400)': what was really paid, next to the CAD figure */
    public static function orig(?array $d): string
    {
        if (! $d || ! self::ok()) {
            return '';
        }
        $p = [];
        foreach ($d as $c => $v) {
            $p[] = (self::CUR_SYM[$c] ?? $c.' ').number_format($v, abs($v - round($v)) < 0.005 ? 0 : 2);
        }

        return '('.implode(' + ', $p).')';
    }
}
