"""Settlement, due-date management and period controls for the CAD supplier subledger."""
from collections import Counter, defaultdict
from datetime import date, timedelta
import time
import uuid

import customer_connections as cc
import customer_accountant as ca
import supplier_books as sb


def init(c):
    c.executescript("""
    CREATE TABLE IF NOT EXISTS supplier_payments(
        id TEXT PRIMARY KEY, bank_key TEXT UNIQUE, content BLOB NOT NULL, created REAL NOT NULL);
    CREATE TABLE IF NOT EXISTS supplier_offsets(
        id TEXT PRIMARY KEY, content BLOB NOT NULL, created REAL NOT NULL);
    CREATE TABLE IF NOT EXISTS supplier_terms(
        seq INTEGER PRIMARY KEY, document TEXT NOT NULL, content BLOB NOT NULL, created REAL NOT NULL);
    CREATE TABLE IF NOT EXISTS supplier_periods(
        seq INTEGER PRIMARY KEY, through_month TEXT NOT NULL, reason TEXT NOT NULL, created REAL NOT NULL);
    """)


def locked(c):
    row = c.execute('SELECT through_month FROM supplier_periods ORDER BY seq DESC LIMIT 1').fetchone()
    return row[0] if row else ''


def writable(c, day):
    if day[:7] <= locked(c):
        raise ValueError('This supplier period is locked. Review the lock in Reports.')


def period(c, form):
    month = form.get('month','')
    reason = form.get('reason','').strip()
    if month:
        first = date.fromisoformat(month+'-01')
        if first.isoformat()[:7] != month or month >= date.today().isoformat()[:7]:
            raise ValueError('Select a completed month.')
    if month and month>locked(c) and summary(c)['difference']:
        raise ValueError('Resolve the supplier balance discrepancy first.')
    if not reason or len(reason)>200 or form.get('checked')!='yes' or form.get('previous')!=locked(c):
        raise ValueError('Review the current lock and enter a reason.')
    with c:
        c.execute('INSERT INTO supplier_periods(through_month,reason,created) VALUES(?,?,?)',
                  (month,reason,time.time()))


def live(c):
    return {k:cc.unseal(body) for k,body in c.execute(
        'SELECT id,content FROM supplier_payments WHERE bank_key IS NOT NULL ORDER BY created')}


def balances(c):
    reversed_keys = {r[0] for r in c.execute('SELECT document FROM supplier_reversals')}
    due = {k:cc.unseal(body)['due'] for k,body in c.execute(
        'SELECT document,content FROM supplier_terms ORDER BY seq')}
    payments = live(c)
    applied = Counter()
    for p in payments.values():
        applied.update(p['allocations'])
    bills = {}
    for key,j in sb.entries(c).items():
        if j['payment'] or key in reversed_keys:
            continue
        f = j['fields']
        total = sb.money(f['total'])
        amount = total-applied[key]
        if amount < 0:
            raise ValueError('Supplier balance is negative. Check settlement history.')
        bills[key] = dict(key=key, supplier=f['supplier'], invoice=f['invoice'],
                          date=f['date'], due=due.get(key,''), original=total, paid=applied[key],
                          balance=amount)
    return bills,payments


def set_due(c,form):
    key = form.get('document')
    bill = balances(c)[0].get(key)
    day = date.fromisoformat(form.get('due','')).isoformat()
    if not bill or not bill['balance'] or day < bill['date']:
        raise ValueError('Choose an open invoice and a due date on or after issue.')
    with c:
        c.execute('INSERT INTO supplier_terms(document,content,created) VALUES(?,?,?)',
                  (key,cc.seal(dict(due=day)),time.time()))


def proposal(c,form):
    bills,_ = balances(c)
    bank_key = form.get('bank')
    row = sb.available(c).get(bank_key)
    if not row or row['date'] > date.today().isoformat():
        raise ValueError('Withdrawal unavailable. Refresh the bank evidence.')
    writable(c,row['date'])
    allocations = {}
    details = []
    for name,raw in form.items():
        if not name.startswith('allocate_') or not raw.strip():
            continue
        key = name[9:]
        bill = bills.get(key)
        n = sb.money(raw.strip())
        if not bill or not 0 < n <= bill['balance'] or row['date'] < bill['date']:
            raise ValueError('Check invoice dates and remaining amounts.')
        allocations[key]=n
        details.append(dict(**bill,amount=n))
    if len({x['supplier'].casefold() for x in details})!=1:
        raise ValueError('Choose invoices for a single supplier.')
    if sum(allocations.values()) != -row['cents']:
        raise ValueError('The allocations must equal the entire withdrawal.')
    details.sort(key=lambda x:x['key'])
    generation=c.execute('SELECT COUNT(*) FROM supplier_payments').fetchone()[0]
    return dict(generation=generation,currency='CAD',date=row['date'],bank=bank_key,source=row['source'],
                reference=row['id'],allocations=allocations,details=details,
                lines=[['Accounts payable',-row['cents']],['Bank · '+row['source'],row['cents']]])


