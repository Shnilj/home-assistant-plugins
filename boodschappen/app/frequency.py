"""What do we buy regularly, and is it about time again?

Plain statistics, no AI: per product, the days it was bought, the median gap
between those days, and how long ago the last one was. ``ratio`` is days since
the last purchase divided by the usual gap; at 1.0 it is "about time".

Only the last year counts, so the gap is today's habit and not that of years
ago. A product that stayed away much longer than usual is no longer bought
regularly, and drops off until it is.
"""

from __future__ import annotations

from datetime import date, datetime, timedelta
from statistics import median

MIN_PURCHASES = 3
HISTORY_DAYS = 365
STOPPED_AFTER = 3     # times the usual gap without a purchase: not a habit anymore
STOPPED_MIN_DAYS = 60  # but never sooner: a holiday is not a change of habit


def _day(value):
    try:
        return datetime.fromisoformat(str(value)[:19]).date()
    except ValueError:
        return None


def regulars(purchases, today=None, min_purchases=MIN_PURCHASES):
    today = today or date.today()
    since_day = today - timedelta(days=HISTORY_DAYS)
    days = {}
    names = {}
    for row in purchases:
        pid = row.get("product_id")
        day = _day(row.get("date"))
        if not pid or not day or day < since_day:
            continue
        days.setdefault(pid, set()).add(day)
        names[pid] = row.get("product") or pid
    out = []
    for pid, seen in days.items():
        ordered = sorted(seen)
        if len(ordered) < min_purchases:
            continue
        gaps = [(b - a).days for a, b in zip(ordered, ordered[1:]) if (b - a).days > 0]
        if not gaps:
            continue
        interval = max(1, round(median(gaps)))
        since = (today - ordered[-1]).days
        if since > max(STOPPED_MIN_DAYS, STOPPED_AFTER * interval):
            continue
        out.append(
            {
                "product_id": pid,
                "name": names[pid],
                "times": len(ordered),
                "interval": interval,
                "since": since,
                "last": ordered[-1].isoformat(),
                "ratio": round(since / interval, 2),
            }
        )
    out.sort(key=lambda r: (-r["ratio"], r["name"].lower()))
    return out
