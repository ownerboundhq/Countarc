"""Provider-neutral accounting evidence ingestion. Read-only, single company pilot.
Connectors implement the same contracts; no provider-specific rules in the agent.
Never interpret a snapshot as a complete general ledger or permission to write.
"""
import os,json,re,urllib.request,urllib.parse,uuid
from datetime import datetime,timezone,date
from decimal import Decimal
from connectors import graphql

CAPABILITIES=frozenset({"read_accounts","read_invoices"})
def get_json(url,headers):
    with urllib.request.urlopen(urllib.request.Request(url,headers={"Accept":"application/json",**headers}),timeout=30) as response:
        return json.load(response,parse_float=Decimal)
def identifier(value):
    if not isinstance(value,str) or not value.strip() or len(value)>512: raise ValueError("Invalid provider identifier")
    return value
def account(id,name):
    return {"id":identifier(id),"name":identifier(name)}
def invoice(id,currency,due,balance,status):
    id=identifier(id)
    if currency is not None and not re.fullmatch(r"[A-Z]{3}",currency): raise ValueError("Invalid currency")
    if due: due=date.fromisoformat(due[:10]).isoformat()
    amount=Decimal(str(balance))
    if not amount.is_finite(): raise ValueError("Invalid invoice balance")
    return dict(id=id,currency=currency,due_date=due,balance=str(amount),provider_status=status)

class QuickBooks:
    capabilities=CAPABILITIES
    name="quickbooks"
    def __init__(self,company,token,environment):
        if not re.fullmatch(r"[0-9]{1,30}",company): raise ValueError("Invalid realm ID")
        if environment not in ("sandbox","production"): raise ValueError("Invalid environment")
        self.company=company; self.environment=environment
        self.url=("https://sandbox-quickbooks.api.intuit.com" if environment=="sandbox" else "https://quickbooks.api.intuit.com")+"/v3/company/"+company+"/query?"
        self.headers={"Authorization":"Bearer "+token}
    def rows(self,entity):
        if entity not in ("Account","Invoice"): raise ValueError("Unsupported entity")
        for page in range(200):
            query="SELECT * FROM "+entity+(" WHERE Active IN (true, false)" if entity=="Account" else "")+" STARTPOSITION "+str(1+page*100)+" MAXRESULTS 100"
            data=get_json(self.url+urllib.parse.urlencode({"query":query}),self.headers)
            if "QueryResponse" not in data: raise ValueError("Invalid QuickBooks response")
            result=data["QueryResponse"]
            rows=result.get(entity,[])
            if not isinstance(rows,list) or len(rows)>100: raise ValueError("Invalid QuickBooks page")
            yield from rows
            if len(rows)<100: return
        raise RuntimeError("QuickBooks pagination limit")
    def accounts(self):
        for r in self.rows("Account"):
            yield dict(account(r["Id"],r["Name"]),account_type=r.get("AccountType"),currency=r.get("CurrencyRef",{}).get("value"),active=r.get("Active"))
    def invoices(self):
        for r in self.rows("Invoice"):
            yield invoice(r["Id"],r.get("CurrencyRef",{}).get("value"),r.get("DueDate"),r["Balance"],None)

class Xero:
    capabilities=CAPABILITIES
    name="xero"; environment="production"
    def __init__(self,company,token):
        self.company=str(uuid.UUID(company))
        self.headers={"Authorization":"Bearer "+token,"Xero-Tenant-Id":self.company}
    def rows(self,entity,params=None):
        url="https://api.xero.com/api.xro/2.0/"+entity
        data=get_json(url+("?"+urllib.parse.urlencode(params) if params else ""),self.headers)
        rows=data[entity]
        if not isinstance(rows,list): raise ValueError("Invalid Xero page")
        return rows
    def accounts(self):
        for r in self.rows("Accounts"): yield account(r["AccountID"],r["Name"])
    def invoices(self):
        for page in range(1,201):
            rows=self.rows("Invoices",{"page":page,"pageSize":100,"where":'Type=="ACCREC"'})
            if len(rows)>100: raise ValueError("Invalid Xero page size")
            for r in rows:
                if r["Type"]!="ACCREC": raise ValueError("Unexpected invoice type")
                yield invoice(r["InvoiceID"],r.get("CurrencyCode"),r.get("DueDateString"),r["AmountDue"],r["Status"])
            if len(rows)<100: return
        raise RuntimeError("Xero pagination limit")

