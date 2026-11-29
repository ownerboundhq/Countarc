"""Evidence-backed bank journal. Separate cash-movement shadow ledger, never official books.

Each verified source revision has an immutable, balanced journal. Current views use only
verified current revisions. Unknown cash movement stays in suspense, never guessed as
revenue or expenses. Approved exact recurring expense policies do not claim input tax.
"""
import json,hashlib,time,sqlite3
from datetime import date,datetime,timezone
from collections import defaultdict

def init(c):
    c.execute("""CREATE TABLE IF NOT EXISTS expense_policies(
      id TEXT PRIMARY KEY,bank_id TEXT NOT NULL,description TEXT NOT NULL,
      currency TEXT NOT NULL,cents INTEGER NOT NULL,expense_id TEXT NOT NULL,
      effective_from TEXT NOT NULL,source_id TEXT NOT NULL,recurring INTEGER NOT NULL,
      active INTEGER NOT NULL,created TEXT NOT NULL)""")
    c.execute("""CREATE TABLE IF NOT EXISTS expense_policy_history(
      seq INTEGER PRIMARY KEY,policy_id TEXT NOT NULL,action TEXT NOT NULL,at TEXT NOT NULL)""")
    c.execute("""CREATE TABLE IF NOT EXISTS bank_journal(
      objective_id TEXT NOT NULL,revision TEXT NOT NULL,line INTEGER NOT NULL,
      date TEXT NOT NULL,currency TEXT NOT NULL,account TEXT NOT NULL,cents INTEGER NOT NULL,
      PRIMARY KEY(objective_id,revision,line))""")
def stamp(): return datetime.now(timezone.utc).isoformat()
def norm(text):
    return " ".join(text.casefold().split()) if isinstance(text,str) else ""
def context(c):
    from customer_accountant import mapping_options
    banks,ledger=mapping_options(c)
    banks={b["id"]:b for b in banks};ledger={a["id"]:a for a in ledger}
    mapped={}
    for bid,lid in c.execute("SELECT bank_id,ledger_id FROM account_mappings"):
        if bid in banks and lid in ledger and banks[bid]["currency"]==ledger[lid]["currency"]:
            mapped[bid]=dict(bank_id=bid,ledger_id=lid,currency=banks[bid]["currency"])
    expenses={}
    for id,body in c.execute("SELECT id,body FROM accounting_evidence WHERE kind='account' AND present=1"):
        a=json.loads(body)
        if a.get("account_type") in ("Expense","Other Expense") and a.get("active") is True and a.get("currency"):
            expenses[id]=a
    return mapped,expenses
def options(c):
    from customer_accountant import fresh,money,permission
    p=permission(c)
    if not p or not p[0] or not fresh(c,"quickbooks") or not fresh(c,"plaid"): return [],[]
    init(c)
    mapped,expenses=context(c)
    txs=[]
    start=c.execute("SELECT start_date FROM customer_settings WHERE singleton=1").fetchone()
    if not start: return [],[]
    for id,body in c.execute("SELECT id,body FROM bank_transactions WHERE present=1 ORDER BY id"):
        x=json.loads(body)
        try:
            if (x["pending"] is False and x["account_id"] in mapped and
                x.get("currency")==mapped[x["account_id"]]["currency"] and
                x["date"]>=start[0] and money(x["amount"])>0 and norm(x.get("name"))):
                txs.append(x)
        except (KeyError,TypeError,ValueError,ArithmeticError): continue
    return txs,sorted(expenses.values(),key=lambda a:a.get("name",""))
