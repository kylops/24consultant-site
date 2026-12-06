
(function(){
var T=[
 ['confirm_loading','确认装柜日期','请和工厂确认 {code} 的装柜日期，填到批次“装柜 / 发货”步骤，确认后勾选“日期已与对方确认”。',2],
 ['confirm_prod','确认生产进度','请和 {sup} 确认 {code} 的生产进度和完成日期，填到“生产”步骤。',2],
 ['inspection','安排出货前验货','请安排 {code} 的出货前验货，验货报告上传到“生产”步骤。',5],
 ['balance','支付尾款','请支付 {code} 的尾款，付款后在“订货”步骤录入费用并上传水单。',3],
 ['contract','上传合同 / PI','请把 {code} 的合同和形式发票上传到“订货”步骤，并填写合同号。',1],
 ['booking','订舱 / 货代报价','请为 {code} 找货代报价并订舱，报价和订舱确认上传到“装柜 / 发货”步骤。',3],
 ['bl','上传提单和装箱单','请把 {code} 的提单、装箱单上传到“装柜 / 发货”步骤，并填写柜号和提单号。',1],
 ['eta','确认船期和到港日期','请向货代确认 {code} 的开船日期和预计到港日期，填到“海运”步骤。',2],
 ['receipts','补齐收据','请把 {code} 还缺的收据补传到对应的费用。',3],
 ['sample','寄样品','请安排寄样品，数量和地址见下面说明，快递单号写在批次备注里。\n数量：\n地址：',3],
 ['custom','其他（自己写）','',0]];
var tpl=document.getElementById('tpl'),title=document.getElementById('tdtitle'),body=document.getElementById('tdbody'),due=document.getElementById('tddue'),ord=document.getElementById('tdord'),who=document.getElementById('tdwho'),cur=null,edited=false;
function iso(d){return d.toISOString().slice(0,10)}
function plus(n){var d=new Date();d.setDate(d.getDate()+n);return iso(d)}
function weekday(w){var d=new Date();var k=(w-d.getDay()+7)%7||7;d.setDate(d.getDate()+k);return iso(d)}
function fill(t){var o=ord.options[ord.selectedIndex],code=o&&o.value?o.dataset.code:'这批货',sup=o&&o.value&&o.dataset.sup?o.dataset.sup:'工厂';return t.replace(/\{code\}/g,code).replace(/\{sup\}/g,sup)}
function pick(t,btn){cur=t;[].forEach.call(tpl.children,function(c){c.classList.toggle('on',c===btn)});
 if(t[0]==='custom'){title.value='';body.value='';title.focus()}else{title.value=t[1];body.value=fill(t[2]);if(t[3]&&!due.value)due.value=plus(t[3])}edited=false;prev()}
T.forEach(function(t){var b=document.createElement('button');b.type='button';b.className='chip2';b.textContent=t[1];b.onclick=function(){pick(t,b)};tpl.appendChild(b)});
[['今天',0],['明天',1],['3 天内',3],['本周五','fri'],['下周一','mon']].forEach(function(x){var b=document.createElement('button');b.type='button';b.className='chip2';b.textContent=x[0];b.onclick=function(){due.value=x[1]==='fri'?weekday(5):x[1]==='mon'?weekday(1):plus(x[1]);prev()};document.getElementById('duechips').appendChild(b)});
body.oninput=function(){edited=true;prev()};
ord.onchange=function(){if(cur&&!edited&&cur[2])body.value=fill(cur[2]);prev()};
[title,due,who].forEach(function(e){e.addEventListener('input',prev);e.addEventListener('change',prev)});
document.querySelectorAll('#tdf input[type=checkbox]').forEach(function(e){e.onchange=prev});
function prev(){var p=document.getElementById('tdprev');if(!title.value){p.hidden=true;return}p.hidden=false;
 var urg=document.querySelector('#tdf input[name=urgent]').checked,o=ord.options[ord.selectedIndex];
 var t=(urg?'🔴 紧急待办：':'新待办：')+title.value+(o&&o.value&&title.value.indexOf(o.dataset.code)<0?' · '+o.dataset.code:'');
 var l=['📌 '+title.value];if(o&&o.value)l.push('批次：'+o.dataset.code+(o.dataset.sup?' · '+o.dataset.sup:''));if(due.value)l.push('⏰ 截止：'+due.value);
 l.push('派给：'+who.options[who.selectedIndex].text);if(body.value)l.push('',body.value);
 document.getElementById('pvt').textContent=t;document.getElementById('pvb').textContent=l.join('\n')}
})();
