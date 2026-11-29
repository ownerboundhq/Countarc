"""Read-only Shopify order snapshots, paginated; not journal postings."""
import os,json,re
from connectors import graphql
def shopify_orders():
    shop=os.environ["SHOPIFY_SHOP"]; version=os.environ["SHOPIFY_API_VERSION"]
    if not re.fullmatch(r"[a-zA-Z0-9-]+\.myshopify\.com",shop) or not re.fullmatch(r"\d{4}-\d{2}",version): raise ValueError("Invalid endpoint")
    url=f"https://{shop}/admin/api/{version}/graphql.json"
    query="""query($after:String){orders(first:50,after:$after,sortKey:UPDATED_AT){pageInfo{hasNextPage endCursor} nodes{id updatedAt createdAt displayFinancialStatus totalPriceSet{shopMoney{amount currencyCode}} totalTaxSet{shopMoney{amount currencyCode}}}}}"""
    cursor=None; seen=set()
    while True:
        data=graphql(url,{"X-Shopify-Access-Token":os.environ["SHOPIFY_ACCESS_TOKEN"]},query,{"after":cursor})["orders"]
        yield from data["nodes"]
        if not data["pageInfo"]["hasNextPage"]: break
        cursor=data["pageInfo"]["endCursor"]
        if not cursor or cursor in seen: raise RuntimeError("Invalid pagination")
        seen.add(cursor)
def snapshot(c):
    c.execute("CREATE TABLE IF NOT EXISTS provider_snapshots(provider TEXT,id TEXT,updated TEXT,body TEXT,PRIMARY KEY(provider,id,updated))")
    count=0
    for row in shopify_orders():
        c.execute("INSERT OR IGNORE INTO provider_snapshots VALUES(?,?,?,?)",("shopify",row["id"],row["updatedAt"],json.dumps(row,sort_keys=True)))
        count+=1
    return count
