"""A small Lidl Plus client: refresh token in, tickets out.

Unofficial. It talks to the same endpoints as the Lidl Plus app, as worked out
by the lidl-plus project (github.com/Andre0512/lidl-plus), and can stop
working whenever Lidl changes them.

Signing in needs a real browser (Lidl uses reCAPTCHA), so this client never
signs in. You make a refresh token once on a computer, paste it in the add-on
options, and from then on the client trades it for short-lived access tokens.
**Every trade hands back a new refresh token and may retire the old one**, so
the newest one is written to ``token_path`` (in ``/data``) and wins over the
option for as long as the option itself is not changed.
"""

from __future__ import annotations

import base64
import json
import logging
import os
import time

import requests

LOG = logging.getLogger("boodschappen.lidl")

AUTH_URL = "https://accounts.lidl.com/connect/token"
TICKETS_URL = "https://tickets.lidlplus.com/api/{version}/{country}/tickets"
CLIENT_ID = "LidlPlusNativeClient"
TIMEOUT = 20


class LidlError(RuntimeError):
    pass


class LidlAuthError(LidlError):
    pass


class LidlClient:
    def __init__(self, refresh_token, country="BE", language="nl", app_version="16.45.5",
                 token_path=None, session=None):
        self.country = (country or "BE").upper()
        self.language = (language or "nl").lower()
        self.app_version = app_version or "16.45.5"
        self.token_path = token_path
        self.http = session or requests.Session()
        self._access = ""
        self._expires = 0.0
        self._refresh = self._pick_refresh_token(refresh_token or "")

    # -- token -------------------------------------------------------------

    def _pick_refresh_token(self, from_options):
        """The saved token, unless the option was changed since it was saved."""
        saved = {}
        if self.token_path:
            try:
                with open(self.token_path, "r", encoding="utf-8") as handle:
                    saved = json.load(handle)
            except (OSError, ValueError):
                saved = {}
        self._seed = from_options
        if saved.get("seed") == from_options and saved.get("refresh_token"):
            return saved["refresh_token"]
        return from_options

    def _remember(self, refresh_token):
        self._refresh = refresh_token
        if not self.token_path:
            return
        seed = self._seed
        os.makedirs(os.path.dirname(self.token_path) or ".", exist_ok=True)
        tmp = self.token_path + ".tmp"
        with open(tmp, "w", encoding="utf-8") as handle:
            json.dump({"seed": seed, "refresh_token": refresh_token, "saved": time.time()}, handle)
        os.replace(tmp, self.token_path)

    @property
    def configured(self):
        return bool(self._refresh)

    def _renew(self):
        if not self._refresh:
            raise LidlAuthError("Geen Lidl Plus refresh token ingesteld.")
        secret = base64.b64encode(("%s:secret" % CLIENT_ID).encode()).decode()
        try:
            resp = self.http.post(
                AUTH_URL,
                headers={
                    "Authorization": "Basic " + secret,
                    "Content-Type": "application/x-www-form-urlencoded",
                },
                data={"grant_type": "refresh_token", "refresh_token": self._refresh},
                timeout=TIMEOUT,
            )
        except requests.RequestException as err:
            raise LidlError("Lidl is niet bereikbaar: %s" % err) from err
        if resp.status_code in (400, 401):
            raise LidlAuthError(
                "Lidl weigert de refresh token (%s). Maak een nieuwe aan en plak die in de opties."
                % resp.status_code
            )
        if resp.status_code >= 300:
            raise LidlError("Lidl antwoordde %s bij het vernieuwen van de token." % resp.status_code)
        body = resp.json()
        self._access = body["access_token"]
        self._expires = time.time() + float(body.get("expires_in") or 600) - 60
        if body.get("refresh_token"):
            self._remember(body["refresh_token"])

    def _headers(self):
        if not self._access or time.time() >= self._expires:
            self._renew()
        return {
            "Authorization": "Bearer " + self._access,
            "App-Version": self.app_version,
            "Operating-System": "iOs",
            "App": "com.lidl.eci.lidl.plus",
            "Accept-Language": self.language,
        }

    def _get(self, url, params=None):
        try:
            resp = self.http.get(url, headers=self._headers(), params=params, timeout=TIMEOUT)
            if resp.status_code == 401:
                self._access = ""
                resp = self.http.get(url, headers=self._headers(), params=params, timeout=TIMEOUT)
        except requests.RequestException as err:
            raise LidlError("Lidl is niet bereikbaar: %s" % err) from err
        return resp

    # -- tickets -----------------------------------------------------------

    def tickets_page(self, page=1):
        """One page of ticket summaries: (tickets, total_count, page_size)."""
        url = TICKETS_URL.format(version="v2", country=self.country)
        resp = self._get(url, params={"pageNumber": page, "onlyFavorite": "false"})
        if resp.status_code >= 300:
            raise LidlError("Lidl antwoordde %s op de lijst met tickets." % resp.status_code)
        body = resp.json()
        return body.get("tickets") or [], int(body.get("totalCount") or 0), int(body.get("size") or 0)

    def ticket(self, ticket_id):
        """The full ticket. Tries the newer v3 endpoint, then v2."""
        last = None
        for version in ("v3", "v2"):
            url = TICKETS_URL.format(version=version, country=self.country) + "/" + str(ticket_id)
            resp = self._get(url)
            if resp.status_code < 300:
                return resp.json()
            last = resp.status_code
            if resp.status_code not in (400, 404, 405, 410):
                break
        raise LidlError("Lidl antwoordde %s op ticket %s." % (last, ticket_id))
