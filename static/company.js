// show only the tax / bank fields of the chosen country; copy buttons
(function () {
  var f = document.getElementById('coform'), s = document.getElementById('coctry');
  function apply() {
    var c = s ? s.value : f.getAttribute('data-country');
    f.querySelectorAll('[data-reg]').forEach(function (el) {
      var r = el.getAttribute('data-reg');
      el.hidden = !(r === c || (r === 'CA' && c === 'QC'));
    });
  }
  if (f) { apply(); if (s) s.addEventListener('change', apply); }
  document.addEventListener('click', function (e) {
    var b = e.target.closest('.cpy'); if (!b) return;
    e.preventDefault();
    try { navigator.clipboard.writeText(b.getAttribute('data-copy')); b.textContent = '✓'; setTimeout(function () { b.textContent = '⧉'; }, 1200); } catch (x) {}
  });
})();
