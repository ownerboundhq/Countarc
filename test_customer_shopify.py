import unittest,time,json,hmac,hashlib,os
from datetime import date
from unittest.mock import patch
from urllib.parse import urlsplit,parse_qs
import test_customer_connections as base
import customer_connections as cc,customer_shopify as cs,customer_accountant as ca
class ShopifyCustomerTests(unittest.TestCase):
    setUp=base.Connections.setUp
    def test_oauth_bound_to_store_and_signed_callback(self):
        with patch.dict(os.environ,dict(SHOPIFY_CLIENT_ID="id",SHOPIFY_CLIENT_SECRET="secret")):
            url=cs.start(self.a,"browser","test.myshopify.com")
            state=parse_qs(urlsplit(url).query)["state"][0]
            args=dict(code="code",shop="test.myshopify.com",state=state,timestamp=str(int(time.time())))
            args["hmac"]="bad"
            with self.assertRaises(ValueError): cs.finish(self.a,"browser",args)
            args["hmac"]=hmac.new(b"secret","&".join(k+"="+v for k,v in sorted(args.items()) if k!="hmac").encode(),hashlib.sha256).hexdigest()
            with patch.object(cs,"exchange",return_value=dict(access_token="a",refresh_token="r",expires_in=3600,scope=cs.SCOPE)):
                cs.finish(self.a,"browser",args)
            with self.assertRaises(ValueError): cs.finish(self.a,"browser",args)
            with cc.tenant(self.a) as c: self.assertEqual(c.execute("SELECT company FROM connections WHERE provider='shopify'").fetchone()[0],"test.myshopify.com")
    def seed(self):
        with cc.tenant(self.a) as c:
            cc.save_connection(c,"wave","wave-company",{"access_token":"a","refresh_token":"r"},time.time()+3600)
            cc.save_connection(c,"shopify","test.myshopify.com",{"access_token":"a","refresh_token":"r"},time.time()+3600)
            cc.save_connection(c,"plaid","bank",{"access_token":"a"},0)
            cs.init(c)
            with c:
                c.execute("UPDATE connections SET state='ready',next_at=?",(time.time()+900,))
                c.execute("INSERT OR REPLACE INTO source_sync SELECT provider,?,'fixture snapshot' FROM connections",(time.time(),))
                c.execute("INSERT INTO customer_settings VALUES(1,'2025-01-01')")
                c.execute("INSERT INTO bank_accounts VALUES('bank-id',?)",(json.dumps(dict(id="bank-id",type="depository",currency="CAD")),))
                p=dict(id="p1",issuedAt="2025-12-01T12:00:00Z",net=dict(amount="90.00",currencyCode="CAD"),status="PAID",transactionType="DEPOSIT",externalTraceId="trace")
                c.execute("INSERT INTO shopify_evidence VALUES('payout','p1',?,1)",(json.dumps(p),))
                for id,typ,a,f,n in [("charge","CHARGE","110","5","105"),("refund","REFUND","-15","0","-15")]:
                    r=dict(id=id,type=typ,test=False,associatedPayout={"id":"p1"},**{k:dict(amount=v,currencyCode="CAD") for k,v in zip(("amount","fee","net"),(a,f,n))})
                    c.execute("INSERT INTO shopify_evidence VALUES('balance',?,?,1)",(id,json.dumps(r)))
                tx=dict(id="bank1",account_id="bank-id",reference="trace",date="2025-12-02",currency="CAD",amount="-90.00",pending=False)
                c.execute("INSERT INTO bank_transactions VALUES('bank1',?,1)",(json.dumps(tx),))
            ca.configure(c,True)
            cs.select_bank(c,"bank-id")
    def test_wave_shopify_bank_autonomous_settlement(self):
        self.seed()
        cc.tick(self.a)
        with cc.tenant(self.a) as c:
            r=cs.overview(c)
            self.assertEqual(r["totals"],{"CAD":dict(count=1,gross=9500,fees=500,net=9000)})
            self.assertEqual(r["issues"],{})
            with c: c.execute("UPDATE bank_transactions SET present=0 WHERE id='bank1'")
            self.assertEqual(cs.overview(c)["totals"],{})
            ca.run(c)
            self.assertEqual(cs.overview(c)["issues"],{"shopify_bank_missing":1})
        with cc.tenant(self.b) as c: self.assertIsNone(cs.overview(c))
    def test_component_mismatch_and_duplicate_bank(self):
        self.seed()
        with cc.tenant(self.a) as c:
            p=json.loads(c.execute("SELECT body FROM shopify_evidence WHERE id='p1'").fetchone()[0]);p["net"]["amount"]="91"
            with c: c.execute("UPDATE shopify_evidence SET body=? WHERE id='p1'",(json.dumps(p),))
            ca.run(c)
            self.assertEqual(cs.overview(c)["issues"],{"shopify_payout_total_mismatch":1})
            p["net"]["amount"]="90"
            with c:
                c.execute("UPDATE shopify_evidence SET body=? WHERE id='p1'",(json.dumps(p),))
                t=json.loads(c.execute("SELECT body FROM bank_transactions WHERE id='bank1'").fetchone()[0]);t["id"]="bank2"
                c.execute("INSERT INTO bank_transactions VALUES('bank2',?,1)",(json.dumps(t),))
            ca.run(c)
            self.assertEqual(cs.overview(c)["issues"],{"shopify_bank_ambiguous":1})
    def test_atomic_fetch_failure_preserves_previous_evidence(self):
        self.seed()
        with cc.tenant(self.a) as c:
            row=c.execute("SELECT * FROM connections WHERE provider='shopify'").fetchone()
            with patch.object(cs,"pages",side_effect=[[dict(id="new")],TimeoutError()]):
                with self.assertRaises(TimeoutError): cs.sync(c,row)
            self.assertEqual(c.execute("SELECT COUNT(*) FROM shopify_evidence WHERE present=1").fetchone()[0],3)
            with patch.object(cs,"pages",side_effect=[[dict(id="new")],[]]): cs.sync(c,row)
            self.assertEqual(c.execute("SELECT COUNT(*) FROM shopify_evidence WHERE present=1").fetchone()[0],1)

