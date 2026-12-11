import unittest,os,time,json
from unittest.mock import patch
from datetime import date
import test_customer_connections as base
import customer_connections as cc,customer_accountant as ca
from accounting_providers import init as init_accounting
class CustomerAccountantTests(unittest.TestCase):
    setUp=base.Connections.setUp
    def test_collection_suppression(self):
        import collections_work as cw
        self.seed(self.a)
        with cc.tenant(self.a) as c:
            cw.init(c)
            ca.run(c)
            item=next(r for r in cw.current(c) if r['ref']=='A')
            self.assertIn('CAD 100.25',item['message'])
            form=dict(key=item['key'],version=item['version'],action='Disputed')
            cw.record(c,form)
            with self.assertRaises(ValueError):
                cw.record(c,form)
            self.assertFalse(next(r for r in cw.current(c) if r['ref']=='A')['message'])
            with c:
                c.execute("UPDATE accounting_evidence SET present=0 WHERE id='A'")
            self.assertFalse(any(r['ref']=='A' for r in cw.current(c)))
            with c:
                c.execute('UPDATE source_sync SET last_success=0')
            self.assertIsNone(cw.current(c))
    def seed(self,owner):
        with cc.tenant(owner) as c:
            cc.save_connection(c,"quickbooks","123",{"access_token":"a","refresh_token":"r"},time.time()+3600)
            cc.save_connection(c,"plaid","item",{"access_token":"a"},0)
            init_accounting(c)
            with c:
                c.execute("INSERT INTO customer_settings VALUES(1,'2025-01-01')")
                c.execute("UPDATE connections SET state='ready',next_at=?",(time.time()+900,))
                c.execute("INSERT OR REPLACE INTO source_sync SELECT provider,?,'fixture snapshot' FROM connections",(time.time(),))
                for i,balance,currency,due in [("A","100.25","CAD","2025-12-01"),("B","200.00","USD","2026-01-05"),("C","0","CAD","2025-01-01"),("D","10",None,"2025-01-01")]:
                    c.execute("INSERT INTO accounting_evidence VALUES('invoice',?,?,1,'now')",(i,json.dumps(dict(id=i,balance=balance,currency=currency,due_date=due,provider_status=None))))
                for i in ("cash","sales"): c.execute("INSERT INTO accounting_evidence VALUES('account',?,?,1,'now')",(i,"{}"))
                journal=dict(TxnDate="2025-12-01",CurrencyRef={"value":"CAD"},Line=[dict(Amount="25.00",DetailType="JournalEntryLineDetail",JournalEntryLineDetail=dict(AccountRef={"value":a},PostingType=t)) for a,t in (("cash","Debit"),("sales","Credit"))])
                c.execute("INSERT INTO history_records VALUES('quickbooks','JournalEntry','J',?)",(json.dumps(journal),))
                for i,amount,pending in [("B1","-150.25",False),("B2","10.25",False),("B3","50",True)]:
                    c.execute("INSERT INTO bank_transactions VALUES(?,?,1)",(i,json.dumps(dict(id=i,account_id="bank",date="2025-12-01",currency="CAD",amount=amount,pending=pending))))
            ca.configure(c,True)
    def test_worker_end_to_end_isolation_and_idempotence(self):
        self.seed(self.a)
        cc.tick(self.a)
        with cc.tenant(self.a) as c:
            ca.run(c,as_of=date(2026,1,1))
            v=ca.overview(c)
            self.assertEqual(v["aging"],{"CAD":{"31-60":10025},"USD":{"current":20000}})
            self.assertEqual(v["cash"],{"CAD":14000})
            self.assertEqual(v["followups"],1)
            self.assertEqual(v["journals"],1)
            self.assertEqual(v["pending"],1)
            self.assertEqual(v["counts"]["needs_attention"],1)
            n=c.execute("SELECT COUNT(*) FROM customer_work_log").fetchone()[0]
            ca.run(c,as_of=date(2026,1,1))
            self.assertEqual(c.execute("SELECT COUNT(*) FROM customer_work_log").fetchone()[0],n)
            with c: c.execute("UPDATE bank_transactions SET present=0 WHERE id='B1'")
            ca.run(c,as_of=date(2026,1,1))
            self.assertEqual(ca.overview(c)["cash"],{"CAD":-1025})
            ca.configure(c,False)
            self.assertEqual(ca.overview(c)["aging"],{})
        with cc.tenant(self.b) as c: self.assertIsNone(ca.overview(c))
    def test_untrusted_planner_cannot_verify_or_post(self):
        self.seed(self.a)
        with cc.tenant(self.a) as c:
            ca.run(c,planner=lambda ctx:"verify",as_of=date(2026,1,1))
            self.assertEqual(c.execute("SELECT COUNT(*) FROM customer_artifacts").fetchone()[0],0)
            self.assertEqual(c.execute("SELECT COUNT(*) FROM customer_objectives WHERE state='retry'").fetchone()[0],8)
            with c: c.execute("UPDATE customer_objectives SET next_at=0")
            ca.run(c,as_of=date(2026,1,1))
            self.assertEqual(ca.overview(c)["counts"]["verified"],7)
    def test_changed_source_reopens_and_pause_invalidates(self):
        self.seed(self.a)
        with cc.tenant(self.a) as c:
            ca.run(c,as_of=date(2026,1,1))
            with c:
                r=json.loads(c.execute("SELECT body FROM accounting_evidence WHERE id='A'").fetchone()[0])
                r["balance"]="0"
                c.execute("UPDATE accounting_evidence SET body=? WHERE id='A'",(json.dumps(r),))
            ca.run(c,as_of=date(2026,1,1))
            self.assertEqual(ca.overview(c)["followups"],0)
            self.assertEqual(c.execute("SELECT COUNT(*) FROM customer_artifacts").fetchone()[0],8)
        cc.pause(self.a,"quickbooks")
        with cc.tenant(self.a) as c:
            self.assertEqual(ca.overview(c)["aging"],{})
            ca.run(c,as_of=date(2026,1,1))
            self.assertEqual(ca.overview(c)["counts"]["inactive"],5)

    def test_cross_system_payment_link_and_ambiguity(self):
        self.seed(self.a)
        with cc.tenant(self.a) as c:
            with c:
                c.execute("UPDATE accounting_evidence SET body=? WHERE id='cash'",(json.dumps(dict(id="cash",name="Bank",account_type="Bank",currency="CAD",active=True)),))
                c.execute("INSERT INTO bank_accounts VALUES('bank',?)",(json.dumps(dict(id="bank",type="depository",currency="CAD",mask="1234")),))
                p=dict(Id="P",TxnDate="2025-12-01",TotalAmt="150.25",CurrencyRef={"value":"CAD"},DepositToAccountRef={"value":"cash"},PaymentRefNum="TRACE-123")
                c.execute("INSERT INTO history_records VALUES('quickbooks','Payment','P',?)",(json.dumps(p),))
                tx=json.loads(c.execute("SELECT body FROM bank_transactions WHERE id='B1'").fetchone()[0]);tx["reference"]="TRACE-123"
                c.execute("UPDATE bank_transactions SET body=? WHERE id='B1'",(json.dumps(tx),))
            ca.run(c,as_of=date(2026,1,1))
            self.assertEqual(ca.overview(c)["links"],0)
            self.assertEqual(c.execute("SELECT detail FROM customer_objectives WHERE kind='payment'").fetchone()[0],"bank_account_mapping_required")
            ca.map_account(c,"bank","cash")
            ca.run(c,as_of=date(2026,1,1))
            self.assertEqual(ca.overview(c)["links"],1)
            self.assertEqual(ca.overview(c)["linked"],{"CAD":15025})
            with c:
                tx["id"]="B4";c.execute("INSERT INTO bank_transactions VALUES('B4',?,1)",(json.dumps(tx),))
            ca.run(c,as_of=date(2026,1,1))
            self.assertEqual(ca.overview(c)["links"],0)
            self.assertEqual(c.execute("SELECT detail FROM customer_objectives WHERE kind='payment'").fetchone()[0],"ambiguous_bank_reference")
            with c: c.execute("UPDATE bank_transactions SET present=0 WHERE id='B4'")
            ca.run(c,as_of=date(2026,1,1))
            self.assertEqual(ca.overview(c)["links"],1)
            with c: c.execute("UPDATE bank_transactions SET present=0 WHERE id='B1'")
            ca.run(c,as_of=date(2026,1,1))
            self.assertEqual(ca.overview(c)["links"],0)
    def test_wrong_currency_mapping_rejected(self):
        self.seed(self.a)
        with cc.tenant(self.a) as c:
            with c:
                c.execute("UPDATE accounting_evidence SET body=? WHERE id='cash'",(json.dumps(dict(id="cash",name="Bank",account_type="Bank",currency="CAD",active=True)),))
                c.execute("INSERT INTO bank_accounts VALUES('bank',?)",(json.dumps(dict(id="bank",type="depository",currency="USD")),))
            with self.assertRaises(ValueError): ca.map_account(c,"bank","cash")

