import unittest,tempfile,sqlite3
from pathlib import Path
from unittest.mock import patch
import app,worker,autonomous
from execution import enqueue,execute
class AutonomousTests(unittest.TestCase):
    def test_cycle(self):
        with tempfile.TemporaryDirectory() as d:
            root=Path(d)
            for source,kind in [('shopify','payout'),('bank','bank_deposit')]:
                folder=root/source; folder.mkdir()
                (folder/'test.csv').write_text('id,date,kind,amount,tax,ref\n1,2026-01-01,'+kind+',10.00,0,P1\n')
            with patch.object(app,'DB',str(root/'test.db')),patch.object(worker,'ROOT',root),patch.dict('os.environ',{'SHOPIFY_ACCESS_TOKEN':'','GEMINI_API_KEY':''}):
                autonomous.cycle()
                autonomous.cycle()
                c=app.db()
                try:
                    self.assertEqual(c.execute("SELECT COUNT(*) FROM actions WHERE state='verified'").fetchone()[0],1)
                    self.assertEqual(c.execute("SELECT COUNT(*) FROM verified_matches").fetchone()[0],1)
                    self.assertEqual(c.execute("SELECT SUM(cents) FROM journal").fetchone()[0],0)
                finally: c.close()
    def test_unknown_outcome(self):
        class Adapter:
            def lookup(self,key,body): return None
            def apply(self,key,body): raise TimeoutError()
        with sqlite3.connect(':memory:') as c:
            key=enqueue(c,{'kind':'test'})
            self.assertEqual(execute(c,key,Adapter(),lambda b:True),'retry_lookup')
            self.assertEqual(execute(c,key,Adapter(),lambda b:True),'needs_review')
            self.assertEqual(c.execute('SELECT state FROM actions WHERE id=?',(key,)).fetchone()[0],'needs_review')
