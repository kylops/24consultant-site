// Amazon.ca revenue calculator: FBA vs own fulfilment, fed by our product data
(function () {
  var D = document.getElementById('acdata'); if (!D) return;
  var P = JSON.parse(D.getAttribute('data-p')), F = JSON.parse(D.getAttribute('data-f')), T = JSON.parse(D.getAttribute('data-t'));
  var $ = function (id) { return document.getElementById(id); };
  var num = function (v) { v = parseFloat(String(v || '').replace(/[, $]/g, '')); return isFinite(v) ? v : 0; };
  var money = function (v) { return (v < 0 ? '-$' : '$') + Math.abs(v).toFixed(2); };
  var pct = function (v) { return isFinite(v) ? (v * 100).toFixed(1) + '%' : '—'; };
  var season = 'off';

  function referral(cat, price) {
    var r = F.referral.find(function (x) { return x.k === cat; }) || F.referral[0], fee = 0, left = price, prev = 0, rate0 = null;
    var t = r.tiers;
    if (typeof t[0][0] === 'string') {           // whole price at one rate depending on a threshold (le15 / le20 / lt20)
      var lim = parseFloat(t[0][0].replace(/\D/g, '')), le = t[0][0].indexOf('le') === 0;
      var low = le ? price <= lim : price < lim; rate0 = low ? t[0][1] : t[1][1]; fee = price * rate0;
    } else {                                      // progressive: first $X at a rate, the rest at another
      for (var i = 0; i < t.length; i++) {
        var cap = t[i][0], part = cap === null ? left : Math.max(0, Math.min(price, cap) - prev);
        fee += part * t[i][1]; left -= part; prev = cap === null ? price : cap; if (rate0 === null) rate0 = t[i][1];
        if (left <= 0) break;
      }
    }
    return { fee: Math.max(fee, price > 0 ? r.min : 0), rate: price ? fee / price : rate0, min: r.min };
  }

  function tier(l, w, h, kg) {
    var d = [l, w, h].sort(function (a, b) { return b - a; }), L = d[0], M = d[1], S = d[2], lg = L + 2 * (M + S), t = F.tiers;
    if (!L) return null;
    if (L <= t.envelope.l && M <= t.envelope.m && S <= t.envelope.s && kg <= t.envelope.kg) return 'envelope';
    if (L <= t.standard.l && M <= t.standard.m && S <= t.standard.s && kg <= t.standard.kg) return 'standard';
    if (L <= t.small.l && lg <= t.small.lg && kg <= t.small.kg) return 'small';
    if (L <= t.medium.l && lg <= t.medium.lg && kg <= t.medium.kg) return 'medium';
    if (L <= t.large.l && lg <= t.large.lg && kg <= t.large.kg) return 'large';
    return 'special';
  }

  function band(table, g) { for (var i = 0; i < table.length; i++) if (g <= table[i][0]) return table[i][1]; return null; }

  function fbaFee(tr, g, price) {
    var fee;
    if (tr === 'envelope') fee = band(F.envelope, g);
    else if (tr === 'standard') {
      fee = band(F.standard, g);
      if (fee === null) fee = F.standard_over.base + Math.ceil((g - F.standard_over.from_g) / 100) * F.standard_over.per100;
    } else { var o = F.oversize[tr]; fee = o.first + Math.max(0, Math.ceil((g - 500) / 500)) * o.per500; }
    if (price > 0 && price < F.low_price.under) fee -= F.low_price.discount;
    return Math.max(fee, 0);
  }

  function set(k, v) { document.querySelectorAll('[data-o="' + k + '"]').forEach(function (el) { el.textContent = v; el.classList.toggle('neg', typeof v === 'string' && v.charAt(0) === '-'); }); }
  function other(col, price) {
    var c = $(col); return price * num(c.querySelector('.ads').value) / 100 + price * num(c.querySelector('.ret').value) / 100 + num(c.querySelector('.misc').value);
  }

  function calc() {
    var price = num($('price').value), l = num($('dl').value), w = num($('dw').value), h = num($('dh').value), kg = num($('wt').value);
    var cogs = num($('cogs').value), sold = Math.max(num($('sold').value), 0), stored = Math.max(num($('stored').value), 0);
    var m3 = l * w * h / 1e6, tr = tier(l, w, h, kg), dimkg = l * w * h / F.dim_divisor;
    var shipg = Math.ceil(1000 * (tr === 'envelope' ? kg : Math.max(kg, dimkg)));
    var ref = referral($('cat').value, price);
    set('fba_shipin', T.none); set('price', money(price)); set('ref_pct', pct(ref.rate)); set('ref_min', money(ref.min)); set('cogs', money(cogs));
    set('tier', tr ? T[tr] : T.none); set('shipw', tr ? (shipg / 1000).toFixed(2) + ' kg' : T.none);
    // FBA
    var base = tr ? fbaFee(tr, shipg, price) : 0, ov = $('fba_fee_ov').value.trim();
    var ful = (ov ? num(ov) : base) + ($('peakful').checked ? F.peak_extra : 0) + num($('inbound').value);
    var big = tr && tr !== 'envelope' && tr !== 'standard', rate = F.storage[big ? 'oversize' : 'standard'][season];
    var unitMonth = m3 * rate, stoSold = sold ? unitMonth * stored / sold : unitMonth;
    var fo = other('fba', price), fcost = ref.fee + ful + stoSold + fo + cogs, fnet = price - fcost;
    set('fba_ref', money(ref.fee)); set('fba_fee', tr ? money(base) : T.none); set('fba_ful', money(ful));
    set('fba_rate', money(rate)); set('fba_unit_month', money(unitMonth)); set('fba_sto2', money(stoSold)); set('fba_sto', money(stoSold)); set('fba_other', money(fo));
    set('fba_cost', money(fcost)); set('fba_net', money(fnet)); set('fba_margin', price ? pct(fnet / price) : '—'); set('fba_month', money(fnet * sold));
    var fvar = ref.rate + (num($('fba').querySelector('.ads').value) + num($('fba').querySelector('.ret').value)) / 100;
    set('fba_be', fvar < 1 ? money((fcost - ref.fee - price * (fvar - ref.rate)) / (1 - fvar)) : '—'); set('fba_roi', cogs ? pct(fnet / cogs) : '—');
    // FBM
    var sc = num($('shipcharge').value), refm = referral($('cat').value, price + sc);
    var mful = num($('fbm_ship').value) + num($('fbm_pack').value) + num($('fbm_labor').value);
    var mUnit = m3 * num($('wh_rate').value), mSto = sold ? mUnit * stored / sold : mUnit;
    var mo = other('fbm', price), mcost = refm.fee + mful + mSto + mo + cogs, mnet = price + sc - mcost;
    set('fbm_ref', money(refm.fee)); set('fbm_ful', money(mful)); set('fbm_unit_month', money(mUnit)); set('fbm_sto', money(mSto)); set('fbm_other', money(mo));
    set('fbm_cost', money(mcost)); set('fbm_net', money(mnet)); set('fbm_margin', price ? pct(mnet / (price + sc)) : '—'); set('fbm_month', money(mnet * sold));
    var mvar = refm.rate + (num($('fbm').querySelector('.ads').value) + num($('fbm').querySelector('.ret').value)) / 100;
    set('fbm_be', mvar < 1 ? money((mcost - refm.fee - (price + sc) * (mvar - refm.rate) - sc) / (1 - mvar)) : '—'); set('fbm_roi', cogs ? pct(mnet / cogs) : '—');
    var diff = fnet - mnet, v = $('acverdict');
    if (!price) { v.hidden = true; return; } v.hidden = false;
    v.innerHTML = Math.abs(diff) < 0.05 ? '<b>' + T.same + '</b>' :
      '<b>' + (diff > 0 ? T.better_fba : T.better_fbm) + ' ' + money(Math.abs(diff)) + '</b> · ' + T.permonth + ' ' + money(Math.abs(diff) * sold);
    v.className = 'card acverdict ' + (diff > 0 ? 'fba' : 'fbm');
  }

  var GUESS = [[/pet|宠物|猫|狗/, 'pet'], [/toy|玩具/, 'toys'], [/baby|婴|母婴/, 'baby'], [/beauty|美妆|护肤|个护/, 'beauty'], [/furniture|家具/, 'furniture'], [/office|办公/, 'office'],
    [/sport|outdoor|运动|户外/, 'sports'], [/auto|car |汽车|车载/, 'auto'], [/garden|lawn|园艺|草坪|花园/, 'garden'], [/tool|工具|家装|融雪|snow|melt|heat/, 'tools'],
    [/electronic|电子|耳机|充电/, 'electronics'], [/kitchen|home|trash|bin|垃圾桶|厨房|家居|收纳|桶/, 'home']];
  function guessCat(p) { var t = ((p.category || '') + ' ' + (p.name || '') + ' ' + (p.brand || '')).toLowerCase(); for (var i = 0; i < GUESS.length; i++) if (GUESS[i][0].test(t)) return GUESS[i][1]; return ''; }
  function setCat(k) { var c = $('cat'); if (k && c.querySelector('option[value="' + k + '"]')) { c.value = k; if (c._sync) c._sync(); } }
  function note(t) { $('catnote').textContent = t || ''; }

  function fill(id) {
    var p = P.find(function (x) { return String(x.id) === String(id); }); var chips = $('acchips');
    if (!p) { chips.innerHTML = ''; return calc(); }
    var v = function (x) { return x === null || x === undefined ? '' : x; };
    if (p.amz) { setCat(p.amz); note(''); } else { var g = guessCat(p); if (g) { setCat(g); note(T.cat_guess); } else note(''); }
    $('price').value = v(p.price); $('msrp').value = v(p.msrp); $('dl').value = v(p.l); $('dw').value = v(p.w); $('dh').value = v(p.h); $('wt').value = v(p.kg);
    $('cogs').value = p.cost !== null && p.cost !== undefined ? Number(p.cost).toFixed(2) : '';
    $('inbound').value = v(p.inbound); $('fbm_ship').value = v(p.fbm_ship); $('wh_rate').value = p.wh_rate ? Number(p.wh_rate).toFixed(2) : '';
    document.querySelectorAll('.ads').forEach(function (i) { i.value = p.ads ? (p.ads > 1 ? p.ads : p.ads * 100) : ''; });
    document.querySelectorAll('.ret').forEach(function (i) { i.value = p.ret ? (p.ret > 1 ? p.ret : p.ret * 100) : ''; });
    if (p.sold30) { $('sold').value = p.sold30; }
    $('stored').value = Math.max((p.fba || 0), 1);
    chips.innerHTML = '<span>' + T.stock + ' ' + (p.fba + p.local) + '</span><span>' + T.fba + ' ' + p.fba + '</span><span>' + T.local + ' ' + p.local + '</span><span>' + T.sold30 + ' ' + p.sold30 + '</span>' + (p.brand ? '<span>' + p.brand + '</span>' : '');
    calc();
  }

  document.querySelectorAll('.acseason button').forEach(function (b) {
    b.addEventListener('click', function () { season = b.getAttribute('data-s'); document.querySelectorAll('.acseason button').forEach(function (x) { x.classList.toggle('on', x === b); }); calc(); });
  });
  var m = new Date().getMonth(); if (m >= 9) document.querySelector('.acseason [data-s=peak]').click();
  $('acp').addEventListener('change', function () { fill(this.value); });
  $('cat').addEventListener('change', function () {                    // a category picked for a product is remembered on that product
    var id = $('acp').value; calc(); if (!id) return;
    var k = this.value, p = P.find(function (x) { return String(x.id) === String(id); }); if (p) p.amz = k;
    fetch('/tools/amazon-calc/cat', { method: 'POST', credentials: 'same-origin', headers: { 'Content-Type': 'application/x-www-form-urlencoded' },
      body: '_csrf=' + encodeURIComponent(D.getAttribute('data-c')) + '&id=' + encodeURIComponent(id) + '&cat=' + encodeURIComponent(k) })
      .then(function (r) { note(r.ok ? T.cat_saved : ''); }).catch(function () {});
  });
  document.addEventListener('input', function (e) { if (e.target.closest('.acpick, .accol')) calc(); });
  document.addEventListener('change', function (e) { if (e.target.closest('.acpick, .accol')) calc(); });
  fill($('acp').value);
})();