def settle(c,form):
    p = proposal(c,form)
    if form.get('checked')!='yes' or form.get('revision')!=ca.digest(p):
        raise ValueError('The allocation changed. Review the payment again.')
    key = uuid.uuid4().hex
    with c:
        c.execute('INSERT INTO supplier_payments VALUES(?,?,?,?)',
                  (key,p['bank'],cc.seal(dict(p,id=key)),time.time()))


def undo(c,form):
    key = form.get('payment')
    reason = form.get('reason','').strip()
    p = live(c).get(key)
    if not p or not 0<len(reason)<=200:
        raise ValueError('Choose a recorded payment and enter a reason.')
    day = date.today().isoformat()
    writable(c,day)
    offset = dict(id=key,date=day,reason=reason,currency='CAD',
                  lines=[[a,-n] for a,n in p['lines']])
    with c:
        c.execute('INSERT INTO supplier_offsets VALUES(?,?,?)',(key,cc.seal(offset),time.time()))
        c.execute('UPDATE supplier_payments SET bank_key=NULL WHERE id=?',(key,))


def journals(c):
    rows=[]
    for table in ('supplier_journals','supplier_reversals','supplier_payments','supplier_offsets'):
        for body,created in c.execute('SELECT content,created FROM '+table):
            item=cc.unseal(body)
            if sum(n for _,n in item['lines']):
                raise ValueError('Unbalanced supplier journal. Review source records.')
            rows.append(dict(item,recorded_at=created,kind=table))
    return sorted(rows,key=lambda x:x['recorded_at'])


def summary(c, include_bank=False):
    bills,payments=balances(c)
    today=date.today()
    aging=Counter()
    schedule=Counter()
    open_bills=[]
    for b in bills.values():
        if not b['balance']:
            continue
        open_bills.append(b)
        if not b['due']:
            b['status']='Due date needed'
        else:
            days=(date.fromisoformat(b['due'])-today).days
            b['status']=('Over 90 days late' if days < -90 else '61–90 days late' if days < -60
                         else '31–60 days late' if days < -30 else '1–30 days late' if days < 0
                         else 'Due today' if days==0 else 'Upcoming')
            if 0<=days<91:
                schedule[days//7]+=b['balance']
        aging[b['status']]+=b['balance']
    open_bills.sort(key=lambda b:b['due'] or '9999-12-31')
    periods=defaultdict(Counter)
    accounts=Counter()
    for row in journals(c):
        day=row.get('date') or row['fields']['date']
        for account,n in row['lines']:
            periods[day[:7]][account]+=n
            accounts[account]+=n
    running=Counter()
    monthly=[]
    for month,moves in sorted(periods.items()):
        opening=-running['Accounts payable']
        running.update(moves)
        monthly.append(dict(month=month,opening=opening,closing=-running['Accounts payable'],
                            tax=moves['Tax pending review'],inventory=moves['Inventory'],
                            spend=sum(moves[a] for a in sb.CATEGORIES if a!='Inventory'),
                            bank=-sum(n for a,n in moves.items() if a.startswith('Bank · '))))
    total=sum(aging.values())
    history=[dict(through=m,reason=r) for m,r in c.execute(
        'SELECT through_month,reason FROM supplier_periods ORDER BY seq DESC LIMIT 10')]
    result=dict(bills=open_bills,paid=len(bills)-len(open_bills),payments=payments,
                total=total,aging=aging,months=monthly,accounts=accounts,
                difference=total+accounts['Accounts payable'],locked=locked(c),history=history,
                weeks=[dict(start=(today+timedelta(days=i*7)).isoformat(),amount=schedule[i])
                       for i in range(13)])
    if include_bank and open_bills:
        banks=sb.available(c)
        index=defaultdict(list)
        for b in open_bills:
            index[b['balance']].append(b)
        candidates=[]
        for key,r in banks.items():
            if r['date']>today.isoformat() or r['date'][:7]<=result['locked']:
                continue
            hits=[b for b in index[-r['cents']] if b['date']<=r['date']]
            candidates.append(dict(r,key=key,hits=hits,amount=-r['cents']))
        candidates.sort(key=lambda x:(len(x['hits'])!=1,not x['hits'],x['date']))
        # A single invoice may fit several withdrawals. Only suggest reciprocal matches.
        frequency=Counter(b['key'] for r in candidates for b in r['hits'])
        result['suggestions']=[r for r in candidates if len(r['hits'])==1
                               and frequency[r['hits'][0]['key']]==1]
        result['banks']=candidates
    return result
