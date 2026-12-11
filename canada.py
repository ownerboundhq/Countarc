"""CAD regular-method GST/HST and non-Quebec payroll workpapers. Never transmit."""
from datetime import date
from collections import Counter
import re
import controller as ctl
import file_imports as fi
from supplier_books import money

TAX = ('101','103','104','106','107','110','111','205','405')
PAY = ('gross','tax','cpp','cpp2','ei','employer_cpp','employer_cpp2','employer_ei','other')
HEADERS={'gst':['date','reference','line','amount'],
         'payroll':['date','employee','reference',*PAY]}


def prepare(kind,raw,start,end):
    first,last=date.fromisoformat(start),date.fromisoformat(end)
    if first>last or (last-first).days>370:
        raise ValueError('Check the reporting period.')
    if kind=='gst' and last>date.today():
        raise ValueError('Choose a completed GST/HST period.')
    seen=set()
    totals=Counter()
    records=[]
    employees=set()
    for row in fi.csv_rows(raw):
        if set(row)!=set(HEADERS[kind]):
            raise ValueError('Use the exact CSV headers shown.')
        day=date.fromisoformat(row['date'])
        if not first<=day<=last:
            raise ValueError('Record outside the reporting period.')
        ref=row['reference']
        if not re.fullmatch(r'[a-zA-Z0-9_.:-]{1,90}',ref):
            raise ValueError('Provide a stable source reference.')
        if kind=='gst':
            line=row['line']
            if line not in TAX:
                raise ValueError('Unsupported GST/HST line. Supply source amounts only.')
            key=(ref.casefold(),line)
            n=money(row['amount'])
            totals[line]+=n
            records.append(dict(date=day.isoformat(),reference=ref,line=line,amount=n))
        else:
            worker=row['employee']
            if not re.fullmatch(r'[a-zA-Z0-9_-]{1,50}',worker) or re.fullmatch(r'\d{9}',worker):
                raise ValueError('Use an employee alias, never a SIN.')
            employees.add(worker.casefold())
            key=(worker.casefold(),day.isoformat())
            amounts={k:money(row[k]) for k in PAY}
            if amounts['cpp']!=amounts['employer_cpp'] or amounts['cpp2']!=amounts['employer_cpp2']:
                raise ValueError('Review employee and employer CPP or CPP2 contributions.')
            if amounts['ei'] and not amounts['employer_ei']:
                raise ValueError('Review employer EI.')
            net=amounts['gross']-sum(amounts[k] for k in ('tax','cpp','cpp2','ei','other'))
            if net<0 or not amounts['gross']:
                raise ValueError('Invalid gross or net pay.')
            burden=sum(amounts[k] for k in PAY if k.startswith('employer_'))
            remittance=amounts['gross']-net-amounts['other']+burden
            amounts.update(net=net,employer_cost=amounts['gross']+burden,remittance=remittance)
            totals.update(amounts)
            records.append(dict(employee=worker,date=day.isoformat(),reference=ref,**amounts))
        if key in seen:
            raise ValueError('Duplicate reference or employee pay date. Consolidate same-day payroll.')
        seen.add(key)
    if not seen:
        raise ValueError('No records supplied.')
    result=dict(start=first.isoformat(),end=last.isoformat(),records=records,kind=kind)
    if kind=='gst':
        if not {'101','103','106'}<=set(totals):
            raise ValueError('Include line 101, 103 and 106, with explicit zeros where applicable.')
        for line in TAX:
            totals[line]+=0
        totals['105']=totals['103']+totals['104']
        totals['108']=totals['106']+totals['107']
        totals['109']=totals['105']-totals['108']
        totals['112']=totals['110']+totals['111']
        totals['113A']=totals['109']-totals['112']
        totals['113B']=totals['205']+totals['405']
        totals['113C']=totals['113A']+totals['113B']
        totals['114']=max(0,-totals['113C'])
        totals['115']=max(0,totals['113C'])
    else:
        result['employees']=len(employees)
        result['journal']=[['Wages',totals['gross']],['Employer contributions',totals['employer_cost']-totals['gross']],
                           ['Net payroll payable',-totals['net']],['CRA payable',-totals['remittance']],
                           ['Other deductions payable',-totals['other']]]
        if sum(n for _,n in result['journal']):
            raise ValueError('Unbalanced payroll.')
    result['totals']=dict(totals)
    return result


def upload(c,kind,raw,form):
    if form.get('confirmed')!='yes' or kind not in HEADERS:
        raise ValueError('Confirm the source and reporting method.')
    report=prepare(kind,raw,form['start'],form['end'])
    period=report['start']+'_'+report['end']
    for key,previous in ctl.inputs(c)[kind].items():
        if key!=period and previous['start']<=report['end'] and previous['end']>=report['start']:
            raise ValueError('Overlapping workpaper. Use the original period for a replacement.')
        if key==period and form.get('replace')!='yes':
            raise ValueError('Confirm replacement of this period. Earlier evidence will be retained.')
    # Report review items, never automatically alter verified payroll inputs.
    if kind=='payroll':
        values={}
        for key,previous in list(ctl.inputs(c)[kind].items())+[(period,report)]:
            if key==period and previous is not report:
                continue
            for row in previous['records']:
                if row['date'][:4]=='2026':
                    values.setdefault(row['employee'].casefold(),Counter()).update(
                        {k:row[k] for k in ('cpp','cpp2','ei')})
        for employee,t in values.items():
            if t['cpp']>423045 or t['cpp2']>41600 or t['ei']>112307:
                raise ValueError('2026 payroll deductions exceed a standard annual maximum. Review year-to-date amounts.')
    else:
        old={(row['reference'].casefold(),row['line']) for key,other in ctl.inputs(c)['gst'].items()
             if key!=period for row in other['records'] if row['line']=='106' and row['amount']}
        if any((r['reference'].casefold(),r['line']) in old for r in report['records']):
            raise ValueError('Input tax credit reference already claimed in another workpaper. Review prior periods.')
    ctl.save(c,kind,period,report)


def ledger_draft(c,report):
    """Only operator-mapped, single-purpose accounts. Never infer eligibility from labels."""
    rules=ctl.inputs(c).get('gst_account',{})
    drafts=[]
    for month in report['months']:
        amounts=Counter()
        evidence=[]
        issues=[]
        found=set()
        if month['issues']:
            issues.append('Review month-end exceptions.')
        by_id={a['id']:a for a in month['accounts']}
        for account,rule in rules.items():
            if not rule:
                continue
            entry=by_id.get(account)
            if not entry or entry['name']!=rule['name'] or entry['type']!=rule['type']:
                issues.append('Account mapping changed or missing for '+account)
                continue
            line=rule['line']
            found.add(line)
            n=entry['movement'] if line=='106' else -entry['movement']
            if n<0:
                issues.append('Review negative movement in '+entry['name'])
            amounts[line]+=n
            evidence.append(dict(account=account,name=entry['name'],line=line,amount=n))
        if not evidence:
            continue
        if found!={'101','103','106'}:
            issues.append('Map separate sales, collected tax and eligible credit accounts.')
        amounts['109']=amounts['103']-amounts['106']
        drafts.append(dict(month=month['month'],evidence=evidence,issues=issues,amounts=dict(amounts)))
    return drafts
