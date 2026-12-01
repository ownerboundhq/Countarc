"""Provider write-back execution with durable authorization and read-after-write.
Only QuickBooks sandbox is implemented. Production endpoints are intentionally absent.
Never move funds, file tax, or post unidentified bank transactions.
"""
import os,json,time,re
from datetime import date
import customer_connections as cc
import customer_accountant as ca
import bank_ledger as bl

def init(c):
    c.executescript("""CREATE TABLE IF NOT EXISTS external_actions(
      id TEXT PRIMARY KEY,objective_id TEXT NOT NULL,revision TEXT NOT NULL,
      source_id TEXT NOT NULL UNIQUE,provider TEXT NOT NULL,company TEXT NOT NULL,
      payload TEXT NOT NULL,state TEXT NOT NULL,external_id TEXT,detail TEXT NOT NULL,
      approved_at REAL NOT NULL,updated REAL NOT NULL);
    CREATE TABLE IF NOT EXISTS external_action_history(
      seq INTEGER PRIMARY KEY,action_id TEXT NOT NULL,state TEXT NOT NULL,detail TEXT NOT NULL,at REAL NOT NULL);""")
def exists(c): return ca.exists(c,"external_actions")
def connection(c):
    if os.getenv("COUNTARC_QBO_SANDBOX_WRITE")!="yes": raise ValueError("Sandbox posting disabled")
    r=c.execute("SELECT * FROM connections WHERE provider='quickbooks'").fetchone()
    if not r or cc.environment("quickbooks")!="sandbox": raise ValueError("Sandbox accounting connection required")
    cc.check_environment(c,"quickbooks")
    env=c.execute("SELECT environment FROM provider_environment WHERE provider='quickbooks'").fetchone()
    if not env or env[0]!="sandbox" or r["company"]!=os.getenv("COUNTARC_QBO_WRITE_REALM"): raise ValueError("Sandbox realm not authorized")
    if not ca.fresh(c,"quickbooks") or not ca.fresh(c,"plaid"): raise ValueError("Source connections not current")
    return r
def marker(key): return "Countarc sandbox journal "+key
def request_id(key): return "ca-"+key[:40]
def payload(key,artifact):
    if artifact["type"]!="bank_journal" or not artifact["classified"] or artifact["classification"]!="approved_no_tax_expense": raise ValueError("Only verified approved ordinary expenses")
    a=artifact["lines"]
    if len(a)!=2 or a[0]["cents"]>=0 or a[1]["cents"]<=0 or sum(x["cents"] for x in a)!=0: raise ValueError("Invalid expense")
    if a[1]["cents"]>1000000 or artifact["currency"]!="CAD": raise ValueError("Sandbox limit CAD 10,000; CAD only")
    if not a[0]["account"].startswith("bank:") or not a[1]["account"].startswith("expense:"): raise ValueError("Unsupported accounts")
    def line(x):
        id=x["account"].split(":",1)[1]
        if not re.fullmatch(r"[0-9]{1,30}",id): raise ValueError("Invalid QuickBooks account ID")
        return dict(Amount=abs(x["cents"])/100,DetailType="JournalEntryLineDetail",
            JournalEntryLineDetail=dict(AccountRef={"value":id},PostingType="Debit" if x["cents"]>0 else "Credit"))
    return dict(TxnDate=date.fromisoformat(artifact["date"]).isoformat(),CurrencyRef={"value":"CAD"},PrivateNote=marker(key),Line=[line(x) for x in a])
def candidates(c):
    try: r=connection(c)
    except (ValueError,KeyError): return []
    existing={x[0] for x in c.execute("SELECT source_id FROM external_actions")} if exists(c) else set()
    result=[]
    for key,rev,a in bl.current(c):
        if not a["classified"] or a["source_id"] in existing: continue
        action=ca.digest([r["company"],a["source_id"]])
        try: body=payload(action,a)
        except ValueError: continue
        result.append(dict(id=action,objective=key,revision=rev,source=a["source_id"],date=a["date"],cents=a["lines"][1]["cents"],currency=a["currency"],bank=a["lines"][0]["account"],expense=a["lines"][1]["account"],company=r["company"]))
    return result
