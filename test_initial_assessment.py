import unittest
from unittest.mock import patch
import test_onboarding
import app,onboarding,autonomous,initial_assessment
from datetime import datetime,timezone

class InitialAssessmentTests(unittest.TestCase):
    setUp=test_onboarding.OnboardingTests.setUp
    post=test_onboarding.OnboardingTests.post
    def prepare(self):
        onboarding.save(self.c,self.form)
        with self.c:
            app.ingest(self.c,"shopify",[dict(id="P",date="2025-01-01",kind="payout",amount="110",tax="0",ref="R"),dict(id="P2",date="2025-01-02",kind="payout",amount="50",tax="0",ref="R2")])
            app.ingest(self.c,"bank",[dict(id="D",date="2025-01-02",kind="bank_deposit",amount="110",tax="0",ref="R")])
            self.c.execute("CREATE TABLE accounting_connection(singleton INTEGER PRIMARY KEY,provider TEXT,company TEXT,environment TEXT,synced_at TEXT)")
            self.c.execute("INSERT INTO accounting_connection VALUES(1,'wave','test-company','production',?)",(datetime.now(timezone.utc).isoformat(),))
    def test_queued_then_worker_assessment(self):
        self.prepare()
        r=self.post("activate")
        self.assertEqual(r.status_code,302)
        self.assertTrue(r.location.endswith("/assessment"))
        self.assertEqual(initial_assessment.latest(self.c)["state"],"queued")
        self.assertIn(b"Assessment queued",self.client.get("/assessment",headers=self.headers).data)
        with patch.object(autonomous,"tick"): autonomous.cycle()
        report=initial_assessment.latest(self.c)
        self.assertEqual(report["state"],"complete")
        self.assertEqual(report["body"]["verified_count"],1)
        self.assertEqual(report["body"]["unverified_cents"],5000)
        self.assertEqual(report["body"]["unbalanced_entries"],0)
        self.assertIn(b"1 of 2",self.client.get("/assessment",headers=self.headers).data)
        with patch.object(autonomous,"tick"): autonomous.cycle()
        self.assertEqual(initial_assessment.latest(self.c),report)
        onboarding.save(self.c,dict(self.form,read_consent="no",shadow_consent="no"))
        self.assertIsNone(initial_assessment.latest(self.c))
    def test_failure_retries_and_pause(self):
        self.prepare()
        onboarding.activate(self.c)
        with patch.object(autonomous,"tick"),patch.object(initial_assessment,"summarize",side_effect=RuntimeError("synthetic")): autonomous.cycle()
        self.assertEqual(initial_assessment.latest(self.c)["state"],"retry")
        onboarding.pause(self.c)
        with patch.object(autonomous,"tick"): autonomous.cycle()
        self.assertEqual(initial_assessment.latest(self.c)["state"],"retry")
        onboarding.activate(self.c)
        with patch.object(autonomous,"tick"): autonomous.cycle()
        self.assertEqual(initial_assessment.latest(self.c)["state"],"complete")
        self.assertEqual(self.c.execute("SELECT COUNT(*) FROM initial_assessments").fetchone()[0],2)
