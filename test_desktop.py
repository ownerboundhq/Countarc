import io
import os
from pathlib import Path
import tempfile
import unittest
from unittest.mock import patch
import desktop


class DesktopTests(unittest.TestCase):
    def test_local_unlock_import_and_restart(self):
        from test_file_imports import WAVE
        with tempfile.TemporaryDirectory() as folder, patch.dict(os.environ):
            os.environ.pop('DATABASE_URL',None)
            os.environ.pop('K_SERVICE',None)
            root=Path(folder)/'private'
            url=desktop.ORIGIN
            def start(key):
                client=desktop.build(root,key).test_client()
                self.assertEqual(client.get('/',base_url='http://wrong.local').status_code,403)
                self.assertEqual(client.get('/app',base_url=url).status_code,302)
                self.assertIn(b'Access key',client.get('/',base_url=url).data)
                def post(path,**fields):
                    with client.session_transaction(base_url=url) as s:
                        fields['csrf']=s['csrf']
                    return client.post(path,base_url=url,data=fields)
                self.assertEqual(post('/unlock',key='wrong').status_code,403)
                self.assertEqual(post('/unlock',key=key).status_code,302)
                self.assertEqual(post('/oauth/google/start').status_code,404)
                return client,post
            client,post=start('a'*32)
            post('/app/setup',action='business',name='Offline Mill',country='CA',currency='CAD',
                 business_type='retail',year_end='12-31',start='2025-01-01')
            self.assertIn(b'Bring your records',client.get('/app/setup',base_url=url).data)
            post('/app/setup',action='next')
            post('/app/setup',action='activate')
            post('/app/import',source='wave',confirmed='yes',file=(io.BytesIO(WAVE),'wave.csv'))
            self.assertEqual(client.get('/app/workpapers.json',base_url=url).json[0]['profit'],9500)
            client,post=start('b'*32)
            self.assertEqual(client.get('/app/workpapers.json',base_url=url).json[0]['profit'],9500)
            for page in ('overview','reports','payables','work','documents','approvals','settings'):
                self.assertEqual(client.get('/app/'+page,base_url=url).status_code,200)
            from test_month_close import ACCOUNTS, LEDGER
            resp=post('/close/import',month='2025-01',confirmed='yes',
                      accounts=(io.BytesIO(ACCOUNTS),'a.csv'),ledger=(io.BytesIO(LEDGER),'l.csv'))
            self.assertEqual(resp.status_code,302)

    @unittest.skipUnless(os.getenv('COUNTARC_BROWSER_TEST')=='yes','Requires Chromium')
    def test_browser_form_origin(self):
        import threading
        from playwright.sync_api import sync_playwright
        from werkzeug.serving import make_server
        with tempfile.TemporaryDirectory() as d,patch.dict(os.environ):
            os.environ.pop('DATABASE_URL',None)
            os.environ.pop('K_SERVICE',None)
            key='t'*32
            executable=os.getenv("COUNTARC_TEST_CHROMIUM")
            server=make_server('127.0.0.1',8083,desktop.build(Path(d)/'private',key))
            thread=threading.Thread(target=server.serve_forever,daemon=True)
            thread.start()
            try:
                with sync_playwright() as pw:
                    browser=pw.chromium.launch(executable_path=executable)
                    page=browser.new_page()
                    page.goto(desktop.ORIGIN)
                    page.fill('[name=key]',key)
                    page.click('button')
                    self.assertIn('Tell us about your business',page.inner_text('body'))
                    browser.close()
            finally:
                server.shutdown()
                server.server_close()
                thread.join(2)
