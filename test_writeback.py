import unittest,json,time,os
from datetime import date
from unittest.mock import patch
import test_bank_ledger as base
import customer_connections as cc,customer_accountant as ca,bank_ledger as bl,writeback as wb
class FakeProvider:
    def __init__(self): self.rows=[];self.calls=0;self.lose=False;self.corrupt=False
    def query_day(self,day): return [r for r in self.rows if r["TxnDate"]==day]
    def create(self,key,body):
        self.calls+=1;r=dict(body,Id=str(self.calls));self.rows.append(r)
        if self.lose: raise TimeoutError()
        return r
    def read(self,id):
        r=next(x for x in self.rows if x["Id"]==id)
        return dict(r,PrivateNote="wrong") if self.corrupt else r
class WriteBackTests(unittest.TestCase):
    setUp=base.BankLedgerTests.setUp
    seed=base.BankLedgerTests.seed
    def prepare(self):
        self.seed(self.a)
        self.env=patch.dict(os.environ,dict(COUNTARC_QBO_SANDBOX_WRITE="yes",COUNTARC_QBO_WRITE_REALM="123",QBO_ENVIRONMENT="sandbox"))
        self.env.start();self.addCleanup(self.env.stop)
        with cc.tenant(self.a) as c:
            with c:
                c.execute("UPDATE accounting_evidence SET id='101',body=? WHERE id='cash'",(json.dumps(dict(id="101",name="Bank",account_type="Bank",currency="CAD",active=True)),))
                c.execute("INSERT INTO accounting_evidence VALUES('account','202',?,1,'now')",(json.dumps(dict(id="202",name="Fees",account_type="Expense",currency="CAD",active=True)),))
                c.execute("INSERT INTO bank_accounts VALUES('bank',?)",(json.dumps(dict(id="bank",type="depository",currency="CAD")),))
                x=json.loads(c.execute("SELECT body FROM bank_transactions WHERE id='B2'").fetchone()[0]);x["name"]="Fee"
                c.execute("UPDATE bank_transactions SET body=? WHERE id='B2'",(json.dumps(x),))
            ca.map_account(c,"bank","101");ca.run(c,as_of=date(2026,1,1))
            bl.approve(c,"B2","202",False,True);ca.run(c,as_of=date(2026,1,1))
        self.fake=FakeProvider()
    def approve(self,c):
        p=wb.candidates(c)[0];wb.approve(c,p["id"],p["revision"],True);return p
    def test_autonomous_exact_approved_write_and_read_verification(self):
        self.prepare()
        with cc.tenant(self.a) as c:
            p=wb.candidates(c)[0]
            with self.assertRaises(ValueError): wb.approve(c,p["id"],p["revision"],False)
            wb.process(c,lambda *_:self.fake);self.assertEqual(self.fake.calls,0)
            self.approve(c)
            wb.process(c,lambda *_:self.fake)
            self.assertEqual(wb.status(c)[0]["state"],"verified")
            self.assertEqual(wb.signature(self.fake.rows[0]),[("101","Credit",1025),("202","Debit",1025)])
            wb.process(c,lambda *_:self.fake);self.assertEqual(self.fake.calls,1)
            self.assertEqual(wb.candidates(c),[])
        with cc.tenant(self.b) as c: self.assertEqual(wb.status(c),[])
    def test_lost_response_recovers_without_duplicate_write(self):
        self.prepare()
        with cc.tenant(self.a) as c:
            self.approve(c);self.fake.lose=True
            wb.process(c,lambda *_:self.fake);self.assertEqual(wb.status(c)[0]["state"],"uncertain")
            wb.process(c,lambda *_:self.fake);self.assertEqual(wb.status(c)[0]["state"],"verified")
            self.assertEqual(self.fake.calls,1)
    def test_rejection_is_durable_and_never_posts(self):
        self.prepare()
        with cc.tenant(self.a) as c:
            p=wb.candidates(c)[0]
            wb.reject(c,p['id'],p['revision'])
            wb.process(c,lambda *_:self.fake)
            self.assertEqual(self.fake.calls,0)
            self.assertEqual(wb.status(c)[0]['state'],'rejected')
            self.assertEqual(wb.candidates(c),[])
    def test_duplicate_and_stale_approval_never_write(self):
        self.prepare()
        with cc.tenant(self.a) as c:
            p=self.approve(c)
            body=json.loads(c.execute("SELECT payload FROM external_actions").fetchone()[0])
            self.fake.rows=[dict(body,Id="99",PrivateNote="previous fee")]
            wb.process(c,lambda *_:self.fake);self.assertEqual(wb.status(c)[0]["state"],"needs_review");self.assertEqual(self.fake.calls,0)
            with c: c.execute("UPDATE external_actions SET state='approved'");c.execute("UPDATE bank_transactions SET present=0 WHERE id='B2'")
            self.fake.rows=[];wb.process(c,lambda *_:self.fake)
            self.assertEqual(wb.status(c)[0]["state"],"needs_review");self.assertEqual(self.fake.calls,0)
    def test_mismatch_and_production_refusal(self):
        self.prepare()
        with cc.tenant(self.a) as c:
            self.approve(c)
            with patch.dict(os.environ,dict(QBO_ENVIRONMENT="production")):
                wb.process(c,lambda *_:self.fake);self.assertEqual(self.fake.calls,0)
            self.fake.corrupt=True;wb.process(c,lambda *_:self.fake)
            self.assertEqual(wb.status(c)[0]["state"],"needs_review")
            self.assertEqual(self.fake.calls,1)
    def test_real_adapter_uses_sandbox_endpoint_and_stable_request_id(self):
        self.prepare()
        with cc.tenant(self.a) as c:
            self.approve(c)
            row=c.execute("SELECT * FROM external_actions").fetchone()
            with patch.object(cc,"request_json",return_value={"JournalEntry":{"Id":"1"}}) as http:
                adapter=wb.QuickBooksSandbox(c,wb.connection(c))
                adapter.create(row["id"],json.loads(row["payload"]))
                url,headers,body=http.call_args.args
                self.assertTrue(url.startswith("https://sandbox-quickbooks.api.intuit.com/v3/company/123/journalentry?requestid="))
                self.assertTrue(url.endswith(wb.request_id(row["id"])))
                self.assertEqual(json.loads(body),json.loads(row["payload"]))

