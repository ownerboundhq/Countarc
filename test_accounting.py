import unittest, sqlite3, tempfile, os
import app
class Accounting(unittest.TestCase):
    def test_balances(self):
        for kind in ("sale","refund","fee","payout"):
            self.assertEqual(sum(v for _,v in app.entries(kind,1000,0)),0)
    def test_import(self):
        with tempfile.TemporaryDirectory() as d:
            app.DB=os.path.join(d,"test.db")
            c=app.db()
            row=dict(id="1",date="2026-01-01",kind="payout",amount="10.00",tax="0",ref="P1")
            with c:
                app.ingest(c,"shopify",[row,row])
                app.ingest(c,"bank",[dict(row,kind="bank_deposit")])
            self.assertEqual(c.execute("SELECT COUNT(*) FROM journal").fetchone()[0],2)
            self.assertEqual(app.reconcile(c),([("1","1")],[],[]))
            c.close()
if __name__=="__main__": unittest.main()
