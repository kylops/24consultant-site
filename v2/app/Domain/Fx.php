<?php

namespace App\Domain;

use Illuminate\Support\Facades\Cache;
use Illuminate\Support\Facades\Http;

/**
 * Exchange rates to CAD, same source and cache as the Python portal: table fx (currency, rate, fetched_at, rate_date)
 * in the company database, refreshed from frankfurter (European Central Bank) every 6 hours; the last known rate is
 * used when the service cannot be reached.
 */
class Fx
{
    public const BASE = 'CAD';

    public const CURRENCIES = ['CNY', 'USD', 'CAD', 'EUR'];

    private const TTL = 6 * 3600;

    /** @return array{0:?float,1:?string,2:bool} rate, rate date, stale */
    public static function rate(?string $cur): array
    {
        $cur = $cur ?: self::BASE;
        if ($cur === self::BASE) {
            return [1.0, date('Y-m-d'), false];
        }
        $row = Stock::db()->selectOne('SELECT * FROM fx WHERE currency=?', [$cur]);
        if ($row && time() - $row->fetched_at < self::TTL) {
            return [(float) $row->rate, $row->rate_date, false];
        }
        if (Cache::get('fx_fail_'.$cur)) {
            return $row ? [(float) $row->rate, $row->rate_date, true] : [null, null, true];
        }
        foreach (['https://api.frankfurter.dev/v1/latest?base='.$cur.'&symbols='.self::BASE,
            'https://api.frankfurter.app/latest?from='.$cur.'&to='.self::BASE] as $url) {
            try {
                $j = Http::timeout(4)->get($url)->json();
                if (isset($j['rates'][self::BASE])) {
                    $rate = (float) $j['rates'][self::BASE];
                    $rd = $j['date'] ?? date('Y-m-d');
                    Stock::db()->statement('REPLACE INTO fx VALUES(?,?,?,?)', [$cur, $rate, time(), $rd]);

                    return [$rate, $rd, false];
                }
            } catch (\Throwable) {
            }
        }
        Cache::put('fx_fail_'.$cur, 1, 60);

        return $row ? [(float) $row->rate, $row->rate_date, true] : [null, null, true];
    }

    public static function toCad(?float $amount, ?string $cur): ?float
    {
        if ($amount === null) {
            return null;
        }
        $r = self::rate($cur)[0];

        return $r === null ? null : $amount * $r;
    }
}
