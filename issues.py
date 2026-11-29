"""Persistent discrepancy register; deterministic discovery and resolution."""
from datetime import datetime,timezone
import json,hashlib
from app import reconcile
import settlement

def init(c):
    c.execute("CREATE TABLE IF NOT EXISTS accounting_issues(id TEXT PRIMARY KEY,kind TEXT,subject TEXT,state TEXT,detail TEXT,first_seen TEXT,last_seen TEXT,resolved_at TEXT)")

def discover(c):
    init(c)
    matches,payouts,deposits=reconcile(c)
    current={}
    def add(kind,subject,detail):
        key=hashlib.sha256(json.dumps([kind,subject]).encode()).hexdigest()
        current[key]=(kind,subject,detail)
    for p in payouts: add("payout_unmatched",p,"Missing or ambiguous bank evidence")
    for d in deposits: add("deposit_unmatched",d,"No unique payout match")
    for p,d in matches:
        body=dict(kind="shadow_reconcile",payout=p,deposit=d)
        key=hashlib.sha256(json.dumps(body,sort_keys=True).encode()).hexdigest()
        if not settlement.verify(c,key,body,settlement.lookup(c,key,body)):
            add("settlement_unverified",p,"Candidate match lacks valid financial posting and receipt")
    for source,event_id,reason in c.execute("SELECT source,id,reason FROM exceptions"):
        add("import_exception",json.dumps([source,event_id]),reason)
    if c.execute("SELECT 1 FROM sqlite_master WHERE type='table' AND name='provider_payouts'").fetchone():
        for pid,reason in c.execute("SELECT id,reason FROM provider_payouts WHERE status='review'"):
            add("provider_payout_review",pid,reason)
    now=datetime.now(timezone.utc).isoformat()
    with c:
        for key,(kind,subject,detail) in current.items():
            c.execute("""INSERT INTO accounting_issues VALUES(?,?,?,'open',?,?,?,NULL)
                ON CONFLICT(id) DO UPDATE SET state='open',detail=excluded.detail,last_seen=excluded.last_seen,resolved_at=NULL""",(key,kind,subject,detail,now,now))
        for (key,) in c.execute("SELECT id FROM accounting_issues WHERE state='open'").fetchall():
            if key not in current: c.execute("UPDATE accounting_issues SET state='resolved',resolved_at=? WHERE id=?",(now,key))
    return len(current)
