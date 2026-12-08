@extends('layouts.portal')
@section('title', __('仓库'))
@section('ep', 'warehouses')
@php($u = fn ($p) => \App\Support\Portal::url($p))
@php($f1 = fn ($x) => sprintf('%.1f', $x))
@php($pctw = fn ($p, $lo) => round(max(min($p * 100, 100), $lo), 1))
@php($lvl = fn ($p) => $p > 0.9 ? 'hi' : ($p > 0.7 ? 'mid' : ''))
@section('body')
<div class="head"><h1>{{ __('仓库与仓储费') }}</h1><div class="acts"><a class="btn sm" href="{{ $u('warehouses') }}?edit=new#form">{{ __('+ 新建仓库') }}</a></div></div>
<p class="muted">{{ __('每个仓库填月租金和容积。产品填了尺寸后，按它占仓库容积的比例把月租折算成每件的仓储费，用于落地成本和定价。') }}</p>

@if (count($stats) > 1)
<div class="whsw" id="whsw">
<div class="whswtop"><input id="whq" type="search" class="whq" placeholder="{{ __('搜索仓库…') }}" autocomplete="off"><span class="muted sm">{{ count($stats) }} {{ __('个仓库') }}</span></div>
<nav class="whtabs" id="whtabs"><button type="button" data-w="all" class="on"><b>{{ __('全部') }}</b></button>@foreach ($stats as $id => $o)<button type="button" data-w="{{ $id }}" data-q="{{ mb_strtolower($o['w']->code.' '.($o['w']->name ?? '').' '.($o['w']->address ?? '')) }}"><b>{{ $o['w']->code }}</b>@if ($o['pct'] !== null)<i class="{{ $lvl($o['pct']) }}"><s style="width:{{ (int) round(max(min($o['pct'] * 100, 100), 3)) }}%"></s></i><em>{{ (int) round($o['pct'] * 100) }}%</em>@endif</button>@endforeach</nav>
<div class="whall" id="whall">@foreach ($stats as $id => $o)<a class="whmini" href="#w{{ $id }}" data-w="{{ $id }}" data-q="{{ mb_strtolower($o['w']->code.' '.($o['w']->name ?? '').' '.($o['w']->address ?? '')) }}"><div class="whmt"><b>{{ $o['w']->code }}</b>@if ($o['w']->name != $o['w']->code)<span>{{ $o['w']->name }}</span>@endif</div>
<p class="whma">{{ $o['w']->address ?: '—' }}</p>
@if ($o['pct'] !== null)<div class="whbar sm {{ $lvl($o['pct']) }}"><span style="width:{{ $pctw($o['pct'], 1.5) }}%"></span><b>{{ (int) round($o['pct'] * 100) }}%</b></div>@endif
<div class="whmn"><span>{{ $f1($o['occ']) }} / {{ $f1($o['cap']) }} m³</span><span>{{ $o['rent_cad'] ? sprintf('$%.0f', $o['rent_cad']) : '—' }}</span></div></a>@endforeach<p class="muted whnone" id="whnone" hidden>{{ __('没有匹配的仓库') }}</p></div></div>
@endif

