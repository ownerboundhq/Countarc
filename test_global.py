import os
import unittest
from pathlib import Path
from playwright.sync_api import sync_playwright


@unittest.skipUnless(os.getenv('COUNTARC_BROWSER_TEST') == 'yes', 'Browser suite')
class GlobalTests(unittest.TestCase):
    def test_review(self):
        with sync_playwright() as pw:
            browser = pw.chromium.launch(executable_path=os.getenv('COUNTARC_TEST_CHROMIUM'))
            page = browser.new_page(viewport={'width':375,'height':812})
            page.set_default_timeout(4000)
            errors = []
            page.on('pageerror',lambda e: errors.append(str(e)))
            url = Path('index.html').resolve().as_uri()
            page.goto(url)
            self.assertGreaterEqual(page.locator('#country option').count(),250)
            page.click('#example')
            self.assertIn('2 unresolved',page.inner_text('#issues'))
            page.select_option('[aria-label="cat 4"]','Exclude')
            page.check('#confirm')
            page.check('#eligible')
            page.click('#prepare')
            self.assertIn('730.00',page.inner_text('#summary'))
            page.fill('[aria-label="gross 1"]','4900')
            self.assertFalse(page.is_visible('#package'))
            for country,expected in [('CA','109 · Net GST/HST'),('AU','1B · GST on purchases'),('US','Business record summary'),('JP','Business record summary')]:
                page.goto(url)
                page.reload()
                page.select_option('#country',country)
                page.click('#begin button')
                page.fill('#from','2025-01-01')
                page.fill('#until','2025-03-31')
                page.set_input_files('#files',{'name':'test.csv','mimeType':'text/csv','buffer':b'date,description,amount,tax\n2025-01-01,Product sale,1100,100\n2025-01-02,Office supplies,-110,10'})
                page.click('#analyze')
                page.check('#confirm')
                if country in ('AU','CA'):
                    page.check('#eligible')
                else:
                    self.assertFalse(page.is_visible('#eligible'))
                page.click('#prepare')
                self.assertIn(expected,page.inner_text('#package'))
                self.assertTrue(page.evaluate('document.documentElement.scrollWidth <= innerWidth'))
                with page.expect_download() as result:
                    page.click('#save')
                self.assertIn('Office supplies',result.value.path().read_text())
            self.assertFalse(errors)
            browser.close()
