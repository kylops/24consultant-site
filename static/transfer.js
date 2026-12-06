// warehouse transfer form: add / remove SKU and cost rows; show what's in stock at the chosen warehouse
(function () {
  var f = document.getElementById('trform'); if (!f) return;
  var from = document.getElementById('trfrom');
  function clone(boxId) {
    var box = document.getElementById(boxId), row = box.firstElementChild.cloneNode(true);
    row.querySelectorAll('input').forEach(function (i) { i.value = ''; });
    row.querySelectorAll('select').forEach(function (s) { if (s.name !== 'ccur') s.selectedIndex = 0; });
    var h = row.querySelector('.trhave'); if (h) h.textContent = '';
    box.appendChild(row); refresh();
  }
  function refresh() {
    var loc = from.value, total = 0;
    f.querySelectorAll('.trline').forEach(function (r) {
      var o = r.querySelector('.trp').selectedOptions[0], h = r.querySelector('.trhave'), q = parseInt(r.querySelector('[name=qty]').value || '0', 10);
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
  f.addEventListener('change', refresh); f.addEventListener('input', refresh); refresh();
})();
