"""Deterministic period operations. No provider writes, currency conversion or tax assumptions."""
from collections import Counter, defaultdict
from datetime import date, timedelta
from statistics import median
import json
import time
import customer_accountant as ca
import customer_connections as cc
import file_imports as fi
import month_close as mc


def init(c):
    c.executescript("""
    CREATE TABLE IF NOT EXISTS control_inputs(kind TEXT, period TEXT, revision TEXT, body BLOB, created REAL,
        PRIMARY KEY(kind,period,revision));
    CREATE TABLE IF NOT EXISTS control_current(kind TEXT, period TEXT, revision TEXT,PRIMARY KEY(kind,period));
    CREATE TABLE IF NOT EXISTS control_runs(revision TEXT PRIMARY KEY,body BLOB,created REAL);
    CREATE TABLE IF NOT EXISTS control_latest(singleton INTEGER PRIMARY KEY, revision TEXT);
    """)


def save(c,kind,period,body):
    rev=ca.digest(body)
    with c:
        c.execute('INSERT OR IGNORE INTO control_inputs VALUES(?,?,?,?,?)',
                  (kind,period,rev,cc.seal(body),time.time()))
        c.execute('INSERT INTO control_current VALUES(?,?,?) ON CONFLICT(kind,period) DO UPDATE SET revision=excluded.revision',
                  (kind,period,rev))


def inputs(c):
    result=defaultdict(dict)
    for kind,period,blob in c.execute("""SELECT i.kind,i.period,i.body FROM control_inputs i
            JOIN control_current a ON a.kind=i.kind AND a.period=i.period AND a.revision=i.revision"""):
        result[kind][period]=cc.unseal(blob)
    return result


def reconcile(e,feed,links):
    month=e['month']
    issues=[]
    matches=[]
    bank={k for k,v in e['accounts'].items() if v['bank_opening'] is not None}
    by_account=defaultdict(list)
    for row in e['lines']:
        if row['account'] in bank:
            by_account[row['account']].append(row)
    for account in sorted(bank):
        link=links.get(account,{})
        source=link.get('source')
        if source not in feed or not source.startswith('bank:') or link.get('name')!=e['accounts'][account]['name']:
            issues.append(dict(code='unmapped_bank',account=account))
            continue
        rows=[r for r in feed[source]['transactions'] if r['date'][:7]==month]
        ledger=by_account[account]
        refs=Counter(r.get('reference') for r in rows)
        def reference(line):
            return line.get('bank_reference') or ca.digest(line['entry'])
        ids=Counter(reference(r) for r in ledger)
        indexed={reference(r):r for r in ledger}
        used=set()
        if not rows:
            issues.append(dict(code='no_statement_transactions',account=account))
        for r in rows:
            ref=r.get('reference')
            line=indexed.get(ref)
            if (ref and refs[ref]==1 and line and ids[ref]==1
                    and line['date']==r['date'] and line['cents']==r['cents']):
                matches.append(dict(account=account,entry=line['entry'],transaction=r['id'],date=r['date'],cents=r['cents']))
                used.add(ref)
            else:
                issues.append(dict(code='unmatched_or_ambiguous_withdrawal_or_deposit',account=account,
                                   transaction=r['id'],date=r['date'],cents=r['cents']))
        for line in ledger:
            if reference(line) not in used:
                issues.append(dict(code='unmatched_ledger_line',**line))
        a=e['accounts'][account]
        gap=a['bank_opening']+sum(x['cents'] for x in rows)-a['bank_closing']
        if gap:
            issues.append(dict(code='statement_movement_difference',account=account,difference=gap))
    for src in feed:
        if src.startswith('bank:') and src not in {links.get(k,{}).get('source') for k in bank}:
            if any(r['date'][:7]==month for r in feed[src]['transactions']):
                issues.append(dict(code='unrepresented_statement',source=src))
    return matches,issues


def statements(e,classes):
    r=mc.result(e)
    accounts=e['accounts']
    cash={k for k,v in accounts.items() if v['bank_opening'] is not None}
    flows=Counter(operating=0,investing=0,financing=0,unclassified=0)
    groups=defaultdict(list)
    for line in e['lines']:
        groups[line['entry']].append(line)
    for rows in groups.values():
        if not any(x['account'] in cash for x in rows):
            continue
        for x in rows:
            k=x['account']
            if k in cash:
                continue
            cfg=classes.get(k,{})
            category=cfg.get('group') if cfg.get('name')==accounts[k]['name'] else None
            if not category:
                r['issues'].append(dict(code='cash_flow_classification_required',account=k))
            flows[category or 'unclassified']-=x['cents']
    def balance(kind,field):
        return sum(v[field] for v in accounts.values() if v['type']==kind)
    start_equity=-sum(balance(k,'opening') for k in ('equity','income','expense'))
    change=balance('equity','opening')-balance('equity','closing')
    cash_start=sum(accounts[k]['opening'] for k in cash)
    cash_end=sum(accounts[k]['closing'] for k in cash)
    if cash_start+sum(flows.values())!=cash_end:
        r['issues'].append(dict(code='cash_flow_difference'))
    if start_equity+r['profit']+change!=r['equity_including_cumulative_earnings']:
        r['issues'].append(dict(code='equity_rollforward_difference'))
    r.update(cash_flow=dict(flows),opening_cash=cash_start,closing_cash=cash_end,
             opening_equity=start_equity,direct_equity_change=change)
    return r


