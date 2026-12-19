import os
from pathlib import Path
import unittest
import canada


@unittest.skipUnless(os.getenv('COUNTARC_BROWSER_TEST') == 'yes', 'Browser suite')
class FilingTests(unittest.TestCase):
    def test_filing(self):
        from playwright.sync_api import sync_playwright
        with sync_playwright() as pw:
            browser = pw.chromium.launch(executable_path=os.getenv('COUNTARC_TEST_CHROMIUM'))
            page = browser.new_page()
            errors = []
            page.on('pageerror', lambda e: errors.append(str(e)))
            page.goto(Path('index.html').resolve().as_uri())
            for width in (375, 1280):
                page.set_viewport_size({'width': width, 'height': 900})
                self.assertTrue(page.evaluate('document.documentElement.scrollWidth <= innerWidth'))
            page.locator("#coverage summary").nth(1).click()
            page.locator('a[href="brand/filing.html"]').last.click()
            page.fill('#start', '2025-01-01')
            page.fill('#end', '2025-03-31')
            page.fill('#question', 'How is net tax calculated?')
            page.click('#ask button')
            self.assertIn('109', page.inner_text('#answer'))
            page.click('summary')
            for width, tax, itc in [(375, '130.11', '40.02'), (1280, '0', '12.01'), (390, '0', '0')]:
                page.set_viewport_size({'width': width, 'height': 900})
                values = {'101':'1001','103':tax,'106':itc}
                if width == 375:
                    values.update({'104':'1','107':'2','110':'3','111':'4','205':'5','405':'6'})
                raw = 'date,reference,line,amount\n'
                for line in canada.TAX:
                    value = values.get(line, '0')
                    raw += f'2025-01-01,ref,{line},{value}\n'
                    page.fill('#l'+line, value)
                expected = canada.prepare('gst', raw.encode(), '2025-01-01', '2025-03-31')['totals']
                page.check('#check')
                page.click('#draft button:first-of-type')
                self.assertTrue(page.is_visible('#review'))
                self.assertTrue(page.evaluate('document.documentElement.scrollWidth <= innerWidth'))
                for row in page.locator('#lines .row').all():
                    line = row.inner_text().split(' ')[0]
                    self.assertEqual(row.locator('b').inner_text(),page.evaluate('n=>cad(n)', expected[line]))
                page.fill('#l103','-2')
                self.assertFalse(page.is_visible('#review'))
                self.assertFalse(page.is_checked('#check'))
            self.assertFalse(errors)
            browser.close()
