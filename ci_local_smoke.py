"""Black-box local file accountant smoke test, including persistent restart."""
import subprocess,http.cookiejar,urllib.request,urllib.parse,re,time,json
from test_file_imports import WAVE,SHOP,OFX
BASE="http://127.0.0.1:8082"
def cmd(*args): return subprocess.check_output(["docker","compose","--profile","local",*args],text=True,stderr=subprocess.STDOUT)
def open_workspace():
    for i in range(60):
        try:
            logs=cmd("logs","--no-color","accountant")
            key=re.findall(r"Access key: ([A-Za-z0-9_-]+)",logs)[-1]
            opener=urllib.request.build_opener(urllib.request.HTTPCookieProcessor(http.cookiejar.CookieJar()))
            page=opener.open(BASE,timeout=3).read().decode()
            token=re.search(r'name=csrf value="([^"]+)"',page).group(1)
            page=opener.open(BASE+"/login",urllib.parse.urlencode(dict(csrf=token,password=key)).encode(),timeout=5).read().decode()
            token=re.search(r'name=csrf value="([^"]+)"',page).group(1)
            return opener,token
        except (OSError,IndexError,AttributeError):
            if i==59: raise
            time.sleep(1)
def post(opener,route,fields):
    return opener.open(BASE+route,urllib.parse.urlencode(fields).encode(),timeout=10).read().decode()
def upload(opener,token,source,raw):
    boundary="CountarcSyntheticFixtureBoundary"
    parts=[]
    for k,v in dict(csrf=token,source=source,confirmed="yes").items():
        parts.append(("--"+boundary+'\r\nContent-Disposition: form-data; name="'+k+'"\r\n\r\n'+v+'\r\n').encode())
    parts.append(("--"+boundary+'\r\nContent-Disposition: form-data; name="file"; filename="sample.csv"\r\nContent-Type: application/octet-stream\r\n\r\n').encode()+raw+b"\r\n")
    data=b"".join(parts)+("--"+boundary+"--\r\n").encode()
    req=urllib.request.Request(BASE+"/import",data=data,headers={"Content-Type":"multipart/form-data; boundary="+boundary})
    return opener.open(req,timeout=20).read().decode()
def reports(opener): return json.loads(opener.open(BASE+"/workpapers.json",timeout=10).read())
opener,token=open_workspace()
post(opener,"/activate",dict(csrf=token,active="yes"))
upload(opener,token,"wave",WAVE)
upload(opener,token,"shopify",SHOP)
page=upload(opener,token,"bank",OFX)
source=re.search(r'name=source value="(bank:[a-f0-9]+)"',page).group(1)
import hashlib
account=hashlib.sha256(b"100").hexdigest()
post(opener,"/map",dict(csrf=token,source=source,account=account))
jan,feb=reports(opener)
assert jan["profit"]==9500 and jan["bank_checks"][0]["unique_candidates"]==3
assert feb["profit"]==-1000 and feb["bank_checks"][0]["difference"]==-1000
assert jan["shopify"]["CAD"]["orders"]==1 and not jan["final_close"]
cmd("restart","accountant")
opener,token=open_workspace()
after=reports(opener)
assert after==[jan,feb], "Persistent workpapers changed after restart"
print("Local accountant HTTP smoke: direct imports, exact calculations, bank candidates, and persistent restart verified.")
