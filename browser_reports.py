"""Owner-configured read-only browser report acquisition.

Not a general browser agent: only a verified report page, Export, and CSV.
No credentials, CAPTCHA/MFA bypass, money movement or posting. Browser cookies
are sensitive; keep the dedicated profile on a private encrypted local disk.
"""
import argparse,hashlib,json,os,time,tempfile
from pathlib import Path
from urllib.parse import urlsplit
from contextlib import closing
from playwright.sync_api import sync_playwright

def validate(plan,fixture=False):
    required={"url","company","report","period","signed"}
    if set(plan)!=required or type(plan["signed"]) is not bool: raise ValueError("Invalid report plan")
    for k in required-{"signed"}:
        if not isinstance(plan[k],str) or not plan[k].strip() or len(plan[k])>1024: raise ValueError("Invalid report identity")
    u=urlsplit(plan["url"])
    if u.username or u.password or u.fragment: raise ValueError("Invalid report URL")
    if fixture:
        if u.scheme!="http" or u.hostname!="127.0.0.1": raise ValueError("Test server must be loopback")
    elif u.scheme!="https" or u.port not in (None,443) or not (u.hostname=="waveapps.com" or (u.hostname or "").endswith(".waveapps.com")):
        raise ValueError("Only HTTPS Wave report URLs are supported")
    return plan

def assert_page(page,plan):
    if page.url!=plan["url"]: raise ValueError("Report URL changed: authenticate or inspect configuration")
    for key in ("company","report","period"):
        locator=page.get_by_text(plan[key],exact=True)
        if locator.count()!=1 or not locator.is_visible(): raise ValueError("Report identity not verified: "+key)

def acquire(plan,profile,fixture=False,executable=None):
    validate(plan,fixture)
    with sync_playwright() as p:
        opts={"headless":True,"accept_downloads":True}
        if executable: opts["executable_path"]=executable
        context=p.chromium.launch_persistent_context(str(profile),**opts)
        try:
            page=context.pages[0] if context.pages else context.new_page()
            page.goto(plan["url"],wait_until="domcontentloaded",timeout=30000)
            # Wait for the expected report, rather than a fixed sleep.
            page.get_by_text(plan["report"],exact=True).wait_for(state="visible",timeout=15000)
            assert_page(page,plan)
            export=page.get_by_role("button",name="Export",exact=True)
            if export.count()!=1 or not export.is_visible(): raise ValueError("Export control not verified")
            export.click(timeout=5000)
            assert_page(page,plan)
            choices=[page.get_by_role(role,name="CSV",exact=True) for role in ("button","menuitem","link")]
            candidates=[x for x in choices if x.count()==1 and x.is_visible()]
            if len(candidates)!=1: raise ValueError("CSV export control not verified")
            with page.expect_download(timeout=30000) as event:
                candidates[0].click(timeout=5000)
            download=event.value
            if not download.suggested_filename.lower().endswith(".csv"): raise ValueError("Expected CSV download")
            # Prevent unexpected external downloads from being imported.
            source=urlsplit(download.url.removeprefix("blob:"))
            expected=urlsplit(plan["url"])
            if (source.scheme,source.netloc)!=(expected.scheme,expected.netloc): raise ValueError("Unexpected download origin")
            assert_page(page,plan)
            path=Path(download.path())
            if not 0<path.stat().st_size<=8_000_000: raise ValueError("Download size outside supported limits")
            return path.read_bytes()
        finally: context.close()

def init(c):
    c.execute("""CREATE TABLE IF NOT EXISTS browser_report_job(
      key TEXT PRIMARY KEY, state TEXT NOT NULL, attempts INTEGER NOT NULL,
      next_at REAL NOT NULL, digest TEXT, detail TEXT NOT NULL, updated REAL NOT NULL)""")
    c.execute("""CREATE TABLE IF NOT EXISTS browser_report_history(
      id INTEGER PRIMARY KEY, key TEXT, state TEXT, digest TEXT, at REAL)""")
    c.commit()
