"""Isolated customer connectivity pilot. No legacy global ledger or external write tools.
Run customer_portal.py and customer_sync.py with the same private data directory.
"""
import os,sqlite3,json,time,secrets,hashlib,base64,urllib.request,urllib.parse
from pathlib import Path
from contextlib import contextmanager
from decimal import Decimal
from datetime import date
from cryptography.fernet import Fernet
if os.name != 'nt':
    import fcntl
from accounting_providers import QuickBooks,Xero,Wave,sync as sync_accounting

OAUTH={
 "google":("https://accounts.google.com/o/oauth2/v2/auth","https://oauth2.googleapis.com/token","openid email profile"),
 "quickbooks":("https://appcenter.intuit.com/connect/oauth2","https://oauth.platform.intuit.com/oauth2/v1/tokens/bearer","com.intuit.quickbooks.accounting"),
 "xero":("https://login.xero.com/identity/connect/authorize","https://identity.xero.com/connect/token","offline_access accounting.settings.read accounting.invoices.read accounting.payments.read accounting.banktransactions.read accounting.manualjournals.read"),
 "wave":("https://api.waveapps.com/oauth2/authorize/","https://api.waveapps.com/oauth2/token/","business:read account:read invoice:read"),
}
def root():
    p=Path(os.environ["COUNTARC_CUSTOMER_DATA"]).resolve()
    p.mkdir(mode=0o700,parents=True,exist_ok=True)
    if os.name != 'nt' and p.stat().st_mode & 0o077: raise RuntimeError("Customer data directory must be private (0700)")
    return p
def connect(path):
    if os.getenv('DATABASE_URL'):
        from cloud_database import Database
        return Database('countarc_registry' if path.name == 'registry.sqlite' else 'countarc_' + path.parent.name[:48])
    fd=os.open(path,os.O_CREAT|os.O_RDWR,0o600);os.close(fd)
    if os.name != 'nt' and path.stat().st_mode & 0o077: raise RuntimeError("Database must be private (0600)")
    c=sqlite3.connect(path,timeout=20);c.row_factory=sqlite3.Row
    return c
def registry():
    c=connect(root()/"registry.sqlite")
    c.executescript("""CREATE TABLE IF NOT EXISTS customers(id TEXT PRIMARY KEY,email TEXT NOT NULL,created REAL NOT NULL);
    CREATE TABLE IF NOT EXISTS oauth_states(state_hash TEXT PRIMARY KEY,browser TEXT NOT NULL,owner TEXT,provider TEXT NOT NULL,nonce TEXT,verifier TEXT,expires REAL NOT NULL);""")
    return c
def register_identity(claims):
    if claims.get("email_verified") is not True or not claims.get("sub") or not claims.get("email"): raise ValueError("Verified Google identity required")
    owner=hashlib.sha256(("google:"+claims["sub"]).encode()).hexdigest()
    with registry() as c: c.execute("INSERT INTO customers VALUES(?,?,?) ON CONFLICT(id) DO UPDATE SET email=excluded.email",(owner,claims["email"],time.time()))
    return owner
