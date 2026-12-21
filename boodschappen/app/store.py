"""Everything Boodschappen keeps, on disk, in plain files.

Under the add-on's own folder (``/config`` inside the container,
``/addon_configs/<slug>_boodschappen/`` on the host):

- ``boodschappen.json``  products, what each receipt line means (aliases),
  open questions, which list items a ticket checked off, a short log.
- ``receipts/<date>_<id>.json``  one normalised receipt per file.
- ``receipts/raw/<id>.json``  the ticket exactly as Lidl sent it.
- ``purchases.jsonl``  one line per bought article, rebuilt from the
  receipts and the aliases whenever either changes. This is the file to hand
  an AI as context: small, flat, one fact per line.

The Lidl refresh token is NOT here: it lives in ``/data``, which only the
add-on can see.
"""

from __future__ import annotations

import glob
import json
import os
import re
import tempfile
from datetime import datetime

SCHEMA_VERSION = 1
LOG_KEEP = 60


def slugify(value, fallback="product"):
    slug = re.sub(r"[^a-z0-9]+", "-", (value or "").strip().lower()).strip("-")
    return slug or fallback


def now():
    return datetime.now().isoformat(timespec="seconds")


def write_json(path, data, indent=2):
    folder = os.path.dirname(path) or "."
    os.makedirs(folder, exist_ok=True)
    handle = tempfile.NamedTemporaryFile(
        "w", encoding="utf-8", dir=folder, prefix=".tmp-", suffix=".json", delete=False
    )
    try:
        with handle:
            json.dump(data, handle, indent=indent, ensure_ascii=False)
            handle.write("\n")
        os.replace(handle.name, path)
    except Exception:
        try:
            os.unlink(handle.name)
        except OSError:
            pass
        raise


def read_json(path, default=None):
    try:
        with open(path, "r", encoding="utf-8") as handle:
            return json.load(handle)
    except (OSError, ValueError):
        return default


def empty_state():
    return {
        "version": SCHEMA_VERSION,
        "products": {},
        "aliases": {},
        "rejected": {},
        "questions": [],
        "checked": {},
        "evaluated": {},
        "cart": {},
        "processed": [],
        "log": [],
    }


def normalize_state(raw):
    state = empty_state()
    if isinstance(raw, dict):
        for name in ("products", "aliases", "rejected", "checked", "evaluated", "cart"):
            if isinstance(raw.get(name), dict):
                state[name] = raw[name]
        for name in ("questions", "processed", "log"):
            if isinstance(raw.get(name), list):
                state[name] = raw[name]
    return state


class Store:
    def __init__(self, folder):
        self.folder = folder
        self.state_path = os.path.join(folder, "boodschappen.json")
        self.receipts_dir = os.path.join(folder, "receipts")
        self.raw_dir = os.path.join(self.receipts_dir, "raw")
        self.purchases_path = os.path.join(folder, "purchases.jsonl")
        os.makedirs(self.raw_dir, exist_ok=True)
        self.state = normalize_state(read_json(self.state_path))

    # -- state -------------------------------------------------------------

    def save(self):
        write_json(self.state_path, self.state)

    def log(self, text):
        self.state["log"].insert(0, {"at": now(), "text": text})
        del self.state["log"][LOG_KEEP:]

    def product(self, name):
        """The id of the product called ``name``, creating it if needed."""
        name = " ".join(str(name).split())
        wanted = name.lower()
        for pid, product in self.state["products"].items():
            if product["name"].lower() == wanted:
                return pid
        pid = slugify(name)
        n = 2
        while pid in self.state["products"]:
            pid = "%s-%d" % (slugify(name), n)
            n += 1
        self.state["products"][pid] = {"name": name}
        return pid

    def product_name(self, pid):
        product = self.state["products"].get(pid or "")
        return product["name"] if product else None

    # -- receipts ----------------------------------------------------------

    def receipt_path(self, receipt):
        day = (receipt.get("date") or "0000-00-00")[:10]
        return os.path.join(self.receipts_dir, "%s_%s.json" % (day, slugify(receipt["id"], "x")))

    def has_receipt(self, receipt_id):
        return bool(glob.glob(os.path.join(self.receipts_dir, "*_%s.json" % slugify(receipt_id, "x"))))

    def save_receipt(self, receipt, raw=None):
        write_json(self.receipt_path(receipt), receipt)
        if raw is not None:
            write_json(os.path.join(self.raw_dir, "%s.json" % slugify(receipt["id"], "x")), raw)

    def save_image(self, receipt_id, data, media_type):
        ext = {"image/png": "png", "image/webp": "webp", "image/gif": "gif",
               "application/pdf": "pdf"}.get((media_type or "").split(";")[0], "jpg")
        folder = os.path.join(self.receipts_dir, "images")
        os.makedirs(folder, exist_ok=True)
        path = os.path.join(folder, "%s.%s" % (slugify(receipt_id, "x"), ext))
        with open(path, "wb") as handle:
            handle.write(data)
        return path

    def archive_receipt(self, receipt):
        """Move a receipt out of the history (into receipts/replaced/), keeping the file."""
        path = self.receipt_path(receipt)
        if not os.path.exists(path):
            found = glob.glob(os.path.join(self.receipts_dir, "*_%s.json" % slugify(receipt["id"], "x")))
            path = found[0] if found else None
        if not path:
            return False
        folder = os.path.join(self.receipts_dir, "replaced")
        os.makedirs(folder, exist_ok=True)
        os.replace(path, os.path.join(folder, os.path.basename(path)))
        return True

    def receipts(self):
        """All receipts, oldest first."""
        out = []
        for path in sorted(glob.glob(os.path.join(self.receipts_dir, "*.json"))):
            data = read_json(path)
            if isinstance(data, dict) and data.get("id"):
                out.append(data)
        out.sort(key=lambda r: r.get("date") or "")
        return out

    def receipt(self, receipt_id):
        for receipt in self.receipts():
            if receipt["id"] == receipt_id:
                return receipt
        return None

    # -- purchases ---------------------------------------------------------

    def purchases(self, receipts=None):
        from .matching import key

        aliases = self.state["aliases"]
        out = []
        for receipt in receipts if receipts is not None else self.receipts():
            for line in receipt.get("lines") or []:
                alias = aliases.get(key(line["raw"])) or {}
                pid = alias.get("product")
                out.append(
                    {
                        "date": receipt.get("date"),
                        "store": receipt.get("store"),
                        "receipt": receipt.get("id"),
                        "raw": line["raw"],
                        "product": self.product_name(pid),
                        "product_id": pid,
                        "quantity": line.get("quantity"),
                        "unit": line.get("unit"),
                        "unit_price": line.get("unit_price"),
                        "amount": line.get("amount"),
                        "discount": line.get("discount"),
                    }
                )
        return out

    def rebuild_purchases(self):
        rows = self.purchases()
        folder = os.path.dirname(self.purchases_path)
        handle = tempfile.NamedTemporaryFile(
            "w", encoding="utf-8", dir=folder, prefix=".tmp-", suffix=".jsonl", delete=False
        )
        with handle:
            for row in rows:
                handle.write(json.dumps(row, ensure_ascii=False) + "\n")
        os.replace(handle.name, self.purchases_path)
        return rows
