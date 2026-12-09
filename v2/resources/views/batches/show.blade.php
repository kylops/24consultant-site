@extends('layouts.portal')
@section('title', $o->code)
@section('ep', 'order_view')
@php($F = \App\Support\Fmt::class)
@php($T = fn ($k, $r = []) => \App\Support\Portal::tr($k, $r))
@php($u = fn ($p) => \App\Support\Portal::url($p))
@php($cv = $me->cost)
@php($ck = '<input type="hidden" name="_csrf" value="'.csrf_token().'">')
@php($base = \App\Domain\Fx::BASE)
@php($lang = app()->getLocale())
@php($dayw = fn ($n) => $n.($lang === 'zh' ? __('天') : ' '.__('天')))
@php($signed = fn ($v) => ($v >= 0 ? '+' : '').number_format($v, 1))
@section('body')
<div class="head"><div><a href="{{ $u('shipments') }}" class="muted">← {{ __('进货批次') }}</a><h1>{{ $o->code }} <span class="pill {{ $status[1] }}">{{ $status[0] }}</span></h1>
<div class="muted">{{ __('工厂：') }}@if ($o->supplier_id)<a href="/partners/{{ $o->supplier_id }}">{{ $o->supplier }}</a>@else{{ $o->supplier ?: '—' }}@endif
@foreach ($fwds as $f)@if ($f->id == $o->forwarder_id) · {{ __('货代：') }}<a href="/partners/{{ $f->id }}">{{ $f->name }}</a>@endif @endforeach · {{ __('订货') }} {{ $o->order_date ?: '—' }}@if ($o->contract_no) · {{ __('合同号') }} {{ $o->contract_no }}@endif @if ($c['lines']) · {{ count($c['lines']) }} {{ __('个 SKU') }}@endif</div></div>
@if ($cv)<div class="acts"><a class="btn ghost" href="{{ $u('orders/'.$o->id.'.csv') }}">{{ __('导出费用 CSV') }}</a></div>@endif</div>

<div class="kpis"><div class="kpi"><b>{{ $c['qty'] }}</b><span>{{ __('订货件数') }}</span></div>
@if ($cv)<div class="kpi"><b>{{ $F::money($c['contract']) }} {{ $o->price_currency }}</b><span>{{ __('合同货值') }}</span></div>
<div class="kpi"><b>${{ $F::money($c['total']) }}</b><span>{{ __('已记录总成本') }} {{ $base }}@if ($c['orig']['total']) {{ $F::orig($c['orig']['total']) }}@endif @if ($c['missing']) ⚠@endif</span></div>
<div class="kpi"><b>${{ $F::money($c['unit']) }}</b><span>{{ __('单件落地成本') }} {{ $base }}</span></div>@endif
<div class="kpi"><b>{{ $c['transit_days'] }} {{ __('天') }}</b><span>{{ __('各步骤天数合计') }}@if ($c['lead_days'] !== null) · {{ $T('订货到到仓 {n} 天', ['n' => $c['lead_days']]) }}@endif</span></div></div>

@php($mine = $c['arrival'] ?: $c['arr_plan'])
@if ($c['issues'] || ($c['arr_slip'] && $c['arr_slip'] != 0))<div class="alertbar">@if ($mine)<div>📦 {{ __('到仓：') }}<b>{{ $c['arrival'] ? __('实际').' '.$c['arrival'] : __('预计').' '.$c['arr_plan'] }}</b>@if ($c['arr_first'] && $c['arr_first'] != $mine) · {{ __('最初预计') }} {{ $c['arr_first'] }}@endif @if ($c['arr_slip']) · <b>{{ $c['arr_slip'] > 0 ? $T('推迟 {n} 天', ['n' => $c['arr_slip']]) : $T('提前 {n} 天', ['n' => -$c['arr_slip']]) }}</b>@endif</div>@endif
@foreach ($c['issues'] as $r)<div>⚠ <a href="#s-{{ $r['key'] }}"><b>{{ $r['name'] }}</b></a>：{{ $r['state'][2] }}</div>@endforeach</div>
@elseif ($mine)<div class="card sm">📦 {{ __('到仓：') }}<b>{{ $c['arrival'] ? __('实际').' '.$c['arrival'] : __('预计').' '.$c['arr_plan'] }}</b></div>@endif
@if (! empty($c['ref']['eta50']))@php($e50 = \App\Domain\Eta::iso($c['ref']['eta50']))<div class="card sm etabar">🧭 <b>{{ __('参考到仓：') }}{{ $e50 }}</b>（{{ $T('80% 把握在 {d} 前', ['d' => \App\Domain\Eta::iso($c['ref']['eta80'])]) }}）
@if ($mine)@php($gap = $c['ref']['eta50'] - \App\Domain\Eta::d($mine)) · {{ $c['arrival'] ? __('你的实际') : __('你的预计') }} {{ $mine }}@if ($gap > 3) · <b class="red">{{ $T('参考比你的预计晚 {n} 天', ['n' => $gap]) }}</b>@elseif ($gap < -3) · {{ $T('参考比你的预计早 {n} 天', ['n' => -$gap]) }}@else · {{ __('基本吻合') }}@endif @endif
<span class="muted sm">{{ __('线路：') }}{{ __($c['ref']['lane_name']) }} · <a href="/eta">{{ __('查看规则') }}</a></span></div>@endif

