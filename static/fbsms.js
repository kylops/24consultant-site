// Sign in with an SMS code sent by Google Firebase (Phone Auth). The server first checks the number and
// today's free allowance (/login/sms/start); Firebase sends the code; the ID token goes back to the server.
(function () {
  var box = document.getElementById('fbsms'); if (!box) return;
  var cfg = JSON.parse(box.getAttribute('data-cfg')), csrf = box.getAttribute('data-csrf'), next = box.getAttribute('data-next') || '/';
  var T = JSON.parse(box.getAttribute('data-t'));
  var f1 = document.getElementById('fbstep1'), f2 = document.getElementById('fbstep2'), f3 = document.getElementById('fbstep3');
  var msg = document.getElementById('fbmsg'), conf = null, phone = '';
  function say(t, bad) { msg.textContent = t || ''; msg.className = 'sm ' + (bad ? 'red' : 'muted'); }
  function post(url, data) {
    var fd = new FormData(); fd.append('_csrf', csrf); for (var k in data) fd.append(k, data[k]);
    return fetch(url, { method: 'POST', body: fd, credentials: 'same-origin' }).then(function (r) { return r.json(); });
  }
  firebase.initializeApp(cfg);
  var auth = firebase.auth(); auth.useDeviceLanguage();
  var verifier = new firebase.auth.RecaptchaVerifier('fbsend', { size: 'invisible' });
  f1.addEventListener('submit', function (e) {
    e.preventDefault(); say(T.sending);
    var b = f1.querySelector('button'); b.disabled = true;
    post('/login/sms/start', { cc: f1.cc.value, phone: f1.phone.value }).then(function (r) {
      if (!r.ok) { b.disabled = false; return say(r.error || T.fail, true); }
      phone = r.phone;
      if (r.mode === 'email') {                       // today's free SMS are used up: the code went by email
        f1.hidden = true; f3.hidden = false; f3.phone.value = phone;
        return say(T.emailed + (r.to ? ' ' + r.to : ''));
      }
      if (r.mode === 'none') { f1.hidden = true; f2.hidden = false; conf = null; return say(T.sent); }
      return auth.signInWithPhoneNumber(phone, verifier).then(function (c) {
        conf = c; f1.hidden = true; f2.hidden = false; say(T.sent); f2.code.focus();
      });
    }).catch(function (err) { b.disabled = false; say(T.fail + (err && err.code ? ' (' + err.code + ')' : ''), true); });
  });
  f2.addEventListener('submit', function (e) {
    e.preventDefault();
    if (!conf) return say(T.wrong, true);
    var b = f2.querySelector('button'); b.disabled = true; say(T.checking);
    conf.confirm(f2.code.value.trim()).then(function (res) { return res.user.getIdToken(); })
      .then(function (tok) { return post('/login/sms/firebase', { id_token: tok, next: next }); })
      .then(function (r) {
        auth.signOut();
        if (r.ok) location.href = r.next || '/'; else { b.disabled = false; say(r.error || T.wrong, true); }
      }).catch(function () { b.disabled = false; say(T.wrong, true); });
  });
})();
