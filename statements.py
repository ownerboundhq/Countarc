"""Deterministic statements for an explicitly complete, balanced ledger."""
from collections import defaultdict
def statements(lines,chart):
    # lines: (entry_id, account, signed integer cents); chart maps account to type.
    groups=defaultdict(int); totals=defaultdict(int)
    for entry,account,value in lines:
        if type(value) is not int or chart.get(account) not in ("asset","liability","equity","income","expense"): raise ValueError("Invalid ledger line")
        groups[entry]+=value; totals[account]+=value
    if any(groups.values()): raise ValueError("Unbalanced journal")
    sections={k:{} for k in ("asset","liability","equity","income","expense")}
    for a,v in totals.items():
        k=chart[a]; sections[k][a]= -v if k in ("liability","equity","income") else v
    sums={k:sum(v.values()) for k,v in sections.items()}
    profit=sums["income"]-sums["expense"]
    return {"unit":"cents","sections":sections,"net_income":profit,"balance_sheet_balanced":sums["asset"]==sums["liability"]+sums["equity"]+profit,"completeness_verified":False,"cash_flow_available":False}
