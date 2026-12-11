"""Server-priced Stripe Checkout and hosted customer portal. Stripe is authoritative."""
import os
import re
import time

from urllib.parse import urlencode,urlsplit
import customer_connections as cc


def init(c):
    c.executescript("""CREATE TABLE IF NOT EXISTS billing_account(
        singleton INTEGER PRIMARY KEY,customer TEXT,checkout TEXT,status TEXT,updated REAL);""")


def ready():
    return bool(os.getenv('STRIPE_SECRET_KEY') and re.fullmatch('price_[A-Za-z0-9]+',os.getenv('COUNTARC_STRIPE_PRICE',''))
                and os.getenv('COUNTARC_PUBLIC_URL','').startswith('https://'))


def api(path,fields=None,key=None):
    headers={'Authorization':'Bearer '+os.environ['STRIPE_SECRET_KEY']}
    if key:
        headers['Idempotency-Key']=key
    if fields is not None:
        headers['Content-Type']='application/x-www-form-urlencoded'
    return cc.request_json('https://api.stripe.com/v1/'+path,headers,
                           urlencode(fields).encode() if fields is not None else None)


def checked(url,host):
    parts=urlsplit(url)
    if parts.scheme!='https' or parts.netloc!=host:
        raise ValueError('Unexpected billing destination.')
    return url


def refresh(c):
    row=c.execute('SELECT * FROM billing_account').fetchone()
    if not row:
        return None
    customer=row['customer']
    page=api('subscriptions?'+urlencode(dict(customer=customer,status='all',limit=100)))
    if page.get('has_more'):
        raise ValueError('Subscription history requires review.')
    active=[s for s in page['data'] if s.get('customer')==customer and s['status'] not in ('canceled','incomplete_expired')]
    status='none'
    if active:
        status='review'
        if len(active)==1 and any(x['price']['id']==os.environ['COUNTARC_STRIPE_PRICE'] for x in active[0]['items']['data']):
            status=active[0]['status']
    with c:
        c.execute('UPDATE billing_account SET status=?,updated=?',(status,time.time()))
    return status


def session_url(c,owner,portal=False):
    if not ready():
        raise ValueError('Subscription billing is not configured.')
    home=os.environ['COUNTARC_PUBLIC_URL'].rstrip('/')+'/app/finance'
    row=c.execute('SELECT * FROM billing_account').fetchone()
    if not row:
        if portal:
            raise ValueError('No billing account.')
        customer=api('customers',{'metadata[countarc]':owner},'countarc-customer-'+owner)['id']
        if not re.fullmatch('cus_[A-Za-z0-9]+',customer):
            raise ValueError('Invalid billing customer.')
        with c:
            c.execute("INSERT INTO billing_account VALUES(1,?,'','none',?)",(customer,time.time()))
        row=c.execute('SELECT * FROM billing_account').fetchone()
    customer=row['customer']
    if portal:
        return checked(api('billing_portal/sessions',dict(customer=customer,return_url=home))['url'],'billing.stripe.com')
    if refresh(c)!='none':
        raise ValueError('Review the existing subscription in the billing portal.')
    previous=row['checkout']
    if previous:
        old=api('checkout/sessions/'+previous)
        if old['customer']!=customer:
            raise ValueError('Customer mismatch.')
        if old['status']=='open':
            return checked(old['url'],'checkout.stripe.com')
        if old['status']!='expired' and not (old['status']=='complete' and old.get('subscription')
                and api('subscriptions/'+old['subscription'])['status'] in ('canceled','incomplete_expired')):
            raise ValueError('Checkout is being confirmed.')
    price=os.environ['COUNTARC_STRIPE_PRICE']
    fields={'customer':customer,'mode':'subscription','client_reference_id':owner,'line_items[0][price]':price,
            'line_items[0][quantity]':1,'success_url':home,'cancel_url':home}
    result=api('checkout/sessions',fields,'countarc-'+customer+'-'+price+'-'+previous[-48:])
    if not re.fullmatch('cs_[a-zA-Z0-9_]+',result['id']):
        raise ValueError('Unexpected checkout ID.')
    with c:
        c.execute('UPDATE billing_account SET checkout=?',(result['id'],))
    return checked(result['url'],'checkout.stripe.com')


def sync(c):
    if not ready():
        return
    init(c)
    row=c.execute('SELECT updated FROM billing_account').fetchone()
    if row and time.time()-row[0]>=900:
        try:
            refresh(c)
        except Exception:
            with c:
                c.execute("UPDATE billing_account SET status='unavailable',updated=?",(time.time(),))
