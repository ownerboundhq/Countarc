import sqlite3,unittest
from execution import enqueue,execute
class Adapter:
    def __init__(self): self.records={}; self.calls=0
    def lookup(self,key,body): return self.records.get(key)
    def apply(self,key,body):
        self.calls+=1; self.records[key]=body; return body
    def verify(self,key,body,receipt): return self.records.get(key)==body==receipt
class Tests(unittest.TestCase):
    def test_closed_loop(self):
        c=sqlite3.connect(":memory:"); a=Adapter(); k=enqueue(c,{"kind":"test"})
        self.assertEqual(execute(c,k,a,lambda b:False),"blocked")
        self.assertEqual(a.calls,0)
        self.assertEqual(execute(c,k,a,lambda b:True),"verified")
        self.assertEqual(execute(c,k,a,lambda b:True),"verified")
        self.assertEqual(a.calls,1)
    def test_ambiguous_write(self):
        c=sqlite3.connect(":memory:"); a=Adapter(); k=enqueue(c,{"kind":"test"})
        def fail(key,body): a.records[key]=body; raise TimeoutError()
        a.apply=fail
        self.assertEqual(execute(c,k,a,lambda b:True),"retry_lookup")
        self.assertEqual(execute(c,k,a,lambda b:True),"verified")
