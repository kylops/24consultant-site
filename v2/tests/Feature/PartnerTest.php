<?php

namespace Tests\Feature;

use Illuminate\Support\Facades\DB;
use Illuminate\Support\Facades\Http;
use Tests\TestCase;

class PartnerTest extends TestCase
{
    private const TABLES = ['partners', 'products', 'orders', 'moves'];

    protected function setUp(): void
    {
        parent::setUp();
        Http::fake(['*/_bridge/shell*' => Http::response('<html><title><!--V2-TITLE--></title><body>MENU<!--V2-BODY-->FOOT</body></html>')]);
        config(['portal.db_prefix' => 'portal_t_']);
        $root = DB::connection('master');
        foreach (['master' => ['activity_log', 'users'], 'c1' => self::TABLES] as $db => $tables) {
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
        $c->insert("INSERT INTO partners(id,name,type,contact) VALUES(1,'测试工厂','supplier','Li'),(2,'测试经销商','distributor',NULL)");
        $c->insert("INSERT INTO products(id,sku,name,supplier_id) VALUES(1,'T-1','测试产品',1)");
        $c->insert("INSERT INTO orders(id,code,supplier_id,forwarder_id) VALUES(1,'B1',1,1)");
        $c->insert("INSERT INTO moves(product_id,date,type,qty,partner_id) VALUES(1,'2026-12-01','sale',7,2)");
        DB::connection('master')->insert("INSERT INTO users(id,username,role,partner_id,company_id) VALUES(50,'dist.test@example.com','partner_user',2,1)");
    }

    private function as(string $role, string $perm = '{"inv":2}'): static
    {
        return $this->withServerVariables(['PORTAL_UID' => '7', 'PORTAL_CID' => '1', 'PORTAL_ROLE' => $role, 'PORTAL_LANG' => 'zh', 'PORTAL_NAME' => 'T',
            'PORTAL_PERMS' => rawurlencode($perm), 'PORTAL_FIN' => '0', 'PORTAL_COST' => '0']);
    }

    public function test_list_shows_counts_and_filters_by_type(): void
    {
        $this->as('operator', '{"inv":1}')->get('/partners')->assertOk()->assertSee('测试工厂')->assertSee('测试经销商')->assertDontSee('添加伙伴</h2>', false);
        $this->as('operator')->get('/partners?t=distributor')->assertOk()->assertSee('测试经销商')->assertDontSee('测试工厂');
    }

    public function test_batch_counts_once_when_factory_is_also_forwarder(): void
    {
        $st = \App\Domain\Partners::stats();
        $this->assertSame(1, $st[1]['orders']);
        $this->assertSame(1, $st[1]['products']);
        $this->assertSame(7, $st[2]['bought']);
    }

    public function test_partner_sign_ins_cannot_open_it(): void
    {
        $this->as('partner_user')->get('/partners')->assertForbidden();
    }

    public function test_add_and_edit_need_write_rights(): void
    {
        $this->as('operator', '{"inv":1}')->post('/partners', ['name' => 'X'])->assertForbidden();
        $this->as('operator')->post('/partners', ['name' => '测试货代', 'type' => 'forwarder'])->assertRedirect('/partners?t=forwarder');
        $this->assertSame('forwarder', DB::connection('company')->selectOne("SELECT type FROM partners WHERE name='测试货代'")->type);
        $this->as('operator')->post('/partners', ['id' => 1, 'name' => '测试工厂2', 'type' => 'bogus'])->assertRedirect('/partners/1');
        $this->assertSame('supplier', DB::connection('company')->selectOne('SELECT type FROM partners WHERE id=1')->type);
        $this->as('operator')->post('/partners', ['name' => ' '])->assertRedirect();
        $this->assertEquals(3, DB::connection('company')->selectOne('SELECT COUNT(*) n FROM partners')->n);
    }

    public function test_delete_is_for_admins_and_keeps_linked_records(): void
    {
        $this->as('operator')->post('/partners', ['act' => 'delete', 'id' => 2])->assertForbidden();
        $this->as('admin')->post('/partners', ['act' => 'delete', 'id' => 2])->assertRedirect('/partners');
        $c = DB::connection('company');
        $this->assertNull($c->selectOne('SELECT id FROM partners WHERE id=2'));
        $this->assertNull($c->selectOne('SELECT partner_id FROM moves')->partner_id);
        $this->assertNull(DB::connection('master')->selectOne('SELECT partner_id FROM users WHERE id=50')->partner_id);
    }
}
