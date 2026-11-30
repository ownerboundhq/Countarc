"""Private accounting worker. Reports actual cycle outcomes without exposing tenant data."""
import os
import time
import customer_connections as cc


def cycle():
    from workspace import init
    result = {"status": "completed", "processed": 0, "failed": 0, "needs_attention": 0}
    if os.getenv("COUNTARC_WORKER_PAUSED", "").lower() == "yes":
        result["status"] = "paused"
        return result
    # Serialize scheduler invocations across processes, including Cloud Run instances.
    with cc.lock("scheduler"):
        with cc.registry() as c:
            owners = [r[0] for r in c.execute("SELECT id FROM customers ORDER BY id")]
        for owner in owners:
            if os.getenv("COUNTARC_WORKER_PAUSED", "").lower() == "yes":
                result["status"] = "paused"
                break
            started = time.time()
            try:
                with cc.lock(owner), cc.tenant(owner) as c:
                    init(c)
                    c.execute("INSERT OR REPLACE INTO worker_status VALUES(1,?,NULL,'working')", (started,))
                cc.tick(owner)
                with cc.lock(owner), cc.tenant(owner) as c:
                    failed_sources = c.execute("SELECT COUNT(*) FROM connections WHERE state='retry'").fetchone()[0]
                    pending_cases = c.execute("SELECT COUNT(*) FROM customer_objectives WHERE state IN ('retry','needs_attention')").fetchone()[0]
                    state = "needs_attention" if failed_sources or pending_cases else "idle"
                    c.execute("UPDATE worker_status SET finished=?,state=? WHERE singleton=1", (time.time(), state))
                    if not failed_sources:
                        c.execute("INSERT OR REPLACE INTO worker_success VALUES(1,?)", (time.time(),))
                    # Do not delete a request submitted while this cycle was in progress.
                    c.execute("DELETE FROM work_requests WHERE requested<=?", (started,))
                result["processed"] += 1
                if state == "needs_attention":
                    result["needs_attention"] += 1
            except Exception as exc:
                result["failed"] += 1
                print("Customer sync failed:", type(exc).__name__, flush=True)
                try:
                    with cc.lock(owner), cc.tenant(owner) as c:
                        init(c)
                        c.execute("INSERT OR REPLACE INTO worker_status VALUES(1,?,?,'needs_attention')", (started, time.time()))
                except Exception as status_error:
                    print("Unable to persist worker status:", type(status_error).__name__, flush=True)
        if result["failed"]:
            result["status"] = "partial_failure"
    return result


if __name__ == "__main__":
    while True:
        cycle()
        time.sleep(30)
