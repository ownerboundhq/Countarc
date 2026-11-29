import os,tempfile,unittest
from pathlib import Path
from unittest.mock import patch
import app,worker,autonomous,agent_core

class AgentTests(unittest.TestCase):
    def setUp(self):
        self.temp=tempfile.TemporaryDirectory(); self.addCleanup(self.temp.cleanup)
        root=Path(self.temp.name)
        for obj,name,value in [(app,"DB",str(root/"agent.db")),(worker,"ROOT",root)]:
            p=patch.object(obj,name,value);p.start();self.addCleanup(p.stop)
        p=patch.dict(os.environ,{"SHOPIFY_ACCESS_TOKEN":"","COUNTARC_AGENT_MODE":"local","GEMINI_API_KEY":""});p.start();self.addCleanup(p.stop)
        self.c=app.db();self.addCleanup(self.c.close)
        with self.c: app.ingest(self.c,"shopify",[dict(id="P",date="2025-01-01",kind="payout",amount="110",tax="0",ref="R")])
    def deposit(self):
        with self.c: app.ingest(self.c,"bank",[dict(id="D",date="2025-01-02",kind="bank_deposit",amount="110",tax="0",ref="R")])
    def test_discover_escalate_resume_and_use_memory(self):
        seen=[]
        def model(context):
            seen.append(context.copy()); return agent_core.local_policy(context)
        autonomous.cycle(planner=model)
        self.assertEqual(self.c.execute("SELECT state FROM objectives WHERE kind='payout'").fetchone()[0],"needs_attention")
        before=len(seen);autonomous.cycle(planner=model);self.assertEqual(len(seen),before)
        self.deposit()
        autonomous.cycle(planner=model)
        self.assertTrue(any(x["memory"] and x["memory"][0]["outcome"]=="needs_attention" for x in seen[before:]))
        self.assertEqual(self.c.execute("SELECT state FROM objectives WHERE kind='payout'").fetchone()[0],"verified")
        self.assertEqual(self.c.execute("SELECT SUM(cents) FROM journal WHERE account='Bank'").fetchone()[0],11000)
        self.assertEqual([r[0] for r in self.c.execute("SELECT tool FROM objective_steps")],["inspect","escalate","inspect","settle","verify"])
        autonomous.cycle(planner=model)
        self.assertEqual(self.c.execute("SELECT COUNT(*) FROM journal WHERE source='bank'").fetchone()[0],2)
    def test_bad_decision_blocked_and_retry(self):
        self.deposit()
        autonomous.cycle(planner=lambda context:"transfer")
        self.assertEqual(self.c.execute("SELECT state FROM objectives WHERE kind='payout'").fetchone()[0],"retry")
        self.assertEqual(self.c.execute("SELECT COUNT(*) FROM journal WHERE source='bank'").fetchone()[0],0)
        with self.c: self.c.execute("UPDATE objectives SET next_at=0")
        autonomous.cycle()
        self.assertEqual(self.c.execute("SELECT state FROM objectives WHERE kind='payout'").fetchone()[0],"verified")
    def test_false_verification_rejected(self):
        autonomous.cycle(planner=lambda x:"verify" if x["inspected"] else "inspect")
        self.assertEqual(self.c.execute("SELECT state FROM objectives").fetchone()[0],"retry")
        self.assertEqual(self.c.execute("SELECT COUNT(*) FROM verified_matches").fetchone()[0],0)
    def test_call_budget_persistent(self):
        agent_core.init(self.c)
        with patch.dict(os.environ,{"COUNTARC_AI_CONSENT":"yes","COUNTARC_AI_DAILY_CALLS":"1"}):
            agent_core.reserve(self.c)
            with self.assertRaises(RuntimeError): agent_core.reserve(self.c)
        self.assertEqual(self.c.execute("SELECT calls FROM agent_budget").fetchone()[0],1)
