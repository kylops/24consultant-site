<?php

namespace App\Domain;

use Illuminate\Support\Facades\DB;

/**
 * Partners: factories / suppliers, forwarders, distributors, customers. One row in `partners` per company database.
 * Products point at their supplier (products.supplier_id), batches at their factory and forwarder
 * (orders.supplier_id / forwarder_id), sales at the buyer (moves.partner_id).
 */
class Partners
{
    /** type key => label (Chinese source text, translated with __()) */
    public const TYPES = ['supplier' => '工厂 / 供应商', 'forwarder' => '货代 / 物流', 'distributor' => '经销商', 'customer' => '客户'];

    public const FIELDS = ['name', 'type', 'contact', 'email', 'phone', 'country', 'terms', 'notes'];

    public static function db()
    {
        return DB::connection('company');
    }

    public static function list(string $type = ''): array
    {
        return $type !== ''
            ? self::db()->select('SELECT * FROM partners WHERE type=? ORDER BY type, name', [$type])
            : self::db()->select('SELECT * FROM partners ORDER BY type, name');
    }

    /** per partner: products supplied, batches (as factory or forwarder), units bought */
    public static function stats(): array
    {
        $db = self::db();
        $out = [];
        foreach ($db->select('SELECT supplier_id k, COUNT(*) n FROM products WHERE supplier_id IS NOT NULL GROUP BY supplier_id') as $r) {
            $out[$r->k]['products'] = (int) $r->n;
        }
        // a batch counts once even when the same partner is both its factory and its forwarder
        foreach ($db->select('SELECT k, COUNT(DISTINCT id) n FROM (SELECT id, supplier_id k FROM orders WHERE supplier_id IS NOT NULL
                              UNION ALL SELECT id, forwarder_id FROM orders WHERE forwarder_id IS NOT NULL) x GROUP BY k') as $r) {
            $out[$r->k]['orders'] = (int) $r->n;
        }
        foreach ($db->select("SELECT partner_id k, COALESCE(SUM(qty),0) n FROM moves WHERE type='sale' AND partner_id IS NOT NULL GROUP BY partner_id") as $r) {
            $out[$r->k]['bought'] = (int) $r->n;
        }

        return $out;
    }

    /** create (no id) or update; returns the partner id */
    public static function save(array $in, ?int $id = null): int
    {
        $v = [];
        foreach (self::FIELDS as $k) {
            $v[$k] = trim((string) ($in[$k] ?? ''));
        }
        if (! isset(self::TYPES[$v['type']])) {
            $v['type'] = 'supplier';
        }
        if ($id) {
            self::db()->update('UPDATE partners SET name=?,type=?,contact=?,email=?,phone=?,country=?,terms=?,notes=? WHERE id=?', [...array_values($v), $id]);

            return $id;
        }
        self::db()->insert('INSERT INTO partners(name,type,contact,email,phone,country,terms,notes,created_at) VALUES(?,?,?,?,?,?,?,?,?)',
            [...array_values($v), date('Y-m-d\TH:i:s')]);

        return (int) self::db()->getPdo()->lastInsertId();
    }

    /** delete a partner; products, batches and sales stay, they only lose the link. Sign-ins linked to it lose it too. */
    public static function delete(int $id, int $cid): void
    {
        DB::connection('master')->update('UPDATE users SET partner_id=NULL WHERE partner_id=? AND company_id=?', [$id, $cid]);
        $db = self::db();
        $db->transaction(function () use ($db, $id) {
            $db->update('UPDATE products SET supplier_id=NULL WHERE supplier_id=?', [$id]);
            $db->update('UPDATE orders SET supplier_id=NULL WHERE supplier_id=?', [$id]);
            $db->update('UPDATE orders SET forwarder_id=NULL WHERE forwarder_id=?', [$id]);
            $db->update('UPDATE moves SET partner_id=NULL WHERE partner_id=?', [$id]);
            $db->delete('DELETE FROM partners WHERE id=?', [$id]);
        });
    }
}
