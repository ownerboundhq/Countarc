"""Read-only Shopify Payments payout sync into the local shadow ledger.
Official schema: https://shopify.dev/docs/api/admin-graphql/latest/objects/ShopifyPaymentsPayout
Requires explicit source/cutover config. Never writes to Shopify or Wave.
"""
import os,re,json
from datetime import date,datetime,timezone
from zoneinfo import ZoneInfo
from connectors import graphql
from app import ingest,cents

PREFIX="gid://shopify/ShopifyPaymentsPayout/"
QUERY="""query($after:String){shopifyPaymentsAccount{payouts(first:50,after:$after){pageInfo{hasNextPage endCursor} nodes{id issuedAt net{amount currencyCode} status transactionType externalTraceId}}}}"""

def config():
    if os.getenv("COUNTARC_SHOPIFY_PAYOUT_SYNC")!="yes": raise RuntimeError("Payout sync not authorized")
    shop=os.environ["SHOPIFY_SHOP"]; version=os.environ["SHOPIFY_API_VERSION"]
    if not re.fullmatch(r"[a-zA-Z0-9-]+\.myshopify\.com",shop) or not re.fullmatch(r"\d{4}-\d{2}",version): raise ValueError("Invalid Shopify endpoint")
    cutoff=date.fromisoformat(os.environ["COUNTARC_SHOPIFY_PAYOUT_FROM"]).isoformat()
    zone=os.environ["COUNTARC_TIMEZONE"]; ZoneInfo(zone)
    return shop.lower(),version,cutoff,zone

def fetch(shop,version):
    url=f"https://{shop}/admin/api/{version}/graphql.json"; cursor=None; seen=set()
    for _ in range(500):
        page=graphql(url,{"X-Shopify-Access-Token":os.environ["SHOPIFY_ACCESS_TOKEN"]},QUERY,{"after":cursor})["shopifyPaymentsAccount"]["payouts"]
        yield from page["nodes"]
        if not page["pageInfo"]["hasNextPage"]: return
        cursor=page["pageInfo"]["endCursor"]
        if not cursor or cursor in seen: raise RuntimeError("Invalid payout pagination")
        seen.add(cursor)
    raise RuntimeError("Payout pagination limit exceeded; no partial sync committed")

def sync(c):
    shop,version,cutoff,zone=config()
    # Fetch complete bounded snapshot before starting a database write transaction.
    incoming=list(fetch(shop,version))
    now=datetime.now(timezone.utc).isoformat()
    c.execute("CREATE TABLE IF NOT EXISTS payout_sync_config(singleton INTEGER PRIMARY KEY CHECK(singleton=1),shop TEXT,cutoff TEXT,zone TEXT)")
    c.execute("CREATE TABLE IF NOT EXISTS provider_payouts(id TEXT PRIMARY KEY,body TEXT,status TEXT,reason TEXT,checked_at TEXT)")
    c.commit()
    c.execute("BEGIN IMMEDIATE")
    try:
        old=c.execute("SELECT shop,cutoff,zone FROM payout_sync_config WHERE singleton=1").fetchone()
        if old and tuple(old)!=(shop,cutoff,zone): raise ValueError("Payout source configuration changed; review required")
        if c.execute("SELECT 1 FROM events WHERE source='shopify' AND kind='payout' AND date>=? AND id NOT LIKE ? LIMIT 1",(cutoff,PREFIX+"%")).fetchone(): raise ValueError("Existing CSV payouts overlap live payout cutover")
        c.execute("INSERT OR IGNORE INTO payout_sync_config VALUES(1,?,?,?)",(shop,cutoff,zone))
        seen=set(); accepted=review=0
        for row in incoming:
            pid=row["id"]
            if not isinstance(pid,str) or not re.fullmatch(re.escape(PREFIX)+r"[0-9]+",pid) or pid in seen: raise ValueError("Invalid or repeated provider payout ID")
            seen.add(pid)
            dt=datetime.fromisoformat(row["issuedAt"].replace("Z","+00:00"))
            if dt.tzinfo is None: raise ValueError("Payout timestamp lacks offset")
            day=dt.astimezone(ZoneInfo(zone)).date().isoformat()
            if day<cutoff: continue
            reason=""; net=row["net"]; ref=row.get("externalTraceId") or ""
            if not isinstance(ref,str): raise ValueError("Invalid trace ID")
            if row["status"]!="PAID": reason="Payout not confirmed paid by provider"
            elif row["transactionType"]!="DEPOSIT": reason="Unsupported payout direction"
            elif net["currencyCode"]!="CAD": reason="Non-CAD payout"
            elif cents(net["amount"])<=0: reason="Nonpositive payout"
            old_event=c.execute("SELECT date,kind,amount,tax,ref FROM events WHERE source='shopify' AND id=?",(pid,)).fetchone()
            if not reason:
                amount=cents(net["amount"])
                if old_event and tuple(old_event)!=(day,"payout",amount,0,ref): reason="Provider evidence changed; correction requires review"
            if reason:
                review+=1
            else:
                ingest(c,"shopify",[dict(id=pid,date=day,kind="payout",amount=net["amount"],tax="0",ref=ref)],provider=True)
                accepted+=1
            c.execute("INSERT OR REPLACE INTO provider_payouts VALUES(?,?,?,?,?)",(pid,json.dumps(row,sort_keys=True),"review" if reason else "accepted",reason,now))
        # A previously seen payout disappearing from a complete fetch is not authoritative deletion.
        for (pid,) in c.execute("SELECT id FROM provider_payouts").fetchall():
            if pid not in seen:
                c.execute("UPDATE provider_payouts SET status='review',reason='Previously seen payout missing from fetch',checked_at=? WHERE id=?",(now,pid)); review+=1
        c.commit()
        return {"accepted":accepted,"needs_review":review,"read":len(incoming)}
    except BaseException:
        c.rollback()
        raise
