import base64
from datetime import date,timedelta
import os
import time
import unittest
from unittest.mock import patch
from urllib.parse import urlsplit,parse_qs
import canada
import controller as ctl
import customer_connections as cc
import customer_accountant as ca
import finance_portal
import invoice_mail as mail
import subscriptions
import wave_post
import workspace
import month_close as mc
import test_customer_connections as fixture
from test_month_close import ACCOUNTS, LEDGER


class FinanceTests(unittest.TestCase):
    setUp=fixture.Connections.setUp

    def setup_business(self,c):
        finance_portal.setup(c)
        ca.configure(c,True)
        with c:
            c.execute("INSERT INTO business_profile VALUES(1,'Mill','CA','CAD','12-31',1)")

    def test_annual_and_mutation(self):
        with cc.tenant(self.a) as c:
            self.setup_business(c)
            feed={'bank:one':{'transactions':[]}}
            for m in range(1,13):
                month='2025-%02d'%m
                evidence=mc.normalized(month,'CAD',ACCOUNTS,LEDGER.replace(b'2025-01',month.encode()),True)
                for a in evidence['accounts'].values():
                    delta=a['closing']-a['opening']
                    for k in ('opening','closing','bank_opening','bank_closing'):
                        if a[k] is not None:
                            a[k]+=delta*(m-1)
                rev=ca.digest(evidence)
                mc.init(c)
                with c:
                    c.execute('INSERT INTO close_imports VALUES(?,?,?,?)',(month,rev,ca.encode(evidence),time.time()))
                    c.execute('INSERT INTO close_current VALUES(?,?)',(month,rev))
                for line in evidence['lines']:
                    if line['account']=='cash':
                        feed['bank:one']['transactions'].append(dict(id=month+line['entry'],date=line['date'],
                            cents=line['cents'],reference=ca.digest(line['entry'])))
            ctl.save(c,'bank','cash',dict(name='Cash',source='bank:one'))
            for k,name in (('sales','Sales'),('fees','Fees')):
                ctl.save(c,'class',k,dict(name=name,group='operating'))
            with patch.object(ctl.fi,'active',return_value=feed):
                result=ctl.run(c)
                y=result['years'][0]
                self.assertEqual(y['status'],'prepared')
                self.assertEqual(y['profit'],180000)
                self.assertEqual(y['closing_cash']-y['opening_cash'],420000)
                self.assertEqual(sum(n for _,n in y['closing_proposal']),0)
                self.assertEqual(ctl.run(c),result)
                self.assertEqual(len(result['closes']),13)
                self.assertTrue(all(x['state']=='closed locally' for x in result['closes']))
                ctl.save(c,'class','fees',dict(name='Fees',group='financing'))
                changed=ctl.run(c)
                first=changed['closes'][0]
                self.assertEqual(first['state'],'restatement required')
                ctl.decision(c,dict(first,reason='Reclassified bank fees'))
                self.assertEqual(ctl.run(c)['closes'][0]['state'],'closed locally')
                ctl.save(c,'class','fees',dict(name='Fees',group='operating'))
                self.assertEqual(c.execute('SELECT COUNT(*) FROM retained_closes').fetchone()[0],14)
                with c:
                    old=c.execute("SELECT evidence FROM close_imports WHERE month='2025-02'").fetchone()[0]
                    import json
                    invalid=json.loads(old)
                    invalid['accounts']['cash']['opening']+=10
                    c.execute("UPDATE close_imports SET evidence=? WHERE month='2025-02'",(ca.encode(invalid),))
                self.assertIn('opening_balance_discontinuity',[x['code'] for x in ctl.run(c)['months'][1]['issues']])
                with c:
                    c.execute("UPDATE close_imports SET evidence=? WHERE month='2025-02'",(old,))
                self.assertEqual(ctl.forecast(result['months'],date(2026,1,2))['history_weeks'],13)
                rows=feed['bank:one']['transactions']
                rows.append(dict(rows[0],id='duplicate'))
                broken=ctl.run(c)
                self.assertTrue(broken['anomalies'])
                self.assertEqual(broken['years'][0]['status'],'blocked')
                rows.pop()
                with c:
                    c.execute("DELETE FROM close_current WHERE month='2025-03'")
                self.assertEqual(ctl.run(c)['years'][0]['missing'],['2025-03'])

    def test_bank_reference_and_ledger_tax_draft(self):
        import file_imports as fi
        from test_file_imports import OFX
        _,body=fi.bank(OFX.replace(b'<FITID>1',b'<REFNUM>receipt17<FITID>1'))
        self.assertEqual(body['transactions'][0]['reference'],ca.digest('receipt17'))
        raw=b'entry_id,date,account_id,debit,credit,bank_reference\nA,2025-01-02,cash,1000,0,receipt17\nA,2025-01-02,sales,0,1000,\n'
        evidence=mc.normalized('2025-01','CAD',ACCOUNTS,raw,True)
        matches,issues=ctl.reconcile(evidence,{'bank:one':body},{'cash':dict(source='bank:one',name='Cash')})
        self.assertEqual(len(matches),1)
        self.assertTrue(issues)
        with cc.tenant(self.a) as c:
            self.setup_business(c)
            accounts=[]
            for k,kind,line,amount in [('sales','income','101',-10000),('hst','liability','103',-1300),('itc','asset','106',520)]:
                ctl.save(c,'gst_account',k,dict(name=k,type=kind,line=line))
                accounts.append(dict(id=k,name=k,type=kind,movement=amount))
            report=dict(months=[dict(month='2025-01',issues=[],accounts=accounts)])
            draft=canada.ledger_draft(c,report)[0]
            self.assertEqual(draft['amounts']['109'],780)
            self.assertFalse(draft['issues'])
            accounts.pop()
            self.assertTrue(canada.ledger_draft(c,report)[0]['issues'])

    def test_cra_workpapers(self):
        tax=canada.prepare('gst',b'date,reference,line,amount\n2025-01-01,S1,101,1000\n2025-01-01,S1,103,130\n2025-01-01,B1,106,52\n2025-01-01,I1,110,80\n','2025-01-01','2025-01-31')
        self.assertEqual(tax['totals']['109'],7800)
        self.assertEqual(tax['totals']['114'],200)
        row='2025-01-03,E1,P1,1000,120,50,0,15,50,0,21,10\n'
        headers=','.join(canada.HEADERS['payroll'])+'\n'
        payroll=canada.prepare('payroll',(headers+row).encode(),'2025-01-01','2025-01-31')
        self.assertEqual(payroll['totals']['net'],80500)
        self.assertEqual(payroll['totals']['remittance'],25600)
        self.assertEqual(sum(x[1] for x in payroll['journal']),0)
        for data in (row+row,row.replace('120','1300'),row.replace('E1','111222333')):
            with self.assertRaises(ValueError):
                canada.prepare('payroll',(headers+data).encode(),'2025-01-01','2025-01-31')

    def test_gmail_scoped_dedup(self):
        with cc.tenant(self.a) as c,patch.dict(os.environ,GMAIL_CLIENT_ID='client',GMAIL_CLIENT_SECRET='secret'):
            self.setup_business(c)
            url=mail.start(self.a,'browser')
            params=parse_qs(urlsplit(url).query)
            self.assertEqual(params['scope'],[mail.SCOPE])
            state=cc.consume('gmail',params['state'][0],'browser',self.a)
            with patch.object(mail,'token',return_value=dict(access_token='token',scope=mail.SCOPE,refresh_token='r',expires_in=3600)):
                mail.connect(c,'code',state['verifier'])
            raw=b'%PDF-1.4 invoice'
            def fake(path,headers):
                if path.endswith('labels'):
                    return dict(labels=[dict(name='Countarc',id='label')])
                if 'messages?' in path:
                    self.assertIn('labelIds=label',path)
                    return dict(messages=[dict(id='m')])
                if 'attachments/' in path:
                    return dict(data=base64.urlsafe_b64encode(raw).decode())
                return dict(id='m',labelIds=['label'],payload=dict(parts=[dict(filename='bill.pdf',partId='1',body=dict(size=len(raw),attachmentId='a'))]))
            with patch.object(cc,'request_json',side_effect=fake):
                for _ in range(2):
                    c.execute('UPDATE mail_auth SET next_at=0')
                    mail.sync(c)
            self.assertEqual(c.execute('SELECT COUNT(*) FROM documents').fetchone()[0],1)
            self.assertEqual(c.execute('SELECT status FROM mail_auth').fetchone()[0],'current')

    def test_checkout(self):
        with cc.tenant(self.a) as c,patch.dict(os.environ,STRIPE_SECRET_KEY='test',COUNTARC_STRIPE_PRICE='price_test',COUNTARC_PUBLIC_URL='https://example.test'):
            self.setup_business(c)
            mock={'id':'cs_test','url':'https://checkout.stripe.com/test','status':'open','customer':'cus_test'}
            with patch.object(subscriptions,'api',side_effect=[dict(id='cus_test'),dict(data=[]),mock,dict(data=[]),mock]) as api:
                for _ in range(2):
                    self.assertEqual(subscriptions.session_url(c,self.a),mock['url'])
                self.assertEqual(api.call_args_list[2].args[1]['line_items[0][price]'],'price_test')
            with patch.object(subscriptions,'api',return_value=dict(data=[dict(customer='cus_test',status='active',items=dict(data=[dict(price=dict(id='price_test'))]))])):
                with self.assertRaises(ValueError):
                    subscriptions.session_url(c,self.a)
            with self.assertRaises(ValueError):
                subscriptions.checked('https://other.test','checkout.stripe.com')

    def test_wave_unknown_outcome_not_resent(self):
        with cc.tenant(self.a) as c,patch.dict(os.environ,COUNTARC_WAVE_WRITE='yes',COUNTARC_WAVE_BUSINESS='org'):
            self.setup_business(c)
            cc.save_connection(c,'wave','org',dict(access_token='a'),time.time()+600)
            with c:
                c.execute("UPDATE connections SET state='ready'")
                c.execute("INSERT INTO source_sync VALUES('wave',?,'test')",(time.time(),))
                entry=dict(fields=dict(category='Freight',date='2025-01-01',supplier='Mill',invoice='test'),
                    payment='payment',lines=[['Freight',500],['Bank',-500]])
                c.execute("INSERT INTO supplier_journals VALUES('d','k','payment',?,1)",(cc.seal(entry),))
            form=dict(document='d',bank='bank',expense='expense',confirmed='yes')
            with patch.object(wave_post,'accounts',return_value={k:dict(name=k,kind=k) for k in ['bank','expense']}):
                form['revision']=ca.digest(wave_post.preview(c,form))
                with patch.object(cc,'request_json',side_effect=TimeoutError) as remote:
                    for _ in range(2):
                        with self.assertRaises(ValueError):
                            wave_post.post(c,form)
                    self.assertEqual(remote.call_count,1)
                    self.assertEqual(c.execute('SELECT state FROM wave_postings').fetchone()[0],'unresolved')
