"""Private source-file review. No external calls or ledger writes."""
import purchase_review
import csv,io,json,re,hashlib,time
from collections import defaultdict,Counter
from datetime import date,datetime
from customer_accountant import money,encode,digest,exists,permission
from bank_ofx import parse as parse_ofx
LIMIT=8_000_000
def csv_rows(raw):
    if not raw or len(raw)>LIMIT: raise ValueError("CSV must be nonempty and at most 8 MB")
    f=csv.DictReader(io.StringIO(raw.decode("utf-8-sig"),newline=""))
    headers=f.fieldnames or []
    normalized=[h.strip().lower() for h in headers]
    if not headers or len(headers)>200 or len(set(normalized))!=len(headers) or any(not h for h in normalized): raise ValueError("Invalid or duplicate CSV headers")
    for i,row in enumerate(f):
        if i>=100000 or None in row or any(v is None or len(v)>20000 for v in row.values()): raise ValueError("Invalid CSV row or row limit exceeded")
        yield {k.strip().lower():v.strip() for k,v in row.items()}
def field(row,*names,optional=False):
    found=[row[n] for n in names if n in row]
    if len(found)>1 and len(set(found))!=1: raise ValueError("Ambiguous source columns: "+names[0])
    if not found or (not found[0] and not optional): raise ValueError("Missing source field: "+names[0])
    return found[0]
def stable(s):
    if not s or len(s)>512: raise ValueError("Missing or invalid source identifier")
    return hashlib.sha256(s.encode()).hexdigest()
def iso(s):
    if not re.fullmatch(r"\d{4}-\d{2}-\d{2}(?:[ T].*)?",s): raise ValueError("Source dates must be YYYY-MM-DD or ISO timestamp")
    if len(s)>10: datetime.fromisoformat(s.replace("Z","+00:00"))
    return date.fromisoformat(s[:10]).isoformat()
def wave(raw,signed=False):
    accounts={};lines=[]
    for r in csv_rows(raw):
        jid=stable(field(r,"transaction id","journal entry id"))
        aid=stable(field(r,"account id","account code"))
        name=field(r,"account name","account")
        group=field(r,"account group").lower() if "account group" in r else field(r,"account type").lower()
        group={"assets":"asset","liabilities":"liability","equities":"equity","revenue":"income","expenses":"expense"}.get(group,group)
        if group not in ("asset","liability","equity","income","expense"): raise ValueError("Unknown account group: use a flat accounting export")
        day=iso(field(r,"transaction date","date"))
        if "currency" in r and r["currency"] not in ("CAD",""): raise ValueError("CAD-only ledger review")
        if "debit" in r or "debit amount" in r:
            d=money(field(r,"debit","debit amount",optional=True) or "0")
            c=money(field(r,"credit","credit amount",optional=True) or "0")
            if min(d,c)<0 or (d and c): raise ValueError("Debit/credit column conflict")
            value=d-c
        elif signed: value=money(field(r,"amount"))
        else: raise ValueError("Signed Amount requires confirmation: debit positive, credit negative")
        account=dict(name=name,type=group)
        if aid in accounts and accounts[aid]!=account: raise ValueError("Account identity or group changed within export")
        accounts[aid]=account
        if value: lines.append(dict(entry=jid,account=aid,date=day,cents=value))
    if not lines: raise ValueError("No nonzero ledger lines")
    return dict(accounts=accounts,lines=sorted(lines,key=lambda x:(x["date"],x["entry"],x["account"],x["cents"])))
def shopify(raw):
    result={};current=None
    fields=("financial status","currency","subtotal","shipping","taxes","total","refunded amount","created at")
    for r in csv_rows(raw):
        key=stable(field(r,"name"))
        if not r.get("created at"):
            if key!=current or any(r.get(k) for k in fields): raise ValueError("Orphan or ambiguous Shopify additional line item")
            if r.get("id") and stable(r["id"])!=result[key]["id"]: raise ValueError("Conflicting order ID")
            continue
        if key in result: raise ValueError("Duplicate Shopify order header")
        for k in fields: field(r,k,optional=k=="refunded amount")
        id=stable(field(r,"id"));cur=r["currency"]
        if not re.fullmatch("[A-Z]{3}",cur): raise ValueError("Invalid order currency")
        amounts={k:money(r[k] or "0") for k in ("subtotal","shipping","taxes","total","refunded amount")}
        if min(amounts.values())<0: raise ValueError("Unexpected negative order total")
        result[key]=dict(id=id,date=iso(r["created at"]),currency=cur,status=r["financial status"].lower(),cancelled=bool(r.get("canceled at") or r.get("cancelled at")),amounts=amounts)
        current=key
    if not result: raise ValueError("No Shopify orders")
    if len({r["id"] for r in result.values()})!=len(result): raise ValueError("Repeated Shopify order ID")
    return dict(orders=sorted(result.values(),key=lambda x:(x["date"],x["id"])))
