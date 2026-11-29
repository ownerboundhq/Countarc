"""Durable local execution state and append-only transition history."""
import json,hashlib
from datetime import datetime,timezone

def init(c):
    c.execute("CREATE TABLE IF NOT EXISTS actions(id TEXT PRIMARY KEY,body TEXT,state TEXT,receipt TEXT,error TEXT)")
    c.execute("CREATE TABLE IF NOT EXISTS action_history(seq INTEGER PRIMARY KEY,action_id TEXT NOT NULL,from_state TEXT,to_state TEXT NOT NULL,detail TEXT,at TEXT NOT NULL)")

def history(c,key,before,after,detail):
    c.execute("INSERT INTO action_history(action_id,from_state,to_state,detail,at) VALUES(?,?,?,?,?)",(key,before,after,detail,datetime.now(timezone.utc).isoformat()))

def transition(c,key,before,after,error=None,receipt=None):
    with c:
        changed=c.execute("UPDATE actions SET state=?,error=?,receipt=COALESCE(?,receipt) WHERE id=? AND state=?",(after,error,receipt,key,before)).rowcount
        if changed: history(c,key,before,after,error)
    return bool(changed)

def enqueue(c,body):
    init(c)
    payload=json.dumps(body,sort_keys=True)
    key=hashlib.sha256(payload.encode()).hexdigest()
    with c:
        if c.execute("INSERT OR IGNORE INTO actions VALUES(?,?,'pending',NULL,NULL)",(key,payload)).rowcount:
            history(c,key,None,"pending","Discovered")
    return key

def execute(c,key,adapter,policy):
    init(c)
    row=c.execute("SELECT body,state,receipt FROM actions WHERE id=?",(key,)).fetchone()
    if not row: raise ValueError("Unknown action")
    body,state,receipt=row; body=json.loads(body)
    if state=="needs_review": return state
    if state=="verified": return state
    if not policy(body):
        target="blocked" if state in ("pending","blocked") else "needs_review"
        if state!=target: transition(c,key,state,target,"Authorization or evidence rejected")
        return target
    if state=="blocked":
        if not transition(c,key,state,"pending"): return "busy"
        state="pending"
    try:
        found=adapter.lookup(key,body)
        if found is None:
            if state!="pending":
                if not transition(c,key,state,"needs_review","Outcome unknown"): return "busy"
                return "needs_review"
            if not transition(c,key,state,"executing"): return "busy"
            state="executing"
            found=adapter.apply(key,body)
        if not transition(c,key,state,"verifying",receipt=json.dumps(found)): return "busy"
        state="verifying"
        verified=adapter.verify(key,body,found)
        target="verified" if verified is True else "needs_review"
        if not transition(c,key,state,target,None if verified is True else "Receipt did not verify"): return "busy"
        return target
    except Exception as e:
        transition(c,key,state,state,type(e).__name__)
        return "retry_lookup"
