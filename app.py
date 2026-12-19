import csv, io, sqlite3, os, secrets, hmac
from decimal import Decimal
from flask import Flask, request, redirect, render_template_string, abort
from execution import init as init_actions
app=Flask(__name__)
DB=os.getenv("COUNTARC_DB","countarc.db")
def db():
    c=sqlite3.connect(DB); c.row_factory=sqlite3.Row
    c.executescript("""CREATE TABLE IF NOT EXISTS events(source TEXT,id TEXT,date TEXT,kind TEXT,amount INTEGER,tax INTEGER,ref TEXT,PRIMARY KEY(source,id));
    CREATE TABLE IF NOT EXISTS journal(source TEXT,id TEXT,account TEXT,cents INTEGER);
    CREATE TABLE IF NOT EXISTS exceptions(source TEXT,id TEXT,reason TEXT,PRIMARY KEY(source,id));""")
    return c
def cents(v):
    d=Decimal(v)
    if not d.is_finite() or d*100 != (d*100).to_integral_value(): raise ValueError("Invalid money")
    return int(d*100)
def entries(kind,a,t):
    if a<=0 or t<0 or t>a: raise ValueError("Invalid amount")
    if kind=="sale": return [("Processor clearing",a),("Revenue",-(a-t)),("Sales tax payable",-t)]
    if kind=="refund": return [("Processor clearing",-a),("Revenue",a-t),("Sales tax payable",t)]
    if t: raise ValueError("Tax not supported for this event")
    if kind=="fee": return [("Processing fees",a),("Processor clearing",-a)]
    if kind=="payout": return [("Payouts in transit",a),("Processor clearing",-a)]
    raise ValueError("Unsupported transaction type")
def ingest(c,source,rows,*,provider=False):
    from datetime import date
    for r in rows:
        i=r["id"].strip(); day=date.fromisoformat(r["date"]).isoformat(); k=r["kind"]; a=cents(r["amount"]); t=cents(r.get("tax") or "0"); ref=r.get("ref","")
        if not i: raise ValueError("Missing ID")
        if source=="bank" and not provider:
            if i.startswith("ofx:"): raise ValueError("OFX transaction IDs are reserved")
            bound=c.execute("SELECT 1 FROM sqlite_master WHERE type='table' AND name='bank_ofx_config'").fetchone()
            cutoff=c.execute("SELECT cutoff FROM bank_ofx_config WHERE singleton=1").fetchone() if bound else None
            if cutoff and day>=cutoff[0]: raise ValueError("CSV bank records overlap OFX cutover")
        if source=="shopify" and k=="payout" and not provider:
            if i.startswith("gid://shopify/ShopifyPaymentsPayout/"): raise ValueError("Provider payout IDs are reserved for API sync")
            bound=c.execute("SELECT 1 FROM sqlite_master WHERE type=\'table\' AND name=\'payout_sync_config\'").fetchone()
            cutoff=c.execute("SELECT cutoff FROM payout_sync_config WHERE singleton=1").fetchone() if bound else None
            if cutoff and day>=cutoff[0]: raise ValueError("CSV payout overlaps API cutover")
        old=c.execute("SELECT * FROM events WHERE source=? AND id=?",(source,i)).fetchone()
        if old:
            if tuple(old)!=(source,i,day,k,a,t,ref): raise ValueError("Conflicting duplicate: "+i)
            continue
        c.execute("INSERT INTO events VALUES(?,?,?,?,?,?,?)",(source,i,day,k,a,t,ref))
        if k=="bank_deposit" and source=="bank" and a>0 and t==0: continue
        try:
            if source!="shopify": raise ValueError("Source requires review")
            lines=entries(k,a,t)
            assert sum(v for _,v in lines)==0
            c.executemany("INSERT INTO journal VALUES(?,?,?,?)",[(source,i,n,v) for n,v in lines if v])
        except ValueError as e:
            c.execute("INSERT INTO exceptions VALUES(?,?,?)",(source,i,str(e)))
def reconcile(c):
    payouts=c.execute("SELECT * FROM events WHERE source='shopify' AND kind='payout' AND amount>0 AND tax=0").fetchall()
    deposits=c.execute("SELECT * FROM events WHERE source='bank' AND kind='bank_deposit' AND amount>0 AND tax=0").fetchall()
    matched=[]; unmatched=[]
    for p in payouts:
        candidates=[d for d in deposits if p["ref"] and p["ref"]==d["ref"] and p["amount"]==d["amount"]]
        if len(candidates)==1 and sum(1 for q in payouts if q["ref"]==p["ref"] and q["amount"]==p["amount"])==1: matched.append((p["id"],candidates[0]["id"]))
        else: unmatched.append(p["id"])
    return matched,unmatched,[d["id"] for d in deposits if d["id"] not in {b for _,b in matched}]
@app.before_request
def auth():
    password=os.getenv("COUNTARC_PASSWORD")
    if not password: abort(503,"Set COUNTARC_PASSWORD before running")
    a=request.authorization
    if not a or not hmac.compare_digest(a.password or "",password): return ("Authentication required",401,{"WWW-Authenticate":'Basic realm="Countarc"'})
    if request.method=="POST" and not hmac.compare_digest(request.form.get("csrf",""),csrf): abort(403)
