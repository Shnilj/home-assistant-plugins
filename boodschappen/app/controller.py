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

import hashlib
import logging
import os
import re
import threading
import time
import unicodedata
from difflib import SequenceMatcher
from collections import Counter
from datetime import datetime, timedelta

from . import frequency, insights
from . import promos as promo_sources
from .claude import ClaudeError
from .homeassistant import HomeAssistantError
from .ah import AHAuthError, AHError
from .lidl import LidlAuthError, LidlError
from .matching import _same as _same_word
from .matching import best, key, list_entry_covers, tidy_name, words
from .receipts import normalize_ah, normalize_lidl
from .promos import PromoError
from .store import now, read_json, slugify, write_json

LOG = logging.getLogger("boodschappen.controller")

BATCH = 30
LOGIN_TTL = 30 * 60
PROMO_BATCH = 60      # promotions per question to Claude
FOLDER_BATCH = 4      # folder pages per question
PROMO_HOURS = (9, 21)  # the daily search (and its notification) stays within these
RENOTIFY_DAYS = 10


class NotFound(KeyError):
    pass


class Controller:
    def __init__(self, store, lidl=None, ha=None, claude=None, checkoff_days=2, ah=None, notify_service="",
                 panel_path="", promos=True, promo_days=60, folder=None,
                 first_import=60, clock=datetime.now):
        self.store = store
        self.lidl = lidl
        self.ah = ah
        self.notify_service = (notify_service or "").strip()
        self.panel_path = panel_path
        self.ha = ha
        self.claude = claude
        self.checkoff_days = checkoff_days
        self.first_import = first_import
        self.clock = clock
        self._lock = threading.RLock()
        self._sync_lock = threading.Lock()
        self.promos_on = bool(promos)
        self.promo_days = promo_days
        self.folder = folder
        self.promos_path = os.path.join(store.folder, "promos", "promos.json")
        self.promos = dict(_empty_promos(), **(read_json(self.promos_path) or {}))
        self.status = {"last_sync": None, "error": None, "lidl": "unknown", "syncing": False,
                       "ah": "unknown", "ah_error": None}

    def _task(self, name, done=0, total=None, detail=None):
        """What the add-on is busy with right now, for the panel to show."""
        if name is None:
            self.status["task"] = None
            return
        self.status["task"] = {"name": name, "done": done, "total": total, "detail": detail, "at": now()}
        LOG.info("%s%s%s", name, " %d/%s" % (done, total) if total else "", " · " + detail if detail else "")

    @property
    def state(self):
        return self.store.state

    # -- sync --------------------------------------------------------------

    def sync(self):
        """Fetch and digest new Lidl tickets.

        The slow parts (Lidl, Claude) run outside ``_lock``, so the panel stays
        responsive while a first import of 60 tickets is under way. ``_sync_lock``
        keeps two syncs from running at once.
        """
        if not self._sync_lock.acquire(blocking=False):
            return {"new": 0, "busy": True}
        try:
            self.status["syncing"] = True
            fresh, errors = [], []
            if self.lidl and self.lidl.configured:
                try:
                    fresh += self._fetch_new()
                    self.status.update(lidl="ok", error=None)
                except LidlAuthError as err:
                    self.status.update(lidl="auth", error=str(err))
                    errors.append(str(err))
                except LidlError as err:
                    self.status.update(lidl="error", error=str(err))
                    errors.append(str(err))
            else:
                self.status.update(lidl="missing")
            if self.ah and self.ah.configured:
                try:
                    fresh += self._fetch_new_ah()
                    self.status.update(ah="ok", ah_error=None)
                except AHAuthError as err:
                    self.status.update(ah="auth", ah_error=str(err))
                    errors.append(str(err))
                except AHError as err:
                    self.status.update(ah="error", ah_error=str(err))
                    errors.append(str(err))
            else:
                self.status.update(ah="missing")
            for err in errors:
                LOG.warning("%s", err)
            if fresh:
                self._digest(fresh)
                LOG.info("%d nieuwe ticket(s) verwerkt", len(fresh))
                self._announce(fresh)
            with self._lock:
                self._fix_ah_dates()
                if self._merge_duplicates():
                    self.store.rebuild_purchases()
                    self.store.save()
            self.status["last_sync"] = now()
            result = {"new": len(fresh)}
            if errors:
                result["error"] = " · ".join(errors)
            return result
        finally:
            self.status["syncing"] = False
            self._task(None)
            self._sync_lock.release()

    def _announce(self, fresh):
        """Tell Home Assistant about tickets fetched from a store.

        Always fires a ``boodschappen_receipt`` event per ticket (for your own
        automations). With ``notify_service`` set, also sends a phone
        notification: one per ticket, or one summary when a round brings more
        than three (the first import brings up to 60).
        """
        if not self.ha:
            return
        with self._lock:
            ticked = {}
            for info in self.state["checked"].values():
                ticked[info.get("receipt")] = ticked.get(info.get("receipt"), 0) + 1
        for receipt in fresh:
            data = {
                "id": receipt["id"], "store": receipt.get("store"), "store_name": receipt.get("store_name"),
                "date": receipt.get("date"), "total": receipt.get("total"),
                "articles": len(receipt.get("lines") or []), "ticked": ticked.get(receipt["id"], 0),
                "source": receipt.get("source") or "fetch",
            }
            try:
                self.ha.fire_event("boodschappen_receipt", data)
            except HomeAssistantError as err:
                LOG.warning("Event niet verstuurd: %s", err)
        if not self.notify_service:
            return
        extra = {"tag": "boodschappen", "group": "boodschappen"}
        if self.panel_path:
            extra["clickAction"] = self.panel_path
        if len(fresh) > 3:
            title = "%d nieuwe tickets" % len(fresh)
            stores = sorted({r.get("store") or "?" for r in fresh})
            message = "Opgehaald bij %s. Bekijk ze in Boodschappen." % " en ".join(stores)
            messages = [(title, message)]
        else:
            messages = []
            for r in fresh:
                n = ticked.get(r["id"], 0)
                messages.append((
                    "Nieuw ticket: %s" % (r.get("store_name") or r.get("store") or "winkel"),
                    "%s · %d artikels%s" % (
                        ("€ %.2f" % float(r.get("total") or 0)).replace(".", ","),
                        len(r.get("lines") or []),
                        " · %d afgevinkt op je lijst" % n if n else "",
                    ),
                ))
        for title, message in messages:
            try:
                self.ha.notify(self.notify_service, title, message, dict(extra, tag="boodschappen-" + title))
            except HomeAssistantError as err:
                LOG.warning("Melding niet verstuurd: %s", err)
                with self._lock:
                    self.store.log("Melding niet verstuurd: %s" % err)
                break

    def _digest(self, fresh):
        """Name the lines of new receipts, tick off, save. Returns the list items.

        Call it without holding ``_lock``: Claude is asked outside the lock.
        """
        items = self._items_or_none()
        open_summaries = [i["summary"] for i in items or [] if i["status"] == "needs_action"]
        with self._lock:
            raws = []
            for receipt in fresh:
                for line in receipt.get("lines") or []:
                    if key(line["raw"]) not in self.state["aliases"] and line["raw"] not in raws:
                        raws.append(line["raw"])
            names = [p["name"] for p in self.state["products"].values()]
        store_name = (fresh[0].get("store") if fresh else None) or "Lidl"
        answers = self._ask_claude(raws, names, open_summaries, store_name)
        with self._lock:
            hints = self._apply_names(raws, answers)
            for receipt in sorted(fresh, key=lambda r: r.get("date") or ""):
                self._process(receipt, items, hints)
            self.store.rebuild_purchases()
            self.store.save()
        return items

    # -- signing in to Lidl Plus from the panel ----------------------------

    def lidl_login_start(self):
        if not self.lidl:
            raise ValueError("Lidl Plus is niet beschikbaar in deze add-on.")
        url, state, verifier = self.lidl.login_url()
        now_ = time.time()
        self._logins = {k: v for k, v in getattr(self, "_logins", {}).items() if now_ - v[1] < LOGIN_TTL}
        self._logins[state] = (verifier, now_)
        return {"url": url, "state": state}

    def lidl_login_finish(self, pasted, state=None):
        """``pasted``: the com.lidlplus.app://callback?code=… address, or just the code."""
        text = str(pasted or "").strip()
        found = re.search(r"[?&]code=([^&\s'\"]+)", text)
        code = found.group(1) if found else (text if re.fullmatch(r"[A-Za-z0-9._-]{16,}", text) else "")
        if not code:
            raise ValueError("Ik vond geen code. Plak het hele adres dat begint met com.lidlplus.app://callback?code=")
        got_state = re.search(r"[?&]state=([^&\s'\"]+)", text)
        logins = getattr(self, "_logins", {})
        key_ = (got_state.group(1) if got_state else None) or state
        if key_ not in logins and logins:
            key_ = max(logins, key=lambda k: logins[k][1])
        if key_ not in logins:
            raise ValueError("Deze inlogpoging is verlopen. Tik opnieuw op 'Open de Lidl-login'.")
        verifier = logins.pop(key_)[0]
        self.lidl.exchange_code(code, verifier)
        self.status.update(lidl="ok", error=None)
        self.store.log("Lidl Plus gekoppeld")
        self.store.save()
        threading.Thread(target=self._sync_quietly, name="first-sync", daemon=True).start()
        return {"ok": True}

    def ah_login_start(self):
        if not self.ah:
            raise ValueError("Albert Heijn is niet beschikbaar in deze add-on.")
        return {"url": self.ah.login_url(), "site": self.ah.site}

    def ah_login_finish(self, pasted):
        """``pasted``: the appie://login-exit?code=… address, or just the code."""
        code = self.ah.code_from(pasted)
        if not code:
            raise ValueError("Ik vond geen code. Plak het hele adres dat begint met appie://login-exit?code=")
        self.ah.exchange_code(code)
        self.status.update(ah="ok", ah_error=None)
        self.store.log("Albert Heijn gekoppeld")
        self.store.save()
        threading.Thread(target=self._sync_quietly, name="first-sync", daemon=True).start()
        return {"ok": True}

    def _sync_quietly(self):
        try:
            self.sync()
        except Exception:  # noqa: BLE001
            LOG.exception("Eerste sync na koppelen mislukt")

    # -- uploads -----------------------------------------------------------

    def _duplicate_of(self, receipt):
        """An existing receipt for the same purchase (see ``same_purchase``)."""
        for other in self.store.receipts():
            if other.get("id") != receipt.get("id") and same_purchase(other, receipt):
                return other
        return None

    def _merge_duplicates(self):
        """A shared receipt and a fetched one for the same purchase: keep the fetched one.

        The fetched one is exact (the store's own data); the shared one was
        read from a picture. The shared one moves to receipts/replaced/.
        Hold ``_lock``.
        """
        receipts = self.store.receipts()
        fetched = [r for r in receipts if r.get("source") != "upload"]
        merged = 0
        for upload in [r for r in receipts if r.get("source") == "upload"]:
            twin = next((r for r in fetched if same_purchase(r, upload)), None)
            if twin is None or not self.store.archive_receipt(upload):
                continue
            self.state["evaluated"].pop(upload["id"], None)
            merged += 1
            self.store.log("Dubbel ticket opgeruimd: %s %s (gedeeld) = %s (opgehaald)" % (
                upload.get("store") or "", (upload.get("date") or "")[:16].replace("T", " "),
                twin.get("store") or ""))
        return merged

    def _fix_ah_dates(self):
        """Albert Heijn receipts stored before 0.7.1 kept the UTC time. Hold ``_lock``."""
        fixed = 0
        for receipt in self.store.receipts():
            if not receipt["id"].startswith("ah-") or receipt.get("tz_fixed"):
                continue
            raw = read_json(os.path.join(self.store.raw_dir, "%s.json" % slugify(receipt["id"], "x"))) or {}
            summary = raw.get("summary") or {}
            if summary.get("dateTime"):
                new = normalize_ah(raw.get("detail") or {}, summary)["date"]
                if new and new != receipt.get("date"):
                    self.store.archive_receipt(receipt)  # the file name holds the old date
                    replaced = os.path.join(self.store.receipts_dir, "replaced",
                                            os.path.basename(self.store.receipt_path(receipt)))
                    if os.path.exists(replaced):
                        os.unlink(replaced)
                    receipt["date"] = new
                    fixed += 1
            receipt["tz_fixed"] = True
            self.store.save_receipt(receipt)
        return fixed

    def ingest(self, data, media_type, keep_image=False):
        """A shared receipt image or PDF: read it, then treat it like a fetched ticket."""
        if not data:
            raise ValueError("Er kwam geen bestand mee.")
        if not self.claude or not self.claude.configured:
            raise ValueError("Om een ticket te lezen is een Claude API-key nodig: vul die in bij de opties.")
        digest = hashlib.sha1(data).hexdigest()[:12]
        rid = "upload-" + digest
        with self._lock:
            known = self.store.receipt(rid)
            if known:
                return {"receipt": _receipt_summary(known), "duplicate": True, "ticked": 0}
        receipt = self.claude.read_receipt(data, media_type)  # slow: outside the lock
        receipt["id"] = rid
        receipt["source"] = "upload"
        if not receipt["date"]:
            receipt["date"] = now()
        with self._lock:
            twin = self._duplicate_of(receipt)
            if twin:
                return {"receipt": _receipt_summary(twin), "duplicate": True, "ticked": 0}
            self.store.save_receipt(receipt, {"source": "upload", "media_type": media_type, "sha1": digest})
            if keep_image:
                self.store.save_image(rid, data, media_type)
            before = set(self.state["checked"])
        self._digest([receipt])
        with self._lock:
            ticked = len(set(self.state["checked"]) - before)
            self.store.log("Ticket gelezen: %s, %s, %d artikels" % (
                receipt.get("store_name") or receipt["store"], receipt["date"][:10], len(receipt["lines"])))
            self.store.save()
            return {"receipt": _receipt_summary(receipt), "duplicate": False, "ticked": ticked}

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
                limit = min(total, self.first_import) if first_run and total else (total or None)
                self._task("Tickets ophalen bij Lidl", len(fresh), limit)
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

    def _fetch_new_ah(self):
        known = set(self.state["processed"])
        first_run = not any(k.startswith("ah-") for k in known)
        fresh, offset, limit = [], 0, 25
        while True:
            page = self.ah.receipts_page(offset, limit)
            hit_known = False
            for summary in page:
                rid = "ah-%s" % summary.get("id")
                if not summary.get("id"):
                    continue
                if rid in known or self.store.has_receipt(rid):
                    hit_known = True
                    continue
                self._task("Kassabonnen ophalen bij Albert Heijn", len(fresh),
                           self.first_import if first_run else None)
                raw = self.ah.receipt(summary["id"])
                receipt = normalize_ah(raw, summary)
                self.store.save_receipt(receipt, {"summary": summary, "detail": raw})
                fresh.append(receipt)
                if first_run and len(fresh) >= self.first_import:
                    return fresh
            if hit_known or len(page) < limit:
                return fresh
            offset += limit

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

    def _ask_claude(self, raws, names, open_summaries, store_name):
        """Claude's answers for ``raws``, in batches. No lock held, no state touched."""
        answers = []
        if not raws or not (self.claude and self.claude.configured):
            return answers
        failed, last_error = 0, None
        groups = (len(raws) + BATCH - 1) // BATCH
        for n, start in enumerate(range(0, len(raws), BATCH)):
            self._task("Claude benoemt regels", n, groups, "%d regels per keer" % BATCH)
            try:
                answers.extend(self.claude.map_lines(raws[start:start + BATCH], names, open_summaries, store_name))
            except ClaudeError as err:
                failed += 1
                last_error = err
                LOG.warning("%s", err)
        if failed:
            with self._lock:
                self.store.log("Claude kon %d van %d groepen regels niet benoemen: %s" % (
                    failed, (len(raws) + BATCH - 1) // BATCH, last_error))
        return answers

    def rename_unnamed(self):
        """Ask Claude again for every line that only got its receipt text as a name.

        Those are lines named while Claude was off or failed (source "raw"),
        never ones the household fixed by hand.
        """
        if not (self.claude and self.claude.configured):
            raise ValueError("Zonder Claude API-key kan ik de regels niet benoemen.")
        if not self._sync_lock.acquire(blocking=False):
            return {"busy": True, "renamed": 0}
        try:
            self.status["syncing"] = True
            with self._lock:
                raws = sorted({r["raw"] for r in self.store.purchases()
                               if (self.state["aliases"].get(key(r["raw"])) or {}).get("source") == "raw"})
                names = [p["name"] for pid, p in self.state["products"].items()
                         if any(a.get("product") == pid and a.get("source") != "raw"
                                for a in self.state["aliases"].values())]
            answers = self._ask_claude(raws, names, [], "Lidl")
            with self._lock:
                answered = {a["line"] for a in answers}
                for raw in answered:
                    self.state["aliases"].pop(key(raw), None)
                self._apply_names([r for r in raws if r in answered], answers)
                self._forget_unused_products()
                self.store.rebuild_purchases()
                if answered:
                    self.store.log("%d regels opnieuw benoemd" % len(answered))
                self.store.save()
            return {"renamed": len(answered), "left": len(raws) - len(answered)}
        finally:
            self.status["syncing"] = False
            self._task(None)
            self._sync_lock.release()

    def unnamed_count(self):
        with self._lock:
            return sum(1 for a in self.state["aliases"].values() if a.get("source") == "raw")

    def _apply_names(self, raws, answers):
        """Give every raw line in ``raws`` an alias. Returns {raw: list_entry} hints. Hold ``_lock``."""
        hints = {}
        todo = [r for r in raws if key(r) not in self.state["aliases"]]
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
        ticked = self.state["evaluated"].setdefault(receipt["id"], [])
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
            self.state["cart"].pop(target["uid"], None)
            if raw not in ticked:
                ticked.append(raw)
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
                ev = self.state["evaluated"].get(question.get("receipt"))
                if ev and raw in ev:
                    ev.remove(raw)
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

    def relabel(self, raw, name):
        """Say what a receipt text is: a product name (existing or new), or None for "not a grocery".

        Holds for every receipt with that text, past ones included.
        """
        raw = " ".join(str(raw or "").split())
        if not raw:
            raise ValueError("Geen ticketregel opgegeven.")
        with self._lock:
            name = " ".join(str(name or "").split()) or None
            pid = self.store.product(name) if name else None
            self._set_alias(raw, pid, "user", confirmed=True)
            rejected = self.state["rejected"].get(key(raw))
            if pid and rejected and pid in rejected:
                rejected.remove(pid)
            self.state["questions"] = [q for q in self.state["questions"] if key(q["raw"]) != key(raw)]
            self.store.log("%s is nu %s" % (raw, name or "geen boodschap"))
            self._forget_unused_products()
            self.store.rebuild_purchases()
            self.store.save()
            return {"raw": raw, "product_id": pid, "product": name}

    def rename_product(self, pid, name):
        """Rename a product; renaming it to another product's name merges the two."""
        name = " ".join(str(name or "").split())
        if not name:
            raise ValueError("Een product heeft een naam nodig.")
        with self._lock:
            products = self.state["products"]
            if pid not in products:
                raise NotFound(pid)
            other = next((p for p, v in products.items() if p != pid and v["name"].lower() == name.lower()), None)
            if other:
                for alias in self.state["aliases"].values():
                    if alias.get("product") == pid:
                        alias["product"] = other
                for question in self.state["questions"]:
                    if question.get("product") == pid:
                        question["product"] = other
                del products[pid]
                self._promos_merged(pid, other)
                self.store.log("%s samengevoegd met %s" % (name, products[other]["name"]))
                pid = other
            else:
                old = products[pid]["name"]
                products[pid]["name"] = name
                self.store.log("%s heet nu %s" % (old, name))
            self.store.rebuild_purchases()
            self.store.save()
            return {"product_id": pid, "name": products[pid]["name"]}

    def _forget_unused_products(self):
        used = {a.get("product") for a in self.state["aliases"].values()}
        used |= {q.get("product") for q in self.state["questions"]}
        for pid in [p for p in self.state["products"] if p not in used]:
            del self.state["products"][pid]

    def search(self, query, limit=50):
        """Every receipt text bought, grouped per product and text, that matches ``query``.

        Matches the product name or the receipt text, ignoring case, accents,
        spaces and dots ("proteinepasta" finds "PROT. PASTA" only if a word
        matches, but finds "PROTEINE PASTA" and "Proteïnepasta" outright).
        """
        query = " ".join(str(query or "").split())
        if not query:
            return []
        flat = _flat(query)
        asked = words(query)
        groups = {}
        with self._lock:
            for row in self.store.purchases():
                name = row.get("product") or ""
                haystack = name + " " + row["raw"]
                hit = flat in _flat(name) or flat in _flat(row["raw"])
                if not hit and asked:
                    got = words(haystack)
                    hit = all(any(_near(a, g) for g in got) for a in asked)
                if not hit:
                    continue
                k = (row.get("product_id"), key(row["raw"]))
                group = groups.setdefault(k, {
                    "product": name or None, "product_id": row.get("product_id"), "raw": row["raw"],
                    "times": 0, "last": "", "unit_price": None, "stores": [],
                })
                group["times"] += 1
                if (row.get("date") or "") >= group["last"]:
                    group["last"] = row.get("date") or ""
                    group["unit_price"] = row.get("unit_price")
                store = row.get("store")
                if store and store not in group["stores"]:
                    group["stores"].append(store)
        out = sorted(groups.values(), key=lambda g: g["last"], reverse=True)
        return out[:limit]

    def products_overview(self):
        """Every product with its receipt texts and how it was bought, for the Producten page."""
        with self._lock:
            stats = {}
            for row in self.store.purchases():
                pid = row.get("product_id")
                if not pid:
                    continue
                st = stats.setdefault(pid, {"times": 0, "last": "", "unit_price": None, "spent": 0.0, "stores": set()})
                st["times"] += 1
                st["spent"] += float(row.get("amount") or 0) - float(row.get("discount") or 0)
                if (row.get("date") or "") >= st["last"]:
                    st["last"], st["unit_price"] = row.get("date") or "", row.get("unit_price")
                if row.get("store"):
                    st["stores"].add(row["store"])
            texts = {}
            for raw_key, alias in self.state["aliases"].items():
                pid = alias.get("product")
                if pid:
                    texts.setdefault(pid, []).append({
                        "raw": raw_key, "source": alias.get("source"), "confirmed": bool(alias.get("confirmed"))})
            out = []
            for pid, product in self.state["products"].items():
                st = stats.get(pid, {})
                aliases = sorted(texts.get(pid, []), key=lambda t: t["raw"])
                out.append({
                    "id": pid, "name": product["name"],
                    "times": st.get("times", 0), "last": st.get("last") or None,
                    "unit_price": st.get("unit_price"), "spent": round(st.get("spent", 0.0), 2),
                    "stores": sorted(st.get("stores", ())), "texts": aliases,
                    "unsure": any(not t["confirmed"] for t in aliases),
                    "unnamed": any(t["source"] == "raw" for t in aliases),
                })
            out.sort(key=lambda p: p["name"].lower())
            return out

    def merge_products(self, ids, name):
        """Fold several products into one called ``name`` (one of them, or a new name)."""
        ids = [i for i in dict.fromkeys(ids or []) if i]
        name = " ".join(str(name or "").split())
        if len(ids) < 2:
            raise ValueError("Kies minstens twee producten om samen te voegen.")
        if not name:
            raise ValueError("Het samengevoegde product heeft een naam nodig.")
        with self._lock:
            products = self.state["products"]
            missing = [i for i in ids if i not in products]
            if missing:
                raise NotFound(missing[0])
            target = next((i for i in ids if products[i]["name"].lower() == name.lower()), None)
            if target is None:
                target = next((p for p, v in products.items() if v["name"].lower() == name.lower()), None) or ids[0]
            products[target]["name"] = name
            for alias in self.state["aliases"].values():
                if alias.get("product") in ids:
                    alias["product"] = target
                    alias["confirmed"] = True
                    alias["source"] = "user"
            for question in self.state["questions"]:
                if question.get("product") in ids:
                    question["product"] = target
            for pid in ids:
                if pid != target:
                    products.pop(pid, None)
                    self._promos_merged(pid, target)
            self.store.log("%d producten samengevoegd tot %s" % (len(ids), name))
            self.store.rebuild_purchases()
            self.store.save()
            return {"product_id": target, "name": name}

    def confirm_product(self, pid):
        """Claude's guesses for this product are right: confirm all its receipt texts."""
        with self._lock:
            product = self.state["products"].get(pid)
            if not product:
                raise NotFound(pid)
            for alias in self.state["aliases"].values():
                if alias.get("product") == pid:
                    alias["confirmed"] = True
            self.state["questions"] = [q for q in self.state["questions"] if q.get("product") != pid]
            self.store.log("%s klopt" % product["name"])
            self.store.save()
            return {"product_id": pid}

    def product_not_grocery(self, pid):
        """Every receipt text of this product becomes "geen boodschap"."""
        with self._lock:
            product = self.state["products"].get(pid)
            if not product:
                raise NotFound(pid)
            for alias in self.state["aliases"].values():
                if alias.get("product") == pid:
                    alias.update(product=None, confirmed=True, source="user")
            self.state["questions"] = [q for q in self.state["questions"] if q.get("product") != pid]
            self.store.log("%s is geen boodschap meer" % product["name"])
            self._forget_unused_products()
            self.store.rebuild_purchases()
            self.store.save()
            return {"product_id": pid}

    def products(self):
        with self._lock:
            return sorted(
                ({"id": pid, "name": p["name"]} for pid, p in self.state["products"].items()),
                key=lambda p: p["name"].lower(),
            )

    def set_cart(self, uid, in_cart):
        """First box: in the shopping cart. Kept by the add-on, Home Assistant has no such state."""
        with self._lock:
            if in_cart:
                self.state["cart"][uid] = now()
            else:
                self.state["cart"].pop(uid, None)
            self.store.save()

    def set_done(self, uid, done):
        """Second box: bought. By hand only for what is in the cart; a ticket needs no cart."""
        with self._lock:
            if done and uid not in self.state["cart"]:
                raise ValueError("Leg het eerst in je winkelwagen, dan kan je het afvinken.")
            self.ha.set_status(uid, done)
            self.state["cart"].pop(uid, None)
            if not done:
                self.state["checked"].pop(uid, None)
            self.store.save()

    def checkout_cart(self):
        """Tick off everything in the cart at once (paid without a ticket coming in)."""
        with self._lock:
            uids = list(self.state["cart"])
            done = 0
            for uid in uids:
                try:
                    self.ha.set_status(uid, True)
                    done += 1
                except HomeAssistantError as err:
                    self.status["error"] = str(err)
                    break
                self.state["cart"].pop(uid, None)
            self.store.save()
            return {"done": done}

    def add(self, summary):
        summary = " ".join(str(summary or "").split())
        if not summary:
            raise ValueError("Leeg item")
        with self._lock:
            self.ha.add(summary)

    def rename_item(self, uid, summary):
        summary = " ".join(str(summary or "").split())
        if not summary:
            raise ValueError("Een item heeft een naam nodig.")
        with self._lock:
            self.ha.rename(uid, summary)
            info = self.state["checked"].get(uid)
            if info:
                info["summary"] = summary
                self.store.save()

    def remove_item(self, uid):
        with self._lock:
            self.ha.remove(uid)
            if self.state["checked"].pop(uid, None) is not None:
                self.store.save()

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
            purchases = self.store.purchases(receipts)
            regulars = frequency.regulars(purchases, today=self.clock().date())
            last_year = (self.clock().date() - timedelta(days=365)).isoformat()
            bought = Counter(r["product_id"] for r in purchases if str(r["date"]) >= last_year)
            open_items = [i for i in items or [] if i["status"] == "needs_action"]
            if items is not None:
                open_uids = {i["uid"] for i in open_items}
                stale = [u for u in self.state["cart"] if u not in open_uids]
                for u in stale:
                    self.state["cart"].pop(u, None)
                if stale:
                    self.store.save()
            for item in open_items:
                item["in_cart"] = item["uid"] in self.state["cart"]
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
                    "in_cart": sum(1 for i in open_items if i.get("in_cart")),
                    "due": sum(1 for r in regulars if r["ratio"] >= 1 and not r["on_list"]),
                    "last_receipt": _receipt_summary(last) if last else None,
                    "promos": len(self._matched_promos()) if self.promos_on else 0,
                },
                "question": dict(questions[0], product_name=self.store.product_name(questions[0]["product"]))
                if questions else None,
                "questions": len(questions),
                "open": open_items,
                "done": done,
                "regulars": regulars[:60],
                "product_names": [  # most bought first: the order of the suggestions
                    p["name"] for pid, p in sorted(self.state["products"].items(),
                                                   key=lambda e: (-bought[e[0]], e[1]["name"].lower()))],
                "receipts": [_receipt_summary(r) for r in reversed(receipts[-25:])],
                "status": dict(
                    self.status,
                    lidl_configured=bool(self.lidl and self.lidl.configured),
                    ah_configured=bool(self.ah and self.ah.configured),
                    ah_site=self.ah.site if self.ah else None,
                    ai=bool(self.claude and self.claude.configured),
                    entity=self.ha.entity_id if self.ha else None,
                    list_ok=items is not None,
                    products=len(self.state["products"]),
                    claude_usage=dict(getattr(self.claude, "usage", None) or {}) if self.claude and self.claude.configured else None,
                    unnamed=sum(1 for a in self.state["aliases"].values() if a.get("source") == "raw"),
                    log=self.state["log"][:10],
                ),
            }

    # -- promotions --------------------------------------------------------

    def _save_promos(self):
        write_json(self.promos_path, self.promos)

    def _keep_raw(self, name, data):
        """The last answer of a promo source, as it came: to see why a field is missing."""
        try:
            write_json(os.path.join(self.store.folder, "promos", "raw", name + ".json"), data)
        except (OSError, TypeError, ValueError) as err:
            LOG.debug("Ruwe promo's niet bewaard: %s", err)

    def promos_due(self):
        """Once a day, by day: a notification at night helps nobody."""
        at = self.clock()
        return (self.promos_on and PROMO_HOURS[0] <= at.hour < PROMO_HOURS[1]
                and self.promos.get("checked", "")[:10] != at.date().isoformat())

    def find_promos(self):
        """Fetch promotions, match them with recent purchases, notify about new ones.

        Holds ``_sync_lock``: the store clients rotate their tokens, so a sync
        and a promo search must never use them at the same time.
        """
        if not self.promos_on:
            raise ValueError("Promo's zoeken staat uit in de opties.")
        if not self._sync_lock.acquire(blocking=False):
            return {"busy": True}
        try:
            self.status["syncing"] = True
            today = self.clock().date()
            sources, offers = {}, []
            for name, wanted, fetch in (
                ("ah", bool(self.ah and self.ah.configured), self._ah_promos),
                ("coupons", bool(self.lidl and self.lidl.configured), self._lidl_coupons),
                ("folder", bool(self.folder and self.claude and self.claude.configured), self._lidl_folder),
            ):
                if not wanted:
                    continue
                try:
                    found = promo_sources.current(fetch(today), today)
                    sources[name] = {"ok": True, "count": len(found), "error": None}
                    offers += found
                except (AHError, LidlError, PromoError, ClaudeError) as err:
                    LOG.warning("Promo's (%s): %s", name, err)
                    sources[name] = {"ok": False, "count": 0, "error": str(err)}
                except Exception as err:  # noqa: BLE001 — an unofficial source may answer anything
                    LOG.exception("Promo's (%s) onleesbaar", name)
                    sources[name] = {"ok": False, "count": 0, "error": "Onverwacht antwoord: %s" % err}
            with self._lock:
                # A source that failed today keeps what it gave before, until that runs out.
                failed = {n for n, s in sources.items() if not s["ok"]}
                kept = [o for o in self.promos["offers"] if _promo_source(o) in failed]
                offers = promo_sources.current(offers + kept, today)
                for name in failed:
                    sources[name]["count"] = sum(1 for o in offers if _promo_source(o) == name)
                self.promos["offers"] = offers
                self.promos["sources"] = sources
                ids = {o["id"] for o in offers}
                for table in ("matches", "asked"):
                    self.promos[table] = {k: v for k, v in self.promos[table].items() if k in ids}
                products = promo_sources.recent_products(self.store.purchases(), today, self.promo_days)
            self._match_promos(offers, products)
            with self._lock:
                if any(s["ok"] for s in sources.values()) or not sources:
                    self.promos["checked"] = self.clock().isoformat(timespec="seconds")
                self._save_promos()
            fresh = self._announce_promos(today)
            return {"offers": len(offers), "matches": len(self._matched_promos()), "new": fresh}
        finally:
            self.status["syncing"] = False
            self._task(None)
            self._sync_lock.release()

    def _ah_promos(self, today):
        self._task("Bonus ophalen bij Albert Heijn")
        sections = self.ah.bonus()
        self._keep_raw("ah_bonus", [s[0] for s in sections])
        return [o for s, personal, start, end in sections
                for o in promo_sources.ah_offers(s, personal, start, end)]

    def _lidl_coupons(self, today):
        self._task("Coupons ophalen bij Lidl Plus")
        raw = self.lidl.coupons()
        self._keep_raw("lidl_coupons", raw)
        return promo_sources.lidl_coupon_offers(raw)

    def _lidl_folder(self, today):
        """Each folder is read by Claude once; what was read is kept, also after an error halfway."""
        self._task("Lidl-folder zoeken")
        flyers = self.folder.current_flyers(today)
        self._keep_raw("lidl_folder", self.folder.last_raw)
        read = self.promos["folders"]
        out = []
        for flyer in flyers:
            entry = read.setdefault(flyer["slug"], {"pages": 0, "offers": []})
            total = len(flyer["pages"])
            while entry["pages"] < total:
                self._task("Lidl-folder lezen", entry["pages"], total, "%d pagina's per keer" % FOLDER_BATCH)
                batch = flyer["pages"][entry["pages"]:entry["pages"] + FOLDER_BATCH]
                images = [i for i in (self.folder.image(u) for u in batch) if i]
                for item in self.claude.read_folder_pages(images) if images else []:
                    entry["offers"].append(promo_sources.make_offer(
                        "Lidl", "folder", item["title"], item["deal"], item["price"],
                        " · ".join(p for p in (item["size"], item["note"]) if p), flyer["start"], flyer["end"]))
                entry["pages"] += len(batch)
                with self._lock:
                    self._save_promos()
            out += entry["offers"]
        self.promos["folders"] = {f["slug"]: read[f["slug"]] for f in flyers}
        return out

    def _match_promos(self, offers, products):
        """Ask only what was not asked before: new offers, and new products for known offers.

        ``asked_products`` is a growing list of product ids; ``asked[offer]`` is
        how much of that list the offer has been held against. A product that is
        no longer bought leaves a gap, and joins at the end when it returns.
        """
        with self._lock:
            by_id = {p["id"]: p for p in products}
            order = [pid if pid in by_id else None for pid in self.promos["asked_products"]]
            order += [p["id"] for p in products if p["id"] not in order]
            self.promos["asked_products"] = order
            size = len(order)
            groups = {}
            for offer in offers:
                groups.setdefault(self.promos["asked"].get(offer["id"], 0), []).append(offer)
        jobs = []
        for start, group in sorted(groups.items()):
            wanted = [by_id[pid] for pid in order[start:] if pid in by_id]
            if not wanted:
                continue
            jobs += [(group[i:i + PROMO_BATCH], wanted) for i in range(0, len(group), PROMO_BATCH)]
        for n, (batch, wanted) in enumerate(jobs):
            self._task("Promo's vergelijken met je aankopen", n, len(jobs))
            if self.claude and self.claude.configured:
                try:
                    pairs = self.claude.match_promos(batch, wanted)
                except ClaudeError as err:
                    LOG.warning("Promo's koppelen: %s", err)
                    with self._lock:
                        self.store.log("Claude kon promo's niet koppelen: %s" % err)
                    continue  # not marked as asked: the next round tries again
            else:
                pairs = [(o["id"], p["id"]) for o in batch for p in wanted if list_entry_covers(p["name"], o["title"])]
            with self._lock:
                keys = {o["id"]: o["key"] for o in batch}
                for offer_id, pid in pairs:
                    if pid in self.promos["rejected"].get(keys[offer_id], []):
                        continue
                    found = self.promos["matches"].setdefault(offer_id, [])
                    if pid not in found:
                        found.append(pid)
                for offer in batch:
                    self.promos["asked"][offer["id"]] = size

    def _matched_promos(self, everything=False):
        """Offers for products we still know and have not muted, in the stores' order.

        ``everything``: also the offers that match nothing, with no products."""
        today = self.clock().date()
        with self._lock:
            out = []
            for offer in promo_sources.current(self.promos["offers"], today):
                pids = [p for p in self.promos["matches"].get(offer["id"], [])
                        if p in self.state["products"] and p not in self.promos["muted"]]
                if pids or everything:
                    out.append(dict(offer, products=[{"id": p, "name": self.store.product_name(p)} for p in pids]))
            return out

    def _announce_promos(self, today):
        """One notification for everything new. Returns how many offers were new."""
        matched = self._matched_promos()
        with self._lock:
            told = self.promos["notified"]
            limit = (today - timedelta(days=RENOTIFY_DAYS)).isoformat()
            fresh = [o for o in matched if told.get(o["key"], "") < limit]
            for offer in matched:  # still running: keep it remembered for as long as it runs
                if offer["key"] in told and offer not in fresh:
                    told[offer["key"]] = today.isoformat()
        sent = True
        if fresh and self.ha:
            lines = {}
            for offer in fresh:
                names = lines.setdefault(offer["store"], [])
                for product in offer["products"]:
                    about = [offer["deal"]] if offer["deal"] else []
                    if offer["start"] > today.isoformat():
                        about.append("vanaf %s/%s" % (int(offer["start"][8:10]), int(offer["start"][5:7])))
                    text = "%s%s" % (product["name"], " (%s)" % ", ".join(about) if about else "")
                    if text not in names:
                        names.append(text)
            message = "\n".join("%s: %s%s" % (store, ", ".join(names[:6]), " en %d meer" % (len(names) - 6)
                                               if len(names) > 6 else "") for store, names in lines.items())
            title = "1 promo voor jou" if len(fresh) == 1 else "%d promo's voor jou" % len(fresh)
            try:
                self.ha.fire_event("boodschappen_promos", {"count": len(fresh), "offers": fresh[:40]})
            except HomeAssistantError as err:
                LOG.warning("Event niet verstuurd: %s", err)
            if self.notify_service:
                extra = {"tag": "boodschappen-promos", "group": "boodschappen"}
                if self.panel_path:
                    extra["clickAction"] = self.panel_path
                try:
                    self.ha.notify(self.notify_service, title, message, extra)
                except HomeAssistantError as err:
                    sent = False
                    LOG.warning("Melding niet verstuurd: %s", err)
        with self._lock:
            if sent:
                for offer in fresh:
                    told[offer["key"]] = today.isoformat()
            if fresh:
                self.store.log("%d nieuwe promo's voor jou gevonden" % len(fresh))
                self.store.save()
            old = (today - timedelta(days=60)).isoformat()
            self.promos["notified"] = {k: v for k, v in told.items() if v >= old}
            self._save_promos()
        return len(fresh)

    def promos_view(self):
        items = self._items_or_none() or []
        open_items = [i["summary"] for i in items if i["status"] == "needs_action"]
        offers = self._matched_promos(everything=True)
        titles = {i.strip().lower() for i in open_items}
        for offer in offers:
            offer["on_list"] = offer["title"].lower() in titles
            for product in offer["products"]:
                product["on_list"] = any(list_entry_covers(i, product["name"]) for i in open_items)
        with self._lock:
            return {
                "on": self.promos_on, "checked": self.promos.get("checked") or None,
                "sources": self.promos["sources"], "days": self.promo_days, "offers": offers, "folder_on": bool(self.folder),
                "ready": bool((self.ah and self.ah.configured) or (self.lidl and self.lidl.configured) or self.folder),
                "muted": [{"id": p, "name": self.store.product_name(p)} for p in self.promos["muted"]
                          if self.store.product_name(p)],
            }

    def mute_promos(self, pid, muted):
        with self._lock:
            if pid not in self.state["products"]:
                raise NotFound(pid)
            if muted and pid not in self.promos["muted"]:
                self.promos["muted"].append(pid)
            if not muted and pid in self.promos["muted"]:
                self.promos["muted"].remove(pid)
            self._save_promos()

    def unmatch_promo(self, offer_id, pid):
        """This promotion is not for that product; also not when the same deal returns."""
        with self._lock:
            offer = next((o for o in self.promos["offers"] if o["id"] == offer_id), None)
            if offer is None or pid not in self.promos["matches"].get(offer_id, []):
                raise NotFound(offer_id)
            self.promos["matches"][offer_id].remove(pid)
            rejected = self.promos["rejected"].setdefault(offer["key"], [])
            if pid not in rejected:
                rejected.append(pid)
            self._save_promos()

    def _promos_merged(self, old, new):
        """Product ``old`` became ``new``. Hold ``_lock``."""
        if old == new:
            return
        for table in (self.promos["matches"], self.promos["rejected"]):
            for pids in table.values():
                if old in pids:
                    pids.remove(old)
                    if new not in pids:
                        pids.append(new)
        if old in self.promos["muted"]:
            self.promos["muted"].remove(old)
        self._save_promos()

    def insights(self):
        with self._lock:
            receipts = self.store.receipts()
            return insights.compute(receipts, self.store.purchases(receipts),
                                    self.state["evaluated"], today=self.clock().date())

    def receipt_detail(self, receipt_id):
        with self._lock:
            receipt = self.store.receipt(receipt_id)
            if receipt is None:
                raise NotFound(receipt_id)
            lines = []
            for line in receipt.get("lines") or []:
                alias = self.state["aliases"].get(key(line["raw"])) or {}
                lines.append(dict(line, product=self.store.product_name(alias.get("product")),
                                  product_id=alias.get("product"),
                                  confirmed=bool(alias.get("confirmed")), source=alias.get("source")))
            return dict(_receipt_summary(receipt), lines=lines, discounts=receipt.get("discounts") or [])