def tenant(owner):
    if len(owner)!=64 or any(ch not in "0123456789abcdef" for ch in owner): raise ValueError("Invalid tenant")
    p=root()/owner;p.mkdir(mode=0o700,exist_ok=True)
    c=connect(p/"connections.sqlite")
    c.executescript("""CREATE TABLE IF NOT EXISTS connections(provider TEXT PRIMARY KEY,company TEXT,secret BLOB NOT NULL,expires REAL NOT NULL,state TEXT NOT NULL,next_at REAL NOT NULL,detail TEXT,cursor TEXT);
    CREATE TABLE IF NOT EXISTS pending_companies(provider TEXT PRIMARY KEY,secret BLOB NOT NULL,expires REAL NOT NULL,choices TEXT NOT NULL);
    CREATE TABLE IF NOT EXISTS bank_transactions(id TEXT PRIMARY KEY,body TEXT NOT NULL,present INTEGER NOT NULL);
    CREATE TABLE IF NOT EXISTS bank_accounts(id TEXT PRIMARY KEY,body TEXT NOT NULL);
    CREATE TABLE IF NOT EXISTS account_mappings(bank_id TEXT PRIMARY KEY,ledger_id TEXT NOT NULL UNIQUE,updated REAL NOT NULL);
    CREATE TABLE IF NOT EXISTS history_records(provider TEXT,kind TEXT,id TEXT,body TEXT,PRIMARY KEY(provider,kind,id));
    CREATE TABLE IF NOT EXISTS customer_settings(singleton INTEGER PRIMARY KEY CHECK(singleton=1),start_date TEXT NOT NULL);
    CREATE TABLE IF NOT EXISTS connection_audit(id INTEGER PRIMARY KEY,provider TEXT,action TEXT,at REAL);
    CREATE TABLE IF NOT EXISTS bank_link_intents(singleton INTEGER PRIMARY KEY CHECK(singleton=1),browser TEXT NOT NULL,expires REAL NOT NULL);
    CREATE TABLE IF NOT EXISTS provider_environment(provider TEXT PRIMARY KEY,environment TEXT NOT NULL);
    CREATE TABLE IF NOT EXISTS source_sync(provider TEXT PRIMARY KEY,last_success REAL NOT NULL,coverage TEXT NOT NULL);""")
    return c
@contextmanager
def lock(owner):
    # One refresh/sync/connection mutation per tenant; no concurrent token rotation.
    if os.getenv('DATABASE_URL'):
        from cloud_database import lock as database_lock
        with database_lock(owner): yield
        return
    p=root()/owner;p.mkdir(mode=0o700,exist_ok=True)
    with open(p/"sync.lock","a") as f:
        if os.name == 'nt':
            import msvcrt
            f.seek(0);f.write('0');f.flush();f.seek(0)
            msvcrt.locking(f.fileno(),msvcrt.LK_LOCK,1)
        else: fcntl.flock(f,fcntl.LOCK_EX)
        try: yield
        finally:
            if os.name == 'nt':
                f.seek(0);msvcrt.locking(f.fileno(),msvcrt.LK_UNLCK,1)
            else: fcntl.flock(f,fcntl.LOCK_UN)
def vault(): return Fernet(os.environ["COUNTARC_TOKEN_KEY"].encode())
def seal(data): return vault().encrypt(json.dumps(data).encode())
def unseal(blob): return json.loads(vault().decrypt(blob))
def credentials(provider):
    prefix={"google":"GOOGLE","quickbooks":"QBO","xero":"XERO","wave":"WAVE"}[provider]
    return os.environ[prefix+"_CLIENT_ID"],os.environ[prefix+"_CLIENT_SECRET"]
def callback(provider):
    base=os.environ["COUNTARC_PUBLIC_URL"].rstrip("/")
    u=urllib.parse.urlsplit(base)
    if u.scheme!="https" and not (u.scheme=="http" and u.hostname in ("127.0.0.1","localhost")): raise ValueError("HTTPS required")
    if u.path or u.query or u.fragment or u.username: raise ValueError("Public URL must be an origin")
    return base+"/oauth/"+provider+"/callback"
def configured(provider):
    try:
        credentials(provider);callback(provider);vault()
        return True
    except (KeyError,ValueError): return False