@forelse ($stats as $id => $o)
@php($w = $o['w'])
@php($v = $iso[$id] ?? null)
<section class="card whc" id="wh-{{ $id }}" data-w="{{ $id }}">
<div class="whhead">@if ($w->photo)<img class="whph" src="{{ $u('warehouses/'.$w->id.'/photo') }}" alt="">@endif
<div class="whinfo"><h2>{{ $w->code }}@if ($w->name != $w->code)<small> · {{ $w->name }}</small>@endif</h2>
@if ($w->address || $w->phone || $w->hours || $w->site_url)<dl class="whdl">
@if ($w->address)<div><dt>{{ __('地址') }}</dt><dd><a target="_blank" rel="noopener" href="https://www.google.com/maps/search/?api=1&query={{ urlencode($w->address) }}">{{ $w->address }}</a></dd></div>@endif
@if ($w->phone)<div><dt>{{ __('联系电话') }}</dt><dd><a href="tel:{{ str_replace(' ', '', $w->phone) }}">{{ $w->phone }}</a></dd></div>@endif
@if ($w->hours)<div><dt>{{ __('营业时间') }}</dt><dd class="hrs">{{ $w->hours }}</dd></div>@endif
@if ($w->site_url)<div><dt>{{ __('网站') }}</dt><dd><a target="_blank" rel="noopener" href="{{ $w->site_url }}">{{ \Illuminate\Support\Str::limit(str_replace(['https://', 'http://'], '', $w->site_url), 31) }}</a></dd></div>@endif</dl>
@else<p class="muted sm" style="margin:0">{{ __('还没有填地址、电话和营业时间，点右边的“编辑”添加。') }}</p>@endif</div>
<div class="acts"><a class="btn ghost sm" href="{{ $u('warehouses') }}?edit={{ $w->id }}#form">{{ __('编辑') }}</a></div></div>
<div class="kpis"><div class="kpi"><b>{{ $f1($o['cap']) }} m³</b><span>{{ __('可用容积') }}@if ($w->volume){{ __('（') }}{{ $f1($w->volume * 35.3147) }} {{ __('立方英尺）') }}@endif</span></div>
<div class="kpi"><b>{{ $f1($o['occ']) }} m³@if ($o['pct'] !== null) · {{ (int) round($o['pct'] * 100) }}%@endif</b><span>{{ __('已占用') }}</span></div>
<div class="kpi"><b>{{ $o['rate'] ? sprintf('$%.2f', $o['rate']) : '—' }}</b><span>{{ __('每 m³ 每月（CAD）') }}</span></div>
<div class="kpi"><b>{{ $o['rent_cad'] ? sprintf('$%.0f', $o['rent_cad']) : '—' }}</b><span>{{ $monthLabel }} {{ __('租金') }}@if ($w->promo_pct && $w->promo_months){{ __('（前') }} {{ $w->promo_months }} {{ __('个月') }} {{ (int) round($w->promo_pct * 100) }}% off）@endif</span></div>
<div class="kpi"><b>{{ $o['idle'] !== null ? sprintf('$%.0f', $o['idle']) : '—' }}</b><span>{{ __('空置部分成本') }}</span></div></div>
@if ($o['pct'] !== null)<div class="whbar {{ $lvl($o['pct']) }}"><span style="width:{{ $pctw($o['pct'], 1.5) }}%"></span><b>{{ round($o['pct'] * 100, 1) }}%</b><em>{{ __('已占用') }} {{ $f1($o['occ']) }} / {{ $f1($o['cap']) }} m³</em></div>@endif
@if ($v)<div class="whviz"><figure class="whfig">{!! $v['svg'] !!}</figure>
<div class="whleg"><h3>{{ __('仓库里的货') }}</h3>@if ($v['legend'])<ul>@foreach ($v['legend'] as $l)<li><i style="background:{{ $l['color'] }}"></i><div><b>{{ $l['sku'] }}</b><span>{{ $l['stock'] }} {{ __('件') }}@if ($l['per'] > 1){{ str_replace('{n}', $l['n'], __('（{n} 箱）')) }}@endif · {{ $f1($l['m3']) }} m³</span><em>{{ $l['dims'] }} cm</em></div></li>@endforeach</ul>@else<p class="muted sm">{{ __('这个仓库里还没有带尺寸的库存。') }}</p>@endif
@if ($v['over'])<p class="red sm"><b>{{ __('货已经装不下了') }}</b></p>@endif @if (! ($w->dim_l && $w->dim_w && $w->dim_h))<p class="muted sm">{{ __('没填长宽高，这张图是按容积估的形状。') }}</p>@endif</div></div>@endif
@if ($o['items'])<table class="tbl small"><thead><tr><th>SKU</th><th class="r">{{ __('库存') }}</th><th class="r">{{ __('单件体积 m³') }}</th><th class="r">{{ __('占用 m³') }}</th><th class="r">{{ __('每件每月') }}</th><th class="r">{{ __('每月仓储费') }}</th></tr></thead><tbody>
@foreach ($o['items'] as $i)<tr><td><a href="/products/{{ $i['p']->id }}">{{ $i['p']->sku }}</a></td><td class="r">{{ $i['stock'] }}</td><td class="r">{{ $i['v'] ? sprintf('%.4f', $i['v']) : __('缺尺寸') }}</td><td class="r">{{ $i['m3'] ? sprintf('%.2f', $i['m3']) : '—' }}</td><td class="r">{{ $i['per_unit'] ? sprintf('$%.3f', $i['per_unit']) : '—' }}</td><td class="r">{{ $i['cost'] ? sprintf('$%.2f', $i['cost']) : '—' }}</td></tr>@endforeach</tbody></table>
@else<p class="muted sm">{{ __('这个仓库里还没有库存。') }}</p>@endif
@if ($w->lat)<details class="whmap"><summary>{{ __('地图与街景') }}</summary><div class="whmaps"><iframe loading="lazy" title="street view" src="https://www.google.com/maps?layer=c&cbll={{ $w->lat }},{{ $w->lng }}&cbp=12,0,0,0,0&output=svembed" allowfullscreen referrerpolicy="no-referrer-when-downgrade"></iframe>
<iframe loading="lazy" title="map" src="https://www.openstreetmap.org/export/embed.html?bbox={{ $w->lng - 0.004 }}%2C{{ $w->lat - 0.0025 }}%2C{{ $w->lng + 0.004 }}%2C{{ $w->lat + 0.0025 }}&layer=mapnik&marker={{ $w->lat }}%2C{{ $w->lng }}"></iframe></div></details>@endif
@if ($me->isAdmin())<form method="post" class="inl" data-type-confirm="{{ $w->code ?: $w->name }}" data-msg="{{ __('删除这个仓库？') }}"><input type="hidden" name="_csrf" value="{{ csrf_token() }}"><input type="hidden" name="id" value="{{ $w->id }}"><button name="act" value="delete" class="lnk red">{{ __('删除仓库') }}</button></form>@endif
</section>
@empty
<div class="card empty">{{ __('还没有仓库。在下面添加。') }}</div>
@endforelse

