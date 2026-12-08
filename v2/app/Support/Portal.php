<?php

namespace App\Support;

/**
 * Who is using the page, as told by nginx (see PortalIdentity). One instance per request, bound in the container:
 *   app(Portal::class)->role, ->cid, ->can('ops', 2), ->fin, ->cost ...
 */
class Portal
{
    public function __construct(
        public readonly int $uid,
        public readonly ?int $cid,
        public readonly string $role,
        public readonly string $lang,
        public readonly string $name,
        public readonly array $perms,
        public readonly bool $fin,       // may see finance
        public readonly bool $cost,      // may see costs, margins, profit (staff never can)
        public readonly ?int $viewingAsFrom, // set when an admin is viewing the portal as this person
    ) {}

    public function isAdmin(): bool
    {
        return in_array($this->role, ['admin', 'super'], true);
    }

    public function isPartner(): bool
    {
        return in_array($this->role, config('portal.partner_roles'), true);
    }

    /** module rights, as in the Python portal: 0 none, 1 read, 2 write */
    public function can(string $module, int $level = 1): bool
    {
        return (int) ($this->perms[$module] ?? 0) >= $level;
    }

    /** link to a page of the new portal; keeps the /v2 prefix while a module is being previewed */
    public static function url(string $path): string
    {
        $prefix = request()->is('v2', 'v2/*') ? '/v2' : '';

        return $prefix.'/'.ltrim($path, '/');
    }

    /** translate a Python-style text with {name} placeholders: Portal::tr('{sku} 已入库', ['sku' => 'A-1']) */
    public static function tr(string $key, array $repl = []): string
    {
        $m = [];
        foreach ($repl as $k => $v) {
            $m['{'.$k.'}'] = (string) $v;
        }

        return strtr(__($key), $m);
    }
}