def state_hash(state): return hashlib.sha256(state.encode()).hexdigest()
def begin(provider,browser,owner=None):
    if provider not in OAUTH or (provider!="google" and not owner): raise ValueError("Sign in first")
    client,_=credentials(provider)
    state=secrets.token_urlsafe(32);nonce=secrets.token_urlsafe(32);verifier=secrets.token_urlsafe(48)
    with registry() as c:
        c.execute("DELETE FROM oauth_states WHERE expires<?",(time.time(),))
        c.execute("INSERT INTO oauth_states VALUES(?,?,?,?,?,?,?)",(state_hash(state),browser,owner,provider,nonce,verifier,time.time()+600))
    auth,_,scope=OAUTH[provider]
    params=dict(client_id=client,response_type="code",redirect_uri=callback(provider),scope=scope,state=state)
    if provider=="google":
        params.update(nonce=nonce,code_challenge=base64.urlsafe_b64encode(hashlib.sha256(verifier.encode()).digest()).decode().rstrip("="),code_challenge_method="S256")
    if provider=="wave":
        params["approval_prompt"]="force"
        import wave_post
        if wave_post.enabled():
            params["scope"]+=" transaction:write"
    return auth+"?"+urllib.parse.urlencode(params)
def consume(provider,state,browser,owner):
    if not state or len(state)>256: raise ValueError("Invalid authorization state")
    with registry() as c:
        c.execute("BEGIN IMMEDIATE")
        row=c.execute("SELECT * FROM oauth_states WHERE state_hash=?",(state_hash(state),)).fetchone()
        if not row or row["expires"]<time.time() or row["browser"]!=browser or row["provider"]!=provider or row["owner"]!=owner: raise ValueError("Invalid or expired authorization state")
        c.execute("DELETE FROM oauth_states WHERE state_hash=?",(state_hash(state),))
        return dict(row)
class NoRedirect(urllib.request.HTTPRedirectHandler):
    def redirect_request(self,*args,**kwargs): return None
def request_json(url,headers=None,body=None):
    req=urllib.request.Request(url,data=body,headers={"Accept":"application/json",**(headers or {})})
    with urllib.request.build_opener(NoRedirect()).open(req,timeout=30) as r:
        raw=r.read(16_000_001)
        if len(raw)>16_000_000: raise ValueError("Provider response too large")
        return json.loads(raw,parse_float=Decimal)
def exchange(provider,**params):
    client,secret=credentials(provider)
    headers={"Content-Type":"application/x-www-form-urlencoded"}
    if provider in ("quickbooks","xero"): headers["Authorization"]="Basic "+base64.b64encode((client+":"+secret).encode()).decode()
    else: params.update(client_id=client,client_secret=secret)
    if params.get("grant_type")=="authorization_code" or provider=="wave": params["redirect_uri"]=callback(provider)
    return request_json(OAUTH[provider][1],headers,urllib.parse.urlencode(params).encode())
def google_claims(token,nonce):
    from google.oauth2 import id_token
    from google.auth.transport.requests import Request
    claims=id_token.verify_oauth2_token(token,Request(),credentials("google")[0])
    if claims.get("nonce")!=nonce: raise ValueError("Invalid login nonce")
    return claims
def token_data(data,previous=None):
    access=data.get("access_token");refresh=data.get("refresh_token") or (previous or {}).get("refresh_token")
    if not isinstance(access,str) or not access or not isinstance(refresh,str) or not refresh: raise ValueError("Missing persistent authorization")
    expiry=int(data["expires_in"])
    if not 0<expiry<=86400*30: raise ValueError("Invalid token expiry")
    return dict(access_token=access,refresh_token=refresh),time.time()+expiry
def environment(provider):
    return os.getenv("QBO_ENVIRONMENT","sandbox") if provider=="quickbooks" else os.getenv("PLAID_ENV","sandbox") if provider=="plaid" else "production"
def check_environment(c,provider):
    row=c.execute("SELECT environment FROM provider_environment WHERE provider=?",(provider,)).fetchone()
    if row and row[0]!=environment(provider): raise ValueError("Provider environment changed; use a separate workspace")
