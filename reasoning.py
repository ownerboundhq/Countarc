"""Optional Gemini exception suggestions. No automatic journal posting."""
import os,json,urllib.request,re
from controls import propose
def suggest(c,source,event_id):
    if os.getenv("COUNTARC_AI_CONSENT")!="yes": raise RuntimeError("Explicit AI data consent required")
    row=c.execute("SELECT e.*,x.reason FROM events e JOIN exceptions x ON e.source=x.source AND e.id=x.id WHERE e.source=? AND e.id=?",(source,event_id)).fetchone()
    if not row: raise ValueError("No exception")
    model=os.environ["GEMINI_MODEL"]
    if not re.fullmatch(r"[a-zA-Z0-9.-]+",model): raise ValueError("Invalid model")
    # Do not transmit references, customer identities or raw documents.
    evidence={k:row[k] for k in ("kind","amount","tax")}
    prompt="Suggest a review action for this CAD accounting exception. Amounts are integer cents. Never invent facts. Return JSON with action (review or request_evidence) and explanation. Data: "+json.dumps(evidence)
    req=urllib.request.Request("https://generativelanguage.googleapis.com/v1beta/models/"+model+":generateContent",data=json.dumps({"contents":[{"parts":[{"text":prompt}]}],"generationConfig":{"responseMimeType":"application/json"}}).encode(),headers={"Content-Type":"application/json","x-goog-api-key":os.environ["GEMINI_API_KEY"]})
    with urllib.request.urlopen(req,timeout=30) as r: result=json.load(r)
    body=json.loads(result["candidates"][0]["content"]["parts"][0]["text"])
    if not isinstance(body,dict) or body.get("action") not in ("review","request_evidence") or not isinstance(body.get("explanation"),str) or len(body["explanation"])>2000: raise ValueError("Invalid AI response")
    return propose(c,source,event_id,body)
