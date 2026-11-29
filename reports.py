"""Period-scoped shadow ledger reporting; never labels partial data official books."""
import calendar, json, sys
from app import db
def monthly(c,year,month):
    start=f"{year:04d}-{month:02d}-01"
    end=f"{year:04d}-{month:02d}-{calendar.monthrange(year,month)[1]:02d}"
    args=(start,end)
    balances={r[0]:r[1] for r in c.execute("SELECT j.account,SUM(j.cents) FROM journal j JOIN events e ON j.source=e.source AND j.id=e.id WHERE e.date BETWEEN ? AND ? GROUP BY j.account",args)}
    exceptions=[dict(r) for r in c.execute("SELECT x.* FROM exceptions x JOIN events e ON x.source=e.source AND x.id=e.id WHERE e.date BETWEEN ? AND ?",args)]
    from app import reconcile
    matches,unmatched,bank=reconcile(c)
    period_ids={(r[0],r[1]) for r in c.execute("SELECT source,id FROM events WHERE date BETWEEN ? AND ?",args)}
    return dict(period=[start,end],currency="CAD",unit="cents",shadow_ledger=True,balances=balances,balanced=sum(balances.values())==0,exceptions=exceptions,matched_payouts=[p for p in matches if ("shopify",p[0]) in period_ids],unmatched_payouts=[p for p in unmatched if ("shopify",p) in period_ids],unmatched_bank=[p for p in bank if ("bank",p) in period_ids],revenue=-balances.get("Revenue",0),processing_fees=balances.get("Processing fees",0),sales_tax_net=-balances.get("Sales tax payable",0),complete_financial_statements=False)
if __name__=="__main__":
    c=db()
    try: print(json.dumps(monthly(c,int(sys.argv[1]),int(sys.argv[2])),indent=2))
    finally: c.close()
