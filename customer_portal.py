"""Customer connectivity portal; separate from legacy single-user accounting UI."""
import os,secrets,hmac,time
from datetime import date,timedelta
from flask import Flask,session,request,redirect,abort,render_template_string,jsonify
import customer_connections as cc

def create_app():
    app=Flask(__name__)
    secret=os.environ["COUNTARC_SESSION_KEY"]
    if len(secret)<32: raise RuntimeError("Use a randomly generated session key of at least 32 characters")
    app.secret_key=secret
    app.config.update(SESSION_COOKIE_HTTPONLY=True,SESSION_COOKIE_SAMESITE="Lax",SESSION_COOKIE_SECURE=os.environ["COUNTARC_PUBLIC_URL"].startswith("https://"),PERMANENT_SESSION_LIFETIME=timedelta(hours=8),MAX_CONTENT_LENGTH=16384)
    cc.callback("google");cc.vault();cc.root()
    def owner():
        value=session.get("owner")
        if not value: abort(401)
        return value
    @app.before_request
    def protect():
        if "browser" not in session: session["browser"]=secrets.token_urlsafe(32)
        if "csrf" not in session: session["csrf"]=secrets.token_urlsafe(32)
        if request.path=="/close/import": request.max_content_length=2100000
        if request.path in ('/app/import','/app/documents','/app/finance'): request.max_content_length=8_300_000
        if request.method=="POST" and request.path!='/internal/cycle' and not hmac.compare_digest(session["csrf"],request.form.get("csrf","")): abort(403)
    @app.after_request
    def headers(r):
        r.headers["Cache-Control"]="no-store"
        r.headers["Referrer-Policy"]=app.config.get("REFERRER_POLICY","no-referrer")
        r.headers["X-Content-Type-Options"]="nosniff"
        r.headers["X-Frame-Options"]="DENY"
        return r
    @app.get("/advanced")
    def home():
        user=session.get("owner");rows=[];choices=[];start="";accountant=None;banks=[];ledger=[];mappings={};journal=None;expense_txs=[];expense_accounts=[];shopify=None;shop_banks=[];shop_bank=None;coord=None;posting=[];post_history=[];closes=[]
        if user:
            with cc.tenant(user) as c:
                rows=[dict(r) for r in c.execute("SELECT provider,state,detail FROM connections ORDER BY provider")]
                pending=c.execute("SELECT choices,expires FROM pending_companies WHERE provider='xero'").fetchone()
                if pending and pending[1]>time.time():
                    import json
                    choices=json.loads(pending[0])
                r=c.execute("SELECT start_date FROM customer_settings WHERE singleton=1").fetchone()
                start=r[0] if r else ""
                from customer_accountant import overview,mapping_options
                accountant=overview(c)
                from coordinator import status
                coord=status(c)
                banks,ledger=mapping_options(c)
                mappings=dict(c.execute("SELECT bank_id,ledger_id FROM account_mappings"))
                import bank_ledger
                journal=bank_ledger.summary(c)
                expense_txs,expense_accounts=bank_ledger.options(c)
                import customer_shopify as cs
                shopify=cs.overview(c)
                shop_banks,shop_bank=cs.options(c)
                import writeback
                posting=writeback.candidates(c)
                post_history=writeback.status(c)
                import month_close
                closes=month_close.reports(c)
        import customer_shopify as cs
        return render_template_string(PAGE,closes=closes,posting=posting,post_history=post_history,coord=coord,shopify=shopify,shopify_configured=cs.configured(),shop_banks=shop_banks,shop_bank=shop_bank,user=user,accountant=accountant,journal=journal,expense_txs=expense_txs,expense_accounts=expense_accounts,banks=banks,ledger=ledger,mappings=mappings,rows=rows,choices=choices,csrf=session["csrf"],providers={p:cc.configured(p) for p in cc.OAUTH},bank=bool(os.getenv("PLAID_CLIENT_ID") and os.getenv("PLAID_SECRET")),start=start,today=date.today().isoformat())
    @app.post("/oauth/<provider>/start")
    def start(provider):
        if provider not in cc.OAUTH or not cc.configured(provider): abort(503,"Provider setup required")
        return redirect(cc.begin(provider,session["browser"],None if provider=="google" else owner()))
    @app.get("/oauth/<provider>/callback")
    def callback(provider):
        if provider not in cc.OAUTH: abort(404)
        try:
            user=None if provider=="google" else owner()
            state=cc.consume(provider,request.args.get("state"),session["browser"],user)
            if request.args.get("error") or not request.args.get("code"): abort(400,"Authorization declined or incomplete")
            params=dict(grant_type="authorization_code",code=request.args["code"])
            if provider=="google": params["code_verifier"]=state["verifier"]
            data=cc.exchange(provider,**params)
            if provider=="google":
                user=cc.register_identity(cc.google_claims(data["id_token"],state["nonce"]))
                session.clear();session["owner"]=user;session["browser"]=secrets.token_urlsafe(32);session["csrf"]=secrets.token_urlsafe(32);session.permanent=True
            else: cc.authorize_accounting(user,provider,data,request.args.get("realmId"))
            return redirect("/")
        except (ValueError,KeyError,RuntimeError): abort(400,"Authorization could not be completed. Restart the connection.")
        except Exception as e:
            from werkzeug.exceptions import HTTPException
            if isinstance(e,HTTPException): raise
            abort(502,"Provider unavailable or authorization failed")
    @app.post("/shopify/start")
    def shopify_start():
        import customer_shopify as cs
        user=owner()
        try: return redirect(cs.start(user,session["browser"],request.form.get("shop")))
        except ValueError: abort(400,"Enter a valid store address or configure the Shopify app")
    @app.get("/oauth/shopify/callback")
    def shopify_callback():
        import customer_shopify as cs
        user=owner()
        if any(len(v)!=1 for k,v in request.args.lists()): abort(400)
        try: cs.finish(user,session["browser"],request.args.to_dict())
        except (ValueError,KeyError): abort(400,"Shopify authorization invalid or expired")
        except Exception: abort(502,"Shopify authorization failed")
        return redirect("/")
    @app.post("/shopify/bank")
    def shopify_bank():
        import customer_shopify as cs
        user=owner()
        try:
            with cc.lock(user),cc.tenant(user) as c: cs.select_bank(c,request.form["bank_id"])
        except (ValueError,KeyError): abort(400,"Choose a connected deposit account")
        return redirect("/")
    @app.post("/choose-xero")
    def choose():
        try: cc.choose_xero(owner(),request.form["company"])
        except ValueError: abort(400,"Choose an authorized organization")
        return redirect("/")
    @app.post("/history")
    def history():
        user=owner()
        try:
            start=date.fromisoformat(request.form["start"])
            if start>date.today(): raise ValueError()
        except (KeyError,ValueError): abort(400,"Choose a valid history start date")
        with cc.lock(user),cc.tenant(user) as c:
            c.execute("INSERT OR REPLACE INTO customer_settings VALUES(1,?)",(start.isoformat(),))
            c.execute("UPDATE connections SET next_at=0 WHERE state IN ('ready','queued','retry')")
        return redirect("/")
    @app.post("/bank/link")
    def bank_link():
        user=owner()
        try: return jsonify(link_token=cc.link_token(user,session["browser"]))
        except Exception: abort(502,"Bank provider unavailable or already connected")
    @app.post("/bank/exchange")
    def bank_exchange():
        user=owner()
        try: cc.link_exchange(user,request.form.get("public_token"),session["browser"])
        except Exception: abort(502,"Bank authorization failed")
        return jsonify(status="queued")
    @app.post("/pause/<provider>")
    def pause(provider):
        if provider not in ("quickbooks","xero","wave","plaid","shopify"): abort(404)
        cc.pause(owner(),provider);return redirect("/")
    @app.post("/account-map")
    def account_map():
        import sqlite3
        from customer_accountant import map_account
        user=owner()
        try:
            with cc.lock(user),cc.tenant(user) as c: map_account(c,request.form["bank_id"],request.form["ledger_id"])
        except (ValueError,KeyError,sqlite3.IntegrityError): abort(400,"Choose distinct accounts in the same currency")
        return redirect("/")
    @app.post("/expense-policy")
    def expense_policy():
        import bank_ledger
        user=owner()
        try:
            with cc.lock(user),cc.tenant(user) as c:
                bank_ledger.approve(c,request.form["transaction"],request.form["expense"],request.form.get("recurring")=="yes",request.form.get("confirmed")=="yes")
        except (ValueError,KeyError): abort(400,"Expense policy was not approved: check account, amount and confirmation.")
        return redirect("/")
    @app.post("/expense-policy/revoke")
    def expense_revoke():
        import bank_ledger
        with cc.lock(owner()),cc.tenant(owner()) as c: bank_ledger.revoke(c,request.form.get("policy",""))
        return redirect("/")
    @app.get("/bank-journal.csv")
    def journal_csv():
        import csv,io,bank_ledger
        from flask import Response
        with cc.lock(owner()),cc.tenant(owner()) as c:
            out=io.StringIO()
            writer=csv.writer(out);writer.writerow(["objective","revision","date","currency","account","cents","classification"])
            for row in bank_ledger.export_rows(c):
                writer.writerow(["'"+v if isinstance(v,str) and v.startswith(("=","+","-","@","\t","\r")) else v for v in row])
        return Response(out.getvalue(),mimetype="text/csv",headers={"Content-Disposition":"attachment; filename=countarc-shadow-bank-journal.csv"})
    @app.post("/close/import")
    def close_import():
        import month_close
        user=owner()
        try:
            with cc.lock(user),cc.tenant(user) as c:
                month_close.upload(c,request.form["month"],"CAD",request.files["accounts"].read(1000001),request.files["ledger"].read(1000001),request.form.get("confirmed")=="yes")
        except (ValueError,KeyError,ArithmeticError): abort(400,"Invalid close evidence. Check CSV headers, period, accounts and amounts.")
        return redirect("/")
    @app.get("/close/<month>.json")
    def close_download(month):
        import month_close
        with cc.tenant(owner()) as c:
            report=next((r for r in month_close.reports(c) if r["month"]==month and r["status"]!="awaiting_accountant"),None)
        if not report: abort(404)
        return jsonify(report)
    @app.post("/posting/approve")
    def posting_approve():
        import writeback
        user=owner()
        try:
            with cc.lock(user),cc.tenant(user) as c:
                writeback.approve(c,request.form["id"],request.form["revision"],request.form.get("confirmed")=="yes")
                from workspace import init,queue
                init(c);queue(c)
        except (ValueError,KeyError): abort(400,"Approval failed or source changed")
        return redirect("/")
    @app.post("/posting/reject")
    def posting_reject():
        import writeback
        user=owner()
        try:
            with cc.lock(user),cc.tenant(user) as c:
                writeback.reject(c,request.form['id'],request.form['revision'])
        except (ValueError,KeyError): abort(400,'Decision failed or source changed')
        return redirect('/app/approvals')
    @app.post("/posting/cancel")
    def posting_cancel():
        import writeback
        user=owner()
        with cc.lock(user),cc.tenant(user) as c: writeback.cancel(c,request.form.get("id",""))
        return redirect("/")
    @app.post("/accountant")
    def accountant_permission():
        user=owner()
        from customer_accountant import configure
        with cc.lock(user),cc.tenant(user) as c:
            configure(c,request.form.get("active")=="yes",request.form.get("ai")=="yes")
        return redirect("/")
    @app.post("/logout")
    def logout():
        session.clear();return redirect("/")
    from workspace import web
    app.register_blueprint(web)
    from finance_portal import finance
    app.register_blueprint(finance)
    @app.errorhandler(401)
    def sign_in(error):
        if request.path.startswith('/internal/'): return jsonify(error='Unauthorized'),401
        return redirect('/login')
    return app

