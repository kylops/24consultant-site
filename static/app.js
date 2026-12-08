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

(function(){
  // quick-add pop-up: add a product / partner / warehouse / template without leaving the page
  var M=document.getElementById('qmodal');if(!M)return;
  var cur=null,F=document.getElementById('qform'),E=document.getElementById('qerr'),lab=(document.getElementById('qlabel')||{}).textContent||'+';
  function close(){M.hidden=true;cur=null;document.body.classList.remove('modal-open')}
  function open(kind,target){
    var t=document.getElementById('qt-'+kind);if(!t)return;cur={kind:kind,target:target};
    var c=t.content.cloneNode(true),h=c.querySelector('.qt');document.getElementById('qtitle').textContent=h?h.textContent:'';if(h)h.remove();
    var f=document.getElementById('qfields');f.innerHTML='';f.appendChild(c);E.hidden=true;M.hidden=false;document.body.classList.add('modal-open');
    var i=f.querySelector('input:not([type=hidden]),select');if(i)setTimeout(function(){i.focus()},50)}
  document.addEventListener('click',function(e){
    var b=e.target.closest('[data-qbtn]');
    if(b){e.preventDefault();var tg=b.getAttribute('data-target'),els=[].slice.call(document.querySelectorAll(tg));
      var pick=els.filter(function(x){return !x.value})[0]||els[0];open(b.getAttribute('data-qbtn'),pick);return}
    if(e.target.closest('[data-qclose]')||e.target===M)close()});
  document.addEventListener('keydown',function(e){if(e.key==='Escape'&&!M.hidden)close()});
  F.addEventListener('submit',function(e){
    e.preventDefault();if(!cur)return;var btn=F.querySelector('button.btn');btn.disabled=true;
    fetch('/api/quick/'+cur.kind,{method:'POST',body:new FormData(F),credentials:'same-origin'}).then(function(r){return r.json().catch(function(){return{ok:false,error:'Error'}})}).then(function(j){
      btn.disabled=false;
      if(!j.ok){E.textContent=j.error||'Error';E.hidden=false;return}
      var kind=cur.kind;
      document.querySelectorAll('select[data-quick="'+kind+'"]').forEach(function(s){
        var o=document.createElement('option');o.value=j.id;o.textContent=j.label;if(j.sup)o.setAttribute('data-sup',j.sup);s.appendChild(o)});
      if(cur.target){cur.target.value=j.id;cur.target.dispatchEvent(new Event('change',{bubbles:true}))}
      close()}).catch(function(){btn.disabled=false;E.textContent='Network error';E.hidden=false})});
  document.querySelectorAll('.qadd').forEach(function(b){if(!b.textContent.trim())b.textContent=lab});
})();
(function(){
  // interactive price calculator on the pricing page (all numbers are CAD)
  var box=document.getElementById('pcalc');if(!box)return;var D=JSON.parse(box.getAttribute('data-d'));
  function v(id){var x=parseFloat((document.getElementById(id)||{}).value);return isNaN(x)?0:x}
  function chk(id){var e=document.getElementById(id);return e&&e.checked}
  function m(n){return (n<0?'-':'')+'$'+Math.abs(n).toFixed(2)}
  function run(){
    var list=v('c-price'),pct=v('c-coupon-pct')/100,flat=v('c-coupon-flat'),dealOn=chk('c-deal'),deal=v('c-deal-pct')/100;
    var cfg=D.cfg,ch=document.querySelector('input[name=c-ch]:checked').value;
    var pay=list;if(dealOn)pay=pay*(1-deal);                       // price the shopper sees after the deal
    var cpn=pay*pct+flat;pay=Math.max(pay-cpn,0);                  // shopper pays after the coupon
    var seller=Math.max(list,0)*(dealOn?(1-deal):1);               // listed price used for referral fee: Amazon charges on the price before the coupon
    var ref=seller*D.ref;
    var cfee=(pct>0||flat>0)?(cfg.coupon_fixed/Math.max(v('c-units'),1)+pay*cfg.coupon_var):0;
    var dfee=dealOn?(cfg.deal_day*Math.max(v('c-days'),1)/Math.max(v('c-units'),1)+pay*cfg.deal_var):0;
    var ads=pay*D.ads,ret=pay*D.ret;
    var fixed=(ch==='fba')?D.landed+D.local_fba+D.fba_inbound+D.fba_fee+D.fba_store:D.landed+D.local_fbm+D.fbm_ship;
    var profit=pay-ref-cfee-dfee-ads-ret-fixed;
    var rows=[['买家实付',pay],['亚马逊佣金（按券前价）',-ref],['优惠券费',-cfee],['活动费（摊到每件）',-dfee],['广告',-ads],['退货损耗',-ret],['落地成本',-D.landed],
      ['仓储（本地 / FBA 库）',-(ch==='fba'?D.local_fba+D.fba_store:D.local_fbm)],[ch==='fba'?'FBA 配送 + 入仓':'自发货运费',-(ch==='fba'?D.fba_fee+D.fba_inbound:D.fbm_ship)]];
    document.getElementById('c-rows').innerHTML=rows.map(function(r){return '<tr><td>'+r[0]+'</td><td class="r '+(r[1]<0?'':'')+'">'+m(r[1])+'</td></tr>'}).join('');
    var el=document.getElementById('c-profit');el.textContent=m(profit)+(pay>0?'  ('+(profit/pay*100).toFixed(1)+'%)':'');el.className=profit<0?'neg':'';
    var d=1-D.ref-D.ads-D.ret-cfg.coupon_var*((pct>0||flat>0)?1:0)-cfg.deal_var*(dealOn?1:0);
    document.getElementById('c-note').textContent=''}
  box.addEventListener('input',run);box.addEventListener('change',run);run();
})();

