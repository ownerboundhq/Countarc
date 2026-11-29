import os,tempfile,unittest,base64
from pathlib import Path
from unittest.mock import patch
from datetime import datetime,timezone
import app,onboarding,accountant,autonomous,worker

class OnboardingTests(unittest.TestCase):
    def setUp(self):
        self.tmp=tempfile.TemporaryDirectory();self.addCleanup(self.tmp.cleanup)
        root=Path(self.tmp.name)
        for obj,key,value in [(app,"DB",str(root/"pilot.db")),(worker,"ROOT",root)]:
            p=patch.object(obj,key,value);p.start();self.addCleanup(p.stop)
        p=patch.dict(os.environ,{"COUNTARC_PASSWORD":"test-password","COUNTARC_ACCOUNTING_PROVIDER":"wave","COUNTARC_ACCOUNTING_READ_CONSENT":"yes","WAVE_BUSINESS_ID":"test-company","WAVE_ACCESS_TOKEN":"test-secret","SHOPIFY_ACCESS_TOKEN":""});p.start();self.addCleanup(p.stop)
        self.c=app.db();self.addCleanup(self.c.close)
        self.form=dict(business_name="Example business",province="ON",year_end="12-31",tax_status="unsure",start_date="2025-01-01",provider="wave",sales_source="shopify",bank_source="csv",read_consent="yes",shadow_consent="yes")
        self.client=app.app.test_client()
        self.headers={"Authorization":"Basic "+base64.b64encode(b"operator:test-password").decode()}
    def post(self,action,**fields):
        return self.client.post("/onboarding",data=dict(action=action,csrf=app.csrf,**fields),headers=self.headers)
    def test_save_resume_no_secret(self):
        self.assertEqual(self.client.get("/onboarding").status_code,401)
        self.assertEqual(self.client.post("/onboarding",data={"action":"save"},headers=self.headers).status_code,403)
        self.assertEqual(self.post("save",**self.form).status_code,302)
        r=self.client.get("/onboarding",headers=self.headers)
        self.assertIn(b"Example business",r.data)
        self.assertNotIn(b"test-secret",r.data)
        self.assertEqual(onboarding.profile(self.c)["tax_status"],"unsure")
        self.assertFalse(onboarding.profile(self.c)["active"])
    def test_invalid_and_unsupported(self):
        self.assertEqual(self.post("save",**dict(self.form,year_end="02-31")).status_code,400)
        self.assertEqual(self.post("save",**dict(self.form,provider="sage")).status_code,302)
        self.assertEqual(self.post("activate").status_code,400)
        self.assertFalse(onboarding.allow_accounting_provider(self.c))
    def test_activate_and_pause_worker(self):
        onboarding.save(self.c,self.form)
        with self.c:
            app.ingest(self.c,"shopify",[dict(id="P",date="2025-01-01",kind="payout",amount="110",tax="0",ref="R")])
            app.ingest(self.c,"bank",[dict(id="D",date="2025-01-02",kind="bank_deposit",amount="110",tax="0",ref="R")])
            self.c.execute("CREATE TABLE accounting_connection(singleton INTEGER PRIMARY KEY,provider TEXT,company TEXT,environment TEXT,synced_at TEXT)")
            self.c.execute("INSERT INTO accounting_connection VALUES(1,'wave','test-company','production',?)",(datetime.now(timezone.utc).isoformat(),))
        with patch.object(autonomous,"tick"):
            self.assertEqual(autonomous.cycle(),{"paused":True})
            onboarding.activate(self.c)
            autonomous.cycle()
            self.assertEqual(self.c.execute("SELECT COUNT(*) FROM verified_matches").fetchone()[0],1)
            onboarding.pause(self.c)
            self.assertEqual(autonomous.cycle(),{"paused":True})
        with self.assertRaises(ValueError): onboarding.save(self.c,dict(self.form,provider="xero"))
    def test_consent_revoked(self):
        onboarding.save(self.c,dict(self.form,read_consent="no",shadow_consent="no"))
        self.assertFalse(onboarding.allow_reads(self.c))
        self.assertFalse(onboarding.allow_shadow(self.c))
        with patch.object(accountant,"import_inbox") as fn:
            accountant.tick();fn.assert_not_called()
        r=self.client.post("/",data={"csrf":app.csrf},headers=self.headers)
        self.assertEqual(r.status_code,403)
    def test_incomplete_inputs_do_not_activate(self):
        onboarding.save(self.c,self.form)
        with self.assertRaises(ValueError): onboarding.activate(self.c)
        self.assertFalse(onboarding.profile(self.c)["active"])