@if ($c['tl'])@php($tl = $c['tl'])@php($H = $tl['head'] ?? null)
<section class="card gantt sm2">
@if ($H)<div class="tlhead"><div class="tlmain">
@if ($H['arrived'])<span class="tlbig ok">{{ $T('✅ 已于 {d} 到仓', ['d' => $H['eta']]) }}</span>
@elseif ($H['eta'])<span class="tlbig">{!! str_replace('{d}', '<b>'.e($H['eta']).'</b>', e(__('预计 {d} 到仓'))) !!}</span>@if ($H['left'] !== null && $H['left'] >= 0)<span class="tlchip">{{ $T('还有 {n} 天', ['n' => $H['left']]) }}</span>@endif @if ($H['eta80'] && $H['eta80'] != $H['eta'])<span class="tlchip mute" title="{{ __('根据历史批次和季节规律估算') }}">{{ $T('80% 把握在 {d} 前', ['d' => $H['eta80']]) }}</span>@endif
@else<span class="tlbig mute">{{ __('还没有足够日期估算到仓时间 · 填上订货日期后自动估算') }}</span>@endif
@if ($H['slip'] !== null && ! $H['arrived'])<span class="tlslip {{ $H['slip'] > 2 ? 'bad' : ($H['slip'] < 0 ? 'good' : 'ok') }}">{{ $H['slip'] > 0 ? $T('比计划晚 {n} 天', ['n' => $H['slip']]) : ($H['slip'] < 0 ? $T('比计划早 {n} 天', ['n' => -$H['slip']]) : __('按计划')) }}</span>@endif</div>
<div class="tlsub">@if ($H['cur'] && ! $H['arrived'])<span>{{ __('现在：') }}<b>{{ $H['cur'] }}</b>@if ($H['cur_in']) · {{ $H['cur_exp'] ? $T('第 {n} / 约 {m} 天', ['n' => $H['cur_in'], 'm' => $H['cur_exp']]) : $T('第 {n} 天', ['n' => $H['cur_in']]) }}@elseif ($H['cur_in'] === 0) · {{ __('今天开始') }}@if ($H['cur_exp'])，{{ $T('约 {n} 天', ['n' => $H['cur_exp']]) }}@endif @endif</span>@endif
@if ($H['neck'])<span class="tlneck">{{ __('卡点：') }}{{ $H['neck'] }}</span>@endif @if ($H['plan'])<span class="muted">{{ __('原计划到仓') }} {{ $H['plan'] }}</span>@endif</div></div>@endif

@php($A = $tl['action'] ?? null)
@if ($A)<div class="tlact {{ $A['late'] ? 'late' : '' }}"><div><b class="k">{{ __('下一步') }} · {{ $A['name'] }}@if ($A['due']) · {{ $A['late'] ? __('已超期，原定') : __('目标') }} {{ $A['due'] }}@endif</b><span class="t">{{ $A['text'] }}</span>
@if ($A['todos'])<ul>@foreach ($A['todos'] as $td)<li>{{ ! empty($td->urgent) ? '🔴 ' : '' }}{{ $td->title }}</li>@endforeach</ul>@endif</div>
@if ($me->isAdmin())<a class="btn ghost sm" href="/todos?oid={{ $o->id }}&t={{ urlencode($A['text'].' · '.$o->code) }}">{{ __('派给同事 →') }}</a>@elseif ($A['todos'])<a class="btn ghost sm" href="/todos">{{ __('去待办 →') }}</a>@endif</div>@endif

@if ($cv && $tl['pays'])<div class="tlpays">@foreach ($tl['pays'] as $x)<span class="{{ $x['kind'] }}">{{ $x['kind'] === 'paid' ? '✓' : '⏳' }} {{ substr($x['d'], 5) }} {{ $x['label'] }}@if ($x['amt']) · {{ number_format($x['amt']) }} {{ $x['cur'] }}@endif</span>@endforeach</div>@endif
@if ($cv)<div class="opays"><b>{{ __('付款记录') }}</b>@foreach ($payments as $y)<a href="/payments/{{ $y->id }}" class="opay"><span>{{ $y->code }}</span><span>{{ substr($y->pay_date, 5) }} · {{ $F::money($y->amount, 0) }} {{ $y->currency }}</span></a>@endforeach<a class="opay add" href="/payments/new?order={{ $o->id }}">{{ __('+ 记一笔付款') }}</a></div>@endif

@php($bad = array_values(array_filter($tl['risk'] ?? [], fn ($x) => ! $x['ok'])))
@if (! empty($tl['risk']))<div class="tlrisk {{ $bad ? 'bad' : 'ok' }}">@if ($bad)<b>{{ __('⚠ 断货风险') }}</b>@foreach (array_slice($bad, 0, 4) as $x)<div class="rk">{!! $T('{sku} {name}：现有 {stock} 件，每天卖约 {daily} 件，预计 {runout} 卖完，比这批货能上架早 {gap} 天 → 建议先空运或从其他仓调约 {air} 件', ['sku' => '<b>'.e($x['sku']).'</b>', 'name' => e($x['name']), 'stock' => $x['stock'], 'daily' => $x['daily'], 'runout' => '<b>'.e($x['runout']).'</b>', 'gap' => '<b class="red">'.$x['gap'].'</b>', 'air' => '<b>'.$x['air'].'</b>']) !!}</div>@endforeach
@else<b>{{ __('✅ 库存够撑到这批货到') }}</b> <span class="muted sm">@foreach (array_slice($tl['risk'], 0, 3) as $i => $x){{ $T('{sku} 可卖到 {d}', ['sku' => $x['sku'], 'd' => $x['runout']]) }}{{ $i < min(3, count($tl['risk'])) - 1 ? '；' : '' }}@endforeach</span>@endif</div>@endif

