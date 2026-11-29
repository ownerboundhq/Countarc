import os,sqlite3,tempfile,unittest
from unittest.mock import patch
from pathlib import Path
import app,shopify_payouts,autonomous
from execution import enqueue,execute

class PayoutSync(unittest.TestCase):
    def setUp(self):
        self.temp=tempfile.TemporaryDirectory(); self.addCleanup(self.temp.cleanup)
        self.p=patch.object(app,"DB",str(Path(self.temp.name)/"test.db")); self.p.start(); self.addCleanup(self.p.stop)
        self.env=patch.dict(os.environ,{"COUNTARC_SHOPIFY_PAYOUT_SYNC":"yes","SHOPIFY_SHOP":"test.myshopify.com","SHOPIFY_API_VERSION":"2026-10","COUNTARC_SHOPIFY_PAYOUT_FROM":"2025-01-01","COUNTARC_TIMEZONE":"America/Toronto","SHOPIFY_ACCESS_TOKEN":"fake-test-token"}); self.env.start(); self.addCleanup(self.env.stop)
        self.c=app.db(); self.addCleanup(self.c.close)
    def node(self,i,status="PAID",currency="CAD",direction="DEPOSIT",amount="100.00"):
        return dict(id=shopify_payouts.PREFIX+str(i),issuedAt="2025-01-02T12:00:00Z",net=dict(amount=amount,currencyCode=currency),status=status,transactionType=direction,externalTraceId="T"+str(i))
    def page(self,nodes,more=False,cursor=None):
        return {"shopifyPaymentsAccount":{"payouts":{"nodes":nodes,"pageInfo":{"hasNextPage":more,"endCursor":cursor}}}}
    def test_paginated_ingestion_and_changed_evidence(self):
        nodes=[self.node(1),self.node(2,status="SCHEDULED"),self.node(3,currency="USD"),self.node(4,direction="WITHDRAWAL")]
        with patch.object(shopify_payouts,"graphql",side_effect=[self.page(nodes[:2],True,"cursor1"),self.page(nodes[2:])]) as g:
            self.assertEqual(shopify_payouts.sync(self.c),dict(accepted=1,needs_review=3,read=4))
            self.assertEqual(g.call_args_list[1].args[3],{"after":"cursor1"})
        pid=nodes[0]["id"]
        self.assertEqual(self.c.execute("SELECT COUNT(*) FROM events").fetchone()[0],1)
        with self.c: app.ingest(self.c,"bank",[dict(id="D",date="2025-01-02",kind="bank_deposit",amount="100.00",tax="0",ref="T1")])
        adapter=autonomous.ShadowAdapter(self.c); body=dict(kind="shadow_reconcile",payout=pid,deposit="D"); key=enqueue(self.c,body)
        self.assertEqual(execute(self.c,key,adapter,lambda b:autonomous.permitted(self.c,b)),"verified")
        with patch.object(shopify_payouts,"fetch",return_value=iter(nodes)): shopify_payouts.sync(self.c)
        self.assertEqual(self.c.execute("SELECT COUNT(*) FROM journal").fetchone()[0],4)
        with patch.object(shopify_payouts,"fetch",return_value=iter([self.node(1,amount="99.00")])): shopify_payouts.sync(self.c)
        self.assertFalse(autonomous.permitted(self.c,body))
        self.assertEqual(self.c.execute("SELECT COUNT(*) FROM journal").fetchone()[0],4)
    def test_csv_overlap(self):
        with self.c: app.ingest(self.c,"shopify",[dict(id="CSV1",date="2025-01-02",kind="payout",amount="100.00",tax="0",ref="T1")])
        with patch.object(shopify_payouts,"fetch",return_value=iter([self.node(1)])):
            with self.assertRaisesRegex(ValueError,"overlap"): shopify_payouts.sync(self.c)
        self.assertEqual(self.c.execute("SELECT COUNT(*) FROM events").fetchone()[0],1)
    def test_failed_fetch_commits_nothing(self):
        with patch.object(shopify_payouts,"graphql",side_effect=[self.page([self.node(1)],True,"cursor"),TimeoutError()]):
            with self.assertRaises(TimeoutError): shopify_payouts.sync(self.c)
        self.assertEqual(self.c.execute("SELECT COUNT(*) FROM events").fetchone()[0],0)
    def test_sync_then_csv_block(self):
        with patch.object(shopify_payouts,"fetch",return_value=iter([self.node(1)])): shopify_payouts.sync(self.c)
        with self.assertRaisesRegex(ValueError,"overlaps"):
            app.ingest(self.c,"shopify",[dict(id="CSV1",date="2025-01-02",kind="payout",amount="100.00",tax="0",ref="T1")])
    def test_consent_required(self):
        with patch.dict(os.environ,{"COUNTARC_SHOPIFY_PAYOUT_SYNC":"no"}):
            with self.assertRaises(RuntimeError): shopify_payouts.sync(self.c)