csrf=secrets.token_urlsafe(32)
from onboarding_view import register as register_onboarding
register_onboarding(app,db,csrf)
from onboarding_view import register_assessment
register_assessment(app,db)
@app.route("/",methods=["GET","POST"])
def home():
    c=db()
    try:
        if request.method=="POST":
            from onboarding import allow_reads
            if not allow_reads(c): abort(403,"Read permission is required in setup")
            source=request.form["source"]
            if source not in ("shopify","bank","wave"): abort(400)
            f=request.files["file"]; raw=f.read(2_000_001)
            if len(raw)>2_000_000: abort(413)
            try:
                if (f.filename or "").lower().endswith(".ofx"):
                    if source!="bank": raise ValueError("OFX is a bank statement")
                    from bank_ofx import import_ofx
                    import_ofx(c,raw)
                else:
                    with c: ingest(c,source,csv.DictReader(io.StringIO(raw.decode("utf-8-sig"))))
            except (ValueError,KeyError,ArithmeticError) as e: return ("Import rejected: "+str(e),400)
            return redirect("/")
        balances=c.execute("SELECT account,SUM(cents) total FROM journal GROUP BY account").fetchall()
        exceptions=c.execute("SELECT * FROM exceptions").fetchall()
        matched,unmatched,bank=reconcile(c)
        init_actions(c)
        actions=c.execute("SELECT id,state,error FROM actions ORDER BY rowid DESC LIMIT 100").fetchall()
        objectives=c.execute("SELECT kind,subject,state,detail FROM objectives ORDER BY updated DESC LIMIT 100").fetchall() if c.execute("SELECT 1 FROM sqlite_master WHERE type=\'table\' AND name=\'objectives\'").fetchone() else []
        issue_rows=c.execute("SELECT kind,subject,detail,state FROM accounting_issues ORDER BY state,last_seen DESC LIMIT 100").fetchall() if c.execute("SELECT 1 FROM sqlite_master WHERE type=\'table\' AND name=\'accounting_issues\'").fetchone() else []
        provider_issues=c.execute("SELECT id,reason FROM provider_payouts WHERE status=\'review\' ORDER BY id LIMIT 100").fetchall() if c.execute("SELECT 1 FROM sqlite_master WHERE type=\'table\' AND name=\'provider_payouts\'").fetchone() else []
        verified=c.execute("SELECT COUNT(*) FROM actions WHERE state=\'verified\'").fetchone()[0]
        accounting=c.execute("SELECT provider,environment,synced_at FROM accounting_connection WHERE singleton=1").fetchone() if c.execute("SELECT 1 FROM sqlite_master WHERE type=\'table\' AND name=\'accounting_connection\'").fetchone() else None
        return render_template_string(PAGE,accounting=accounting,objectives=objectives,issue_rows=issue_rows,provider_issues=provider_issues,actions=actions,verified=verified,balances=balances,exceptions=exceptions,matched=matched,unmatched=unmatched,bank=bank,csrf=csrf,count=c.execute("SELECT COUNT(*) FROM events").fetchone()[0])
    finally: c.close()
PAGE="""<!doctype html><meta name=viewport content="width=device-width,initial-scale=1"><title>Countarc</title><style>body{font:16px system-ui;background:#f4f7f8;color:#142b40;max-width:960px;margin:40px auto;padding:20px}section{background:white;padding:24px;margin:16px 0;border-radius:16px}h1{font-size:42px;letter-spacing:-2px}button{background:#142b40;color:white;padding:12px;border:0;border-radius:8px}td{padding:8px 20px}input,select{margin:8px}</style><h1>countarc.</h1><p>AI tax filing · Record review · Pilot / shadow ledger</p><p><a href='/onboarding'>Set up record checks →</a> · <a href='/assessment'>Initial assessment</a></p><section><h2>Import records</h2><form method=post enctype=multipart/form-data><input type=hidden name=csrf value="{{csrf}}"><select name=source><option>shopify</option><option>bank</option><option>wave</option></select><input type=file name=file accept=.csv,.ofx required><button>Import and reconcile</button></form><small>Normalized CSV: id,date,kind,amount,tax,ref. Bank OFX supported after cutover configuration.</small></section><section><h2>Accounting overview</h2><p>{{count}} imported records · {{matched|length}} candidate payout matches · {{verified}} verified settlements</p><table>{% for b in balances %}<tr><td>{{b.account}}</td><td>{{'%.2f'|format(b.total/100)}}</td></tr>{% endfor %}</table><small>Debit positive, credit negative. CAD. Partial ledger, not financial statements. Payouts remain in transit until the autonomous worker verifies a bank deposit. Existing pre-upgrade ledgers need review before use.</small></section><section><h2>Accounting system</h2>{% if accounting %}<p>{{accounting.provider}} · {{accounting.environment}} · Last successful read {{accounting.synced_at}} · Read only</p>{% else %}<p>No accounting provider synchronized yet.</p>{% endif %}</section><section><h2>Accountant objectives</h2>{% for o in objectives %}<p>{{o.kind}} · {{o.state}} · {{o.detail}}</p>{% else %}<p>No objectives discovered.</p>{% endfor %}</section><section><h2>Accountant work</h2>{% for a in actions %}<p>{{a.id[:12]}} · {{a.state}}{% if a.error %} · {{a.error}}{% endif %}</p>{% else %}<p>No discovered actions yet.</p>{% endfor %}</section><section><h2>Persistent discrepancies</h2>{% for issue in issue_rows %}<p>{{issue.state}} · {{issue.kind}} · {{issue.subject}} · {{issue.detail}}</p>{% else %}<p>No registered discrepancies yet.</p>{% endfor %}</section><section><h2>Needs attention</h2>{% for issue in provider_issues %}<p>Shopify payout {{issue.id}}: {{issue.reason}}</p>{% endfor %}{% for e in exceptions %}<p>{{e.source}} / {{e.id}}: {{e.reason}}</p>{% endfor %}{% for i in unmatched %}<p>Unmatched payout: {{i}}</p>{% endfor %}{% for i in bank %}<p>Unmatched bank deposit: {{i}}</p>{% endfor %}</section>"""
if __name__=="__main__": app.run(host="127.0.0.1",port=8080)