def approve(c,source_id,expense_id,recurring,confirmed):
    from customer_accountant import money
    if not confirmed: raise ValueError("Explicit expense and tax confirmation required")
    txs,expenses=options(c)
    tx=next((x for x in txs if x["id"]==source_id),None)
    a=next((x for x in expenses if x["id"]==expense_id),None)
    if not tx or not a or tx["currency"]!=a["currency"]: raise ValueError("Select an eligible finalized withdrawal and same-currency expense account")
    description=norm(tx["name"]);cents=money(tx["amount"])
    # Conflicting overlapping policies are refused. The selected expense is part of the immutable approval identity.
    key=hashlib.sha256(json.dumps([tx["account_id"],description,tx["currency"],cents,source_id,bool(recurring),expense_id],sort_keys=True).encode()).hexdigest()
    with c:
        conflicting=c.execute("""SELECT 1 FROM expense_policies WHERE active=1 AND bank_id=? AND description=? AND currency=? AND cents=? AND expense_id<>? AND (recurring=1 OR source_id=? OR ?=1)""",(tx["account_id"],description,tx["currency"],cents,expense_id,source_id,int(recurring))).fetchone()
        if conflicting: raise ValueError("Conflicting active policy; revoke it before approving another")
        old=c.execute("SELECT expense_id,active FROM expense_policies WHERE id=?",(key,)).fetchone()
        if old and old[0]!=expense_id: raise ValueError("Original approval is immutable; use a different policy after review")
        if not old:
            c.execute("INSERT INTO expense_policies VALUES(?,?,?,?,?,?,?,?,?,1,?)",(key,tx["account_id"],description,tx["currency"],cents,expense_id,tx["date"],source_id,int(recurring),stamp()))
        elif not old[1]: c.execute("UPDATE expense_policies SET active=1 WHERE id=?",(key,))
        else: return key
        c.execute("INSERT INTO expense_policy_history(policy_id,action,at) VALUES(?,'approved',?)",(key,stamp()))
        c.execute("UPDATE customer_objectives SET state='inactive',detail='Expense policy changed' WHERE kind='bank_journal'")
    return key
def revoke(c,key):
    init(c)
    with c:
        if c.execute("UPDATE expense_policies SET active=0 WHERE id=? AND active=1",(key,)).rowcount:
            c.execute("INSERT INTO expense_policy_history(policy_id,action,at) VALUES(?,'revoked',?)",(key,stamp()))
            c.execute("UPDATE customer_objectives SET state='inactive',detail='Expense policy revoked' WHERE kind='bank_journal'")
def goals(c,start):
    from customer_accountant import money
    mapped,expenses=context(c)
    rules=[dict(r) for r in c.execute("SELECT * FROM expense_policies WHERE active=1 ORDER BY id")]
    result={}
    for id,body in c.execute("SELECT id,body FROM bank_transactions WHERE present=1"):
        tx=json.loads(body)
        if tx.get("pending") is not False or tx.get("date","")<start or tx.get("account_id") not in mapped: continue
        m=mapped[tx["account_id"]];matches=[]
        try: amount=money(tx["amount"])
        except (KeyError,ValueError,TypeError,ArithmeticError): amount=None
        for rule in rules:
            if (rule["bank_id"]==tx["account_id"] and rule["description"]==norm(tx.get("name")) and
                rule["currency"]==tx.get("currency") and rule["cents"]==amount and
                tx["date"]>=rule["effective_from"] and (rule["recurring"] or rule["source_id"]==id)):
                matches.append(dict(id=rule["id"],expense_id=rule["expense_id"],valid=rule["expense_id"] in expenses and expenses[rule["expense_id"]]["currency"]==tx.get("currency")))
        result[("bookkeeping","bank_journal",id)]=dict(transaction=tx,mapped=m,policies=matches)
    return result
def result(e):
    from customer_accountant import money,currency
    tx=e["transaction"];m=e["mapped"]
    cur=currency(tx["currency"]);amount=money(tx["amount"]);day=date.fromisoformat(tx["date"]).isoformat()
    if tx["pending"] is not False or tx["account_id"]!=m["bank_id"] or cur!=m["currency"] or not amount:
        raise ValueError("Invalid cash movement")
    policies=e["policies"]
    chosen=None
    if amount>0 and policies and all(p["valid"] for p in policies) and len({p["expense_id"] for p in policies})==1:
        chosen=policies[0]["expense_id"]
    bank="bank:"+m["ledger_id"]
    other="expense:"+chosen if chosen else "suspense:unclassified_cash"
    return dict(type="bank_journal",currency=cur,date=day,source_id=tx["id"],classified=bool(chosen),
        policy_ids=[p["id"] for p in policies] if chosen else [],
        lines=[dict(account=bank,cents=-amount),dict(account=other,cents=amount)],
        classification="approved_no_tax_expense" if chosen else "unclassified_cash_movement")