def transition(c,key,state,detail,external=None):
    with c:
        c.execute("UPDATE external_actions SET state=?,detail=?,external_id=COALESCE(?,external_id),updated=? WHERE id=?",(state,detail,external,time.time(),key))
        c.execute("INSERT INTO external_action_history(action_id,state,detail,at) VALUES(?,?,?,?)",(key,state,detail,time.time()))
def approve(c,key,revision,confirmation):
    if not confirmation: raise ValueError("Explicit approval and duplicate check required")
    init(c)
    r=connection(c)
    option=next((x for x in candidates(c) if x["id"]==key and x["revision"]==revision),None)
    if not option: raise ValueError("Journal is stale or previously authorized")
    a=next(a for k,v,a in bl.current(c) if k==option["objective"] and v==revision)
    body=payload(key,a)
    with c:
        c.execute("INSERT INTO external_actions VALUES(?,?,?,?,?,?,?,'approved',NULL,?,?,?)",(key,option["objective"],revision,option["source"],"quickbooks",r["company"],ca.encode(body),"Customer authorized exact sandbox posting and confirmed not already recorded",time.time(),time.time()))
        c.execute("INSERT INTO external_action_history(action_id,state,detail,at) VALUES(?,'approved','Exact journal approved',?)",(key,time.time()))
def reject(c,key,revision):
    """Record an explicit rejection of the exact sandbox candidate; no provider call."""
    init(c)
    r=connection(c)
    option=next((x for x in candidates(c) if x["id"]==key and x["revision"]==revision),None)
    if not option: raise ValueError("Journal is stale or previously decided")
    a=next(a for k,v,a in bl.current(c) if k==option["objective"] and v==revision)
    body=payload(key,a)
    now=time.time()
    with c:
        c.execute("INSERT INTO external_actions VALUES(?,?,?,?,?,?,?,'rejected',NULL,?,?,?)",(key,option["objective"],revision,option["source"],"quickbooks",r["company"],ca.encode(body),"Customer rejected this sandbox posting",now,now))
        c.execute("INSERT INTO external_action_history(action_id,state,detail,at) VALUES(?,'rejected','Customer rejected exact journal',?)",(key,now))

def cancel(c,key):
    if not exists(c): return
    row=c.execute("SELECT state FROM external_actions WHERE id=?",(key,)).fetchone()
    if row and row[0]=="approved": transition(c,key,"cancelled","Customer cancelled before execution")
class QuickBooksSandbox:
    def __init__(self,c,row):
        self.company=row["company"]
        if not re.fullmatch(r"[0-9]{1,30}",self.company): raise ValueError("Invalid realm")
        self.base="https://sandbox-quickbooks.api.intuit.com/v3/company/"+self.company
        self.headers={"Authorization":"Bearer "+cc.refresh(c,row),"Content-Type":"application/json"}
    def query_day(self,day):
        day=date.fromisoformat(day).isoformat()
        result=[]
        for n in range(100):
            q=f"SELECT * FROM JournalEntry WHERE TxnDate = '{day}' STARTPOSITION {1+100*n} MAXRESULTS 100"
            data=cc.request_json(self.base+"/query?"+__import__("urllib.parse",fromlist=["urlencode"]).urlencode({"query":q}),self.headers)
            rows=data["QueryResponse"].get("JournalEntry",[])
            if not isinstance(rows,list) or len(rows)>100: raise ValueError("Invalid response")
            result.extend(rows)
            if len(rows)<100: return result
        raise ValueError("Journal query limit")
    def create(self,key,body):
        return cc.request_json(self.base+"/journalentry?requestid="+request_id(key),self.headers,ca.encode(body).encode())["JournalEntry"]
    def read(self,id):
        if not re.fullmatch(r"[0-9]{1,30}",id): raise ValueError("Invalid remote entity ID")
        return cc.request_json(self.base+"/journalentry/"+id,self.headers)["JournalEntry"]
