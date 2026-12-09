@extends('layouts.portal')
@section('title', __('进货批次'))
@section('ep', 'shipments')
@php($F = \App\Support\Fmt::class)
@php($u = fn ($p) => \App\Support\Portal::url($p))
@php($cv = $me->cost)
@section('body')
<div class="head"><h1>{{ __('进货批次') }}</h1><div class="acts"><a class="btn" href="/orders/new">{{ __('+ 新建批次') }}</a></div></div>
<p class="muted" style="max-width:820px">{{ __('每一次从工厂订货到入仓算一个批次。一个批次可以有多个 SKU；批次的全部费用（货款、运费、关税、仓储）折成加元后，按货值或件数分摊到每个 SKU，得出这一批每个产品的落地成本。') }}</p>
<div class="kpis"><div class="kpi"><b>{{ $tot['n'] }}</b><span>{{ __('批次') }}</span></div><div class="kpi"><b>{{ $tot['qty'] }}</b><span>{{ __('件数') }}</span></div>
@if ($cv)<div class="kpi"><b>${{ $F::money($tot['goods'], 0) }}</b><span>{{ __('货款') }}</span></div><div class="kpi"><b>${{ $F::money($tot['freight'], 0) }}</b><span>{{ __('运费') }}</span></div><div class="kpi"><b>${{ $F::money($tot['duty'], 0) }}</b><span>{{ __('关税清关') }}</span></div><div class="kpi"><b>${{ $F::money($tot['total'], 0) }}</b><span>{{ __('总成本 CAD') }}</span></div>@endif</div>
@if ($ov)
<section class="card gantt ovw"><div class="ghead"><h2>{{ __('在途批次总览') }}</h2><div class="tlleg"><span><i class="la"></i>{{ __('已完成') }}</span><span><i class="lr1"></i>{{ __('进行中 / 预测') }}</span><span><i class="ll"></i>{{ __('拖慢到仓') }}</span><span><i class="lt"></i>{{ __('今天') }}</span></div></div>
<p class="ghint">{{ __('← 左右滑动看完整时间线，点色条看详情 →') }}</p><div class="gbox"><div class="gmonths"><span class="gl"></span><div class="gtrack">@foreach ($ov['months'] as $m)<b style="left:{{ round($m['l'], 2) }}%;width:{{ round($m['w'], 2) }}%">{{ $m['w'] >= 9 ? $m['label'] : substr($m['label'], 5) }}</b>@endforeach</div></div>
@foreach ($ov['rows'] as $r)<div class="grow g1"><a class="gl" href="{{ $u('orders/'.$r['o']->id) }}"><span class="gname"><b>{{ $r['o']->code }}</b><br><span class="muted sm">{{ $r['cur'] ?? '' }}</span></span>@if ($r['slip'] && $r['slip'] > 0)<span class="gslip bad">+{{ $r['slip'] }}{{ __('天') }}</span>@endif</a>
<div class="gtrack">@foreach ($r['segs'] as $s)<i class="oseg {{ $s['st'] }} {{ $s['late'] ? 'late' : '' }}" style="left:{{ round($s['l'], 2) }}%;width:{{ round($s['w'], 2) }}%" data-tip="{{ $r['o']->code }} · {{ $s['tip'] }}"></i>@endforeach
@if ($r['pe'] !== null)<span class="oeta" style="left:{{ round($r['pe'], 2) }}%" data-tip="{{ __('预计到仓') }} {{ $r['eta'] }}@if ($r['eta80'])&#10;{{ \App\Support\Portal::tr('80% 把握在 {d} 前', ['d' => $r['eta80']]) }}@endif">{{ substr($r['eta'], 5) }}</span>@endif<i class="gtoday" style="left:{{ round($ov['today'], 2) }}%"></i></div></div>@endforeach</div>
@if ($ov['cover'])<h3 class="ovh">{{ __('库存能不能撑到下一批') }}</h3><table class="tbl small"><thead><tr><th>SKU</th><th class="r">{{ __('现有') }}</th><th class="r">{{ __('日均销量') }}</th><th>{{ __('预计卖完') }}</th><th>{{ __('下一批') }}</th><th>{{ __('到仓') }}</th><th>{{ __('结论') }}</th></tr></thead><tbody>
@foreach ($ov['cover'] as $x)<tr><td><b>{{ $x['sku'] }}</b><div class="muted sm">{{ $x['name'] }}</div></td><td class="r">{{ $x['stock'] }}</td><td class="r">{{ $x['daily'] }}</td><td>{{ $x['runout'] ?? '—' }}</td><td><a href="{{ $u('orders/'.$x['oid']) }}">{{ $x['code'] }}</a></td><td>{{ $x['eta'] }}</td>
<td>@if ($x['ok'])<span class="tag2 ok">{{ __('✅ 够') }}</span>@else<span class="tag2 bad">{{ \App\Support\Portal::tr('断货 {n} 天', ['n' => $x['gap']]) }}</span> <span class="muted sm">{{ \App\Support\Portal::tr('建议先空运约 {n} 件', ['n' => $x['air']]) }}</span>@endif</td></tr>@endforeach</tbody></table>@endif
<div id="gtip" class="gtip" hidden></div></section>
@endif
<div class="card tscroll"><table class="tbl small shtbl"><thead><tr><th>{{ __('批次') }}</th><th>{{ __('工厂') }}</th><th class="mh">{{ __('货代') }}</th><th>{{ __('当前步骤') }}</th><th class="r">SKU</th><th class="r">{{ __('件数') }}</th>
@if ($cv)<th class="r">{{ __('货款') }}</th><th class="r">{{ __('运费') }}</th><th class="r">{{ __('关税清关') }}</th><th class="r mh">{{ __('仓储') }}</th><th class="r">{{ __('总成本') }}</th><th class="r">{{ __('单件') }}</th><th class="r mh">{{ __('运费占比') }}</th>@endif<th class="r">{{ __('天数') }}</th></tr></thead><tbody>
@forelse ($comps as $c)@php($o = $c['order'])@php($s = \App\Domain\Batches::statusLabel($c))
<tr class="click" onclick="location='{{ $u('orders/'.$o->id) }}'"><td><a href="{{ $u('orders/'.$o->id) }}"><b>{{ $o->code }}</b></a><div class="muted sm">{{ $o->order_date }}</div></td>
<td>{{ $pn[$o->supplier_id] ?? $o->supplier }}</td><td>{{ $pn[$o->forwarder_id] ?? '' }}</td><td><span class="pill {{ $s[1] }}">{{ $s[0] }}</span></td><td class="r">{{ count($c['lines']) ?: '—' }}</td><td class="r">{{ $c['qty'] }}</td>
@if ($cv)@foreach (['goods', 'freight', 'duty', 'storage'] as $k)<td class="r">{{ $F::money($c['brk'][$k]) }}@if ($c['orig'][$k])<div class="muted sm">{{ $F::orig($c['orig'][$k]) }}</div>@endif</td>@endforeach
<td class="r"><b>{{ $F::money($c['total']) }}</b>@if ($c['missing']) ⚠@endif @if ($c['orig']['total'])<div class="muted sm">{{ $F::orig($c['orig']['total']) }}</div>@endif</td><td class="r">{{ $F::money($c['unit']) }}</td>
<td class="r">{{ $c['total'] ? $F::pct($c['brk']['freight'] / $c['total'], 0) : '—' }}</td>@endif<td class="r">{{ $c['lead_days'] ?? $c['transit_days'] }}</td></tr>
@empty<tr><td colspan="14" class="empty">{{ __('还没有批次。') }}<a href="/orders/new">{{ __('新建第一个批次') }}</a>{{ __('。') }}</td></tr>@endforelse</tbody></table></div>
@if ($cv)<p class="muted sm">{{ __('货款 = 订货和生产两步的费用；运费 = 装柜、海运、内陆转运；关税清关 = 到港清关；仓储 = 仓库步骤。全部按各批次自己的汇率设置折成加元。') }}</p>@endif
@endsection
