@extends('layouts.portal')
@section('title', __('伙伴'))
@section('ep', 'partners')
@php($u = fn ($p) => \App\Support\Portal::url($p))
@section('body')
<div class="head"><h1>{{ __('伙伴') }}</h1>@unless ($ro)<a class="btn" href="#add">{{ __('+ 添加伙伴') }}</a>@endunless</div>
<p class="muted" style="max-width:820px">{{ __('每个伙伴一个档案。工厂下面挂它供应的产品和进货批次，货代下面挂它运过的批次，经销商和客户下面挂他们买过的产品和数量。') }}</p>
<div class="toolbar"><input class="search" data-filter placeholder="{{ __('搜索名称、联系人、邮箱') }}" aria-label="{{ __('搜索') }}"></div>
<div class="tabs"><a href="{{ $u('partners') }}" class="{{ $t === '' ? 'on' : '' }}">{{ __('全部') }}</a>@foreach ($types as $k => $l)<a href="{{ $u('partners') }}?t={{ $k }}" class="{{ $t === $k ? 'on' : '' }}">{{ __($l) }}</a>@endforeach</div>
<div class="card"><table class="tbl small"><thead><tr><th>{{ __('名称') }}</th><th>{{ __('类型') }}</th><th>{{ __('联系人') }}</th><th>{{ __('邮箱 / 电话') }}</th><th>{{ __('国家') }}</th><th class="r">{{ __('产品') }}</th><th class="r">{{ __('批次') }}</th><th class="r">{{ __('已买（件）') }}</th></tr></thead><tbody>
@forelse ($rows as $r)@php($s = $stats[$r->id] ?? [])
<tr class="click" onclick="location='/partners/{{ $r->id }}'"><td><a href="/partners/{{ $r->id }}"><b>{{ $r->name }}</b></a></td><td>{{ isset($types[$r->type]) ? __($types[$r->type]) : $r->type }}</td><td>{{ $r->contact }}</td><td class="sm">{{ $r->email }}<br>{{ $r->phone }}</td><td>{{ $r->country }}</td>
<td class="r">{{ ($s['products'] ?? 0) ?: '' }}</td><td class="r">{{ ($s['orders'] ?? 0) ?: '' }}</td><td class="r">{{ ($s['bought'] ?? 0) ?: '' }}</td></tr>
@empty<tr><td colspan="8" class="empty">{{ __('还没有伙伴。在下面添加第一个工厂或经销商。') }}</td></tr>@endforelse
</tbody></table></div>
@unless ($ro)
<h2 id="add">{{ __('添加伙伴') }}</h2><form method="post" action="{{ $u('partners') }}" class="card form grid3"><input type="hidden" name="_csrf" value="{{ csrf_token() }}">
<label>{{ __('名称') }}<input name="name" required></label><label>{{ __('类型') }}<select name="type">@foreach ($types as $k => $l)<option value="{{ $k }}" @selected($k === ($t ?: 'supplier'))>{{ __($l) }}</option>@endforeach</select></label>
<label>{{ __('联系人') }}<input name="contact"></label><label>{{ __('邮箱') }}<input name="email" type="email"></label><label>{{ __('电话') }}<input name="phone"></label><label>{{ __('国家 / 城市') }}<input name="country"></label>
<label class="full">{{ __('条款（付款、交期、MOQ、价格规则）') }}<textarea name="terms" rows="2"></textarea></label><label class="full">{{ __('备注') }}<textarea name="notes" rows="2"></textarea></label>
<div class="full"><button class="btn">{{ __('添加') }}</button></div></form>
@endunless
@endsection
