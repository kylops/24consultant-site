(function(){
  var b=document.getElementById('wscrape'); if(!b) return;
  var box=document.getElementById('wsizes'), url=document.getElementById('wsite');
  function fill(l,w){ document.getElementById('wlen').value=l; document.getElementById('wwid').value=w; var h=document.getElementById('whgt'); if(!h.value) h.value=8; }
  function show(list){
    box.innerHTML=''; if(!list.length) return;
    var p=document.createElement('div'); p.className='muted sm'; p.textContent=b.dataset.pick; box.appendChild(p);
    list.forEach(function(s){
      var c=document.createElement('button'); c.type='button'; c.className='btn ghost sm'; c.style.margin='4px 6px 0 0';
      c.textContent=s.l+' × '+s.w+' ft'+(s.price?'  $'+s.price:''); c.onclick=function(){fill(s.l,s.w)}; box.appendChild(c);
    });
  }
  try{ show(JSON.parse(document.getElementById('wsizesval').value||'[]')); }catch(e){}
  b.onclick=function(){
    var u=url.value.trim(); if(!u) return; var t=b.textContent; b.disabled=true; b.textContent=b.dataset.busy;
    var fd=new FormData(); fd.append('url',u); fd.append('_csrf',b.dataset.csrf);
    fetch(b.dataset.url,{method:'POST',body:fd,credentials:'same-origin'}).then(function(r){return r.json()}).then(function(d){
      b.disabled=false; b.textContent=t;
      if(!d.ok){ box.textContent=b.dataset.fail+(d.error||''); return; }
      if(!d.sizes.length){ box.textContent=b.dataset.none; return; }
      document.getElementById('wsizesval').value=JSON.stringify(d.sizes); show(d.sizes);
    }).catch(function(){ b.disabled=false; b.textContent=t; box.textContent=b.dataset.fail; });
  };
})();