<section class="card" id="transfer"><div class="head"><h2>{{ __('仓库间调拨') }}</h2></div>
<p class="muted sm">{{ __('把货从一个仓库搬到另一个仓库（也可以和亚马逊 FBA 之间调）。可以一次调多个 SKU，并记下这次搬运的费用：租车、工人、托盘、油费等。总库存不变，只是换位置。') }}</p>
@if ($stockp)
<form method="post" class="trform" id="trform" data-vendors='@json($vendors)' data-del="{{ $u('api/warehouse/vendor/delete') }}" data-more="{{ __('显示更多') }}" data-none="{{ __('没有匹配的，直接填写就会记住') }}" data-rm="{{ __('从列表里删除') }}"><input type="hidden" name="_csrf" value="{{ csrf_token() }}"><input type="hidden" name="act" value="transfer">
<div class="trtop"><label>{{ __('从') }}<select name="from_loc" id="trfrom">@foreach ($locs as [$k, $l])<option value="{{ $k }}">{{ $l }}</option>@endforeach</select></label><span class="trarrow">→</span>
<label>{{ __('到') }}<select name="to_loc" id="trto">@foreach ($locs as $n => [$k, $l])<option value="{{ $k }}" @selected($n === 1)>{{ $l }}</option>@endforeach</select></label>
<label>{{ __('日期') }}<input type="date" name="date" value="{{ $today }}"></label></div>
<h3>{{ __('调哪些货') }}</h3><div id="trlines"><div class="trline"><select name="pid[]" class="trp" data-combo data-ph="{{ __('输入 SKU 或名称搜索') }}" data-none="{{ __('没有匹配的产品') }}" required><option value="">{{ __('选择 SKU') }}</option>@foreach ($stockp as $s)<option value="{{ $s['id'] }}" data-at='@json($s['at'])'>{{ $s['sku'] }} · {{ $s['name'] }}</option>@endforeach</select><input name="qty[]" inputmode="numeric" placeholder="{{ __('件数') }}" required><span class="trhave muted sm" data-l="{{ __('这个仓库有 ') }}"></span><button type="button" class="lnk red trdel" aria-label="{{ __('删除这一行') }}">✕</button></div></div>
<button type="button" class="btn ghost sm" id="traddline">{{ __('+ 再加一个 SKU') }}</button>
<h3>{{ __('这次调拨的费用（选填）') }}</h3><div id="trcosts"><div class="trcost"><select name="ckind[]">@foreach ($trKinds as $k => $l)<option value="{{ $k }}">{{ $l }}</option>@endforeach</select><input name="clabel[]" placeholder="{{ __('说明，例如 U-Haul 26 尺 1 天') }}"><input name="cvendor[]" class="trven" autocomplete="off" placeholder="{{ __('供应商 / 快递公司 / 人') }}"><input name="camount[]" inputmode="decimal" placeholder="{{ __('金额') }}"><select name="ccur[]">@foreach ($currencies as $cu)<option @selected($cu === $base)>{{ $cu }}</option>@endforeach</select><button type="button" class="lnk red trdel" aria-label="{{ __('删除这一行') }}">✕</button></div></div>
<button type="button" class="btn ghost sm" id="traddcost">{{ __('+ 再加一笔费用') }}</button>
<label class="full trnotes">{{ __('备注') }}<input name="notes" placeholder="{{ __('例如 合并库存，退租 B 仓') }}"></label>
<div class="trfoot"><button class="btn">{{ __('确认调拨') }}</button><span class="muted sm" id="trsum" data-u="{{ __('件') }}"></span></div></form>
@else<p class="muted">{{ __('仓库里还没有库存，入库后就可以在这里调拨。') }}</p>@endif
@if ($trlog)<h3>{{ __('调拨记录') }}</h3><div class="tscroll"><table class="tbl small"><thead><tr><th>{{ __('日期') }}</th><th>{{ __('从 → 到') }}</th><th>{{ __('货物') }}</th><th class="r">{{ __('件数') }}</th><th>{{ __('费用') }}</th><th class="r">{{ __('费用合计 CAD') }}</th><th></th></tr></thead><tbody>
@foreach ($trlog as $r)<tr><td class="nw">{{ $r['t']->date }}</td><td>{{ $r['a'] }} → <b>{{ $r['b'] }}</b>@if ($r['t']->notes)<div class="muted sm">{{ $r['t']->notes }}</div>@endif</td><td>@foreach ($r['lines'] as $l)<div class="sm">{{ $l->sku }} × {{ $l->qty }}</div>@endforeach</td><td class="r">{{ $r['qty'] }}</td>
<td>@forelse ($r['costs'] as $c)<div class="sm">{{ $trKinds[$c->kind] ?? $c->kind }}@if ($c->label) · {{ $c->label }}@endif @if ($c->vendor) · {{ $c->vendor }}@endif：{{ number_format($c->amount, 2) }} {{ $c->currency }}</div>@empty<span class="muted sm">—</span>@endforelse</td>
<td class="r"><b>{{ $r['costs'] ? '$'.number_format($r['total'], 2) : '—' }}</b>@if ($r['costs'] && $r['qty'])<div class="muted sm">{{ __('每件') }} ${{ sprintf('%.2f', $r['total'] / $r['qty']) }}</div>@endif</td>
<td>@if ($me->isAdmin())<form method="post" onsubmit="return confirm({{ \Illuminate\Support\Js::from(__('撤销这次调拨？库存会退回原仓库，费用记录也会删除。')) }})"><input type="hidden" name="_csrf" value="{{ csrf_token() }}"><input type="hidden" name="act" value="transfer_delete"><input type="hidden" name="id" value="{{ $r['t']->id }}"><button class="lnk red">{{ __('撤销') }}</button></form>@endif</td></tr>@endforeach</tbody></table></div>@endif
</section>

