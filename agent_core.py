"""Persistent evidence-driven agent. The model chooses tools, never journal lines."""
import hashlib,json,os,time
from datetime import datetime,timezone
from execution import enqueue,execute
from app import reconcile
import settlement

TOOLS={"inspect":"Investigate current objective and historical outcome.",
       "settle":"Execute authorized exact settlement in the shadow ledger.",
       "verify":"Independently verify current settlement receipt and journal.",
       "escalate":"Record a request for missing or conflicting evidence."}
def digest(x): return hashlib.sha256(json.dumps(x,sort_keys=True).encode()).hexdigest()
def stamp(): return datetime.now(timezone.utc).isoformat()
def init(c):
    c.execute("CREATE TABLE IF NOT EXISTS objectives(id TEXT PRIMARY KEY,kind TEXT,subject TEXT,evidence TEXT,revision TEXT,state TEXT,detail TEXT,attempts INTEGER,next_at REAL,updated TEXT)")
    c.execute("CREATE TABLE IF NOT EXISTS objective_memory(id TEXT PRIMARY KEY,objective_id TEXT,revision TEXT,outcome TEXT,reason TEXT,at TEXT)")
    c.execute("CREATE TABLE IF NOT EXISTS objective_steps(seq INTEGER PRIMARY KEY,objective_id TEXT,revision TEXT,tool TEXT,result TEXT,at TEXT)")
    c.execute("CREATE TABLE IF NOT EXISTS agent_budget(day TEXT PRIMARY KEY,calls INTEGER)")
    c.commit()

def evidence(c,kind,subject):
    matches,payouts,deposits=reconcile(c)
    if kind=="payout":
        pair=next(((p,d) for p,d in matches if p==subject),None)
        p=c.execute("SELECT amount,tax,date,ref FROM events WHERE source='shopify' AND id=?",(subject,)).fetchone()
        if not p: raise ValueError("Missing payout")
        related=[tuple(r) for r in c.execute("SELECT source,id,amount,tax,date,ref FROM events WHERE ((source='bank' AND kind='bank_deposit') OR (source='shopify' AND kind='payout')) AND ref=? ORDER BY source,id",(p[3],))] if p[3] else []
        body=dict(kind="shadow_reconcile",payout=pair[0],deposit=pair[1]) if pair else None
        eligible=bool(body and settlement.eligible(c,body))
        key=digest(body) if body else None
        verified=bool(eligible and settlement.verify(c,key,body,settlement.lookup(c,key,body)))
        action=c.execute("SELECT state FROM actions WHERE id=?",(key,)).fetchone() if key else None
        bank=[r for r in related if r[0]=="bank"]
        exact=[r for r in bank if r[2]==p[0] and r[3]==0]
        if eligible: reason="exact_evidence"
        elif not p[3]: reason="missing_reference"
        elif len(exact)>1 or sum(1 for r in related if r[0]=="shopify" and r[2]==p[0])>1: reason="ambiguous_reference"
        elif bank and not exact: reason="amount_mismatch"
        elif not bank: reason="missing_bank_evidence"
        else: reason="settlement_policy_failed"
        return dict(body=body,eligible=eligible,verified=verified,action=action[0] if action else None,reason=reason,source=[list(p),related],candidate_count=len(bank),exact_count=len(exact))
    if kind=="deposit":
        return dict(eligible=False,verified=False,reason="unmatched_bank_deposit",source=subject)
    return dict(eligible=False,verified=False,reason="source_exception",source=subject)