def materialize(c,key,rev,artifact):
    """Persist journal and verify independent sign, sum and exact stored lines.
    Historical rows are never silently altered. Caller commits atomically with objective."""
    lines=artifact["lines"]
    if len(lines)!=2 or sum(x["cents"] for x in lines)!=0 or not lines[0]["cents"] or lines[0]["account"]==lines[1]["account"]:
        raise ValueError("Unbalanced or invalid journal")
    expected=[(i,artifact["date"],artifact["currency"],l["account"],l["cents"]) for i,l in enumerate(lines)]
    old=[tuple(r) for r in c.execute("SELECT line,date,currency,account,cents FROM bank_journal WHERE objective_id=? AND revision=? ORDER BY line",(key,rev))]
    if not old:
        c.executemany("INSERT INTO bank_journal VALUES(?,?,?,?,?,?,?)",[(key,rev,*l) for l in expected])
    if not verify(c,key,rev,artifact): raise ValueError("Stored journal failed verification")
def verify(c,key,rev,artifact):
    rows=[tuple(r) for r in c.execute("SELECT line,date,currency,account,cents FROM bank_journal WHERE objective_id=? AND revision=? ORDER BY line",(key,rev))]
    expected=[(i,artifact["date"],artifact["currency"],l["account"],l["cents"]) for i,l in enumerate(artifact["lines"])]
    return len(rows)==2 and rows==expected and sum(r[-1] for r in rows)==0
def current(c):
    """Recheck current evidence as well as the stored journal, even between worker cycles."""
    from customer_accountant import fresh,permission,digest,encode
    p=permission(c)
    if not p or not p[0] or not fresh(c,"quickbooks") or not fresh(c,"plaid"): return []
    init(c)
    setting=c.execute("SELECT start_date FROM customer_settings WHERE singleton=1").fetchone()
    if not setting: return []
    active={digest([role,kind,subject]):(digest(e),e) for (role,kind,subject),e in goals(c,setting[0]).items()}
    result_rows=[]
    for key,rev,body in c.execute("""SELECT o.id,o.revision,a.body FROM customer_objectives o JOIN customer_artifacts a ON a.objective_id=o.id AND a.revision=o.revision WHERE o.kind='bank_journal' AND o.state='verified' AND a.verified=1 ORDER BY o.id"""):
        item=active.get(key)
        if not item or item[0]!=rev: continue
        try: a=result(item[1])
        except (ValueError,TypeError,KeyError,ArithmeticError): continue
        if encode(a)==body and verify(c,key,rev,a): result_rows.append((key,rev,a))
    return result_rows
def summary(c):
    from customer_accountant import fresh,permission
    p=permission(c)
    empty=dict(entries=0,classified=0,suspense=0,expenses={},movement={},unclassified={},unclassified_in={},unclassified_out={},months=[],policies=[])
    if not p or not p[0] or not fresh(c,"quickbooks") or not fresh(c,"plaid"): return empty
    init(c)
    totals=defaultdict(int);movement=defaultdict(int);unclassified=defaultdict(int)
    inflow=defaultdict(int);outflow=defaultdict(int);months={}
    entries=classified=0
    for key,rev,a in current(c):
        cur=a["currency"];bank=a["lines"][0]["cents"];other=a["lines"][1]["cents"]
        entries+=1;classified+=int(a["classified"]);movement[cur]+=bank
        m=months.setdefault((a["date"][:7],cur),dict(month=a["date"][:7],currency=cur,entries=0,classified=0,inflow=0,outflow=0,expenses=0,unclassified_in=0,unclassified_out=0))
        m["entries"]+=1;m["classified"]+=int(a["classified"])
        m["inflow"]+=max(bank,0);m["outflow"]+=max(-bank,0)
        if a["classified"]: totals[cur]+=other;m["expenses"]+=other
        else:
            unclassified[cur]+=other;inflow[cur]+=max(bank,0);outflow[cur]+=max(-bank,0)
            m["unclassified_in"]+=max(bank,0);m["unclassified_out"]+=max(-bank,0)
    return dict(entries=entries,classified=classified,suspense=entries-classified,expenses=dict(totals),movement=dict(movement),unclassified=dict(unclassified),unclassified_in=dict(inflow),unclassified_out=dict(outflow),months=[m for _,m in sorted(months.items())],policies=[dict(r) for r in c.execute("SELECT id,description,currency,cents,recurring,active FROM expense_policies ORDER BY created DESC")])
def export_rows(c):
    rows=[]
    for key,rev,a in current(c):
        for line in a["lines"]: rows.append((key,rev,a["date"],a["currency"],line["account"],line["cents"],a["classification"]))
    return rows
