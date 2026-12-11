"""Private persistent file accountant. No provider credentials or external calls."""
import os,secrets,hmac,threading,time,hashlib,sqlite3
from contextlib import closing
from pathlib import Path
from flask import Flask,request,session,redirect,abort,render_template_string,jsonify
from werkzeug.serving import make_server
import customer_connections as cc
import customer_accountant as ca
import file_imports as fi
OWNER=hashlib.sha256(b"countarc-local-file-owner").hexdigest()
def create_app(password,port=8082):
    if len(password)<20: raise ValueError("Local access key must be at least 20 characters")
    app=Flask(__name__);app.secret_key=secrets.token_hex(32)
    app.config.update(SESSION_COOKIE_HTTPONLY=True,SESSION_COOKIE_SAMESITE="Strict",MAX_CONTENT_LENGTH=8_300_000)
    @app.before_request
    def protect():
        if request.host not in (f"localhost:{port}",f"127.0.0.1:{port}"): abort(403)
        if "csrf" not in session: session["csrf"]=secrets.token_urlsafe(32)
        if request.method=="POST" and not hmac.compare_digest(session["csrf"],request.form.get("csrf","")): abort(403)
        if request.path not in ("/","/login") and not session.get("authenticated"): abort(401)
    @app.after_request
    def headers(response):
        response.headers.update({"Cache-Control":"no-store","Referrer-Policy":"no-referrer","X-Content-Type-Options":"nosniff","X-Frame-Options":"DENY","Content-Security-Policy":"default-src 'none'; style-src 'unsafe-inline'; form-action 'self'; frame-ancestors 'none'; base-uri 'none'"})
        return response
    @app.post("/login")
    def login():
        if not hmac.compare_digest(request.form.get("password","").encode(),password.encode()):
            time.sleep(1);abort(403,"Incorrect local access key")
        session.clear();session["authenticated"]=True;session["csrf"]=secrets.token_urlsafe(32)
        return redirect("/")
    @app.get("/")
    def home():
        if not session.get("authenticated"): return render_template_string(PAGE,authenticated=False,csrf=session["csrf"])
        with cc.lock(OWNER),closing(cc.tenant(OWNER)) as c:
            data=fi.active(c);reports=fi.reports(c)
            maps=dict(c.execute("SELECT source,account FROM file_bank_map")) if fi.exists(c,"file_bank_map") else {}
            return render_template_string(PAGE,authenticated=True,csrf=session["csrf"],data=data,reports=reports,maps=maps,accounts=data.get("wave",{}).get("accounts",{}),banks=[s for s in data if s.startswith("bank:")],active=bool(ca.permission(c) and ca.permission(c)[0]))
    @app.post("/activate")
    def activate():
        with cc.lock(OWNER),closing(cc.tenant(OWNER)) as c: ca.configure(c,request.form.get("active")=="yes",False)
        return redirect("/")
    @app.post("/import")
    def upload():
        try:
            with cc.lock(OWNER),closing(cc.tenant(OWNER)) as c:
                fi.upload(c,request.form["source"],request.files["file"].read(fi.LIMIT+1),request.form.get("confirmed")=="yes",request.form.get("signed")=="yes")
                ca.run(c)
        except (ValueError,KeyError,ArithmeticError,UnicodeError) as e: return render_template_string(ERROR,error=str(e)[:240]),400
        return redirect("/")
    @app.post("/map")
    def map_bank():
        try:
            with cc.lock(OWNER),closing(cc.tenant(OWNER)) as c:
                fi.mapping(c,request.form["source"],request.form["account"]);ca.run(c)
        except (ValueError,KeyError,sqlite3.IntegrityError): abort(400,"Invalid or duplicate account mapping")
        return redirect("/")
    @app.get("/workpapers.json")
    def export():
        with cc.lock(OWNER),closing(cc.tenant(OWNER)) as c: return jsonify(fi.reports(c))
    @app.post("/logout")
    def logout(): session.clear();return redirect("/")
    return app
