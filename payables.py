"""Supplier balances from provider evidence, never inferred payments or tax credits."""
import json
from datetime import date, datetime, timezone


def xero_date(value):
    import re
    if not isinstance(value,str): raise ValueError('Missing bill date')
    match=re.fullmatch(r'/Date\((\d+)(?:[+-]\d{4})?\)/',value)
    if match: return datetime.fromtimestamp(int(match[1])/1000,timezone.utc).date().isoformat()
    return date.fromisoformat(value[:10]).isoformat()


def goals(c,provider,as_of):
    from customer_accountant import exists
    if provider not in ('quickbooks','xero') or not exists(c,'history_records'): return {}
    result={}
    kind='Bill' if provider=='quickbooks' else 'Invoices'
    for key,body in c.execute('SELECT id,body FROM history_records WHERE provider=? AND kind=?',(provider,kind)):
        raw=json.loads(body)
        if provider=='xero' and raw.get('Type')!='ACCPAY': continue
        result[('payables','supplier_bill',provider+':'+key)]=dict(provider=provider,bill=raw,as_of=as_of.isoformat())
    return result


def outcome(e):
    from customer_accountant import money,currency
    raw=e['bill'];provider=e['provider']
    if provider=='quickbooks':
        balance=money(raw['Balance']);total=money(raw['TotalAmt'])
        cur=currency(raw['CurrencyRef']['value'])
        due=date.fromisoformat(raw['DueDate']);issued=date.fromisoformat(raw['TxnDate'])
        supplier=raw['VendorRef']['value']
        reference=raw.get('DocNumber')
    elif provider=='xero':
        if raw.get('Type')!='ACCPAY': raise ValueError('Not a supplier bill')
        if raw['Status'] in ('DRAFT','SUBMITTED','VOIDED','DELETED'):
            return dict(type='excluded_bill',reason='nonfinal_bill')
        if raw['Status'] not in ('AUTHORISED','PAID'): raise ValueError('Unknown bill status')
        balance=money(raw['AmountDue']);total=money(raw['Total'])
        cur=currency(raw['CurrencyCode'])
        due=date.fromisoformat(xero_date(raw.get('DueDateString') or raw.get('DueDate')))
        issued=date.fromisoformat(xero_date(raw.get('DateString') or raw.get('Date')))
        supplier=raw['Contact']['ContactID'];reference=raw.get('InvoiceNumber')
        if raw['Status']=='PAID' and balance: raise ValueError('Conflicting paid status')
    else: raise ValueError('Unsupported bill source')
    if not supplier or total<0 or not 0<=balance<=total or due<issued:
        raise ValueError('Invalid supplier balance')
    days=(due-date.fromisoformat(e['as_of'])).days
    return dict(type='payable',currency=cur,balance_cents=balance,total_cents=total,
        supplier_id=supplier,reference=reference,due_date=due.isoformat(),
        days_until_due=days,overdue=balance>0 and days<0,
        due_soon=balance>0 and 0<=days<=7,
        bucket='paid' if balance==0 else 'overdue' if days<0 else 'due_within_7_days' if days<=7 else 'later',
        payment_verified=False)


def summary(c):
    from customer_accountant import exists,fresh,encode,permission
    p=permission(c)
    if not p or not p[0] or not exists(c,'customer_artifacts'): return dict(totals={},bills=[],duplicates=[])
    from collections import defaultdict
    totals=defaultdict(lambda:defaultdict(int));bills=[];references=defaultdict(list)
    for key,evidence,body in c.execute("SELECT o.id,o.evidence,a.body FROM customer_objectives o JOIN customer_artifacts a ON a.objective_id=o.id AND a.revision=o.revision WHERE o.kind='supplier_bill' AND o.state='verified' AND a.verified=1"):
        e=json.loads(evidence)
        if not fresh(c,e['provider']): continue
        try: expected=outcome(e)
        except (ValueError,KeyError,TypeError,ArithmeticError): continue
        if encode(expected)!=body or expected['type']!='payable': continue
        bills.append(dict(expected,id=key))
        totals[expected['currency']][expected['bucket']]+=expected['balance_cents']
        ref=expected.get('reference')
        if ref and expected['balance_cents']:
            references[(e['provider'],expected['supplier_id'],ref.strip().casefold())].append(key)
    return dict(totals={k:dict(v) for k,v in totals.items()},bills=sorted(bills,key=lambda x:x['due_date']),
        duplicates=[ids for ids in references.values() if len(ids)>1])
