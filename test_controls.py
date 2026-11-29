import unittest,sqlite3
from controls import init,propose,decide
from statements import statements
class Controls(unittest.TestCase):
    def test_approval(self):
        c=sqlite3.connect(":memory:"); c.row_factory=sqlite3.Row
        c.execute("CREATE TABLE exceptions(source TEXT,id TEXT,reason TEXT)")
        c.execute("INSERT INTO exceptions VALUES('bank','1','unknown')")
        key=propose(c,"bank","1",{"action":"review"})
        self.assertEqual(decide(c,key,"operator",True),"approved_for_review")
        with self.assertRaises(ValueError): decide(c,key,"operator",True)
        c.close()
    def test_statement(self):
        r=statements([("1","cash",100),("1","sales",-100)],{"cash":"asset","sales":"income"})
        self.assertEqual(r["net_income"],100)
        self.assertTrue(r["balance_sheet_balanced"])
        with self.assertRaises(ValueError): statements([("1","cash",100)],{"cash":"asset"})