def bank(raw):
    account,records=parse_ofx(raw)
    txs={}
    for row,meta in records:
        val=money(row["amount"])*(1 if row["kind"]=="bank_deposit" else -1)
        value=dict(id=row["id"],date=row["date"],cents=val)
        if row.get("ref"): value["reference"]=digest(row["ref"])
        if row["id"] in txs and txs[row["id"]]!=value: raise ValueError("Changed duplicate OFX transaction")
        txs[row["id"]]=value
    if not txs: raise ValueError("No bank transactions")
    return account,dict(transactions=sorted(txs.values(),key=lambda x:(x["date"],x["id"])))
def init(c):
    c.executescript("""CREATE TABLE IF NOT EXISTS file_sources(source TEXT NOT NULL,revision TEXT NOT NULL,body TEXT NOT NULL,created REAL NOT NULL,PRIMARY KEY(source,revision));
    CREATE TABLE IF NOT EXISTS file_active(source TEXT PRIMARY KEY,revision TEXT NOT NULL);
    CREATE TABLE IF NOT EXISTS file_bank_map(source TEXT PRIMARY KEY,account TEXT NOT NULL UNIQUE);""")
def active(c):
    if not exists(c,"file_active"): return {}
    return {s:json.loads(body) for s,body in c.execute("SELECT a.source,b.body FROM file_active a JOIN file_sources b ON a.source=b.source AND a.revision=b.revision")}
def upload(c,source,raw,confirmed,signed=False):
    p=permission(c)
    if not p or not p[0] or not confirmed: raise ValueError("Authorize local accountant and confirm source company/currency")
    if source=="wave": body=wave(raw,signed)
    elif source in ("purchases","counts"): body=purchase_review.parse(source,raw)
    elif source=="shopify": body=shopify(raw)
    elif source=="bank":
        account,body=bank(raw);source="bank:"+account
    else: raise ValueError("Unsupported source")
    init(c)
    if source.startswith("bank:"):
        old=active(c).get(source)
        if old:
            merged={x["id"]:x for x in old["transactions"]}
            for x in body["transactions"]:
                previous=merged.get(x["id"])
                if previous and previous.get("reference") and not x.get("reference"):
                    x["reference"]=previous["reference"]
                if previous and "reference" not in previous and "reference" in x:
                    previous=dict(previous,reference=x["reference"])
                if previous and previous!=x: raise ValueError("Bank transaction changed; investigate original statement")
                merged[x["id"]]=x
            body=dict(transactions=sorted(merged.values(),key=lambda x:(x["date"],x["id"])))
    revision=digest(body)
    old=c.execute("SELECT revision FROM file_active WHERE source=?",(source,)).fetchone()
    if old and old[0]==revision: return source
    with c:
        c.execute("INSERT OR IGNORE INTO file_sources VALUES(?,?,?,?)",(source,revision,encode(body),time.time()))
        c.execute("INSERT OR REPLACE INTO file_active VALUES(?,?)",(source,revision))
        if exists(c,"customer_objectives"): c.execute("UPDATE customer_objectives SET state='inactive',detail='New file evidence' WHERE kind='file_review'")
    return source
def mapping(c,source,account):
    data=active(c)
    if not source.startswith("bank:") or source not in data or data.get("wave",{}).get("accounts",{}).get(account,{}).get("type")!="asset": raise ValueError("Choose a bank statement and its actual Wave asset account")
    with c:
        c.execute("INSERT INTO file_bank_map VALUES(?,?) ON CONFLICT(source) DO UPDATE SET account=excluded.account",(source,account))
        if exists(c,"customer_objectives"): c.execute("UPDATE customer_objectives SET state='inactive',detail='Bank mapping changed' WHERE kind='file_review'")
def goals(c,as_of):
    data=active(c)
    if not data: return {}
    w=data.get("wave",{});accounts=w.get("accounts",{});lines=w.get("lines",[])
    orders=data.get("shopify",{}).get("orders",[])
    banks={s:b["transactions"] for s,b in data.items() if s.startswith("bank:")}
    maps=dict(c.execute("SELECT source,account FROM file_bank_map"))
    inventory=purchase_review.periods(data,as_of.isoformat())
    months=sorted({m for m,p in inventory.items() if p["purchases"] or p["payments"] or len(p["counts"])==2} | {r["date"][:7] for r in lines+orders+[x for rows in banks.values() for x in rows] if r["date"]<=as_of.isoformat()})
    result={};opening=defaultdict(int)
    lm=defaultdict(list);om=defaultdict(list);bm=defaultdict(lambda:defaultdict(list))
    for r in lines: lm[r["date"][:7]].append(r)
    for r in orders: om[r["date"][:7]].append(r)
    for s,rows in banks.items():
        for r in rows: bm[r["date"][:7]][s].append(r)
    for m in months:
        ls=[x for x in lm[m] if x["date"]<=as_of.isoformat()]
        os=[x for x in om[m] if x["date"]<=as_of.isoformat()]
        bs={s:[x for x in bm[m][s] if x["date"]<=as_of.isoformat()] for s in banks}
        result[("controller","file_review",m)]=dict(month=m,accounts=accounts,opening=dict(opening),lines=ls,orders=os,banks=bs,maps=maps,wave_present="wave" in data,shopify_present="shopify" in data,partial=m==as_of.isoformat()[:7])
        if m in inventory: result[("controller","file_review",m)]["inventory"]=inventory[m]
        for l in ls: opening[l["account"]]+=l["cents"]
    return result
