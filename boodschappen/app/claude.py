"""Asking Claude what receipt lines are.

One request per new ticket, with only the lines nobody has named yet. Claude
gets the products we already know (so it reuses "Halfvolle melk" instead of
inventing "Melk halfvol") and the open shopping-list entries (so it can say
which one a line satisfies), and answers with JSON.
"""

from __future__ import annotations

import base64
import json
import logging
import re
import time

import requests

LOG = logging.getLogger("boodschappen.claude")
API_URL = "https://api.anthropic.com/v1/messages"
TIMEOUT = 60

PROMPT = """You map Belgian supermarket receipt lines to products for a household shopping list.

Known products (reuse these names exactly when a line is one of them):
{products}

Open shopping-list entries (what the household still wants to buy):
{open_items}

Receipt lines from {store}:
{lines}

For every receipt line, answer with one object:
- "line": the receipt line exactly as given
- "product": a short, plain Dutch product name a person would write on a shopping list ("Halfvolle melk", "Bananen", "Magere platte kaas"). Reuse a known product name when it is the same product. Leave out brand, size and packaging. Use null for things that are not groceries: deposits (statiegeld, leeggoed), bags, discounts, totals.
- "list_entry": the open shopping-list entry this line satisfies, copied exactly, or null. Only when a person who wrote that entry would be happy with this product ("melk" is satisfied by halfvolle melk, "havermelk" is not).
- "confidence": 0 to 1, how sure you are of "product".

Answer with only a JSON array, no other text."""


READ_PROMPT = """This is a supermarket receipt (a photo, screenshot or PDF), most likely Belgian or Dutch.

Copy out the purchased articles exactly as printed. Answer with only one JSON object:

{
  "store": "chain name, e.g. Lidl, Albert Heijn, Colruyt, Delhaize",
  "store_name": "chain plus location as printed, e.g. Lidl Oostkamp",
  "date": "YYYY-MM-DDTHH:MM:SS of the purchase (from the till line, not a card slip)",
  "total": 46.96,
  "lines": [
    {"raw": "SKYR YOGHURT", "quantity": 3, "unit": "st", "unit_price": 1.79, "amount": 5.37, "discount": 0.81}
  ]
}

Rules:
- One entry per article line, in printed order. "raw" is the article text exactly as printed, without prices or the VAT letter.
- "quantity": the count, or the weight in kg for weighed goods (then "unit" is "kg", else "st"). "unit_price" per piece or per kg. "amount" is the printed line amount before discounts.
- A discount line (Lidl Plus, KORTING, Bonus, a negative amount) is not an article: add its amount, as a positive number, to "discount" of the article above it.
- Leave out everything that is not an article: totals, payment and card slips, meal vouchers, VAT tables, savings summaries, coupons, points, deposits returned.
- Numbers use a decimal point. "total" is the amount to pay (Te betalen / Totaal), before payment methods.
- If something is unreadable, give your best reading rather than skipping the line."""

MATCH_PROMPT = """You find supermarket promotions that matter to one Belgian household.

Products this household buys (number, name, and how they appeared on receipts):
{products}

Promotions (number, store, what it is, deal):
{offers}

Say which promotions are for a product the household buys. A promotion matches when a person who buys that product would plausibly buy what is on offer: the same kind of product, also from another brand or in another size. A promotion on a whole range ("Alle Danone") matches a product that is normally in that range.
Do not match on a shared word alone: "melk" is not "melkchocolade", "havermelk" is not "halfvolle melk", "kipfilet" (meat) is not "kipfilet" crisps. When unsure, leave it out.

Answer with only a JSON array of objects {{"offer": <promotion number>, "product": <product number>}}, one per matching pair. No matches: []."""

FOLDER_PROMPT = """These are pages of a weekly Lidl folder.

List every promotion on food, drinks and everyday household consumables (cleaning, paper, personal care, pet food). Skip tools, clothing, toys, furniture, plants, electronics, recipes and general advertising.

Answer with only a JSON array, one object per promotion:
{"title": "brand and product as printed", "size": "pack size as printed or empty", "deal": "the discount as printed, e.g. -25%, 1+1 gratis, or empty", "price": 1.49, "note": "conditions as printed, e.g. met Lidl Plus, or valid days, or empty"}
"price" is the promotional price as a number, or null when it is not printed. Do not invent anything. No promotions on these pages: []."""

MEDIA_TYPES = {"image/jpeg", "image/png", "image/webp", "image/gif", "application/pdf"}
MAX_BYTES = 5 * 1024 * 1024


class ClaudeError(RuntimeError):
    pass


