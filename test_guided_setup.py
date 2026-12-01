import os
import tempfile
import unittest
from unittest.mock import patch
from cryptography.fernet import Fernet
import customer_connections as cc
from customer_portal import create_app


class GuidedSetup(unittest.TestCase):
    def setUp(self):
        self.tmp=tempfile.TemporaryDirectory();self.addCleanup(self.tmp.cleanup)
        env=patch.dict(os.environ,dict(COUNTARC_CUSTOMER_DATA=self.tmp.name,
            COUNTARC_TOKEN_KEY=Fernet.generate_key().decode(),COUNTARC_SESSION_KEY='test-session-key'*4,
            COUNTARC_PUBLIC_URL='http://localhost:8081'))
        env.start();self.addCleanup(env.stop)
        self.user=cc.register_identity(dict(sub='setup-user',email='setup@example.invalid',email_verified=True))
        self.client=create_app().test_client();self.client.get('/login')
        with self.client.session_transaction() as s:s['owner']=self.user;self.csrf=s['csrf']
    def post(self,**data):
        return self.client.post('/app/setup',data=dict(csrf=self.csrf,**data),follow_redirects=True)
    def business(self,**overrides):
        d=dict(action='business',name='Example',country='CA',currency='CAD',business_type='services',year_end='06-30',start='2025-01-01');d.update(overrides)
        return self.post(**d)
    def test_resume_validation_and_activate_once(self):
        self.assertIn(b'Tell us about your business',self.client.get('/app').data)
        self.business(country='US')
        with cc.tenant(self.user) as c:self.assertIsNone(c.execute('SELECT * FROM business_profile').fetchone())
        self.assertIn(b'Connect your software',self.business().data)
        self.assertIn(b'Connect your software',self.client.get('/app').data)
        self.assertIn(b'Start your accountant',self.post(action='next').data)
        self.post(action='activate')
        with cc.tenant(self.user) as c:
            self.assertEqual(c.execute('SELECT step FROM setup_progress').fetchone()[0],4)
            self.assertEqual(c.execute('SELECT year_end FROM business_profile').fetchone()[0],'06-30')
            self.assertIsNotNone(c.execute('SELECT requested FROM work_requests').fetchone())
        self.post(action='business',name='Overwrite')
        with cc.tenant(self.user) as c:self.assertEqual(c.execute('SELECT name FROM business_profile').fetchone()[0],'Example')
    def test_csrf_and_unauthenticated_activation(self):
        self.assertEqual(self.client.post('/app/setup',data={'action':'activate'}).status_code,403)
        with self.client.session_transaction() as s:s.pop('owner')
        result=self.client.post('/app/setup',data={'action':'activate','csrf':self.csrf})
        self.assertEqual(result.status_code,302)
        self.assertEqual(result.location,'/login')
        with cc.tenant(self.user) as c:
            from workspace import init
            init(c)
            self.assertIsNone(c.execute('SELECT requested FROM work_requests').fetchone())
    def test_readiness_does_not_report_missing_dependencies_as_healthy(self):
        with patch('firebase_login.config',return_value=None),patch.object(cc,'configured',return_value=False):
            self.assertEqual(self.client.get('/readyz').status_code,503)
        with patch('firebase_login.config',return_value={'projectId':'test'}):
            self.assertEqual(self.client.get('/readyz').status_code,200)
            with patch.object(cc,'registry',side_effect=RuntimeError('secret connection text')):
                result=self.client.get('/readyz')
                self.assertEqual(result.status_code,503)
                self.assertNotIn(b'secret connection text',result.data)

