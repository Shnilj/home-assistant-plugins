"""Asking Claude what receipt lines are.

One request per new ticket, with only the lines nobody has named yet. Claude
gets the products we already know (so it reuses "Halfvolle melk" instead of
inventing "Melk halfvol") and the open shopping-list entries (so it can say
which one a line satisfies), and answers with JSON.
"""

from __future__ import annotations

import json
import logging
import re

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


class ClaudeError(RuntimeError):
    pass


def _bullets(values):
    values = [v for v in values if v]
    return "\n".join("- " + v for v in values) if values else "(none)"


def _json_array(text):
    match = re.search(r"\[.*\]", text or "", re.S)
    if not match:
        raise ClaudeError("Claude gaf geen JSON-lijst terug.")
    try:
        data = json.loads(match.group(0))
    except ValueError as err:
        raise ClaudeError("Claude gaf ongeldige JSON terug: %s" % err) from err
    return [d for d in data if isinstance(d, dict)]


class Claude:
    def __init__(self, api_key, model="claude-haiku-5-5", session=None):
        self.api_key = api_key
        self.model = model or "claude-haiku-5-5"
        self.http = session or requests.Session()

    @property
    def configured(self):
        return bool(self.api_key)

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
                    "max_tokens": 4000,
                    "messages": [{"role": "user", "content": prompt}],
                },
                timeout=TIMEOUT,
            )
        except requests.RequestException as err:
            raise ClaudeError("Claude is niet bereikbaar: %s" % err) from err
        if resp.status_code >= 300:
            raise ClaudeError("Claude antwoordde %s: %s" % (resp.status_code, resp.text[:300]))
        body = resp.json()
        text = "".join(part.get("text", "") for part in body.get("content") or [] if part.get("type") == "text")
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