def discover(c):
    from issues import discover as register
    register(c)
    matches,payouts,deposits=reconcile(c)
    goals={("payout",p) for p in payouts}|{("payout",p) for p,d in matches}|{("deposit",d) for d in deposits}
    for row in c.execute("SELECT id FROM accounting_issues WHERE state='open' AND kind IN ('import_exception','provider_payout_review')"):
        goals.add(("exception",row[0]))
    now=stamp()
    with c:
        for kind,subject in sorted(goals):
            key=digest([kind,subject]); ev=evidence(c,kind,subject)
            # Action state/receipt are observations, not the external evidence fingerprint.
            revision=digest({k:v for k,v in ev.items() if k not in ("verified","action")})
            old=c.execute("SELECT revision,state FROM objectives WHERE id=?",(key,)).fetchone()
            state="verified" if ev["verified"] else "pending"
            if not old:
                c.execute("INSERT INTO objectives VALUES(?,?,?,?,?,?,?,0,0,?)",(key,kind,subject,json.dumps(ev),revision,state,"Discovered",now))
            elif old[0]!=revision or (old[1]=="verified" and not ev["verified"]) or (old[1]!="verified" and ev["verified"]):
                c.execute("UPDATE objectives SET evidence=?,revision=?,state=?,detail=?,attempts=0,next_at=0,updated=? WHERE id=?",(json.dumps(ev),revision,state,"Evidence changed",now,key))
                if state=="verified":
                    recovered=c.execute("SELECT * FROM objectives WHERE id=?",(key,)).fetchone()
                    trace(c,recovered,"recover_verify","verified")
                    remember(c,recovered,"verified","receipt_verified")
            else:
                c.execute("UPDATE objectives SET evidence=? WHERE id=?",(json.dumps(ev),key))
        for row in c.execute("SELECT id,kind,subject,state FROM objectives").fetchall():
            if (row[1],row[2]) not in goals and row[3] not in ("superseded","verified"):
                c.execute("UPDATE objectives SET state='superseded',detail='No longer in discrepancy register',updated=? WHERE id=?",(now,row[0]))

def remember(c,row,outcome,reason):
    key=digest([row["id"],row["revision"],outcome,reason])
    with c: c.execute("INSERT OR IGNORE INTO objective_memory VALUES(?,?,?,?,?,?)",(key,row["id"],row["revision"],outcome,reason,stamp()))

def finish(c,row,state,reason):
    with c:
        c.execute("UPDATE objectives SET state=?,detail=?,updated=?,next_at=0 WHERE id=? AND revision=?",(state,reason,stamp(),row["id"],row["revision"]))
        remember(c,row,state,reason)

def trace(c,row,tool,result):
    with c: c.execute("INSERT INTO objective_steps(objective_id,revision,tool,result,at) VALUES(?,?,?,?,?)",(row["id"],row["revision"],tool,result,stamp()))

def local_policy(context):
    """Offline deterministic reasoning baseline; not a live AI model."""
    if not context["inspected"]: return "inspect"
    if context["verified"]: return "verify"
    if context["eligible"] and context["action"] not in ("needs_review","verified"): return "settle"
    return "escalate"

def reserve(c):
    if os.getenv("COUNTARC_AI_CONSENT")!="yes": raise RuntimeError("AI consent required")
    if os.getenv('DATABASE_URL'):
        import customer_connections as cc
        cap=int(os.getenv('COUNTARC_AI_OPERATOR_DAILY_CALLS','200'))
        if not 1<=cap<=10000: raise ValueError('Invalid operator AI call limit')
        with cc.registry() as registry:
            registry.execute('CREATE TABLE IF NOT EXISTS operator_ai_budget(day TEXT PRIMARY KEY,calls INTEGER NOT NULL)')
            registry.execute('BEGIN IMMEDIATE')
            day=stamp()[:10]
            registry.execute('INSERT OR IGNORE INTO operator_ai_budget VALUES(?,0)',(day,))
            if not registry.execute('UPDATE operator_ai_budget SET calls=calls+1 WHERE day=? AND calls<?',(day,cap)).rowcount:
                raise RuntimeError('Operator AI daily budget exhausted')
    limit=int(os.environ["COUNTARC_AI_DAILY_CALLS"])
    if not 1<=limit<=1000: raise ValueError("Invalid AI daily call limit")
    day=stamp()[:10]
    c.execute("BEGIN IMMEDIATE")
    try:
        c.execute("INSERT OR IGNORE INTO agent_budget VALUES(?,0)",(day,))
        if not c.execute("UPDATE agent_budget SET calls=calls+1 WHERE day=? AND calls<?",(day,limit)).rowcount: raise RuntimeError("AI daily budget exhausted")
        c.commit()
    except BaseException:
        c.rollback(); raise

