import os,tempfile,unittest
from unittest.mock import patch
from urllib.parse import urlsplit,parse_qs
from cryptography.fernet import Fernet
import customer_connections as cc
from customer_portal import create_app
class Connections(unittest.TestCase):
    def setUp(self):
        self.temp=tempfile.TemporaryDirectory();self.addCleanup(self.temp.cleanup)
        p=patch.dict(os.environ,dict(COUNTARC_CUSTOMER_DATA=self.temp.name,COUNTARC_TOKEN_KEY=Fernet.generate_key().decode(),COUNTARC_SESSION_KEY="x"*48,COUNTARC_PUBLIC_URL="http://localhost:8081",GOOGLE_CLIENT_ID="test",GOOGLE_CLIENT_SECRET="secret",QBO_CLIENT_ID="test",QBO_CLIENT_SECRET="secret",PLAID_CLIENT_ID="test",PLAID_SECRET="secret"));p.start();self.addCleanup(p.stop)
        self.a=cc.register_identity(dict(sub="a",email="a@example.test",email_verified=True))
        self.b=cc.register_identity(dict(sub="b",email="b@example.test",email_verified=True))
    def test_state_single_use_bound_to_browser_owner_provider(self):
        state=parse_qs(urlsplit(cc.begin("quickbooks","browser",self.a)).query)["state"][0]
        for browser,owner,provider in [("bad",self.a,"quickbooks"),("browser",self.b,"quickbooks"),("browser",self.a,"wave")]:
            with self.assertRaises(ValueError): cc.consume(provider,state,browser,owner)
        cc.consume("quickbooks",state,"browser",self.a)
        with self.assertRaises(ValueError): cc.consume("quickbooks",state,"browser",self.a)
    def test_registration_and_connection_routes(self):
        client=create_app().test_client()
        client.get("/")
        with client.session_transaction() as s: csrf=s["csrf"]
        self.assertEqual(client.post("/oauth/google/start").status_code,403)
        r=client.post("/oauth/google/start",data={"csrf":csrf})
        state=parse_qs(urlsplit(r.location).query)["state"][0]
        with patch.object(cc,"exchange",return_value={"id_token":"test"}),patch.object(cc,"google_claims",return_value=dict(sub="a",email="a@example.test",email_verified=True)):
            self.assertEqual(client.get("/oauth/google/callback",query_string=dict(state=state,code="test")).status_code,302)
        with client.session_transaction() as s: self.assertEqual(s["owner"],self.a);csrf=s["csrf"]
        r=client.post("/oauth/quickbooks/start",data={"csrf":csrf});state=parse_qs(urlsplit(r.location).query)["state"][0]
        with patch.object(cc,"exchange",return_value=dict(access_token="a-secret",refresh_token="r-secret",expires_in=3600)):
            self.assertEqual(client.get("/oauth/quickbooks/callback",query_string=dict(state=state,code="test",realmId="123")).status_code,302)
        with cc.tenant(self.a) as c:
            row=c.execute("SELECT * FROM connections").fetchone()
            self.assertEqual(row["state"],"queued")
            self.assertNotIn(b"a-secret",row["secret"])
            self.assertEqual(cc.unseal(row["secret"])["access_token"],"a-secret")
        with cc.tenant(self.b) as c: self.assertEqual(c.execute("SELECT COUNT(*) FROM connections").fetchone()[0],0)
        self.assertNotIn(b"a-secret",client.get("/").data)
    def test_bank_cursor_atomic_and_removed(self):
        with cc.tenant(self.a) as c:
            cc.save_connection(c,"plaid","item",{"access_token":"token"},0)
            row=c.execute("SELECT * FROM connections").fetchone()
            tx=dict(transaction_id="T",account_id="A",date="2025-01-01",amount="12.34",iso_currency_code="CAD",pending=False)
            first=dict(added=[tx],modified=[],removed=[],next_cursor="next",has_more=True)
            with patch.object(cc,"plaid",side_effect=[first,TimeoutError()]):
                with self.assertRaises(TimeoutError): cc.sync_bank(c,row)
            self.assertEqual(c.execute("SELECT COUNT(*) FROM bank_transactions").fetchone()[0],0)
            self.assertIsNone(c.execute("SELECT cursor FROM connections").fetchone()[0])
            last=dict(added=[],modified=[],removed=[],next_cursor="final",has_more=False,transactions_update_status="HISTORICAL_UPDATE_COMPLETE")
            with patch.object(cc,"plaid",side_effect=[first,last]): cc.sync_bank(c,row)
            self.assertEqual(c.execute("SELECT cursor FROM connections").fetchone()[0],"final")
            self.assertEqual(c.execute("SELECT present FROM bank_transactions").fetchone()[0],1)
            row=c.execute("SELECT * FROM connections").fetchone()
            with patch.object(cc,"plaid",return_value=dict(last,removed=[{"transaction_id":"T"}],next_cursor="new")): cc.sync_bank(c,row)
            self.assertEqual(c.execute("SELECT present FROM bank_transactions").fetchone()[0],0)
    def test_refresh_and_pause(self):
        with cc.tenant(self.a) as c:
            cc.save_connection(c,"quickbooks","123",{"access_token":"old","refresh_token":"old-r"},0)
            with patch.object(cc,"exchange",return_value=dict(access_token="new",refresh_token="new-r",expires_in=3600)):
                self.assertEqual(cc.refresh(c,c.execute("SELECT * FROM connections").fetchone()),"new")
            self.assertEqual(cc.unseal(c.execute("SELECT secret FROM connections").fetchone()[0])["refresh_token"],"new-r")
        cc.pause(self.a,"quickbooks")
        with patch.object(cc,"refresh") as f: cc.tick(self.a);f.assert_not_called()
    def test_production_bank_explicit_permission(self):
        with patch.dict(os.environ,dict(PLAID_ENV="production",COUNTARC_ENABLE_PAID_BANK_API="no")),patch.object(cc,"request_json") as f:
            with self.assertRaises(RuntimeError): cc.plaid("/link/token/create",{})
            f.assert_not_called()

    def test_bank_link_intent_and_environment(self):
        with patch.object(cc,"plaid",side_effect=[{"link_token":"link-test"},{"item_id":"item","access_token":"bank-secret"}]) as f:
            with self.assertRaises(ValueError): cc.link_exchange(self.a,"public","browser")
            self.assertEqual(f.call_count,0)
            self.assertEqual(cc.link_token(self.a,"browser"),"link-test")
            with self.assertRaises(ValueError): cc.link_exchange(self.a,"public","wrong")
            self.assertEqual(f.call_count,1)
            cc.link_exchange(self.a,"public","browser")
            with self.assertRaises(ValueError): cc.link_exchange(self.a,"public","browser")
            self.assertEqual(f.call_count,2)
        with patch.dict(os.environ,dict(PLAID_ENV="production")),patch.object(cc,"plaid") as f:
            cc.tick(self.a);f.assert_not_called()
        with cc.tenant(self.a) as c:
            self.assertEqual(c.execute("SELECT state FROM connections").fetchone()[0],"retry")
    def test_xero_selection_and_wave_binding(self):
        data=dict(access_token="a",refresh_token="r",expires_in=3600)
        choices=[dict(tenantId="11111111-1111-1111-1111-111111111111",tenantName="Company",tenantType="ORGANISATION")]
        with patch.object(cc,"request_json",return_value=choices):
            cc.authorize_accounting(self.a,"xero",data)
        with self.assertRaises(ValueError): cc.choose_xero(self.a,"not-authorized")
        cc.choose_xero(self.a,choices[0]["tenantId"])
        with self.assertRaises(ValueError): cc.authorize_accounting(self.a,"wave",dict(data,businessId="wave-id"))
        with self.assertRaises(ValueError): cc.authorize_accounting(self.b,"wave",data)
        cc.authorize_accounting(self.b,"wave",dict(data,businessId="wave-id"))
        with cc.tenant(self.b) as c: self.assertEqual(c.execute("SELECT company FROM connections").fetchone()[0],"wave-id")
    def test_historical_worker_fetches_date_and_persists(self):
        with cc.tenant(self.a) as c:
            cc.save_connection(c,"quickbooks","123",{"access_token":"a","refresh_token":"r"},cc.time.time()+3600)
            with c: c.execute("INSERT INTO customer_settings VALUES(1,'2025-01-01')")
        def response(url,headers):
            query=parse_qs(urlsplit(url).query)["query"][0]
            self.assertIn("TxnDate >= '2025-01-01'",query)
            entity=query.split()[3]
            return {"QueryResponse":{entity:[{"Id":entity+"-1","TxnDate":"2025-01-01"}]}}
        with patch.object(cc,"sync_accounting",return_value={"accounts":2,"invoices":3}),patch.object(cc,"request_json",side_effect=response) as f:
            cc.tick(self.a)
            self.assertEqual(f.call_count,5)
        with cc.tenant(self.a) as c:
            self.assertEqual(c.execute("SELECT COUNT(*) FROM history_records").fetchone()[0],5)
            self.assertEqual(c.execute("SELECT state FROM connections").fetchone()[0],"ready")
        with cc.tenant(self.b) as c: self.assertEqual(c.execute("SELECT COUNT(*) FROM history_records").fetchone()[0],0)
