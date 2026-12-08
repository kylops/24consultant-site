// turns <select data-combo> into a type-to-search box: type a few letters and the matching options pop up;
// the real <select> stays in the page (hidden), so the page's own code keeps reading its value and 'change' event.
(function () {
  function init(sel) {
    if (sel.dataset.comboDone) return; sel.dataset.comboDone = '1';
    var wrap = document.createElement('span'); wrap.className = 'combo';
    var inp = document.createElement('input'); inp.type = 'text'; inp.className = 'combo-in'; inp.autocomplete = 'off'; inp.spellcheck = false;
    inp.placeholder = sel.getAttribute('data-ph') || 'Type to search…';
    var list = document.createElement('div'); list.className = 'combo-list'; list.hidden = true;
    sel.parentNode.insertBefore(wrap, sel); wrap.appendChild(inp); wrap.appendChild(list); wrap.appendChild(sel); sel.hidden = true;
    // a hidden required <select> can't show the browser's "please choose" bubble, so the visible box carries it
    if (sel.required) { sel.required = false; inp.required = true; sel.dataset.comboReq = '1'; }
    var opts = [].map.call(sel.options, function (o) { return { v: o.value, t: o.textContent, k: o.textContent.toLowerCase() }; });
    var act = -1, items = [];
    function label() { var o = sel.selectedOptions[0]; return o && o.value ? o.textContent : ''; }
    function sync() { inp.value = label(); }
    function render(q) {
      var words = q.toLowerCase().split(/\s+/).filter(Boolean);
      items = opts.filter(function (o) { return !words.length || words.every(function (w) { return o.k.indexOf(w) >= 0; }); });
      list.innerHTML = ''; act = -1;
      items.slice(0, 50).forEach(function (o, i) {
        var d = document.createElement('div'); d.className = 'combo-opt' + (o.v === sel.value ? ' on' : ''); d.textContent = o.t; d.setAttribute('data-i', i);
        list.appendChild(d);
      });
      if (!items.length) { var n = document.createElement('div'); n.className = 'combo-none'; n.textContent = sel.getAttribute('data-none') || 'No match'; list.appendChild(n); }
      else if (items.length > 50) { var m = document.createElement('div'); m.className = 'combo-none'; m.textContent = '… ' + (items.length - 50); list.appendChild(m); }
      list.hidden = false;
    }
    function pick(o) {
      sel.value = o.v; sync(); list.hidden = true;
      sel.dispatchEvent(new Event('change', { bubbles: true }));
    }
    function move(d) {
      var els = list.querySelectorAll('.combo-opt'); if (!els.length) return;
      if (act >= 0) els[act].classList.remove('hot');
      act = (act + d + els.length) % els.length; els[act].classList.add('hot'); els[act].scrollIntoView({ block: 'nearest' });
    }
    inp.addEventListener('focus', function () { inp.select(); render(''); });
    inp.addEventListener('input', function () { render(inp.value); });
    inp.addEventListener('keydown', function (e) {
      if (e.key === 'ArrowDown') { e.preventDefault(); if (list.hidden) render(inp.value); else move(1); }
      else if (e.key === 'ArrowUp') { e.preventDefault(); move(-1); }
      else if (e.key === 'Enter') { if (!list.hidden) { e.preventDefault(); var i = act >= 0 ? act : 0; if (items[i]) pick(items[i]); } }
      else if (e.key === 'Escape') { list.hidden = true; sync(); }
    });
    list.addEventListener('mousedown', function (e) {
      var d = e.target.closest('.combo-opt'); if (!d) return; e.preventDefault(); pick(items[+d.getAttribute('data-i')]);
    });
    inp.addEventListener('blur', function () {
      list.hidden = true;
      if (!inp.value.trim() && sel.value) pick(opts[0]);       // emptied the box = go back to "none"
      else sync();
    });
    sel.addEventListener('change', sync); sel._sync = sync;
    sync();
  }
  function all(root) { (root && root.querySelectorAll ? root : document).querySelectorAll('select[data-combo]').forEach(init); }
  // for rows copied with cloneNode: take the <select> back out of the copied search box, then build a fresh one
  function reset(root) {
    root.querySelectorAll('.combo').forEach(function (w) {
      var sel = w.querySelector('select'); if (!sel) { w.remove(); return; }
      w.parentNode.insertBefore(sel, w); w.remove(); sel.hidden = false; delete sel.dataset.comboDone;
      if (sel.dataset.comboReq) { sel.required = true; delete sel.dataset.comboReq; }
    });
    all(root);
  }
  window.combo = { init: all, reset: reset };
  if (document.readyState === 'loading') document.addEventListener('DOMContentLoaded', all); else all();
})();
