"""Black-box HTTP smoke test against the actual container, not Flask test client."""
import http.cookiejar,time,urllib.request,urllib.parse,re
base="http://127.0.0.1:8081"
opener=urllib.request.build_opener(urllib.request.HTTPCookieProcessor(http.cookiejar.CookieJar()))
for attempt in range(60):
    try:
        with opener.open(base+"/",timeout=3) as r: html=r.read().decode()
        break
    except OSError:
        if attempt==59: raise
        time.sleep(1)
assert "Offline product demonstration" in html
assert "11 verified payouts" in html, "Expected 11 initially verified payouts"
assert "shopify bank missing" in html
token=re.search(r'name="csrf" value="([^"]+)"',html).group(1)
data=urllib.parse.urlencode({"csrf":token}).encode()
with opener.open(base+"/demo/repair",data=data,timeout=10) as r: repaired=r.read().decode()
assert "12 verified payouts" in repaired
assert "Missing deposit evidence has arrived" in repaired
assert "shopify bank missing" not in repaired
with opener.open(base+"/bank-journal.csv",timeout=5) as r:
    import csv,io
    rows=list(csv.DictReader(io.StringIO(r.read().decode())))
assert len(rows)==48
assert sum(int(row["cents"]) for row in rows)==0
assert sum(int(row["cents"]) for row in rows if row["account"]=="expense:202")==30000
print("HTTP smoke: verified 12 payouts after missing deposit, 24 balanced journal entries, CAD 300 expense total.")