def tick(c,plan,fetch,now=None):
    import customer_accountant as ca
    import file_imports as fi
    p=ca.permission(c)
    if not p or not p[0]: return "paused"
    init(c);now=time.time() if now is None else now
    key=hashlib.sha256(json.dumps(plan,sort_keys=True).encode()).hexdigest()
    old=c.execute("SELECT state,attempts,next_at,digest FROM browser_report_job WHERE key=?",(key,)).fetchone()
    if old and old[0]=="needs_attention": return "needs_attention"
    if old and old[2]>now: return old[0]
    # Browser actions are read-only. Crash recovery can safely repeat retrieval.
    attempts=(old[1] if old else 0)+1
    with c:
        c.execute("INSERT OR REPLACE INTO browser_report_job VALUES(?,?,?,?,?,?,?)",(key,"retrieving",attempts,now+120,old[3] if old else None,"Retrieving authorized report",now))
    digest=None
    try:
        raw=fetch()
        digest=hashlib.sha256(raw).hexdigest()
        # Parsing verifies supported format before the active accounting source changes.
        fi.upload(c,"wave",raw,True,plan["signed"])
        ca.run(c)
        state="imported";detail="Source imported and accountant cycle executed";next_at=now+86400;attempts=0
    except (ValueError,KeyError,UnicodeError,ArithmeticError):
        state="needs_attention";detail="Report identity or source format needs review";next_at=0
    except Exception as exc:
        state="needs_attention" if attempts>=3 else "retry"
        detail="Browser or accounting execution failed: "+type(exc).__name__;next_at=now+min(3600,60*2**attempts)
    with c:
        c.execute("UPDATE browser_report_job SET state=?,attempts=?,next_at=?,digest=?,detail=?,updated=? WHERE key=?",(state,attempts,next_at,digest,detail,now,key))
        c.execute("INSERT INTO browser_report_history(key,state,digest,at) VALUES(?,?,?,?)",(key,state,digest,now))
    return state

def private_path(path):
    path=Path(path).expanduser().resolve()
    path.mkdir(mode=0o700,parents=True,exist_ok=True)
    if path.stat().st_mode&0o077: raise ValueError("Private directory permissions required (0700)")
    return path
def main():
    import customer_connections as cc
    from local_files import OWNER
    parser=argparse.ArgumentParser(description=__doc__)
    parser.add_argument("mode",choices=["login","once","watch","reset"])
    parser.add_argument("--plan",required=True)
    args=parser.parse_args()
    plan_path=Path(args.plan).expanduser().resolve()
    if plan_path.stat().st_mode&0o077: raise ValueError("Plan must be private (0600)")
    plan=validate(json.loads(plan_path.read_text()))
    root=private_path(os.getenv("COUNTARC_FILE_DATA",str(Path.home()/".countarc-files")))
    os.environ["COUNTARC_CUSTOMER_DATA"]=str(root)
    profile=private_path(root/"wave-browser")
    if args.mode=="login":
        # Owner completes authentication and MFA directly in the dedicated browser.
        with sync_playwright() as p:
            ctx=p.chromium.launch_persistent_context(str(profile),headless=False)
            try:
                page=ctx.pages[0] if ctx.pages else ctx.new_page()
                page.goto(plan["url"])
                input("Sign in, select the confirmed company/report/period, then press Enter here. ")
                assert_page(page,plan)
            finally: ctx.close()
        return
    if args.mode=="reset":
        with cc.lock(OWNER),closing(cc.tenant(OWNER)) as c:
            init(c)
            key=hashlib.sha256(json.dumps(plan,sort_keys=True).encode()).hexdigest()
            with c: c.execute("DELETE FROM browser_report_job WHERE key=?",(key,))
        return
    while True:
        # Single local worker/tenant lock prevents concurrent report import or token work.
        with cc.lock(OWNER),closing(cc.tenant(OWNER)) as c:
            state=tick(c,plan,lambda:acquire(plan,profile))
        print("Browser report:",state,flush=True)
        if args.mode=="once": break
        time.sleep(60)
if __name__=="__main__": main()
