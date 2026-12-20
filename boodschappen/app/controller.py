"""The one object that owns Boodschappen's state and does the work.

A sync goes:

1. Ask Lidl for tickets we have not seen (newest first; on the very first run,
   up to ``first_import`` of them, so there is history to learn from).
2. Save each one as a normalised receipt plus the raw answer.
3. Name every line: a known alias first, then Claude for the rest, then plain
   word matching if Claude is off or fails.
4. For tickets from the last ``checkoff_days`` days only: tick off the open
   shopping-list entries those lines satisfy. A tick based on a guess the
   household has not confirmed yet comes with a question ("is HALFV. HAVERDR.
   Havermelk?"); "no" un-ticks it.
5. Rebuild purchases.jsonl.
"""

from __future__ import annotations

import logging
import threading
from datetime import datetime, timedelta

from . import frequency
from .claude import ClaudeError
from .homeassistant import HomeAssistantError
from .lidl import LidlAuthError, LidlError
from .matching import best, key, list_entry_covers, tidy_name
from .receipts import normalize_lidl
from .store import now

LOG = logging.getLogger("boodschappen.controller")

BATCH = 80


class NotFound(KeyError):
    pass


class Controller:
    def __init__(self, store, lidl=None, ha=None, claude=None, checkoff_days=2,
                 first_import=60, clock=datetime.now):
        self.store = store
        self.lidl = lidl
        self.ha = ha
        self.claude = claude
        self.checkoff_days = checkoff_days
        self.first_import = first_import
        self.clock = clock
        self._lock = threading.RLock()
        self.status = {"last_sync": None, "error": None, "lidl": "unknown", "syncing": False}

    @property
    def state(self):
        return self.store.state

    # -- sync --------------------------------------------------------------

    def sync(self):
        with self._lock:
            if not self.lidl or not self.lidl.configured:
                self.status.update(lidl="missing", error=None)
                return {"new": 0}
            self.status["syncing"] = True
            try:
                fresh = self._fetch_new()
                self.status["lidl"] = "ok"
            except LidlAuthError as err:
                self.status.update(lidl="auth", error=str(err), syncing=False)
                LOG.warning("%s", err)
                return {"new": 0, "error": str(err)}
            except LidlError as err:
                self.status.update(lidl="error", error=str(err), syncing=False)
                LOG.warning("%s", err)
                return {"new": 0, "error": str(err)}
            items = self._items_or_none()
            open_summaries = [i["summary"] for i in items or [] if i["status"] == "needs_action"]
            raws = []
            for receipt in fresh:
                for line in receipt.get("lines") or []:
                    if key(line["raw"]) not in self.state["aliases"] and line["raw"] not in raws:
                        raws.append(line["raw"])
            hints = {}
            for start in range(0, len(raws), BATCH):
                hints.update(self._name_lines(raws[start:start + BATCH], open_summaries, "Lidl"))
            for receipt in sorted(fresh, key=lambda r: r.get("date") or ""):
                self._process(receipt, items, hints)
            self.store.rebuild_purchases()
            self.store.save()
            self.status.update(last_sync=now(), syncing=False)
            if self.status.get("lidl") == "ok" and items is not None:
                self.status["error"] = None
            if fresh:
                LOG.info("%d nieuwe ticket(s) verwerkt", len(fresh))
            return {"new": len(fresh)}

    def _fetch_new(self):
        known = set(self.state["processed"])
        first_run = not known
        fresh, page = [], 1
        while True:
            tickets, total, size = self.lidl.tickets_page(page)
            hit_known = False
            for summary in tickets:
                tid = str(summary.get("id") or "")
                if not tid:
                    continue
                if tid in known or self.store.has_receipt(tid):
                    hit_known = True
                    continue
                raw = self.lidl.ticket(tid)
                receipt = normalize_lidl(raw)
                if not receipt["id"]:
                    receipt["id"] = tid
                if not receipt["date"]:
                    receipt["date"] = normalize_lidl(summary)["date"]
                self.store.save_receipt(receipt, raw)
                fresh.append(receipt)
                if first_run and len(fresh) >= self.first_import:
                    return fresh
            if hit_known or not tickets or not size or page * size >= total:
                return fresh
            page += 1

    def _items_or_none(self):
        if not self.ha:
            return None
        try:
            return self.ha.items()
        except HomeAssistantError as err:
            self.status["error"] = str(err)
            LOG.warning("%s", err)
            return None

    def _recent(self, receipt):
        try:
            when = datetime.fromisoformat((receipt.get("date") or "")[:19])
        except ValueError:
            return False
        return when >= self.clock() - timedelta(days=self.checkoff_days)

    # -- naming lines ------------------------------------------------------

    def _alias_product(self, raw):
        alias = self.state["aliases"].get(key(raw))
        return alias.get("product") if alias else None

    def _set_alias(self, raw, pid, source, confirmed=False, confidence=None):
        entry = {"product": pid, "source": source, "confirmed": confirmed}
        if confidence is not None:
            entry["confidence"] = round(confidence, 2)
        self.state["aliases"][key(raw)] = entry

    def _rejected(self, raw, pid):
        return pid in (self.state["rejected"].get(key(raw)) or [])

    def _name_lines(self, raws, open_summaries, store_name):
        """Give every raw line in ``raws`` an alias. Returns {raw: list_entry} hints."""
        hints = {}
        todo = list(raws)
        if todo and self.claude and self.claude.configured:
            names = [p["name"] for p in self.state["products"].values()]
            try:
                answers = self.claude.map_lines(todo, names, open_summaries, store_name)
            except ClaudeError as err:
                LOG.warning("%s", err)
                self.store.log("Claude kon de lijnen niet benoemen: %s" % err)
                answers = []
            for answer in answers:
                raw = answer["line"]
                if raw not in todo:
                    continue
                todo.remove(raw)
                if not answer["product"]:
                    self._set_alias(raw, None, "ai", confidence=answer["confidence"])
                    continue
                pid = self.store.product(answer["product"])
                if self._rejected(raw, pid):
                    pid = self.store.product(tidy_name(raw))
                self._set_alias(raw, pid, "ai", confidence=answer["confidence"])
                if answer["list_entry"]:
                    hints[raw] = answer["list_entry"]
        for raw in todo:
            names = {p["name"]: pid for pid, p in self.state["products"].items()}
            name, s = best(raw, names)
            if name and s >= 0.99 and not self._rejected(raw, names[name]):
                self._set_alias(raw, names[name], "words")
            else:
                self._set_alias(raw, self.store.product(tidy_name(raw)), "raw")
        return hints

    # -- one receipt -------------------------------------------------------

    def _process(self, receipt, items, hints):
        if items is not None and self._recent(receipt):
            open_items = [i for i in items if i["status"] == "needs_action"]
            self._check_off(receipt, open_items, hints)
            ticked = {uid for uid, c in self.state["checked"].items() if c.get("receipt") == receipt["id"]}
            for item in items:
                if item["status"] == "needs_action" and item["uid"] in ticked:
                    item["status"] = "completed"
        if receipt["id"] not in self.state["processed"]:
            self.state["processed"].append(receipt["id"])

    def _check_off(self, receipt, open_items, hints):
        remaining = list(open_items)
        when = (receipt.get("date") or "")[:10]
        for line in receipt.get("lines") or []:
            raw = line["raw"]
            pid = self._alias_product(raw)
            if not pid:
                continue
            name = self.store.product_name(pid)
            target = None
            if raw in hints:
                target = next((i for i in remaining if i["summary"] == hints[raw]), None)
            if target is None:
                target = next((i for i in remaining if list_entry_covers(i["summary"], name)), None)
            if target is None:
                continue
            try:
                self.ha.set_status(target["uid"], True)
            except HomeAssistantError as err:
                self.status["error"] = str(err)
                LOG.warning("%s", err)
                return
            remaining.remove(target)
            self.state["checked"][target["uid"]] = {
                "summary": target["summary"], "raw": raw, "product": pid,
                "receipt": receipt["id"], "date": when, "at": now(),
            }
            self.store.log("Afgevinkt: %s (%s)" % (target["summary"], raw))
            alias = self.state["aliases"].get(key(raw)) or {}
            if not alias.get("confirmed"):
                self._ask(raw, pid, target, receipt)

    def _ask(self, raw, pid, target, receipt):
        qid = "%s:%s" % (receipt["id"], key(raw))
        if any(q["id"] == qid for q in self.state["questions"]):
            return
        self.state["questions"].append({
            "id": qid, "raw": raw, "product": pid, "uid": target["uid"],
            "summary": target["summary"], "receipt": receipt["id"], "asked": now(),
        })

    # -- answers and list actions -------------------------------------------

    def answer(self, qid, yes):
        with self._lock:
            question = next((q for q in self.state["questions"] if q["id"] == qid), None)
            if question is None:
                raise NotFound(qid)
            self.state["questions"].remove(question)
            raw, pid = question["raw"], question["product"]
            alias = self.state["aliases"].get(key(raw)) or {}
            if yes:
                alias.update(product=pid, confirmed=True)
                self.state["aliases"][key(raw)] = alias
                self.store.log("Onthouden: %s is %s" % (raw, self.store.product_name(pid)))
            else:
                rejected = self.state["rejected"].setdefault(key(raw), [])
                if pid not in rejected:
                    rejected.append(pid)
                own = self.store.product(tidy_name(raw))
                if own == pid:
                    own = self.store.product(tidy_name(raw) + " (ticket)")
                self._set_alias(raw, own, "user", confirmed=True)
                checked = self.state["checked"].get(question["uid"])
                if checked and checked.get("raw") == raw and self.ha:
                    try:
                        self.ha.set_status(question["uid"], False)
                        self.state["checked"].pop(question["uid"], None)
                    except HomeAssistantError as err:
                        self.status["error"] = str(err)
                self.store.log("Niet %s: %s terug op de lijst" % (self.store.product_name(pid), question["summary"]))
            self.store.rebuild_purchases()
            self.store.save()

    def set_done(self, uid, done):
        with self._lock:
            self.ha.set_status(uid, done)
            if not done and self.state["checked"].pop(uid, None) is not None:
                self.store.save()

    def add(self, summary):
        summary = " ".join(str(summary or "").split())
        if not summary:
            raise ValueError("Leeg item")
        with self._lock:
            self.ha.add(summary)

    def add_product(self, pid):
        with self._lock:
            name = self.store.product_name(pid)
            if not name:
                raise NotFound(pid)
            self.ha.add(name)

    # -- reading -----------------------------------------------------------

    def view(self):
        with self._lock:
            items = self._items_or_none()
            receipts = self.store.receipts()
            regulars = frequency.regulars(self.store.purchases(receipts), today=self.clock().date())
            open_items = [i for i in items or [] if i["status"] == "needs_action"]
            done_items = [i for i in items or [] if i["status"] == "completed"]
            for reg in regulars:
                reg["on_list"] = any(list_entry_covers(i["summary"], reg["name"]) for i in open_items)
            checked = self.state["checked"]
            done = []
            for item in done_items:
                info = checked.get(item["uid"])
                done.append(dict(item, raw=info["raw"] if info else None,
                                 date=info["date"] if info else None))
            last = receipts[-1] if receipts else None
            questions = self.state["questions"]
            return {
                "summary": {
                    "open": len(open_items),
                    "done": len(done_items),
                    "total": len(open_items) + len(done_items),
                    "by_ticket": sum(1 for d in done if d["raw"]),
                    "due": sum(1 for r in regulars if r["ratio"] >= 1 and not r["on_list"]),
                    "last_receipt": _receipt_summary(last) if last else None,
                },
                "question": dict(questions[0], product_name=self.store.product_name(questions[0]["product"]))
                if questions else None,
                "questions": len(questions),
                "open": open_items,
                "done": done,
                "regulars": regulars[:30],
                "receipts": [_receipt_summary(r) for r in reversed(receipts[-25:])],
                "status": dict(
                    self.status,
                    lidl_configured=bool(self.lidl and self.lidl.configured),
                    ai=bool(self.claude and self.claude.configured),
                    entity=self.ha.entity_id if self.ha else None,
                    list_ok=items is not None,
                    products=len(self.state["products"]),
                    log=self.state["log"][:10],
                ),
            }

    def receipt_detail(self, receipt_id):
        with self._lock:
            receipt = self.store.receipt(receipt_id)
            if receipt is None:
                raise NotFound(receipt_id)
            lines = []
            for line in receipt.get("lines") or []:
                alias = self.state["aliases"].get(key(line["raw"])) or {}
                lines.append(dict(line, product=self.store.product_name(alias.get("product")),
                                  confirmed=bool(alias.get("confirmed")), source=alias.get("source")))
            return dict(_receipt_summary(receipt), lines=lines)


def _receipt_summary(receipt):
    return {
        "id": receipt["id"],
        "date": receipt.get("date"),
        "store": receipt.get("store"),
        "store_name": receipt.get("store_name"),
        "total": receipt.get("total"),
        "count": len(receipt.get("lines") or []),
    }
