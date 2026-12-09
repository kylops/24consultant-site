<?php

namespace Tests\Feature;

use App\Domain\Batches;
use Illuminate\Support\Facades\DB;
use Illuminate\Support\Facades\Http;
use Tests\TestCase;

class BatchTest extends TestCase
{
    private const TABLES = ['orders', 'steps', 'costs', 'outbound', 'files', 'step_log', 'order_lines', 'products', 'moves', 'partners', 'warehouses', 'settings', 'fx'];

    protected function setUp(): void
    {
        parent::setUp();
        Http::fake(['*/_bridge/shell*' => Http::response('<html><title><!--V2-TITLE--></title><body>MENU<!--V2-BODY-->FOOT</body></html>'), '*' => Http::response('', 500)]);
        config(['portal.db_prefix' => 'portal_t_', 'portal.uploads_dir' => sys_get_temp_dir()]);
        $root = DB::connection('master');
        foreach (['master' => ['activity_log', 'settings', 'companies', 'todos'], 'c1' => self::TABLES] as $db => $tables) {
            $root->statement("CREATE DATABASE IF NOT EXISTS portal_t_$db CHARACTER SET utf8mb4 COLLATE utf8mb4_unicode_ci");
            foreach ($tables as $t) {
                $root->statement("DROP TABLE IF EXISTS portal_t_$db.`$t`");
                $root->statement("CREATE TABLE portal_t_$db.`$t` LIKE portal_$db.`$t`");
            }
        }
        config(['database.connections.master.database' => 'portal_t_master', 'database.connections.company.database' => 'portal_t_c1']);
        DB::purge('master');
        DB::purge('company');
        DB::connection('master')->insert("INSERT INTO settings(k,v) VALUES('eta_prior', ?)", [json_encode(['at' => date('Y-m-d'), 'prior' => []])]);
        $c = DB::connection('company');
        $c->insert("INSERT INTO fx(currency,rate,fetched_at,rate_date) VALUES('CNY',0.2,?,'2026-12-01'),('USD',1.4,?,'2026-12-01')", [time(), time()]);
        $c->insert("INSERT INTO warehouses(id,code,name) VALUES(1,'A','Main')");
        $c->insert("INSERT INTO partners(id,name,type) VALUES(1,'测试工厂','supplier')");
        $c->insert("INSERT INTO products(id,sku,name,status,cost) VALUES(1,'T-1','测试产品','active',5),(2,'T-2','测试产品2','active',5)");
        $c->insert("INSERT INTO orders(id,code,template,supplier,supplier_id,qty,unit_price,price_currency,order_date,fx_mode,custom_rates,alloc,lane,created_at)
            VALUES(1,'TEST-B1','snow-melt-mat','测试工厂',1,0,0,'CNY','2026-10-01','live','{}','value','standard','2026-10-01')");
        foreach (['order', 'production', 'loading', 'ocean', 'customs', 'inland', 'warehouse'] as $k) {
            $c->insert('INSERT INTO steps(order_id,`key`) VALUES(1,?)', [$k]);
        }
        $c->update("UPDATE steps SET start_date='2026-10-01', end_date='2026-10-03', done=1 WHERE `key`='order'");
        $c->insert('INSERT INTO order_lines(order_id,product_id,qty,unit_price) VALUES(1,1,100,30),(1,2,100,10)');
        $c->insert("INSERT INTO costs(order_id,step_key,label,vendor,amount,currency,date) VALUES(1,'order','货款','F',4000,'CNY','2026-10-02'),(1,'ocean','海运','X',200,'CAD','2026-11-01')");
    }

    private function as(string $role, string $perm = '{"ops":2}', bool $cost = true): static
    {
        return $this->withServerVariables(['PORTAL_UID' => '7', 'PORTAL_CID' => '1', 'PORTAL_ROLE' => $role, 'PORTAL_LANG' => 'zh', 'PORTAL_NAME' => 'T',
            'PORTAL_PERMS' => rawurlencode($perm), 'PORTAL_FIN' => $cost ? '1' : '0', 'PORTAL_COST' => $cost ? '1' : '0']);
    }

    public function test_costs_are_converted_and_split_by_value(): void
    {
        $c = Batches::compute(Batches::get(1));
        $this->assertEqualsWithDelta(1000.0, $c['total'], 0.001);            // 4000 CNY × 0.2 + 200 CAD
        $this->assertEqualsWithDelta(0.75, $c['lines'][0]['share'], 0.0001);   // 3000 of 4000 contract value
        $this->assertEqualsWithDelta(7.5, $c['lines'][0]['unit_landed'], 0.0001);
        $this->assertEqualsWithDelta(800.0, $c['brk']['goods'], 0.001);
        $this->assertEqualsWithDelta(200.0, $c['brk']['freight'], 0.001);
        $this->assertSame('production', $c['cur_step']);
        $this->assertNotNull($c['tl']['head']['eta']);
    }

    public function test_pages_open_and_staff_see_no_money(): void
    {
        $this->as('admin')->get('/shipments')->assertOk()->assertSee('TEST-B1')->assertSee('1,000.00');
        $this->as('admin')->get('/orders/1')->assertOk()->assertSee('TEST-B1')->assertSee('7.50')->assertSee('时间线');
        $staff = $this->as('operator', '{"ops":2}', false)->get('/orders/1')->assertOk()->assertSee('TEST-B1');
        $staff->assertDontSee('7.50')->assertDontSee('1,000.00')->assertDontSee('汇率（折合');
        $this->as('operator', '{"ops":2}', false)->get('/orders/1.csv')->assertForbidden();
        $this->as('partner_user')->get('/orders/1')->assertForbidden();
        $this->as('warehouse', '{"ship":2}', false)->get('/shipments')->assertForbidden();
    }

    public function test_step_dates_are_logged_and_need_write_rights(): void
    {
        $this->as('operator', '{"ops":1}', false)->post('/orders/1/step/production', ['plan_end' => '2026-11-20'])->assertForbidden();
        $this->as('operator', '{"ops":2}', false)->post('/orders/1/step/production', ['plan_end' => '2026-11-20', 'start_date' => '2026-10-04'])->assertRedirect('/orders/1#s-production');
        $c = DB::connection('company');
        $this->assertSame('2026-11-20', $c->selectOne("SELECT plan_end FROM steps WHERE `key`='production'")->plan_end);
        $this->assertSame(2, (int) $c->selectOne("SELECT COUNT(*) n FROM step_log WHERE step_key='production'")->n);
        $this->as('admin')->post('/orders/1/step/nope', [])->assertNotFound();
    }

    public function test_costs_need_the_cost_right(): void
    {
        $this->as('operator', '{"ops":2}', false)->post('/orders/1/cost', ['step_key' => 'customs', 'amount' => '50', 'currency' => 'CAD'])->assertForbidden();
        $this->as('admin')->post('/orders/1/cost', ['step_key' => 'customs', 'amount' => '50', 'currency' => 'CAD', 'label' => '关税'])->assertRedirect('/orders/1#s-customs');
        $this->assertEqualsWithDelta(1050.0, Batches::compute(Batches::get(1), false)['total'], 0.001);
        $id = DB::connection('company')->selectOne("SELECT id FROM costs WHERE step_key='customs'")->id;
        $this->as('admin')->post("/cost/$id/delete")->assertRedirect('/orders/1#s-customs');
        $this->assertNull(DB::connection('company')->selectOne("SELECT id FROM costs WHERE step_key='customs'"));
    }

    public function test_receive_puts_stock_in_and_can_set_landed_cost(): void
    {
        $this->as('admin')->post('/orders/1/receive', ['product_id' => 1, 'qty' => 40, 'setcost' => '1'])->assertRedirect('/orders/1#out');
        $c = DB::connection('company');
        $m = $c->selectOne("SELECT * FROM moves WHERE type='receive'");
        $this->assertSame(40, (int) $m->qty);
        $this->assertSame(1, (int) $m->order_id);
        $this->assertEqualsWithDelta(7.5, (float) $c->selectOne('SELECT cost FROM products WHERE id=1')->cost, 0.001);
        $this->assertSame(40, Batches::compute(Batches::get(1), false)['lines'][0]['received']);
    }

    public function test_custom_exchange_rate_and_edit_keep_fields(): void
    {
        $this->as('admin')->post('/orders/1/fx', ['mode' => 'custom', 'rate_CNY' => '0.25'])->assertRedirect('/orders/1#fx');
        $this->assertEqualsWithDelta(1200.0, Batches::compute(Batches::get(1), false)['total'], 0.001);
        $this->as('admin')->post('/orders/1/edit', ['code' => 'TEST-B1', 'supplier_id' => 1, 'contract_no' => 'PI-9', 'warehouse_id' => 1, 'order_date' => '2026-10-01', 'alloc' => 'qty'])->assertRedirect('/orders/1');
        $o = Batches::get(1);
        $this->assertSame('PI-9', $o->contract_no);
        $this->assertSame('qty', $o->alloc);
        $this->assertEqualsWithDelta(0.5, Batches::compute($o, false)['lines'][0]['share'], 0.0001);
    }

    public function test_only_admins_delete_a_batch(): void
    {
        $this->as('operator')->post('/orders/1/delete')->assertForbidden();
        $this->as('admin')->post('/orders/1/delete')->assertRedirect('/shipments');
        $this->assertNull(DB::connection('company')->selectOne('SELECT id FROM orders WHERE id=1'));
        $this->assertSame(0, (int) DB::connection('company')->selectOne('SELECT COUNT(*) n FROM costs')->n);
    }
}