<div class="ghead"><h2>{{ __('时间线') }}</h2><div class="tlleg"><span><i class="lp1"></i>{{ __('计划') }}</span><span><i class="la"></i>{{ __('实际') }}</span><span><i class="ll"></i>{{ __('延误') }}</span><span><i class="lr1"></i>{{ __('预测') }}</span>@if (! empty($tl['bands']))<span><i class="lb"></i>{{ __('国内假期 / 停工') }}</span><span><i class="ldh"></i>{{ __('目的地假期') }}</span>@endif @if ($cv && ! empty($tl['pays']))<span><i class="lpd"></i>{{ __('付款') }}</span>@endif<span><i class="lt"></i>{{ __('今天') }}</span></div></div>
<p class="ghint">{{ __('← 左右滑动看完整时间线，点色条看详情 →') }}</p><div class="gbox"><div class="gmonths"><span class="gl"></span><div class="gtrack">@foreach ($tl['months'] as $m)<b style="left:{{ round($m['l'], 2) }}%;width:{{ round($m['w'], 2) }}%">{{ $m['w'] >= 9 ? $m['label'] : substr($m['label'], 5) }}</b>@endforeach
@foreach ($tl['bands'] ?? [] as $b)@if ($b['top'] && $b['w'] >= 3)<em class="gbandl" style="left:{{ round($b['l'], 2) }}%;width:{{ round($b['w'], 2) }}%" title="{{ $b['tip'] }}">{{ $b['label'] }}</em>@endif @endforeach</div></div>
@php($ticks = fn () => implode('', array_map(fn ($t) => '<i class="gtick" style="left:'.round($t['p'], 2).'%"></i>', $tl['ticks'])))
@php($todayMark = $tl['today'] !== null ? '<i class="gtoday" style="left:'.round($tl['today'], 2).'%"></i>' : '')
@foreach ($tl['rows'] as $r)<div class="grow g1 {{ $r['done'] ? 'gdone' : '' }} {{ ! empty($r['neck']) ? 'gneck' : '' }}"><a class="gl" href="#s-{{ $r['key'] }}"><span class="gdot {{ $r['done'] ? 'ok' : $r['state'][0] }}"></span><span class="gname">{{ $r['name'] }}</span>@if (! empty($r['own']) && $r['own'] > 0)<span class="gslip bad" title="{{ __('这一步让到仓推迟') }}">+{{ $dayw($r['own']) }}</span>@elseif (! empty($r['own']) && $r['own'] < 0)<span class="gslip good">{{ $dayw($r['own']) }}</span>@endif</a>
<div class="gtrack">@foreach ($tl['bands'] ?? [] as $b)@if (in_array($r['key'], $b['rows'], true))<i class="gband {{ $b['kind'] }}" data-tip="{{ $b['tip'] }}" style="left:{{ round($b['l'], 2) }}%;width:{{ round($b['w'], 2) }}%"></i>@endif @endforeach{!! $ticks() !!}
@if ($r['plan'])<div class="gbar gp1" style="left:{{ round($r['plan']['l'], 2) }}%;width:{{ round($r['plan']['w'], 2) }}%" data-tip="{{ $r['name'] }}｜{{ __('计划') }}&#10;{{ $r['plan']['a'] }} → {{ $r['plan']['b'] }}（{{ $T('{n} 天', ['n' => $r['plan']['d']]) }}）"></div>@endif
@if ($r['act'])<div class="gbar ga1 {{ in_array($r['state'][0], ['late', 'overdue'], true) ? 'gl2' : '' }} {{ $r['ongoing'] ? 'gon' : '' }}" style="left:{{ round($r['act']['l'], 2) }}%;width:{{ round($r['act']['w'], 2) }}%" data-tip="{{ $r['name'] }}｜{{ __('实际') }}{{ $r['ongoing'] ? __('（进行中）') : '' }}&#10;{{ $r['act']['a'] }} → {{ $r['act']['b'] }}（{{ $T('{n} 天', ['n' => $r['act']['d']]) }}）@if ($r['state'][2])&#10;{{ $r['state'][2] }}@endif"></div>@endif
@if ($r['ref'] && ! $r['done'])@php($ww = $r['ref']['w'] + $r['ref']['w80'])<div class="gbar gr1" style="left:{{ round($r['ref']['l'], 2) }}%;width:{{ round($ww, 2) }}%" data-tip="{{ $r['name'] }}｜{{ __('预测') }}&#10;{{ $r['ref']['a'] }} → {{ $r['ref']['b'] }}（{{ $T('约 {n} 天', ['n' => $r['ref']['d']]) }}）&#10;{{ $T('80% 把握在 {d} 前完成', ['d' => $r['ref']['hi']]) }}@foreach ($r['ref']['reasons'] as [$n, $v])&#10;· {{ $n }}（{{ $T('{n} 天', ['n' => $signed($v)]) }}）@endforeach @if ($r['ref']['note'])&#10;{{ $r['ref']['note'] }}@endif"><span style="width:{{ $ww ? round($r['ref']['w'] / $ww * 100, 1) : 100 }}%"></span></div>@endif
@if ($r['empty'] && ! ($r['ref'] && ! $r['done']))<span class="gempty">{{ $r['done'] ? __('已完成，未填日期') : __('还没填日期') }} · <a href="#s-{{ $r['key'] }}">{{ __('去填写') }}</a></span>@endif{!! $todayMark !!}@if (($tl['eta_pos'] ?? null) !== null)<i class="geta" style="left:{{ round($tl['eta_pos'], 2) }}%"></i>@endif</div></div>@endforeach
@if ($cv && ! empty($tl['pays']))<div class="grow g1 gpay"><span class="gl"><span class="gname">💰 {{ __('付款节点') }}</span></span><div class="gtrack">{!! $ticks() !!}@foreach ($tl['pays'] as $x)@if ($x['p'] !== null)<span class="pdot {{ $x['kind'] }} {{ $x['done'] ? 'done' : '' }}" style="left:{{ round($x['p'], 2) }}%" data-tip="{{ $x['label'] }}&#10;{{ $x['d'] }}{{ $x['kind'] === 'paid' ? __('（已付）') : __('（预计）') }}@if ($x['amt'])&#10;{{ number_format($x['amt']) }} {{ $x['cur'] }}@if ($x['cad']) ≈ CA${{ number_format($x['cad']) }}@endif @endif"></span>@endif @endforeach{!! $todayMark !!}</div></div>@endif
@foreach (array_slice($tl['risk'] ?? [], 0, 3) as $x)@if ($x['pt'] !== null)<div class="grow g1 gstock"><span class="gl"><span class="gname" title="{{ $x['name'] }}">📦 {{ $x['sku'] }}</span></span><div class="gtrack">{!! $ticks() !!}
@if ($x['pe'] !== null && $x['pe'] > $x['pt'])<i class="sbar ok" style="left:{{ round($x['pt'], 2) }}%;width:{{ round($x['pe'] - $x['pt'], 2) }}%" data-tip="{{ $T('{sku}：现有 {n} 件', ['sku' => $x['sku'], 'n' => $x['stock']]) }}&#10;{{ $T('按每天 {n} 件，可卖到 {d}', ['n' => $x['daily'], 'd' => $x['runout']]) }}"></i>@endif
@if (! $x['ok'] && $x['pe'] !== null && $x['pa'] !== null && $x['pa'] > $x['pe'])<i class="sbar gap" style="left:{{ round($x['pe'], 2) }}%;width:{{ round($x['pa'] - $x['pe'], 2) }}%" data-tip="{{ $T('{sku}：断货 {n} 天', ['sku' => $x['sku'], 'n' => $x['gap']]) }}&#10;{{ $T('建议先空运约 {n} 件', ['n' => $x['air']]) }}"></i><span class="sbl" style="left:{{ round($x['pa'], 2) }}%">{{ $T('断货 {n} 天', ['n' => $x['gap']]) }}</span>@endif{!! $todayMark !!}</div></div>@endif @endforeach
<div class="gaxis"><span class="gl"></span><div class="gtrack">@foreach ($tl['ticks'] as $t)<span style="left:{{ round($t['p'], 2) }}%">{{ $t['label'] }}</span>@endforeach @if ($tl['today'] !== null)<em style="left:{{ round($tl['today'], 2) }}%">{{ __('今天') }}</em>@endif @if (($tl['eta_pos'] ?? null) !== null)<em class="etam" style="left:{{ round($tl['eta_pos'], 2) }}%">{{ __('到仓') }}</em>@endif</div></div></div>
<ol class="tlv">@foreach ($tl['rows'] as $r)<li class="{{ $r['status'] ?? '' }} {{ ! empty($r['neck']) ? 'neck' : '' }}"><span class="vdot"></span><div><b>{{ $r['name'] }}</b>@if (! empty($r['own']) && $r['own'] > 0) <span class="gslip bad">+{{ $dayw($r['own']) }}</span>@endif
<div class="muted sm">@if (($r['status'] ?? '') === 'done')✓ {{ $r['start'] }}{{ $r['fc'] && $r['fc'] != $r['start'] ? ' → '.$r['fc'] : '' }}
@elseif (($r['status'] ?? '') === 'now'){{ __('进行中') }}@if ($r['days_in']) · {{ $r['exp'] ? $T('第 {n} / 约 {m} 天', ['n' => $r['days_in'], 'm' => $r['exp']]) : $T('第 {n} 天', ['n' => $r['days_in']]) }}@elseif ($r['days_in'] === 0) · {{ __('今天开始') }}@endif @if ($r['fc']) · {{ $T('预计 {d} 完成', ['d' => $r['fc']]) }}@endif
@else @if ($r['start'] ?? null){{ $T('预计 {d} 开始', ['d' => $r['start']]) }}@endif @if ($r['fc'] ?? null){{ ($r['start'] ?? null) ? ' · ' : '' }}{{ $T('{d} 完成', ['d' => $r['fc']]) }}@endif @if (empty($r['start']) && empty($r['fc'])){{ __('还没有日期') }} · <a href="#s-{{ $r['key'] }}">{{ __('去填写') }}</a>@endif @endif</div></div></li>@endforeach</ol>
<div id="gtip" class="gtip" hidden></div></section>
@endif

