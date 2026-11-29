"""Run a private connectivity worker. No live payment or journal mutations."""
import time
import customer_connections as cc
def cycle():
    with cc.registry() as c: owners=[r[0] for r in c.execute("SELECT id FROM customers")]
    for owner in owners:
        try: cc.tick(owner)
        except Exception as e: print("Customer sync failed:",type(e).__name__,flush=True)
if __name__=="__main__":
    while True:
        cycle();time.sleep(30)
