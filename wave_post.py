"""Approved no-tax expenses only. A remote receipt is not independent verification."""
import os
import json
import time
import customer_connections as cc
import customer_accountant as ca
import supplier_books as sb
from accounting_providers import Wave

MUTATION="""mutation($input:MoneyTransactionCreateInput!){
 moneyTransactionCreate(input:$input){didSucceed inputErrors{code} transaction{id}}}"""


def init(c):
    c.executescript("""CREATE TABLE IF NOT EXISTS wave_postings(
        document TEXT PRIMARY KEY,source TEXT UNIQUE,body BLOB,state TEXT,receipt TEXT,created REAL);""")


def enabled():
    return os.getenv('COUNTARC_WAVE_WRITE')=='yes' and bool(os.getenv('COUNTARC_WAVE_BUSINESS'))


def connection(c):
    if not enabled() or not sb.active(c) or not ca.fresh(c,'wave'):
        return None
    return c.execute("SELECT * FROM connections WHERE provider='wave' AND company=?",
                     (os.environ['COUNTARC_WAVE_BUSINESS'],)).fetchone()


def choices(c):
    row=connection(c)
    if not row:
        return {}
    old={s for s, in c.execute('SELECT source FROM wave_postings')}
    candidates={}
    for k,body in c.execute("""SELECT j.document,j.content FROM supplier_journals j
        LEFT JOIN supplier_reversals r ON j.document=r.document WHERE r.document IS NULL"""):
        j=cc.unseal(body)
        if (j['payment'] and j['payment'] not in old and len(j['lines'])==2 and
                j['fields']['category'] in sb.CATEGORIES[1:] and 0<j['lines'][0][1]<=1000000):
            candidates[k]=j
    return candidates


def accounts(c,row):
    adapter=Wave(row['company'],cc.refresh(c,row))
    result={}
    for a in adapter.rows('accounts','id name currency{code} type{value} subtype{value} isArchived'):
        if a['isArchived'] or a['currency']['code']!='CAD':
            continue
        if a['type']['value']=='EXPENSE':
            result[a['id']]=dict(kind='expense',name=a['name'])
        if a['type']['value']=='ASSET' and a['subtype']['value']=='CASH_AND_BANK':
            result[a['id']]=dict(kind='bank',name=a['name'])
    return result


def preview(c,form):
    k=form.get('document')
    j=choices(c).get(k)
    if not j:
        raise ValueError('No eligible paid expense. Refresh the Wave connection.')
    row=connection(c)
    chart=accounts(c,row)
    bank,expense=form.get('bank'),form.get('expense')
    if chart.get(bank,{}).get('kind')!='bank' or chart.get(expense,{}).get('kind')!='expense':
        raise ValueError('Check Wave account mapping.')
    f=j['fields']
    amount=j['lines'][0][1]/100
    payload=dict(businessId=row['company'],externalId=ca.digest([row['company'],j['payment']]),
        date=f['date'],description=(f['supplier']+' '+f['invoice'])[:200],
        anchor=dict(accountId=bank,amount=amount,direction='WITHDRAWAL'),
        lineItems=[dict(accountId=expense,amount=amount,balance='INCREASE')])
    return dict(document=k,source=j['payment'],bank=bank,expense=expense,bank_name=chart[bank]['name'],
                expense_name=chart[expense]['name'],payload=payload)


def post(c,form):
    candidate=preview(c,form)
    if form.get('confirmed')!='yes' or form.get('revision')!=ca.digest(candidate):
        raise ValueError('Review the exact Wave transaction again.')
    token=cc.refresh(c,connection(c))
    key=candidate['document']
    with c:
        c.execute('INSERT INTO wave_postings VALUES(?,?,?,?,?,?)',
                  (key,candidate['source'],cc.seal(candidate),'unresolved','',time.time()))
    try:
        data=cc.request_json('https://gql.waveapps.com/graphql/public',
            {'Authorization':'Bearer '+token,'Content-Type':'application/json'},
            ca.encode(dict(query=MUTATION,variables=dict(input=candidate['payload']))).encode())
        result=data['data']['moneyTransactionCreate']
        if data.get('errors') or not result['didSucceed'] or not result['transaction']['id']:
            raise ValueError('Check Wave')
        with c:
            c.execute("UPDATE wave_postings SET state='receipt received',receipt=? WHERE document=?",
                      (result['transaction']['id'],key))
    except Exception:
        raise ValueError('Wave outcome unresolved. Check Wave directly. No automatic retry.') from None