class Wave:
    capabilities=CAPABILITIES
    name="wave"; environment="production"
    def __init__(self,company,token):
        self.company=identifier(company);self.headers={"Authorization":"Bearer "+token}
    def rows(self,entity,fields):
        query="query($id:ID!,$page:Int!){business(id:$id){id "+entity+"(page:$page,pageSize:50){pageInfo{currentPage totalPages} edges{node{"+fields+"}}}}}"
        for page in range(1,201):
            result=graphql("https://gql.waveapps.com/graphql/public",self.headers,query,{"id":self.company,"page":page})["business"]
            if result["id"]!=self.company: raise ValueError("Wrong Wave business")
            data=result[entity]; info=data["pageInfo"]
            if info["currentPage"]!=page: raise ValueError("Invalid Wave page")
            for edge in data["edges"]: yield edge["node"]
            if page>=info["totalPages"]: return
        raise RuntimeError("Wave pagination limit")
    def accounts(self):
        for r in self.rows("accounts","id name"): yield account(r["id"],r["name"])
    def invoices(self):
        for r in self.rows("invoices","id currency{code} dueDate amountDue{value} status"):
            yield invoice(r["id"],r["currency"]["code"],r.get("dueDate"),r["amountDue"]["value"],r["status"])

def configured():
    provider=os.environ["COUNTARC_ACCOUNTING_PROVIDER"]
    if provider not in REGISTRY: raise ValueError("Unsupported accounting provider")
    if os.getenv("COUNTARC_ACCOUNTING_READ_CONSENT")!="yes": raise RuntimeError("Accounting read consent required")
    return REGISTRY[provider]()
REGISTRY={
    "wave":lambda:Wave(os.environ["WAVE_BUSINESS_ID"],os.environ["WAVE_ACCESS_TOKEN"]),
    "quickbooks":lambda:QuickBooks(os.environ["QBO_REALM_ID"],os.environ["QBO_ACCESS_TOKEN"],os.environ["QBO_ENVIRONMENT"]),
    "xero":lambda:Xero(os.environ["XERO_TENANT_ID"],os.environ["XERO_ACCESS_TOKEN"]),
}
def init(c):
    c.execute("CREATE TABLE IF NOT EXISTS accounting_connection(singleton INTEGER PRIMARY KEY CHECK(singleton=1),provider TEXT,company TEXT,environment TEXT,synced_at TEXT)")
    c.execute("CREATE TABLE IF NOT EXISTS accounting_evidence(kind TEXT,id TEXT,body TEXT,present INTEGER,observed_at TEXT,PRIMARY KEY(kind,id))")
    c.commit()
def sync(c,adapter=None):
    adapter=adapter or configured()
    init(c)
    binding=(adapter.name,adapter.company,adapter.environment)
    old=c.execute("SELECT provider,company,environment FROM accounting_connection WHERE singleton=1").fetchone()
    if old and tuple(old)!=binding: raise ValueError("Accounting company changed; use separate reviewed database")
    all_rows={}
    for kind,fetch in (("account",adapter.accounts),("invoice",adapter.invoices)):
        for r in fetch():
            key=(kind,r["id"])
            if key in all_rows: raise ValueError("Duplicate provider ID in snapshot")
            all_rows[key]=json.dumps(r,sort_keys=True)
    now=datetime.now(timezone.utc).isoformat()
    c.execute("BEGIN IMMEDIATE")
    try:
        old=c.execute("SELECT provider,company,environment FROM accounting_connection WHERE singleton=1").fetchone()
        if old and tuple(old)!=binding: raise ValueError("Accounting company changed")
        c.execute("INSERT OR REPLACE INTO accounting_connection VALUES(1,?,?,?,?)",(*binding,now))
        c.execute("UPDATE accounting_evidence SET present=0")
        for (kind,id),body in all_rows.items():
            c.execute("INSERT OR REPLACE INTO accounting_evidence VALUES(?,?,?,1,?)",(kind,id,body,now))
        c.commit()
    except BaseException:
        c.rollback();raise
    return {"provider":adapter.name,"accounts":sum(k[0]=="account" for k in all_rows),"invoices":sum(k[0]=="invoice" for k in all_rows),"write_enabled":False}
