import os
import time
import unittest
from unittest.mock import patch
import customer_connections as cc
import customer_accountant as ca
import customer_sync as worker
import test_customer_accountant as base


class WorkerTests(unittest.TestCase):
    setUp=base.CustomerAccountantTests.setUp

    def test_paused_accountant_does_not_call_providers(self):
        with cc.tenant(self.a) as c:
            ca.configure(c,False)
            cc.save_connection(c,'plaid','fixture-item',{'access_token':'fixture'},0)
        with patch.object(cc,'sync_bank',side_effect=AssertionError('Unexpected provider read')):
            self.assertEqual(cc.tick(self.a),'paused')

    def test_claim_survives_restart_and_stale_worker_cannot_release_new_lease(self):
        first=worker.claim(self.a,False)
        self.assertTrue(first)
        self.assertIsNone(worker.claim(self.a,True))
        with cc.registry() as c: c.execute('UPDATE worker_queue SET lease_until=0 WHERE owner=?',(self.a,))
        second=worker.claim(self.a,True)
        worker.finish(self.a,first,False)
        self.assertIsNone(worker.claim(self.a,True))
        worker.finish(self.a,second,True)
        self.assertIsNone(worker.claim(self.a,True))

    def test_global_pause_leaves_queue_untouched(self):
        with patch.dict(os.environ,COUNTARC_WORKER_PAUSED='yes'),patch.object(cc,'tick') as tick:
            self.assertEqual(worker.cycle()['status'],'paused')
            tick.assert_not_called()

    def test_newly_authorized_source_wakes_healthy_worker(self):
        for owner in (self.a,self.b):
            worker.finish(owner,worker.claim(owner,False),False)
        with cc.tenant(self.a) as c:
            cc.save_connection(c,'wave','fixture-company',{'access_token':'fixture'},0)
        with patch.object(cc,'tick',return_value='idle') as tick:
            result=worker.cycle()
        self.assertEqual(result['completed'],1)
        self.assertEqual(result['skipped'],1)
        tick.assert_called_once_with(self.a)

    def test_claim_failure_does_not_stop_other_customers(self):
        real_claim=worker.claim
        def claim(owner,requested):
            if owner==self.a:
                raise RuntimeError('fixture registry error')
            return real_claim(owner,requested)
        with patch.object(worker,'claim',side_effect=claim),patch.object(cc,'tick',return_value='inactive') as tick:
            result=worker.cycle()
        self.assertEqual(result['failed'],1)
        self.assertEqual(result['completed'],1)
        self.assertEqual(result['status'],'needs_attention')
        tick.assert_called_once_with(self.b)
