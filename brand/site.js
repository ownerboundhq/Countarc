const el = id => document.getElementById(id);
function toggle(open) {
  el('menu').setAttribute('aria-expanded',String(open));
  el('links').classList.toggle('open',open);
}
el('menu').onclick=()=>toggle(!el('links').classList.contains('open'));
el('links').onclick=()=>toggle(false);
document.addEventListener('keydown',e=>{if(e.key==='Escape')toggle(false)});
el('scenario').onchange=()=>{
  const n=el('scenario').selectedIndex;
  el('wave').textContent=['$327.00','−$48.00','$452.00'][n];
  el('bank').textContent=['$125.00','$500.00','$0.00'][n];
  el('result').textContent=['Estimated balance owing · $327.00','Estimated refund · $48.00','Estimated balance owing · $452.00'][n];
};
try {
  const url=new URL(window.COUNTARC_APP_URL);
  if(url.protocol==='https:' || (url.protocol==='http:' && ['localhost','127.0.0.1'].includes(url.hostname))){
    document.querySelectorAll('[data-app]').forEach(a=>a.href=url.origin+a.dataset.app);
    el('beta-copy').textContent='Create your account and choose the records you want to review.';
    el('start').firstChild.textContent='Create account ';
  } else throw Error();
} catch {
  document.querySelectorAll('[data-app="/login"]').forEach(a=>{a.textContent='Desktop guide';a.href=el('start').href});
}
// Rotate a stack of thin crescent sections through a quarter turn.
const arc=el('arc');
for(let n=0;n<40;n++){
  const t=n/39;
  const slice=document.createElementNS('http://www.w3.org/2000/svg','path');
  slice.setAttribute('d','M158 -157 A223 223 0 1 0 158 157 L78 77 A110 110 0 1 1 78 -77 Z');
  slice.setAttribute('transform','translate('+(244+t*146)+' '+(309-t*58)+') scale(.86 1) rotate('+(-32+54*t)+')');
  slice.setAttribute('fill','url(#glass)');
  slice.setAttribute('fill-opacity',n===0?'1':'.23');
  slice.setAttribute('stroke','url(#edge)');
  slice.setAttribute('stroke-width','1.4');
  arc.append(slice);
}
