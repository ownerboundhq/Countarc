"""Tenant-bound Shopify Payments OAuth, retrieval and evidence reconciliation.
No order revenue, tax or write-back inference from processor cash movement.
"""
import os,re,json,time,secrets,hmac,hashlib,urllib.parse
from datetime import datetime,timezone
from collections import defaultdict
import customer_connections as cc
SCOPE="read_shopify_payments_payouts"
VERSION="2026-10"
PAYOUT_PREFIX="gid://shopify/ShopifyPaymentsPayout/"
PAYOUTS="""query($after:String){shopifyPaymentsAccount{payouts(first:100,after:$after){pageInfo{hasNextPage endCursor} nodes{id issuedAt net{amount currencyCode} status transactionType externalTraceId}}}}"""
BALANCE="""query($after:String){shopifyPaymentsAccount{balanceTransactions(first:100,after:$after,hideTransfers:true){pageInfo{hasNextPage endCursor} nodes{id transactionDate type test associatedPayout{id} amount{amount currencyCode} fee{amount currencyCode} net{amount currencyCode}}}}}"""
def domain(shop):
    shop=(shop or "").strip().lower()
    if not re.fullmatch(r"[a-z0-9][a-z0-9-]{0,62}\.myshopify\.com",shop): raise ValueError("Enter the store's myshopify.com address")
    return shop
def configured():
    return bool(os.getenv("SHOPIFY_CLIENT_ID") and os.getenv("SHOPIFY_CLIENT_SECRET"))
def start(owner,browser,shop):
    shop=domain(shop)
    if not configured(): raise ValueError("Shopify app not configured")
    state=secrets.token_urlsafe(32)
    with cc.registry() as c:
        c.execute("DELETE FROM oauth_states WHERE expires<?",(time.time(),))
        c.execute("INSERT INTO oauth_states VALUES(?,?,?,?,?,?,?)",(cc.state_hash(state),browser,owner,"shopify",shop,"",time.time()+600))
    params=dict(client_id=os.environ["SHOPIFY_CLIENT_ID"],scope=SCOPE,redirect_uri=cc.callback("shopify"),state=state)
    return "https://"+shop+"/admin/oauth/authorize?"+urllib.parse.urlencode(params)
def exchange(shop,body):
    return cc.request_json("https://"+domain(shop)+"/admin/oauth/access_token",{"Content-Type":"application/json"},json.dumps(dict(body,client_id=os.environ["SHOPIFY_CLIENT_ID"],client_secret=os.environ["SHOPIFY_CLIENT_SECRET"])).encode())
def finish(owner,browser,args):
    # Query values are already URL-decoded. Reject duplicate keys at route boundary.
    provided=args.get("hmac","")
    message="&".join(k+"="+v for k,v in sorted(args.items()) if k!="hmac")
    expected=hmac.new(os.environ["SHOPIFY_CLIENT_SECRET"].encode(),message.encode(),hashlib.sha256).hexdigest()
    if not hmac.compare_digest(expected,provided): raise ValueError("Invalid Shopify signature")
    if abs(time.time()-int(args["timestamp"]))>600: raise ValueError("Expired Shopify callback")
    shop=domain(args["shop"])
    row=cc.consume("shopify",args["state"],browser,owner)
    if row["nonce"]!=shop: raise ValueError("Unexpected store")
    if not args.get("code"): raise ValueError("Missing authorization code")
    with cc.lock(owner),cc.tenant(owner) as c:
        old=c.execute("SELECT company FROM connections WHERE provider='shopify'").fetchone()
        if old and old[0]!=shop: raise ValueError("Use separate workspace for another store")
        # A Shopify app has one expiring offline token per shop: prevent a second tenant
        # rotating the first tenant's token. Reservation persists on exchange failure.
        with cc.registry() as registry:
            registry.execute("CREATE TABLE IF NOT EXISTS shopify_owners(shop TEXT PRIMARY KEY,owner TEXT NOT NULL)")
            registry.execute("BEGIN IMMEDIATE")
            prior=registry.execute("SELECT owner FROM shopify_owners WHERE shop=?",(shop,)).fetchone()
            if prior and prior[0]!=owner: raise ValueError("Store already belongs to another workspace")
            registry.execute("INSERT OR IGNORE INTO shopify_owners VALUES(?,?)",(shop,owner))
        data=exchange(shop,dict(code=args["code"],expiring=1))
        tokens,expiry=cc.token_data(data)
        if SCOPE not in data.get("scope","").split(","): raise ValueError("Payout permission missing")
        cc.save_connection(c,"shopify",shop,tokens,expiry)
