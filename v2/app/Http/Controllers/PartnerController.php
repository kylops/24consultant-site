<?php

namespace App\Http\Controllers;

use App\Domain\Partners;
use App\Support\Portal;
use Illuminate\Http\Request;

/**
 * Partner list (/partners): everyone in the company may look; adding or editing needs write rights on
 * inventory ('inv'); deleting is for admins. Distributor / partner sign-ins never reach it.
 * The partner page itself (/partners/{id}) is still the Python portal until batches are moved (it shows batch costs).
 */
class PartnerController extends Controller
{
    public function index(Request $r, Portal $me)
    {
        abort_if($me->isPartner(), 403);
        $t = (string) $r->query('t', '');
        $t = isset(Partners::TYPES[$t]) ? $t : '';

        return view('partners.index', ['me' => $me, 'rows' => Partners::list($t), 'stats' => Partners::stats(), 't' => $t,
            'types' => Partners::TYPES, 'ro' => ! $me->can('inv', 2)]);
    }

    public function post(Request $r, Portal $me)
    {
        abort_if($me->isPartner() || ! $me->can('inv', 2), 403);
        $id = ctype_digit((string) $r->input('id')) ? (int) $r->input('id') : null;
        if ($r->input('act') === 'delete' && $id) {
            abort_unless($me->isAdmin(), 403);
            Partners::delete($id, (int) $me->cid);

            return redirect(Portal::url('partners'))->with('flash', __('已删除。'));
        }
        if (trim((string) $r->input('name')) === '') {
            return redirect(Portal::url('partners').'#add')->with('flash', __('请填写名称。'));
        }
        if ($id) {
            abort_unless(Partners::db()->selectOne('SELECT 1 x FROM partners WHERE id=?', [$id]), 404);
            Partners::save($r->all(), $id);

            return redirect('/partners/'.$id);   // partner page: still the Python portal
        }
        Partners::save($r->all());

        return redirect(Portal::url('partners').'?t='.urlencode((string) $r->input('type')));
    }
}
