// Phone fields: country flag + dial code picker, formats as you type, saves the full international number (+15149699517).
(function () {
  if (!window.intlTelInput) return;
  var lang = (document.documentElement.lang || 'en').slice(0, 2);
  var guess = { zh: 'cn', fr: 'ca', en: 'ca' }[lang] || 'ca';
  document.querySelectorAll('input[type=tel]:not([data-noiti])').forEach(function (el) {
    var has = (el.value || '').trim();
    var iti = window.intlTelInput(el, {
      initialCountry: has ? '' : guess,
      countryOrder: ['ca', 'us', 'cn', 'hk', 'fr', 'gb'],
      nationalMode: false,
      formatOnDisplay: true,
      formatAsYouType: true,
      strictMode: true,
      autoPlaceholder: 'aggressive'
    });
    el._iti = iti;
    var form = el.form; if (!form) return;
    // a country-code dropdown next to the field (old login form) is no longer needed
    var cc = form.querySelector('select[name=cc]');
    if (cc) { cc.closest('label') ? cc.closest('label').style.display = 'none' : cc.style.display = 'none'; cc.value = ''; }
    form.addEventListener('submit', function () {
      if (!el.value.trim()) return;
      var n = iti.getNumber();
      if (n) el.value = n;                       // E.164, e.g. +15149699517
    });
  });
})();
