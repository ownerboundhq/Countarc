"""Agent-first shadow pilot. Gemini selects tools; deterministic policy controls writes."""
import os,json,sqlite3,time
from app import db,reconcile
from worker import run
from reports import monthly
from datetime import datetime,timezone
from autonomous import ShadowAdapter,permitted
from execution import enqueue,execute
from google import genai
from google.genai import types

def cycle():
    c=db()
    try:
        adapter=ShadowAdapter(c)
        c.execute("CREATE TABLE IF NOT EXISTS agent_history(id INTEGER PRIMARY KEY,at TEXT,tool TEXT,result TEXT)")
        c.commit()
        def record(name,result):
            with c: c.execute("INSERT INTO agent_history(at,tool,result) VALUES(?,?,?)",(datetime.now(timezone.utc).isoformat(),name,json.dumps(result)))
            return result
        def import_records()->dict:
            """Import locally available normalized financial records."""
            run()
            return record("import_records",{"status":"completed; inspect evidence for results"})
        def inspect_evidence()->dict:
            """Find exact payout matches and count unresolved accounting exceptions."""
            matches,unmatched,bank=reconcile(c)
            # Opaque indices avoid sending provider identifiers to the model.
            return {"match_count":len(matches),"unmatched_payouts":len(unmatched),"unmatched_deposits":len(bank),"exceptions":c.execute("SELECT COUNT(*) FROM exceptions").fetchone()[0]}
        def reconcile_verified()->dict:
            """Record and verify all exact, unique payout matches in the local shadow ledger."""
            results=[]
            for payout,deposit in reconcile(c)[0]:
                body=dict(kind="shadow_reconcile",payout=payout,deposit=deposit)
                key=enqueue(c,body)
                results.append(execute(c,key,adapter,lambda b:permitted(c,b)))
            return record("reconcile_verified",{"verified":results.count("verified"),"other":len(results)-results.count("verified")})
        def report()->dict:
            """Calculate current month shadow ledger totals, not official financial statements."""
            now=datetime.now(timezone.utc)
            r=monthly(c,now.year,now.month)
            return record("report",{k:r[k] for k in ("balanced","revenue","processing_fees","sales_tax_net","complete_financial_statements")})
        if os.getenv("COUNTARC_AI_CONSENT")!="yes": raise RuntimeError("Explicit AI data consent required")
        client=genai.Client(api_key=os.environ["GEMINI_API_KEY"])
        tools=[import_records,inspect_evidence,reconcile_verified,report]
        result=client.models.generate_content(model=os.environ["GEMINI_MODEL"],contents="You are Countarc's autonomous shadow accountant. Import records, inspect evidence, reconcile exact matches, inspect again and report. Use tools, not imagined results. Never claim external books were updated. Escalate unmatched items.",config=types.GenerateContentConfig(tools=tools,automatic_function_calling=types.AutomaticFunctionCallingConfig(maximum_remote_calls=12)))
        record("agent_summary",{"text":result.text})
    finally: c.close()
if __name__=="__main__":
    while True:
        try: cycle()
        except Exception as e: print(type(e).__name__,flush=True)
        time.sleep(300)
