(function(){var l=document.querySelector('.hv-legs');if(!l)return;var b=[].slice.call(l.querySelectorAll('button'));
function go(i,f){b.forEach(function(x,j){var on=j===i;x.setAttribute('aria-selected',on);x.tabIndex=on?0:-1;document.getElementById(x.getAttribute('aria-controls')).hidden=!on});if(f)b[i].focus()}
b.forEach(function(x,i){x.addEventListener('click',function(){go(i)})});
l.addEventListener('keydown',function(e){var i=b.indexOf(document.activeElement);if(i<0)return;var k=e.key;if(k=='ArrowDown'||k=='ArrowRight'){e.preventDefault();go((i+1)%b.length,1)}else if(k=='ArrowUp'||k=='ArrowLeft'){e.preventDefault();go((i+b.length-1)%b.length,1)}});})();
