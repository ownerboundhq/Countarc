"""Workspace-level autonomous accounting coordinator.

The model selects a case and tool at each step, receives actual tool results, and may
switch cases or resume after interruption. It cannot construct postings or call APIs
outside the capability registry. No raw records, references, names or amounts are
transmitted to the model. Deterministic policy remains the financial authority.
"""
import os,json,time
from collections import Counter
import agent_core

TOOLS={
    "inspect_case":"Inspect a pending case: current accounting evidence, eligibility, and previous outcomes.",
    "investigate_case":"Investigate source availability, evidence conflicts and related cases across connected systems.",
    "prepare_work":"Prepare the accounting artifact for an inspected eligible case.",
    "verify_work":"Independently re-evaluate the source evidence and verify or materialize the prepared accounting artifact.",
    "request_decision":"Escalate an investigated case with a specific unresolved evidence problem."
}
def init(c):
    c.executescript("""CREATE TABLE IF NOT EXISTS coordinator_cases(
      objective_id TEXT NOT NULL,revision TEXT NOT NULL,inspected INTEGER NOT NULL DEFAULT 0,
      investigated INTEGER NOT NULL DEFAULT 0,steps INTEGER NOT NULL DEFAULT 0,
      PRIMARY KEY(objective_id,revision));
    CREATE TABLE IF NOT EXISTS coordinator_history(
      seq INTEGER PRIMARY KEY,at TEXT NOT NULL,objective_id TEXT,revision TEXT,
      tool TEXT NOT NULL,result TEXT NOT NULL);
    CREATE TABLE IF NOT EXISTS coordinator_state(
      singleton INTEGER PRIMARY KEY CHECK(singleton=1),next_at REAL NOT NULL,
      state TEXT NOT NULL,detail TEXT NOT NULL);""")
def now():
    from customer_accountant import stamp
    return stamp()
def record(c,key,rev,tool,result):
    from customer_accountant import encode
    c.execute("INSERT INTO coordinator_history(at,objective_id,revision,tool,result) VALUES(?,?,?,?,?)",(now(),key,rev,tool,encode(result)))
def flags(c,row):
    r=c.execute("SELECT inspected,investigated,steps FROM coordinator_cases WHERE objective_id=? AND revision=?",(row["id"],row["revision"])).fetchone()
    return tuple(r) if r else (0,0,0)
def prepared(c,row,expected):
    from customer_accountant import encode
    r=c.execute("SELECT body FROM customer_artifacts WHERE objective_id=? AND revision=?",(row["id"],row["revision"])).fetchone()
    return bool(r and r[0]==encode(expected))
def pending(c):
    return c.execute("""SELECT * FROM customer_objectives
      WHERE state IN ('pending','retry') AND next_at<=?
      ORDER BY updated,id LIMIT 16""",(time.time(),)).fetchall()
def describe(c,row):
    from customer_accountant import outcome
    expected=outcome(row["kind"],json.loads(row["evidence"]))
    i,v,s=flags(c,row)
    return dict(case_id=row["id"],role=row["role"],kind=row["kind"],inspected=bool(i),
        investigated=bool(v),prepared=prepared(c,row,expected),
        eligible=expected["type"]!="exception",steps=s,attempts=row["attempts"])
def evidence_keys(kind,e):
    """Internal join keys never passed to the model. Do not link unrelated amounts."""
    keys=set()
    if kind in ("bank","bank_journal"):
        t=e.get("transaction",{})
        if t.get("id"): keys.add(("bank_transaction",t["id"]))
        if t.get("reference"): keys.add(("reference",t["reference"]))
    if kind in ("payment","shopify_settlement"):
        p=e.get("payment") or e.get("payout") or {}
        ref=p.get("PaymentRefNum") or p.get("externalTraceId")
        if ref: keys.add(("reference",ref))
        for t in e.get("candidates",[]):
            if t.get("id"): keys.add(("bank_transaction",t["id"]))
    return keys
