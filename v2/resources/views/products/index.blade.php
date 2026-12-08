@extends('layouts.portal')
@section('title', __('产品'))
@section('ep', 'products')
@php($u = fn ($p) => \App\Support\Portal::url($p))
@php($m = fn ($v, $d = 2) => $v === null ? '—' : number_format((float) $v, $d))
@php($pc = fn ($v, $d = 1) => $v === null ? '—' : number_format($v * 100, $d).'%')
@php($q = fn ($a) => $u('products').'?'.http_build_query(array_filter($a, fn ($x) => $x !== '' && $x !== null)))
@section('body')
<div class="head"><h1>{{ __('产品') }}</h1><div class="acts">@if ($me->fin)<a class="btn ghost" href="/import">{{ __('导入数据包') }}</a>@endif<a class="btn" href="/products/new">{{ __('+ 添加产品') }}</a></div></div>
<div class="tabs"><a href="{{ $q(['by' => $by]) }}" class="{{ $brand === '' ? 'on' : '' }}">{{ __('全部品牌') }}</a>@foreach ($brands as $b)<a href="{{ $q(['brand' => $b, 'by' => $by]) }}" class="{{ $b === $brand ? 'on' : '' }}">{{ $b }}（{{ $stats[$b ?: __('未分类')]['n'] ?? 0 }}）</a>@endforeach</div>
<div class="toolbar"><input class="search" data-filter placeholder="{{ __('搜索 SKU、产品名或规格') }}" aria-label="{{ __('搜索') }}"></div>
<div class="tabs sm"><span class="muted">{{ __('分类方式：') }}</span>@foreach (['category' => '品牌 › 类别', 'supplier' => '按工厂', 'brand' => '按品牌', 'status' => '按状态'] as $k => $l)<a href="{{ $q(['by' => $k, 'brand' => $brand]) }}" class="{{ $by === $k ? 'on' : '' }}">{{ __($l) }}</a>@endforeach</div>
<div class="card"><table class="tbl small nofilter"><thead><tr><th>{{ __('分类') }}</th><th class="r">SKU</th><th class="r">{{ __('总库存') }}</th>@if ($money)<th class="r">{{ __('库存成本 CAD') }}</th>@endif<th class="r">{{ __('近 30 天售出') }}</th>@if ($money)<th class="r">{{ __('平均毛利率') }}</th><th class="r">{{ __('亏损 SKU') }}</th>@endif</tr></thead><tbody>
@foreach ($gs as $i => $g)<tr><td><a href="#g{{ $i + 1 }}"><b>{{ $g['name'] }}</b></a></td><td class="r">{{ $g['n'] }}</td><td class="r">{{ $g['stock'] }}</td>@if ($money)<td class="r">{{ $m($g['value'], 0) }}</td>@endif<td class="r">{{ $g['sold'] }}</td>@if ($money)<td class="r">{{ $pc($g['gp']) }}</td><td class="r {{ $g['loss'] ? 'neg' : '' }}">{{ $g['loss'] ?: '' }}</td>@endif</tr>@endforeach
<tr><td><b>{{ __('合计') }}</b></td><td class="r"><b>{{ count($ps) }}</b></td><td class="r"><b>{{ array_sum(array_column($gs, 'stock')) }}</b></td>@if ($money)<td class="r"><b>{{ $m(array_sum(array_column($gs, 'value')), 0) }}</b></td>@endif<td class="r"><b>{{ array_sum(array_column($gs, 'sold')) }}</b></td>@if ($money)<td></td><td class="r"><b>{{ array_sum(array_column($gs, 'loss')) ?: '' }}</b></td>@endif</tr></tbody></table></div>
@forelse ($gs as $i => $g)
<h2 id="g{{ $i + 1 }}">{{ $g['name'] }} <span class="muted sm">{{ $g['n'] }} {{ __('个 SKU') }} · {{ __('库存') }} {{ $g['stock'] }}@if ($money) · {{ __('平均毛利率') }} {{ $pc($g['gp']) }}@endif</span></h2>
<div class="card"><table class="tbl small"><thead><tr><th>SKU</th><th>{{ __('产品') }}</th><th class="mh">{{ __('状态') }}</th>@if ($money)<th class="r mh">MSRP</th><th class="r">{{ __('现价') }}</th><th class="r mh">{{ __('折扣') }}</th><th class="r">{{ __('成本+运费') }}</th><th class="r">{{ __('毛利') }}</th><th class="r">{{ __('扣佣金后') }}</th><th class="r">{{ __('批发价') }}</th>@endif<th class="r">{{ __('总仓 / FBA') }}</th><th>{{ __('提醒') }}</th></tr></thead><tbody>
@foreach ($g['items'] as $p)<tr class="click" onclick="location='/products/{{ $p->id }}'"><td><a href="/products/{{ $p->id }}"><b>{{ $p->sku }}</b></a></td><td>{{ $p->name }}@if ($p->variant)<div class="muted sm">{{ $p->variant }}</div>@endif</td>
<td class="sm">{{ isset(\App\Domain\Products::STATUS[$p->status]) ? __(\App\Domain\Products::STATUS[$p->status]) : $p->status }}</td>
@if ($money)<td class="r">{{ $m($p->msrp) }}</td><td class="r"><b>{{ $m($p->price) }}</b></td><td class="r">{{ $pc($p->disc, 0) }}</td><td class="r">{{ $m($p->landed) }}</td>
<td class="r {{ $p->gross !== null && $p->gross < 0 ? 'neg' : '' }}">{{ $m($p->gross) }}<div class="sm">{{ $pc($p->gross_pct) }}</div></td><td class="r {{ $p->net !== null && $p->net < 0 ? 'neg' : '' }}">{{ $m($p->net) }}<div class="sm">{{ $pc($p->net_pct) }}</div></td>
<td class="r">{{ $m($p->wholesale) }}</td>@endif<td class="r">{{ $p->wh }} / {{ $p->fba }}</td><td>@foreach ($p->alerts as $a)<span class="tag2 {{ $a[0] }}" title="{{ $a[1] }}">{{ __(['bad' => '亏损/倒挂', 'warn' => '注意', 'info' => '无库存'][$a[0]]) }}</span>@endforeach</td></tr>@endforeach
</tbody></table></div>
@empty<div class="card empty">{{ __('还没有产品。') }}@if ($me->fin)<a href="/import">{{ __('导入数据包') }}</a> {{ __('或') }} @endif<a href="/products/new">{{ __('手动添加') }}</a>{{ __('。') }}</div>@endforelse
@if ($money)<p class="muted sm">{{ __('毛利 = 现价 − 成本 − 运费；"扣佣金后"再减去平台佣金（默认 15%，每个产品可改）。都未扣税和广告费。') }}</p>@endif
@endsection
