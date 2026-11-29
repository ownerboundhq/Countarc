"""Local single-company onboarding. No secrets, passwords, or external writes."""
import os,json,calendar
from datetime import date,datetime,timezone,timedelta

PROVIDERS={"quickbooks":"QuickBooks Online","xero":"Xero","wave":"Wave","sage":"Sage","freshbooks":"FreshBooks","zoho":"Zoho Books","other":"Other accounting software"}
SUPPORTED={"quickbooks","xero","wave"}
PROVINCES=("AB","BC","MB","NB","NL","NS","NT","NU","ON","PE","QC","SK","YT")
REQUIRED_CONFIG={
    "quickbooks":("QBO_REALM_ID","QBO_ACCESS_TOKEN","QBO_ENVIRONMENT"),
    "xero":("XERO_TENANT_ID","XERO_ACCESS_TOKEN"),
    "wave":("WAVE_BUSINESS_ID","WAVE_ACCESS_TOKEN"),
}
FIELDS=("business_name","province","year_end","tax_status","start_date","provider","sales_source","bank_source")
def stamp(): return datetime.now(timezone.utc).isoformat()
def exists(c,table):
    return bool(c.execute("SELECT 1 FROM sqlite_master WHERE type='table' AND name=?",(table,)).fetchone())
def init(c):
    c.execute("CREATE TABLE IF NOT EXISTS onboarding_profile(singleton INTEGER PRIMARY KEY CHECK(singleton=1),body TEXT NOT NULL,read_consent INTEGER NOT NULL,shadow_consent INTEGER NOT NULL,active INTEGER NOT NULL,updated TEXT NOT NULL)")
    c.execute("CREATE TABLE IF NOT EXISTS onboarding_history(id INTEGER PRIMARY KEY,action TEXT NOT NULL,body TEXT NOT NULL,at TEXT NOT NULL)")
    c.commit()
def profile(c):
    init(c)
    row=c.execute("SELECT body,read_consent,shadow_consent,active,updated FROM onboarding_profile WHERE singleton=1").fetchone()
    if not row: return None
    return dict(**json.loads(row[0]),read_consent=bool(row[1]),shadow_consent=bool(row[2]),active=bool(row[3]),updated=row[4])
def validate(form):
    body={k:str(form.get(k,"")).strip() for k in FIELDS}
    if not 1<=len(body["business_name"])<=150 or any(ord(ch)<32 for ch in body["business_name"]): raise ValueError("Enter a business name (up to 150 characters).")
    if body["province"] not in PROVINCES: raise ValueError("Select a Canadian province or territory.")
    try:
        month,day=map(int,body["year_end"].split("-"))
        if day<1 or day>calendar.monthrange(2024,month)[1]: raise ValueError()
        body["year_end"]=f"{month:02d}-{day:02d}"
    except (ValueError,IndexError): raise ValueError("Enter fiscal year end as MM-DD, for example 12-31.") from None
    try:
        start=date.fromisoformat(body["start_date"])
        if start>date.today(): raise ValueError()
        body["start_date"]=start.isoformat()
    except ValueError: raise ValueError("Choose a valid accounting start date, not in the future.") from None
    for field,choices in (("tax_status",("registered","not_registered","unsure")),("provider",PROVIDERS),("sales_source",("shopify","other","none")),("bank_source",("ofx","csv"))):
        if body[field] not in choices: raise ValueError("Select a valid "+field.replace("_"," ")+".")
    return body
def save(c,form):
    body=validate(form)
    old=profile(c)
    read=form.get("read_consent")=="yes"
    shadow=form.get("shadow_consent")=="yes"
    if shadow and not read: raise ValueError("Read permission is required for shadow accounting.")
    # A changed company or source must never be silently applied to an existing ledger.
    if old and any(old[k]!=body[k] for k in ("business_name","provider","start_date","sales_source","bank_source")):
        occupied=bool(c.execute("SELECT 1 FROM events LIMIT 1").fetchone()) if exists(c,"events") else False
        occupied=occupied or bool(c.execute("SELECT 1 FROM accounting_connection LIMIT 1").fetchone()) if exists(c,"accounting_connection") else occupied
        if occupied: raise ValueError("A company or source change requires a separate reviewed pilot database.")
    with c:
        c.execute("INSERT OR REPLACE INTO onboarding_profile VALUES(1,?,?,?,?,?)",(json.dumps(body,sort_keys=True),int(read),int(shadow),0,stamp()))
        c.execute("INSERT INTO onboarding_history(action,body,at) VALUES(?,?,?)",("save",json.dumps(dict(profile=body,read=read,shadow=shadow)),stamp()))
    return profile(c)
