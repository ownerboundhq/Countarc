"""Autonomous customer accountant over the same isolated workspace as OAuth sync.
Evidence-based local work only. No external writes or claim of complete financial books.
"""
import json,hashlib,os,time,re
from datetime import date,datetime,timezone
from decimal import Decimal
from collections import defaultdict
import agent_core
import bank_ledger

TOOLS={"inspect":"Inspect objective evidence and earlier outcomes.",
       "prepare":"Prepare the authorized local accounting artifact.",
       "verify":"Verify artifact against current source evidence.",
       "escalate":"Record the specific missing or invalid evidence."}
def encode(x): return json.dumps(x,sort_keys=True,separators=(",",":"),allow_nan=False)
def digest(x): return hashlib.sha256(encode(x).encode()).hexdigest()
def stamp(): return datetime.now(timezone.utc).isoformat()
def exists(c,t): return bool(c.execute("SELECT 1 FROM sqlite_master WHERE type='table' AND name=?",(t,)).fetchone())
def init(c):
    c.executescript("""CREATE TABLE IF NOT EXISTS accountant_permission(singleton INTEGER PRIMARY KEY CHECK(singleton=1),active INTEGER NOT NULL,ai INTEGER NOT NULL);
    CREATE TABLE IF NOT EXISTS customer_objectives(id TEXT PRIMARY KEY,role TEXT,kind TEXT,subject TEXT,revision TEXT,evidence TEXT,state TEXT,detail TEXT,attempts INTEGER,next_at REAL,updated TEXT);
    CREATE TABLE IF NOT EXISTS customer_artifacts(objective_id TEXT,revision TEXT,body TEXT,verified INTEGER NOT NULL,at TEXT,PRIMARY KEY(objective_id,revision));
    CREATE TABLE IF NOT EXISTS customer_work_log(seq INTEGER PRIMARY KEY,objective_id TEXT,revision TEXT,tool TEXT,result TEXT,at TEXT);
    CREATE TABLE IF NOT EXISTS agent_budget(day TEXT PRIMARY KEY,calls INTEGER);
    CREATE TABLE IF NOT EXISTS customer_agent_runs(id INTEGER PRIMARY KEY,at TEXT,state TEXT,detail TEXT);""")
    bank_ledger.init(c)
    c.commit()
def configure(c,active,ai=False):
    init(c)
    with c:
        c.execute("INSERT OR REPLACE INTO accountant_permission VALUES(1,?,?)",(int(active),int(ai and active)))
        c.execute("INSERT INTO customer_agent_runs(at,state,detail) VALUES(?,?,?)",(stamp(),"authorized" if active else "paused","AI allowed" if ai and active else "Local processing"))
def permission(c):
    if not exists(c,"accountant_permission"): return None
    return c.execute("SELECT active,ai FROM accountant_permission WHERE singleton=1").fetchone()
def fresh(c,provider):
    if exists(c,'source_sync'):
        row=c.execute("SELECT c.state,s.last_success FROM connections c JOIN source_sync s ON s.provider=c.provider WHERE c.provider=?",(provider,)).fetchone()
        return bool(row and row[0]=='ready' and 0<=time.time()-row[1]<=3600)
    row=c.execute("SELECT state,next_at FROM connections WHERE provider=?",(provider,)).fetchone()
    return bool(row and row[0]=="ready" and row[1]>=time.time()-3600)
def money(value):
    d=Decimal(str(value))
    if not d.is_finite() or abs(d)>Decimal("1000000000000000") or d*100!=(d*100).to_integral_value(): raise ValueError("Unsupported amount precision")
    return int(d*100)
def currency(v):
    if not isinstance(v,str) or not re.fullmatch("[A-Z]{3}",v): raise ValueError("Unknown currency")
    return v
def mapping_options(c):
    if not exists(c,"accounting_evidence"): return [],[]
    banks=[json.loads(r[0]) for r in c.execute("SELECT body FROM bank_accounts ORDER BY id")]
    ledger=[json.loads(r[0]) for r in c.execute("SELECT body FROM accounting_evidence WHERE kind='account' AND present=1 ORDER BY id")]
    return [b for b in banks if b.get("type")=="depository" and b.get("currency")], [a for a in ledger if a.get("account_type")=="Bank" and a.get("active") is True and a.get("currency")]
