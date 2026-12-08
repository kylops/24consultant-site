@extends('layouts.portal')
@section('title', __('文档中心'))
@section('ep', 'docs_page')
@section('body')
<h1>{{ __('文档中心') }}</h1>
<p class="muted">{{ __('使用指南和参考文件都放在这里，每份都有中文、English、Français 三个版本。') }}@if ($me->isAdmin()){{ __('要发给某个同事，到“用户”页面在他那一行点“发送使用指南”。') }}@endif</p>
<div class="docgrid">
@forelse ($docs as $d)
<div class="card doc">
<div class="docic"><svg viewBox="0 0 24 24" width="26" height="26" fill="none" stroke="currentColor" stroke-width="1.8"><path d="M14 3H6a1 1 0 0 0-1 1v16a1 1 0 0 0 1 1h12a1 1 0 0 0 1-1V8z"/><path d="M14 3v5h5M8 13h8M8 17h6"/></svg></div>
<div class="docb"><b>{{ __($d['title']) }}</b><p class="muted sm">{{ __($d['desc']) }}</p>
<div class="doclangs">@foreach ($langs as $c => $l)@if (isset($d['files'][$c]))<span class="dl"><a href="{{ \App\Support\Portal::url('docs/'.$d['key'].'/'.$c) }}" target="_blank" rel="noopener">{{ $l }}</a><a class="lnk sm" href="{{ \App\Support\Portal::url('docs/'.$d['key'].'/'.$c) }}?dl=1" title="{{ __('下载') }}">⬇</a></span>@endif @endforeach</div></div></div>
@empty
<div class="card empty">{{ __('还没有适合你角色的文档。') }}</div>
@endforelse
</div>
@endsection
