import unittest,tempfile,os
from unittest.mock import patch
import demo,customer_connections as cc,customer_accountant as ca,customer_shopify as cs,bank_ledger as bl
class DemoTests(unittest.TestCase):
    def setUp(self):
        t=tempfile.TemporaryDirectory();self.addCleanup(t.cleanup)
        p=patch.dict(os.environ,demo.environment(t.name));p.start();self.addCleanup(p.stop)
        # Any network access from demo code is a test failure.
        net=patch.object(cc,"request_json",side_effect=AssertionError("Demo must never use network"));net.start();self.addCleanup(net.stop)
        self.owner=demo.seed()
        self.client=demo.app_for(self.owner).test_client()
    def test_full_year_and_autonomous_resolution(self):
        with cc.tenant(self.owner) as c:
            self.assertEqual(cs.overview(c)["totals"]["CAD"],dict(count=11,gross=1100000,fees=55000,net=1045000))
            self.assertEqual(cs.overview(c)["issues"],{"shopify_bank_missing":1})
            self.assertEqual(bl.summary(c)["expenses"],{"CAD":30000})
            self.assertEqual(ca.overview(c)["followups"],1)
        response=self.client.get("/")
        self.assertIn(b"Offline product demonstration",response.data)
        self.assertIn(b"Shopify Payments settlement investigation",response.data)
        self.assertIn(b"Verified bank bookkeeping",response.data)
        with self.client.session_transaction() as s: token=s["csrf"]
        self.assertEqual(self.client.post("/demo/repair",data={"csrf":token}).status_code,302)
        with cc.tenant(self.owner) as c:
            self.assertEqual(cs.overview(c)["totals"]["CAD"],dict(count=12,gross=1200000,fees=60000,net=1140000))
            self.assertEqual(cs.overview(c)["issues"],{})
            self.assertEqual(bl.summary(c)["movement"],{"CAD":1110000})
        self.assertIn(b"Missing deposit evidence has arrived",self.client.get("/").data)
        self.assertEqual(self.client.get("/bank-journal.csv").status_code,200)
    def test_no_provider_or_posting_routes_and_csrf(self):
        self.assertEqual(self.client.get("/",headers={"Host":"evil.example"}).status_code,403)
        self.client.get("/")
        with self.client.session_transaction() as s: token=s["csrf"]
        self.assertEqual(self.client.post("/demo/repair").status_code,403)
        for route in ("/oauth/google/start","/shopify/start","/bank/link","/posting/approve","/accountant"):
            self.assertEqual(self.client.post(route,data={"csrf":token}).status_code,404)