def map_account(c,bank_id,ledger_id):
    banks,ledger=mapping_options(c)
    b=next((x for x in banks if x["id"]==bank_id),None);a=next((x for x in ledger if x["id"]==ledger_id),None)
    if not fresh(c,"quickbooks") or not fresh(c,"plaid") or not b or not a or b["currency"]!=a["currency"]: raise ValueError("Select matching active bank accounts and currency")
    with c:
        c.execute("INSERT INTO account_mappings VALUES(?,?,?) ON CONFLICT(bank_id) DO UPDATE SET ledger_id=excluded.ledger_id,updated=excluded.updated",(bank_id,ledger_id,time.time()))
        c.execute("UPDATE customer_objectives SET state='inactive',detail='Account mapping changed' WHERE kind IN ('payment','bank_journal')") if exists(c,"customer_objectives") else None
def payment_result(e):
    p=e["payment"]
    ref=p.get("PaymentRefNum")
    if not isinstance(ref,str) or not ref.strip(): return dict(type="exception",reason="payment_reference_missing")
    account=p.get("DepositToAccountRef",{}).get("value");cur=currency(p.get("CurrencyRef",{}).get("value"))
    amount=money(p["TotalAmt"]);day=date.fromisoformat(p["TxnDate"])
    if amount<=0: return dict(type="exception",reason="payment_nonpositive")
    mapped=e.get("mapped")
    if not mapped or mapped["ledger_id"]!=account or mapped["currency"]!=cur: return dict(type="exception",reason="bank_account_mapping_required")
    if e["payment_reference_count"]!=1: return dict(type="exception",reason="duplicate_accounting_reference")
    if len(e["candidates"])!=1: return dict(type="exception",reason="bank_reference_missing" if not e["candidates"] else "ambiguous_bank_reference")
    tx=e["candidates"][0]
    if tx["pending"] is not False or tx.get("currency")!=cur or money(tx["amount"])!=-amount:
        return dict(type="exception",reason="bank_amount_or_currency_mismatch")
    delta=(date.fromisoformat(tx["date"])-day).days
    if not 0<=delta<=7: return dict(type="exception",reason="bank_date_mismatch")
    return dict(type="payment_evidence_link",currency=cur,amount_cents=amount,bank_transaction_id=tx["id"],ledger_payment_id=p["Id"],bank_account_id=mapped["bank_id"],ledger_account_id=account)
def outcome(kind,evidence):
    """Deterministic calculation. Exceptions are explicit, never imputed amounts."""
    try:
        if kind=="supplier_bill":
            from payables import outcome as bill_outcome
            return bill_outcome(evidence)
        if kind=="shopify_settlement":
            from customer_shopify import outcome as shopify_outcome
            return shopify_outcome(evidence)
        if kind=="file_review":
            from file_imports import result
            return result(evidence)
        if kind=="month_close":
            from month_close import result
            return result(evidence)
        if kind=="bank_journal": return bank_ledger.result(evidence)
        if kind=="payment": return payment_result(evidence)
        if kind=="invoice":
            x=evidence["invoice"]; day=date.fromisoformat(evidence["as_of"])
            status=x.get("provider_status")
            if status in ("DRAFT","SUBMITTED","VOIDED","DELETED","CANCELLED","CANCELED","draft","cancelled"):
                return dict(type="excluded_invoice",reason="nonfinal_invoice")
            if status not in (None,"AUTHORISED","PAID","UNPAID","OVERDUE","PARTIAL","PARTIALLY_PAID","SENT","VIEWED","APPROVED","paid","unpaid","overdue","partial","sent","viewed","approved"):
                raise ValueError("Unsupported invoice status")
            amount=money(x["balance"])
            if amount<0: raise ValueError("Credit balance needs separate review")
            if amount==0: return dict(type="closed_invoice",balance_cents=0)
            if status in ("PAID","paid"): raise ValueError("Paid status conflicts with balance")
            cur=currency(x["currency"]);due=date.fromisoformat(x["due_date"])
            overdue=max(0,(day-due).days)
            bucket="current" if overdue==0 else "1-30" if overdue<=30 else "31-60" if overdue<=60 else "61-90" if overdue<=90 else "90+"
            return dict(type="receivable",currency=cur,balance_cents=amount,days_overdue=overdue,bucket=bucket,follow_up=overdue>0)
        if kind=="bank":
            x=evidence["transaction"]
            if not isinstance(x["pending"],bool): raise ValueError("Unknown transaction status")
            if x["pending"]: return dict(type="pending_bank",reason="not_final")
            cur=currency(x["currency"]);amount=money(x["amount"])
            return dict(type="bank_register",currency=cur,account_id=x["account_id"],date=date.fromisoformat(x["date"]).isoformat(),net_cents=-amount)
        if kind=="journal":
            x=evidence["journal"];cur=currency(x.get("CurrencyRef",{}).get("value"));day=date.fromisoformat(x["TxnDate"]).isoformat()
            lines=[]
            for line in x["Line"]:
                if line["DetailType"]!="JournalEntryLineDetail": raise ValueError("Unsupported journal line")
                d=line["JournalEntryLineDetail"];account=d["AccountRef"]["value"];amount=money(line["Amount"])
                if account not in evidence["accounts"] or amount<=0 or d["PostingType"] not in ("Debit","Credit"): raise ValueError("Invalid journal line")
                lines.append(dict(account_id=account,cents=amount if d["PostingType"]=="Debit" else -amount))
            if len(lines)<2 or sum(l["cents"] for l in lines)!=0: raise ValueError("Unbalanced journal entry")
            return dict(type="journal_mirror",currency=cur,date=day,lines=lines)
        raise ValueError("Unsupported objective")
    except (ValueError,KeyError,TypeError,ArithmeticError) as e:
        # Only safe reason codes leave this module for AI. Details remain local.
        return dict(type="exception",reason="invalid_or_missing_"+kind+"_evidence")
