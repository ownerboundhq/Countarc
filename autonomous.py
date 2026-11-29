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
def cycle(planner=None):
    tick()
    c=db()
    try:
        from onboarding import allow_shadow
        if not allow_shadow(c): return {"paused":True}
        adapter=ShadowAdapter(c); init(c)
        # Revalidate previously completed work; flag stale evidence.
        with c:
            for row in c.execute("SELECT id,body FROM actions WHERE state='verified'").fetchall():
                if not adapter.verify(row[0],json.loads(row[1]),adapter.lookup(row[0],json.loads(row[1]))):
                    transition(c,row[0],'verified','needs_review','Evidence changed')
        # Existing interrupted actions are discovered from their evidence by the agent.
        from agent_core import run
        result=run(c,adapter,planner)
        from issues import discover
        discover(c)
        from initial_assessment import run as assess
        assess(c)
        return result
    finally: c.close()
if __name__=="__main__":
    while True:
        try: cycle()
        except Exception as e: print("Autonomous cycle failed:",type(e).__name__,flush=True)
        time.sleep(30)