def _empty_promos():
    return {"checked": "", "offers": [], "sources": {}, "matches": {}, "asked": {}, "asked_products": [],
            "notified": {}, "muted": [], "rejected": {}, "folders": {}}


def _promo_source(offer):
    return {"bonus": "ah", "personal": "ah", "coupon": "coupons"}.get(offer["source"], "folder")


def _near(a, b):
    """Same word, a prefix of it, or a near spelling ("banaan" ~ "bananen")."""
    if _same_word(a, b):
        return True
    return min(len(a), len(b)) >= 5 and SequenceMatcher(None, a, b).ratio() >= 0.75


def _family(store):
    text = (store or "").lower()
    if "lidl" in text:
        return "lidl"
    if "albert" in text or text.strip() == "ah" or text.startswith("ah "):
        return "ah"
    return text.strip()


def same_purchase(a, b, minutes=90, cents=5):
    """Two receipts for one purchase: same store chain, same day, close in time, same total.

    The window is wide on purpose: a till prints its own minute, the card slip
    the next one, and a picture read by Claude may carry either.
    """
    if _family(a.get("store")) != _family(b.get("store")):
        return False
    try:
        ta = datetime.fromisoformat(str(a.get("date"))[:19])
        tb = datetime.fromisoformat(str(b.get("date"))[:19])
    except ValueError:
        return False
    if ta.date() != tb.date() or abs((ta - tb).total_seconds()) > minutes * 60:
        return False
    return abs(float(a.get("total") or 0) - float(b.get("total") or 0)) * 100 <= cents


def _flat(text):
    """Lower case, no accents, letters and digits only: 'Proteïne-pasta' -> 'proteinepasta'."""
    text = unicodedata.normalize("NFKD", str(text or "")).encode("ascii", "ignore").decode().lower()
    return re.sub(r"[^a-z0-9]+", "", text)


def receipt_saved(receipt):
    """What discounts saved on one receipt: per-line ones plus receipt-wide ones (AH bonus)."""
    saved = sum(float(l.get("discount") or 0) for l in receipt.get("lines") or [])
    saved += sum(float(d.get("amount") or 0) for d in receipt.get("discounts") or [])
    return round(saved, 2)


def _receipt_summary(receipt):
    return {
        "id": receipt["id"],
        "date": receipt.get("date"),
        "store": receipt.get("store"),
        "store_name": receipt.get("store_name"),
        "total": receipt.get("total"),
        "count": len(receipt.get("lines") or []),
        "saved": receipt_saved(receipt),
    }