ERROR="""<!doctype html><meta charset=utf-8><h1>Import needs attention</h1><p>{{error}}</p><a href="/">Return to accountant</a>"""
PAGE="""<!doctype html><html lang=en><meta charset=utf-8><meta name=viewport content="width=device-width,initial-scale=1"><title>Countarc · Your accountant</title><style>
body{margin:0;background:#f5f6f7;color:#142d38;font:16px system-ui}main{max-width:900px;margin:32px auto;padding:16px}section{background:white;border:1px solid #dce4e8;border-radius:16px;padding:24px;margin:16px 0}h1{font-size:34px;letter-spacing:-2px}h2{font-size:20px}button{background:#153b48;color:white;border:0;border-radius:8px;padding:12px 18px;font:inherit;cursor:pointer}input,select{padding:8px;font:inherit;max-width:100%}small{color:#556771}p{line-height:1.5}details{margin:12px 0}summary{cursor:pointer}a{color:#176477}.metric{display:flex;gap:24px;flex-wrap:wrap}.metric strong{display:block;font-size:24px}</style><main><h1>countarc.</h1><p>Private file accountant · local source review</p>
{% if not authenticated %}<section><h2>Open your private workspace</h2><p>Use the access key printed in the local terminal or Docker logs.</p><form method=post action="/login"><input type=hidden name=csrf value="{{csrf}}"><input type=password name=password required autocomplete=current-password><button>Open accountant</button></form></section>
{% else %}<section><h2>{{"Your accountant is working" if active else "Activate your accountant"}}</h2><p>Records stay on this computer. No cloud AI, provider calls, or external writes.</p><form method=post action="/activate"><input type=hidden name=csrf value="{{csrf}}"><button name=active value="{{'no' if active else 'yes'}}">{{"Pause" if active else "Start accountant"}}</button></form></section>
{% if active %}<section><h2>Give Countarc your financial records</h2><form method=post action="/import" enctype="multipart/form-data"><input type=hidden name=csrf value="{{csrf}}"><label>Source <select name=source><option value="purchases">Inventory invoices CSV</option><option value="counts">Inventory values CSV</option><option value=wave>Wave accounting CSV</option><option value=shopify>Shopify orders CSV</option><option value=bank>Bank OFX / QFX (CAD)</option></select></label><p><input type=file name=file accept=".csv,.ofx,.qfx" required></p><label><input type=checkbox name=confirmed value=yes required> Same company; CAD accounting; full Wave or Shopify snapshot for intended history. Bank files are incremental.</label><p><label><input type=checkbox name=signed value=yes> If Wave has one Amount column, I confirm positive amounts are debits and negative amounts are credits.</label></p><button>Import and review</button></form><details><summary>Supported layouts</summary><p>Each inventory file replaces its own full history. Use CAD and YYYY-MM-DD dates.</p>
<p>Invoice headers <code>date,supplier,invoice,cost,total,paid,currency</code>. Enter inventory cost excluding recoverable taxes, gross invoice total and optional bank posting date for one full payment. Use positive inventory purchases only. Leave paid blank for split or combined payments.</p>
<p>Inventory headers <code>date,cost,currency</code>. Enter opening inventory at cost on the first of each month, including the month after the review period.</p><p>Wave: Business settings → Data Export → Accounting, then extract the accounting CSV. Supported flat headers include Transaction ID, Transaction Date, Account ID, Account Name, Account Group, Debit and Credit (or confirmed signed Amount). Other layouts are rejected; do not change signs blindly.</p><p>Shopify: Orders → Export → CSV. Subsequent uploads replace the snapshot. Bank: download CAD checking account OFX/QFX.</p></details><p>{{data|length}} sources imported.</p></section>
{% if banks and accounts %}<section><h2>Confirm bank account mapping</h2>{% for s in banks %}<form action="/map" method=post><input type=hidden name=csrf value="{{csrf}}"><input type=hidden name=source value="{{s}}"><label>Statement {{s[-8:]}} <select name=account>{% for id,a in accounts.items() if a.type=="asset" %}<option value="{{id}}" {% if maps.get(s)==id %}selected{% endif %}>{{a.name}}</option>{% endfor %}</select></label><button>Confirm</button></form>{% endfor %}</section>{% endif %}
<section><h2>Accounting workpapers</h2>{% if not reports %}<p>Import your first source to begin.</p>{% endif %}{% for r in reports|reverse %}<details {% if loop.first %}open{% endif %}><summary><strong>{{r.month}}</strong> · {{r.status|replace("_"," ")}}</summary>{% if r.status!="awaiting_accountant" %}{% if r.partial %}<small>Current month is partial.</small>{% endif %}{% if r.wave_present %}<div class=metric><div>Ledger income<strong>CAD {{ "%.2f"|format(r.income/100) }}</strong></div><div>Ledger expense<strong>CAD {{ "%.2f"|format(r.expense/100) }}</strong></div><div>Ledger profit<strong>CAD {{ "%.2f"|format(r.profit/100) }}</strong></div></div><p>{{r.journal_count}} source journal entries. Cumulative assets {{ "%.2f"|format(r.cumulative_assets/100) }} · liabilities {{ "%.2f"|format(r.cumulative_liabilities/100) }} · equity {{ "%.2f"|format(r.cumulative_equity/100) }} (depends on history completeness).</p>{% endif %}{% for cur,t in r.shopify.items() %}<p>Shopify {{cur}} · {{t.orders}} orders · reported total {{ "%.2f"|format(t.reported_total/100) }} · tax {{ "%.2f"|format(t.reported_tax/100) }} · lifetime refunds {{ "%.2f"|format(t.reported_refunds/100) }} · {{t.review_orders}} require review. Order-date cohort, not recognized revenue or period tax.</p>{% endfor %}{% for b in r.bank_checks %}<p>{{b.account}} · {{b.unique_candidates}} unique date/amount candidates · {{b.bank_unmatched}} bank / {{b.book_unmatched}} ledger unmatched · CAD {{ "%.2f"|format(b.difference/100) }} movement difference.</p>{% endfor %}{% if r.inventory %}
{% set inv=r.inventory %}
<h3>Inventory and supplier payments</h3>
<p>{{inv.invoices|length}} purchases · CAD {{'%.2f'|format(inv.purchase_cost/100)}}</p>
{% if inv.provisional_cogs is not none %}
<p>Estimated cost of goods sold in CAD<br>{{'%.2f'|format(inv.counts.opening/100)}} opening + {{'%.2f'|format(inv.purchase_cost/100)}} purchases − {{'%.2f'|format(inv.counts.closing/100)}} closing = <strong>{{'%.2f'|format(inv.provisional_cogs/100)}}</strong></p>
<small>Assumes complete purchases and consistent counts. Returns, shrinkage and other adjustments can change this estimate. Ledger profit is unchanged.</small>
{% endif %}
{% for x in inv.invoices if not x.paid %}<p>{{x.supplier}} · {{x.invoice}} · No single payment date supplied</p>{% endfor %}
{% for x in inv.payments %}<p>{{x.paid}} · {{x.supplier}} · {{x.invoice}} · CAD {{'%.2f'|format(x.total/100)}} · {{x.status|replace('_',' ')}}
{% for line in x.other_lines %}<br>{{line.account}} {{'%.2f'|format(line.cents/100)}}{% endfor %}</p>{% endfor %}
<small>Payment candidates share a date and amount. Verify the payee and account before relying on a match. Nothing was posted.</small>
{% endif %}{% for i in r.issues[:10] %}<p>Needs attention: {{i.code|replace("_"," ")}}</p>{% endfor %}<small>Review only. Source completeness, references, independent opening/closing balances and final close are not verified.</small>{% endif %}</details>{% endfor %}<p><a href="/workpapers.json">Download current workpapers (JSON)</a></p></section>{% endif %}<form method=post action="/logout"><input type=hidden name=csrf value="{{csrf}}"><button>Lock workspace</button></form>{% endif %}</main></html>"""
def run():
    path=Path(os.getenv("COUNTARC_FILE_DATA",str(Path.home()/".countarc-files"))).resolve()
    path.mkdir(parents=True,mode=0o700,exist_ok=True)
    os.environ["COUNTARC_CUSTOMER_DATA"]=str(path)
    cc.root()
    password=os.getenv("COUNTARC_LOCAL_PASSWORD") or secrets.token_urlsafe(24)
    app=create_app(password)
    stop=threading.Event()
    def worker():
        while not stop.is_set():
            try:
                with cc.lock(OWNER),closing(cc.tenant(OWNER)) as c: ca.run(c)
            except Exception as e: print("Local worker:",type(e).__name__,flush=True)
            stop.wait(10)
    thread=threading.Thread(target=worker,daemon=True);thread.start()
    host=os.getenv("COUNTARC_FILE_BIND","127.0.0.1")
    if host not in ("127.0.0.1","0.0.0.0"): raise ValueError("Invalid bind host")
    print("Countarc private file accountant: http://localhost:8082\nAccess key: "+password,flush=True)
    server=make_server(host,8082,app,threaded=True)
    try: server.serve_forever()
    finally: stop.set();server.server_close();thread.join(timeout=15)
if __name__=="__main__": run()
