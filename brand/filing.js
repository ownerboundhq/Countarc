'use strict';
const $ = id => document.getElementById(id);
const labels = {
  101:'Sales and other revenue',103:'GST/HST collected or collectible',
  104:'Additions to net tax',105:'Total tax and additions',
  106:'Eligible input tax credits',107:'Deductions from net tax',
  108:'Credits and deductions',109:'Net tax',110:'Instalments and annual filer payments',
  111:'Rebates',112:'Total other credits','113A':'Balance','113B':'Other debits',
  '113C':'Final balance',114:'Refund claimed',115:'Payment due',
  205:'Tax on real property or emission allowances',405:'Other self-assessed tax'
};
const sources = [101,103,106,104,107,110,111,205,405];
const order = [101,103,104,105,106,107,108,109,110,111,112,'113A',205,405,'113B','113C',114,115];
const cad = cents => (cents/100).toLocaleString('en-CA',{style:'currency',currency:'CAD'});
function calculate(t){
  t[105]=t[103]+t[104];
  t[108]=t[106]+t[107];
  t[109]=t[105]-t[108];
  t[112]=t[110]+t[111];
  t['113A']=t[109]-t[112];
  t['113B']=t[205]+t[405];
  t['113C']=t['113A']+t['113B'];
  t[114]=Math.max(0,-t['113C']);
  t[115]=Math.max(0,t['113C']);
  return t;
}
for(const [i,k] of sources.entries()){
  const label=document.createElement('label');
  label.className='row';
  label.textContent=k+' · '+labels[k];
  const input=document.createElement('input');
  input.id='l'+k;
  input.inputMode='decimal';
  input.pattern='[0-9]{1,10}([.][0-9]{1,2})?';
  input.title='Use up to ten digits and two decimals, without commas or currency signs.';
  input.required=i<3;
  label.append(input);
  $(i<3?'required':'optional').append(label);
}
const now=new Date();
const today=new Date(now-now.getTimezoneOffset()*60000).toISOString().slice(0,10);
$('start').max=$('end').max=today;
function render(review=false){
  const start=$('start'),end=$('end');
  const days=(end.valueAsNumber-start.valueAsNumber)/86400000;
  end.setCustomValidity(days<0||days>370?'Check the order and length of your reporting period.':'');
  if(!review) $('check').checked=false;
  $('review').hidden=true;
  $('balance').textContent='Estimated balance';
  $('total').textContent='—';
  $('lines').textContent='Complete the period and enter valid amounts to see the calculation.';
  if([start,end,...sources.map(k=>$('l'+k))].some(x=>!x.validity.valid))return;
  const amounts={};
  for(const k of sources){
    const [whole,part='']=$('l'+k).value.split('.');
    amounts[k]=Number(whole)*100+Number(part.padEnd(2,'0'));
  }
  const t=calculate(amounts);
  $('balance').textContent=t[114]?'Estimated refund':t[115]?'Estimated amount owing':'Zero balance';
  $('total').textContent=cad(t[114]||t[115]);
  $('lines').textContent=start.value+' to '+end.value;
  for(const k of review?order:[105,108,109,112,'113B','113C']){
    const div=document.createElement('div'), b=document.createElement('b');
    div.className='row';
    div.textContent=k+' · '+labels[k];
    b.textContent=cad(t[k]);
    div.append(b);
    $('lines').append(div);
  }
  $('review').hidden=!review;
  if(review)$('review').focus();
}
$('draft').oninput=e=>{if(e.target!==$('check')||!e.target.checked)render()};
$('draft').addEventListener('invalid',e=>{if($('extra').contains(e.target))$('extra').open=true},true);
$('draft').onsubmit=e=>{e.preventDefault();render(true)};
$('draft').onreset=e=>{
  if(!confirm('Clear this draft?')){e.preventDefault();return}
  setTimeout(()=>render(),0);
};
$('print').onclick=()=>window.print();
window.onbeforeprint=()=>{if($('review').hidden)$('state').textContent='INCOMPLETE PREVIEW · NOT FILED'};
window.onafterprint=()=>$('state').textContent='DRAFT · NOT FILED';

// Local nearest-neighbour intent classification. Only curated help is displayed.
const topics=[
  ['sales revenue turnover|income before tax|what goes on 101','101 · Start with sales and other revenue excluding GST/HST for the regular method. Verify exclusions in the CRA instructions.'],
  ['tax collected collectible|tax charged on sales|103','103 · Use GST/HST collected or collectible for the period. Countarc does not infer tax from gross sales.'],
  ['itc itcs|input tax credits|tax on purchases|106','106 · Enter verified eligible input tax credits. Do not enter the full cost of purchases.'],
  ['net tax calculated|calculate net tax|109|105|108','109 · Subtract credits and deductions (108) from tax and additions (105).'],
  ['refund owing|balance due|payment due|how much do i owe|114|115|113c','113C · Net tax minus other credits plus other debits. A negative balance goes to 114 and a positive balance to 115.'],
  ['submit return|file online|where do i file|cra account','Review your draft, then open the CRA filing instructions. Countarc cannot transmit your return.'],
  ['reporting period|start date|end date','Use the reporting period shown in your CRA account. Check your actual filing dates separately.']
];
const words=s=>new Set(s.toLowerCase().match(/[a-z0-9]+/g)?.filter(w=>!['how','is','what','the','my','a','on','i','do','to','of'].includes(w))||[]);
function classify(q){
  const query=words(q);
  const fallback='Check the CRA instructions below. Try a line number or a short topic such as “input tax credits”.';
  const codes=[...query].filter(w=>/^\d/.test(w));
  if(codes.length){
    const k=codes[0].toUpperCase();
    if(codes.length!==1||!labels[k])return fallback;
    return topics.find(([samples])=>samples.split('|').includes(k.toLowerCase()))?.[1]||k+' · '+labels[k]+'. See the CRA instructions for details.';
  }
  const ranking=topics.map(([samples,answer])=>({
    answer, score:Math.max(...samples.split('|').map(sample=>{
      const ref=words(sample);
      const overlap=[...ref].filter(w=>query.has(w)).length;
      return overlap/Math.sqrt(ref.size*query.size||1);
    }))
  })).sort((a,b)=>b.score-a.score);
  return ranking[0].score>=0.55 && ranking[0].score>ranking[1].score ? ranking[0].answer : fallback;
}
$('ask').onsubmit=e=>{e.preventDefault();$('answer').textContent=classify($('question').value)};
