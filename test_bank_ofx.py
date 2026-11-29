import os,tempfile,unittest
from pathlib import Path
from unittest.mock import patch
import app,worker,autonomous
from bank_ofx import parse,import_ofx

def fixture(amount="110.00",currency="CAD",acct="test-account",xml=False,extra=""):
    def f(tag,value): return "<"+tag+">"+value+("</"+tag+">" if xml else "\n")
    return ("<OFX><BANKMSGSRSV1><STMTTRNRS><STMTRS>"+f("CURDEF",currency)+"<BANKACCTFROM>"+f("BANKID","test-bank")+f("ACCTID",acct)+f("ACCTTYPE","CHECKING")+"</BANKACCTFROM><BANKTRANLIST><STMTTRN>"+f("FITID","one")+f("DTPOSTED","20250102")+f("TRNTYPE","CREDIT")+f("TRNAMT",amount)+f("REFNUM","P1")+"</STMTTRN>"+extra+"</BANKTRANLIST></STMTRS></STMTTRNRS></BANKMSGSRSV1></OFX>").encode()

class BankOFX(unittest.TestCase):
    def setUp(self):
        self.tmp=tempfile.TemporaryDirectory(); self.addCleanup(self.tmp.cleanup); self.root=Path(self.tmp.name)
        p=patch.object(app,"DB",str(self.root/"test.db"));p.start();self.addCleanup(p.stop)
        p=patch.object(worker,"ROOT",self.root);p.start();self.addCleanup(p.stop)
        p=patch.dict(os.environ,{"COUNTARC_BANK_OFX_FROM":"2025-01-01","SHOPIFY_ACCESS_TOKEN":"","GEMINI_API_KEY":""});p.start();self.addCleanup(p.stop)
    def test_both_encodings(self):
        a,rows=parse(fixture())
        b,other=parse(fixture(xml=True))
        self.assertEqual((a,rows),(b,other))
        self.assertEqual(rows[0][0]["ref"],"P1")
        self.assertEqual(rows[0][0]["amount"],"110")
    def test_reject_unsafe_and_unsupported(self):
        for data in [fixture(currency="USD"),b"<!DOCTYPE OFX>"+fixture(),fixture(extra="<STMTTRN>"),fixture(amount="1.001"),fixture(extra="<STMTTRN><CORRECTFITID>old</STMTTRN>")]:
            with self.assertRaises(ValueError): parse(data)
    def test_worker_and_issue_lifecycle(self):
        (self.root/"shopify").mkdir(); (self.root/"bank").mkdir()
        (self.root/"shopify"/"payout.csv").write_text("id,date,kind,amount,tax,ref\nP,2025-01-01,payout,110,0,P1\n")
        autonomous.cycle()
        c=app.db()
        try:
            self.assertEqual(c.execute("SELECT COUNT(*) FROM accounting_issues WHERE state='open' AND kind='payout_unmatched'").fetchone()[0],1)
            with c: c.execute("UPDATE accountant_tasks SET next_at=0")
        finally: c.close()
        (self.root/"bank"/"statement.ofx").write_bytes(fixture())
        autonomous.cycle()
        c=app.db()
        try:
            self.assertEqual(c.execute("SELECT COUNT(*) FROM actions WHERE state='verified'").fetchone()[0],1)
            self.assertEqual(set(r[0] for r in c.execute("SELECT kind FROM accounting_issues WHERE state='resolved'")),{"payout_unmatched","settlement_unverified"})
            self.assertEqual(c.execute("SELECT COUNT(*) FROM accounting_issues WHERE state='open'").fetchone()[0],0)
            self.assertEqual(c.execute("SELECT SUM(cents) FROM journal WHERE account='Bank'").fetchone()[0],11000)
            import_ofx(c,fixture(xml=True))
            self.assertEqual(c.execute("SELECT COUNT(*) FROM events WHERE source='bank'").fetchone()[0],1)
            with self.assertRaises(ValueError): import_ofx(c,fixture(amount="111.00"))
            with self.assertRaises(ValueError): import_ofx(c,fixture(acct="other"))
            with self.assertRaises(ValueError): app.ingest(c,"bank",[dict(id="csv",date="2025-01-02",kind="bank_deposit",amount="110",tax="0",ref="P1")])
        finally: c.close()
    def test_withdrawal_not_guessed_as_expense(self):
        c=app.db()
        try:
            import_ofx(c,fixture(amount="-12.50"))
            self.assertEqual(c.execute("SELECT kind,amount FROM events").fetchone()[:],("bank_withdrawal",1250))
            self.assertEqual(c.execute("SELECT COUNT(*) FROM exceptions").fetchone()[0],1)
            self.assertEqual(c.execute("SELECT COUNT(*) FROM journal").fetchone()[0],0)
        finally: c.close()
