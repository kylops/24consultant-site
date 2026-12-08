<?php

namespace App\Http\Controllers;

use App\Domain\Products;
use App\Support\Portal;
use Illuminate\Http\Request;

/**
 * Product list (/products). Everyone in the company may open it; prices, costs and margins only appear for people who
 * may see finance and costs (staff never do). Adding and editing a product is still the Python page /products/{id}
 * until batches are moved (the product page shows each batch's landed cost).
 */
class ProductController extends Controller
{
    public function index(Request $r, Portal $me)
    {
        abort_if($me->isPartner(), 403);
        $money = $me->fin && $me->cost;
        $brand = (string) $r->query('brand', '');
        $by = in_array($r->query('by'), ['category', 'supplier', 'brand', 'status'], true) ? $r->query('by') : 'category';
        $ps = Products::all($brand, $money);

        return view('products.index', ['me' => $me, 'money' => $money, 'ps' => $ps, 'gs' => Products::groups($ps, $by), 'by' => $by,
            'brand' => $brand, 'brands' => Products::brands(), 'stats' => Products::brandStats($brand === '' ? $ps : Products::all(null, $money))]);
    }
}
