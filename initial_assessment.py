"""First assessment: persisted evidence, not an official financial statement."""
import json
from datetime import datetime,timezone
from collections import defaultdict
def stamp(): return datetime.now(timezone.utc).isoformat()
def init(c):
    c.execute("CREATE TABLE IF NOT EXISTS initial_assessments(activation_id INTEGER PRIMARY KEY,state TEXT NOT NULL,body TEXT,error TEXT,updated TEXT NOT NULL)")
def activation(c):
    row=c.execute("SELECT id FROM onboarding_history WHERE action='activate' ORDER BY id DESC LIMIT 1").fetchone()
    return row[0] if row else None
def queue(c):
    init(c)
    key=activation(c)
    if key is None: raise ValueError("Activation required")
    c.execute("INSERT OR IGNORE INTO initial_assessments VALUES(?,'queued',NULL,NULL,?)",(key,stamp()))
    return key
def latest(c):
    from onboarding import profile
    p=profile(c)
    if not p or not p["read_consent"]: return None
    init(c)
    key=activation(c)
    row=c.execute("SELECT state,body,error,updated FROM initial_assessments WHERE activation_id=?",(key,)).fetchone()
    if not row: return None
    return dict(state=row[0],body=json.loads(row[1]) if row[1] else None,error=row[2],updated=row[3],active=p["active"])
def summarize(c,p):
    from app import reconcile
    import settlement
    from onboarding import exists
    from execution import init as init_actions
    start=p["start_date"]
    sources=[dict(source=r[0],count=r[1],first=r[2],last=r[3]) for r in c.execute("SELECT source,COUNT(*),MIN(date),MAX(date) FROM events WHERE date>=? GROUP BY source ORDER BY source",(start,))]
    matches,unmatched,bank=reconcile(c)
    payouts={r[0]:r[1] for r in c.execute("SELECT id,amount FROM events WHERE source='shopify' AND kind='payout' AND date>=?",(start,))}
    confirmed=set()
    init_actions(c)
    settlement.init(c)
    for key,body in c.execute("SELECT id,body FROM actions WHERE state='verified'").fetchall():
        b=json.loads(body)
        if b.get("payout") in payouts and settlement.verify(c,key,b,settlement.lookup(c,key,b)): confirmed.add(b["payout"])
    balances=dict(c.execute("SELECT j.account,SUM(j.cents) FROM journal j JOIN events e ON e.source=j.source AND e.id=j.id WHERE e.date>=? GROUP BY j.account",(start,)))
    unbalanced=c.execute("SELECT COUNT(*) FROM (SELECT j.source,j.id FROM journal j JOIN events e ON e.source=j.source AND e.id=j.id WHERE e.date>=? GROUP BY j.source,j.id HAVING SUM(j.cents)<>0)",(start,)).fetchone()[0]
    counts={}
    if exists(c,"accounting_evidence"):
        counts=dict(c.execute("SELECT kind,COUNT(*) FROM accounting_evidence WHERE present=1 GROUP BY kind"))
    issues=[]
    if exists(c,"accounting_issues"):
        issues=[dict(kind=r[0],count=r[1]) for r in c.execute("SELECT kind,COUNT(*) FROM accounting_issues WHERE state='open' GROUP BY kind ORDER BY kind")]
    return dict(start=start,sources=sources,payout_count=len(payouts),verified_count=len(confirmed),unverified_count=len(payouts)-len(confirmed),unverified_cents=sum(v for k,v in payouts.items() if k not in confirmed),unmatched_bank=len(bank),balances=balances,unbalanced_entries=unbalanced,account_count=counts.get("account",0),invoice_count=counts.get("invoice",0),issues=issues,limitations=["Opening balances and full historical coverage have not been verified.","Accounting software invoice and account snapshots are not a reconciled general ledger.","Amounts describe imported shadow-ledger activity only; not profit, cash availability or tax liability.","No external accounting records were changed."])
def run(c):
    from onboarding import profile,allow_shadow
    p=profile(c)
    if not p or not allow_shadow(c): return
    with c: key=queue(c)
    row=c.execute("SELECT state FROM initial_assessments WHERE activation_id=?",(key,)).fetchone()
    if row[0]=="complete": return
    try:
        # The report is a point-in-time snapshot; retain it for this activation.
        body=summarize(c,p)
        if not allow_shadow(c) or activation(c)!=key: return
        with c: c.execute("UPDATE initial_assessments SET state='complete',body=?,error=NULL,updated=? WHERE activation_id=? AND state<>'complete'",(json.dumps(body,sort_keys=True),stamp(),key))
    except Exception as e:
        with c: c.execute("UPDATE initial_assessments SET state='retry',error=?,updated=? WHERE activation_id=? AND state<>'complete'",(type(e).__name__,stamp(),key))