def discover(c,as_of):
    goals={}
    setting=c.execute("SELECT start_date FROM customer_settings WHERE singleton=1").fetchone()
    if not setting:
        from month_close import goals as close_goals
        from file_imports import goals as file_goals
        merged=close_goals(c,as_of)
        merged.update(file_goals(c,as_of))
        return merged if merged or exists(c,"close_current") or exists(c,"file_active") else None
    start=setting[0]
    provider=c.execute("SELECT provider FROM connections WHERE provider IN ('quickbooks','xero','wave')").fetchone()
    if provider and fresh(c,provider[0]) and exists(c,"accounting_evidence"):
        from payables import goals as payable_goals
        goals.update(payable_goals(c,provider[0],as_of))
        for id,body in c.execute("SELECT id,body FROM accounting_evidence WHERE kind='invoice' AND present=1"):
            # Current receivable snapshot covers open items even if issued before cutover.
            goals[("receivables","invoice",id)]=dict(invoice=json.loads(body),as_of=as_of.isoformat())
        if provider[0]=="quickbooks":
            accounts=[r[0] for r in c.execute("SELECT id FROM accounting_evidence WHERE kind='account' AND present=1 ORDER BY id")]
            for id,body in c.execute("SELECT id,body FROM history_records WHERE provider='quickbooks' AND kind='JournalEntry'"):
                raw=json.loads(body)
                if str(raw.get("TxnDate",""))>=start:
                    goals[("controller","journal",id)]=dict(journal=raw,accounts=accounts)
    if provider and provider[0]=="quickbooks" and fresh(c,"quickbooks") and fresh(c,"plaid"):
        banks,ledger=mapping_options(c)
        banks={x["id"]:x for x in banks};ledger={x["id"]:x for x in ledger}
        mappings={}
        for bid,lid in c.execute("SELECT bank_id,ledger_id FROM account_mappings"):
            if bid in banks and lid in ledger and banks[bid]["currency"]==ledger[lid]["currency"]:
                mappings[lid]=dict(bank_id=bid,ledger_id=lid,currency=banks[bid]["currency"])
        payments=[(r[0],json.loads(r[1])) for r in c.execute("SELECT id,body FROM history_records WHERE provider='quickbooks' AND kind='Payment'")]
        txs=[json.loads(r[0]) for r in c.execute("SELECT body FROM bank_transactions WHERE present=1")]
        refs=defaultdict(int);by_ref=defaultdict(list)
        for _,p in payments: refs[(p.get("DepositToAccountRef",{}).get("value"),p.get("PaymentRefNum"))]+=1
        for tx in txs:
            if tx.get("reference") and tx.get("pending") is False: by_ref[(tx["account_id"],tx["reference"])].append(tx)
        for id,p in payments:
            if str(p.get("TxnDate",""))<start: continue
            lid=p.get("DepositToAccountRef",{}).get("value");ref=p.get("PaymentRefNum");m=mappings.get(lid)
            candidates=by_ref.get((m["bank_id"],ref),[]) if m and ref else []
            goals[("reconciliation","payment",id)]=dict(payment=p,mapped=m,payment_reference_count=refs[(lid,ref)],candidates=sorted(candidates,key=lambda x:x["id"]))
    if provider and provider[0]=="quickbooks" and fresh(c,"quickbooks") and fresh(c,"plaid"):
        goals.update(bank_ledger.goals(c,start))
    if fresh(c,"plaid"):
        for id,body in c.execute("SELECT id,body FROM bank_transactions WHERE present=1"):
            raw=json.loads(body)
            if raw["date"]>=start: goals[("bookkeeping","bank",id)]=dict(transaction=raw)
    from customer_shopify import goals as shopify_goals
    goals.update(shopify_goals(c,start))
    from month_close import goals as close_goals
    goals.update(close_goals(c,as_of))
    from file_imports import goals as file_goals
    goals.update(file_goals(c,as_of))
    return goals
