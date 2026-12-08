<?php

namespace Tests\Feature;

use Illuminate\Support\Facades\Http;
use Tests\TestCase;

class DocsTest extends TestCase
{
    protected function setUp(): void
    {
        parent::setUp();
        // the page frame normally comes from the Python portal
        Http::fake(['*/_bridge/shell*' => Http::response('<html><title><!--V2-TITLE--></title><body>MENU<!--V2-BODY-->FOOT</body></html>')]);
    }

    private function as(string $role, string $lang = 'zh'): static
    {
        return $this->withServerVariables([
            'PORTAL_UID' => '7', 'PORTAL_CID' => '1', 'PORTAL_ROLE' => $role, 'PORTAL_LANG' => $lang,
            'PORTAL_NAME' => 'Test', 'PORTAL_PERMS' => rawurlencode('{"ops":2}'), 'PORTAL_FIN' => '0', 'PORTAL_COST' => '0',
        ]);
    }

    public function test_refused_without_identity_from_nginx(): void
    {
        $this->get('/docs')->assertForbidden();
    }

    public function test_buyer_sees_only_the_buyer_guide_inside_the_portal_frame(): void
    {
        $r = $this->as('buyer')->get('/docs')->assertOk();
        $r->assertSee('MENU', false)->assertSee('FOOT', false)->assertSee('采购与物流专员使用指南')->assertDontSee('安全事件应急预案');
    }

    public function test_admin_sees_every_document(): void
    {
        $this->as('admin')->get('/docs')->assertOk()->assertSee('采购与物流专员使用指南')->assertSee('安全事件应急预案');
    }

    public function test_english_page(): void
    {
        $this->artisan('portal:lang')->assertSuccessful();
        $this->as('executive', 'en')->get('/docs')->assertOk()->assertSee('Document')->assertDontSee('文档中心');
    }

    public function test_pdf_inline_and_download_with_a_readable_name(): void
    {
        $this->as('buyer')->get('/docs/buyer/en')->assertOk()->assertHeader('Content-Type', 'application/pdf');
        $r = $this->as('buyer')->get('/docs/buyer/fr?dl=1')->assertOk();
        $this->assertStringContainsString('attachment', $r->headers->get('Content-Disposition'));
    }

    public function test_cannot_open_a_document_of_another_role(): void
    {
        $this->as('buyer')->get('/docs/incident/zh')->assertNotFound();
        $this->as('buyer')->get('/docs/../../.env/zh')->assertNotFound();
    }

    public function test_preview_under_v2_is_super_admin_only(): void
    {
        $this->as('admin')->get('/v2/docs')->assertNotFound();
        $this->as('super')->get('/v2/docs')->assertOk()->assertSee('/v2/docs/buyer/zh', false);
    }
}
