// warehouse transfer form: add / remove SKU and cost rows; show what's in stock at the chosen warehouse
(function () {
  var f = document.getElementById('trform'); if (!f) return;
  var from = document.getElementById('trfrom');
  function clone(boxId) {
    var box = document.getElementById(boxId), row = box.firstElementChild.cloneNode(true);
    row.querySelectorAll('input').forEach(function (i) { i.value = ''; });
    row.querySelectorAll('select').forEach(function (s) { if (s.name !== 'ccur') s.selectedIndex = 0; });
    var h = row.querySelector('.trhave'); if (h) h.textContent = '';
    box.appendChild(row); if (window.combo) window.combo.reset(row); refresh();
  }
  function refresh() {
    var loc = from.value, total = 0;
    f.querySelectorAll('.trline').forEach(function (r) {
      var o = r.querySelector('.trp').selectedOptions[0], h = r.querySelector('.trhave'), q = parseInt(r.querySelector('[name=qty],[name="qty[]"]').value || '0', 10);
      if (!o || !o.value) { h.textContent = ''; return; }
      var at = {}; try { at = JSON.parse(o.getAttribute('data-at')); } catch (e) {}
      var n = at[loc] || 0; total += q || 0;
      h.textContent = (h.getAttribute('data-l') || '这个仓库有 ') + n;
      h.classList.toggle('red', q > n);
    });
    document.getElementById('trsum').textContent = total ? (total + ' ' + (document.getElementById('trsum').getAttribute('data-u') || '件')) : '';
  }
  document.getElementById('traddline').addEventListener('click', function () { clone('trlines'); });
  document.getElementById('traddcost').addEventListener('click', function () { clone('trcosts'); });
  f.addEventListener('click', function (e) {
    var d = e.target.closest('.trdel'); if (!d) return;
    var row = d.parentNode; if (row.parentNode.children.length > 1) row.remove(); else row.querySelectorAll('input').forEach(function (i) { i.value = ''; });
    refresh();
  });

  // saved suppliers / carriers: a short list under the box (most recent first), search by typing, "show more", and a cross to forget one
  var vendors = []; try { vendors = JSON.parse(f.getAttribute('data-vendors') || '[]'); } catch (e) {}
  var pop = document.createElement('div'); pop.className = 'trpop'; pop.hidden = true; document.body.appendChild(pop);
  var cur = null, STEP = 6, shown = STEP;
  function place() {
    if (!cur) return; var r = cur.getBoundingClientRect();
    pop.style.left = (r.left + window.pageXOffset) + 'px'; pop.style.top = (r.bottom + window.pageYOffset + 2) + 'px'; pop.style.minWidth = r.width + 'px';
  }
  function render() {
    if (!cur) { pop.hidden = true; return; }
    var t = cur.value.trim().toLowerCase();
    var hit = vendors.filter(function (v) { return !t || v.name.toLowerCase().indexOf(t) > -1; });
    pop.innerHTML = '';
    if (!hit.length) { pop.hidden = true; return; }
    hit.slice(0, shown).forEach(function (v) {
      var row = document.createElement('div'); row.className = 'trpi';
      var b = document.createElement('span'); b.className = 'trpn'; b.textContent = v.name;
      var x = document.createElement('button'); x.type = 'button'; x.className = 'trpx'; x.textContent = '✕'; x.title = f.getAttribute('data-rm') || '';
      row.addEventListener('mousedown', function (e) {
        e.preventDefault();
        if (e.target === x) {
          var fd = new FormData(); fd.append('id', v.id); fd.append('_csrf', f.querySelector('[name=_csrf]').value);
          fetch(f.getAttribute('data-del'), { method: 'POST', body: fd, credentials: 'same-origin' });
          vendors = vendors.filter(function (z) { return z.id !== v.id; }); render();
        } else { cur.value = v.name; cur.dispatchEvent(new Event('input', { bubbles: true })); pop.hidden = true; }
      });
      row.appendChild(b); row.appendChild(x); pop.appendChild(row);
    });
    if (hit.length > shown) {
      var m = document.createElement('button'); m.type = 'button'; m.className = 'trpm';
      m.textContent = (f.getAttribute('data-more') || '+') + ' (' + (hit.length - shown) + ')';
      m.addEventListener('mousedown', function (e) { e.preventDefault(); shown += STEP; render(); });
      pop.appendChild(m);
    }
    pop.hidden = false; place();
  }
  f.addEventListener('focusin', function (e) { if (e.target.classList && e.target.classList.contains('trven')) { cur = e.target; shown = STEP; render(); } });
  f.addEventListener('input', function (e) { if (e.target === cur) { shown = STEP; render(); } });
  f.addEventListener('focusout', function (e) { if (e.target === cur) { setTimeout(function () { if (document.activeElement !== cur) { pop.hidden = true; cur = null; } }, 120); } });
  window.addEventListener('resize', place); document.addEventListener('keydown', function (e) { if (e.key === 'Escape') pop.hidden = true; });
  f.addEventListener('change', refresh); f.addEventListener('input', refresh); refresh();
})();
