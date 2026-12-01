import json
import os
import sqlite3
import tempfile
import unittest
from decimal import Decimal
from unittest.mock import patch
import model_runtime as mr


class AllowanceTests(unittest.TestCase):
    def test_reservation_survives_restart_and_blocks_overrun(self):
        with tempfile.TemporaryDirectory() as folder, patch.dict(os.environ,COUNTARC_AI_MONTHLY_CAD='0.01'):
            path=folder+'/budget.sqlite'
            c=sqlite3.connect(path)
            key=mr.reserve(c,'openai','fixture',6000)
            c.close()
            c=sqlite3.connect(path)
            with self.assertRaises(mr.BudgetExhausted): mr.reserve(c,'gemini','fixture',5000)
            mr.settle(c,key,(1000,1000),(Decimal('1'),Decimal('2')))
            mr.reserve(c,'gemini','fixture',6000)
            with self.assertRaises(mr.BudgetExhausted): mr.reserve(c,'openai','fixture',2000)
            c.close()

    def test_usage_overrun_stops_future_requests(self):
        c=sqlite3.connect(':memory:')
        self.addCleanup(c.close)
        key=mr.reserve(c,'openai','fixture',100)
        with self.assertRaises(mr.BudgetExhausted): mr.settle(c,key,(1000,0),(Decimal('1'),Decimal('1')))
        with self.assertRaises(mr.BudgetExhausted): mr.reserve(c,'openai','fixture',1)

    def test_openai_dispatch_retains_reservation_on_timeout(self):
        import customer_connections as cc
        import agent_core
        with tempfile.TemporaryDirectory() as folder, patch.dict(os.environ,{
            'COUNTARC_CUSTOMER_DATA':folder,'COUNTARC_AI_PROVIDER':'openai',
            'OPENAI_API_KEY':'fixture','OPENAI_MODEL':'fixture',
            'COUNTARC_AI_RATES_CAD':'{"openai:fixture":{"input":1,"output":2}}',
            'COUNTARC_AI_MONTHLY_CAD':'2','COUNTARC_AI_CONSENT':'yes','COUNTARC_AI_DAILY_CALLS':'10'}):
            os.chmod(folder,0o700)
            c=sqlite3.connect(':memory:')
            self.addCleanup(c.close)
            agent_core.init(c)
            response={'choices':[{'message':{'tool_calls':[{'type':'function','function':{'name':'inspect_case','arguments':'{"case_id":"case"}'}}]}}],
                      'usage':{'prompt_tokens':100,'completion_tokens':20}}
            with patch.object(cc,'request_json',return_value=response) as send:
                self.assertEqual(mr.choose(c,{}, {'inspect_case':'Inspect'}),('inspect_case',{'case_id':'case'}))
                payload=json.loads(send.call_args.args[2])
                self.assertFalse(payload['store'])
                self.assertFalse(payload['parallel_tool_calls'])
                self.assertEqual(payload['max_completion_tokens'],512)
            with patch.object(cc,'request_json',side_effect=TimeoutError):
                with self.assertRaises(TimeoutError): mr.choose(c,{}, {'inspect_case':'Inspect'})
            with cc.registry() as registry:
                self.assertEqual(registry.execute("SELECT COUNT(*) FROM model_allowance WHERE state='reserved'").fetchone()[0],1)


if __name__=='__main__': unittest.main()
