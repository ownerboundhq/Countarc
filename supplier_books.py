"""Tenant-local invoice review and append-only double-entry books. Amounts in CAD cents."""
import base64
import hashlib
import re
import subprocess
import sys
import time
import unicodedata
from collections import Counter
from datetime import date
from pathlib import Path

import customer_connections as cc
import customer_accountant as ca
import file_imports

CATEGORIES = ('Inventory', 'Freight', 'Supplies', 'Software', 'Professional fees', 'Other expense')


def init(c):
    import supplier_control as sc
    sc.init(c)
    c.executescript("""
    CREATE TABLE IF NOT EXISTS supplier_drafts(
        document TEXT PRIMARY KEY, content BLOB NOT NULL, created REAL NOT NULL);
    CREATE TABLE IF NOT EXISTS supplier_journals(
        document TEXT PRIMARY KEY, identity_key TEXT UNIQUE NOT NULL,
        bank_key TEXT UNIQUE, content BLOB NOT NULL, created REAL NOT NULL);
    CREATE TABLE IF NOT EXISTS supplier_reversals(
        document TEXT PRIMARY KEY, content BLOB NOT NULL, created REAL NOT NULL);
    """)


def active(c):
    p = ca.permission(c)
    return p and p[0] and c.execute(
        "SELECT 1 FROM business_profile WHERE singleton=1 AND currency='CAD'").fetchone()


def parse(text):
    lines = [' '.join(line.split()) for line in text.splitlines() if line.strip()]
    def field(label):
        hits = [m[1] for line in lines if (m := re.fullmatch(
            '(?:' + label + r')\s*[:#-]?\s+(.{1,120})', line, re.I))]
        return hits[0] if len(hits) == 1 else ''

    result = dict(supplier=field('supplier|vendor|from'),
                  invoice=field(r'(?:invoice|receipt|bill)(?! (?:date|total|due)\b)(?: number| no\.?| ?#)?'),
                  date=field('invoice date|date|issued'), category='', tax='', total='')
    if not re.fullmatch(r'[\w./-]+', result['invoice']):
        result['invoice'] = ''
    if not re.fullmatch(r'\d{4}-\d{2}-\d{2}', result['date']):
        result['date'] = ''
    if not re.search(r'\bCAD\b', text, re.I) or re.search(
            r'\b(USD|EUR|GBP|AUD|credit note|credit memo|refund)\b|US\$|[€£]', text, re.I):
        return result
    for key, pattern in [('total', 'grand total|invoice total|total|total due'),
                         ('tax', r'(?:hst|gst|gst/hst|tax)(?: \d+(?:\.\d+)?%)?')]:
        raw = field(pattern)
        match = re.fullmatch(r'(?:CAD *)?\$? *((?:\d{1,3}(?:,\d{3})+|\d+)\.\d{2})(?: CAD)?', raw, re.I)
        if match:
            result[key] = match[1].replace(',', '')
    return result


def process(c, limit=3):
    if not active(c):
        return
    pending = c.execute("""SELECT d.id,d.name,d.content FROM documents d
        LEFT JOIN supplier_drafts s ON s.document=d.id
        WHERE s.document IS NULL AND d.kind IN ('bill','receipt')
        ORDER BY d.created LIMIT ?""", (limit,)).fetchall()
    if not pending:
        return
    history = {}
    for (blob,) in c.execute('''SELECT j.content FROM supplier_journals j
            LEFT JOIN supplier_reversals r ON r.document=j.document WHERE r.document IS NULL'''):
        old = cc.unseal(blob)['fields']
        history.setdefault(old['supplier'].casefold(),set()).add(old['category'])
    for key, name, encrypted in pending:
        raw = base64.b64decode(cc.unseal(encrypted)['data'])
        if hashlib.sha256(raw).hexdigest() != key:
            raise ValueError('Original document failed verification')
        text = ''
        ext = Path(name).suffix.lower().lstrip('.')
        if ext in ('pdf','eml'):
            try:
                child = subprocess.run([sys.executable, '-I', str(Path(__file__).with_name('invoice_text.py')), ext],
                    input=raw, stdout=subprocess.PIPE, stderr=subprocess.DEVNULL, timeout=6,
                    env={'LANG':'C.UTF-8'}, check=True)
                text = child.stdout.decode()
            except (OSError, subprocess.SubprocessError, UnicodeError):
                pass
        fields = parse(text)
        categories = history.get(fields['supplier'].casefold(), set())
        if len(categories) == 1:
            fields.update(category=next(iter(categories)),payment=None)
        with c:
            c.execute('INSERT OR IGNORE INTO supplier_drafts VALUES(?,?,?)',
                      (key, cc.seal(fields), time.time()))