def signature(body):
    lines=[]
    for l in body["Line"]:
        if l["DetailType"]!="JournalEntryLineDetail": raise ValueError("Unexpected journal line")
        d=l["JournalEntryLineDetail"];amount=ca.money(l["Amount"])
        if amount<=0 or d["PostingType"] not in ("Debit","Credit"): raise ValueError("Invalid remote amount or direction")
        if d.get("TaxCodeRef") or d.get("TaxAmount") or d.get("Entity"): raise ValueError("Unexpected tax or entity")
        lines.append((d["AccountRef"]["value"],d["PostingType"],amount))
    return sorted(lines)
def same(body,expected):
    try:
        return (body["TxnDate"]==expected["TxnDate"] and body.get("CurrencyRef",{}).get("value")=="CAD" and
            body.get("PrivateNote")==expected["PrivateNote"] and signature(body)==signature(expected) and
            ca.money(body.get("TxnTaxDetail",{}).get("TotalTax",0))==0)
    except (ValueError,KeyError,TypeError,ArithmeticError): return False
def possible_duplicate(body,expected):
    # Existing same-day journal with identical accounts/amounts is ambiguous even with another memo.
    try: return body["TxnDate"]==expected["TxnDate"] and signature(body)==signature(expected)
    except (ValueError,KeyError,TypeError,ArithmeticError): return False
def process(c,adapter_factory=QuickBooksSandbox):
    if not exists(c): return
    try: conn=connection(c)
    except (ValueError,KeyError): return
    for row in c.execute("SELECT * FROM external_actions WHERE state IN ('approved','executing','uncertain','verifying') ORDER BY approved_at LIMIT 20").fetchall():
        key=row["id"];expected=json.loads(row["payload"])
        if row["provider"]!="quickbooks" or row["company"]!=conn["company"]: continue
        current=next((a for k,v,a in bl.current(c) if k==row["objective_id"] and v==row["revision"]),None)
        # Changed evidence can never authorize a new write. An uncertain prior write must still be investigated.
        if row["state"]=="approved" and (not current or ca.encode(payload(key,current))!=row["payload"] or time.time()-row["approved_at"]>86400):
            transition(c,key,"needs_review","Approval expired or underlying evidence changed");continue
        try:
            adapter=adapter_factory(c,conn)
            remote=adapter.query_day(expected["TxnDate"])
            marked=[x for x in remote if x.get("PrivateNote")==marker(key)]
            if len(marked)>1:
                transition(c,key,"needs_review","Multiple remote records with same action marker");continue
            if marked:
                id=marked[0]["Id"]
                if row["external_id"] and row["external_id"]!=id:
                    transition(c,key,"needs_review","Remote ID changed");continue
                actual=adapter.read(id)
                if actual.get("Id")==id and same(actual,expected):
                    transition(c,key,"verified" if current else "needs_review","Remote record independently verified" if current else "Remote record exists; source changed after authorization",id)
                else: transition(c,key,"needs_review","Remote record does not match authorized journal",id)
                continue
            if row["state"]!="approved":
                # An absent query result does not prove a lost write failed. Never resend automatically.
                transition(c,key,"uncertain","Previous write outcome unresolved; no automatic duplicate write");continue
            if any(possible_duplicate(x,expected) for x in remote):
                transition(c,key,"needs_review","Similar existing journal; duplicate risk");continue
            # Commit executing state BEFORE network call; crash recovery only queries, never repeats.
            transition(c,key,"executing","Authorized sandbox write requested")
            created=adapter.create(key,expected)
            id=created["Id"]
            transition(c,key,"verifying","Remote receipt received",id)
            actual=adapter.read(id)
            if actual.get("Id")==id and same(actual,expected): transition(c,key,"verified","Remote read matches exact approved journal",id)
            else: transition(c,key,"needs_review","Remote read differs from approved journal",id)
        except Exception as e:
            state=c.execute("SELECT state FROM external_actions WHERE id=?",(key,)).fetchone()[0]
            if state in ("executing","verifying","uncertain"): transition(c,key,"uncertain","Remote outcome unresolved: "+type(e).__name__)
            else: transition(c,key,"needs_review","Preflight failed: "+type(e).__name__)
def status(c):
    if not exists(c): return []
    return [dict(r) for r in c.execute("SELECT id,state,detail,external_id FROM external_actions ORDER BY approved_at DESC LIMIT 100")]

