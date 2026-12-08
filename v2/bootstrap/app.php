<?php

use Illuminate\Foundation\Application;
use Illuminate\Foundation\Configuration\Exceptions;
use Illuminate\Foundation\Configuration\Middleware;
use Illuminate\Http\Request;

return Application::configure(basePath: dirname(__DIR__))
    ->withRouting(
        web: __DIR__.'/../routes/web.php',
        commands: __DIR__.'/../routes/console.php',
    )
    ->withMiddleware(function (Middleware $middleware): void {
        // who is signed in, from nginx (see app/Http/Middleware/PortalIdentity.php)
        $middleware->alias(['portal' => \App\Http\Middleware\PortalIdentity::class, 'audit' => \App\Http\Middleware\AuditLog::class]);
        // the portal's forms send the anti-forgery token as _csrf
        $middleware->web(prepend: [\App\Http\Middleware\LegacyCsrfField::class]);
        // the Python portal's cookies (session, lang) are not Laravel's: leave them as they are
        $middleware->encryptCookies(except: ['session', 'lang', 'dv']);
    })
    ->withExceptions(function (Exceptions $exceptions): void {
        $exceptions->shouldRenderJsonWhen(
            fn (Request $request) => $request->is('api', 'api/*') || $request->expectsJson(),
        );
    })->create();