def _json_object(text):
    match = re.search(r"\{.*\}", text or "", re.S)
    if not match:
        raise ClaudeError("Claude gaf geen JSON terug.")
    try:
        return json.loads(match.group(0))
    except ValueError as err:
        raise ClaudeError("Claude gaf ongeldige JSON terug: %s" % err) from err


def _number(value):
    from .receipts import amount
    return amount(value)


def _bullets(values):
    values = [v for v in values if v]
    return "\n".join("- " + v for v in values) if values else "(none)"


def _json_array(text):
    """The list of objects in Claude's answer.

    Also salvages a list that was cut off (the answer hit its token limit):
    every complete ``{...}`` object before the cut is kept.
    """
    text = text or ""
    match = re.search(r"\[.*\]", text, re.S)
    if match:
        try:
            data = json.loads(match.group(0))
            return [d for d in data if isinstance(d, dict)]
        except ValueError:
            pass
    salvaged = []
    for chunk in re.findall(r"\{[^{}]*\}", text):
        try:
            item = json.loads(chunk)
        except ValueError:
            continue
        if isinstance(item, dict):
            salvaged.append(item)
    if salvaged:
        return salvaged
    LOG.warning("Claude answered without a usable JSON list: %r", text[:300])
    raise ClaudeError("Claude gaf geen JSON-lijst terug.")


