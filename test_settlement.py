import sqlite3, tempfile, unittest
from pathlib import Path
from settlement import init, apply_match, eligible, verify, lookup

class SettlementTests(unittest.TestCase):
    def setUp(self):
        self.temp=tempfile.TemporaryDirectory(); self.addCleanup(self.temp.cleanup)
        self.path=Path(self.temp.name)/'test.db'; self.c=sqlite3.connect(self.path); self.addCleanup(self.c.close)
        self.c.executescript('CREATE TABLE events(source TEXT,id TEXT,date TEXT,kind TEXT,amount INTEGER,tax INTEGER,ref TEXT,PRIMARY KEY(source,id)); CREATE TABLE journal(source TEXT,id TEXT,account TEXT,cents INTEGER);')
        init(self.c)
        for month in range(1,13):
            m=str(month); day=f'2025-{month:02}-01'; ref='P'+m
            self.c.executemany('INSERT INTO events VALUES(?,?,?,?,?,?,?)', [('shopify','s'+m,day,'sale',11300,1300,''),('shopify','f'+m,day,'fee',300,0,''),('shopify',m,day,'payout',11000,0,ref),('bank',m,day,'bank_deposit',11000,0,ref)])
            self.c.executemany('INSERT INTO journal VALUES(?,?,?,?)',[('shopify',i+m,a,v) for i,a,v in [('s','Processor clearing',11300),('s','Revenue',-10000),('s','Sales tax payable',-1300),('f','Processing fees',300),('f','Processor clearing',-300),('','Payouts in transit',11000),('','Processor clearing',-11000)]])
        self.c.commit()
    def body(self,m='1'): return dict(kind='shadow_reconcile',payout=m,deposit=m)
    def test_twelve_months(self):
        for m in map(str,range(1,13)):
            b=self.body(m); self.assertTrue(eligible(self.c,b)); self.assertTrue(verify(self.c,m,b,apply_match(self.c,m,b)))
        totals=dict(self.c.execute('SELECT account,SUM(cents) FROM journal GROUP BY account'))
        self.assertEqual(totals,{'Bank':132000,'Payouts in transit':0,'Processing fees':3600,'Processor clearing':0,'Revenue':-120000,'Sales tax payable':-15600})
        self.assertEqual(sum(totals.values()),0)
    def test_restart_no_duplicate(self):
        b=self.body(); apply_match(self.c,'1',b)
        with sqlite3.connect(self.path) as c:
            self.assertTrue(verify(c,'1',b,lookup(c,'1',b))); apply_match(c,'1',b)
            self.assertEqual(c.execute("SELECT COUNT(*) FROM journal WHERE source='bank'").fetchone()[0],2)
    def test_ambiguous_and_legacy(self):
        self.c.execute("INSERT INTO events VALUES('bank','extra','2025-01-01','bank_deposit',11000,0,'P1')")
        self.c.execute("UPDATE journal SET account='Bank' WHERE id='2' AND account='Payouts in transit'"); self.c.commit()
        for m in ['1','2']:
            self.assertFalse(eligible(self.c,self.body(m)))
            with self.assertRaises(ValueError): apply_match(self.c,m,self.body(m))
        self.assertEqual(self.c.execute('SELECT COUNT(*) FROM verified_matches').fetchone()[0],0)
    def test_atomic_rollback(self):
        self.c.execute("CREATE TRIGGER fail_bank BEFORE INSERT ON journal WHEN NEW.source='bank' BEGIN SELECT RAISE(ABORT,'fault'); END"); self.c.commit()
        with self.assertRaises(sqlite3.IntegrityError): apply_match(self.c,'1',self.body())
        self.assertIsNone(lookup(self.c,'1',self.body()))
        self.assertEqual(self.c.execute("SELECT COUNT(*) FROM journal WHERE source='bank'").fetchone()[0],0)
    def test_revalidation(self):
        b=self.body(); r=apply_match(self.c,'1',b)
        self.c.execute("UPDATE journal SET cents=1 WHERE source='bank' AND account='Bank'"); self.c.commit()
        self.assertFalse(verify(self.c,'1',b,r))
    def test_unauthorized_action(self):
        self.assertFalse(eligible(self.c,dict(kind='transfer',payout='1',deposit='1')))
        self.assertFalse(eligible(self.c,dict(**self.body(),amount=1)))
        self.assertFalse(eligible(self.c,self.body('missing')))
