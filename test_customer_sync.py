import os
import time
import unittest
from unittest.mock import patch
import customer_connections as cc
import customer_sync as worker
import test_customer_connections as fixtures
from workspace import init, queue


class WorkerTests(unittest.TestCase):
    setUp = fixtures.Connections.setUp

    def test_pause_prevents_provider_calls(self):
        with patch.dict(os.environ, {"COUNTARC_WORKER_PAUSED": "yes"}), patch.object(cc, "tick") as tick:
            self.assertEqual(worker.cycle()["status"], "paused")
            tick.assert_not_called()

    def test_failure_does_not_hide_other_customer_success(self):
        def tick(owner):
            if owner == self.a:
                raise RuntimeError("synthetic failure")
        with patch.dict(os.environ, {"COUNTARC_WORKER_PAUSED": "no"}), patch.object(cc, "tick", side_effect=tick):
            result = worker.cycle()
        self.assertEqual(result["status"], "partial_failure")
        self.assertEqual(result["processed"], 1)
        self.assertEqual(result["failed"], 1)
        with cc.tenant(self.a) as c:
            self.assertEqual(c.execute("SELECT state FROM worker_status").fetchone()[0], "needs_attention")
            self.assertIsNone(c.execute("SELECT finished FROM worker_success").fetchone())
        with cc.tenant(self.b) as c:
            self.assertEqual(c.execute("SELECT state FROM worker_status").fetchone()[0], "idle")
            self.assertIsNotNone(c.execute("SELECT finished FROM worker_success").fetchone())

    def test_new_work_request_is_not_discarded(self):
        with cc.tenant(self.a) as c:
            init(c)
            queue(c)
        def tick(owner):
            if owner == self.a:
                with cc.tenant(owner) as c:
                    c.execute("INSERT OR REPLACE INTO work_requests VALUES(1,?)", (time.time()+60,))
        with patch.dict(os.environ, {"COUNTARC_WORKER_PAUSED": "no"}), patch.object(cc, "tick", side_effect=tick):
            self.assertEqual(worker.cycle()["status"], "completed")
        with cc.tenant(self.a) as c:
            self.assertIsNotNone(c.execute("SELECT requested FROM work_requests").fetchone())
