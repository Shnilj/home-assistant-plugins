"""Turning a Lidl Plus ticket into one plain, store-neutral receipt.

Lidl answers in two shapes, depending on country and API version:

- ``itemsLine``: a list of objects with ``name``, ``currentUnitPrice``,
  ``quantity``, ``isWeight``, ``originalAmount`` and ``discounts``. Amounts are
  strings with a decimal comma ("2,19").
- ``htmlPrintedReceipt``: the printed receipt as HTML, where every article is a
  ``span.article`` carrying ``data-art-description``, ``data-unit-price`` and
  ``data-art-quantity``. Weighed goods repeat the span on a "0,692 kg x 1,19"
  line, which is skipped.

Whatever comes in, what goes out is the same receipt dict, so a second store
only needs its own ``normalize_*`` function.
"""

from __future__ import annotations

import os
import re
from datetime import datetime
from html.parser import HTMLParser

_WEIGHT_LINE = re.compile(r"^\s*[\d.,]+\s*kg\b", re.I)


def amount(value):
    """'2,19', '2.19', 2.19, '-0,40' -> float. Nonsense -> 0.0."""
    if value is None:
        return 0.0
    if isinstance(value, (int, float)):
        return float(value)
    text = str(value).strip().replace("\u2212", "-").replace(" ", "")
    if "," in text and "." in text:
        text = text.replace(".", "").replace(",", ".")
    else:
        text = text.replace(",", ".")
    try:
        return float(text)
    except ValueError:
        return 0.0


def _local_zone():
    try:
        from zoneinfo import ZoneInfo
        return ZoneInfo(os.environ.get("TZ") or "Europe/Brussels")
    except Exception:  # noqa: BLE001 — no tz database: keep the time as given
        return None


def _date(value):
    """ISO date-time in local time, without zone: what the receipt itself shows.

    Albert Heijn answers in UTC ("…Z"), Lidl with an offset; both are moved to
    the household's time zone (TZ, which Home Assistant sets, else Brussels).
    """
    text = str(value or "").strip()
    if not text:
        return ""
    try:
        parsed = datetime.fromisoformat(text.replace("Z", "+00:00"))
    except ValueError:
        return text[:19]
    if parsed.tzinfo is not None:
        zone = _local_zone()
        if zone is not None:
            parsed = parsed.astimezone(zone)
    return parsed.replace(tzinfo=None).isoformat(timespec="seconds")


def _line(raw, quantity, unit, unit_price, total=None, discount=0.0, article_id=""):
    raw = " ".join(str(raw or "").split())
    total = round(quantity * unit_price, 2) if total is None else round(total, 2)
    return {
        "raw": raw,
        "quantity": round(quantity, 3),
        "unit": unit,
        "unit_price": round(unit_price, 2),
        "amount": total,
        "discount": round(discount, 2),
        "article_id": str(article_id or ""),
    }


def _items_line(entries):
    lines = []
    for entry in entries or []:
        if not isinstance(entry, dict) or not entry.get("name"):
            continue
        weighed = bool(entry.get("isWeight"))
        quantity = amount(entry.get("quantity")) or 1.0
        unit_price = amount(entry.get("currentUnitPrice"))
        total = entry.get("originalAmount")
        discount = sum(abs(amount(d.get("amount"))) for d in entry.get("discounts") or [] if isinstance(d, dict))
        lines.append(
            _line(
                entry.get("name"),
                quantity,
                "kg" if weighed else "st",
                unit_price,
                amount(total) if total not in (None, "") else None,
                discount,
                entry.get("codeInput") or entry.get("id") or "",
            )
        )
    return lines


class _ArticleParser(HTMLParser):
    def __init__(self):
        super().__init__()
        self.lines = []
        self._span = None

    def handle_starttag(self, tag, attrs):
        if tag == "span":
            self._span = dict(attrs)

    def handle_endtag(self, tag):
        if tag == "span":
            self._span = None

    def handle_data(self, data):
        span = self._span
        text = data.strip()
        if not span or not text:
            return
        classes = (span.get("class") or "").split()
        if "article" in classes and span.get("data-art-description"):
            if not _WEIGHT_LINE.match(text):
                quantity = amount(span.get("data-art-quantity")) or 1.0
                weighed = quantity != int(quantity)
                self.lines.append(
                    _line(
                        span.get("data-art-description"),
                        quantity,
                        "kg" if weighed else "st",
                        amount(span.get("data-unit-price")),
                        article_id=span.get("data-art-id") or "",
                    )
                )
            self._span = None


def parse_printed_receipt(html):
    parser = _ArticleParser()
    parser.feed(html or "")
    return parser.lines


def normalize_lidl(raw):
    """A Lidl Plus ticket (list entry or detail) -> receipt dict.

    Accepts both the bare ticket and the ``{"ticket": {...}}`` wrapper.
    """
    ticket = raw.get("ticket") if isinstance(raw.get("ticket"), dict) else raw
    lines = _items_line(ticket.get("itemsLine"))
    if not lines and ticket.get("htmlPrintedReceipt"):
        lines = parse_printed_receipt(ticket.get("htmlPrintedReceipt"))
    store = ticket.get("store")
    if isinstance(store, dict):
        store_name = " ".join(
            p for p in (store.get("name"), store.get("locality")) if p
        ) or store.get("address") or ""
    else:
        store_name = str(store or ticket.get("storeName") or "")
    total = amount(ticket.get("totalAmount"))
    if not total and lines:
        total = round(sum(l["amount"] - l["discount"] for l in lines), 2)
    return {
        "id": str(ticket.get("id") or ""),
        "store": "Lidl",
        "store_name": store_name.strip(),
        "date": _date(ticket.get("date")),
        "total": round(total, 2),
        "currency": "EUR",
        "lines": lines,
    }


def normalize_ah(detail, summary=None):
    """An Albert Heijn kassabon (``posReceiptDetails`` plus its list entry) -> receipt dict.

    AH lists bonus discounts for the whole receipt, not per line, so they go
    in ``discounts`` next to the lines.
    """
    summary = summary or {}

    def money(obj):
        return amount((obj or {}).get("amount")) if isinstance(obj, dict) else amount(obj)

    lines = []
    for product in detail.get("products") or []:
        name = " ".join(str(product.get("name") or "").split())
        if not name:
            continue
        quantity = amount(product.get("quantity")) or 1.0
        total = money(product.get("amount"))
        unit_price = money(product.get("price")) or (total / quantity if quantity else 0.0)
        weighed = quantity != int(quantity)
        lines.append(_line(name, quantity, "kg" if weighed else "st", unit_price, total,
                           article_id=product.get("id") or ""))
    discounts = [
        {"name": " ".join(str(d.get("name") or "Korting").split()), "amount": round(abs(money(d.get("amount"))), 2)}
        for d in detail.get("discounts") or [] if money(d.get("amount"))
    ]
    total = money(summary.get("totalAmount")) or round(
        sum(l["amount"] for l in lines) - sum(d["amount"] for d in discounts), 2)
    return {
        "id": "ah-%s" % (detail.get("id") or summary.get("id")),
        "store": "Albert Heijn",
        "store_name": "Albert Heijn",
        "date": _date(summary.get("dateTime") or detail.get("dateTime")),
        "total": round(total, 2),
        "currency": "EUR",
        "lines": lines,
        "discounts": discounts,
    }