def investigate(c,row,expected,e):
    from customer_accountant import fresh
    keys=evidence_keys(row["kind"],e);related=Counter()
    if keys:
        for other in c.execute("SELECT id,kind,evidence,state FROM customer_objectives WHERE id<>? AND state<>'inactive' AND kind IN ('payment','shopify_settlement','bank','bank_journal')",(row["id"],)):
            if keys & evidence_keys(other["kind"],json.loads(other["evidence"])):
                related[other["kind"]+":"+other["state"]]+=1
    provider_flags={p:fresh(c,p) for p in ("quickbooks","wave","xero","plaid","shopify")}
    result=dict(reason=expected.get("reason","supported_evidence"),source_ready=provider_flags,
        related=dict(related),candidate_count=len(e.get("candidates",[])),
        component_count=len(e.get("components",[])),policy_count=len(e.get("policies",[])),
        reference_count=e.get("reference_count",e.get("payment_reference_count",0)))
    # Only counts, bounded enum values and booleans are sent to the model.
    return result
def gemini(c,context):
    from google import genai
    from google.genai import types
    agent_core.reserve(c)
    declarations=[types.FunctionDeclaration(name=name,description=desc,
        parameters_json_schema={"type":"object","properties":{"case_id":{"type":"string"}},"required":["case_id"],"additionalProperties":False}) for name,desc in TOOLS.items()]
    with genai.Client(api_key=os.environ["GEMINI_API_KEY"],http_options=types.HttpOptions(timeout=30000)) as client:
        result=client.models.generate_content(model=os.environ["GEMINI_MODEL"],
            contents="You are Countarc's autonomous accounting coordinator. Choose the next useful tool and case from the available queue. Resolve eligible work; investigate exceptions before escalation. Prioritize financial discrepancies and avoid repeating completed steps. Never invent evidence or bypass policy. Prioritize eventual completion of every case. Workspace tool results and current queue: "+json.dumps(context),
            config=types.GenerateContentConfig(tools=[types.Tool(function_declarations=declarations)],
                automatic_function_calling=types.AutomaticFunctionCallingConfig(disable=True),
                tool_config=types.ToolConfig(function_calling_config=types.FunctionCallingConfig(mode="ANY")),max_output_tokens=512))
    calls=result.function_calls or []
    if len(calls)!=1: raise ValueError("Exactly one tool call required")
    return calls[0].name,dict(calls[0].args or {})
def execute(c,row,tool):
    import customer_accountant as ca
    import bank_ledger
    p=ca.permission(c)
    if not p or not p[0] or not p[1]: raise RuntimeError("Customer AI permission required")
    key,rev=row["id"],row["revision"]
    current=c.execute("SELECT * FROM customer_objectives WHERE id=? AND revision=? AND state IN ('pending','retry') AND next_at<=?",(key,rev,time.time())).fetchone()
    if not current: raise ValueError("Case is not active")
    e=json.loads(current["evidence"]);expected=ca.outcome(current["kind"],e)
    i,v,s=flags(c,current)
    if s>=12: raise ValueError("Case step limit")
    eligible=expected["type"]!="exception"
    ready=prepared(c,current,expected)
    with c:
        c.execute("INSERT OR IGNORE INTO coordinator_cases(objective_id,revision) VALUES(?,?)",(key,rev))
        if tool=="inspect_case" and not i:
            c.execute("UPDATE coordinator_cases SET inspected=1 WHERE objective_id=? AND revision=?",(key,rev))
            result=dict(eligible=eligible,reason=expected.get("reason","supported_evidence"),artifact_type=expected["type"],prepared=ready,
                previous_outcomes=[r[0] for r in c.execute("SELECT result FROM customer_work_log WHERE objective_id=? AND tool IN ('verify','escalate') ORDER BY seq DESC LIMIT 3",(key,))])
        elif tool=="investigate_case" and i and not v:
            result=investigate(c,current,expected,e)
            c.execute("UPDATE coordinator_cases SET investigated=1 WHERE objective_id=? AND revision=?",(key,rev))
        elif tool=="prepare_work" and i and eligible and not ready:
            c.execute("INSERT OR REPLACE INTO customer_artifacts VALUES(?,?,?,0,?)",(key,rev,ca.encode(expected),now()))
            result=dict(prepared=True,artifact_type=expected["type"])
            ca.log(c,key,rev,"prepare","prepared")
        elif tool=="verify_work" and i and eligible and ready:
            # Recompute again from persisted evidence rather than trust model or artifact.
            actual=ca.outcome(current["kind"],json.loads(c.execute("SELECT evidence FROM customer_objectives WHERE id=? AND revision=?",(key,rev)).fetchone()[0]))
            if ca.encode(actual)!=ca.encode(expected) or not prepared(c,current,actual): raise ValueError("Evidence changed")
            if actual["type"]=="bank_journal": bank_ledger.materialize(c,key,rev,actual)
            c.execute("UPDATE customer_artifacts SET verified=1 WHERE objective_id=? AND revision=?",(key,rev))
            c.execute("UPDATE customer_objectives SET state='verified',detail='Local evidence verified',updated=?,next_at=0 WHERE id=? AND revision=?",(now(),key,rev))
            ca.log(c,key,rev,"verify","verified")
            result=dict(verified=True,artifact_type=actual["type"])
        elif tool=="request_decision" and i and v and not eligible:
            c.execute("UPDATE customer_objectives SET state='needs_attention',detail=?,updated=?,next_at=0 WHERE id=? AND revision=?",(expected["reason"],now(),key,rev))
            ca.log(c,key,rev,"escalate",expected["reason"])
            result=dict(escalated=True,reason=expected["reason"])
        else: raise ValueError("Tool not authorized for current case")
        c.execute("UPDATE coordinator_cases SET steps=steps+1 WHERE objective_id=? AND revision=?",(key,rev))
        record(c,key,rev,tool,result)
    return result