PAGE="""<!doctype html><html lang=en><meta charset=utf-8><meta name=viewport content="width=device-width,initial-scale=1"><title>Countarc · Connect</title><style>body{background:#f4f7f8;color:#173747;font:16px system-ui;margin:0}main{max-width:680px;margin:40px auto;padding:20px}section{background:white;padding:24px;border-radius:16px;margin:16px 0;border:1px solid #dce4e8}button{background:#173747;color:white;border:0;padding:12px 18px;border-radius:8px;font:inherit;margin:6px 0;cursor:pointer}button:disabled{opacity:.5;cursor:default}input,select{padding:10px;font:inherit}small{color:#455d6a}h1{letter-spacing:-1px}p{line-height:1.5}</style><main><h1>countarc.</h1><p>Connect your financial systems · private connectivity pilot</p>{% if not user %}<section><h2>Meet your accountant</h2><p>Create your account or sign in securely with Google.</p><form method=post action="/oauth/google/start"><input type=hidden name=csrf value="{{csrf}}"><button {% if not providers.google %}disabled{% endif %}>Continue with Google</button></form>{% if not providers.google %}<small>Google sign-in requires administrator configuration.</small>{% endif %}</section>{% else %}<section><h2>1. Connect accounting software</h2><p>Sign in directly with your provider. Countarc never asks for your accounting password.</p>{% for p,n in [('quickbooks','QuickBooks Online'),('xero','Xero'),('wave','Wave')] %}<form method=post action="/oauth/{{p}}/start"><input type=hidden name=csrf value="{{csrf}}"><button {% if not providers[p] %}disabled{% endif %}>Connect {{n}}</button>{% if not providers[p] %} <small>Setup required</small>{% endif %}</form>{% endfor %}{% if choices %}<form method=post action="/choose-xero"><input type=hidden name=csrf value="{{csrf}}"><label>Select your Xero organization <select name=company>{% for c in choices %}<option value="{{c.id}}">{{c.name}}</option>{% endfor %}</select></label><button>Confirm organization</button></form>{% endif %}<small>Wave and Xero request read scopes. QuickBooks accounting permission is broader; Countarc uses read endpoints only.</small></section><section><h2>2. Connect your bank</h2><p>Authorize transaction retrieval through Plaid Link. No bank passwords enter Countarc.</p><button id=bank {% if not bank %}disabled{% endif %}>Connect bank</button><p id=bank-status role=status></p>{% if not bank %}<small>Bank provider setup required.</small>{% endif %}</section><section><h2>Connect Shopify Payments</h2><form method=post action="/shopify/start"><input type=hidden name=csrf value="{{csrf}}"><label>Store address <input name=shop placeholder="your-store.myshopify.com" required></label><button {% if not shopify_configured %}disabled{% endif %}>Connect Shopify</button></form>{% if not shopify_configured %}<small>Shopify app configuration required.</small>{% endif %}{% if shop_banks %}<form method=post action="/shopify/bank"><input type=hidden name=csrf value="{{csrf}}"><label>Payout destination <select name=bank_id required>{% for b in shop_banks %}<option value="{{b.id}}" {% if b.id==shop_bank %}selected{% endif %}>{{b.name or "Bank account"}} · {{b.mask or ""}} · {{b.currency}}</option>{% endfor %}</select></label><button>Confirm payout account</button></form>{% endif %}<small>Read-only settlement and processing fee evidence; no order revenue or sales tax inferred.</small></section><section><h2>3. Choose history</h2><form method=post action="/history"><input type=hidden name=csrf value="{{csrf}}"><label>Review records from <input type=date name=start max="{{today}}" value="{{start}}" required></label><button>Save date</button></form><small>Bank history depends on institution availability; accounting retrieval is limited to supported records.</small></section><section><h2>Your connection status</h2>{% for r in rows %}<p><strong>{{r.provider}}</strong> · {{r.state}}<br><small>{{r.detail or 'Awaiting background worker'}}</small></p><form method=post action="/pause/{{r.provider}}"><input type=hidden name=csrf value="{{csrf}}"><button>Pause retrieval</button></form>{% else %}<p>Connect your first system to begin.</p>{% endfor %}<p><a href="/">Refresh status</a></p><small>Read-only evidence. No ledger postings, tax filings, or transfers. Pausing stops future retrieval; revoke access in the provider to disconnect fully.</small></section><section><h2>Your accountant</h2>{% if banks and ledger %}<h3>Confirm bank accounts once</h3><p>Match the linked bank account to its QuickBooks bank account. Countarc then checks payment references automatically.</p>{% for b in banks %}<form method=post action="/account-map"><input type=hidden name=csrf value="{{csrf}}"><input type=hidden name=bank_id value="{{b.id}}"><label>{{b.name or "Bank account"}} · {{b.mask or "mask unavailable"}} · {{b.currency}} <select name=ledger_id required><option value="">Select accounting account</option>{% for a in ledger if a.currency==b.currency %}<option value="{{a.id}}" {% if mappings.get(b.id)==a.id %}selected{% endif %}>{{a.name}}</option>{% endfor %}</select></label><button>Confirm mapping</button></form>{% endfor %}{% endif %}{% if accountant and accountant.active %}<p>Authorized for ongoing local accounting work · {{ "AI tool selection" if accountant.ai else "Deterministic mode" }}</p><p><strong>{{accountant.counts.get("verified",0)}}</strong> verified local objectives · {{accountant.counts.get("needs_attention",0)}} need attention · {{accountant.counts.get("pending",0)+accountant.counts.get("retry",0)}} pending</p>{% if coord and accountant.ai %}<h3>Autonomous investigation</h3><p>Coordinator: {{coord.state}} · {{coord.counts.get("inspect_case",0)}} inspections · {{coord.counts.get("investigate_case",0)}} investigations · {{coord.counts.get("verify_work",0)}} verified actions · {{coord.counts.get("request_decision",0)}} decisions requested.</p>{% endif %}<h3>Month-end close workpapers</h3><p>Upload normalized accrual trial balances and ledger for a completed calendar month. The accountant independently checks ledger entries, balances, and supplied bank statement balances. These are review workpapers, not a finalized close.</p><form method=post action="/close/import" enctype="multipart/form-data"><input type=hidden name=csrf value="{{csrf}}"><label>Month <input type=month name=month required></label><p>Account balances CSV <input type=file name=accounts accept=".csv" required></p><p>Journal lines CSV <input type=file name=ledger accept=".csv" required></p><details><summary>Required CSV headers (CAD; debit-positive balances)</summary><p><code>account_id,name,type,opening,closing,bank_opening,bank_closing</code></p><p><code>entry_id,date,account_id,debit,credit</code></p><p>Types: asset, liability, equity, income, expense. Opening is previous month end; closing is current month end. Use signed decimal dollars, bank fields blank for nonbank accounts. Use unique source entry IDs; date YYYY-MM-DD; zero for unused debit/credit column.</p></details><p><label><input type=checkbox name=confirmed value=yes required> All reports belong to my company and selected month, are accrual basis in CAD, and include all accounts and lines.</label></p><button>Submit close evidence</button></form>{% for c in closes %}<p><strong>{{c.month}} · {{c.status|replace("_"," ")}}</strong></p>{% if c.status!="awaiting_accountant" %}<p>{{c.entries}} journal entries · {{c.bank_accounts_checked}} bank statement balances checked · {{c.issues|length}} exceptions</p><p>Period income CAD {{ "%.2f"|format(c.income/100) }} · expenses {{ "%.2f"|format(c.expense/100) }} · profit {{ "%.2f"|format(c.profit/100) }}</p>{% for i in c.issues[:10] %}<p>{{i.code|replace("_"," ")}} {% if i.account %}· {{i.account}}{% endif %}{% if i.difference is defined %} · CAD {{ "%.2f"|format(i.difference/100) }}{% endif %}</p>{% endfor %}<a href="/close/{{c.month}}.json">Download verified workpaper and account differences</a>{% endif %}{% endfor %}<h3>Receivables aging</h3>{% for currency,buckets in accountant.aging.items() %}<p>{{currency}}: {% for bucket,amount in buckets.items() %}{{bucket}} {{ "%.2f"|format(amount/100) }} · {% endfor %}</p>{% else %}<p>No verified receivable balances available.</p>{% endfor %}<p>{{accountant.followups}} overdue invoice follow-ups identified (not sent).</p><h3>Bank activity since selected start</h3>{% for currency,amount in accountant.cash.items() %}<p>{{currency}} {{ "%.2f"|format(amount/100) }} net recorded movement</p>{% endfor %}<p>{{accountant.pending}} pending bank records excluded · {{accountant.journals}} balanced source journals mirrored</p>{% if posting or post_history %}<h3>QuickBooks sandbox posting</h3><p>Only test-company journal entries. No payments or production records.</p>{% for p in posting %}<form method=post action="/posting/approve"><input type=hidden name=csrf value="{{csrf}}"><input type=hidden name=id value="{{p.id}}"><input type=hidden name=revision value="{{p.revision}}"><p>{{p.date}} · {{p.currency}} {{ "%.2f"|format(p.cents/100) }} · Debit {{p.expense}} / Credit {{p.bank}} · Test realm {{p.company}}</p><label><input type=checkbox name=confirmed value=yes required> I have checked the sandbox books and confirm this exact expense is not already recorded, including bank feeds, bills and purchases. Authorize this test posting.</label><button>Approve sandbox journal</button></form>{% endfor %}{% for p in post_history %}<p>{{p.state}} · {{p.detail}}{% if p.external_id %} · Journal {{p.external_id}}{% endif %}</p>{% if p.state=="approved" %}<form method=post action="/posting/cancel"><input type=hidden name=csrf value="{{csrf}}"><input type=hidden name=id value="{{p.id}}"><button>Cancel pending posting</button></form>{% endif %}{% endfor %}{% endif %}<h3>Verified bank bookkeeping</h3>{% if journal %}<p>{{journal.entries}} balanced local entries · {{journal.classified}} approved expenses · {{journal.suspense}} unclassified cash movements</p>{% for currency,amount in journal.expenses.items() %}<p>{{currency}} {{ "%.2f"|format(amount/100) }} classified expenses (no recoverable tax claimed)</p>{% endfor %}<p><a href="/bank-journal.csv">Download verified shadow journal</a></p>{% if journal.months %}<details><summary>Monthly verified cash movement</summary>{% for m in journal.months %}<p><strong>{{m.month}} · {{m.currency}}</strong><br>In {{ "%.2f"|format(m.inflow/100) }} · Out {{ "%.2f"|format(m.outflow/100) }} · Approved expenses {{ "%.2f"|format(m.expenses/100) }}<br><small>Unclassified deposits {{ "%.2f"|format(m.unclassified_in/100) }} · withdrawals {{ "%.2f"|format(m.unclassified_out/100) }} · {{m.entries}} verified entries</small></p>{% endfor %}</details>{% endif %}<small>Separate cash-movement journal. Never add it to existing books or source journal mirrors without review. Unclassified movements are suspense, not profit or revenue.</small>{% endif %}{% if expense_txs and expense_accounts %}<h3>Teach Countarc an expense policy</h3><form method=post action="/expense-policy"><input type=hidden name=csrf value="{{csrf}}"><label>Finalized withdrawal <select name=transaction required>{% for t in expense_txs %}<option value="{{t.id}}">{{t.date}} · {{t.name}} · {{t.currency}} {{t.amount}}</option>{% endfor %}</select></label><br><label>Expense account <select name=expense required>{% for a in expense_accounts %}<option value="{{a.id}}">{{a.name}} · {{a.currency}}</option>{% endfor %}</select></label><p><label><input type=checkbox name=recurring value=yes> Apply to future exact description, amount, bank account and currency matches.</label></p><p><label><input type=checkbox name=confirmed value=yes required> I confirm this is an ordinary business expense, not a transfer, debt payment, payroll, supplier bill payment or asset purchase, and no recoverable sales tax is to be claimed.</label></p><button>Approve expense policy</button></form>{% endif %}{% if journal %}{% for p in journal.policies if p.active %}<form method=post action="/expense-policy/revoke"><input type=hidden name=csrf value="{{csrf}}"><input type=hidden name=policy value="{{p.id}}"><small>{{p.description}} · {{p.currency}} {{ "%.2f"|format(p.cents/100) }} · {{ "Recurring exact match" if p.recurring else "One transaction" }}</small> <button>Revoke</button></form>{% endfor %}{% endif %}{% if shopify %}<h3>Shopify Payments settlement investigation</h3><p>{{shopify.payouts}} payout objectives discovered</p>{% for cur,t in shopify.totals.items() %}<p>{{t.count}} verified payouts · {{cur}} {{ "%.2f"|format(t.net/100) }} deposited · {{ "%.2f"|format(t.fees/100) }} processor fees</p>{% endfor %}{% for reason,count in shopify.issues.items() %}<p>{{count}} · {{reason|replace("_"," ")}}</p>{% endfor %}<small>Component totals and exact bank references verified. Not recognized sales or tax.</small>{% endif %}<h3>Payment evidence matching</h3><p>{{accountant.links}} unique bank-to-accounting payment links verified. {% for currency,amount in accountant.linked.items() %}{{currency}} {{ "%.2f"|format(amount/100) }} · {% endfor %}</p><small>Exact reference, mapped account, currency, amount and date window required. Not a full bank reconciliation.</small><form method=post action="/accountant"><input type=hidden name=csrf value="{{csrf}}"><button name=active value=no>Pause accountant</button></form>{% else %}<p>Authorize Countarc to work on your connected records without asking you to start individual tasks.</p><form method=post action="/accountant"><input type=hidden name=csrf value="{{csrf}}"><label><input type=checkbox name=ai value=yes> Allow AI tool selection (only bounded status flags, no raw financial records)</label><br><button name=active value=yes>Start my accountant</button></form>{% endif %}<small>Verified local source-derived work only. Not reconciled balances, full financial statements, or external accounting changes.</small></section><form method=post action="/logout"><input type=hidden name=csrf value="{{csrf}}"><button>Sign out</button></form>{% if bank %}<script src="https://cdn.plaid.com/link/v2/stable/link-initialize.js"></script><script>const csrf={{csrf|tojson}};async function post(path,data){const response=await fetch(path,{method:'POST',body:new URLSearchParams({...data,csrf})});if(!response.ok)throw Error('Connection unavailable');return response.json()}document.getElementById('bank').onclick=async()=>{const status=document.getElementById('bank-status');try{const t=await post('/bank/link',{});Plaid.create({token:t.link_token,onSuccess:async(public_token)=>{try{await post('/bank/exchange',{public_token});location.reload()}catch(e){status.textContent='Bank connection failed. Try again.'}},onExit:()=>{status.textContent='Bank authorization closed.'}}).open()}catch(e){status.textContent='Bank connection unavailable.'}}</script>{% endif %}{% endif %}</main></html>"""
if __name__=="__main__": create_app().run(host="127.0.0.1",port=8081)