def gemini(c,context,tools=None):
    """One explicit native function call per decision; no auto-execution."""
    from google import genai
    from google.genai import types
    tools=TOOLS if tools is None else tools
    reserve(c)
    client=genai.Client(api_key=os.environ["GEMINI_API_KEY"])
    declarations=[types.FunctionDeclaration(name=n,description=d) for n,d in tools.items()]
    result=client.models.generate_content(model=os.environ["GEMINI_MODEL"],contents="Select exactly one tool for the accounting objective. Never guess evidence. Inspect first; verify after execution; escalate uncertainty. Facts: "+json.dumps(context),config=types.GenerateContentConfig(tools=[types.Tool(function_declarations=declarations)],automatic_function_calling=types.AutomaticFunctionCallingConfig(disable=True),tool_config=types.ToolConfig(function_calling_config=types.FunctionCallingConfig(mode="ANY")),max_output_tokens=256))
    calls=result.function_calls or []
    if len(calls)!=1 or calls[0].name not in tools or calls[0].args: raise ValueError("Invalid model tool selection")
    return calls[0].name

def work(c,adapter,row,planner):
    from autonomous import permitted
    inspected=False
    for _ in range(6):
        ev=evidence(c,row["kind"],row["subject"])
        memory=[dict(r) for r in c.execute("SELECT outcome,reason FROM objective_memory WHERE objective_id=? ORDER BY at DESC LIMIT 3",(row["id"],))]
        # Only fixed enumerations and flags; never send source IDs, raw records, or untrusted notes.
        context=dict(kind=row["kind"],eligible=ev["eligible"],verified=ev["verified"],action=ev.get("action"),reason=ev["reason"],inspected=inspected,memory=memory,candidate_count=ev.get("candidate_count",0) if inspected else None,exact_count=ev.get("exact_count",0) if inspected else None)
        choice=planner(context)
        if not isinstance(choice,str) or choice not in TOOLS:
            trace(c,row,"rejected","Unknown tool"); raise ValueError("Unknown tool")
        if choice=="inspect":
            inspected=True; trace(c,row,choice,ev["reason"]); continue
        if not inspected:
            trace(c,row,"rejected","Inspection required"); raise ValueError("Inspection required")
        if choice=="settle":
            if not ev["eligible"] or ev["verified"] or ev.get("action") in ("needs_review","verified"):
                trace(c,row,"rejected","Settlement not authorized"); raise ValueError("Settlement not authorized")
            key=enqueue(c,ev["body"])
            status=execute(c,key,adapter,lambda b:permitted(c,b))
            trace(c,row,choice,status)
            if status not in ("verified",): raise RuntimeError("Settlement requires retry or review")
            continue
        if choice=="verify":
            if not ev["verified"]:
                trace(c,row,"rejected","Receipt not verified"); raise ValueError("Receipt not verified")
            trace(c,row,choice,"verified"); finish(c,row,"verified","receipt_verified"); return
        if choice=="escalate":
            if ev["verified"] or (ev["eligible"] and ev.get("action") not in ("needs_review","verified")):
                trace(c,row,"rejected","Routine work remains"); raise ValueError("Routine work remains")
            trace(c,row,choice,ev["reason"]); finish(c,row,"needs_attention",ev["reason"]); return
    raise RuntimeError("Decision step limit exhausted")

def run(c,adapter,planner=None):
    init(c); discover(c)
    if planner is None:
        mode=os.getenv("COUNTARC_AGENT_MODE","local")
        if mode not in ("local","gemini"): raise ValueError("Unknown agent mode")
        planner=(lambda context:gemini(c,context)) if mode=="gemini" else local_policy
    for row in c.execute("SELECT * FROM objectives WHERE state IN ('pending','retry') AND next_at<=? ORDER BY id LIMIT 100",(time.time(),)).fetchall():
        try:
            work(c,adapter,row,planner)
        except Exception as e:
            attempts=row["attempts"]+1
            state="needs_attention" if attempts>=5 else "retry"
            with c:
                c.execute("UPDATE objectives SET state=?,detail=?,attempts=?,next_at=?,updated=? WHERE id=?",(state,type(e).__name__,attempts,time.time()+min(3600,30*2**attempts),stamp(),row["id"]))
                trace(c,row,"error",type(e).__name__)
    return dict(c.execute("SELECT state,COUNT(*) FROM objectives GROUP BY state"))

def cycle():
    from autonomous import cycle as supervise
    return supervise()

if __name__=="__main__":
    while True:
        try: cycle()
        except Exception as e: print("Agent failure:",type(e).__name__,flush=True)
        time.sleep(30)

