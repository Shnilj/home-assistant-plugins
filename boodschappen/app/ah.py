"""A small Albert Heijn client: kassabonnen (in-store receipts) out.

Unofficial, like the Lidl one. It uses the API of the AH app as documented by
community projects (gwillem/appie-go, danieltyukov/albertheijn-mcp), and can
stop working whenever Albert Heijn changes it. Belgium and the Netherlands are
separate sites with their own hosts and app id.

Signing in: the panel links to AH's own login page; the person signs in in
their browser, which ends on ``appie://login-exit?code=…`` (a link meant for
the app), and pastes that back. The code is traded for a refresh token, which
AH rotates on every use: the newest one is kept in ``token_path``.

Receipts come from GraphQL: ``posReceiptsPage`` for the list and
``posReceiptDetails`` for one receipt.
"""

from __future__ import annotations

import json
import logging
import os
import re
import time

import requests

LOG = logging.getLogger("boodschappen.ah")
TIMEOUT = 20

SITES = {
    "be": {"api": "https://api.ah.be", "login": "https://login.ah.be", "client": "appie-be-ios",
           "application": "AHBEWEBSHOP", "label": "Albert Heijn België"},
    "nl": {"api": "https://api.ah.nl", "login": "https://login.ah.nl", "client": "appie-ios",
           "application": "AHWEBSHOP", "label": "Albert Heijn Nederland"},
}
APP_VERSION = "9.28"
USER_AGENT = "Appie/9.28 (iPhone17,3; iPhone; CPU OS 26_1 like Mac OS X)"
REDIRECT_URI = "appie://login-exit"

RECEIPTS_QUERY = """query FetchPosReceipts($offset: Int!, $limit: Int!) {
  posReceiptsPage(pagination: {offset: $offset, limit: $limit}) {
    posReceipts { id dateTime totalAmount { amount } }
  }
}"""

RECEIPT_QUERY = """query FetchReceipt($id: String!) {
  posReceiptDetails(id: $id) {
    id
    products { id quantity name price { amount } amount { amount } }
    discounts { name amount { amount } }
  }
}"""


class AHError(RuntimeError):
    pass


class AHAuthError(AHError):
    pass