class Claude:
    def __init__(self, api_key, model="claude-haiku-5-5", session=None):
        self.api_key = api_key
        self.model = model or "claude-haiku-5-5"
        self.http = session or requests.Session()
        self.last_stop = None
        self.usage = {"calls": 0, "input_tokens": 0, "output_tokens": 0, "since": time.strftime("%Y-%m-%dT%H:%M:%S")}

    @property
    def configured(self):
        return bool(self.api_key)

    def _ask(self, content, max_tokens, what="vraag"):
        started = time.time()
        if LOG.isEnabledFor(logging.DEBUG):
            shown = content if isinstance(content, str) else " ".join(
                c.get("text", "[%s]" % c.get("type")) for c in content)
            LOG.debug("Naar Claude (%s):\n%s", what, shown)
        try:
            resp = self.http.post(
                API_URL,
                headers={
                    "x-api-key": self.api_key,
                    "anthropic-version": "2023-06-01",
                    "content-type": "application/json",
                },
                json={
                    "model": self.model,
                    "max_tokens": max_tokens,
                    "messages": [{"role": "user", "content": content}],
                },
                timeout=TIMEOUT,
            )
        except requests.RequestException as err:
            raise ClaudeError("Claude is niet bereikbaar: %s" % err) from err
        if resp.status_code >= 300:
            raise ClaudeError("Claude antwoordde %s: %s" % (resp.status_code, resp.text[:300]))
        body = resp.json()
        self.last_stop = body.get("stop_reason")
        usage = body.get("usage") or {}
        self.usage["calls"] += 1
        self.usage["input_tokens"] += int(usage.get("input_tokens") or 0)
        self.usage["output_tokens"] += int(usage.get("output_tokens") or 0)
        text = "".join(part.get("text", "") for part in body.get("content") or [] if part.get("type") == "text")
        LOG.info("Claude (%s): %d tokens in, %d uit, %.1f s, stop: %s", what,
                 int(usage.get("input_tokens") or 0), int(usage.get("output_tokens") or 0),
                 time.time() - started, self.last_stop)
        LOG.debug("Antwoord van Claude (%s):\n%s", what, text)
        return text

    def read_receipt(self, data, media_type):
        """A receipt image or PDF -> the store-neutral receipt dict (without id)."""
        media_type = (media_type or "").split(";")[0].strip().lower()
        if media_type == "image/jpg":
            media_type = "image/jpeg"
        if media_type not in MEDIA_TYPES:
            raise ClaudeError("Dit bestandstype (%s) kan ik niet lezen: stuur een afbeelding of PDF." % (media_type or "?"))
        if len(data) > MAX_BYTES:
            raise ClaudeError("Het bestand is groter dan 5 MB. Stuur een schermafbeelding of een kleinere foto.")
        encoded = base64.b64encode(data).decode()
        kind = "document" if media_type == "application/pdf" else "image"
        content = [
            {"type": kind, "source": {"type": "base64", "media_type": media_type, "data": encoded}},
            {"type": "text", "text": READ_PROMPT},
        ]
        found = _json_object(self._ask(content, 8000, "ticket lezen"))
        lines = []
        for line in found.get("lines") or []:
            if not isinstance(line, dict) or not str(line.get("raw") or "").strip():
                continue
            quantity = _number(line.get("quantity")) or 1.0
            unit_price = _number(line.get("unit_price"))
            amount = _number(line.get("amount")) or round(quantity * unit_price, 2)
            lines.append({
                "raw": " ".join(str(line["raw"]).split()),
                "quantity": round(quantity, 3),
                "unit": "kg" if str(line.get("unit") or "").lower() == "kg" else "st",
                "unit_price": round(unit_price or (amount / quantity if quantity else 0), 2),
                "amount": round(amount, 2),
                "discount": round(abs(_number(line.get("discount"))), 2),
                "article_id": "",
            })
        if not lines:
            raise ClaudeError("Ik vond geen artikels op dit ticket.")
        date = str(found.get("date") or "").strip()[:19]
        return {
            "store": str(found.get("store") or "").strip() or "Onbekend",
            "store_name": str(found.get("store_name") or found.get("store") or "").strip(),
            "date": date,
            "total": round(_number(found.get("total")) or sum(l["amount"] - l["discount"] for l in lines), 2),
            "currency": "EUR",
            "lines": lines,
        }

    def match_promos(self, offers, products):
        """[(offer id, product id)] pairs. ``products``: [{id, name, texts}]."""
        if not offers or not products:
            return []
        prompt = MATCH_PROMPT.format(
            products="\n".join("%d. %s (%s)" % (n, p["name"], "; ".join(p.get("texts") or []))
                               for n, p in enumerate(products, 1)),
            offers="\n".join("%d. [%s] %s — %s%s" % (
                n, o["store"], o["title"], o["deal"] or "promo", " (%s)" % o["detail"] if o["detail"] else "")
                for n, o in enumerate(offers, 1)),
        )
        text = self._ask(prompt, 6000, "%d promo's koppelen" % len(offers))
        if self.last_stop == "max_tokens" and len(offers) > 1:
            half = len(offers) // 2
            return self.match_promos(offers[:half], products) + self.match_promos(offers[half:], products)
        out = []
        for item in _json_array(text):
            try:
                o, p = int(item.get("offer")), int(item.get("product"))
            except (TypeError, ValueError):
                continue
            if 1 <= o <= len(offers) and 1 <= p <= len(products):
                pair = (offers[o - 1]["id"], products[p - 1]["id"])
                if pair not in out:
                    out.append(pair)
        return out

    def read_folder_pages(self, images):
        """[(bytes, media type)] of folder pages -> [{title, size, deal, price, note}]."""
        content = [{"type": "image", "source": {"type": "base64", "media_type": kind,
                                                  "data": base64.b64encode(data).decode()}} for data, kind in images]
        content.append({"type": "text", "text": FOLDER_PROMPT})
        text = self._ask(content, 8000, "%d folderpagina's lezen" % len(images))
        if self.last_stop == "max_tokens" and len(images) > 1:
            half = len(images) // 2
            return self.read_folder_pages(images[:half]) + self.read_folder_pages(images[half:])
        return [{
            "title": str(i.get("title") or "").strip(), "size": str(i.get("size") or "").strip(),
            "deal": str(i.get("deal") or "").strip(), "price": _number(i.get("price")) or None,
            "note": str(i.get("note") or "").strip(),
        } for i in _json_array(text) if i.get("title")]

    def map_lines(self, lines, products, open_items, store="Lidl"):
        """[{line, product, list_entry, confidence}] for ``lines``."""
        if not lines:
            return []
        prompt = PROMPT.format(
            products=_bullets(sorted(products)),
            open_items=_bullets(open_items),
            store=store,
            lines=_bullets(lines),
        )
        text = self._ask(prompt, 8000, "%d regels benoemen" % len(lines))
        if self.last_stop == "max_tokens" and len(lines) > 1:
            # Too many lines for one answer: ask again in two halves.
            half = len(lines) // 2
            return (self.map_lines(lines[:half], products, open_items, store)
                    + self.map_lines(lines[half:], products, open_items, store))
        wanted = set(lines)
        out = []
        for item in _json_array(text):
            line = str(item.get("line") or "")
            if line not in wanted:
                continue
            product = item.get("product")
            entry = item.get("list_entry")
            try:
                confidence = float(item.get("confidence") or 0)
            except (TypeError, ValueError):
                confidence = 0.0
            out.append(
                {
                    "line": line,
                    "product": str(product).strip() if product else None,
                    "list_entry": str(entry).strip() if entry and entry in open_items else None,
                    "confidence": max(0.0, min(1.0, confidence)),
                }
            )
        return out