def save_connection(c,provider,company,data,expires):
    check_environment(c,provider)
    old=c.execute("SELECT company FROM connections WHERE provider=?",(provider,)).fetchone()
    if old and old[0]!=company: raise ValueError("Disconnecting does not permit replacing a company's historical records; use a separate reviewed workspace")
    if provider not in ("plaid","shopify") and c.execute("SELECT 1 FROM connections WHERE provider NOT IN (?, 'plaid', 'shopify')",(provider,)).fetchone(): raise ValueError("One accounting company per pilot workspace")
    with c:
        c.execute("INSERT OR IGNORE INTO provider_environment VALUES(?,?)",(provider,environment(provider)))
        if old:
            c.execute("UPDATE connections SET secret=?,expires=?,state='queued',next_at=0,detail=NULL WHERE provider=?",(seal(data),expires,provider))
        else: c.execute("INSERT INTO connections VALUES(?,?,?,?,'queued',0,NULL,NULL)",(provider,company,seal(data),expires))
        c.execute("INSERT INTO connection_audit(provider,action,at) VALUES(?,'authorized',?)",(provider,time.time()))
def authorize_accounting(owner,provider,data,realm=None):
    tokens,expiry=token_data(data)
    with lock(owner),tenant(owner) as c:
        if provider=="quickbooks":
            QuickBooks(realm,tokens["access_token"],os.getenv("QBO_ENVIRONMENT","sandbox"))
            save_connection(c,provider,realm,tokens,expiry)
        elif provider=="wave":
            company=data.get("businessId")
            if not company: raise ValueError("A single-business Wave token is required")
            save_connection(c,provider,company,tokens,expiry)
        elif provider=="xero":
            raw=request_json("https://api.xero.com/connections",{"Authorization":"Bearer "+tokens["access_token"]})
            choices=[{"id":x["tenantId"],"name":x["tenantName"]} for x in raw if x.get("tenantType")=="ORGANISATION"]
            if not choices: raise ValueError("No authorized Xero organizations")
            # Always confirm the exact company; never guess among authorized tenants.
            with c: c.execute("INSERT OR REPLACE INTO pending_companies VALUES(?,?,?,?)",(provider,seal(tokens),expiry,json.dumps(choices)))
        else: raise ValueError("Unsupported provider")
def choose_xero(owner,company):
    with lock(owner),tenant(owner) as c:
        row=c.execute("SELECT * FROM pending_companies WHERE provider='xero'").fetchone()
        if not row or row["expires"]<=time.time() or company not in {x["id"] for x in json.loads(row["choices"])}: raise ValueError("Select an authorized organization")
        save_connection(c,"xero",company,unseal(row["secret"]),row["expires"])
        with c: c.execute("DELETE FROM pending_companies WHERE provider='xero'")
def refresh(c,row):
    tokens=unseal(row["secret"])
    if row["expires"]>time.time()+120: return tokens["access_token"]
    data=exchange(row["provider"],grant_type="refresh_token",refresh_token=tokens["refresh_token"])
    new,expiry=token_data(data,tokens)
    with c: c.execute("UPDATE connections SET secret=?,expires=? WHERE provider=?",(seal(new),expiry,row["provider"]))
    return new["access_token"]
def plaid(path,body):
    if path not in ("/link/token/create","/item/public_token/exchange","/transactions/sync","/item/remove"): raise ValueError("Unsupported bank operation")
    env=os.getenv("PLAID_ENV","sandbox")
    if env not in ("sandbox","production"): raise ValueError("Invalid Plaid environment")
    if env=="production" and os.getenv("COUNTARC_ENABLE_PAID_BANK_API")!="yes": raise RuntimeError("Production bank access not authorized")
    payload=dict(body,client_id=os.environ["PLAID_CLIENT_ID"],secret=os.environ["PLAID_SECRET"])
    return request_json("https://"+env+".plaid.com"+path,{"Content-Type":"application/json"},json.dumps(payload).encode())
def link_token(owner,browser):
    with lock(owner),tenant(owner) as c:
        if c.execute("SELECT 1 FROM connections WHERE provider='plaid'").fetchone(): raise ValueError("One bank Item per pilot workspace")
        data=plaid("/link/token/create",dict(client_name="Countarc",language="en",country_codes=["CA"],user={"client_user_id":owner},products=["transactions"],transactions={"days_requested":730}))
        with c: c.execute("INSERT OR REPLACE INTO bank_link_intents VALUES(1,?,?)",(browser,time.time()+1800))
        return data["link_token"]
