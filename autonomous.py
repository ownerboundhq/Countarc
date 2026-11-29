"""Single-process autonomous shadow accountant. Run python autonomous.py.
No external financial writes. Local policy authorizes exact evidence matches only."""
import time,json,os
from app import db,reconcile
from accountant import tick
from execution import enqueue,execute,init,transition
import settlement
class ShadowAdapter:
    def __init__(self,c):
        self.c=c
        settlement.init(c)
        c.commit()
    def lookup(self,key,body): return settlement.lookup(self.c,key,body)
    def apply(self,key,body): return settlement.apply_match(self.c,key,body)
    def verify(self,key,body,receipt): return settlement.verify(self.c,key,body,receipt)
def permitted(c,body):
    return settlement.eligible(c,body)
def cycle():
    tick()
    c=db()
    try:
        adapter=ShadowAdapter(c); init(c)
        for payout,deposit in reconcile(c)[0]:
            enqueue(c,dict(kind="shadow_reconcile",payout=payout,deposit=deposit))
        for row in c.execute("SELECT id FROM actions WHERE state IN ('pending','blocked','executing','verifying')").fetchall():
            execute(c,row[0],adapter,lambda body:permitted(c,body))
        # Revalidate previously completed work; flag stale evidence.
        with c:
            for row in c.execute("SELECT id,body FROM actions WHERE state='verified'").fetchall():
                if not adapter.verify(row[0],json.loads(row[1]),adapter.lookup(row[0],json.loads(row[1]))):
                    transition(c,row[0],'verified','needs_review','Evidence changed')
        from issues import discover
        discover(c)
    finally: c.close()
if __name__=="__main__":
    while True:
        try: cycle()
        except Exception as e: print("Autonomous cycle failed:",type(e).__name__,flush=True)
        time.sleep(30)
