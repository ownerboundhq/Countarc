"""Offline synthetic merchant demo using the actual customer accountant and portal.

No provider requests, no AI API calls, no existing customer database, no credentials.
Run only on loopback, with a disposable directory. The explicit repair button
simulates new bank evidence; the accounting worker independently discovers it.
"""
import os,json,time,tempfile,secrets,threading
from datetime import date
from unittest.mock import patch
from cryptography.fernet import Fernet
from flask import request,session,abort,redirect
from werkzeug.serving import make_server
import customer_connections as cc
import customer_accountant as ca
import customer_shopify as cs
import customer_portal as cp
import bank_ledger as bl
from accounting_providers import init as init_accounts

DEMO_DAY=date(2026,1,15)
def environment(path,port=8081):
    # Isolate from existing credentials and production financial authorizations.
    return {"COUNTARC_CUSTOMER_DATA":path,"COUNTARC_PUBLIC_URL":f"http://localhost:{port}",
        "COUNTARC_SESSION_KEY":secrets.token_hex(32),"COUNTARC_TOKEN_KEY":Fernet.generate_key().decode(),
        "QBO_ENVIRONMENT":"sandbox","PLAID_ENV":"sandbox","COUNTARC_QBO_SANDBOX_WRITE":"no",
        "COUNTARC_ENABLE_PAID_BANK_API":"no","COUNTARC_AI_CONSENT":"no",
        **{k:"" for k in ("GOOGLE_CLIENT_ID","GOOGLE_CLIENT_SECRET","QBO_CLIENT_ID","QBO_CLIENT_SECRET",
            "XERO_CLIENT_ID","XERO_CLIENT_SECRET","WAVE_CLIENT_ID","WAVE_CLIENT_SECRET",
            "SHOPIFY_CLIENT_ID","SHOPIFY_CLIENT_SECRET","PLAID_CLIENT_ID","PLAID_SECRET","GEMINI_API_KEY")}}
def put_bank(c,id,day,amount,name,ref=None):
    x=dict(id=id,account_id="demo-bank",date=day,currency="CAD",amount=amount,pending=False,name=name,reference=ref)
    c.execute("INSERT OR REPLACE INTO bank_transactions VALUES(?,?,1)",(id,json.dumps(x)))
def seed():
    owner=cc.register_identity(dict(sub="countarc-offline-demo",email="demo@example.invalid",email_verified=True))
    with cc.lock(owner),cc.tenant(owner) as c:
        cc.save_connection(c,"quickbooks","123",{"access_token":"offline-demo","refresh_token":"offline-demo"},time.time()+3600)
        cc.save_connection(c,"shopify","demo.myshopify.com",{"access_token":"offline-demo","refresh_token":"offline-demo"},time.time()+3600)
        cc.save_connection(c,"plaid","offline-demo",{"access_token":"offline-demo"},0)
        init_accounts(c);cs.init(c)
        with c:
            c.execute("UPDATE connections SET state='ready',next_at=?,detail='Synthetic fixture; no live API connection'",(time.time()+86400,))
            c.execute("INSERT OR REPLACE INTO source_sync SELECT provider,?,'Synthetic fixture' FROM connections",(time.time(),))
            c.execute("INSERT INTO customer_settings VALUES(1,'2025-01-01')")
            for id,name,typ in [("101","Operating account","Bank"),("202","Bank charges","Expense")]:
                a=dict(id=id,name=name,account_type=typ,currency="CAD",active=True)
                c.execute("INSERT INTO accounting_evidence VALUES('account',?,?,1,'demo')",(id,json.dumps(a)))
            c.execute("INSERT INTO bank_accounts VALUES('demo-bank',?)",(json.dumps(dict(id="demo-bank",name="Demo operating account",mask="0000",type="depository",currency="CAD")),))
            for month in range(1,13):
                pid=f"payout-{month}";day=f"2025-{month:02d}-05";ref=f"trace-{month}"
                p=dict(id=pid,issuedAt=day+"T12:00:00Z",net=dict(amount="950.00",currencyCode="CAD"),status="PAID",transactionType="DEPOSIT",externalTraceId=ref)
                c.execute("INSERT INTO shopify_evidence VALUES('payout',?,?,1)",(pid,json.dumps(p)))
                for typ,a,f,n in [("CHARGE","1100.00","50.00","1050.00"),("REFUND","-100.00","0.00","-100.00")]:
                    x=dict(id=pid+"-"+typ,type=typ,test=False,associatedPayout={"id":pid},**{k:dict(amount=v,currencyCode="CAD") for k,v in zip(("amount","fee","net"),(a,f,n))})
                    c.execute("INSERT INTO shopify_evidence VALUES('balance',?,?,1)",(x["id"],json.dumps(x)))
                if month!=12: put_bank(c,"deposit-"+str(month),f"2025-{month:02d}-06","-950.00","Processor deposit",ref)
                put_bank(c,"fee-"+str(month),f"2025-{month:02d}-07","25.00","Monthly bank charge")
            for id,due,balance in [("INV-1","2025-12-01","250.00"),("INV-2","2026-02-01","500.00")]:
                x=dict(id=id,balance=balance,currency="CAD",due_date=due,provider_status=None)
                c.execute("INSERT INTO accounting_evidence VALUES('invoice',?,?,1,'demo')",(id,json.dumps(x)))
        ca.configure(c,True)
        ca.map_account(c,"demo-bank","101");cs.select_bank(c,"demo-bank")
        # Fixture includes an explicit synthetic owner approval, not inferred tax treatment.
        bl.approve(c,"fee-1","202",True,True)
        ca.run(c,as_of=DEMO_DAY)
    return owner