def identity(fields):
    def norm(x):
        return ' '.join(unicodedata.normalize('NFKC', x).casefold().split())
    return ca.digest([norm(fields['supplier']), norm(fields['invoice'])])


def money(value):
    if not re.fullmatch(r'\d{1,10}(?:\.\d{1,2})?', value):
        raise ValueError('Enter positive CAD amounts using up to two decimal places.')
    return ca.money(value)


def entries(c):
    return {key: cc.unseal(body) for key, body in c.execute(
        'SELECT document,content FROM supplier_journals ORDER BY created')}


def prepare(c, key, form, banks):
    fields = {k:form.get(k,'').strip() for k in ('supplier','invoice','date','category','tax','total')}
    if not all(0 < len(x) <= 120 and x.isprintable() for x in fields.values()):
        raise ValueError('Check every field. Enter 0 for an invoice with no tax.')
    if fields['category'] not in CATEGORIES or not re.fullmatch(r'\d{4}-\d{2}-\d{2}',fields['date']):
        raise ValueError('Choose an account and a valid invoice date.')
    if date.fromisoformat(fields['date']) > date.today():
        raise ValueError('Future invoices cannot be recorded.')
    total, tax = money(fields['total']), money(fields['tax'])
    if total <= tax:
        raise ValueError('Total must exceed tax.')
    if c.execute('SELECT 1 FROM supplier_journals WHERE identity_key=?',(identity(fields),)).fetchone():
        raise ValueError('This supplier and invoice number already exist in the journal.')
    bank_key = form.get('payment') or None
    credit = 'Accounts payable'
    if bank_key:
        if bank_key not in banks or banks[bank_key]['cents'] != -total or banks[bank_key]['date'] != fields['date']:
            raise ValueError('The withdrawal no longer matches the date and total.')
        credit = 'Bank · ' + banks[bank_key]['source']
    lines = [[fields['category'],total-tax],[credit,-total]]
    if tax:
        lines.insert(1,['Tax pending review',tax])
    return dict(document=key, fields=fields, payment=bank_key, currency='CAD', lines=lines)


def available(c):
    used = {row[0] for row in c.execute('SELECT bank_key FROM supplier_journals WHERE bank_key IS NOT NULL')}
    used.update(row[0] for row in c.execute('SELECT bank_key FROM supplier_payments WHERE bank_key IS NOT NULL'))
    return {ca.digest([source,r['id']]):dict(r,source=source)
            for source,b in file_imports.active(c).items() if source.startswith('bank:')
            for r in b['transactions'] if r['cents'] < 0 and ca.digest([source,r['id']]) not in used}