def run(c,decide=None,max_steps=32):
    """A bounded session, resumed from durable cases and history on the next worker tick."""
    from customer_accountant import permission
    p=permission(c)
    if not p or not p[0] or not p[1]: return
    init(c)
    state=c.execute("SELECT next_at FROM coordinator_state WHERE singleton=1").fetchone()
    if state and state[0]>time.time(): return
    if not 1<=max_steps<=64: raise ValueError("Invalid session budget")
    decide=decide or (lambda context:gemini(c,context))
    for _ in range(max_steps):
        rows=pending(c)
        if not rows: break
        queue=[describe(c,r) for r in rows]
        # Only successful structured tool outputs are sent back, with opaque case handles.
        history=[dict(case_id=r[0],tool=r[1],result=json.loads(r[2])) for r in c.execute("SELECT objective_id,tool,result FROM coordinator_history WHERE objective_id IS NOT NULL ORDER BY seq DESC LIMIT 8")]
        by_id={r["id"]:r for r in rows}
        try:
            tool,args=decide(dict(queue=queue,recent_tool_results=history,remaining_steps=max_steps-_))
            if tool not in TOOLS or not isinstance(args,dict) or set(args)!={"case_id"} or not isinstance(args["case_id"],str) or args["case_id"] not in by_id:
                raise ValueError("Invalid case or capability")
            execute(c,by_id[args["case_id"]],tool)
        except Exception as e:
            # Failure is not financial completion. Preserve the case and back off.
            # Record type only (provider errors could contain sensitive payloads).
            with c:
                record(c,None,None,"session_error",dict(error=type(e).__name__))
                c.execute("INSERT OR REPLACE INTO coordinator_state VALUES(1,?,'retry',?)",(time.time()+60,type(e).__name__))
            return
    with c:
        c.execute("INSERT OR REPLACE INTO coordinator_state VALUES(1,0,?,?)",("working" if pending(c) else "idle","Session completed"))
def status(c):
    from customer_accountant import exists
    if not exists(c,"coordinator_state"): return None
    row=c.execute("SELECT state,detail FROM coordinator_state WHERE singleton=1").fetchone()
    if not row: return None
    counts=dict(c.execute("SELECT tool,COUNT(*) FROM coordinator_history GROUP BY tool"))
    return dict(state=row[0],detail=row[1],counts=counts)
