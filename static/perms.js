// When the role in a permission editor changes, preset the module levels to that role's defaults.
document.querySelectorAll('.pform .prole').forEach(function (sel) {
  sel.addEventListener('change', function () {
    var o = sel.options[sel.selectedIndex], p = {};
    try { p = JSON.parse(o.getAttribute('data-p')); } catch (e) {}
    sel.form.querySelectorAll('select[data-m]').forEach(function (s) {
      var v = p[s.getAttribute('data-m')]; if (v !== undefined) s.value = String(v);
      s.disabled = (sel.value === 'admin' || sel.value === 'super');
    });
  });
});
document.addEventListener('click', function (e) {
  var o = e.target.closest('[data-open]'), c = e.target.closest('[data-close]');
  if (o) { var r = document.getElementById(o.getAttribute('data-open')); if (r) { r.hidden = !r.hidden; } var d = o.closest('details'); if (d) d.open = false; }
  if (c) { var r2 = document.getElementById(c.getAttribute('data-close')); if (r2) r2.hidden = true; }
  document.querySelectorAll('details.amenu[open]').forEach(function (d) { if (!d.contains(e.target)) d.open = false; });
});
