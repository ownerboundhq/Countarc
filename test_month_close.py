import unittest,json,io
from datetime import date
import test_customer_connections as base
import customer_connections as cc,customer_accountant as ca,month_close as mc
ACCOUNTS=b"""account_id,name,type,opening,closing,bank_opening,bank_closing
cash,Cash,asset,1000,1350,1000,1350
inventory,Inventory,asset,500,300,,
equity,Equity,equity,-1500,-1500,,
sales,Sales,income,0,-500,,
cost,Cost of goods,expense,0,200,,
fees,Fees,expense,0,150,,
"""
# Independent expected: 500 sale, 200 cost, 150 fees, net 150.
LEDGER=b"""entry_id,date,account_id,debit,credit
sale,2025-01-04,cash,500,0
sale,2025-01-04,sales,0,500
cost,2025-01-04,cost,200,0
cost,2025-01-04,inventory,0,200
fee,2025-01-20,fees,150,0
fee,2025-01-20,cash,0,150
"""
class MonthCloseTests(unittest.TestCase):
    setUp=base.Connections.setUp
    def test_close_without_connected_provider_and_revisions(self):
        with cc.tenant(self.a) as c:
            ca.configure(c,True)
            mc.upload(c,"2025-01","CAD",ACCOUNTS,LEDGER,True)
            self.assertEqual(mc.reports(c)[0]["status"],"awaiting_accountant")
            ca.run(c,as_of=date(2025,2,1))
            r=mc.reports(c)[0]
            self.assertEqual(r["status"],"source_balances_agree")
            self.assertEqual((r["income"],r["expense"],r["profit"],r["assets"],r["equity_including_cumulative_earnings"]),(50000,35000,15000,165000,165000))
            self.assertFalse(r["final_close"]);self.assertFalse(r["transaction_reconciliation_verified"])
            # Later amended export has a missing bank statement balance.
            mc.upload(c,"2025-01","CAD",ACCOUNTS.replace(b"1000,1350,1000,1350",b"1000,1350,1000,1300"),LEDGER,True)
            self.assertEqual(mc.reports(c)[0]["status"],"awaiting_accountant")
            ca.run(c,as_of=date(2025,2,1))
            self.assertEqual(mc.reports(c)[0]["issues"],[dict(code="bank_closing_difference",account="cash",difference=5000)])
            self.assertEqual(c.execute("SELECT COUNT(*) FROM close_imports").fetchone()[0],2)
            mc.upload(c,"2025-01","CAD",ACCOUNTS,LEDGER,True);ca.run(c,as_of=date(2025,2,1))
            self.assertEqual(mc.reports(c)[0]["status"],"source_balances_agree")
        with cc.tenant(self.b) as c: self.assertEqual(mc.reports(c),[])
    def test_unbalanced_journal_and_wrong_trial_balance(self):
        e=mc.normalized("2025-01","CAD",ACCOUNTS,LEDGER.replace(b"cash,0,150",b"cash,0,140"),True)
        r=mc.result(e)
        self.assertEqual(r["status"],"exceptions_found")
        self.assertEqual({i["code"] for i in r["issues"]},{"invalid_journal_entry","ledger_to_trial_balance_difference","balance_sheet_equation_difference"})
        self.assertFalse(r["final_close"])
    def test_validation_and_nominal_opening_balances(self):
        with self.assertRaises(ValueError): mc.normalized("2025-01","CAD",ACCOUNTS,LEDGER,False)
        with self.assertRaises(ValueError): mc.normalized("2025-01","CAD",ACCOUNTS,LEDGER.replace(b"2025-01-04",b"2025-02-04"),True)
        # Earlier YTD sales 1000, earlier YTD expense 600, opening equity reduced accordingly.
        ac=ACCOUNTS.replace(b"equity,-1500,-1500",b"equity,-1100,-1100").replace(b"income,0,-500",b"income,-1000,-1500").replace(b"expense,0,200",b"expense,600,800")
        r=mc.result(mc.normalized("2025-01","CAD",ac,LEDGER,True))
        self.assertEqual(r["profit"],15000)
        self.assertEqual(r["status"],"source_balances_agree")
    def test_portal_import_and_download(self):
        import customer_portal
        with cc.tenant(self.a) as c: ca.configure(c,True)
        client=customer_portal.create_app().test_client()
        with client.session_transaction() as s: s["owner"]=self.a;s["csrf"]="csrf"
        data=dict(csrf="csrf",month="2025-01",confirmed="yes",accounts=(io.BytesIO(ACCOUNTS),"accounts.csv"),ledger=(io.BytesIO(LEDGER),"ledger.csv"))
        self.assertEqual(client.post("/close/import",data=data).status_code,302)
        self.assertEqual(client.get("/close/2025-01.json").status_code,404)
        with cc.tenant(self.a) as c: ca.run(c,as_of=date(2025,2,1))
        self.assertEqual(client.get("/close/2025-01.json").json["profit"],15000)
        self.assertIn(b"source balances agree",client.get("/advanced").data)
        with client.session_transaction() as s: s["owner"]=self.b
        self.assertEqual(client.get("/close/2025-01.json").status_code,404)

