<?php

namespace Tests\Feature;

use Illuminate\Support\Facades\DB;
use Illuminate\Support\Facades\Http;
use Tests\TestCase;

class InventoryTest extends TestCase
{
    private const TABLES = ['partners', 'products', 'orders', 'moves', 'warehouses'];

    protected function setUp(): void
    {
        parent::setUp();
        Http::fake(['*/_bridge/shell*' => Http::response('<html><title><!--V2-TITLE--></title><body>MENU<!--V2-BODY-->FOOT</body></html>')]);
        config(['portal.db_prefix' => 'portal_t_']);
        $root = DB::connection('master');
        foreach (['master' => ['activity_log'], 'c1' => self::TABLES] as $db => $tables) {
            $root->statement("CREATE DATABASE IF NOT EXISTS portal_t_$db CHARACTER SET utf8mb4 COLLATE utf8mb4_unicode_ci");
            foreach ($tables as $t) {
                $root->statement("DROP TABLE IF EXISTS portal_t_$db.`$t`");
                $root->statement("CREATE TABLE portal_t_$db.`$t` LIKE portal_$db.`$t`");
            }
        }
        config(['database.connections.master.database' => 'portal_t_master', 'database.connections.company.database' => 'portal_t_c1']);
        DB::purge('master');
        DB::purge('company');
        $c = DB::connection('company');
        $c->insert("INSERT INTO warehouses(id,code,name) VALUES(1,'A','Main'),(2,'B','Second')");
        $c->insert("INSERT INTO partners(id,name,type) VALUES(1,'测试经销商','distributor'),(2,'测试工厂','supplier')");
        $c->insert("INSERT INTO products(id,sku,name,brand,category,status,price,cost,ship,msrp,reorder_point) VALUES
            (1,'T-1','测试产品','TestBrand','Mats','active',20,25,2,40,5),(2,'T-2','测试产品2','TestBrand','Mats','active',100,30,0,NULL,NULL)");
        $c->insert("INSERT INTO moves(product_id,date,type,to_loc,qty) VALUES(1,'2026-12-01','receive','warehouse',10),(1,'2026-12-01','receive','wh:2',4),(2,'2026-12-01','receive','fba',3)");
    }

    private function as(string $role, string $perm = '{"inv":2}', bool $money = true): static
    {
        return $this->withServerVariables(['PORTAL_UID' => '7', 'PORTAL_CID' => '1', 'PORTAL_ROLE' => $role, 'PORTAL_LANG' => 'zh', 'PORTAL_NAME' => 'T',
            'PORTAL_PERMS' => rawurlencode($perm), 'PORTAL_FIN' => $money ? '1' : '0', 'PORTAL_COST' => $money ? '1' : '0']);
    }

    public function test_product_list_shows_margins_only_to_people_who_may_see_costs(): void
    {
        $this->as('admin')->get('/products')->assertOk()->assertSee('T-1')->assertSee('-7.00')->assertSee('亏损/倒挂');
        $staff = $this->as('operator', '{"inv":1}', false)->get('/products')->assertOk()->assertSee('T-1');
        $staff->assertDontSee('-7.00')->assertDontSee('成本+运费')->assertDontSee('每件亏');
    }

    public function test_stock_totals_include_every_own_warehouse_and_fba(): void
    {
        $this->as('admin')->get('/inventory')->assertOk()->assertSeeInOrder(['T-1', '14', '0', '14']);
    }

    public function test_sale_needs_stock_and_records_buyer_and_price_only_with_finance(): void
    {
        $this->as('operator', '{"inv":2}', false)->post('/inventory', ['act' => 'sale', 'product_id' => 1, 'qty' => 50, 'channel' => 'website'])
            ->assertRedirect('/inventory')->assertSessionHas('flash');
        $this->as('operator', '{"inv":2}', false)->post('/inventory', ['act' => 'sale', 'product_id' => 1, 'qty' => 3, 'channel' => 'website', 'partner_id' => 1, 'price' => 99]);
        $m = DB::connection('company')->selectOne("SELECT * FROM moves WHERE type='sale'");
        $this->assertSame(3, (int) $m->qty);
        $this->assertSame('warehouse', $m->from_loc);
        $this->assertSame(1, (int) $m->partner_id);
        $this->assertNull($m->price);
    }

    public function test_fba_sync_records_the_difference_as_sold(): void
    {
        $this->as('admin')->post('/inventory', ['act' => 'fba_sync', 'product_id' => 2, 'qty' => 1])->assertSessionHas('flash');
        $m = DB::connection('company')->selectOne("SELECT * FROM moves WHERE type='sale'");
        $this->assertSame(2, (int) $m->qty);
        $this->assertSame('fba', $m->from_loc);
    }

    public function test_read_only_people_cannot_change_stock(): void
    {
        $this->as('operator', '{"inv":1}')->post('/inventory', ['act' => 'receive', 'product_id' => 1, 'qty' => 5])->assertForbidden();
        $this->as('operator', '{"inv":1}')->get('/inventory')->assertOk()->assertDontSee('库存操作');
        $this->as('partner_user')->get('/inventory')->assertForbidden();
    }

    public function test_adjust_down_cannot_go_below_zero_and_undo_removes_a_line(): void
    {
        $this->as('admin')->post('/inventory', ['act' => 'adjust', 'product_id' => 1, 'loc' => 'warehouse', 'qty' => -11])->assertSessionHas('flash');
        $this->as('admin')->post('/inventory', ['act' => 'adjust', 'product_id' => 1, 'loc' => 'warehouse', 'qty' => -2]);
        $id = DB::connection('company')->selectOne("SELECT id FROM moves WHERE type='adjust'")->id;
        $this->as('admin')->post('/inventory', ['act' => 'delete', 'id' => $id]);
        $this->assertNull(DB::connection('company')->selectOne("SELECT id FROM moves WHERE type='adjust'"));
    }
}