def review(c, key, form):
    if not active(c):
        raise ValueError('Activate the accountant in a CAD workspace first.')
    row = c.execute('SELECT content FROM supplier_drafts WHERE document=?',(key,)).fetchone()
    if not row or c.execute('SELECT 1 FROM supplier_journals WHERE document=?',(key,)).fetchone():
        raise ValueError('This document is unavailable or already recorded.')
    raw = base64.b64decode(cc.unseal(c.execute('SELECT content FROM documents WHERE id=?',(key,)).fetchone()[0])['data'])
    if hashlib.sha256(raw).hexdigest() != key:
        raise ValueError('Document changed. Review the original.')
    banks = available(c)
    journal = prepare(c,key,form,banks)
    if form.get('action') == 'record':
        import supplier_control as sc
        sc.writable(c,journal['fields']['date'])
        stored = cc.unseal(row[0])
        if stored != dict(journal['fields'],payment=journal['payment']):
            raise ValueError('Preview these changes before recording them.')
        if form.get('revision') != ca.digest(journal) or form.get('checked') != 'yes':
            raise ValueError('Review the current entry before recording it.')
        with c:
            c.execute('INSERT INTO supplier_journals VALUES(?,?,?,?,?)',
                      (key,identity(journal['fields']),journal['payment'],cc.seal(journal),time.time()))
        return
    with c:
        c.execute('UPDATE supplier_drafts SET content=? WHERE document=?',
                  (cc.seal(dict(journal['fields'],payment=journal['payment'])),key))


def reverse(c,key,reason):
    if not active(c) or not 1 <= len(reason.strip()) <= 240:
        raise ValueError('Activate the accountant and provide a correction reason.')
    import supplier_control as sc
    sc.writable(c,date.today().isoformat())
    if any(key in p['allocations'] for p in sc.live(c).values()):
        raise ValueError('Reverse the linked payment in Bills before reversing this invoice.')
    if ca.exists(c,'wave_postings') and c.execute('SELECT 1 FROM wave_postings WHERE document=?',(key,)).fetchone():
        raise ValueError('External posting exists. Resolve the Wave entry before correction.')
    old = entries(c).get(key)
    if not old or c.execute('SELECT 1 FROM supplier_reversals WHERE document=?',(key,)).fetchone():
        raise ValueError('No active entry to reverse.')
    reversal = dict(document=key,reason=reason.strip(),date=date.today().isoformat(),
                    currency='CAD',lines=[[a,-n] for a,n in old['lines']])
    with c:
        c.execute('INSERT INTO supplier_reversals VALUES(?,?,?)',(key,cc.seal(reversal),time.time()))
        # Keep the historical entry and release its identifiers for corrected evidence.
        c.execute("UPDATE supplier_journals SET identity_key=?,bank_key=NULL WHERE document=?",
                  ('reversed:'+key,key))


def view(c):
    if not active(c):
        return None
    posted = entries(c)
    reversals = {k:cc.unseal(v) for k,v in c.execute('SELECT document,content FROM supplier_reversals')}
    banks = available(c)
    from collections import defaultdict
    by_amount = defaultdict(list)
    for b,r in banks.items():
        by_amount[r['date'],-r['cents']].append((b,r))
    recorded = {identity(j['fields']) for k,j in posted.items() if k not in reversals}
    drafts = [(k,cc.unseal(v),name) for k,v,name in c.execute(
        'SELECT s.document,s.content,d.name FROM supplier_drafts s JOIN documents d ON s.document=d.id ORDER BY s.created DESC') if k not in posted]
    counts = Counter(identity(f) for _,f,_ in drafts)
    pending = []
    for k,f,name in drafts:
        draft = dict(key=k,fields=f,name=name,matches=[])
        if f['supplier'] and f['invoice'] and counts[identity(f)]>1:
            draft['warning']='Multiple documents have this supplier and invoice number.'
        if identity(f) in recorded:
            draft['warning']='This supplier invoice already has a journal entry.'
        try:
            amount = money(f['total'])
            draft['matches'] = by_amount[f['date'],amount]
            if f.get('category'):
                proposal = prepare(c,k,f,banks)
                draft.update(proposal=proposal,revision=ca.digest(proposal))
        except ValueError as error:
            draft['warning']=str(error)
        pending.append(draft)
    return dict(drafts=pending,categories=CATEGORIES,posted=posted,reversals=reversals)
