"""Single-process autonomous shadow accountant. Run python autonomous.py.
No external financial writes. Local policy authorizes exact evidence matches only."""
import time,json,os
from app import db,reconcile
from accountant import tick
from execution import enqueue,execute,init
class ShadowAdapter:
    def __init__(self,c):
        self.c=c
        c.execute("CREATE TABLE IF NOT EXISTS verified_matches(action_id TEXT PRIMARY KEY,payout TEXT UNIQUE,deposit TEXT UNIQUE)")
        c.commit()
    def lookup(self,key,body):
        row=self.c.execute("SELECT payout,deposit FROM verified_matches WHERE action_id=?",(key,)).fetchone()
        return dict(payout=row[0],deposit=row[1]) if row else None
    def apply(self,key,body):
        if not permitted(self.c,body): raise ValueError("Evidence changed")
        with self.c: self.c.execute("INSERT INTO verified_matches VALUES(?,?,?)",(key,body["payout"],body["deposit"]))
        return self.lookup(key,body)
    def verify(self,key,body,receipt):
        return receipt==self.lookup(key,body)==dict(payout=body["payout"],deposit=body["deposit"]) and permitted(self.c,body)
def permitted(c,body):
    return body.get("kind")=="shadow_reconcile" and (body.get("payout"),body.get("deposit")) in reconcile(c)[0]
def cycle():
    tick()
    c=db()
    try:
        adapter=ShadowAdapter(c); init(c)
        for payout,deposit in reconcile(c)[0]:
            enqueue(c,dict(kind="shadow_reconcile",payout=payout,deposit=deposit))
        for row in c.execute("SELECT id FROM actions WHERE state IN ('pending','executing','verifying')").fetchall():
            execute(c,row[0],adapter,lambda body:permitted(c,body))
        # Revalidate previously completed work; flag stale evidence.
        with c:
            for row in c.execute("SELECT id,body FROM actions WHERE state='verified'").fetchall():
                if not permitted(c,json.loads(row[1])):
                    c.execute("UPDATE actions SET state='needs_review',error='Evidence changed' WHERE id=?",(row[0],))
    finally: c.close()
if __name__=="__main__":
    while True:
        try: cycle()
        except Exception as e: print("Autonomous cycle failed:",type(e).__name__,flush=True)
        time.sleep(30)
