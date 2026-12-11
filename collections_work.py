"""Current, verified receivables only. No message delivery or payment authority."""
from datetime import datetime,timezone,date
import time
import json
import customer_accountant as ca
import customer_connections as cc


def init(c):
    c.executescript("""CREATE TABLE IF NOT EXISTS collection_events(
        seq INTEGER PRIMARY KEY, subject TEXT NOT NULL, content BLOB NOT NULL, created REAL NOT NULL);""")


def current(c):
    p=ca.permission(c)
    if not p or not p[0] or not ca.exists(c,'accounting_evidence'):
        return None
    source=c.execute("SELECT provider,company FROM connections WHERE provider IN ('wave','quickbooks','xero')").fetchone()
    if not source or not ca.fresh(c,source[0]):
        return None
    today=datetime.now(timezone.utc).date()
    latest={k:cc.unseal(body) for k,body in c.execute('SELECT subject,content FROM collection_events ORDER BY seq')}
    items=[]
    for ref,raw,evidence,revision,body in c.execute("""SELECT e.id,e.body,o.evidence,o.revision,a.body
        FROM accounting_evidence e JOIN customer_objectives o ON o.subject=e.id
        JOIN customer_artifacts a ON a.objective_id=o.id AND a.revision=o.revision
        WHERE e.kind='invoice' AND e.present=1 AND o.kind='invoice' AND o.state='verified' AND a.verified=1"""):
        invoice=json.loads(raw)
        expected=dict(invoice=invoice,as_of=today.isoformat())
        if ca.digest(expected)!=revision or json.loads(evidence)!=expected or invoice.get('id')!=ref:
            continue
        result=ca.outcome('invoice',expected)
        if not result.get('follow_up') or ca.encode(result)!=body:
            continue
        key=ca.digest([source[0],source[1],ref])
        event=latest.get(key,{})
        state=event.get('action','Review')
        until=event.get('until','')
        if state=='Promised' and until<today.isoformat():
            state='Promise missed'
        if state=='Deferred' and until<=today.isoformat():
            state='Review'
        n=result['balance_cents']
        amount=f"{result['currency']} {n//100:,}.{n%100:02d}"
        due=invoice['due_date']
        message=''
        if state in ('Review','Promise missed'):
            question = ('Could you confirm the revised payment date?' if state=='Promise missed'
                        else 'Could you let us know when to expect payment?')
            message=(f"Hi,\n\nOur records show an outstanding balance of {amount} due on {due}. "
                     f"{question} If you’ve already paid, please send the payment reference so we can match it.\n\nThank you.")
        items.append(dict(key=key,ref=ref,due=due,amount=amount,state=state,until=until,
                          note=event.get('note',''),message=message,version=ca.digest([revision,event])))
    return sorted(items,key=lambda x:(not x['message'],x['due']))


def record(c,form):
    item=next((x for x in current(c) or [] if x['key']==form.get('key')),None)
    if not item or item['version']!=form.get('version'):
        raise ValueError('This balance or follow-up changed. Refresh before continuing.')
    action=form.get('action')
    if action not in ('Promised','Deferred','Disputed','Review'):
        raise ValueError('Choose a follow-up status.')
    until=''
    if action in ('Promised','Deferred'):
        until=date.fromisoformat(form.get('until','')).isoformat()
        today=datetime.now(timezone.utc).date().isoformat()
        if until<today or (action=='Deferred' and until==today):
            raise ValueError('Choose a valid follow-up date.')
    note=form.get('note','').strip()
    if len(note)>400:
        raise ValueError('Keep the note under 400 characters.')
    with c:
        c.execute('INSERT INTO collection_events(subject,content,created) VALUES(?,?,?)',
                  (item['key'],cc.seal(dict(action=action,until=until,note=note,at=time.time())),time.time()))
