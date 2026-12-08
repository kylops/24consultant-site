<?php

namespace App\Http\Middleware;

use Closure;
use Illuminate\Http\Request;
use Symfony\Component\HttpFoundation\Response;

/**
 * The portal's forms and scripts send the anti-forgery token as "_csrf" (the Python portal's name).
 * Laravel checks "_token". Copy it across so the same forms and scripts work on both portals.
 */
class LegacyCsrfField
{
    public function handle(Request $request, Closure $next): Response
    {
        if (! $request->has('_token') && $request->has('_csrf')) {
            $request->merge(['_token' => $request->input('_csrf')]);
        }

        return $next($request);
    }
}
