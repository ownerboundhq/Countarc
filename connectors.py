"""Read-only API transport. Credentials supplied locally; no write operations."""
import os,json,re,urllib.request
def graphql(url,headers,query,variables=None):
    req=urllib.request.Request(url,data=json.dumps({"query":query,"variables":variables or {}}).encode(),headers={"Content-Type":"application/json",**headers},method="POST")
    with urllib.request.urlopen(req,timeout=30) as response: data=json.load(response)
    if data.get("errors"): raise RuntimeError("Provider returned GraphQL errors")
    return data["data"]
def shopify_probe():
    shop=os.environ["SHOPIFY_SHOP"]
    if not re.fullmatch(r"[a-zA-Z0-9-]+\.myshopify\.com",shop): raise ValueError("Invalid Shopify hostname")
    version=os.environ["SHOPIFY_API_VERSION"]
    if not re.fullmatch(r"\d{4}-\d{2}",version): raise ValueError("Invalid API version")
    return graphql(f"https://{shop}/admin/api/{version}/graphql.json",{"X-Shopify-Access-Token":os.environ["SHOPIFY_ACCESS_TOKEN"]},"query { shop { name currencyCode } }")
def wave_probe():
    return graphql("https://gql.waveapps.com/graphql/public",{"Authorization":"Bearer "+os.environ["WAVE_ACCESS_TOKEN"]},"query { businesses(page: 1, pageSize: 10) { edges { node { id name } } } }")
if __name__=="__main__":
    import sys
    print(json.dumps({"shopify":shopify_probe,"wave":wave_probe}[sys.argv[1]](),indent=2))
