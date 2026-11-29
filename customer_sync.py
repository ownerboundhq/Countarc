"""Run a private connectivity worker. No live payment or journal mutations."""
import time
import customer_connections as cc
def cycle():
    with cc.registry() as c: owners=[r[0] for r in c.execute("SELECT id FROM customers")]
    for owner in owners:
        try:
            from workspace import init
            with cc.lock(owner),cc.tenant(owner) as c:
                init(c)
                c.execute("INSERT OR REPLACE INTO worker_status VALUES(1,?,NULL,'working')",(time.time(),))
            cc.tick(owner)
            with cc.lock(owner),cc.tenant(owner) as c:
                c.execute("UPDATE worker_status SET finished=?,state='idle' WHERE singleton=1",(time.time(),))
                c.execute("DELETE FROM work_requests")
        except Exception as e:
            print("Customer sync failed:",type(e).__name__,flush=True)
            with cc.lock(owner),cc.tenant(owner) as c:
                c.execute("UPDATE worker_status SET finished=?,state='needs_attention' WHERE singleton=1",(time.time(),))
if __name__=="__main__":
    while True:
        cycle();time.sleep(30)