def token(c,row):
    data=cc.unseal(row["secret"])
    if row["expires"]>time.time()+120: return data["access_token"]
    new,expiry=cc.token_data(exchange(row["company"],dict(grant_type="refresh_token",refresh_token=data["refresh_token"])))
    with c: c.execute("UPDATE connections SET secret=?,expires=? WHERE provider='shopify'",(cc.seal(new),expiry))
    return new["access_token"]
def init(c):
    c.execute("CREATE TABLE IF NOT EXISTS shopify_evidence(kind TEXT,id TEXT,body TEXT,present INTEGER,PRIMARY KEY(kind,id))")
    c.execute("CREATE TABLE IF NOT EXISTS shopify_bank(singleton INTEGER PRIMARY KEY CHECK(singleton=1),bank_id TEXT NOT NULL)")
def pages(shop,access,query,key):
    url="https://"+domain(shop)+"/admin/api/"+VERSION+"/graphql.json"
    cursor=None;seen=set();ids=set()
    for _ in range(500):
        data=cc.request_json(url,{"Content-Type":"application/json","X-Shopify-Access-Token":access},json.dumps(dict(query=query,variables={"after":cursor})).encode())
        if data.get("errors"): raise ValueError("Shopify GraphQL rejected query")
        page=data["data"]["shopifyPaymentsAccount"][key]
        for item in page["nodes"]:
            if not isinstance(item["id"],str) or item["id"] in ids: raise ValueError("Invalid or duplicate Shopify ID")
            ids.add(item["id"]);yield item
        if not page["pageInfo"]["hasNextPage"]: return
        cursor=page["pageInfo"]["endCursor"]
        if not cursor or cursor in seen: raise ValueError("Shopify pagination did not advance")
        seen.add(cursor)
    raise ValueError("Shopify pagination limit; no partial snapshot accepted")
def sync(c,row):
    access=token(c,row)
    payouts=list(pages(row["company"],access,PAYOUTS,"payouts"))
    balance=list(pages(row["company"],access,BALANCE,"balanceTransactions"))
    init(c)
    with c:
        c.execute("UPDATE shopify_evidence SET present=0")
        for kind,rows in (("payout",payouts),("balance",balance)):
            c.executemany("INSERT OR REPLACE INTO shopify_evidence VALUES(?,?,?,1)",[(kind,r["id"],json.dumps(r,sort_keys=True,default=str)) for r in rows])
    return f"{len(payouts)} payouts and {len(balance)} processor balance transactions. Source evidence only."
def select_bank(c,bank_id):
    from customer_accountant import fresh,permission
    if not fresh(c,"plaid") or not fresh(c,"shopify"): raise ValueError("Connect both systems first")
    row=c.execute("SELECT body FROM bank_accounts WHERE id=?",(bank_id,)).fetchone()
    if not row or json.loads(row[0]).get("type")!="depository": raise ValueError("Select a connected deposit account")
    init(c)
    with c:
        c.execute("INSERT OR REPLACE INTO shopify_bank VALUES(1,?)",(bank_id,))
        if permission(c): c.execute("UPDATE customer_objectives SET state='inactive',detail='Shopify destination changed' WHERE kind='shopify_settlement'")
def options(c):
    from customer_accountant import fresh
    if not fresh(c,"shopify") or not fresh(c,"plaid"): return [],None
    init(c)
    bank=c.execute("SELECT bank_id FROM shopify_bank WHERE singleton=1").fetchone()
    return [x for x in (json.loads(r[0]) for r in c.execute("SELECT body FROM bank_accounts ORDER BY id")) if x.get("type")=="depository"],bank[0] if bank else None
def day(value):
    t=datetime.fromisoformat(value.replace("Z","+00:00"))
    if not t.tzinfo: raise ValueError("Shopify timestamp requires offset")
    return t.astimezone(timezone.utc).date().isoformat()
