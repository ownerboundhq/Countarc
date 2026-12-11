import unittest,os,tempfile,io,json
from unittest.mock import patch
from contextlib import closing
import customer_connections as cc,customer_accountant as ca,file_imports as fi,local_files as lf
WAVE=b"""Transaction ID,Transaction Date,Account ID,Account Name,Account Group,Debit,Credit
t1,2025-01-02,100,Bank,Asset,1000,0
t1,2025-01-02,200,Capital,Equity,0,1000
t2,2025-01-05,100,Bank,Asset,113,0
t2,2025-01-05,300,Sales,Income,0,100
t2,2025-01-05,400,HST,Liability,0,13
t3,2025-01-06,500,Fees,Expense,5,0
t3,2025-01-06,100,Bank,Asset,0,5
t4,2025-02-06,500,Fees,Expense,10,0
t4,2025-02-06,100,Bank,Asset,0,10
"""
SHOP=b"""Name,Id,Financial Status,Currency,Subtotal,Shipping,Taxes,Total,Refunded Amount,Created at,Email
#1,123,paid,CAD,100,0,13,113,0,2025-01-05 12:00:00 -0500,private@example.invalid
#1,,,,,,,,,,private@example.invalid
#2,124,refunded,CAD,50,0,6.50,56.50,56.50,2025-02-01 12:00:00 -0500,private@example.invalid
"""
OFX=b"""<OFX><STMTRS><CURDEF>CAD</CURDEF><BANKACCTFROM><BANKID>001</BANKID><ACCTID>private123</ACCTID><ACCTTYPE>CHECKING</ACCTTYPE></BANKACCTFROM><BANKTRANLIST>
<STMTTRN><TRNTYPE>CREDIT</TRNTYPE><DTPOSTED>20250102</DTPOSTED><TRNAMT>1000</TRNAMT><FITID>1</FITID></STMTTRN>
<STMTTRN><TRNTYPE>CREDIT</TRNTYPE><DTPOSTED>20250105</DTPOSTED><TRNAMT>113</TRNAMT><FITID>2</FITID></STMTTRN>
<STMTTRN><TRNTYPE>DEBIT</TRNTYPE><DTPOSTED>20250106</DTPOSTED><TRNAMT>-5</TRNAMT><FITID>3</FITID></STMTTRN>
</BANKTRANLIST></STMTRS></OFX>"""
class FileAccountantTests(unittest.TestCase):
    def setUp(self):
        t=tempfile.TemporaryDirectory();self.addCleanup(t.cleanup)
        p=patch.dict(os.environ,{"COUNTARC_CUSTOMER_DATA":t.name});p.start();self.addCleanup(p.stop)
        net=patch.object(cc,"request_json",side_effect=AssertionError("Offline mode must never call provider"));net.start();self.addCleanup(net.stop)
        self.app=lf.create_app("x"*24);self.client=self.app.test_client()
    def test_native_files_workpaper_and_mapping(self):
        with closing(cc.tenant(lf.OWNER)) as c:
            ca.configure(c,True)
            fi.upload(c,"wave",WAVE,True);fi.upload(c,"shopify",SHOP,True)
            s=fi.upload(c,"bank",OFX,True);fi.upload(c,"bank",OFX,True)
            fi.mapping(c,s,fi.stable("100"));ca.run(c)
            jan,feb=fi.reports(c)
            self.assertEqual((jan["income"],jan["expense"],jan["profit"],jan["cumulative_assets"],jan["cumulative_liabilities"]),(10000,500,9500,110800,1300))
            self.assertEqual(jan["bank_checks"][0]["unique_candidates"],3)
            self.assertEqual(jan["bank_checks"][0]["difference"],0)
            self.assertEqual(feb["profit"],-1000)
            self.assertEqual(feb["cumulative_assets"],109800)
            self.assertEqual(feb["bank_checks"][0]["difference"],-1000)
            self.assertEqual(jan["shopify"]["CAD"]["orders"],1)
            self.assertEqual(feb["shopify"]["CAD"]["reported_refunds"],5650)
            self.assertNotIn("private@example.invalid",json.dumps(fi.active(c)))
            self.assertNotIn("private123",json.dumps(fi.active(c)))
            self.assertFalse(jan["final_close"])
            fi.upload(c,"wave",WAVE.replace(b"100,Bank,Asset,0,5",b"100,Bank,Asset,0,4"),True)
            self.assertEqual(fi.reports(c)[0]["status"],"awaiting_accountant")
            ca.run(c);self.assertIn("unbalanced_or_split_journal",[i["code"] for i in fi.reports(c)[0]["issues"]])
    def test_signed_amount_requires_explicit_confirmation(self):
        raw=b"Transaction ID,Transaction Date,Account ID,Account Name,Account Group,Amount\n1,2025-01-01,1,Bank,Asset,10\n1,2025-01-01,2,Capital,Equity,-10\n"
        with self.assertRaises(ValueError): fi.wave(raw)
        self.assertEqual(sum(x["cents"] for x in fi.wave(raw,True)["lines"]),0)
        with self.assertRaises(ValueError): fi.shopify(SHOP+SHOP.splitlines()[1]+b"\n")
    def test_actual_local_portal_no_credentials(self):
        c=self.client;url="http://localhost:8082"
        self.assertEqual(c.get("/workpapers.json",base_url=url).status_code,401)
        c.get("/",base_url=url)
        with c.session_transaction(base_url=url) as s: token=s["csrf"]
        self.assertEqual(c.post("/login",data={"csrf":token,"password":"x"*24},base_url=url).status_code,302)
        with c.session_transaction(base_url=url) as s: token=s["csrf"]
        c.post("/activate",data={"csrf":token,"active":"yes"},base_url=url)
        self.assertEqual(c.post("/import",data={"csrf":token,"source":"wave","confirmed":"yes","file":(io.BytesIO(WAVE),"accounting.csv")},base_url=url).status_code,302)
        self.assertEqual(c.get("/workpapers.json",base_url=url).json[0]["profit"],9500)
        self.assertEqual(c.get("/",base_url="http://evil.test").status_code,403)
        self.assertEqual(c.post("/import",data={"source":"wave"},base_url=url).status_code,403)

