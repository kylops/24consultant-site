// warehouse switcher: one tab per warehouse (plus "all"), search box, only the chosen warehouse is open
(function () {
  var box = document.getElementById('whsw'); if (!box) return;
  var tabs = [].slice.call(box.querySelectorAll('#whtabs button')), minis = [].slice.call(box.querySelectorAll('.whmini'));
  var secs = [].slice.call(document.querySelectorAll('.whc')), all = document.getElementById('whall'), q = document.getElementById('whq'), none = document.getElementById('whnone');
  var ids = secs.map(function (s) { return s.getAttribute('data-w'); });
  function show(w, keep) {
    w = String(w); if (w !== 'all' && ids.indexOf(w) < 0) w = 'all';
    secs.forEach(function (s) { s.hidden = s.getAttribute('data-w') !== w; });
    all.hidden = w !== 'all';
    tabs.forEach(function (t) { t.classList.toggle('on', t.getAttribute('data-w') === w); });
    try { localStorage.setItem('wh_sel', w); } catch (e) {}
    if (!keep) { try { history.replaceState(null, '', location.pathname + location.search + (w === 'all' ? '' : '#w' + w)); } catch (e) {} }
    var on = tabs.filter(function (t) { return t.classList.contains('on'); })[0];
    if (on && on.scrollIntoView) on.scrollIntoView({ block: 'nearest', inline: 'center' });
  }
  var nav = document.getElementById('whtabs');
  function toTop() {   // after switching from further down the page, land on the top of the chosen warehouse (just under the sticky tabs)
    var w = tabs.filter(function (t) { return t.classList.contains('on'); })[0], id = w && w.getAttribute('data-w');
    var el = id === 'all' ? all : document.getElementById('wh-' + id); if (!el) return;
    var off = nav.getBoundingClientRect().bottom + 8, y = el.getBoundingClientRect().top;
    if (y < off || y > window.innerHeight * 0.6) window.scrollBy({ top: y - off, behavior: 'smooth' });
  }
  tabs.forEach(function (t) { t.addEventListener('click', function () { show(t.getAttribute('data-w')); toTop(); }); });
  minis.forEach(function (m) { m.addEventListener('click', function (e) { e.preventDefault(); show(m.getAttribute('data-w')); window.scrollTo(0, 0); }); });
  q.addEventListener('input', function () {
    var words = q.value.toLowerCase().split(/\s+/).filter(Boolean), n = 0;
    function ok(el) { var t = el.getAttribute('data-q') || ''; return words.every(function (w) { return t.indexOf(w) >= 0; }); }
    tabs.forEach(function (t) { if (t.getAttribute('data-w') !== 'all') t.hidden = !ok(t); });
    minis.forEach(function (m) { var k = ok(m); m.hidden = !k; if (k) n++; });
    none.hidden = n > 0 || !words.length;
    if (words.length) show('all', true);
  });
  var want = null, h = (location.hash.match(/^#w(\d+)/) || [])[1], ed = new URLSearchParams(location.search).get('edit');
  if (h) want = h; else if (ed && ids.indexOf(ed) >= 0) want = ed;
  else { try { want = localStorage.getItem('wh_sel'); } catch (e) {} }
  if (!want) want = ids.length <= 6 ? ids[0] : 'all';
  show(want, true);
})();