class AHClient:
    def __init__(self, refresh_token="", site="be", token_path=None, session=None):
        self.site = site if site in SITES else "be"
        self.conf = SITES[self.site]
        self.token_path = token_path
        self.http = session or requests.Session()
        self._access = ""
        self._expires = 0.0
        self._seed = refresh_token or ""
        self._refresh = self._pick_refresh_token(self._seed)

    # -- token -------------------------------------------------------------

    def _pick_refresh_token(self, from_options):
        saved = {}
        if self.token_path:
            try:
                with open(self.token_path, "r", encoding="utf-8") as handle:
                    saved = json.load(handle)
            except (OSError, ValueError):
                saved = {}
        if saved.get("seed") == from_options and saved.get("site") == self.site and saved.get("refresh_token"):
            return saved["refresh_token"]
        return from_options

    def _remember(self, refresh_token):
        self._refresh = refresh_token
        if not self.token_path:
            return
        os.makedirs(os.path.dirname(self.token_path) or ".", exist_ok=True)
        tmp = self.token_path + ".tmp"
        with open(tmp, "w", encoding="utf-8") as handle:
            json.dump({"seed": self._seed, "site": self.site, "refresh_token": refresh_token,
                       "saved": time.time()}, handle)
        os.replace(tmp, self.token_path)

    @property
    def configured(self):
        return bool(self._refresh)

    @property
    def label(self):
        return self.conf["label"]

    def _headers(self, with_token=True):
        headers = {
            "User-Agent": USER_AGENT,
            "x-client-name": self.conf["client"],
            "x-client-version": APP_VERSION,
            "x-application": self.conf["application"],
            "Accept": "application/json",
            "Content-Type": "application/json",
        }
        if with_token:
            if not self._access or time.time() >= self._expires:
                self._renew()
            headers["Authorization"] = "Bearer " + self._access
        return headers

    def _token_call(self, path, body):
        try:
            resp = self.http.post(self.conf["api"] + "/mobile-auth/v1/auth/" + path,
                                  headers=self._headers(with_token=False), json=body, timeout=TIMEOUT)
        except requests.RequestException as err:
            raise AHError("Albert Heijn is niet bereikbaar: %s" % err) from err
        if resp.status_code in (400, 401, 403):
            raise AHAuthError("Albert Heijn weigert de aanmelding (%s). Koppel opnieuw." % resp.status_code)
        if resp.status_code >= 300:
            raise AHError("Albert Heijn antwoordde %s bij het aanmelden." % resp.status_code)
        body = resp.json()
        if not body.get("access_token"):
            raise AHAuthError("Albert Heijn gaf geen token terug.")
        self._access = body["access_token"]
        self._expires = time.time() + float(body.get("expires_in") or 900) - 60
        if body.get("refresh_token"):
            self._remember(body["refresh_token"])
        return body

    def _renew(self):
        if not self._refresh:
            raise AHAuthError("Albert Heijn is nog niet gekoppeld.")
        self._token_call("token/refresh", {"clientId": self.conf["client"], "refreshToken": self._refresh})

    # -- signing in from the panel ----------------------------------------

    def login_url(self):
        return "%s/login?client_id=%s&response_type=code&redirect_uri=%s" % (
            self.conf["login"], self.conf["client"], REDIRECT_URI)

    def exchange_code(self, code):
        body = self._token_call("token", {"clientId": self.conf["client"], "code": code})
        if not body.get("refresh_token"):
            raise AHAuthError("Albert Heijn gaf geen refresh token terug.")
        return body["refresh_token"]

    @staticmethod
    def code_from(pasted):
        text = str(pasted or "").strip()
        found = re.search(r"[?&]code=([^&\s'\"\\]+)", text)
        if found:
            return found.group(1)
        return text if re.fullmatch(r"[A-Za-z0-9._~-]{8,}", text) else ""

    # -- receipts ----------------------------------------------------------

    def graphql(self, query, variables):
        try:
            resp = self.http.post(self.conf["api"] + "/graphql", headers=self._headers(),
                                  json={"query": query, "variables": variables}, timeout=TIMEOUT)
            if resp.status_code == 401:
                self._access = ""
                resp = self.http.post(self.conf["api"] + "/graphql", headers=self._headers(),
                                      json={"query": query, "variables": variables}, timeout=TIMEOUT)
        except requests.RequestException as err:
            raise AHError("Albert Heijn is niet bereikbaar: %s" % err) from err
        if resp.status_code >= 300:
            raise AHError("Albert Heijn antwoordde %s: %s" % (resp.status_code, resp.text[:200]))
        body = resp.json()
        if body.get("errors") and not body.get("data"):
            raise AHError("Albert Heijn gaf een fout: %s" % "; ".join(
                str(e.get("message")) for e in body["errors"])[:300])
        return body.get("data") or {}

    def receipts_page(self, offset=0, limit=25):
        data = self.graphql(RECEIPTS_QUERY, {"offset": offset, "limit": limit})
        return ((data.get("posReceiptsPage") or {}).get("posReceipts")) or []

    def receipt(self, receipt_id):
        data = self.graphql(RECEIPT_QUERY, {"id": str(receipt_id)})
        found = data.get("posReceiptDetails")
        if not found:
            raise AHError("Albert Heijn gaf kassabon %s niet terug." % receipt_id)
        return found

    # -- bonus -------------------------------------------------------------

    def _get_json(self, path, params=None):
        url = self.conf["api"] + "/mobile-services/" + path.lstrip("/").replace("mobile-services/", "", 1)
        try:
            resp = self.http.get(url, headers=self._headers(), params=params, timeout=TIMEOUT)
            if resp.status_code == 401:
                self._access = ""
                resp = self.http.get(url, headers=self._headers(), params=params, timeout=TIMEOUT)
        except requests.RequestException as err:
            raise AHError("Albert Heijn is niet bereikbaar: %s" % err) from err
        if resp.status_code >= 300:
            raise AHError("Albert Heijn antwoordde %s op de bonus." % resp.status_code)
        return resp.json()

    def bonus(self):
        """[(section, personal, start, end)] for every visible bonus week.

        The personal bonus is extra: some accounts have none, so its failure
        is logged and the national bonus still counts.
        """
        out, failed = [], None
        for period in self._get_json("bonuspage/v3/metadata").get("periods") or []:
            start, end = period.get("bonusStartDate") or "", period.get("bonusEndDate") or ""
            urls = []
            for tab in period.get("tabs") or []:
                for meta in tab.get("urlMetadataList") or []:
                    if meta.get("bonusType") == "NATIONAL" and meta.get("url") and meta["url"] not in urls:
                        urls.append(meta["url"])
            for url in urls:
                try:
                    out.append((self._get_json(url), False, start, end))
                except AHAuthError:
                    raise
                except AHError as err:  # one category less, not the whole bonus
                    failed = err
                    LOG.warning("Bonuscategorie overgeslagen: %s", err)
            if start:
                try:
                    out.append((self._get_json("bonuspage/v1/personal", {"bonusStartDate": start}), True, start, end))
                except AHError as err:
                    LOG.info("Geen persoonlijke bonus: %s", err)
        if failed and not any(not personal for _, personal, _, _ in out):
            raise failed
        return out