(function(){
  var tip=document.getElementById('gtip');if(!tip)return;
  document.addEventListener('mousemove',function(e){
    var b=e.target.closest&&e.target.closest('[data-tip]');
    if(!b){tip.hidden=true;return}
    tip.textContent=b.getAttribute('data-tip');tip.hidden=false;
    var x=e.clientX+14,y=e.clientY+16;if(x+tip.offsetWidth>window.innerWidth-8)x=e.clientX-tip.offsetWidth-14;
    tip.style.left=x+'px';tip.style.top=y+'px'});
  // phones: tap a bar to see its details, tap anywhere else to close; open each chart scrolled to today
  function place(b){var r=b.getBoundingClientRect();tip.textContent=b.getAttribute('data-tip');tip.hidden=false;
    var x=Math.max(8,Math.min(r.left+r.width/2-tip.offsetWidth/2,window.innerWidth-tip.offsetWidth-8)),y=r.bottom+8;
    if(y+tip.offsetHeight>window.innerHeight-70)y=r.top-tip.offsetHeight-8;tip.style.left=x+'px';tip.style.top=y+'px'}
  document.addEventListener('click',function(e){var b=e.target.closest&&e.target.closest('[data-tip]');if(b&&matchMedia('(hover:none)').matches){e.preventDefault();place(b)}else if(!b)tip.hidden=true},true);
  document.querySelectorAll('.gbox').forEach(function(g){g.addEventListener('scroll',function(){tip.hidden=true},{passive:true})});
  window.addEventListener('scroll',function(){if(matchMedia('(hover:none)').matches)tip.hidden=true},{passive:true});
  document.querySelectorAll('.gbox').forEach(function(g){if(g.scrollWidth<=g.clientWidth+2)return;var t=g.querySelector('.gtoday');if(!t)return;
    var lab=g.querySelector('.gl'),lw=lab?lab.offsetWidth:0;g.scrollLeft=Math.max(0,t.getBoundingClientRect().left-g.getBoundingClientRect().left-lw-(g.clientWidth-lw)*0.4)});
})();

// phone header "+": small menu of the things you create most
(function(){
  var b=document.getElementById('pbtn'),m=document.getElementById('pmenu');if(!b||!m)return;
  function set(o){m.hidden=!o;b.setAttribute('aria-expanded',o?'true':'false')}
  b.addEventListener('click',function(e){e.stopPropagation();set(m.hidden)});
  document.addEventListener('click',function(e){if(!m.hidden&&!m.contains(e.target))set(false)});
  document.addEventListener('keydown',function(e){if(e.key==='Escape')set(false)});
})();

// sensitive changes: (1) big deletes must be confirmed by typing the record's code; (2) price changes on a product are listed and confirmed
(function () {
  var lg = (document.documentElement.lang || 'zh').slice(0, 2);
  var T = {
    zh: { type: '为了防止误删，请输入 “{c}” 确认：', wrong: '输入的内容不对，没有删除。', price: '你改了这些价格：\n\n{l}\n\n确定保存吗？' },
    en: { type: 'To prevent mistakes, type “{c}” to confirm:', wrong: 'That did not match, so nothing was deleted.', price: 'You changed these prices:\n\n{l}\n\nSave the changes?' },
    fr: { type: 'Pour éviter une erreur, tapez « {c} » pour confirmer :', wrong: 'Ce n’est pas identique : rien n’a été supprimé.', price: 'Vous avez modifié ces prix :\n\n{l}\n\nEnregistrer ?' }
  }[lg] || null;
  if (!T) return;
  document.addEventListener('submit', function (e) {
    var f = e.target, b = e.submitter;
    var code = (b && b.getAttribute('data-type-confirm')) || f.getAttribute('data-type-confirm');
    if (code) {
      var msg = (b && b.getAttribute('data-msg')) || f.getAttribute('data-msg') || '';
      var got = window.prompt((msg ? msg + '\n\n' : '') + T.type.replace('{c}', code), '');
      if (got === null) { e.preventDefault(); return; }
      if (got.trim() !== code) { e.preventDefault(); window.alert(T.wrong); return; }
      return;
    }
    if (f.hasAttribute('data-price-watch') && !(b && b.name === 'act' && b.value === 'delete')) {
      var ch = [];
      f.querySelectorAll('input[data-orig]').forEach(function (i) {
        var a = i.getAttribute('data-orig'), v = i.value.trim();
        if (a !== v && !(a === '' && v === '')) {
          var lab = i.closest('label'); var name = lab ? lab.firstChild.textContent.trim() : i.name;
          ch.push(name + ': ' + (a || '—') + ' → ' + (v || '—'));
        }
      });
      if (ch.length && !window.confirm(T.price.replace('{l}', ch.join('\n')))) e.preventDefault();
    }
  }, true);
})();
