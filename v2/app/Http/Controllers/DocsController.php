<?php

namespace App\Http\Controllers;

use App\Support\Portal;
use Illuminate\Http\Request;
use Symfony\Component\HttpFoundation\BinaryFileResponse;

/**
 * Document centre: user guides and reference documents, each in Chinese, English and French.
 * Admins see every document; everyone else sees the ones for their role.
 * (Sending a guide to a colleague by e-mail stays on the Users page of the Python portal for now.)
 */
class DocsController extends Controller
{
    /** documents this person may see */
    public static function visible(Portal $me): array
    {
        $docs = config('portal.docs');

        return $me->isAdmin() ? $docs : array_values(array_filter($docs, fn ($d) => in_array($me->role, $d['roles'], true)));
    }

    public function index(Portal $me)
    {
        return view('docs.index', ['docs' => self::visible($me), 'langs' => config('portal.langs'), 'me' => $me]);
    }

    public function file(Request $request, Portal $me, string $key, string $lang): BinaryFileResponse
    {
        $doc = collect(self::visible($me))->firstWhere('key', $key);
        abort_unless($doc && isset($doc['files'][$lang]), 404);

        [$file, $niceName] = $doc['files'][$lang];
        $path = realpath(config('portal.docs_dir').'/'.$file);
        abort_unless($path && str_starts_with($path, realpath(config('portal.docs_dir'))), 404);

        $disposition = $request->query('dl') === '1' ? 'attachment' : 'inline';

        return response()->file($path, ['Content-Type' => 'application/pdf'])
            ->setContentDisposition($disposition, $niceName, 'document.pdf');
    }
}