def log(c,key,rev,tool,result):
    c.execute("INSERT INTO customer_work_log(objective_id,revision,tool,result,at) VALUES(?,?,?,?,?)",(key,rev,tool,result,stamp()))
def synchronize(c,goals):
    current=set()
    with c:
        for (role,kind,subject),ev in goals.items():
            key=digest([role,kind,subject]);rev=digest(ev);current.add(key)
            row=c.execute("SELECT revision,state FROM customer_objectives WHERE id=?",(key,)).fetchone()
            if not row:
                c.execute("INSERT INTO customer_objectives VALUES(?,?,?,?,?,?,'pending','Discovered',0,0,?)",(key,role,kind,subject,rev,encode(ev),stamp()))
                log(c,key,rev,"discover","new")
            elif row[0]!=rev or row[1]=="inactive":
                c.execute("UPDATE customer_objectives SET revision=?,evidence=?,state='pending',detail='Evidence changed',attempts=0,next_at=0,updated=? WHERE id=?",(rev,encode(ev),stamp(),key))
                log(c,key,rev,"discover","reopened")
        for row in c.execute("SELECT id,revision FROM customer_objectives WHERE state<>'inactive'").fetchall():
            if row[0] not in current:
                c.execute("UPDATE customer_objectives SET state='inactive',detail='Source unavailable, paused or record removed',updated=? WHERE id=?",(stamp(),row[0]))
                log(c,row[0],row[1],"invalidate","source unavailable")
def local(context):
    if not context["inspected"]: return "inspect"
    if not context["eligible"]: return "escalate"
    return "verify" if context["prepared"] else "prepare"
def work(c,row,planner):
    key,rev=row["id"],row["revision"]
    expected=outcome(row["kind"],json.loads(row["evidence"]))
    inspected=False
    for _ in range(6):
        existing=c.execute("SELECT body,verified FROM customer_artifacts WHERE objective_id=? AND revision=?",(key,rev)).fetchone()
        valid=bool(existing and existing[0]==encode(expected))
        past=[r[0] for r in c.execute("SELECT result FROM customer_work_log WHERE objective_id=? AND tool IN ('verify','escalate') ORDER BY seq DESC LIMIT 3",(key,))]
        choice=planner(dict(role=row["role"],kind=row["kind"],inspected=inspected,eligible=expected["type"]!="exception",prepared=valid,memory=past))
        with c:
            if choice not in TOOLS or (not inspected and choice!="inspect"):
                log(c,key,rev,"reject","invalid_decision")
            elif choice=="inspect":
                inspected=True;log(c,key,rev,choice,"evidence_inspected");continue
            elif choice=="prepare" and expected["type"]!="exception" and not valid:
                c.execute("INSERT OR REPLACE INTO customer_artifacts VALUES(?,?,?,0,?)",(key,rev,encode(expected),stamp()))
                log(c,key,rev,choice,"prepared");continue
            elif choice=="verify" and valid and expected["type"]!="exception":
                # Independently recompute from persisted evidence, not the model or existing artifact.
                actual=outcome(row["kind"],json.loads(c.execute("SELECT evidence FROM customer_objectives WHERE id=? AND revision=?",(key,rev)).fetchone()[0]))
                if encode(actual)!=existing[0]: raise ValueError("Artifact verification failed")
                if actual["type"]=="bank_journal": bank_ledger.materialize(c,key,rev,actual)
                c.execute("UPDATE customer_artifacts SET verified=1 WHERE objective_id=? AND revision=?",(key,rev))
                c.execute("UPDATE customer_objectives SET state='verified',detail='Local evidence verified',updated=? WHERE id=?",(stamp(),key))
                log(c,key,rev,choice,"verified");return
            elif choice=="escalate" and expected["type"]=="exception":
                c.execute("UPDATE customer_objectives SET state='needs_attention',detail=?,updated=? WHERE id=?",(expected["reason"],stamp(),key))
                log(c,key,rev,choice,expected["reason"]);return
            else: log(c,key,rev,"reject","policy_denied")
        raise ValueError("Invalid agent decision")
    raise RuntimeError("Decision limit")
