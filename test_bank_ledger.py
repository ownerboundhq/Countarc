import unittest,time,json
from datetime import date
import test_customer_accountant as base
import customer_connections as cc,customer_accountant as ca,bank_ledger as bl
class BankLedgerTests(unittest.TestCase):
    setUp=base.CustomerAccountantTests.setUp
    seed=base.CustomerAccountantTests.seed
    def prepare(self):
        self.seed(self.a)
        with cc.tenant(self.a) as c:
            with c:
                c.execute("UPDATE accounting_evidence SET body=? WHERE id='cash'",(json.dumps(dict(id="cash",name="Bank",account_type="Bank",currency="CAD",active=True)),))
                c.execute("INSERT INTO accounting_evidence VALUES('account','fees',?,1,'now')",(json.dumps(dict(id="fees",name="Bank fees",account_type="Expense",currency="CAD",active=True)),))
                c.execute("INSERT INTO bank_accounts VALUES('bank',?)",(json.dumps(dict(id="bank",type="depository",currency="CAD")),))
                x=json.loads(c.execute("SELECT body FROM bank_transactions WHERE id='B2'").fetchone()[0]);x["name"]="Monthly bank fee"
                c.execute("UPDATE bank_transactions SET body=? WHERE id='B2'",(json.dumps(x),))
            ca.map_account(c,"bank","cash")
            ca.run(c,as_of=date(2026,1,1))
    def test_expense_policy_and_future_automatic_posting(self):
        self.prepare()
        with cc.tenant(self.a) as c:
            v=bl.summary(c);self.assertEqual((v["entries"],v["classified"],v["suspense"]),(2,0,2))
            self.assertEqual(v["movement"],{"CAD":14000})
            self.assertEqual(v["unclassified"],{"CAD":-14000})
            with self.assertRaises(ValueError): bl.approve(c,"B2","fees",True,False)
            key=bl.approve(c,"B2","fees",True,True)
            ca.run(c,as_of=date(2026,1,1))
            self.assertEqual(bl.summary(c)["expenses"],{"CAD":1025})
            with c:
                x=json.loads(c.execute("SELECT body FROM bank_transactions WHERE id='B2'").fetchone()[0]);x.update(id="future",date="2025-12-31")
                c.execute("INSERT INTO bank_transactions VALUES('future',?,1)",(json.dumps(x),))
            ca.run(c,as_of=date(2026,1,1))
            self.assertEqual(bl.summary(c)["expenses"],{"CAD":2050})
            rows=bl.export_rows(c);self.assertEqual(len(rows),6);self.assertEqual(sum(r[5] for r in rows),0)
            n=c.execute("SELECT COUNT(*) FROM bank_journal").fetchone()[0]
            ca.run(c,as_of=date(2026,1,1))
            self.assertEqual(c.execute("SELECT COUNT(*) FROM bank_journal").fetchone()[0],n)
            bl.revoke(c,key)
            ca.run(c,as_of=date(2026,1,1))
            self.assertEqual(bl.summary(c)["classified"],0)
            self.assertEqual(bl.summary(c)["suspense"],3)
        with cc.tenant(self.b) as c: self.assertEqual(bl.export_rows(c),[])
    def test_changed_amount_removed_and_pending_not_posted(self):
        self.prepare()
        with cc.tenant(self.a) as c:
            bl.approve(c,"B2","fees",True,True);ca.run(c,as_of=date(2026,1,1))
            with c:
                x=json.loads(c.execute("SELECT body FROM bank_transactions WHERE id='B2'").fetchone()[0]);x["amount"]="11.25"
                c.execute("UPDATE bank_transactions SET body=? WHERE id='B2'",(json.dumps(x),))
                c.execute("UPDATE bank_transactions SET present=0 WHERE id='B1'")
            ca.run(c,as_of=date(2026,1,1))
            self.assertEqual(bl.summary(c)["entries"],1)
            self.assertEqual(bl.summary(c)["classified"],0)
            self.assertEqual(bl.summary(c)["movement"],{"CAD":-1125})
            self.assertEqual(len(bl.export_rows(c)),2)
    def test_tampered_journal_excluded_and_escalated(self):
        self.prepare()
        with cc.tenant(self.a) as c:
            key,rev=c.execute("SELECT id,revision FROM customer_objectives WHERE kind='bank_journal' LIMIT 1").fetchone()
            with c: c.execute("UPDATE bank_journal SET cents=cents+1 WHERE objective_id=? AND revision=? AND line=0",(key,rev))
            self.assertEqual(bl.summary(c)["entries"],1)
            ca.run(c,as_of=date(2026,1,1))
            self.assertEqual(c.execute("SELECT state FROM customer_objectives WHERE id=?",(key,)).fetchone()[0],"retry")
            self.assertEqual(bl.summary(c)["entries"],1)
    def test_portal_approval_and_export(self):
        from customer_portal import create_app
        self.prepare()
        client=create_app().test_client()
        with client.session_transaction() as s: s["owner"]=self.a;s["browser"]="test";s["csrf"]="test"
        self.assertEqual(client.post("/expense-policy",data=dict(csrf="test",transaction="B2",expense="fees",confirmed="yes")).status_code,302)
        with cc.tenant(self.a) as c: ca.run(c,as_of=date(2026,1,1))
        result=client.get("/bank-journal.csv")
        self.assertEqual(result.status_code,200);self.assertIn(b"expense:fees",result.data)
        self.assertIn(b"Verified bank bookkeeping",client.get("/").data)
