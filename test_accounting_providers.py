import unittest,sqlite3,os
from unittest.mock import patch
from decimal import Decimal
from accounting_providers import QuickBooks,Xero,Wave,sync,configured,REGISTRY
class Providers(unittest.TestCase):
    def setUp(self):
        self.c=sqlite3.connect(":memory:"); self.addCleanup(self.c.close)
    def test_quickbooks_pagination(self):
        adapter=QuickBooks("123","test","sandbox")
        first=[dict(Id=str(i),Name="Cash") for i in range(100)]
        with patch("accounting_providers.get_json",side_effect=[{"QueryResponse":{"Account":first}},{"QueryResponse":{"Account":[{"Id":"100","Name":"Sales"}]}},{"QueryResponse":{"Invoice":[{"Id":"I","CurrencyRef":{"value":"CAD"},"DueDate":"2025-01-01","Balance":Decimal("12.34")}]}}]) as g:
            self.assertEqual(sync(self.c,adapter)["accounts"],101)
            self.assertIn("STARTPOSITION+101",g.call_args_list[1].args[0])
        self.assertEqual(self.c.execute("SELECT COUNT(*) FROM accounting_evidence").fetchone()[0],102)
    def test_xero(self):
        adapter=Xero("12345678-1234-1234-1234-123456789abc","test")
        with patch("accounting_providers.get_json",side_effect=[{"Accounts":[{"AccountID":"A","Name":"Bank"}]},{"Invoices":[{"InvoiceID":"I","Type":"ACCREC","CurrencyCode":"CAD","AmountDue":Decimal("12.34"),"Status":"AUTHORISED","DueDateString":"2025-01-01T00:00:00"}]}]) as g:
            self.assertEqual(sync(self.c,adapter)["invoices"],1)
            self.assertEqual(g.call_args_list[0].args[1]["Xero-Tenant-Id"],adapter.company)
    def test_wave_and_failed_refresh(self):
        adapter=Wave("company","test")
        def response(key,nodes):
            return {"business":{"id":"company",key:{"pageInfo":{"currentPage":1,"totalPages":1},"edges":[{"node":n} for n in nodes]}}}
        with patch("accounting_providers.graphql",side_effect=[response("accounts",[{"id":"A","name":"Cash"}]),response("invoices",[{"id":"I","currency":{"code":"CAD"},"dueDate":"2025-01-01","amountDue":{"value":"12.34"},"status":"UNPAID"}])]):
            self.assertEqual(sync(self.c,adapter)["accounts"],1)
        before=self.c.execute("SELECT * FROM accounting_evidence").fetchall()
        with patch("accounting_providers.graphql",side_effect=[response("accounts",[]),TimeoutError()]):
            with self.assertRaises(TimeoutError): sync(self.c,adapter)
        self.assertEqual(self.c.execute("SELECT * FROM accounting_evidence").fetchall(),before)
        with self.assertRaises(ValueError): sync(self.c,QuickBooks("123","test","sandbox"))
    def test_unsupported_provider_fails_closed(self):
        with patch.dict(os.environ,{"COUNTARC_ACCOUNTING_PROVIDER":"unsupported","COUNTARC_ACCOUNTING_READ_CONSENT":"yes"}):
            with self.assertRaises(ValueError): configured()
        with patch.dict(os.environ,{"COUNTARC_ACCOUNTING_PROVIDER":"wave","COUNTARC_ACCOUNTING_READ_CONSENT":"no"}):
            with self.assertRaises(RuntimeError): configured()
    def test_duplicate_id_snapshot_rejected(self):
        adapter=QuickBooks("123","test","sandbox")
        with patch("accounting_providers.get_json",return_value={"QueryResponse":{"Account":[{"Id":"A","Name":"Cash"},{"Id":"A","Name":"Duplicate"}]}}):
            with self.assertRaises(ValueError): sync(self.c,adapter)
        self.assertEqual(self.c.execute("SELECT COUNT(*) FROM accounting_evidence").fetchone()[0],0)
