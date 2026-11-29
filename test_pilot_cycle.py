import csv,os,tempfile,unittest
from pathlib import Path
from unittest.mock import patch
import app,worker,autonomous
from execution import execute,enqueue

class PilotCycle(unittest.TestCase):
    def test_year_with_discrepancies_and_restart(self):
        with tempfile.TemporaryDirectory() as directory:
            root=Path(directory)
            for source in ("shopify","bank"): (root/source).mkdir()
            shop=[]; bank=[]
            for i in range(1,13):
                day=f"2025-{i:02}-01"; ref=f"P{i}"
                # CAD 200 net sale plus 26 tax; CAD 10 refund plus 1.30 tax; fee 5.
                shop += [(f"S{i}",day,"sale","226.00","26.00",""),(f"R{i}",day,"refund","11.30","1.30",""),(f"F{i}",day,"fee","5.00","0",""),(f"P{i}",day,"payout","209.70","0",ref)]
                if i!=12: bank.append((f"B{i}",day,"bank_deposit","209.70","0",ref))
                if i==11: bank.append(("ambiguous",day,"bank_deposit","209.70","0",ref))
            for source,rows in (("shopify",shop+shop[:1]),("bank",bank)):
                with (root/source/"year.csv").open("w",newline="") as f:
                    w=csv.writer(f); w.writerow(["id","date","kind","amount","tax","ref"]); w.writerows(rows)
            with patch.object(app,"DB",str(root/"year.db")),patch.object(worker,"ROOT",root),patch.dict(os.environ,{"SHOPIFY_ACCESS_TOKEN":"","GEMINI_API_KEY":""}):
                autonomous.cycle()
                c=app.db()
                try:
                    self.assertEqual(c.execute("SELECT COUNT(*) FROM events").fetchone()[0],60)
                    self.assertEqual(c.execute("SELECT COUNT(*) FROM actions WHERE state='verified'").fetchone()[0],10)
                    self.assertEqual(dict(c.execute("SELECT account,SUM(cents) FROM journal GROUP BY account")),{"Bank":209700,"Payouts in transit":41940,"Processing fees":6000,"Processor clearing":0,"Revenue":-228000,"Sales tax payable":-29640})
                    self.assertEqual(app.reconcile(c)[1],["P11","P12"])
                    n=c.execute("SELECT COUNT(*) FROM journal").fetchone()[0]
                    key=enqueue(c,{"kind":"transfer","payout":"P1","deposit":"B1"})
                    self.assertEqual(execute(c,key,autonomous.ShadowAdapter(c),lambda b:autonomous.permitted(c,b)),"blocked")
                    self.assertEqual(c.execute("SELECT state FROM actions WHERE id=?",(key,)).fetchone()[0],"blocked")
                    self.assertEqual(c.execute("SELECT COUNT(*) FROM action_history WHERE action_id=? AND to_state='blocked'",(key,)).fetchone()[0],1)
                    with c: c.execute("UPDATE accountant_tasks SET next_at=0")
                finally: c.close()
                autonomous.cycle()
                c=app.db()
                try:
                    self.assertEqual(c.execute("SELECT COUNT(*) FROM journal").fetchone()[0],n)
                    self.assertEqual(c.execute("SELECT COUNT(*) FROM verified_matches").fetchone()[0],10)
                    # New evidence invalidates a prior match; do not silently delete postings.
                    with c: app.ingest(c,"bank",[dict(id="B1-copy",date="2025-01-01",kind="bank_deposit",amount="209.70",tax="0",ref="P1")])
                finally: c.close()
                autonomous.cycle()
                c=app.db()
                try:
                    self.assertEqual(c.execute("SELECT COUNT(*) FROM actions WHERE state='needs_review'").fetchone()[0],1)
                    self.assertEqual(c.execute("SELECT COUNT(*) FROM action_history WHERE to_state='needs_review'").fetchone()[0],1)
                    self.assertEqual(c.execute("SELECT COUNT(*) FROM journal").fetchone()[0],n)
                finally: c.close()
