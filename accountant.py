"""Local autonomous accountant supervisor. Shadow mode; never writes to providers."""
import os,time,json
from datetime import datetime,timezone
from app import db,reconcile
from worker import run as import_inbox
from sync import snapshot
from reasoning import suggest
from reports import monthly
def tick():
    c=db()
    try:
        from onboarding import allow_reads,allow_shopify,allow_accounting_provider
        if not allow_reads(c): return
        c.execute("CREATE TABLE IF NOT EXISTS accountant_tasks (key TEXT PRIMARY KEY,status TEXT,attempts INTEGER,next_at REAL,detail TEXT)")
        c.commit()
        def task(key,fn,interval):
            now=time.time()
            row=c.execute("SELECT * FROM accountant_tasks WHERE key=?",(key,)).fetchone()
            if row and row["next_at"]>now: return
            attempts=(row["attempts"] if row and row["status"]=="failed" else 0)+1
            with c: c.execute("INSERT OR REPLACE INTO accountant_tasks VALUES(?,?,?,?,?)",(key,"running",attempts,now+300,""))
            try:
                with c:
                    result=fn()
                    c.execute("UPDATE accountant_tasks SET status='done',attempts=0,next_at=?,detail=? WHERE key=?",(now+interval,json.dumps(result,default=str),key))
            except Exception as e:
                with c: c.execute("UPDATE accountant_tasks SET status='failed',next_at=?,detail=? WHERE key=?",(now+min(3600,60*2**min(attempts,6)),type(e).__name__,key))
        task("inbox",import_inbox,60)
        if os.getenv("SHOPIFY_ACCESS_TOKEN") and allow_shopify(c):
            task("shopify_snapshot",lambda:snapshot(c),900)
            if os.getenv("COUNTARC_SHOPIFY_PAYOUT_SYNC")=="yes":
                from shopify_payouts import sync
                task("shopify_payouts",lambda:sync(c),900)
        if os.getenv("COUNTARC_ACCOUNTING_PROVIDER") and allow_accounting_provider(c):
            from accounting_providers import sync as sync_accounting
            task("accounting_evidence",lambda:sync_accounting(c),900)
        task("reconciliation",lambda:reconcile(c),300)
        now=datetime.now(timezone.utc)
        task("report:"+now.date().isoformat(),lambda:monthly(c,now.year,now.month),86400)
    finally: c.close()
if __name__=="__main__":
    while True:
        try: tick()
        except Exception as e: print("Supervisor failure:",type(e).__name__,flush=True)
        time.sleep(30)
