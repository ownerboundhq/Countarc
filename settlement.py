"""Evidence-gated, local-only settlement of Shopify payouts."""

def eligible(c, body):
    if set(body) != {'kind', 'payout', 'deposit'} or body['kind'] != 'shadow_reconcile':
        return False
    p, d = body['payout'], body['deposit']
    if not isinstance(p, str) or not isinstance(d, str):
        return False
    if p.startswith('gid://shopify/ShopifyPaymentsPayout/'):
        if not c.execute("SELECT 1 FROM sqlite_master WHERE type='table' AND name='provider_payouts'").fetchone(): return False
        if not c.execute("SELECT 1 FROM provider_payouts WHERE id=? AND status='accepted'",(p,)).fetchone(): return False
    row = c.execute("""SELECT p.amount,p.ref,p.date,d.date FROM events p JOIN events d
        ON p.ref=d.ref AND p.amount=d.amount WHERE p.source='shopify' AND p.id=?
        AND p.kind='payout' AND p.tax=0 AND p.amount>0 AND p.ref<>''
        AND d.source='bank' AND d.id=? AND d.kind='bank_deposit' AND d.tax=0""", (p,d)).fetchone()
    if not row or row[3] < row[2]:
        return False
    for source, kind in [('shopify','payout'),('bank','bank_deposit')]:
        count = c.execute('SELECT COUNT(*) FROM events WHERE source=? AND kind=? AND ref=? AND amount=? AND tax=0', (source,kind,row[1],row[0])).fetchone()[0]
        if count != 1:
            return False
    return lines(c,'shopify',p) == sorted([('Payouts in transit',row[0]),('Processor clearing',-row[0])])


def lines(c, source, event_id):
    return sorted(tuple(r) for r in c.execute('SELECT account,cents FROM journal WHERE source=? AND id=?',(source,event_id)))


def expected(c, deposit):
    amount = c.execute("SELECT amount FROM events WHERE source='bank' AND id=?",(deposit,)).fetchone()[0]
    return sorted([('Bank',amount),('Payouts in transit',-amount)])


def init(c):
    c.execute('CREATE TABLE IF NOT EXISTS verified_matches(action_id TEXT PRIMARY KEY,payout TEXT UNIQUE,deposit TEXT UNIQUE)')


def lookup(c, key, body):
    row = c.execute('SELECT payout,deposit FROM verified_matches WHERE action_id=?',(key,)).fetchone()
    return dict(payout=row[0],deposit=row[1]) if row else None


def apply_match(c, key, body):
    # The receipt and bank journal must commit atomically. Lock before reading evidence.
    c.execute('BEGIN IMMEDIATE')
    try:
        if not eligible(c,body):
            raise ValueError('Missing, ambiguous, or legacy payout evidence')
        p,d = body['payout'],body['deposit']
        if lookup(c,key,body) is not None:
            if not verify(c,key,body,lookup(c,key,body)):
                raise ValueError('Existing receipt failed verification')
        else:
            if lines(c,'bank',d):
                raise ValueError('Bank deposit already posted without this receipt')
            c.execute('INSERT INTO verified_matches VALUES(?,?,?)',(key,p,d))
            c.executemany('INSERT INTO journal VALUES(?,?,?,?)',[('bank',d,a,v) for a,v in expected(c,d)])
        c.commit()
    except BaseException:
        c.rollback()
        raise
    return lookup(c,key,body)


def verify(c,key,body,receipt):
    return (eligible(c,body) and receipt == lookup(c,key,body) == dict(payout=body['payout'],deposit=body['deposit'])
            and lines(c,'bank',body['deposit']) == expected(c,body['deposit']))
