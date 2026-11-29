"""Bounded single-CAD-bank-account OFX 1.x/2.x statement import.
No guessed tax, vendor classifications or bank credentials. Local evidence only.
"""
import hashlib,html,json,os,re
from datetime import date
from decimal import Decimal
from app import cents,ingest

def blocks(text,tag):
    return re.findall(r"<"+tag+r"\s*>(.*?)</"+tag+r"\s*>",text,re.I|re.S)
def field(text,tag,required=True):
    values=re.findall(r"<"+tag+r"\s*>([^<\r\n]*)",text,re.I)
    if len(values)>1: raise ValueError("Repeated OFX field: "+tag)
    value=html.unescape(values[0].strip()) if values else ""
    if required and not value: raise ValueError("Missing OFX field: "+tag)
    return value
def parse(raw):
    if not raw or len(raw)>2_000_000: raise ValueError("Empty or oversized OFX file")
    try: text=raw.decode("utf-8-sig")
    except UnicodeDecodeError:
        if b"CHARSET:1252" not in raw[:1024].upper(): raise ValueError("Unsupported OFX encoding")
        text=raw.decode("cp1252")
    if re.search(r"<!\s*(DOCTYPE|ENTITY)|<!--|<!\[CDATA",text,re.I): raise ValueError("Unsupported OFX markup")
    statements=blocks(text,"STMTRS")
    if len(statements)!=1 or blocks(text,"CCSTMTRS"): raise ValueError("Exactly one bank account statement is required")
    statement=statements[0]
    if field(statement,"CURDEF")!="CAD": raise ValueError("Only CAD bank statements supported")
    accounts=blocks(statement,"BANKACCTFROM")
    if len(accounts)!=1: raise ValueError("Missing or ambiguous bank account")
    account=accounts[0]
    account_key=hashlib.sha256(json.dumps([field(account,"BANKID"),field(account,"ACCTID"),field(account,"ACCTTYPE")]).encode()).hexdigest()
    lists=blocks(statement,"BANKTRANLIST")
    if len(lists)!=1: raise ValueError("Missing or ambiguous transaction list")
    txs=blocks(lists[0],"STMTTRN")
    if len(txs)!=len(re.findall(r"<STMTTRN\s*>",lists[0],re.I)): raise ValueError("Unclosed OFX transaction")
    result=[]
    for tx in txs:
        if field(tx,"CORRECTFITID",False) or field(tx,"CORRECTACTION",False): raise ValueError("OFX corrections require review")
        fid=field(tx,"FITID")
        if len(fid)>255: raise ValueError("Invalid OFX transaction identifier")
        txid="ofx:"+hashlib.sha256(json.dumps([account_key,fid]).encode()).hexdigest()
        stamp=field(tx,"DTPOSTED")
        if not re.match(r"^[0-9]{8}",stamp): raise ValueError("Invalid OFX posting date")
        day=date.fromisoformat(stamp[:4]+"-"+stamp[4:6]+"-"+stamp[6:8]).isoformat()
        amount=cents(field(tx,"TRNAMT"))
        if amount==0: raise ValueError("Zero-value OFX transaction")
        metadata=dict(type=field(tx,"TRNTYPE"),name=field(tx,"NAME",False),memo=field(tx,"MEMO",False))
        row=dict(id=txid,date=day,kind="bank_deposit" if amount>0 else "bank_withdrawal",amount=str(Decimal(abs(amount))/100),tax="0",ref=field(tx,"REFNUM",False))
        result.append((row,metadata))
    return account_key,result

def import_ofx(c,raw):
    cutoff=date.fromisoformat(os.environ["COUNTARC_BANK_OFX_FROM"]).isoformat()
    account,records=parse(raw)
    c.execute("CREATE TABLE IF NOT EXISTS bank_ofx_config(singleton INTEGER PRIMARY KEY CHECK(singleton=1),account_key TEXT,cutoff TEXT)")
    c.execute("CREATE TABLE IF NOT EXISTS bank_evidence(id TEXT PRIMARY KEY,body TEXT NOT NULL)")
    c.commit()
    c.execute("BEGIN IMMEDIATE")
    try:
        binding=c.execute("SELECT account_key,cutoff FROM bank_ofx_config WHERE singleton=1").fetchone()
        if binding and tuple(binding)!=(account,cutoff): raise ValueError("Different bank account or cutover; review required")
        if c.execute("SELECT 1 FROM events WHERE source='bank' AND date>=? AND id NOT LIKE 'ofx:%' LIMIT 1",(cutoff,)).fetchone(): raise ValueError("CSV bank records overlap OFX cutover")
        c.execute("INSERT OR IGNORE INTO bank_ofx_config VALUES(1,?,?)",(account,cutoff))
        for row,meta in records:
            if row["date"]<cutoff: continue
            body=json.dumps(meta,sort_keys=True)
            old=c.execute("SELECT body FROM bank_evidence WHERE id=?",(row["id"],)).fetchone()
            if old and old[0]!=body: raise ValueError("Changed OFX evidence requires review")
            ingest(c,"bank",[row],provider=True)
            c.execute("INSERT OR IGNORE INTO bank_evidence VALUES(?,?)",(row["id"],body))
        c.commit()
    except BaseException:
        c.rollback()
        raise