@if ($cv)<div class="card"><b>{{ __('这一批的成本构成（CAD）') }}</b><div class="brk">@foreach (['goods' => '货款', 'freight' => '运费', 'duty' => '关税清关', 'storage' => '仓储'] as $k => $l)<div><span class="muted sm">{{ __($l) }}</span><b>${{ $F::money($c['brk'][$k]) }}</b>@if ($c['orig'][$k])<span class="muted sm">{{ $F::orig($c['orig'][$k]) }}</span>@endif<span class="muted sm">{{ $c['total'] ? $F::pct($c['brk'][$k] / $c['total'], 0) : '—' }}@if ($c['qty']) · {{ __('每件') }} ${{ $F::money($c['brk'][$k] / $c['qty']) }}@endif</span></div>@endforeach</div>
@if ($c['total'])<div class="bar">@foreach (['goods' => '#000', 'freight' => '#e31937', 'duty' => '#f08a96', 'storage' => '#bbb'] as $k => $col)<span style="width:{{ round($c['brk'][$k] / $c['total'] * 100, 1) }}%;background:{{ $col }}"></span>@endforeach</div>@endif</div>@endif

<section class="card" id="lines"><h2>{{ __('这一批的产品（SKU）') }}</h2>
@if ($cv)<p class="muted sm">{{ $o->alloc === 'qty' ? __('整批费用按件数分摊到每个 SKU，得出这一批每个产品的落地成本。分摊方式在页面底部"批次信息"里改。') : __('整批费用按货值（数量 × 单价）分摊到每个 SKU，得出这一批每个产品的落地成本。分摊方式在页面底部"批次信息"里改。') }}</p>@endif
<table class="tbl small"><thead><tr><th>SKU</th><th>{{ __('产品') }}</th><th class="r">{{ __('数量') }}</th>@if ($cv)<th class="r">{{ __('单价') }} {{ $o->price_currency }}</th><th class="r mh">{{ __('货值') }}</th><th class="r mh">{{ __('分摊比例') }}</th><th class="r">{{ __('分摊成本 CAD') }}</th><th class="r">{{ __('单件落地成本') }}</th>@endif<th class="r">{{ __('已入库') }}</th><th></th></tr></thead><tbody>
@forelse ($c['lines'] as $l)<tr><td><a href="/products/{{ $l['product_id'] }}">{{ $l['sku'] }}</a></td><td>{{ $l['name'] }}@if ($l['variant']) · {{ $l['variant'] }}@endif</td><td class="r">{{ $l['qty'] }}</td>
@if ($cv)<td class="r">{{ $F::money($l['unit_price']) }}</td><td class="r">{{ $F::money((int) $l['qty'] * (float) $l['unit_price']) }}</td><td class="r">{{ $F::pct($l['share'], 1) }}</td><td class="r">{{ $F::money($l['alloc_cost']) }}</td><td class="r"><b>${{ $F::money($l['unit_landed']) }}</b></td>@endif
<td class="r">{{ $l['received'] }} / {{ $l['qty'] }}</td><td><form method="post" action="{{ $u('orders/'.$o->id.'/line') }}" class="inl" onsubmit="return confirm({{ \Illuminate\Support\Js::from(__('从这一批移除这个 SKU？')) }})">{!! $ck !!}<input type="hidden" name="id" value="{{ $l['id'] }}"><button name="act" value="delete" class="lnk red">{{ __('移除') }}</button></form></td></tr>
@empty<tr><td colspan="10" class="empty sm">{{ __('还没有加 SKU。加了之后，费用会自动分摊到每个产品。') }}</td></tr>@endforelse</tbody></table>
@if ($allp)<form method="post" action="{{ $u('orders/'.$o->id.'/line') }}" class="form addout">{!! $ck !!}
<select name="product_id" data-combo data-ph="{{ __('输入 SKU 或名称搜索') }}" data-none="{{ __('没有匹配的产品') }}" required><option value="">{{ __('选择产品 SKU') }}</option>@foreach ($allp as $p)<option value="{{ $p->id }}">{{ $p->sku }} · {{ $p->name }}@if ($p->variant) · {{ $p->variant }}@endif</option>@endforeach</select>
<input name="qty" inputmode="numeric" placeholder="{{ __('数量') }}" required>@if ($cv)<input name="unit_price" inputmode="decimal" placeholder="{{ __('单价') }} {{ $o->price_currency }}">@endif<button class="btn sm">{{ __('加入这一批') }}</button></form>@endif</section>

