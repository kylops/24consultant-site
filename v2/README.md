# 24 Portal — new version (Laravel)

portal.24consultant.ca is being rewritten module by module from Python (Flask, in the folder above) to Laravel
(this folder). Both run on the same server, share one MariaDB and one sign-in, and nginx decides which one
answers each address. A module is switched over by adding one line to `../deploy/nginx-v2.conf`, and switched
back by removing it.

## How a request flows

1. The browser asks for, say, `/docs`.
2. nginx (`/etc/nginx/snippets/portal-v2.conf`, from `../deploy/nginx-v2.conf`) first asks the Python portal
   `/_bridge/whoami` (`../bridge.py`) who this is. That check runs every normal rule: signed in, 2-step
   verification done, password not expired, staff (not a partner).
   - If a rule fails, the answer is 401 with where to go, and nginx redirects there (`@v2_signin`).
   - Otherwise nginx passes the person's id, company, role, language and rights to PHP as server variables
     `PORTAL_UID`, `PORTAL_CID`, `PORTAL_ROLE`, `PORTAL_LANG`, `PORTAL_PERMS`, `PORTAL_FIN`, `PORTAL_COST`
     (`../deploy/nginx-v2-php.conf`). A browser cannot set these.
3. `App\Http\Middleware\PortalIdentity` reads them into `App\Support\Portal` (inject `Portal $me` in a
   controller), sets the language and points the `company` connection at that company's database.
4. The page uses `layouts.portal`, which wraps it in the same frame as the old pages (menu, top bar, company
   switcher, languages). The frame comes from `/_bridge/shell` on the Python portal (`App\Support\Shell`), so the
   menu, rights and translations exist in one place until every module has moved.

## Databases (MariaDB, shared with the Python portal)

| connection | database | holds |
|---|---|---|
| `master` (default) | `portal_master` | people (`users`), companies, memberships, to-dos, settings, activity log |
| `company` | `portal_c<company id>` | everything else: products, batches, stock moves, payments, warehouses… |

The tables were made by the Python portal. Laravel has no migrations of its own yet. Any change to a table must
keep working for both portals until the module that owns it has moved.

## Rights (same rules as the Python portal)

- `role`: `super`, `admin`, `executive`, `finance`, `operator`, `buyer`, `partner_admin`, `partner_user`.
- `$me->can('ops', 2)`: module rights, where 0 means none, 1 read and 2 write. Modules: `ops`, `inv`, `cost`, `fin`, `amz`, `users`.
- `$me->cost`: may see costs, margins and profit. **Staff (operators) never can.** Hide every cost figure when this is false.
- `$me->fin`: may see finance.

## Translations

Pages are written in Chinese with `__('中文')`. `php artisan portal:lang` builds `lang/en.json` and
`lang/fr.json` from `../i18n.json`, which both portals share. Add new texts to `../i18n.json` with `en` and `fr`.
E-mails go out in the recipient's language (`users.lang`). E-mails triggered by a web form go out in the
language of the page where the form was filled in.

## Deploy

```
sudo git -C /opt/24portal/app pull origin portal
sudo bash /opt/24portal/app/deploy/v2-setup.sh       # composer, translations, tests, caches, nginx
```

To preview a module before switching it over, open `/v2/<address>`. This works for super admins only.

## Tests

`php artisan test`. The tests fake the identity (server variables) and the page frame (`Http::fake`), so
they need neither nginx nor the Python portal.

## Modules moved so far

| address | controller | moved |
|---|---|---|
| `/docs` (document centre) | `DocsController` | 2026-12 |
