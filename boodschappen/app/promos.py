"""Promotions from the stores, in one plain shape, and which ones are worth telling.

An offer is a dict: ``id``, ``key`` (the same deal in another week), ``store``,
``source`` (bonus, personal, coupon, folder), ``title``, ``deal``, ``price``
(float or None), ``detail``, ``start``, ``end`` (YYYY-MM-DD or ""), and
``activate`` (True: it still has to be activated in the store's own app).

Prices are shown, never compared: one product of the household can cover
articles of very different prices ("proteïnereep" is one of 1,59 and of 2,99).

Everything here is unofficial and parsed leniently: a field that is missing or
renamed costs a detail, not the whole run.
"""

from __future__ import annotations

import hashlib
import logging
import re
from datetime import date, timedelta
from html import unescape
from urllib.parse import urljoin, urlparse

import requests

from .receipts import _date, amount

LOG = logging.getLogger("boodschappen.promos")
TIMEOUT = 25
FLYER_URL = "https://endpoints.leaflets.schwarz/v4/flyer"
USER_AGENT = "Mozilla/5.0 (compatible; Boodschappen Home Assistant add-on)"
MAX_FLYER_DAYS = 21   # longer ones are brochures, not weekly folders
MAX_FLYERS = 2
MAX_PAGES = 90
MAX_IMAGE = 3_700_000  # the API takes 5 MB per image, after base64


class PromoError(RuntimeError):
    pass


def _text(*parts):
    return " ".join(" ".join(re.sub(r"<[^>]+>", " ", unescape(str(p))).split()) for p in parts if p).strip()


def make_offer(store, source, title, deal="", price=None, detail="", start="", end="", activate=False):
    title, deal, detail = _text(title), _text(deal), _text(detail)
    start, end = str(start or "")[:10], str(end or "")[:10]
    key = "%s|%s|%s" % (store.lower(), title.lower(), deal.lower())
    digest = hashlib.sha1(("%s|%s|%s" % (key, source, end)).encode("utf-8")).hexdigest()[:14]
    return {
        "id": digest, "key": key, "store": store, "source": source, "title": title, "deal": deal,
        "price": round(float(price), 2) if price else None, "detail": detail[:200],
        "start": start, "end": end, "activate": bool(activate),
    }


def current(offers, today=None):
    """Offers not over yet, without repeats."""
    today = (today or date.today()).isoformat()
    seen, out = set(), []
    for offer in offers:
        if not offer["title"] or (offer["end"] and offer["end"] < today) or offer["id"] in seen:
            continue
        seen.add(offer["id"])
        out.append(offer)
    return out


# -- Albert Heijn ----------------------------------------------------------

def ah_offers(section, personal=False, start="", end=""):
    """One bonus section (``bonusGroupOrProducts``) -> offers."""
    source = "personal" if personal else "bonus"
    out = []
    for entry in (section or {}).get("bonusGroupOrProducts") or []:
        group, product = entry.get("bonusGroup") or {}, entry.get("product") or {}
        if group:
            names = [p.get("title") for p in group.get("products") or [] if p.get("title")]
            out.append(make_offer(
                "Albert Heijn", source, group.get("segmentDescription"), group.get("discountDescription"),
                detail="; ".join(names[:6]),
                start=group.get("bonusStartDate") or start, end=group.get("bonusEndDate") or end,
                activate=personal and str(group.get("activationStatus") or "").upper() not in ("", "ACTIVATED"),
            ))
        elif product:
            out.append(make_offer(
                "Albert Heijn", source, product.get("title"), product.get("bonusMechanism"),
                price=amount(product.get("currentPrice")) or None, detail=product.get("salesUnitSize"),
                start=product.get("bonusStartDate") or start, end=product.get("bonusEndDate") or end,
                activate=personal and str(product.get("activationStatus") or "").upper() not in ("", "ACTIVATED"),
            ))
    return out


# -- Lidl Plus coupons -----------------------------------------------------

def lidl_coupon_offers(raw):
    """Lidl Plus coupons, in any of the shapes its API versions are known to use."""
    out = []
    for section in (raw or {}).get("sections") or []:
        for coupon in (section.get("promotions") or []) + (section.get("coupons") or []):
            validity = coupon.get("validity") or {}
            discount = coupon.get("discount")
            if isinstance(discount, dict):
                deal = _text(discount.get("title"), discount.get("description"))
            else:
                deal = _text(discount)
            deal = deal or _text(coupon.get("offerTitle"), coupon.get("offerDescriptionShort")) \
                or _text(coupon.get("offer"))
            out.append(make_offer(
                "Lidl", "coupon", coupon.get("title"), deal, detail=coupon.get("description"),
                start=_date(validity.get("start") or coupon.get("startValidityDate")),
                end=_date(validity.get("end") or coupon.get("endValidityDate")),
                activate=not coupon.get("isActivated"),
            ))
    return out


# -- the Lidl folder -------------------------------------------------------

_FLYER_LINK = re.compile(r"/l/(?:[a-z]{2}(?:-[a-z]{2})?/)?[^/\"'?#\s\\]+/([^/\"'?#\s\\]+)", re.I)
_OVERVIEW_LINK = re.compile(r"""["']([^"'\s]*/c/[^"'\s]*(?:folder|leaflet|flyer|brochure|prospect)[^"'\s]*)["']""", re.I)
_IMAGE_KEYS = ("image", "imageUrl", "zoom", "large", "url", "src", "thumbnail")