@if ($cv)<section class="card" id="fx"><h2>{{ $T('汇率（折合 {c}）', ['c' => $base]) }}</h2>
<form method="post" action="{{ $u('orders/'.$o->id.'/fx') }}" class="fxform">{!! $ck !!}
<label class="radio"><input type="radio" name="mode" value="live" @checked($o->fx_mode === 'live')> {{ __('使用今天的实时汇率') }}</label>
<label class="radio"><input type="radio" name="mode" value="custom" @checked($o->fx_mode === 'custom')> {{ __('使用我自己的汇率') }}</label>
<div class="rates">@foreach ($rates as $cur => [$r, $d, $stale])<div><span class="muted sm">1 {{ $cur }} =</span>
<span class="muted sm">{{ __('实时') }} {{ $r ? sprintf('%.4f', $r) : __('暂无') }}@if ($d)（{{ $d }}{{ $stale ? __('，缓存') : '' }}）@endif</span>
<input name="rate_{{ $cur }}" inputmode="decimal" placeholder="{{ __('自定义') }} {{ $base }}" value="{{ $custom[$cur] ?? '' }}"></div>@endforeach</div>
<button class="btn sm">{{ __('保存汇率设置') }}</button></form>
<p class="muted sm">{{ __('当前使用：') }}<b>{{ $o->fx_mode === 'custom' ? __('自定义汇率（未填写的币种自动用实时汇率）') : __('实时汇率（ECB 每日参考汇率）') }}</b>{{ $T('。所有金额按此设置折合 {c}，随时可切换。', ['c' => $base]) }}</p></section>@endif