def run(c,planner=None,as_of=None,coordinator=None):
    init(c)
    p=permission(c)
    if not p or not p[0]: return
    goals=discover(c,as_of or datetime.now(timezone.utc).date())
    if goals is None: return
    synchronize(c,goals)
    # Revalidate all current verified artifacts, including after interruption/corruption.
    with c:
        for row in c.execute("SELECT * FROM customer_objectives WHERE state='verified'").fetchall():
            expected=outcome(row["kind"],json.loads(row["evidence"]))
            artifact=c.execute("SELECT body,verified FROM customer_artifacts WHERE objective_id=? AND revision=?",(row["id"],row["revision"])).fetchone()
            if not artifact or not artifact[1] or artifact[0]!=encode(expected) or (expected["type"]=="bank_journal" and not bank_ledger.verify(c,row["id"],row["revision"],expected)):
                c.execute("UPDATE customer_objectives SET state='pending',detail='Artifact failed revalidation',attempts=0,next_at=0 WHERE id=?",(row["id"],))
    if planner is None and p[1]:
        from coordinator import run as coordinate
        coordinate(c,decide=coordinator)
        with c: c.execute("INSERT INTO customer_agent_runs(at,state,detail) VALUES(?,'processed',?)",(stamp(),"Workspace coordinator session executed"))
        return
    if planner is None: planner=local
    for row in c.execute("SELECT * FROM customer_objectives WHERE state IN ('pending','retry') AND next_at<=? ORDER BY updated,id LIMIT 250",(time.time(),)).fetchall():
        try: work(c,row,planner)
        except Exception as e:
            attempts=row["attempts"]+1
            with c:
                c.execute("UPDATE customer_objectives SET state=?,detail=?,attempts=?,next_at=?,updated=? WHERE id=?",("needs_attention" if attempts>=5 else "retry",type(e).__name__,attempts,time.time()+min(3600,30*2**attempts),stamp(),row["id"]))
    with c: c.execute("INSERT INTO customer_agent_runs(at,state,detail) VALUES(?,'processed',?)",(stamp(),"Current connected evidence reviewed"))
def overview(c):
    p=permission(c)
    if not p: return None
    counts=dict(c.execute("SELECT state,COUNT(*) FROM customer_objectives GROUP BY state"))
    aging=defaultdict(lambda:defaultdict(int));cash=defaultdict(int);followups=0;journals=0;pending=0;links=0;linked=defaultdict(int)
    if p[0]:
        for role,body in c.execute("SELECT o.role,a.body FROM customer_objectives o JOIN customer_artifacts a ON a.objective_id=o.id AND a.revision=o.revision WHERE o.state='verified' AND a.verified=1"):
            provider=c.execute("SELECT provider FROM connections WHERE provider IN ('quickbooks','wave','xero')").fetchone()
            if role in ("bookkeeping","reconciliation") and not fresh(c,"plaid"): continue
            if role!="bookkeeping" and (not provider or not fresh(c,provider[0])): continue
            d=json.loads(body)
            if d["type"]=="receivable":
                aging[d["currency"]][d["bucket"]]+=d["balance_cents"];followups+=int(d["follow_up"])
            elif d["type"]=="bank_register": cash[d["currency"]]+=d["net_cents"]
            elif d["type"]=="journal_mirror": journals+=1
            elif d["type"]=="pending_bank": pending+=1
            elif d["type"]=="payment_evidence_link": links+=1;linked[d["currency"]]+=d["amount_cents"]
    return dict(active=bool(p[0]),ai=bool(p[1]),counts=counts,aging={k:dict(v) for k,v in aging.items()},cash=dict(cash),followups=followups,journals=journals,pending=pending,links=links,linked=dict(linked))