def advance(owner):
    with cc.lock(owner),cc.tenant(owner) as c:
        # Keep fixture source availability current without performing a provider sync.
        with c:
            c.execute("UPDATE connections SET next_at=? WHERE state='ready'",(time.time()+86400,))
            c.execute("UPDATE source_sync SET last_success=?",(time.time(),))
        ca.run(c,as_of=DEMO_DAY)
def app_for(owner,port=8081):
    app=cp.create_app()
    app.view_functions['workspace.landing']=app.view_functions['home']
    # Prevent all real provider authorization and external actions in the demo.
    allowed={"/","/bank-journal.csv","/demo/repair"}
    @app.before_request
    def demo_only():
        if request.host not in (f"localhost:{port}",f"127.0.0.1:{port}","localhost","127.0.0.1"): abort(403)
        if request.path not in allowed: abort(404)
        session["owner"]=owner
    @app.post("/demo/repair")
    def repair():
        with cc.lock(owner),cc.tenant(owner) as c:
            with c: put_bank(c,"deposit-12","2025-12-06","-950.00","Processor deposit","trace-12")
        advance(owner)
        return redirect("/")
    @app.after_request
    def banner(response):
        if response.mimetype=="text/html" and request.path=="/" and response.status_code==200:
            with cc.lock(owner),cc.tenant(owner) as c:
                repaired=bool(c.execute("SELECT 1 FROM bank_transactions WHERE id='deposit-12' AND present=1").fetchone())
            token=session["csrf"]
            text='<section style="border:2px solid #173747"><h2>Offline product demonstration</h2><p>All records are fictional. As of January 15, 2026. No live provider or AI calls. A deterministic worker runs the real accounting calculations.</p><p>One December payout is initially missing its bank deposit. Simulate the arrival of the missing bank evidence and watch the accountant resolve the issue.</p>'
            if repaired: text+='<p><strong>Missing deposit evidence has arrived.</strong></p>'
            else: text+=f'<form method="post" action="/demo/repair"><input type="hidden" name="csrf" value="{token}"><button>Simulate missing deposit arrival</button></form>'
            text+='</section>'
            body=response.get_data(as_text=True).replace("<main>","<main>"+text,1)
            response.set_data(body)
        return response
    return app
def run(port=8081):
    with tempfile.TemporaryDirectory(prefix="countarc-demo-") as path,patch.dict(os.environ,environment(path,port)):
        owner=seed()
        app=app_for(owner,port)
        stop=threading.Event()
        def loop():
            while not stop.wait(5): advance(owner)
        thread=threading.Thread(target=loop,daemon=True);thread.start()
        # Never expose demo on a public interface outside a container.
        host=os.getenv("COUNTARC_DEMO_BIND","127.0.0.1")
        if host not in ("127.0.0.1","0.0.0.0"): raise ValueError("Invalid bind host")
        server=make_server(host,port,app,threaded=True)
        print(f"Countarc offline demo: http://localhost:{port}",flush=True)
        try: server.serve_forever()
        finally: stop.set();thread.join(timeout=10);server.server_close()
if __name__=="__main__": run()


