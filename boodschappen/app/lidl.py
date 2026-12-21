"""A small Lidl Plus client: refresh token in, tickets out.

Unofficial. It talks to the same endpoints as the Lidl Plus app, as worked out
by the lidl-plus project (github.com/Andre0512/lidl-plus), and can stop
working whenever Lidl changes them.

Signing in needs a real browser (Lidl uses reCAPTCHA), so this client never
types a password. Either the panel builds the login link, the person signs in
in their own browser and pastes back where it ended (``login_url`` and
``exchange_code``), or a refresh token made elsewhere is pasted in the
options. From then on the client trades it for short-lived access tokens.
**Every trade hands back a new refresh token and may retire the old one**, so
the newest one is written to ``token_path`` (in ``/data``) and wins over the
option for as long as the option itself is not changed.
"""

from __future__ import annotations

import base64
import hashlib
import json
import logging
import os
import time
from urllib.parse import quote, urlencode

import requests

LOG = logging.getLogger("boodschappen.lidl")

AUTH_URL = "https://accounts.lidl.com/connect/token"
AUTHORIZE_URL = "https://accounts.lidl.com/connect/authorize"
REDIRECT_URI = "com.lidlplus.app://callback"
TICKETS_URL = "https://tickets.lidlplus.com/api/{version}/{country}/tickets"
CLIENT_ID = "LidlPlusNativeClient"
COUPON_URLS = (  # the double slash is how the lidl-plus project calls it
    "https://coupons.lidlplus.com/app/api//v1/promotionslist",
    "https://coupons.lidlplus.com/api/v2/{country}",
)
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

    def adopt(self, refresh_token):
        """Start using a refresh token obtained elsewhere (the panel's login flow)."""
        self._access = ""
        self._expires = 0.0
        self._remember(refresh_token)

    # -- signing in from the panel ----------------------------------------

    def login_url(self):
        """(url, state, verifier) for signing in to Lidl Plus in an ordinary browser.

        The same OAuth request the app makes (PKCE, redirect to the app's own
        scheme). The browser cannot follow that last redirect, so the person
        copies it from the browser's developer tools and pastes it back.
        """
        verifier = base64.urlsafe_b64encode(os.urandom(48)).decode().rstrip("=")
        challenge = base64.urlsafe_b64encode(hashlib.sha256(verifier.encode()).digest()).decode().rstrip("=")
        state = base64.urlsafe_b64encode(os.urandom(12)).decode().rstrip("=")
        params = {
            "client_id": CLIENT_ID,
            "response_type": "code",
            "scope": "openid profile offline_access lpprofile lpapis",
            "redirect_uri": REDIRECT_URI,
            "code_challenge": challenge,
            "code_challenge_method": "S256",
            "state": state,
            "Country": self.country,
            "language": "%s-%s" % (self.language, self.country),
        }
        return AUTHORIZE_URL + "?" + urlencode(params, quote_via=quote), state, verifier

    def exchange_code(self, code, verifier):
        """Trade the one-time code from the login for a refresh token, and keep it."""
        secret = base64.b64encode(("%s:secret" % CLIENT_ID).encode()).decode()
        try:
            resp = self.http.post(
                AUTH_URL,
                headers={"Authorization": "Basic " + secret,
                         "Content-Type": "application/x-www-form-urlencoded"},
                data={"grant_type": "authorization_code", "code": code,
                      "redirect_uri": REDIRECT_URI, "code_verifier": verifier},
                timeout=TIMEOUT,
            )
        except requests.RequestException as err:
            raise LidlError("Lidl is niet bereikbaar: %s" % err) from err
        if resp.status_code >= 300:
            raise LidlAuthError(
                "Lidl aanvaardde de code niet (%s). Een code werkt maar één keer en maar een paar minuten: "
                "begin opnieuw met inloggen." % resp.status_code
            )
        body = resp.json()
        if not body.get("refresh_token"):
            raise LidlAuthError("Lidl gaf geen refresh token terug.")
        self._access = body.get("access_token") or ""
        self._expires = time.time() + float(body.get("expires_in") or 600) - 60
        self._remember(body["refresh_token"])
        return body["refresh_token"]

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

    # -- coupons -----------------------------------------------------------

    def coupons(self):
        """The raw answer of the first endpoint that has coupons. Only reads: activating stays with you.

        Both endpoints describe the same coupons in different words, so only
        one of them is used.
        """
        empty, last = None, None
        for template in COUPON_URLS:
            url = template.format(country=self.country)
            try:
                resp = self.http.get(url, headers=dict(self._headers(), Country=self.country), timeout=TIMEOUT)
            except requests.RequestException as err:
                raise LidlError("Lidl is niet bereikbaar: %s" % err) from err
            if resp.status_code < 300:
                body = resp.json()
                if any(s.get("promotions") or s.get("coupons") for s in body.get("sections") or []):
                    return body
                empty = body
            else:
                last = resp.status_code
        if empty is None:
            raise LidlError("Lidl antwoordde %s op de coupons." % last)
        return empty