def readiness(c,p=None):
    p=p or profile(c)
    if not p: return []
    checks=[]
    def add(name,ok,detail): checks.append(dict(name=name,ok=bool(ok),detail=detail))
    add("Business details",True,"Saved. Tax and fiscal information is for review; tax calculations are not yet enabled.")
    add("Read permission",p["read_consent"],"Allows the local pilot to read financial records, not modify external books.")
    provider=p["provider"]
    required=REQUIRED_CONFIG.get(provider,())
    missing=[k for k in required if not os.getenv(k)]
    configured=provider in SUPPORTED and not missing and os.getenv("COUNTARC_ACCOUNTING_PROVIDER")==provider and os.getenv("COUNTARC_ACCOUNTING_READ_CONSENT")=="yes"
    binding=c.execute("SELECT provider,environment,synced_at FROM accounting_connection WHERE singleton=1").fetchone() if exists(c,"accounting_connection") else None
    fresh=False
    if binding and binding[0]==provider:
        try: fresh=datetime.now(timezone.utc)-datetime.fromisoformat(binding[2])<=timedelta(hours=24)
        except (ValueError,TypeError): pass
    detail="Unsupported provider: connector required." if provider not in SUPPORTED else ("Local administrator must configure "+", ".join(missing or ("provider selection and read consent",))+"." if not configured else ("Successful recent read." if fresh else "Awaiting successful account and invoice synchronization."))
    add("Accounting software",configured and fresh,detail)
    start=p["start_date"]
    bank_prefix="id LIKE 'ofx:%'" if p["bank_source"]=="ofx" else "id NOT LIKE 'ofx:%'"
    bank=c.execute("SELECT COUNT(*) FROM events WHERE source='bank' AND date>=? AND "+bank_prefix,(start,)).fetchone()[0] if exists(c,"events") else 0
    add("Bank evidence",bank>0,f"{bank} imported bank records on or after start date." if bank else "Import your bank export (OFX or normalized CSV as selected).")
    shop=c.execute("SELECT COUNT(*) FROM events WHERE source='shopify' AND date>=?",(start,)).fetchone()[0] if exists(c,"events") else 0
    if p["sales_source"]=="shopify": add("Sales evidence",shop>0,f"{shop} Shopify events available." if shop else "Import a normalized Shopify export or configure payout synchronization.")
    elif p["sales_source"]=="other": add("Sales evidence",False,"Additional sales-source connector required.")
    else: add("Sales evidence",False,"Service-business invoice accounting is not yet supported by this settlement pilot.")
    # This pilot only supports exact Shopify settlement; presence of data isn't a full-history validation.
    if exists(c,"events"):
        earlier=c.execute("SELECT 1 FROM events WHERE date<? LIMIT 1",(start,)).fetchone()
    else: earlier=None
    add("Pilot period",not earlier,"No earlier records found." if not earlier else "Earlier records exist. Use a fresh database for the selected start date.")
    add("Shadow authorization",p["shadow_consent"],"Only local, evidence-gated settlement. External writes, tax filing and money movement are disabled.")
    return checks
def activate(c):
    p=profile(c)
    if not p or not all(x["ok"] for x in readiness(c,p)): raise ValueError("Complete the setup checks before starting the local pilot.")
    if p["active"]: return
    from initial_assessment import queue
    with c:
        c.execute("UPDATE onboarding_profile SET active=1,updated=? WHERE singleton=1",(stamp(),))
        c.execute("INSERT INTO onboarding_history(action,body,at) VALUES(?,?,?)",("activate","{}",stamp()))
        queue(c)
def pause(c):
    if not profile(c): return
    with c:
        c.execute("UPDATE onboarding_profile SET active=0,updated=? WHERE singleton=1",(stamp(),))
        c.execute("INSERT INTO onboarding_history(action,body,at) VALUES(?,?,?)",("pause","{}",stamp()))
def allow_reads(c):
    p=profile(c)
    return p is None or p["read_consent"]
def allow_shadow(c):
    p=profile(c)
    return p is None or (p["active"] and p["read_consent"] and p["shadow_consent"] and all(x["ok"] for x in readiness(c,p)))
def allow_accounting_provider(c):
    p=profile(c)
    return p is None or (p["read_consent"] and p["provider"]==os.getenv("COUNTARC_ACCOUNTING_PROVIDER"))
def allow_shopify(c):
    p=profile(c)
    return p is None or (p["read_consent"] and p["sales_source"]=="shopify")
