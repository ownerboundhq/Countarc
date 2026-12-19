'use strict';
// Character trigram nearest-neighbour classifier. Each example is a training document.
const examples={
  Sales:'product sale|sales receipt|customer payment|shopify payout|consulting income|client invoice|service revenue|online orders',
  Supplies:'office supplies|materials|packaging|stationery|printer paper|inventory purchase|supplier invoice',
  Software:'cloud hosting|software subscription|web hosting|microsoft|adobe|google workspace|github|saas',
  Premises:'office rent|warehouse rent|electricity|utilities|internet service|phone bill|lease payment',
  Marketing:'advertising|facebook ads|google ads|marketing|promotions',
  Travel:'airfare|hotel|taxi|train ticket|business travel|uber trip',
  Shipping:'delivery fee|postage|shipping|courier|freight',
  Services:'professional services|accounting fees|legal fees|bookkeeping|contractor fees',
  Review:'transfer|loan|refund|reversal|cash withdrawal|deposit|dividend|payroll|interest|credit card payment'
};
function grams(text){
  const s=' '+text.toLowerCase().replace(/[^a-z]+/g,' ').trim()+' ';
  return new Set(Array.from({length:Math.max(0,s.length-2)},(_,i)=>s.slice(i,i+3)));
}
const corpus=Object.entries(examples).flatMap(([label,s])=>s.split('|').map(word=>[label,grams(word)]));
function suggest(text){
  if(/\b(refund|transfer|loan|reversal|payout|deposit|credit note|payroll|payment processor)\b/i.test(text))return 'Review';
  const input=grams(text);
  let best=.46, label='Review';
  for(const [name,features] of corpus){
    const score=[...features].filter(x=>input.has(x)).length/Math.sqrt(input.size*features.size||1);
    if(score>best){best=score;label=name}
  }
  return label;
}
function readCSV(text,name){
  const clean=s=>s.trim().toLowerCase().replace(/[_ ]+/g,' ');
  const result=Papa.parse(text,{skipEmptyLines:'greedy',delimitersToGuess:[',',';','\t'],preview:502});
  if(result.errors.length||!result.data.length||result.data.length>501)throw Error('Check CSV formatting and the 500-row limit.');
  const [header,...lines]=result.data, keys=header.map(clean);
  const find=(...choices)=>keys.findIndex(k=>choices.includes(k));
  const date=find('date','transaction date','posted date'), desc=find('description','details','memo','narrative'),amount=find('amount','gross','total'),tax=find('tax','vat','gst','hst','gst/hst'),ccy=find('currency','currency code');
  if(new Set(keys).size!==keys.length||Math.min(date,desc,amount)<0||!lines.length)throw Error('Use the CSV template with date, description and amount headers.');
  return lines.map((line,i)=>{
    if(line.length!==keys.length||line.some(v=>v.length>500))throw Error('Check CSV row '+(i+2)+'.');
    const v=line.map(x=>x.trim());
    return {source:name+' · row '+(i+2),date:v[date],desc:v[desc],gross:v[amount],tax:v[tax]??'',ccy:v[ccy]?.toUpperCase()||'',cat:suggest(v[desc])};
  });
}
async function readInvoice(file){
  const pdf=await import('./vendor/pdf.min.mjs');
  const response=await fetch('brand/vendor/worker.txt');
  if(!response.ok)throw Error('PDF reader unavailable.');
  const gzip=Uint8Array.from(atob(await response.text()),c=>c.charCodeAt(0));
  const stream=new Blob([gzip]).stream().pipeThrough(new DecompressionStream('gzip'));
  const url=URL.createObjectURL(new Blob([await new Response(stream).arrayBuffer()],{type:'text/javascript'}));
  const worker=new Worker(url,{type:'module'});
  let job;
  try{
    pdf.GlobalWorkerOptions.workerPort=worker;
    job=pdf.getDocument({data:await file.arrayBuffer(),isEvalSupported:false,disableFontFace:true,useSystemFonts:false,stopAtErrors:true});
    const doc=await job.promise;
    if(doc.numPages>8)throw Error('Use one invoice per file, up to eight pages.');
    let text='';
    for(let i=1;i<=doc.numPages;i++){
      const content=await (await doc.getPage(i)).getTextContent();
      text+=content.items.map(x=>x.str+(x.hasEOL?'\n':' ')).join('').replace(/[ \t]+/g,' ')+'\n';
    }
    if(!text.trim())throw Error('Scan detected. Supply a text PDF or CSV.');
    const value=re=>{
      const hits=[...text.matchAll(re)];
      return hits.length===1?hits[0][1].replaceAll(',',''):'';
    };
    const amount=value(/^ *(?:grand total|invoice total|total due|total) *:? *(?:[A-Z]{3} *)?[$€£]? *([0-9]{1,3}(?:,\d{3})+(?:\.\d+)?|\d+(?:\.\d+)?) *$/gim);
    const tax=value(/^ *(?:vat|tax|gst|hst|gst\/hst|total tax)(?: +\d+(?:\.\d+)?%)? *:? *(?:[A-Z]{3} *)?[$€£]? *([0-9]{1,3}(?:,\d{3})+(?:\.\d+)?|\d+(?:\.\d+)?) *$/gim);
    const date=value(/^ *(?:invoice date|date) *:? *(\d{4}-\d{2}-\d{2}) *$/gim);
    const codes=[...new Set(text.match(/\b[A-Z]{3}\b/g)?.filter(x=>currencies.includes(x)))];
    return {source:file.name,date,desc:file.name.replace(/\.pdf$/i,''),gross:amount,tax,ccy:codes.join('/'),cat:'Review',pdf:true};
  }finally{
    worker.terminate();URL.revokeObjectURL(url);pdf.GlobalWorkerOptions.workerPort=null;
  }
}
