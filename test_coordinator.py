import json,unittest
from datetime import date
from unittest.mock import patch
import test_customer_accountant as base
import customer_connections as cc,customer_accountant as ca,coordinator as co
class CoordinatorTests(unittest.TestCase):
    setUp=base.CustomerAccountantTests.setUp
    seed=base.CustomerAccountantTests.seed
    def prepare(self):
        self.seed(self.a)
        with cc.tenant(self.a) as c:
            ca.configure(c,True,True)
            ca.init(c);ca.synchronize(c,ca.discover(c,date(2026,1,1)))
    def choose(self,ctx):
        # Test driver deliberately switches cases; not a live AI response.
        rows=ctx["queue"]
        r=next((x for x in rows if not x["inspected"]),None)
        if r: tool="inspect_case"
        else:
            r=next((x for x in rows if not x["eligible"] and not x["investigated"]),None)
            if r: tool="investigate_case"
            else:
                r=rows[-1]
                tool="request_decision" if not r["eligible"] else "verify_work" if r["prepared"] else "prepare_work"
        return tool,{"case_id":r["case_id"]}
    def test_workspace_agent_switches_cases_and_resumes(self):
        self.prepare()
        with cc.tenant(self.a) as c:
            co.run(c,self.choose,max_steps=3)
            self.assertEqual(c.execute("SELECT COUNT(*) FROM coordinator_cases WHERE inspected=1").fetchone()[0],3)
            self.assertEqual(c.execute("SELECT COUNT(*) FROM customer_artifacts").fetchone()[0],0)
        with cc.tenant(self.a) as c:
            ca.run(c,as_of=date(2026,1,1),coordinator=self.choose)
            self.assertEqual(ca.overview(c)["counts"],{"needs_attention":1,"verified":7})
            self.assertEqual(ca.overview(c)["cash"],{"CAD":14000})
            self.assertEqual(co.status(c)["counts"]["inspect_case"],8)
            self.assertEqual(co.status(c)["counts"]["investigate_case"],1)
            self.assertEqual(co.status(c)["counts"]["verify_work"],7)
            self.assertEqual(co.status(c)["state"],"idle")
        with cc.tenant(self.b) as c: self.assertIsNone(co.status(c))
    def test_model_cannot_bypass_inspection_or_escalate_routine_work(self):
        self.prepare()
        with cc.tenant(self.a) as c:
            r=next(r for r in co.pending(c) if ca.outcome(r["kind"],json.loads(r["evidence"]))["type"]!="exception")
            co.init(c)
            with self.assertRaises(ValueError): co.execute(c,r,"verify_work")
            co.execute(c,r,"inspect_case");co.execute(c,r,"investigate_case")
            with self.assertRaises(ValueError): co.execute(c,r,"request_decision")
            self.assertEqual(c.execute("SELECT COUNT(*) FROM customer_artifacts").fetchone()[0],0)
            co.run(c,lambda ctx:("verify_work",{"case_id":"another-tenant-id"}))
            self.assertEqual(co.status(c)["state"],"retry")
            self.assertEqual(c.execute("SELECT COUNT(*) FROM customer_artifacts").fetchone()[0],0)
    def test_source_revision_resets_case_authority(self):
        self.prepare()
        with cc.tenant(self.a) as c:
            co.init(c)
            r=c.execute("SELECT * FROM customer_objectives WHERE kind='invoice' AND subject='A'").fetchone()
            co.execute(c,r,"inspect_case");co.execute(c,r,"prepare_work")
            with c:
                x=json.loads(c.execute("SELECT body FROM accounting_evidence WHERE id='A'").fetchone()[0]);x["balance"]="0"
                c.execute("UPDATE accounting_evidence SET body=? WHERE id='A'",(json.dumps(x),))
            ca.synchronize(c,ca.discover(c,date(2026,1,1)))
            with self.assertRaises(ValueError): co.execute(c,r,"verify_work")
            new=c.execute("SELECT * FROM customer_objectives WHERE id=?",(r["id"],)).fetchone()
            self.assertEqual(co.flags(c,new),(0,0,0))
            co.run(c,self.choose)
            self.assertEqual(ca.overview(c)["followups"],0)
    def test_investigation_returns_cross_source_evidence_not_raw_data(self):
        self.prepare()
        with cc.tenant(self.a) as c:
            co.init(c)
            # A payment case and a bank case share a real internal reference.
            tx=json.loads(c.execute("SELECT body FROM bank_transactions WHERE id='B1'").fetchone()[0]);tx["reference"]="private-ref";tx["name"]="private-company"
            p=dict(payment=dict(PaymentRefNum="private-ref"),candidates=[tx],mapped=None,payment_reference_count=1)
            g={("bookkeeping","bank","B1"):dict(transaction=tx),("reconciliation","payment","P"):p}
            ca.synchronize(c,g)
            r=c.execute("SELECT * FROM customer_objectives WHERE kind='payment'").fetchone()
            co.execute(c,r,"inspect_case")
            res=co.execute(c,r,"investigate_case")
            self.assertEqual(res["related"],{"bank:pending":1})
            self.assertEqual(res["candidate_count"],1)
            self.assertNotIn("private-ref",json.dumps(res));self.assertNotIn("private-company",json.dumps(res))
            ca.configure(c,False)
            with self.assertRaises(RuntimeError): co.execute(c,r,"request_decision")
    def test_native_gemini_adapter_uses_argument_schema_and_consent(self):
        import os,types
        from google import genai
        self.prepare()
        with cc.tenant(self.a) as c:
            co.init(c)
            fake=types.SimpleNamespace(function_calls=[types.SimpleNamespace(name="inspect_case",args={"case_id":"opaque"})])
            with patch.dict(os.environ,dict(COUNTARC_AI_CONSENT="yes",COUNTARC_AI_DAILY_CALLS="2",GEMINI_API_KEY="fake",GEMINI_MODEL="fake",COUNTARC_AI_RATES_CAD='{"gemini:fake":{"input":1,"output":2}}')),patch.object(genai,"Client") as client:
                mock=client.return_value.__enter__.return_value
                mock.models.generate_content.return_value=fake
                self.assertEqual(co.gemini(c,dict(queue=[])),("inspect_case",{"case_id":"opaque"}))
                config=mock.models.generate_content.call_args.kwargs["config"]
                self.assertEqual(config.tools[0].function_declarations[0].parameters_json_schema["required"],["case_id"])
                self.assertTrue(config.automatic_function_calling.disable)
                mock.models.generate_content.return_value=types.SimpleNamespace(function_calls=[])
                with self.assertRaises(ValueError): co.gemini(c,dict(queue=[]))
                with self.assertRaises(RuntimeError): co.gemini(c,dict(queue=[]))

