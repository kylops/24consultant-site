(function(){
  var b=document.body;
  function open(){b.classList.add('nav-open')} function close(){b.classList.remove('nav-open')}
  document.querySelectorAll('[data-open]').forEach(function(x){x.addEventListener('click',open)});
  document.querySelectorAll('[data-close]').forEach(function(x){x.addEventListener('click',close)});
  document.addEventListener('keydown',function(e){if(e.key==='Escape')close()});
  // tables: label each cell with its column header for the mobile card layout
  document.querySelectorAll('table.tbl').forEach(function(t){
    var ths=t.querySelectorAll('thead th'),hs=[].map.call(ths,function(h){return h.textContent.trim()});
    t.querySelectorAll('tbody tr').forEach(function(tr){
      var i=0;[].forEach.call(tr.children,function(td){
        if(td.colSpan>1){td.classList.add('wide');i+=td.colSpan;return}
        td.setAttribute('data-label',hs[i]||'');if(ths[i]&&ths[i].classList.contains('mh'))td.classList.add('mh');
        if(!td.querySelector(':scope > .cv')){var w=document.createElement('div');w.className='cv';while(td.firstChild)w.appendChild(td.firstChild);td.appendChild(w)}
        i++;});
    });
    var wrap=t.closest('.card'); if(wrap)wrap.classList.add('has-tbl');
  });
  // row click: whole row opens its link, but not when tapping a control inside it
  document.querySelectorAll('tr.click').forEach(function(tr){
    tr.removeAttribute('onclick');
    tr.addEventListener('click',function(e){if(e.target.closest('a,button,input,select,textarea,label,form'))return;var a=tr.querySelector('a[href]');if(a)location=a.href});
  });
  // search filter
  document.querySelectorAll('input[data-filter]').forEach(function(inp){
    inp.addEventListener('input',function(){
      var v=inp.value.trim().toLowerCase();
      document.querySelectorAll('main table.tbl:not(.nofilter)').forEach(function(t){
        var shown=0;t.querySelectorAll('tbody tr').forEach(function(tr){
          var hit=!v||tr.textContent.toLowerCase().indexOf(v)>-1;tr.style.display=hit?'':'none';if(hit)shown++;});
        var card=t.closest('.card');if(card){card.style.display=(v&&!shown)?'none':'';var h=card.previousElementSibling;if(h&&h.tagName==='H2')h.style.display=card.style.display;}
      });
    });
  });
  // keep the button that was pressed from being clicked twice
  document.querySelectorAll('form').forEach(function(f){f.addEventListener('submit',function(e){
    var btn=e.submitter||f.querySelector('button.btn');setTimeout(function(){if(!e.defaultPrevented&&btn&&btn.classList.contains('btn')){btn.disabled=true;btn.classList.add('busy')}},0)})});
  // highlight an operation panel reached through #op-...
  if(location.hash.indexOf('#op-')===0){var el=document.querySelector(location.hash);if(el){var s=el.querySelector('select');if(s)setTimeout(function(){s.focus()},300)}}
})();