def link_exchange(owner,public_token,browser):
    if not isinstance(public_token,str) or not 1<=len(public_token)<=2048: raise ValueError("Invalid Link token")
    with lock(owner),tenant(owner) as c:
        if c.execute("SELECT 1 FROM connections WHERE provider='plaid'").fetchone(): raise ValueError("Bank already connected")
        intent=c.execute("SELECT browser,expires FROM bank_link_intents WHERE singleton=1").fetchone()
        if not intent or intent[0]!=browser or intent[1]<=time.time(): raise ValueError("Start bank authorization in this browser first")
        with c: c.execute("DELETE FROM bank_link_intents WHERE singleton=1")
        data=plaid("/item/public_token/exchange",{"public_token":public_token})
        save_connection(c,"plaid",data["item_id"],{"access_token":data["access_token"]},0)
def sync_bank(c,row):
    token=unseal(row["secret"])["access_token"]
    cursor=row["cursor"] or "";changes={};status=None;accounts={}
    for _ in range(200):
        payload={"access_token":token,"cursor":cursor,"count":500}
        data=plaid("/transactions/sync",payload)
        for account in data.get("accounts",[]):
            accounts[account["account_id"]]=dict(id=account["account_id"],name=account.get("name"),mask=account.get("mask"),type=account.get("type"),currency=(account.get("balances") or {}).get("iso_currency_code"))
        for tx in data["added"]+data["modified"]:
            # Positive Plaid amount is outflow; retain signed decimal and source currency.
            amount=Decimal(str(tx["amount"]))
            if not amount.is_finite(): raise ValueError("Invalid bank amount")
            day=date.fromisoformat(tx["date"]).isoformat()
            changes[tx["transaction_id"]]=(json.dumps(dict(id=tx["transaction_id"],account_id=tx["account_id"],date=day,amount=str(amount),currency=tx.get("iso_currency_code"),pending=tx["pending"],name=tx.get("name",""),reference=(tx.get("payment_meta") or {}).get("reference_number")),sort_keys=True),1)
        for tx in data["removed"]: changes[tx["transaction_id"]]=(None,0)
        next_cursor=data["next_cursor"];status=data.get("transactions_update_status")
        if data["has_more"] and next_cursor==cursor: raise ValueError("Nonadvancing bank cursor")
        cursor=next_cursor
        if not data["has_more"]: break
    else: raise RuntimeError("Bank pagination limit")
    with c:
        for id,body in accounts.items(): c.execute("INSERT OR REPLACE INTO bank_accounts VALUES(?,?)",(id,json.dumps(body,sort_keys=True)))
        for id,(body,present) in changes.items():
            if present: c.execute("INSERT OR REPLACE INTO bank_transactions VALUES(?,?,1)",(id,body))
            else: c.execute("UPDATE bank_transactions SET present=0 WHERE id=?",(id,))
        c.execute("UPDATE connections SET cursor=? WHERE provider='plaid'",(cursor,))
    return "Bank history "+("provider reports historical update complete" if status=="HISTORICAL_UPDATE_COMPLETE" else "still accumulating; full coverage unverified")
