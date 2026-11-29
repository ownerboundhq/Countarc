"""Durable execution protocol. Provider adapters must implement lookup, apply, verify.
No live writes are enabled by default. Ambiguous writes require reconciliation."""
import json,hashlib
def init(c):
    c.execute("CREATE TABLE IF NOT EXISTS actions(id TEXT PRIMARY KEY,body TEXT,state TEXT,receipt TEXT,error TEXT)")
def enqueue(c,body):
    init(c)
    payload=json.dumps(body,sort_keys=True)
    key=hashlib.sha256(payload.encode()).hexdigest()
    with c: c.execute("INSERT OR IGNORE INTO actions VALUES(?,?,'pending',NULL,NULL)",(key,payload))
    return key
def execute(c,key,adapter,policy):
    init(c)
    row=c.execute("SELECT body,state,receipt FROM actions WHERE id=?",(key,)).fetchone()
    if not row: raise ValueError("Unknown action")
    body,state,receipt=row; body=json.loads(body)
    if state=="verified": return state
    if not policy(body): return "blocked"
    # Lookup must distinguish authoritative absence from unavailable evidence.
    try:
        found=adapter.lookup(key,body)
        if found is None:
            if state!="pending":
                with c: c.execute("UPDATE actions SET state='needs_review',error='Outcome unknown' WHERE id=?",(key,))
                return "needs_review"
            with c:
                changed=c.execute("UPDATE actions SET state='executing' WHERE id=? AND state='pending'",(key,)).rowcount
            if changed!=1: return "busy"
            found=adapter.apply(key,body)
        with c: c.execute("UPDATE actions SET state='verifying',receipt=? WHERE id=?",(json.dumps(found),key))
        verified=adapter.verify(key,body,found)
        state="verified" if verified is True else "needs_review"
        with c: c.execute("UPDATE actions SET state=? WHERE id=?",(state,key))
        return state
    except Exception as e:
        with c: c.execute("UPDATE actions SET error=? WHERE id=?",(type(e).__name__,key))
        return "retry_lookup"
