(function(){var l=document.querySelector('.hv-legs');if(!l)return;var b=[].slice.call(l.querySelectorAll('button'));
function go(i,f){b.forEach(function(x,j){var on=j===i;x.setAttribute('aria-selected',on);x.tabIndex=on?0:-1;document.getElementById(x.getAttribute('aria-controls')).hidden=!on});if(f)b[i].focus()}
b.forEach(function(x,i){x.addEventListener('click',function(){go(i)})});
l.addEventListener('keydown',function(e){var i=b.indexOf(document.activeElement);if(i<0)return;var k=e.key;if(k=='ArrowDown'||k=='ArrowRight'){e.preventDefault();go((i+1)%b.length,1)}else if(k=='ArrowUp'||k=='ArrowLeft'){e.preventDefault();go((i+b.length-1)%b.length,1)}});})();
(function(){var bar=document.querySelector('.hv-bar');if(!bar)return;var b=[].slice.call(bar.querySelectorAll('button'));var mq=window.matchMedia('(max-width:860px)');
function show(i,focus,scroll){b.forEach(function(x,j){var on=j===i;x.setAttribute('aria-selected',on);x.tabIndex=on?0:-1;document.getElementById(x.getAttribute('aria-controls')).hidden=mq.matches&&!on});
 if(focus)b[i].focus();if(scroll){var s=bar.closest('section');window.scrollTo({top:s.getBoundingClientRect().top+window.scrollY-60,behavior:'smooth'})}}
b.forEach(function(x,i){x.addEventListener('click',function(){show(i)})});
bar.addEventListener('keydown',function(e){var i=b.indexOf(document.activeElement);if(i<0)return;if(e.key=='ArrowRight'){e.preventDefault();show((i+1)%4,1)}else if(e.key=='ArrowLeft'){e.preventDefault();show((i+3)%4,1)}});
document.querySelectorAll('.hv-next').forEach(function(n){n.addEventListener('click',function(){show(+n.dataset.to,0,1)})});
function sync(){var i=b.findIndex(function(x){return x.getAttribute('aria-selected')=='true'});show(i<0?0:i)}
mq.addEventListener?mq.addEventListener('change',sync):mq.addListener(sync);sync();})();
