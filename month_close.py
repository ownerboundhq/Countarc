"""Period close workpapers from explicitly normalized accrual ledger evidence.

A reconciled trial balance is not proof of complete books. Statement agreement
checks balances, not individual bank transactions. Source files are private,
versioned, and never sent to a model.
"""
import calendar,csv,io,json,re,time
from collections import defaultdict
from datetime import date
from customer_accountant import money,encode,digest,exists,permission

TYPES=("asset","liability","equity","income","expense")
HEADERS=("account_id","name","type","opening","closing","bank_opening","bank_closing")
LINES=("entry_id","date","account_id","debit","credit")
def init(c):
    c.executescript("""CREATE TABLE IF NOT EXISTS close_imports(
      month TEXT NOT NULL,revision TEXT NOT NULL,evidence TEXT NOT NULL,created REAL NOT NULL,
      PRIMARY KEY(month,revision));
    CREATE TABLE IF NOT EXISTS close_current(month TEXT PRIMARY KEY,revision TEXT NOT NULL);""")
def read_csv(raw,headers,limit):
    if not isinstance(raw,bytes) or len(raw)>1000000: raise ValueError("File must be <= 1 MB")
    rdr=csv.DictReader(io.StringIO(raw.decode("utf-8-sig"),newline=""))
    if tuple(rdr.fieldnames or ())!=headers and not (headers==LINES and tuple(rdr.fieldnames or ())==LINES+('bank_reference',)): raise ValueError("Unexpected CSV headers; use the provided template")
    rows=[]
    for row in rdr:
        if None in row or any(v is None or len(v)>512 for v in row.values()): raise ValueError("Invalid CSV row")
        rows.append({k:v.strip() for k,v in row.items()})
        if len(rows)>limit: raise ValueError("Too many rows")
    return rows
def id_value(s):
    if not re.fullmatch(r"[A-Za-z0-9_.:-]{1,120}",s): raise ValueError("Invalid stable identifier")
    return s
def dates(month):
    if not re.fullmatch(r"\d{4}-\d{2}",month): raise ValueError("Select calendar month")
    d=date.fromisoformat(month+"-01")
    return d.isoformat(),date(d.year,d.month,calendar.monthrange(d.year,d.month)[1]).isoformat()
def normalized(month,currency,accounts_raw,ledger_raw,confirmed):
    start,end=dates(month)
    if currency!="CAD": raise ValueError("CAD-only pilot")
    if not confirmed: raise ValueError("Confirm accrual reports and matching period/company")
    accounts={}
    for r in read_csv(accounts_raw,HEADERS,3000):
        key=id_value(r["account_id"])
        if key in accounts or not r["name"] or r["type"] not in TYPES: raise ValueError("Duplicate or invalid account")
        bo,bc=r["bank_opening"],r["bank_closing"]
        if bool(bo)!=bool(bc) or (bo and r["type"]!="asset"): raise ValueError("Bank statement balances require an asset account and both values")
        accounts[key]=dict(name=r["name"],type=r["type"],opening=money(r["opening"]),closing=money(r["closing"]),
            bank_opening=money(bo) if bo else None,bank_closing=money(bc) if bc else None)
    if not accounts: raise ValueError("No accounts")
    lines=[]
    for r in read_csv(ledger_raw,LINES,30000):
        key=id_value(r["entry_id"]);account=id_value(r["account_id"])
        d=date.fromisoformat(r["date"]).isoformat()
        if not start<=d<=end or account not in accounts: raise ValueError("Journal date or account outside provided period/chart")
        debit=money(r["debit"]);credit=money(r["credit"])
        if debit<0 or credit<0 or bool(debit)==bool(credit): raise ValueError("Each line requires one positive debit or credit")
        line=dict(entry=key,date=d,account=account,cents=debit-credit)
        if r.get('bank_reference'):
            if accounts[account]['bank_opening'] is None:
                raise ValueError('Bank references belong only on the bank side of the entry.')
            line['bank_reference']=digest(r['bank_reference'])
        lines.append(line)
    return dict(month=month,currency=currency,accounts=accounts,lines=sorted(lines,key=lambda r:(r["entry"],r["date"],r["account"],r["cents"])),
        attested_same_company_accrual=True)