def anomalies(feed):
    out=[]
    for source,b in feed.items():
        if not source.startswith('bank:'):
            continue
        rows=sorted(b['transactions'],key=lambda x:(x['date'],x['id']))
        counts=Counter((x['date'],x['cents']) for x in rows)
        history=[]
        for x in rows:
            if counts[x['date'],x['cents']]>1:
                out.append(dict(code='same_day_same_amount',source=source,**x))
            if x['cents']<0:
                if len(history)>=10 and -x['cents']>5*median(history[-60:]):
                    out.append(dict(code='large_withdrawal',source=source,**x))
                history.append(-x['cents'])
    return out


def forecast(months,as_of):
    # Trailing medians exclude partial weeks and require continuous month coverage.
    if not months:
        return None
    latest=months[-1]
    last=date.fromisoformat(mc.dates(latest['month'])[1])
    if (as_of-last).days>35:
        return None
    history=[]
    expected=last
    for r in reversed(months):
        if r['issues'] or mc.dates(r['month'])[1]!=expected.isoformat():
            break
        history.extend(r['matches'])
        expected=date.fromisoformat(r['month']+'-01')-timedelta(days=1)
        if (last-expected).days>=91:
            break
    weeks=min(13,(last-expected).days//7)
    if weeks<8:
        return None
    inflows=[0]*weeks
    outflows=[0]*weeks
    # Net the bank legs of each journal before forecasting to exclude internal transfers.
    net=Counter()
    for row in history:
        net[row['date'],row['entry']]+=row['cents']
    for (day,entry),amount in net.items():
        x=dict(date=day,cents=amount)
        i=(last-date.fromisoformat(x['date'])).days//7
        if 0<=i<weeks:
            (inflows if x['cents']>0 else outflows)[i]+=abs(x['cents'])
    incoming=int(median(inflows))
    outgoing=int(median(outflows))
    balance=stress=latest['closing_cash']
    rows=[]
    for i in range(1,14):
        balance+=incoming-outgoing
        stress+=incoming*80//100-(outgoing*110+99)//100
        rows.append(dict(ending=(last+timedelta(weeks=i)).isoformat(),base=balance,stress=stress))
    return dict(through=last.isoformat(),history_weeks=weeks,incoming=incoming,outgoing=outgoing,weeks=rows)


def annual(months,end):
    if end is None:
        return []
    by_month={r['month']:r for r in months}
    years=[]
    for key,r in by_month.items():
        if mc.dates(key)[1][5:]!=end and not (key.endswith('-02') and end=='02-28'):
            continue
        yr,m=map(int,key.split('-'))
        keys=[f'{i//12:04d}-{i%12+1:02d}' for i in range(yr*12+m-12,yr*12+m)]
        missing=[x for x in keys if x not in by_month]
        if missing or any(by_month[x]['issues'] for x in keys if x in by_month):
            years.append(dict(ending=key,status='blocked',missing=missing))
            continue
        group=[by_month[x] for x in keys]
        totals={k:sum(x[k] for x in group) for k in ('income','expense','profit','direct_equity_change')}
        closing=[]
        for a in r['accounts']:
            if a['type'] in ('income','expense') and a['reported']:
                closing.append([a['id'],-a['reported']])
        if closing:
            closing.append(['Retained earnings (mapping required)',-sum(x[1] for x in closing)])
        years.append(dict(ending=key,status='prepared',**totals,closing_proposal=closing,
            assets=r['assets'],liabilities=r['liabilities'],equity=r['equity_including_cumulative_earnings'],
            opening_equity=group[0]['opening_equity'],opening_cash=group[0]['opening_cash'],closing_cash=r['closing_cash'],
            cash_flow={k:sum(x['cash_flow'][k] for x in group) for k in r['cash_flow']}))
    return years


def run(c):
    p=ca.permission(c)
    if not p or not p[0] or not ca.exists(c,'business_profile'):
        return
    init(c)
    profile=c.execute('SELECT year_end FROM business_profile WHERE singleton=1').fetchone()
    if not profile:
        return
    today=date.today()
    feed=fi.active(c)
    evidence=mc.goals(c,today)
    config=inputs(c)
    version=ca.digest([5,today.isoformat(),profile[0],feed,list(sorted(evidence.items())),config['bank'],config['class']])
    cached=c.execute('SELECT body FROM control_runs WHERE revision=?',(version,)).fetchone()
    if cached:
        result=cc.unseal(cached[0])
        if result.get('revision')!=version:
            raise ValueError('Controller output does not match the evidence version.')
    else:
        months=[]
        prev=None
        for _,e in sorted(evidence.items()):
            r=statements(e,config['class'])
            matches,issues=reconcile(e,feed,config['bank'])
            r['issues'].extend(issues)
            if prev:
                if (date.fromisoformat(mc.dates(prev['month'])[1])+timedelta(days=1)).isoformat()[:7]!=r['month']:
                    r['issues'].append(dict(code='missing_prior_period'))
                else:
                    for k in sorted(set(e['accounts'])|set(prev['accounts'])):
                        a=prev['accounts'].get(k,{})
                        b=e['accounts'].get(k,{})
                        if a.get('closing',0)!=b.get('opening',0) or (a and b and a['type']!=b['type']):
                            r['issues'].append(dict(code='opening_balance_discontinuity',account=k))
            r.update(matches=matches,status='review_required' if r['issues'] else 'checks_passed',
                     transaction_reconciliation_verified=not issues and bool(matches) and not r['issues'])
            months.append(r)
            prev=e
        result=dict(months=months,years=annual(months,profile[0]),forecast=forecast(months,today),
                    anomalies=anomalies(feed),as_of=today.isoformat(),revision=version)
    with c:
        if not cached:
            c.execute('INSERT OR IGNORE INTO control_runs VALUES(?,?,?)',(version,cc.seal(result),time.time()))
        c.execute('INSERT OR REPLACE INTO control_latest VALUES(1,?)',(version,))
    result['closes']=retain(c,result,config)
    return result


def retain(c,result,config):
    """Keep the original internal close. Changed evidence must be explicitly accepted."""
    c.executescript("""
    CREATE TABLE IF NOT EXISTS retained_closes(
        period TEXT,revision TEXT,body BLOB,created REAL,PRIMARY KEY(period,revision));
    CREATE TABLE IF NOT EXISTS close_events(
        seq INTEGER PRIMARY KEY,period TEXT,revision TEXT,reason TEXT,created REAL);
    """)
    previous=dict(c.execute('SELECT period,revision FROM close_events ORDER BY seq'))
    issues={a['date'][:7] for a in result['anomalies']}
    records=[]
    chain={}
    for r in result['months']:
        period=r['month']
        revision=ca.digest(r)
        flagged=period in issues
        if r['issues'] or not r['transaction_reconciliation_verified']:
            state='blocked'
        elif flagged and config['anomaly'].get(period,{}).get('revision')!=ca.digest(
                [a for a in result['anomalies'] if a['date'][:7]==period]):
            state='investigate anomalies'
        else:
            state='ready'
        item=retain_one(c,period,r,revision,previous,state)
        if flagged:
            item['anomaly_revision']=ca.digest([a for a in result['anomalies'] if a['date'][:7]==period])
        records.append(item)
        if item['state']=='closed locally':
            chain[period]=revision
    for year in result['years']:
        key=year['ending']
        year_months=sorted(m for m in chain if m<=key and m>str(int(key[:4])-1)+key[4:])
        body=dict(year=year,months={m:chain[m] for m in year_months})
        state='ready' if year['status']=='prepared' and len(year_months)==12 else 'blocked'
        records.append(retain_one(c,'FY-'+key,body,ca.digest(body),previous,state))
    return records


def retain_one(c,period,body,revision,previous,state):
    old=previous.get(period)
    if state=='ready':
        if not old:
            with c:
                c.execute('INSERT OR IGNORE INTO retained_closes VALUES(?,?,?,?)',
                          (period,revision,cc.seal(body),time.time()))
                c.execute('INSERT INTO close_events(period,revision,reason,created) VALUES(?,?,?,?)',
                          (period,revision,'Automated internal close',time.time()))
            state='closed locally'
        elif old==revision:
            state='closed locally'
        else:
            state='restatement required'
    return dict(period=period,state=state,revision=revision,prior=revision if state=='closed locally' else old)


def decision(c,form):
    r=run(c)
    item=next((x for x in r['closes'] if x['period']==form.get('period')),None)
    reason=form.get('reason','').strip()
    if not item or item['revision']!=form.get('revision') or not 1<=len(reason)<=240:
        raise ValueError('Refresh the review and supply a reason.')
    period=item['period']
    if item['state']=='investigate anomalies':
        if form.get('anomaly_revision')!=item['anomaly_revision']:
            raise ValueError('Flags changed. Recheck this period.')
        save(c,'anomaly',period,dict(revision=item['anomaly_revision'],reason=reason))
    elif item['state']=='restatement required':
        if period.startswith('FY-'):
            key=period[3:]
            year=next(y for y in r['years'] if y['ending']==key)
            body=dict(year=year,months={x['period']:x['revision'] for x in r['closes']
                if str(int(key[:4])-1)+key[4:]<x['period']<=key and x['state']=='closed locally'})
        else:
            body=next(x for x in r['months'] if x['month']==period)
        if ca.digest(body)!=item['revision'] or form.get('prior')!=item['prior']:
            raise ValueError('Previous version changed.')
        with c:
            c.execute('INSERT OR IGNORE INTO retained_closes VALUES(?,?,?,?)',
                      (period,item['revision'],cc.seal(body),time.time()))
            c.execute('INSERT INTO close_events(period,revision,reason,created) VALUES(?,?,?,?)',
                      (period,item['revision'],reason,time.time()))
    else:
        raise ValueError('This period has no pending decision.')
