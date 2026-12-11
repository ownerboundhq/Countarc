"""CAD inventory purchases, payment candidates and periodic cost reconstruction."""
from collections import Counter, defaultdict
from datetime import date, timedelta
from customer_accountant import money


def parse(source, raw):
    from file_imports import csv_rows, field, iso
    rows = {}
    for row in csv_rows(raw):
        if field(row, "currency") != "CAD":
            raise ValueError("Use CAD records only")
        day = iso(field(row, "date"))
        if source == "counts":
            d = date.fromisoformat(day)
            if d.day != 1 or d.year < 1900:
                raise ValueError("Enter opening inventory on the first of each month")
            key = day
            item = dict(date=day, cost=money(field(row, "cost")))
            if item["cost"] < 0:
                raise ValueError("Negative inventory value")
        else:
            supplier, invoice = field(row, "supplier"), field(row, "invoice")
            key = (supplier.casefold(), invoice.casefold())
            cost, total = money(field(row, "cost")), money(field(row, "total"))
            paid = row.get("paid", "")
            if paid:
                paid = iso(paid)
            if not 0 < cost <= total or (paid and paid < day):
                raise ValueError("Expected a positive inventory purchase and optional later payment")
            item = dict(date=day, supplier=supplier, invoice=invoice,
                        cost=cost, total=total, paid=paid)
        if key in rows:
            raise ValueError("Duplicate invoice or inventory date in export")
        rows[key] = item
    if not rows:
        raise ValueError("Empty inventory export")
    return dict(rows=sorted(rows.values(), key=lambda x: x["date"]))


def periods(data, cutoff):
    months = defaultdict(lambda: dict(purchases=[], payments=[], counts={},
                                      purchases_present="purchases" in data))
    for row in data.get("purchases", {}).get("rows", []):
        if row["date"] <= cutoff:
            months[row["date"][:7]]["purchases"].append(row)
        if row["paid"] and row["paid"] <= cutoff:
            months[row["paid"][:7]]["payments"].append(row)
    for row in data.get("counts", {}).get("rows", []):
        if row["date"] <= cutoff:
            day = date.fromisoformat(row["date"])
            previous = (day - timedelta(days=1)).isoformat()[:7]
            months[previous]["counts"]["closing"] = row["cost"]
            months[row["date"][:7]]["counts"]["opening"] = row["cost"]
    return months


def review(e, entries, issues):
    p = e.get("inventory")
    if not p:
        return None
    counts = p["counts"]
    purchases = sum(x["cost"] for x in p["purchases"])
    cost = None
    if len(counts) == 2 and p["purchases_present"] and not e["partial"]:
        cost = counts["opening"] + purchases - counts["closing"]
        if cost < 0:
            issues.append(dict(code="negative_implied_cost"))
            cost = None
    elif p["purchases"] or len(counts) == 2:
        issues.append(dict(code="inventory_period_incomplete"))

    withdrawals = defaultdict(list)
    for source, rows in e["banks"].items():
        for row in rows:
            if row["cents"] < 0:
                withdrawals[row["date"], -row["cents"]].append((source, row["id"]))
    ledger = defaultdict(list)
    for entry, lines in entries.items():
        balanced = len({x["date"] for x in lines}) == 1 and not sum(x["cents"] for x in lines)
        for line in lines:
            if line["cents"] < 0:
                ledger[line["account"], line["date"], -line["cents"]].append((entry, balanced))
    frequency = Counter((x["paid"], x["total"]) for x in p["payments"])
    mappings = Counter(e["maps"].values())
    payments = []
    for x in p["payments"]:
        key = x["paid"], x["total"]
        hits = withdrawals[key]
        result = dict(x)
        if frequency[key] > 1 or len(hits) > 1:
            status = "ambiguous_payment"
        elif not hits:
            status = "withdrawal_missing"
        else:
            source, bank_id = hits[0]
            result.update(source=source, bank_id=bank_id)
            account = e["maps"].get(source)
            candidates = ledger[account, *key]
            if mappings[account] != 1 or e["accounts"].get(account, {}).get("type") != "asset":
                status = "check_bank_mapping"
            elif not candidates:
                status = "wave_payment_missing"
            elif len(candidates) != 1 or not candidates[0][1]:
                status = "check_wave_entry"
            else:
                status = "payment_candidate"
                entry = candidates[0][0]
                result.update(entry=entry, other_lines=[
                    dict(account=e["accounts"][l["account"]]["name"], cents=l["cents"])
                    for l in entries[entry] if l["account"] != account])
        if status != "payment_candidate":
            issues.append(dict(code=status, supplier=x["supplier"], invoice=x["invoice"]))
        payments.append(dict(result, status=status))
    return dict(counts=counts, purchase_cost=purchases, invoices=p["purchases"],
                payments=payments, provisional_cogs=cost, posted=False)