<h2>{{ __('流程') }}</h2>
@php($VEND = ['loading' => '货代 / 船公司', 'ocean' => '船公司', 'customs' => '报关行', 'inland' => '运输公司', 'warehouse' => '仓库', 'order' => '供应商', 'production' => '工厂'])
@php($REFL = ['loading' => '柜号 / 提单号', 'ocean' => '提单号 / 航次', 'customs' => '报关单号', 'inland' => '运单号', 'warehouse' => '入仓单号', 'order' => '合同号', 'production' => '备注编号'])
@php($FLD = ['plan_start' => '预计开始', 'plan_end' => '预计完成', 'start_date' => '实际开始', 'end_date' => '实际完成', 'done' => '完成', 'confirmed' => '确认'])
<div class="steps">@foreach ($c['rows'] as $i => $r)@php($st = $r['s'] ?: [])
<details class="step {{ $r['done'] ? 'done' : '' }} {{ $c['cur_step'] === $r['key'] ? 'cur' : '' }}" id="s-{{ $r['key'] }}" @if ($c['cur_step'] === $r['key'] || request('o') === $r['key']) open @endif>
<summary><span class="dot">{{ $r['done'] ? '✓' : $i + 1 }}</span><span class="sn"><b>{{ $r['name'] }}</b><span class="muted sm"> {{ $r['hint'] }}</span></span>
<span class="sm muted">@if (! empty($st['vendor'])){{ $st['vendor'] }} · @endif @if (! empty($st['start_date'])){{ $st['start_date'] }}@if (! empty($st['end_date'])) → {{ $st['end_date'] }}@endif @endif @if ($r['days'] !== null) · {{ $T('{n} 天', ['n' => $r['days']]) }}@endif</span>@if ($r['state'][0] !== 'none')<span class="sbadge {{ $r['state'][0] }}">{{ $r['state'][2] }}</span>@endif
@if ($cv)<b class="amt">{{ $F::money($r['sub']) }}</b>@php($oc = [])@foreach ($r['costs'] as $x)@if ($x['currency'] !== $base)@php($oc[$x['currency']] = ($oc[$x['currency']] ?? 0) + (float) $x['amount'])@endif @endforeach @if ($oc)<span class="muted sm">{{ $F::orig($oc) }}</span>@endif @endif</summary>
<div class="sbody">
<form method="post" action="{{ $u('orders/'.$o->id.'/step/'.$r['key']) }}" class="form">{!! $ck !!}
<div class="dates4"><fieldset class="pl"><legend>{{ __('预计开始') }}</legend><input type="date" name="plan_start" value="{{ $st['plan_start'] ?? '' }}"></fieldset>
<fieldset class="pl"><legend>{{ __('预计完成 / 到达') }}</legend><input type="date" name="plan_end" value="{{ $st['plan_end'] ?? '' }}"></fieldset>
<label>{{ __('实际开始') }}<input type="date" name="start_date" value="{{ $st['start_date'] ?? '' }}"></label><label>{{ __('实际完成 / 到达') }}<input type="date" name="end_date" value="{{ $st['end_date'] ?? '' }}"></label></div>
<div class="grid4"><label>{{ __($VEND[$r['key']] ?? '公司') }}<input name="vendor" value="{{ $st['vendor'] ?? '' }}"></label>
<label>{{ __($REFL[$r['key']] ?? '编号') }}<input name="ref" value="{{ $st['ref'] ?? '' }}"></label>
<label>{{ __('天数（手动填写则以它为准）') }}<input name="days" inputmode="numeric" value="{{ $st['days'] ?? '' }}" placeholder="{{ $r['days'] ?? __('自动') }}"></label>
<label class="span2">{{ __('备注') }}<input name="notes" value="{{ $st['notes'] ?? '' }}"></label></div>
<label class="check"><input type="checkbox" name="confirmed" @checked(! empty($st['confirmed']))> {{ __('日期已与对方确认') }}</label>
<label class="check"><input type="checkbox" name="done" @checked(! empty($st['done']))> {{ __('此步骤已完成') }}</label>
<div><button class="btn sm">{{ __('保存步骤') }}</button></div>
@if ($r['log'])<details class="mini"><summary class="muted sm">{{ __('日期变更记录') }}（{{ count($r['log']) }}）</summary><ul class="chlog">@foreach ($r['log'] as $lg)<li>{{ substr($lg->at, 0, 16) }} · {{ __($FLD[$lg->field] ?? $lg->field) }}：{{ $lg->old ?: '—' }} → {{ $lg->new ?: '—' }}@if ($lg->src === 'doc'){{ __('（来自文件）') }}@endif</li>@endforeach</ul></details>@endif
</form>
<div class="flist">@foreach ($r['files'] as $fl)@if ($cv || $r['key'] !== 'order')<div class="fr">📎 <a href="{{ $u('file/'.$fl->id) }}" target="_blank" rel="noopener">{{ $fl->orig }}</a><span class="muted sm">{{ substr($fl->uploaded_at, 0, 10) }}</span>
<form method="post" action="{{ $u('file/'.$fl->id.'/delete') }}" class="inl" onsubmit="return confirm({{ \Illuminate\Support\Js::from(__('删除这个附件？')) }})">{!! $ck !!}<button class="lnk red">{{ __('删除') }}</button></form></div>@endif @endforeach</div>
<form method="post" action="/orders/{{ $o->id }}/file" enctype="multipart/form-data" class="form addcost" data-legacy><input type="hidden" name="_csrf" value=""><input type="hidden" name="step_key" value="{{ $r['key'] }}">
<label class="filebtn">📎 {{ __('上传 PDF / 图片') }}<input type="file" name="doc" accept=".pdf,image/*" required></label><label class="check sm"><input type="checkbox" name="read" checked> {{ __('自动读取日期、合同号、柜号') }}</label><button class="btn sm">{{ __('上传') }}</button></form>
@if ($cv)<table class="tbl small"><thead><tr><th>{{ __('费用项目') }}</th><th>{{ __('公司') }}</th><th>{{ __('日期') }}</th><th class="r">{{ __('金额') }}</th><th class="r">{{ $T('折合 {c}', ['c' => $base]) }}</th><th>{{ __('收据') }}</th><th></th></tr></thead><tbody>
@forelse ($r['costs'] as $x)<tr><td>{{ __($x['label']) }}</td><td>{{ $x['vendor'] }}</td><td>{{ $x['date'] }}</td><td class="r">{{ $F::money($x['amount']) }} {{ $x['currency'] }}</td><td class="r">{{ $F::money($x['conv']) }}</td>
<td>@if ($x['receipt'])<a href="{{ $u('cost/'.$x['id'].'/receipt') }}" target="_blank" rel="noopener">{{ $x['receipt_orig'] }}</a>@else<form method="post" action="{{ $u('cost/'.$x['id'].'/attach') }}" enctype="multipart/form-data" class="inl att">{!! $ck !!}<label class="filebtn">{{ __('上传收据') }}<input type="file" name="receipt" onchange="this.form.submit()"></label></form>@endif</td>
<td><form method="post" action="{{ $u('cost/'.$x['id'].'/delete') }}" class="inl" onsubmit="return confirm({{ \Illuminate\Support\Js::from(__('删除这条费用？')) }})">{!! $ck !!}<button class="lnk red">{{ __('删除') }}</button></form></td></tr>
@empty<tr><td colspan="7" class="empty sm">{{ __('还没有费用记录。') }}</td></tr>@endforelse</tbody></table>
<form method="post" action="{{ $u('orders/'.$o->id.'/cost') }}" enctype="multipart/form-data" class="form addcost">{!! $ck !!}<input type="hidden" name="step_key" value="{{ $r['key'] }}">
<input name="label" placeholder="{{ __('费用项目（如 定金 / 海运费）') }}"><input name="vendor" placeholder="{{ __('公司') }}" value="{{ $st['vendor'] ?? '' }}"><input type="date" name="date" value="{{ $today }}">
<input name="amount" inputmode="decimal" placeholder="{{ __('金额') }}" required><select name="currency">@php($dc = $r['key'] === 'order' ? $o->price_currency : ($r['key'] === 'production' ? 'CNY' : 'CAD'))@foreach (\App\Domain\Fx::CURRENCIES as $cu)<option @selected($cu === $dc)>{{ $cu }}</option>@endforeach</select>
<label class="filebtn">📎 {{ __('收据') }}<input type="file" name="receipt"></label><button class="btn sm">{{ __('添加费用') }}</button></form>@endif
@if ($r['key'] === 'warehouse' && $cv)<form method="post" action="{{ $u('orders/'.$o->id.'/storage') }}" class="form addcost">{!! $ck !!}<span class="muted sm">{{ __('按体积估算仓储费：') }}</span>
<select name="warehouse_id">@foreach ($whs as $w)<option value="{{ $w->id }}" @selected($w->id == $o->warehouse_id)>{{ $w->code }}</option>@endforeach</select><input name="months" inputmode="decimal" value="1" style="width:70px"> <span class="muted sm">{{ __('个月') }}</span><button class="btn sm ghost">{{ __('估算并记入') }}</button></form>@endif
</div></details>@endforeach</div>

