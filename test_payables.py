import unittest
from datetime import date
import payables


class PayableTests(unittest.TestCase):
    def test_partial_bill_due_date_and_exact_balance(self):
        e=dict(provider='quickbooks',as_of='2026-11-30',bill=dict(Balance='113.00',TotalAmt='226.00',
            CurrencyRef={'value':'CAD'},DueDate='2026-11-25',TxnDate='2026-11-01',VendorRef={'value':'vendor'},DocNumber='INV-1'))
        result=payables.outcome(e)
        self.assertEqual((result['balance_cents'],result['days_until_due'],result['bucket']),(11300,-5,'overdue'))
        self.assertFalse(result['payment_verified'])
        e['bill']['Balance']='0'
        self.assertEqual(payables.outcome(e)['bucket'],'paid')
        e['bill']['Balance']='226.01'
        with self.assertRaises(ValueError): payables.outcome(e)

    def test_xero_draft_excluded_and_conflicting_paid_balance_rejected(self):
        e=dict(provider='xero',as_of='2026-11-30',bill=dict(Type='ACCPAY',Status='DRAFT'))
        self.assertEqual(payables.outcome(e)['type'],'excluded_bill')
        e['bill'].update(Status='PAID',AmountDue='1',Total='100',CurrencyCode='CAD',DueDate='2026-12-02',Date='2026-11-01',Contact={'ContactID':'vendor'})
        with self.assertRaises(ValueError): payables.outcome(e)
        e['bill']['Status']='AUTHORISED'
        self.assertEqual(payables.outcome(e)['bucket'],'due_within_7_days')
        self.assertEqual(payables.xero_date('/Date(0+0000)/'),'1970-01-01')
