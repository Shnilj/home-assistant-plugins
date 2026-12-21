"""Numbers for the Inzichten tab, all computed from receipts and purchases.

- What we spent this month, against the same point last month.
- Spent and saved (discounts) per month, the last six months.
- Per store, the last 90 days.
- Prices that moved: per product, the first and last unit price paid.
- What costs the most, the last 90 days.
- On the list or impulse: of the receipts that were checked against the
  shopping list, which lines were on it, and what is bought off-list often.
"""

from __future__ import annotations

from calendar import monthrange
from datetime import date, datetime, timedelta

MONTHS = ["jan", "feb", "mrt", "apr", "mei", "jun", "jul", "aug", "sep", "okt", "nov", "dec"]


def _day(value):
    try:
        return datetime.fromisoformat(str(value)[:19]).date()
    except ValueError:
        return None


def _month_key(d):
    return "%04d-%02d" % (d.year, d.month)


def _shift_month(d, n):
    year, month = d.year, d.month + n
    while month < 1:
        month += 12
        year -= 1
    while month > 12:
        month -= 12
        year += 1
    return date(year, month, 1)


def _paid(receipt):
    total = float(receipt.get("total") or 0)
    if total:
        return total
    return sum(float(l.get("amount") or 0) - float(l.get("discount") or 0) for l in receipt.get("lines") or [])


def compute(receipts, purchases, evaluated=None, today=None):
    today = today or date.today()
    evaluated = evaluated or {}
    dated = [(r, _day(r.get("date"))) for r in receipts]
    dated = [(r, d) for r, d in dated if d]

    # this month vs the same point last month
    first = today.replace(day=1)
    prev_first = _shift_month(first, -1)
    prev_cut = prev_first.replace(day=min(today.day, monthrange(prev_first.year, prev_first.month)[1]))
    this_month = sum(_paid(r) for r, d in dated if first <= d <= today)
    last_month = sum(_paid(r) for r, d in dated if prev_first <= d <= prev_cut)
    month = {
        "label": MONTHS[today.month - 1],
        "spent": round(this_month, 2),
        "receipts": sum(1 for _, d in dated if first <= d <= today),
        "previous": round(last_month, 2),
        "previous_label": MONTHS[prev_first.month - 1],
        "change": round((this_month - last_month) / last_month, 3) if last_month else None,
    }

    # last six months
    months = []
    for n in range(5, -1, -1):
        start = _shift_month(first, -n)
        key = _month_key(start)
        rs = [r for r, d in dated if _month_key(d) == key]
        saved = sum(float(l.get("discount") or 0) for r in rs for l in r.get("lines") or [])
        saved += sum(float(d.get("amount") or 0) for r in rs for d in r.get("discounts") or [])
        months.append({
            "month": key, "label": MONTHS[start.month - 1],
            "spent": round(sum(_paid(r) for r in rs), 2),
            "saved": round(saved, 2), "receipts": len(rs),
        })

    since = today - timedelta(days=90)
    recent = [(r, d) for r, d in dated if d >= since]

    stores = {}
    for r, _ in recent:
        name = r.get("store") or "Onbekend"
        entry = stores.setdefault(name, {"store": name, "spent": 0.0, "receipts": 0})
        entry["spent"] += _paid(r)
        entry["receipts"] += 1
    stores = sorted(({**s, "spent": round(s["spent"], 2)} for s in stores.values()), key=lambda s: -s["spent"])

    # prices that moved: first and last unit price per product (same unit)
    seen = {}
    for row in sorted(purchases, key=lambda p: p.get("date") or ""):
        pid, price, when = row.get("product_id"), row.get("unit_price"), _day(row.get("date"))
        if not pid or not price or not when:
            continue
        unit = row.get("unit") or "st"
        entry = seen.setdefault((pid, unit), {"product_id": pid, "name": row.get("product") or pid, "unit": unit,
                                              "first": price, "first_date": when.isoformat(), "days": set()})
        entry["last"], entry["last_date"] = price, when.isoformat()
        entry["days"].add(when)
    prices = []
    for e in seen.values():
        if len(e["days"]) < 2 or not e["first"] or abs(e["last"] - e["first"]) < 0.005:
            continue
        prices.append({
            "product_id": e["product_id"], "name": e["name"], "unit": e["unit"],
            "first": round(e["first"], 2), "first_date": e["first_date"],
            "last": round(e["last"], 2), "last_date": e["last_date"],
            "change": round((e["last"] - e["first"]) / e["first"], 3),
        })
    prices.sort(key=lambda p: (-abs(p["change"]), p["name"].lower()))

    # what costs the most, last 90 days
    top = {}
    for row in purchases:
        when = _day(row.get("date"))
        if not row.get("product_id") or not when or when < since:
            continue
        entry = top.setdefault(row["product_id"], {"product_id": row["product_id"], "name": row.get("product"),
                                                   "spent": 0.0, "times": 0})
        entry["spent"] += float(row.get("amount") or 0) - float(row.get("discount") or 0)
        entry["times"] += 1
    top = sorted(({**t, "spent": round(t["spent"], 2)} for t in top.values()), key=lambda t: -t["spent"])[:8]

    # on the list or impulse
    on, off, impulse = 0, 0, {}
    for receipt_id, ticked in evaluated.items():
        ticked = set(ticked)
        for row in purchases:
            if row.get("receipt") != receipt_id or not row.get("product_id"):
                continue
            if row["raw"] in ticked:
                on += 1
            else:
                off += 1
                entry = impulse.setdefault(row["product_id"], {"product_id": row["product_id"],
                                                               "name": row.get("product"), "times": 0})
                entry["times"] += 1
    listed = {
        "receipts": len(evaluated),
        "on_list": on,
        "off_list": off,
        "share": round(on / (on + off), 3) if on + off else None,
        "impulse": sorted((i for i in impulse.values() if i["times"] >= 2),
                          key=lambda i: (-i["times"], (i["name"] or "").lower()))[:8],
    }

    return {
        "month": month,
        "months": months,
        "stores": stores,
        "saved_total": round(sum(m["saved"] for m in months), 2),
        "prices": prices[:12],
        "top": top,
        "list": listed,
        "receipts": len(dated),
    }