def goals(c,start):
    from customer_accountant import fresh,exists
    if not fresh(c,"shopify") or not exists(c,"shopify_evidence"): return {}
    payouts=[(r[0],json.loads(r[1]),bool(r[2])) for r in c.execute("SELECT id,body,present FROM shopify_evidence WHERE kind='payout'")]
    balance=defaultdict(list);refs=defaultdict(int);banks=defaultdict(list)
    for body, in c.execute("SELECT body FROM shopify_evidence WHERE kind='balance' AND present=1"):
        r=json.loads(body);pid=(r.get("associatedPayout") or {}).get("id")
        if pid: balance[pid].append(r)
    opts,selected=options(c)
    bank=next((x for x in opts if x["id"]==selected),None)
    if bank:
        for body, in c.execute("SELECT body FROM bank_transactions WHERE present=1"):
            r=json.loads(body)
            if r.get("reference") and r.get("account_id")==selected and r.get("pending") is False: banks[r["reference"]].append(r)
    for _,p,present in payouts:
        if present and p.get("externalTraceId"): refs[p["externalTraceId"]]+=1
    result={}
    for id,p,present in payouts:
        if day(p["issuedAt"])<start: continue
        ref=p.get("externalTraceId")
        result[("processor","shopify_settlement",id)]=dict(payout=p,present=present,components=sorted(balance[id],key=lambda r:r["id"]),bank=bank,candidates=sorted(banks[ref],key=lambda r:r["id"]),reference_count=refs[ref])
    return result
def outcome(e):
    from customer_accountant import money,currency
    def fail(reason): return dict(type="exception",reason=reason)
    p=e["payout"]
    if not e["present"]: return fail("shopify_payout_disappeared")
    if p["status"]!="PAID" or p["transactionType"]!="DEPOSIT": return fail("shopify_payout_not_paid_deposit")
    cur=currency(p["net"]["currencyCode"]);net=money(p["net"]["amount"])
    if net<=0: return fail("shopify_nonpositive_payout")
    components=e["components"]
    if not components: return fail("shopify_missing_components")
    gross=fees=component_net=0;types=defaultdict(int)
    for x in components:
        if x["test"] is not False or x["associatedPayout"]["id"]!=p["id"]: return fail("shopify_invalid_component")
        if any(x[k]["currencyCode"]!=cur for k in ("amount","fee","net")): return fail("shopify_mixed_currency")
        a,f,n=(money(x[k]["amount"]) for k in ("amount","fee","net"))
        if a-f!=n: return fail("shopify_component_math_mismatch")
        gross+=a;fees+=f;component_net+=n;types[x["type"]]+=n
    if component_net!=net: return fail("shopify_payout_total_mismatch")
    ref=p.get("externalTraceId")
    if not ref: return fail("shopify_missing_trace")
    if e["reference_count"]!=1: return fail("shopify_duplicate_trace")
    if not e["bank"] or e["bank"].get("currency")!=cur: return fail("shopify_bank_mapping_required")
    candidates=e["candidates"]
    if len(candidates)!=1: return fail("shopify_bank_missing" if not candidates else "shopify_bank_ambiguous")
    t=candidates[0]
    from datetime import date
    delta=(date.fromisoformat(t["date"])-date.fromisoformat(day(p["issuedAt"]))).days
    if t["pending"] is not False or t["currency"]!=cur or t["account_id"]!=e["bank"]["id"] or t["reference"]!=ref or money(t["amount"])!=-net or not -1<=delta<=7:
        return fail("shopify_bank_amount_currency_or_date_mismatch")
    return dict(type="shopify_verified_settlement",currency=cur,payout=p["id"],bank_id=t["id"],gross_cents=gross,fees_cents=fees,net_cents=net,component_count=len(components),by_type=dict(types))
def overview(c):
    from customer_accountant import fresh,permission,digest,encode
    p=permission(c)
    if not p or not p[0] or not fresh(c,"shopify"): return None
    start=c.execute("SELECT start_date FROM customer_settings WHERE singleton=1").fetchone()
    if not start: return None
    goals_now=goals(c,start[0]);totals=defaultdict(lambda:dict(count=0,gross=0,fees=0,net=0));needs=defaultdict(int)
    for k,e in goals_now.items():
        key=digest(list(k));rev=digest(e)
        row=c.execute("SELECT state,detail FROM customer_objectives WHERE id=? AND revision=?",(key,rev)).fetchone()
        if not row: needs["awaiting_review"]+=1;continue
        if row[0]!="verified": needs[row[1] if row[0]=="needs_attention" else "awaiting_review"]+=1;continue
        a=c.execute("SELECT body FROM customer_artifacts WHERE objective_id=? AND revision=? AND verified=1",(key,rev)).fetchone()
        actual=outcome(e)
        if not a or actual["type"]!="shopify_verified_settlement" or a[0]!=encode(actual): needs["verification_required"]+=1;continue
        t=totals[actual["currency"]];t["count"]+=1;t["gross"]+=actual["gross_cents"];t["fees"]+=actual["fees_cents"];t["net"]+=actual["net_cents"]
    return dict(totals=dict(totals),issues=dict(needs),payouts=len(goals_now))

