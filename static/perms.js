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
