"""Integrated workspace exercise; synthetic records, never live OAuth or providers.
Run with DATABASE_URL to exercise real PostgreSQL persistence, otherwise SQLite.
"""
import io
import os
import tempfile
import uuid
from cryptography.fernet import Fernet
import customer_connections as cc
from customer_portal import create_app
from customer_sync import cycle
from test_file_imports import WAVE, SHOP, OFX
from test_month_close import ACCOUNTS, LEDGER


def run():
    with tempfile.TemporaryDirectory() as directory:
        os.environ.update(COUNTARC_CUSTOMER_DATA=directory, COUNTARC_TOKEN_KEY=Fernet.generate_key().decode(),
            COUNTARC_SESSION_KEY='synthetic-session-key-' * 3, COUNTARC_PUBLIC_URL='http://localhost:8081')
        user = cc.register_identity(dict(sub=str(uuid.uuid4()), email='smoke@example.invalid', email_verified=True))
        other = cc.register_identity(dict(sub=str(uuid.uuid4()), email='other@example.invalid', email_verified=True))
        client = create_app().test_client()
        assert client.get('/healthz').status_code == 200
        assert client.get('/app').status_code == 302
        client.get('/login')
        with client.session_transaction() as session:
            session['owner'] = user
            csrf = session['csrf']
        def post(path, data):
            response = client.post(path, data=dict(csrf=csrf, **data))
            assert response.status_code == 302, (path, response.status_code, response.data[:200])
        assert client.post('/app/settings', data={}).status_code == 403
        assert b'Tell us about your business' in client.get('/app').data
        post('/app/setup', dict(action='business',name='Synthetic Business',country='CA',currency='CAD',business_type='retail',year_end='12-31',start='2025-01-01'))
        assert b'Connect your software' in client.get('/app/setup').data
        post('/app/setup',dict(action='next'))
        assert b'Start your accountant' in client.get('/app/setup').data
        post('/app/setup',dict(action='activate'))
        for source, raw, name in [('wave', WAVE, 'ledger.csv'), ('shopify', SHOP, 'orders.csv'), ('bank', OFX, 'bank.ofx')]:
            post('/app/import', dict(source=source, confirmed='yes', file=(io.BytesIO(raw), name)))
        post('/app/import', dict(source='purchases', confirmed='yes', file=(io.BytesIO(
            b'date,supplier,invoice,cost,total,paid,currency\n2025-01-01,Mill,A1,4,5,2025-01-06,CAD\n'), 'purchases.csv')))
        post('/app/import', dict(source='counts', confirmed='yes', file=(io.BytesIO(
            b'date,cost,currency\n2025-01-01,15,CAD\n2025-02-01,10,CAD\n'), 'counts.csv')))
        post('/app/documents', dict(kind='receipt', file=(io.BytesIO(b'%PDF-1.4 synthetic receipt'), 'receipt.pdf')))
        post('/app/memory', dict(note='Wholesale payment terms are 30 days.'))
        post('/close/import', dict(month='2025-01',confirmed='yes',accounts=(io.BytesIO(ACCOUNTS),'accounts.csv'),ledger=(io.BytesIO(LEDGER),'ledger.csv')))
        cycle()
        for path in ['/app', '/app/work', '/app/approvals', '/app/payables', '/app/reports', '/app/documents', '/app/connections', '/app/settings', '/advanced']:
            response = client.get(path)
            assert response.status_code == 200, (path, response.status_code, response.data[:300])
        reports = client.get('/app/workpapers.json').json
        assert reports[0]['inventory']['provisional_cogs'] == 900
        assert b'Estimated cost of goods sold' in client.get('/app/work').data
        assert reports[0]['income'] == 10000 and reports[0]['expense'] == 500 and reports[0]['profit'] == 9500
        close=client.get('/close/2025-01.json').json
        assert close['profit']==15000 and close['assets']==165000 and close['final_close'] is False
        assert b'150.00' in client.get('/app/reports').data
        with cc.tenant(user) as database:
            document = database.execute('SELECT id,content FROM documents').fetchone()
            assert b'synthetic receipt' not in bytes(document[1])
            count = database.execute('SELECT COUNT(*) FROM customer_work_log').fetchone()[0]
        # Reopening the app and worker must preserve evidence and prevent duplicate work.
        cycle()
        with cc.tenant(user) as database:
            assert database.execute('SELECT COUNT(*) FROM customer_work_log').fetchone()[0] == count
            assert database.execute('SELECT note FROM business_memory').fetchone()[0].startswith('Wholesale')
        with client.session_transaction() as session:
            session['owner'] = other
        assert client.get('/app/documents/' + document[0]).status_code == 404
        assert client.post('/internal/cycle').status_code == 401
        print('Workspace registration identity, onboarding, imports, accounting, encrypted documents, persistence and isolation passed (' + ('PostgreSQL' if os.getenv('DATABASE_URL') else 'SQLite') + '). External OAuth and providers were not exercised.')


if __name__ == '__main__':
    run()