class LidlFolder:
    """The weekly folder of lidl.<country>: page pictures plus their dates.

    The site's own viewer reads ``endpoints.leaflets.schwarz``, which gives the
    dates and a picture per page, not the products. The names of this week's
    folders come from links on the site, or from ``start_url`` when set.
    """

    def __init__(self, country="BE", start_url="", session=None):
        self.home = "https://www.lidl.%s/" % (country or "BE").lower()
        self.start_url = (start_url or "").strip()
        self.http = session or requests.Session()
        self.last_raw = None

    def _get(self, url, **kwargs):
        if urlparse(url).scheme != "https":
            raise PromoError("Ongeldig folderadres: %s" % url[:80])
        try:
            resp = self.http.get(url, headers={"User-Agent": USER_AGENT}, timeout=TIMEOUT, **kwargs)
        except requests.RequestException as err:
            raise PromoError("De Lidl-folder is niet bereikbaar: %s" % err) from err
        if resp.status_code >= 300:
            raise PromoError("De Lidl-folder antwoordde %s op %s" % (resp.status_code, url[:100]))
        return resp

    def slugs(self):
        """Names of the folders the site links to, in the order it shows them."""
        found = _FLYER_LINK.findall(self.start_url)
        if found:
            return found[:1]
        first = self._get(self.start_url or self.home).text
        pages = [first]
        host = urlparse(self.home).netloc
        links = []
        for link in _OVERVIEW_LINK.findall(first):
            url = urljoin(self.home, unescape(link))
            if urlparse(url).netloc == host and url not in links:
                links.append(url)
        for url in links[:3]:
            try:
                pages.append(self._get(url).text)
            except PromoError as err:
                LOG.info("%s", err)
        out = []
        for page in pages:
            for slug in _FLYER_LINK.findall(page.replace("\\/", "/")):
                if slug not in out:
                    out.append(slug)
        if not out:
            raise PromoError("Ik vond geen folder op %s. Vul lidl_folder_url in met de pagina waar de folders staan."
                             % (self.start_url or self.home))
        return out[:12]

    def flyer(self, slug):
        """{slug, name, start, end, pages: [image url]} for one folder."""
        body = self._get(FLYER_URL, params={"flyer_identifier": slug, "region_id": "0"}).json()
        self.last_raw = body
        data = body.get("flyer") if isinstance(body.get("flyer"), dict) else body
        pages = []
        for page in data.get("pages") or []:
            url = _image_url(page)
            if url:
                pages.append(url)
        if not pages:
            LOG.warning("Folder %s zonder paginabeelden; velden: %s", slug, sorted(data)[:30])
        return {
            "slug": slug, "name": _text(data.get("name") or data.get("title")),
            "start": str(data.get("offerStartDate") or data.get("startDate") or "")[:10],
            "end": str(data.get("offerEndDate") or data.get("endDate") or "")[:10],
            "pages": pages[:MAX_PAGES],
        }

    def current_flyers(self, today=None):
        today = today or date.today()
        out, error = [], None
        for slug in self.slugs():
            try:
                flyer = self.flyer(slug)
            except (PromoError, ValueError) as err:
                error = err
                continue
            if flyer["pages"] and _is_weekly(flyer, today):
                out.append(flyer)
            if len(out) >= MAX_FLYERS:
                break
        if not out:
            raise PromoError(str(error) if error else "Er is nu geen weekfolder van Lidl met leesbare pagina's.")
        return out

    def image(self, url):
        """(bytes, media type) of one page, or None when this page cannot be read."""
        resp = self._get(url)
        data = resp.content
        if len(data) > MAX_IMAGE:
            LOG.warning("Folderpagina overgeslagen, te groot: %d bytes", len(data))
            return None
        for magic, kind in ((b"\xff\xd8\xff", "image/jpeg"), (b"\x89PNG", "image/png"), (b"GIF8", "image/gif")):
            if data.startswith(magic):
                return data, kind
        if data[:4] == b"RIFF" and data[8:12] == b"WEBP":
            return data, "image/webp"
        LOG.warning("Folderpagina overgeslagen, geen afbeelding: %s", url[:120])
        return None


def _image_url(page):
    if isinstance(page, str):
        return page if page.startswith("https://") else None
    if not isinstance(page, dict):
        return None
    for name in _IMAGE_KEYS:
        value = page.get(name)
        if isinstance(value, dict):
            value = _image_url(value)
        if isinstance(value, str) and value.startswith("https://"):
            return value
    return None


def _is_weekly(flyer, today):
    try:
        end = date.fromisoformat(flyer["end"])
        start = date.fromisoformat(flyer["start"])
    except ValueError:
        return False
    return end >= today and (end - start) <= timedelta(days=MAX_FLYER_DAYS)


# -- which products do we care about ---------------------------------------

def recent_products(purchases, today=None, days=60, min_days=2, limit=150):
    """[{id, name, texts, times}] bought on ``min_days`` different days in the last ``days``."""
    today = today or date.today()
    since = (today - timedelta(days=days)).isoformat()
    found = {}
    for row in purchases:
        pid, day = row.get("product_id"), str(row.get("date") or "")[:10]
        if not pid or day < since:
            continue
        entry = found.setdefault(pid, {"id": pid, "name": row.get("product") or pid, "days": set(), "texts": []})
        entry["days"].add(day)
        if row["raw"] not in entry["texts"] and len(entry["texts"]) < 4:
            entry["texts"].append(row["raw"])
    out = [{"id": e["id"], "name": e["name"], "texts": e["texts"], "times": len(e["days"])}
           for e in found.values() if len(e["days"]) >= min_days]
    out.sort(key=lambda e: (-e["times"], e["name"].lower()))
    return out[:limit]
