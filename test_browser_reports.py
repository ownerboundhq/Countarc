import tempfile,unittest,threading,os
from pathlib import Path
from http.server import BaseHTTPRequestHandler,ThreadingHTTPServer
from contextlib import closing
from unittest.mock import patch
from test_file_imports import WAVE
import browser_reports as br,customer_connections as cc,customer_accountant as ca,file_imports as fi
from local_files import OWNER
class Site(BaseHTTPRequestHandler):
    def do_GET(self):
        if self.path=="/report":
            data=b'<h1>Account Transactions</h1><p>Example company</p><p>All history CAD</p><button onclick="document.getElementById('+"'csv'".encode()+b').hidden=false">Export</button><a hidden id=csv href="/download">CSV</a>'
            self.send_response(200);self.send_header("Content-Type","text/html");self.end_headers();self.wfile.write(data)
        elif self.path=="/download":
            self.send_response(200);self.send_header("Content-Type","text/csv");self.send_header("Content-Disposition",'attachment; filename="report.csv"');self.end_headers();self.wfile.write(WAVE)
        else: self.send_error(404)
    def log_message(self,*a): pass
class BrowserReports(unittest.TestCase):
    def setUp(self):
        t=tempfile.TemporaryDirectory();self.addCleanup(t.cleanup);self.root=Path(t.name)
        p=patch.dict(os.environ,{"COUNTARC_CUSTOMER_DATA":t.name});p.start();self.addCleanup(p.stop)
        self.plan=dict(url="https://example.waveapps.com/report",company="Example company",report="Account Transactions",period="All history CAD",signed=False)
    def test_policy(self):
        for url in ("http://waveapps.com/report","https://waveapps.com.evil.test/report","https://evil.test/report","https://user@waveapps.com/report"):
            with self.assertRaises(ValueError): br.validate(dict(self.plan,url=url))
    def test_durable_job(self):
        with closing(cc.tenant(OWNER)) as c:
            self.assertEqual(br.tick(c,self.plan,lambda:WAVE,now=1000),"paused")
            ca.configure(c,True)
            self.assertEqual(br.tick(c,self.plan,lambda:WAVE,now=1000),"imported")
            self.assertEqual(fi.reports(c)[0]["profit"],9500)
            self.assertEqual(br.tick(c,self.plan,lambda:self.fail("Duplicate retrieval"),now=1001),"imported")
            self.assertEqual(br.tick(c,self.plan,lambda:b"invalid",now=100000),"needs_attention")
            self.assertEqual(fi.reports(c)[0]["profit"],9500)
            self.assertEqual(br.tick(c,self.plan,lambda:self.fail("Needs owner attention"),now=200000),"needs_attention")
    @unittest.skipUnless(os.getenv("COUNTARC_BROWSER_TEST")=="yes","Requires installed Chromium")
    def test_actual_browser_download_and_import(self):
        server=ThreadingHTTPServer(("127.0.0.1",0),Site)
        thread=threading.Thread(target=server.serve_forever,daemon=True);thread.start()
        try:
            plan=dict(self.plan,url=f"http://127.0.0.1:{server.server_port}/report")
            profile=self.root/"profile"
            executable=os.getenv("COUNTARC_TEST_CHROMIUM")
            raw=br.acquire(plan,profile,fixture=True,executable=executable)
            self.assertEqual(raw,WAVE)
            with closing(cc.tenant(OWNER)) as c:
                ca.configure(c,True);self.assertEqual(br.tick(c,plan,lambda:raw),"imported")
                self.assertEqual(fi.reports(c)[0]["profit"],9500)
            with self.assertRaises(ValueError): br.acquire(dict(plan,company="Wrong company"),profile,fixture=True,executable=executable)
        finally: server.shutdown();server.server_close();thread.join()
