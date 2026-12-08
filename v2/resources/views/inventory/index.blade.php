@extends('layouts.portal')
@section('title', __('库存'))
@section('ep', 'inventory')
@php($u = fn ($p) => \App\Support\Portal::url($p))
@php($act = $u('inventory').($brand !== '' ? '?brand='.urlencode($brand) : ''))
@php($ck = '<input type="hidden" name="_csrf" value="'.csrf_token().'">')
@php($psel = function () use ($allp) {
    $o = '<select name="product_id" data-combo data-ph="'.e(__('输入 SKU 或名称搜索')).'" data-none="'.e(__('没有匹配的产品')).'" required><option value="">'.e(__('选择产品 SKU')).'</option>';
    foreach ($allp as $p) { $o .= '<option value="'.$p->id.'">'.e($p->sku.' · '.$p->name.($p->variant ? ' · '.$p->variant : '')).'</option>'; }
    return $o.'</select>';
})
@php($wsel = function () use ($wlocs) {
    if (count($wlocs) < 2) return '';
    $o = '<select name="wloc" aria-label="'.e(__('仓库')).'">';
    foreach ($wlocs as [$k, $l]) { $o .= '<option value="'.e($k).'">'.e($l).'</option>'; }
    return $o.'</select>';
})
@section('body')
<div class="head"><h1>{{ __('总库存') }}</h1><div class="acts"><a class="btn ghost" href="/warehouses#transfer">{{ __('仓库间调拨') }}</a>@unless ($ro)<a class="btn ghost" href="#op-to_fba">{{ __('发往 FBA') }}</a><a class="btn" href="#op-sale">{{ __('记录售出') }}</a>@endunless</div></div>
<p class="muted" style="max-width:820px">{{ __('这里是所有货的总账。总库存 = 本地总仓 + 亚马逊 FBA。发往 FBA 只是换位置，总库存不变；任何渠道卖出才会减少。') }}</p>
<div class="kpis"><div class="kpi"><b>{{ $tot['all'] }}</b><span>{{ __('总库存（件）') }}</span></div><div class="kpi"><b>{{ $tot['wh'] }}</b><span>{{ __('本地总仓') }}</span></div><div class="kpi"><b>{{ $tot['fba'] }}</b><span>{{ __('亚马逊 FBA') }}</span></div><div class="kpi"><b>{{ $tot['sold'] }}</b><span>{{ __('近 30 天售出') }}</span></div>@if ($me->cost)<div class="kpi"><b>${{ number_format($tot['value']) }}</b><span>{{ __('库存成本价值 CAD') }}</span></div>@endif</div>
<div class="toolbar"><input class="search" data-filter placeholder="{{ __('搜索 SKU 或产品名') }}" aria-label="{{ __('搜索') }}"></div>
<div class="tabs"><a href="{{ $u('inventory') }}" class="{{ $brand === '' ? 'on' : '' }}">{{ __('全部') }}</a>@foreach ($brands as $b)<a href="{{ $u('inventory') }}?brand={{ urlencode($b) }}" class="{{ $b === $brand ? 'on' : '' }}">{{ $b }}</a>@endforeach</div>
<div class="card"><table class="tbl small"><thead><tr><th>SKU</th><th>{{ __('产品') }}</th><th class="r">{{ __('本地总仓') }}</th><th class="r">{{ __('亚马逊 FBA') }}</th><th class="r">{{ __('总库存') }}</th><th class="r">{{ __('近 30 天售出') }}</th><th class="r mh">{{ __('可卖天数') }}</th><th class="r mh">{{ __('补货点') }}</th><th></th></tr></thead><tbody>
@forelse ($ps as $p)<tr><td><a href="/products/{{ $p->id }}"><b>{{ $p->sku }}</b></a></td><td>{{ $p->name }}@if ($p->variant)<div class="muted sm">{{ $p->variant }}</div>@endif</td><td class="r">{{ $p->wh }}</td><td class="r">{{ $p->fba }}</td><td class="r"><b>{{ $p->stock }}</b></td><td class="r">{{ $p->sold30 }}</td>
<td class="r">{{ $p->sold30 ? (int) round($p->stock * 30 / $p->sold30) : '—' }}</td><td class="r">{{ $p->reorder_point ?? '—' }}</td>
<td>@if ($p->reorder_point !== null && $p->stock <= $p->reorder_point && $p->status === 'active')<span class="tag2 warn">{{ __('该补货') }}</span>@elseif ($p->stock == 0 && $p->status === 'active')<span class="tag2 info">{{ __('无库存') }}</span>@endif</td></tr>
@empty<tr><td colspan="9" class="empty">{{ __('还没有产品。先到') }}<a href="{{ $u('products') }}">{{ __('产品') }}</a>{{ __('页添加或导入。') }}</td></tr>@endforelse
</tbody></table></div>
@if ($allp)
@unless ($ro)
<h2>{{ __('库存操作') }}</h2><div class="ops">
<form method="post" action="{{ $act }}" class="card form op" id="op-to_fba">{!! $ck !!}<input type="hidden" name="act" value="to_fba"><h3>{{ __('发往 FBA') }}</h3><p class="muted sm">{{ __('本地总仓 → FBA，总库存不变') }}</p>{!! $psel() !!}{!! $wsel() !!}<input name="qty" inputmode="numeric" placeholder="{{ __('数量') }}" required><input type="date" name="date" value="{{ $today }}"><input name="ref" placeholder="{{ __('FBA 货件编号（可选）') }}"><button class="btn sm">{{ __('发往 FBA') }}</button></form>
<form method="post" action="{{ $act }}" class="card form op" id="op-fba_sync">{!! $ck !!}<input type="hidden" name="act" value="fba_sync"><h3>{{ __('同步 FBA 库存') }}</h3><p class="muted sm">{{ __('填亚马逊后台现在的可售数量，差额自动记为 FBA 售出') }}</p>{!! $psel() !!}<input name="qty" inputmode="numeric" placeholder="{{ __('后台现在的 FBA 数量') }}" required><input type="date" name="date" value="{{ $today }}"><button class="btn sm">{{ __('同步') }}</button></form>
<form method="post" action="{{ $act }}" class="card form op" id="op-sale">{!! $ck !!}<input type="hidden" name="act" value="sale"><h3>{{ __('售出 / 出货') }}</h3><p class="muted sm">{{ __('FBA 渠道从 FBA 扣，其他渠道从本地总仓扣') }}</p>{!! $psel() !!}{!! $wsel() !!}<select name="channel">@foreach (\App\Domain\Products::CHANNELS as $k => $l)<option value="{{ $k }}" @selected($k === 'amazon_fbm')>{{ __($l) }}</option>@endforeach</select><input name="qty" inputmode="numeric" placeholder="{{ __('数量') }}" required><input type="date" name="date" value="{{ $today }}">@if ($buyers)<select name="partner_id"><option value="">{{ __('经销商 / 客户（可选）') }}</option>@foreach ($buyers as $b)<option value="{{ $b->id }}">{{ $b->name }}</option>@endforeach</select>@endif<input name="ref" placeholder="{{ __('订单号') }}">@if ($me->fin)<input name="price" inputmode="decimal" placeholder="{{ __('成交单价 CAD（可选）') }}">@endif<button class="btn sm">{{ __('记录售出') }}</button></form>
<form method="post" action="{{ $act }}" class="card form op" id="op-receive">{!! $ck !!}<input type="hidden" name="act" value="receive"><h3>{{ __('入库') }}</h3><p class="muted sm">{{ __('到货进本地总仓（进货订单也可在订单页入库）') }}</p>{!! $psel() !!}{!! $wsel() !!}<input name="qty" inputmode="numeric" placeholder="{{ __('数量') }}" required><input type="date" name="date" value="{{ $today }}"><input name="ref" placeholder="{{ __('来源 / 订单号（可选）') }}"><button class="btn sm">{{ __('入库') }}</button></form>
<form method="post" action="{{ $act }}" class="card form op" id="op-adjust">{!! $ck !!}<input type="hidden" name="act" value="adjust"><h3>{{ __('盘点调整') }}</h3><p class="muted sm">{{ __('损坏、退货、点数不符；减少填负数') }}</p>{!! $psel() !!}<select name="loc">@foreach ($locn as $k => $l)<option value="{{ $k }}">{{ $l }}</option>@endforeach</select><input name="qty" placeholder="{{ __('数量（如 -2 或 5）') }}" required><input name="notes" placeholder="{{ __('原因') }}"><button class="btn sm">{{ __('调整') }}</button></form>
<form method="post" action="{{ $act }}" class="card form op" id="op-from_fba">{!! $ck !!}<input type="hidden" name="act" value="from_fba"><h3>{{ __('FBA 退回总仓') }}</h3><p class="muted sm">{{ __('FBA → 本地总仓（移除订单），总库存不变') }}</p>{!! $psel() !!}{!! $wsel() !!}<input name="qty" inputmode="numeric" placeholder="{{ __('数量') }}" required><input type="date" name="date" value="{{ $today }}"><button class="btn sm">{{ __('退回') }}</button></form></div>
@endunless
<h2>{{ __('最近的库存流水') }}</h2><div class="card"><table class="tbl small nofilter"><thead><tr><th>{{ __('日期') }}</th><th>SKU</th><th>{{ __('类型') }}</th><th class="mh">{{ __('从') }}</th><th class="mh">{{ __('到') }}</th><th class="r">{{ __('数量') }}</th><th>{{ __('渠道') }}</th><th>{{ __('单号 / 备注') }}</th><th></th></tr></thead><tbody>
@forelse ($log as $mv)<tr><td>{{ $mv->date }}</td><td>{{ $mv->sku }}</td><td>{{ isset(\App\Domain\Products::MTYPE[$mv->type]) ? __(\App\Domain\Products::MTYPE[$mv->type]) : $mv->type }}</td><td>{{ $locn[$mv->from_loc] ?? '' }}</td><td>{{ $locn[$mv->to_loc] ?? '' }}</td><td class="r">{{ $mv->qty }}</td><td>{{ isset(\App\Domain\Products::CHANNELS[$mv->channel]) ? __(\App\Domain\Products::CHANNELS[$mv->channel]) : '' }}</td><td>{{ $mv->ref }} {{ $mv->notes ? __($mv->notes) : '' }}</td>
<td>@unless ($ro)<form method="post" action="{{ $act }}" class="inl" onsubmit="return confirm({{ \Illuminate\Support\Js::from(__('撤销这条流水？库存会按撤销后重新计算。')) }})">{!! $ck !!}<input type="hidden" name="id" value="{{ $mv->id }}"><button name="act" value="delete" class="lnk red">{{ __('撤销') }}</button></form>@endunless</td></tr>
@empty<tr><td colspan="9" class="empty">{{ __('还没有库存流水。') }}</td></tr>@endforelse
</tbody></table></div>
@endif
@endsection