@php($e = $edit)
<section class="card" id="form"><h2>{{ $e ? __('编辑仓库') : __('新建仓库') }}</h2>
<form method="post" class="form grid3" enctype="multipart/form-data" id="whform"><input type="hidden" name="_csrf" value="{{ csrf_token() }}">@if ($e)<input type="hidden" name="id" value="{{ $e->id }}">@endif
<label>{{ __('编号') }}<input name="code" value="{{ $e->code ?? '' }}" placeholder="{{ __('如 DEPOTIUM-310') }}" required></label><label>{{ __('名称') }}<input name="name" value="{{ $e->name ?? '' }}"></label><label>{{ __('地址') }}<input name="address" value="{{ $e->address ?? '' }}"></label>
<label>{{ __('联系电话') }}<input name="phone" type="tel" value="{{ $e->phone ?? '' }}"></label><label class="full">{{ __('营业时间') }}<input name="hours" placeholder="{{ __('例如 周一至周五 9:00–17:00，周六 9:00–12:00') }}" value="{{ $e->hours ?? '' }}"></label>
<label>{{ __('月租金') }}<input name="rent" inputmode="decimal" value="{{ $e->rent ?? '' }}"></label><label>{{ __('币种') }}<select name="currency">@foreach ($currencies as $cu)<option @selected(($e && $e->currency === $cu) || (! $e && $cu === $base))>{{ $cu }}</option>@endforeach</select></label>
<label>{{ __('容积 m³（或在右边填英尺）') }}<input name="volume" inputmode="decimal" value="{{ $e->volume ?? '' }}"></label>
<label>{{ __('长 ft') }}<input name="len" id="wlen" inputmode="decimal" value="{{ $e->dim_l ?? '' }}"></label><label>{{ __('宽 ft') }}<input name="wid" id="wwid" inputmode="decimal" value="{{ $e->dim_w ?? '' }}"></label><label>{{ __('高 ft') }}<input name="hgt" id="whgt" inputmode="decimal" value="{{ $e->dim_h ?? '' }}"></label>
<label class="full">{{ __('仓储公司网站（选填，有网站可以直接读出可选的尺寸）') }}<span class="inl"><input name="site_url" id="wsite" inputmode="url" placeholder="https://" value="{{ $e->site_url ?? '' }}"><button type="button" class="btn ghost sm" id="wscrape" data-url="{{ $u('api/warehouse/sizes') }}" data-csrf="{{ csrf_token() }}" data-busy="{{ __('读取中…') }}" data-none="{{ __('没读到尺寸，可以直接在下面填长宽高。') }}" data-fail="{{ __('读取失败：') }}" data-pick="{{ __('点一个尺寸填入长宽高（高度默认 8 ft）：') }}">{{ __('读取尺寸') }}</button></span></label>
<div class="full" id="wsizes"></div><input type="hidden" name="sizes" id="wsizesval" value="{{ $e->sizes ?? '' }}">
<label class="full">{{ __('仓库照片（选填）') }}<input type="file" name="photo" accept="image/*">@if ($e && $e->photo)<span class="sm"><label class="inl"><input type="checkbox" name="del_photo" value="1"> {{ __('删除现有照片') }}</label></span>@endif</label>
<label class="full inl"><input type="checkbox" name="regeo" value="1"> {{ __('地址改了的话，重新定位地图') }}</label>
<label>{{ __('可用比例 %') }}<input name="usable" inputmode="decimal" value="{{ $e ? (int) round(($e->usable ?: 1) * 100) : 100 }}"></label>
<label>{{ __('起租日') }}<input type="date" name="start_date" value="{{ $e->start_date ?? '' }}"></label><label>{{ __('优惠 %（如 50）') }}<input name="promo_pct" inputmode="decimal" value="{{ $e && $e->promo_pct ? (int) round($e->promo_pct * 100) : '' }}"></label><label>{{ __('优惠月数') }}<input name="promo_months" inputmode="numeric" value="{{ $e->promo_months ?? '' }}"></label>
<label>{{ __('管理费（一次性）') }}<input name="admin_fee" inputmode="decimal" value="{{ $e->admin_fee ?? '' }}"></label><label class="full">{{ __('备注') }}<input name="notes" value="{{ $e->notes ?? '' }}"></label>
<div class="full"><button class="btn">{{ __('保存') }}</button></div></form></section>
<script src="/static/transfer.js?v=3"></script><script src="/static/wh.js?v=1"></script><script src="/static/whsw.js?v=2"></script>
@endsection
