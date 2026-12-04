(function(){var h=document.getElementById("hdr");if(!h)return;var b=h.querySelector(".burger");
function closeAll(){h.classList.remove("nav-open");b.setAttribute("aria-expanded","false");h.querySelectorAll(".has-sub.open").forEach(function(l){l.classList.remove("open");l.querySelector(".chev").setAttribute("aria-expanded","false")})}
b.addEventListener("click",function(){var o=h.classList.toggle("nav-open");b.setAttribute("aria-expanded",o?"true":"false")});
h.querySelectorAll(".chev").forEach(function(c){c.addEventListener("click",function(){var li=c.parentNode,o=!li.classList.contains("open");h.querySelectorAll(".has-sub.open").forEach(function(x){x.classList.remove("open");x.querySelector(".chev").setAttribute("aria-expanded","false")});if(o){li.classList.add("open");c.setAttribute("aria-expanded","true")}})});
document.addEventListener("keydown",function(e){if(e.key==="Escape")closeAll()});
document.addEventListener("click",function(e){if(!h.contains(e.target))closeAll()});
h.querySelectorAll("a").forEach(function(a){a.addEventListener("click",closeAll)});})();