<section class="card" id="out"><h2>{{ __('入库到总库存') }}</h2>
<p class="muted sm">{{ __('货到仓后，在这里把数量记进总库存（本地总仓）。之后发 FBA、卖出、给经销商都在"库存"页操作。') }}</p>
@if ($recv)<table class="tbl small"><thead><tr><th>{{ __('日期') }}</th><th>SKU</th><th>{{ __('仓库') }}</th><th class="r">{{ __('入库数量') }}</th></tr></thead><tbody>@foreach ($recv as $mv)<tr><td>{{ $mv->date }}</td><td>{{ $mv->sku }}</td><td>{{ $locn[$mv->to_loc] ?? $mv->to_loc }}</td><td class="r">{{ $mv->qty }}</td></tr>@endforeach</tbody></table>@endif
@foreach ($c['lines'] as $l)@if ($l['received'] < $l['qty'])<form method="post" action="{{ $u('orders/'.$o->id.'/receive') }}" class="form addout">{!! $ck !!}<input type="hidden" name="product_id" value="{{ $l['product_id'] }}">
<span><b>{{ $l['sku'] }}</b><br><span class="muted sm">{{ $T('还差 {n} 件', ['n' => $l['qty'] - $l['received']]) }}</span></span><input name="qty" inputmode="numeric" value="{{ $l['qty'] - $l['received'] }}" required><input type="date" name="date" value="{{ $today }}">
@if (count($whs) > 1)<select name="warehouse_id" aria-label="{{ __('入哪个仓库') }}">@foreach ($whs as $w)<option value="{{ $w->id }}" @selected($w->id == ($o->warehouse_id ?: $whs[0]->id))>{{ $w->code }}</option>@endforeach</select>@endif
@if ($cv)<label class="check sm"><input type="checkbox" name="setcost" value="1" checked> {{ $T('产品成本更新为这一批的 ${c}', ['c' => $F::money($l['unit_landed'])]) }}</label>@endif<button class="btn sm">{{ __('入库') }}</button></form>@endif @endforeach
@if (! $c['lines'] && $allp)<form method="post" action="{{ $u('orders/'.$o->id.'/receive') }}" class="form addout">{!! $ck !!}
<select name="product_id" data-combo data-ph="{{ __('输入 SKU 或名称搜索') }}" data-none="{{ __('没有匹配的产品') }}" required><option value="">{{ __('选择产品 SKU') }}</option>@foreach ($allp as $p)<option value="{{ $p->id }}">{{ $p->sku }} · {{ $p->name }}@if ($p->variant) · {{ $p->variant }}@endif</option>@endforeach</select>
<input name="qty" inputmode="numeric" placeholder="{{ __('入库数量') }}" required><input type="date" name="date" value="{{ $today }}">
@if ($cv)<label class="check sm"><input type="checkbox" name="setcost" value="1"> {{ $T('用本单单件落地成本（${c}）更新产品成本', ['c' => $F::money($c['unit'])]) }}</label>@endif<button class="btn sm">{{ __('入库') }}</button></form>@endif
@if (! $allp)<p class="muted">{{ __('还没有产品。先到') }}<a href="/products">{{ __('产品') }}</a>{{ __('页添加或导入。') }}</p>@endif</section>

