'use strict';
const $=id=>document.getElementById(id);
const countryNames=new Intl.DisplayNames(['en'],{type:'region'});
const currencies=Intl.supportedValuesOf('currency');
const markets={
  CA:['CAD','Canada · GST/HST','regular method, no adjustments or other credits','https://www.canada.ca/en/revenue-agency/services/tax/businesses/topics/gst-hst-businesses/calculate-prepare-report/instructions-preparing-return.html'],
  GB:['GBP','United Kingdom · VAT','standard VAT accounting, no adjustments, imports, reverse charges or EU acquisitions','https://www.gov.uk/guidance/how-to-fill-in-and-submit-your-vat-return-vat-notice-70012'],
  AU:['AUD','Australia · GST','Simpler BAS, GST-inclusive sales, no adjustments','https://www.ato.gov.au/businesses-and-organisations/preparing-lodging-and-paying/business-activity-statements-bas/goods-and-services-tax-gst/simpler-bas-gst-bookkeeping-guide']
};
const common={US:'USD',NZ:'NZD',IN:'INR',JP:'JPY',CN:'CNY',MX:'MXN',BR:'BRL',ZA:'ZAR',SG:'SGD',AE:'AED',CH:'CHF',HK:'HKD',NG:'NGN',PH:'PHP',KE:'KES'};
for(const code of 'AT BE CY DE EE ES FI FR GR HR IE IT LT LU LV MT NL PT SI SK'.split(' '))common[code]='EUR';
for(const code of regions.sort((a,b)=>countryNames.of(a).localeCompare(countryNames.of(b))))$('country').add(new Option(countryNames.of(code),code));
$('currency').add(new Option('Select currency',''));
for(const code of currencies)$('currency').add(new Option(code,code));
let country,market,records=[],files=[],demo=false,digits,unit,fmt;
const globalScope='Record review and ledger export only. Local tax and filing forms are unavailable.';
$('country').onchange=()=>{
  const m=markets[$('country').value];
  $('availability').textContent=m?m[1]+' · Selected domestic lines available':globalScope;
};
function start(code,sample=false){
  country=code;market=markets[code];demo=sample;
  $('landing').hidden=true;$('desk').hidden=false;
  document.querySelector('nav').hidden=true;$('example').hidden=true;
  $('currency').value=market?.[0]||common[code]||'';
  $('badge').textContent=(demo?'Example · Fictional data · ':'')+countryNames.of(code)+' / Business records';
  $('scope').textContent=market?market[1]+' · '+market[2]+'. Other cases receive a ledger only.':globalScope;
  $('heading').focus();window.scrollTo(0,0);
}
$('begin').onsubmit=e=>{e.preventDefault();start($('country').value)};
$('example').onclick=()=>{
  start('GB',true);
  $('from').value='2025-01-01';$('until').value='2025-03-31';
  records=readCSV('date,description,amount,tax\n2025-01-09,Consulting income,4800,800\n2025-02-01,Cloud hosting,-120,20\n2025-02-11,Office supplies,-240,40\n2025-02-11,Office supplies,-240,40\n2025-03-16,Shipping,-60,10','Example.csv');
  openReview();
};
$('reset').onclick=()=>{if(!records.length||confirm('Clear these records and start over?')){window.onbeforeunload=null;location.replace(location.pathname)}};
function choose(list){
  files=Array.from(list);
  $('names').textContent=files.map(x=>x.name).join(' · ');
  $('alert').textContent='';
}
$('files').onchange=e=>choose(e.target.files);
$('drop').ondragover=e=>{e.preventDefault();$('drop').classList.add('over')};
$('drop').ondragleave=()=>$('drop').classList.remove('over');
$('drop').ondrop=e=>{e.preventDefault();$('drop').classList.remove('over');choose(e.dataTransfer.files)};
const today=new Date(Date.now()-new Date().getTimezoneOffset()*60000).toISOString().slice(0,10);
$('from').max=$('until').max=today;
$('settings').onsubmit=async e=>{
  e.preventDefault();
  if($('from').value>$('until').value)return notice('Check the start and end dates.');
  if(!files.length||files.length>12||files.reduce((s,f)=>s+f.size,0)>12e6)return notice('Choose 1–12 files, up to 12 MB combined.');
  const pending=[];
  $('analyze').disabled=true;
  for(const control of $('settings').elements)control.disabled=true;
  try{
    for(const file of files){
      notice('Reading '+file.name+'…');
      if(/\.csv$/i.test(file.name))pending.push(...readCSV(await file.text(),file.name));
      else if(/\.pdf$/i.test(file.name))pending.push(await readInvoice(file));
      else throw Error('Choose CSV or PDF files.');
      if(pending.length>500)throw Error('Limit this batch to 500 transactions.');
    }
    records=pending;notice('');openReview();
  }catch(err){notice('Import stopped. No partial batch accepted. '+err.message+' Check the files or use the CSV template.')}
  finally{for(const control of $('settings').elements)control.disabled=false}
};
function notice(s){$('alert').textContent=s}
function money(v){return fmt.format(v/unit)}
function parse(s){
  if(!/^-?\d{1,10}(?:\.\d+)?$/.test(s))return null;
  const [whole,part='']=s.replace('-','').split('.');
  if(part.length>digits)return null;
  const n=Number(whole)*unit+Number(part.padEnd(digits,'0'));
  return s.startsWith('-')?-n:n;
}
function element(tag,txt,parent){
  const el=document.createElement(tag);el.textContent=txt;parent.append(el);return el;
}
function openReview(){
  const c=$('currency').value;
  fmt=new Intl.NumberFormat('en',{style:'currency',currency:c,currencyDisplay:'code'});
  digits=fmt.resolvedOptions().maximumFractionDigits;unit=10**digits;
  if(market?.[0]!==c)market=null;
  $('settings').hidden=true;$('work').hidden=false;
  $('scope').textContent=countryNames.of(country)+' · '+$('from').value+' to '+$('until').value+' · '+c+'. '+(market?'Review each tax amount before using local lines.':globalScope);
  $('heading').textContent='Review your records';
  $('local').hidden=!market;
  if(market)$('rules').textContent='Include '+market[1]+' lines. I verified domestic transactions, eligible credits, complete period and '+market[2]+'.';
  for(const [index,r] of records.entries()){
    const tr=element('tr','',$('rows'));r.tr=tr;
    for(const k of ['desc','date','gross','tax','cat']){
      const td=element('td',k==='desc'?r.source:'',tr);
      td.dataset.label=({date:'Date',gross:'Gross',tax:'Tax',cat:'Category'})[k]||'Description';
      const input=element(k==='cat'?'select':'input','',td);
      if(k==='cat')for(const v of ['Review','Sales','Supplies','Software','Premises','Marketing','Travel','Shipping','Services','Other expense','Exclude'])input.add(new Option(v,v));
      input.setAttribute('aria-label',k+' '+(index+1));
      input.value=r[k];input.autocomplete='off';
      input.oninput=()=>{r[k]=input.value.trim();refresh()};
    }
    r.status=element('td','',tr);
    r.status.dataset.label='Review';
  }
  refresh();$('heading').focus();window.scrollTo(0,0);
}
function inspect(){
  const keys=new Map(),totals={sales:0,cost:0,out:0,input:0,blocked:0,omitted:0,missing:0,active:0};
  for(const r of records){
    r.flags=[];r.key=[r.date,r.desc.trim().toLowerCase(),Math.abs(parse(r.gross))].join('|');
    if(r.cat!=='Exclude')keys.set(r.key,(keys.get(r.key)||0)+1);
  }
  for(const r of records){
    if(r.cat==='Exclude'){totals.omitted++;continue}
    const n=parse(r.gross),t=parse(r.tax),issue=r.flags;
    const day=new Date(r.date+'T00:00:00Z');
    if(!r.desc)issue.push('Description');
    if(!Number.isFinite(+day)||day.toISOString().slice(0,10)!==r.date||r.date<$('from').value||r.date>$('until').value)issue.push('Check date');
    if(r.ccy&&r.ccy!==$('currency').value)issue.push('Currency '+r.ccy+' · exclude');
    if(r.cat==='Review')issue.push(r.pdf?'Verify PDF, sign and category':'Choose category');
    if(n===null||!n)issue.push('Check amount');
    else if(r.cat!=='Review'&&((n>0)!==(r.cat==='Sales')))issue.push('Check sign');
    if(r.tax!==''&&(t===null||t<0||t>Math.abs(n)))issue.push('Check tax');
    if(keys.get(r.key)>1)issue.push('Possible duplicate');
    if(issue.length){totals.blocked++;continue}
    if(t===null){totals.missing++;issue.push('Tax missing')}
    totals.active++;
    if(n>0){totals.sales+=n;totals.out+=t||0}
    else{totals.cost-=n;totals.input+=t||0}
  }
  return totals;
}
function filter(){for(const r of records)r.tr.hidden=$('filter').checked&&!r.flags.length}
$('filter').onchange=filter;
function refresh(){
  $('package').hidden=true;$('confirm').checked=false;$('eligible').checked=false;
  const t=inspect();
  for(const r of records){
    r.status.textContent=r.flags.join(' · ')||(r.cat==='Exclude'?'Excluded':'Check source');
    r.status.className=r.flags.length?'warning':'';
  }
  $('stats').replaceChildren();
  for(const [name,n] of [['Gross sales',t.sales],['Gross expenses',t.cost],['Net movement',t.sales-t.cost]]){
    const card=element('article',name,$('stats'));element('strong',money(n),card);
  }
  $('issues').textContent=t.active+' included · '+t.omitted+' excluded · '+t.blocked+' unresolved rows omitted from preview · '+t.missing+' missing tax amounts';
  filter();notice('');
}
for(const id of ['eligible','confirm'])$(id).onchange=()=>{$('package').hidden=true;notice('')};
function localLines(code,t){
  const sales=t.sales-t.out,cost=t.cost-t.input,net=t.out-t.input;
  if(code==='CA')return [['101 · Sales before tax',sales],['103 · Tax collected or collectible',t.out],['106 · Eligible input tax credits',t.input],['109 · Net GST/HST',net]];
  if(code==='GB')return [['1 · VAT on sales',t.out],['4 · Reclaimable VAT',t.input],['5 · VAT '+(net<0?'reclaimable':'payable'),Math.abs(net)],['6 · Sales excluding VAT',Math.floor(sales/100)*100],['7 · Purchases excluding VAT',Math.floor(cost/100)*100]];
  if(code==='AU'){
    const whole=v=>Math.floor(v/100)*100;
    return [['G1 · Sales including GST',whole(t.sales)],['1A · GST on sales',whole(t.out)],['1B · GST on purchases',whole(t.input)],['GST difference',whole(t.out)-whole(t.input)]];
  }
  throw Error('Unsupported country');
}
function block(s){notice(s);$('alert').scrollIntoView({block:'center'})}
$('prepare').onclick=()=>{
  const t=inspect(),local=market&&$('eligible').checked;
  if(t.blocked||!t.active)return block('Resolve flagged rows first. Exclude duplicate copies. For distinct transactions with matching descriptions, add their invoice numbers.');
  if(!$('confirm').checked)return block('Confirm that you reviewed the records first.');
  if(local&&t.missing)return block('Enter every tax amount, including zeros, or uncheck local lines for a ledger only.');
  if(local&&($('until').valueAsNumber-$('from').valueAsNumber)>370*86400000)return block('Use one reporting period for local lines.');
  notice('');$('package').hidden=false;$('summary').replaceChildren();
  $('kind').textContent=(demo?'Example · ':'')+(local?market[1]+' workpaper':'Business record summary');
  $('period').textContent=$('scope').textContent.split('. ')[0]+' · '+t.active+' records · '+t.omitted+' excluded';
  const lines=[['Gross sales',t.sales],['Gross expenses',t.cost],['Net movement',t.sales-t.cost]];
  for(const cat of new Set(records.map(r=>r.cat).filter(k=>!['Sales','Exclude'].includes(k))))
    lines.push(['Expenses · '+cat,-records.filter(r=>r.cat===cat).reduce((s,r)=>s+parse(r.gross),0)]);
  if(local)lines.push(...localLines(country,t));
  for(const [label,value] of lines){
    const row=element('div',label,$('summary'));row.className='between';element('strong',money(value),row);
  }
  $('limit').textContent=local?'Selected lines only · '+market[2]+'. Verify the amounts, rounding and remaining fields with your filing provider. No return has been sent.':'Supporting records only. No tax liability or return was calculated.';
  $('authority').hidden=!local;if(local)$('authority').href=market[3];
  $('package').focus();$('package').scrollIntoView({block:'start'});
};
$('print').onclick=()=>window.print();
$('save').onclick=()=>{
  const rows=records.map(r=>[demo?'Example':'Draft',country,$('currency').value,$('from').value,$('until').value,r.source,r.date,r.desc,r.cat,r.cat==='Exclude'?r.gross:Number(r.gross),r.tax,r.ccy]);
  const csv=Papa.unparse([['status','country','currency','from','to','source','date','description','category','amount','tax','source currency'],...rows],{escapeFormulae:/^[\s]*[=+@\-\t\r]/});
  const link=document.createElement('a');link.href=URL.createObjectURL(new Blob([csv],{type:'text/csv'}));
  link.download='Countarc-'+country+'-'+$('until').value+'.csv';link.click();setTimeout(()=>URL.revokeObjectURL(link.href),1000);
};
window.onbeforeunload=e=>{if(records.length&&!demo){e.preventDefault();e.returnValue=''}};
