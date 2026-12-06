/* passkeys: registration on /me/notify, sign-in on /login */
(function () {
  function d(s) { s = s.replace(/-/g, '+').replace(/_/g, '/'); var r = atob(s + '==='.slice((s.length + 3) % 4)), a = new Uint8Array(r.length); for (var i = 0; i < r.length; i++) a[i] = r.charCodeAt(i); return a.buffer; }
  function e(buf) { var a = new Uint8Array(buf), s = ''; for (var i = 0; i < a.length; i++) s += String.fromCharCode(a[i]); return btoa(s).replace(/\+/g, '-').replace(/\//g, '_').replace(/=+$/, ''); }
  function post(url, csrf, o) { var f = new FormData(); f.append('_csrf', csrf); for (var k in (o || {})) f.append(k, o[k]); return fetch(url, { method: 'POST', body: f, credentials: 'same-origin' }).then(function (r) { return r.json(); }); }
  var ok = !!(window.PublicKeyCredential && navigator.credentials);

  var add = document.getElementById('pkadd');
  if (add) {
    var m1 = document.getElementById('pkmsg');
    if (!ok) { add.disabled = true; m1.textContent = add.dataset.nosup; }
    add.onclick = function () {
      m1.textContent = '';
      post('/passkey/reg/options', add.dataset.csrf).then(function (o) {
        o.challenge = d(o.challenge); o.user.id = d(o.user.id);
        (o.excludeCredentials || []).forEach(function (c) { c.id = d(c.id); });
        return navigator.credentials.create({ publicKey: o });
      }).then(function (c) {
        return post('/passkey/reg/verify', add.dataset.csrf, { cred: JSON.stringify({ id: c.id, response: { clientDataJSON: e(c.response.clientDataJSON), attestationObject: e(c.response.attestationObject) } }) });
      }).then(function (j) { if (j.ok) location.reload(); else m1.textContent = j.error; })
        .catch(function () { m1.textContent = add.dataset.fail; });
    };
  }

  var go = document.getElementById('pkgo');
  if (go && ok) {
    var box = document.getElementById('pkbox'), m2 = document.getElementById('pkmsg2');
    box.hidden = false;
    go.onclick = function () {
      m2.textContent = '';
      post('/passkey/login/options', go.dataset.csrf).then(function (o) {
        o.challenge = d(o.challenge);
        return navigator.credentials.get({ publicKey: o });
      }).then(function (c) {
        var nx = new URLSearchParams(location.search).get('next') || '/';
        return post('/passkey/login/verify', go.dataset.csrf, { next: nx, cred: JSON.stringify({ id: c.id, response: { clientDataJSON: e(c.response.clientDataJSON), authenticatorData: e(c.response.authenticatorData), signature: e(c.response.signature) } }) });
      }).then(function (j) { if (j.ok) location.href = j.next; else m2.textContent = j.error; })
        .catch(function () { m2.textContent = go.dataset.fail; m2.className = 'pkhelp'; });
    };
  }
})();