<details class="card"><summary><b>{{ __('批次信息、分摊方式与删除') }}</b></summary>
<form method="post" action="{{ $u('orders/'.$o->id.'/edit') }}" class="form grid2">{!! $ck !!}
<label>{{ __('批次编号') }}<input name="code" value="{{ $o->code }}"></label>
<label>{{ __('工厂 / 供应商') }}<select name="supplier_id"><option value="">{{ __('— 不关联（用下面的文字）—') }}</option>@foreach ($sups as $p)<option value="{{ $p->id }}" @selected($p->id == $o->supplier_id)>{{ $p->name }}</option>@endforeach</select><input name="supplier" value="{{ $o->supplier }}"></label>
<label>{{ __('货代 / 物流') }}<select name="forwarder_id"><option value="">{{ __('— 选择 —') }}</option>@foreach ($fwds as $p)<option value="{{ $p->id }}" @selected($p->id == $o->forwarder_id)>{{ $p->name }}</option>@endforeach</select></label>
<label>{{ __('合同号 / PI 号') }}<input name="contract_no" value="{{ $o->contract_no }}"></label>
<label>{{ __('到货仓库') }}<select name="warehouse_id"><option value="">{{ __('— 选择 —') }}</option>@foreach ($whs as $w)<option value="{{ $w->id }}" @selected($w->id == $o->warehouse_id)>{{ $w->code }}</option>@endforeach</select></label>
<label>{{ __('运输线路（用于参考时间线）') }}<select name="lane">@foreach (\App\Domain\Eta::LANES as $k => $l)<option value="{{ $k }}" @selected(($o->lane ?: 'standard') === $k)>{{ __($l['name']) }}</option>@endforeach</select></label>
@if ($cv)<label>{{ __('费用分摊方式') }}<select name="alloc"><option value="value" @selected($o->alloc !== 'qty')>{{ __('按货值（数量 × 单价）') }}</option><option value="qty" @selected($o->alloc === 'qty')>{{ __('按件数') }}</option></select></label>@endif
<label>{{ __('订货日期') }}<input type="date" name="order_date" value="{{ $o->order_date }}"></label>
@if ($cv)<label>{{ __('货款币种') }}<select name="price_currency">@foreach (\App\Domain\Fx::CURRENCIES as $cu)<option @selected($cu === $o->price_currency)>{{ $cu }}</option>@endforeach</select></label>@endif
@if (! $c['lines'])<label>{{ __('产品（未拆 SKU 时用）') }}<input name="product" value="{{ $o->product }}"></label><label>{{ __('数量（未拆 SKU 时用）') }}<input name="qty" value="{{ $o->qty }}"></label>
@if ($cv)<label>{{ __('单价（未拆 SKU 时用）') }}<input name="unit_price" value="{{ $o->unit_price }}"></label>@endif<input type="hidden" name="sku" value="{{ $o->sku }}">
@else<input type="hidden" name="product" value="{{ $o->product }}"><input type="hidden" name="qty" value="{{ $o->qty }}"><input type="hidden" name="unit_price" value="{{ $o->unit_price }}"><input type="hidden" name="sku" value="{{ $o->sku }}">@endif
<label class="full">{{ __('备注') }}<textarea name="notes" rows="2">{{ $o->notes }}</textarea></label><div class="full"><button class="btn sm">{{ __('保存') }}</button></div></form>
@if ($me->isAdmin())<form method="post" action="{{ $u('orders/'.$o->id.'/delete') }}" data-type-confirm="{{ $o->code }}" data-msg="{{ __('确定删除整个批次及其所有费用、收据？此操作不能撤销。') }}">{!! $ck !!}<button class="btn danger sm">{{ __('删除此批次') }}</button></form>@endif</details>
<script>{document.querySelectorAll('form[data-legacy] input[name=_csrf]').forEach(function(i){var s=[...document.querySelectorAll('input[name=_csrf]')].find(function(x){return !x.closest('form[data-legacy]')&&x.value&&x.value!=={{ \Illuminate\Support\Js::from(csrf_token()) }}});if(s)i.value=s.value})}</script>
@endsection
