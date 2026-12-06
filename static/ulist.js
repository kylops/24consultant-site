(function(){
  var box=document.getElementById('ulist'); if(!box) return;
  var tb=box.querySelector('tbody'), more=document.getElementById('umore'), q=document.getElementById('usearch'), STEP=+box.dataset.step||10, shown=STEP;
  var rows=[].slice.call(tb.querySelectorAll('tr.urow'));
  function sib(r){ var a=[], n=r.nextElementSibling; while(n&&!n.classList.contains('urow')){a.push(n);n=n.nextElementSibling;} return a; }
  function apply(){
    var t=(q.value||'').trim().toLowerCase(), hit=0, left=0;
    rows.forEach(function(r){
      var ok=!t||r.textContent.toLowerCase().indexOf(t)>-1, vis=false;
      if(ok){ hit++; vis=t?true:hit<=shown; if(!vis) left++; }
      r.hidden=!vis; if(!vis) sib(r).forEach(function(x){x.hidden=true;});
    });
    more.hidden=!(left>0); more.textContent=more.dataset.t.replace('{n}',left);
    document.getElementById('unone').hidden=hit>0;
  }
  q.addEventListener('input',function(){shown=STEP;apply();});
  more.addEventListener('click',function(){shown+=STEP;apply();});
  apply();
})();