def result(e):
    accounts=e["accounts"];movement=defaultdict(int);entries=defaultdict(list);issues=[]
    for l in e["lines"]: movement[l["account"]]+=l["cents"];entries[l["entry"]].append(l)
    for k,ls in entries.items():
        if sum(x["cents"] for x in ls) or len(ls)<2 or len({x["date"] for x in ls})!=1: issues.append(dict(code="unbalanced_or_split_journal",entry=k))
    totals={t:sum(movement[k] for k,a in accounts.items() if a["type"]==t) for t in ("asset","liability","equity","income","expense")}
    cumulative={t:sum(e["opening"].get(k,0)+movement[k] for k,a in accounts.items() if a["type"]==t) for t in totals}
    if e["wave_present"] and sum(cumulative.values()): issues.append(dict(code="cumulative_ledger_unbalanced"))
    checks=[]
    for s,rows in sorted(e["banks"].items()):
        aid=e["maps"].get(s)
        if aid not in accounts:
            if rows: issues.append(dict(code="bank_account_mapping_required",source=s))
            continue
        ledger=defaultdict(int)
        for l in e["lines"]:
            if l["account"]==aid: ledger[(l["entry"],l["date"])]+=l["cents"]
        lc=Counter((d,v) for (_,d),v in ledger.items() if v)
        bc=Counter((x["date"],x["cents"]) for x in rows)
        matches=sum(1 for key,n in bc.items() if n==1 and lc[key]==1)
        bank_total=sum(x["cents"] for x in rows);book_total=movement[aid]
        checks.append(dict(source=s,account=accounts[aid]["name"],bank_count=len(rows),book_count=sum(lc.values()),unique_candidates=matches,bank_unmatched=len(rows)-matches,book_unmatched=sum(lc.values())-matches,bank_movement=bank_total,book_movement=book_total,difference=book_total-bank_total))
        if book_total!=bank_total or matches!=len(rows) or matches!=sum(lc.values()): issues.append(dict(code="bank_movement_or_candidate_difference",source=s,difference=book_total-bank_total))
    cohorts=defaultdict(lambda:dict(orders=0,reported_total=0,reported_tax=0,reported_refunds=0,review_orders=0))
    for o in e["orders"]:
        a=o["amounts"];t=cohorts[o["currency"]];t["orders"]+=1;t["reported_total"]+=a["total"];t["reported_tax"]+=a["taxes"];t["reported_refunds"]+=a["refunded amount"]
        if o["cancelled"] or o["status"]!="paid" or a["refunded amount"] or a["subtotal"]+a["shipping"]+a["taxes"]!=a["total"]: t["review_orders"]+=1
    inventory=purchase_review.review(e,entries,issues)
    return dict(type="file_review",inventory=inventory,month=e["month"],partial=e["partial"],status="exceptions_found" if issues else "review_prepared",issues=issues,wave_present=e["wave_present"],shopify_present=e["shopify_present"],journal_count=len(entries),income=-totals["income"],expense=totals["expense"],profit=-totals["income"]-totals["expense"],cumulative_assets=cumulative["asset"],cumulative_liabilities=-cumulative["liability"],cumulative_equity=-cumulative["equity"]-cumulative["income"]-cumulative["expense"],bank_checks=checks,shopify=dict(cohorts),completeness_verified=False,final_close=False)
def reports(c):
    p=permission(c)
    if not p or not p[0]: return []
    out=[]
    for (role,kind,month),e in sorted(goals(c,date.today()).items()):
        k=digest([role,kind,month]);rev=digest(e);expected=result(e)
        row=c.execute("SELECT a.body FROM customer_objectives o JOIN customer_artifacts a ON a.objective_id=o.id AND a.revision=o.revision WHERE o.id=? AND o.revision=? AND o.state='verified' AND a.verified=1",(k,rev)).fetchone()
        out.append(expected if row and row[0]==encode(expected) else dict(month=month,status="awaiting_accountant"))
    return out