def historical(c,adapter,start):
    # Only source evidence, not postings. Fetch bounded complete pages before replacing.
    rows={}
    if adapter.name=="quickbooks":
        for entity in ("Invoice","Payment","Bill","Purchase","JournalEntry"):
            for page in range(200):
                q="SELECT * FROM "+entity+" WHERE TxnDate >= '"+start+"' STARTPOSITION "+str(1+page*100)+" MAXRESULTS 100"
                data=request_json(adapter.url+urllib.parse.urlencode({"query":q}),adapter.headers)["QueryResponse"].get(entity,[])
                for r in data:
                    key=(entity,r["Id"])
                    if key in rows: raise ValueError("Duplicate history ID")
                    rows[key]=r
                if len(data)<100: break
            else: raise RuntimeError("History page limit")
    elif adapter.name=="xero":
        d=date.fromisoformat(start);where=f"Date>=DateTime({d.year},{d.month},{d.day})"
        for entity,idfield in (("Invoices","InvoiceID"),("Payments","PaymentID"),("BankTransactions","BankTransactionID"),("ManualJournals","ManualJournalID")):
            for page in range(1,201):
                data=adapter.rows(entity,{"page":page,"pageSize":100,"where":where})
                for r in data:
                    key=(entity,r[idfield])
                    if key in rows: raise ValueError("Duplicate history ID")
                    rows[key]=r
                if len(data)<100: break
            else: raise RuntimeError("History page limit")
    else: return "Wave account and invoice snapshots only; full transaction history unavailable via this connector"
    with c:
        c.execute("DELETE FROM history_records WHERE provider=?",(adapter.name,))
        c.executemany("INSERT INTO history_records VALUES(?,?,?,?)",[(adapter.name,k,i,json.dumps(v,default=str)) for (k,i),v in rows.items()])
    return f"{len(rows)} historical source records; full ledger coverage unverified"
def tick(owner):
    with lock(owner),tenant(owner) as c:
        from customer_accountant import permission
        p=permission(c)
        if os.getenv('COUNTARC_WORKER_PAUSED')=='yes' or (p and not p[0]):
            return 'paused'
        settings=c.execute("SELECT start_date FROM customer_settings WHERE singleton=1").fetchone()
        for row in c.execute("SELECT * FROM connections WHERE state IN ('queued','retry','ready') AND next_at<=?",(time.time(),)).fetchall():
            provider=row["provider"]
            try:
                check_environment(c,provider)
                if provider=="plaid": detail=sync_bank(c,row)
                elif provider=="shopify":
                    from customer_shopify import sync
                    detail=sync(c,row)
                else:
                    token=refresh(c,row)
                    adapter={"quickbooks":lambda:QuickBooks(row["company"],token,os.getenv("QBO_ENVIRONMENT","sandbox")),"xero":lambda:Xero(row["company"],token),"wave":lambda:Wave(row["company"],token)}[provider]()
                    result=sync_accounting(c,adapter)
                    detail=f"{result['accounts']} accounts, {result['invoices']} invoices. "
                    detail+=historical(c,adapter,settings[0]) if settings else "Select a history start date."
                with c:
                    c.execute("UPDATE connections SET state='ready',detail=?,next_at=? WHERE provider=?",(detail,time.time()+900,provider))
                    c.execute("INSERT OR REPLACE INTO source_sync VALUES(?,?,?)",(provider,time.time(),detail))
            except Exception as e:
                with c: c.execute("UPDATE connections SET state='retry',detail=?,next_at=? WHERE provider=?",("Provider read failed: "+type(e).__name__,time.time()+300,provider))
        from customer_accountant import run as run_accountant
        import invoice_mail
        invoice_mail.sync(c)
        run_accountant(c)
        import supplier_books as sb
        from customer_accountant import exists
        if exists(c,'documents') and exists(c,'business_profile'):
            sb.init(c)
            sb.process(c)
            import controller
            controller.run(c)
            import subscriptions
            subscriptions.sync(c)
        from writeback import process
        process(c)
        from coordinator import status
        coordinator_state=status(c)
        if coordinator_state and coordinator_state['state']=='retry': return 'needs_attention'
        return 'needs_attention' if c.execute("SELECT 1 FROM connections WHERE state='retry'").fetchone() else 'idle'
def pause(owner,provider):
    with lock(owner),tenant(owner) as c:
        with c:
            c.execute("UPDATE connections SET state='paused' WHERE provider=?",(provider,))
            c.execute("INSERT INTO connection_audit(provider,action,at) VALUES(?,'paused',?)",(provider,time.time()))


