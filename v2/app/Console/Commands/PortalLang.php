<?php

namespace App\Console\Commands;

use Illuminate\Console\Command;

/**
 * Builds lang/en.json and lang/fr.json from the Python portal's i18n.json, so both portals share one set of
 * translations. Keys are the Chinese text, exactly as written in the pages: __('文档中心') -> "Document centre".
 * Run after every deploy (deploy/v2-deploy.sh does it).
 */
class PortalLang extends Command
{
    protected $signature = 'portal:lang';

    protected $description = 'Build lang/en.json and lang/fr.json from the shared i18n.json';

    public function handle(): int
    {
        $src = config('portal.i18n_file');
        $all = json_decode((string) @file_get_contents($src), true);
        if (! is_array($all)) {
            $this->error("Cannot read $src");

            return self::FAILURE;
        }
        @mkdir(lang_path(), 0775, true);
        foreach (['en', 'fr'] as $lg) {
            $out = [];
            foreach ($all as $zh => $t) {
                if (is_array($t) && ! empty($t[$lg])) {
                    $out[$zh] = str_replace("'", '’', $t[$lg]);   // same as the Python portal
                }
            }
            file_put_contents(lang_path("$lg.json"), json_encode($out, JSON_UNESCAPED_UNICODE | JSON_PRETTY_PRINT));
            $this->info(sprintf('%s: %d strings', $lg, count($out)));
        }

        return self::SUCCESS;
    }
}
