"""Local operator interface for onboarding, sync and approvals."""
import argparse,os,json
from app import db
from controls import init,decide
from connectors import shopify_probe,wave_probe
from sync import snapshot
def main():
    p=argparse.ArgumentParser(); p.add_argument("action",choices=["onboard","sync","queue","approve","reject","suggest"]); p.add_argument("--provider",choices=["shopify","wave"]); p.add_argument("--id"); p.add_argument("--source"); a=p.parse_args()
    c=db()
    try:
        with c:
            init(c)
            if a.action=="onboard":
                if not a.provider: p.error("--provider required")
                result={"shopify":shopify_probe,"wave":wave_probe}[a.provider]()
                print(json.dumps(result,indent=2))
            elif a.action=="sync": print("Order snapshots read:",snapshot(c))
            elif a.action=="queue": print(json.dumps([dict(r) for r in c.execute("SELECT * FROM proposals WHERE status='pending'")],indent=2))
            elif a.action=="suggest":
                from reasoning import suggest
                print(suggest(c,a.source,a.id))
            else: print(decide(c,a.id,os.environ["COUNTARC_OPERATOR"],a.action=="approve"))
    finally: c.close()
if __name__=="__main__": main()
