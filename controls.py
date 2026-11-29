"""Local approval queue. Proposals never post automatically."""
import json, hashlib
from datetime import datetime, timezone
def stamp(): return datetime.now(timezone.utc).isoformat()
def init(c):
    c.execute("CREATE TABLE IF NOT EXISTS proposals(id TEXT PRIMARY KEY,source TEXT,event_id TEXT,body TEXT,status TEXT,created TEXT)")
    c.execute("CREATE TABLE IF NOT EXISTS audit(seq INTEGER PRIMARY KEY,actor TEXT,action TEXT,subject TEXT,detail TEXT,at TEXT)")
def propose(c,source,event_id,body):
    init(c)
    if not c.execute("SELECT 1 FROM exceptions WHERE source=? AND id=?",(source,event_id)).fetchone(): raise ValueError("No unresolved exception")
    payload=json.dumps(body,sort_keys=True)
    key=hashlib.sha256(json.dumps([source,event_id,payload]).encode()).hexdigest()
    c.execute("INSERT OR IGNORE INTO proposals VALUES(?,?,?,?,?,?)",(key,source,event_id,payload,"pending",stamp()))
    return key
def decide(c,key,actor,approve):
    init(c)
    if not actor: raise ValueError("Actor required")
    row=c.execute("SELECT * FROM proposals WHERE id=? AND status='pending'",(key,)).fetchone()
    if not row: raise ValueError("No pending proposal")
    status="approved_for_review" if approve else "rejected"
    c.execute("UPDATE proposals SET status=? WHERE id=?",(status,key))
    c.execute("INSERT INTO audit(actor,action,subject,detail,at) VALUES(?,?,?,?,?)",(actor,status,key,row["body"],stamp()))
    return status