def upload(c,month,currency,accounts,ledger,confirmed):
    p=permission(c)
    if not p or not p[0]: raise ValueError("Activate accountant first")
    if dates(month)[1]>=date.today().isoformat(): raise ValueError("Only completed calendar months")
    e=normalized(month,currency,accounts,ledger,confirmed);rev=digest(e)
    init(c)
    with c:
        c.execute("INSERT OR IGNORE INTO close_imports VALUES(?,?,?,?)",(month,rev,encode(e),time.time()))
        c.execute("INSERT OR REPLACE INTO close_current VALUES(?,?)",(month,rev))
        if exists(c,"customer_objectives"):
            c.execute("UPDATE customer_objectives SET state='inactive',detail='New close evidence imported' WHERE kind='month_close' AND subject=? AND evidence<>?",(month,encode(e)))
    return rev
def goals(c,as_of):
    if not exists(c,"close_current"): return {}
    rows=c.execute("SELECT i.month,i.evidence FROM close_current s JOIN close_imports i ON i.month=s.month AND i.revision=s.revision")
    return {("controller","month_close",m):json.loads(e) for m,e in rows if dates(m)[1]<as_of.isoformat()}
def result(e):
    chart=e["accounts"];opening={k:a["opening"] for k,a in chart.items()};reported={k:a["closing"] for k,a in chart.items()}
    movement=defaultdict(int);entries=defaultdict(int);entry_dates=defaultdict(set);entry_lines=defaultdict(int)
    for l in e["lines"]:
        movement[l["account"]]+=l["cents"];entries[l["entry"]]+=l["cents"];entry_dates[l["entry"]].add(l["date"]);entry_lines[l["entry"]]+=1
    computed={k:opening[k]+movement[k] for k in chart}
    issues=[]
    def issue(code,**kw): issues.append(dict(code=code,**kw))
    if sum(opening.values()): issue("opening_trial_balance_unbalanced",difference=sum(opening.values()))
    if sum(reported.values()): issue("closing_trial_balance_unbalanced",difference=sum(reported.values()))
    for key in sorted(entries):
        if entries[key] or entry_lines[key]<2 or len(entry_dates[key])!=1:
            issue("invalid_journal_entry",entry=key,difference=entries[key])
    bank_count=0
    for k,a in sorted(chart.items()):
        if computed[k]!=reported[k]: issue("ledger_to_trial_balance_difference",account=k,difference=computed[k]-reported[k])
        if a["bank_opening"] is not None:
            bank_count+=1
            if a["bank_opening"]!=opening[k]: issue("bank_opening_difference",account=k,difference=opening[k]-a["bank_opening"])
            if a["bank_closing"]!=reported[k]: issue("bank_closing_difference",account=k,difference=reported[k]-a["bank_closing"])
    if not bank_count: issue("bank_statement_balances_missing")
    # Period income uses movements, not opening nominal balances. BS includes
    # cumulative nominal balances in equity; no assumed fiscal closing entries.
    income=-sum(movement[k] for k,a in chart.items() if a["type"]=="income")
    expense=sum(movement[k] for k,a in chart.items() if a["type"]=="expense")
    totals={t:sum(computed[k] for k,a in chart.items() if a["type"]==t) for t in TYPES}
    assets=totals["asset"];liabilities=-totals["liability"];equity=-totals["equity"]-totals["income"]-totals["expense"]
    if assets!=liabilities+equity: issue("balance_sheet_equation_difference",difference=assets-liabilities-equity)
    return dict(type="month_close",month=e["month"],currency=e["currency"],status="source_balances_agree" if not issues else "exceptions_found",
        issues=issues,entries=len(entries),lines=len(e["lines"]),bank_accounts_checked=bank_count,
        income=income,expense=expense,profit=income-expense,assets=assets,liabilities=liabilities,equity_including_cumulative_earnings=equity,
        accounts=[dict(id=k,name=a["name"],type=a["type"],opening=opening[k],movement=movement[k],computed=computed[k],reported=reported[k]) for k,a in sorted(chart.items())],
        completeness_verified=False,transaction_reconciliation_verified=False,final_close=False)
def reports(c,as_of=None):
    p=permission(c)
    if not p or not p[0]: return []
    from customer_accountant import encode,digest
    output=[]
    for (role,kind,month),e in sorted(goals(c,as_of or date.today()).items()):
        key=digest([role,kind,month]);rev=digest(e)
        r=c.execute("SELECT a.body FROM customer_objectives o JOIN customer_artifacts a ON a.objective_id=o.id AND a.revision=o.revision WHERE o.id=? AND o.revision=? AND o.state='verified' AND a.verified=1",(key,rev)).fetchone()
        expected=result(e)
        if r and r[0]==encode(expected): output.append(expected)
        else: output.append(dict(month=month,status="awaiting_accountant",issues=[]))
    return output
