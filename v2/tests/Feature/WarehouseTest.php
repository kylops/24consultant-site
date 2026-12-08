<?php

namespace Tests\Feature;

use Illuminate\Support\Facades\DB;
use Illuminate\Support\Facades\Http;
use Tests\TestCase;

/**
 * Runs against MariaDB test databases portal_t_master and portal_t_c1: empty copies of the real tables' structure
 * (CREATE TABLE ... LIKE), so the same SQL as in production is tested without touching real data.
 */
class WarehouseTest extends TestCase
{
    private const TABLES = ['warehouses', 'products', 'moves', 'orders', 'settings', 'fx', 'wh_transfers', 'wh_transfer_lines', 'wh_transfer_costs', 'wh_vendors', 'wh_vendor_use'];

    protected function setUp(): void
    {
        parent::setUp();
        Http::fake([
            '*/_bridge/shell*' => Http::response('<html><title><!--V2-TITLE--></title><body>MENU<!--V2-BODY-->FOOT</body></html>'),
            '*frankfurter*' => Http::response(['rates' => ['CAD' => 0.19], 'date' => '2026-12-08']),
            '*nominatim*' => Http::response([]),
        ]);
        $real = 'portal_';
        config(['portal.db_prefix' => 'portal_t_']);
        $root = DB::connection('master');
        foreach (['master' => ['activity_log'], 'c1' => self::TABLES] as $db => $tables) {
            $root->statement("CREATE DATABASE IF NOT EXISTS portal_t_$db CHARACTER SET utf8mb4 COLLATE utf8mb4_unicode_ci");
            foreach ($tables as $t) {
                $root->statement("DROP TABLE IF EXISTS portal_t_$db.`$t`");
                $root->statement("CREATE TABLE portal_t_$db.`$t` LIKE {$real}$db.`$t`");
            }
        }
        config(['database.connections.master.database' => 'portal_t_master', 'database.connections.company.database' => 'portal_t_c1']);
        DB::purge('master');
        DB::purge('company');
        $c = DB::connection('company');
        $c->insert("INSERT INTO warehouses(id,code,name,rent,currency,volume,usable,dim_l,dim_w,dim_h) VALUES(1,'A','Main',300,'CAD',20,1,10,10,8),(2,'B','Second',1000,'CNY',10,0.8,NULL,NULL,NULL)");
        $c->insert("INSERT INTO products(id,sku,name,brand,ctn_qty,ctn_l,ctn_w,ctn_h) VALUES(1,'HS-1','Mat','HeatStep',10,50,40,30),(2,'X-2','No size','X',NULL,NULL,NULL,NULL)");
        $c->insert("INSERT INTO moves(product_id,date,type,from_loc,to_loc,qty) VALUES(1,'2026-12-01','receive',NULL,'warehouse',100),(2,'2026-12-01','receive',NULL,'warehouse',5)");
    }

    private function as(string $role, bool $cost = true, string $perm = '{"cost":2}'): static
    {
        return $this->withServerVariables([
            'PORTAL_UID' => '7', 'PORTAL_CID' => '1', 'PORTAL_ROLE' => $role, 'PORTAL_LANG' => 'zh', 'PORTAL_NAME' => 'T',
            'PORTAL_PERMS' => rawurlencode($perm), 'PORTAL_FIN' => '1', 'PORTAL_COST' => $cost ? '1' : '0',
        ]);
    }

    public function test_staff_who_may_not_see_costs_cannot_open_it(): void
    {
        $this->as('operator', false)->get('/warehouses')->assertForbidden();
    }

    public function test_page_shows_space_rent_drawing_and_stock(): void
    {
        $r = $this->as('admin')->get('/warehouses')->assertOk();
        // 100 units, 10 per carton of 50x40x30 cm = 0.006 m³ each -> 0.6 m³ of 20 m³
        $r->assertSee('0.6 / 20.0 m³', false)->assertSee('$15.00', false)->assertSee('<svg', false)->assertSee('HS-1')->assertSee('缺尺寸');
        // second warehouse: 1000 CNY at 0.19 = 190 CAD over 8 m³ usable
        $r->assertSee('$23.75', false);
    }

    public function test_transfer_moves_stock_records_costs_and_can_be_undone(): void
    {
        $this->as('admin')->post('/warehouses', ['act' => 'transfer', 'from_loc' => 'warehouse', 'to_loc' => 'wh:2', 'date' => '2026-12-08',
            'pid' => [1], 'qty' => [30], 'ckind' => ['truck'], 'clabel' => ['U-Haul'], 'cvendor' => ['U-Haul'], 'camount' => [120], 'ccur' => ['CAD']])
            ->assertRedirect('/warehouses#transfer');
        $c = DB::connection('company');
        $this->assertSame(30, (int) $c->selectOne("SELECT SUM(qty) n FROM moves WHERE type='transfer' AND to_loc='wh:2'")->n);
        $this->assertSame(1, $c->table('wh_transfer_costs')->count());
        $this->assertNotNull($c->selectOne("SELECT 1 x FROM wh_vendors WHERE name='U-Haul'"));
        $this->assertSame(1, DB::connection('master')->table('activity_log')->where('endpoint', 'warehouses')->count());

        $tid = $c->selectOne('SELECT id FROM wh_transfers')->id;
        $this->as('admin')->post('/warehouses', ['act' => 'transfer_delete', 'id' => $tid])->assertRedirect();
        $this->assertSame(0, $c->table('moves')->where('type', 'transfer')->count());
    }

    public function test_cannot_move_more_than_is_there(): void
    {
        $this->as('admin')->post('/warehouses', ['act' => 'transfer', 'from_loc' => 'warehouse', 'to_loc' => 'wh:2', 'pid' => [1], 'qty' => [500]])
            ->assertSessionHas('flash', fn ($m) => str_contains($m, '只有 100 件'));
        $this->assertSame(0, DB::connection('company')->table('moves')->where('type', 'transfer')->count());
    }

    public function test_add_and_edit_a_warehouse_in_feet(): void
    {
        $this->as('admin')->post('/warehouses', ['code' => 'C', 'name' => 'Third', 'rent' => '200', 'currency' => 'CAD', 'len' => '10', 'wid' => '10', 'hgt' => '10', 'usable' => '90'])->assertRedirect();
        $w = DB::connection('company')->selectOne("SELECT * FROM warehouses WHERE code='C'");
        $this->assertEqualsWithDelta(28.3168, $w->volume, 0.001);
        $this->assertEqualsWithDelta(0.9, $w->usable, 0.0001);
        $this->assertEquals(10, $w->dim_l);
    }

    public function test_only_admins_delete_and_need_write_rights_to_change(): void
    {
        $this->as('executive', true, '{"cost":1}')->post('/warehouses', ['code' => 'Z'])->assertForbidden();
        $this->as('finance', true, '{"cost":2}')->post('/warehouses', ['act' => 'delete', 'id' => 2])->assertForbidden();
        $this->as('admin')->post('/warehouses', ['act' => 'delete', 'id' => 2])->assertRedirect();
        $this->assertNull(DB::connection('company')->selectOne('SELECT id FROM warehouses WHERE id=2'));
        $this->assertStringContainsString('Second', DB::connection('master')->table('activity_log')->orderByDesc('id')->value('summary'));
    }

    public function test_size_reader_refuses_the_private_network(): void
    {
        $this->as('admin')->post('/api/warehouse/sizes', ['url' => 'http://127.0.0.1:8090/'])->assertStatus(400)->assertJson(['ok' => false]);
    }
}