class InventoryReview(unittest.TestCase):
    def test_payment_and_rollforward(self):
        with tempfile.TemporaryDirectory() as root, patch.dict(os.environ, COUNTARC_CUSTOMER_DATA=root), closing(cc.tenant(lf.OWNER)) as c:
            ca.configure(c, True)
            fi.upload(c, "wave", WAVE, True)
            source = fi.upload(c, "bank", OFX, True)
            fi.mapping(c, source, fi.stable("100"))
            header = b"date,supplier,invoice,cost,total,paid,currency\n"
            invoice = b"2024-12-31,Mill,A1,4,5,2025-01-06,CAD\n"
            fi.upload(c, "purchases", header + invoice, True)
            fi.upload(c, "counts", b"date,cost,currency\n2024-12-01,10,CAD\n2025-01-01,8,CAD\n", True)
            def reports():
                ca.run(c)
                return {r["month"]: r["inventory"] for r in fi.reports(c)}
            r = reports()
            self.assertEqual(r["2024-12"]["provisional_cogs"], 600)
            self.assertEqual(r["2025-01"]["payments"][0]["other_lines"][0]["account"], "Fees")
            with self.assertRaises(ValueError):
                fi.upload(c, "purchases", header + invoice * 2, True)
            fi.upload(c, "wave", b"\n".join(l for l in WAVE.splitlines() if not l.startswith(b"t3,")), True)
            self.assertEqual(reports()["2025-01"]["payments"][0]["status"], "wave_payment_missing")
            fi.upload(c, "bank", OFX.replace(b"FITID>3", b"FITID>4"), True)
            self.assertEqual(reports()["2025-01"]["payments"][0]["status"], "ambiguous_payment")
