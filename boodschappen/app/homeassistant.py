"""Reading and ticking off a Home Assistant to-do list, through the Supervisor.

Uses the ``todo`` services, so any to-do entity works: the built-in Shopping
List, Local To-do, Bring!, Google Tasks … Needs ``homeassistant_api: true``
in config.yaml, which gives the add-on ``SUPERVISOR_TOKEN``.
"""

from __future__ import annotations

import logging
import os

import requests

LOG = logging.getLogger("boodschappen.ha")
TIMEOUT = 15


S6_TOKEN = "/run/s6/container_environment/SUPERVISOR_TOKEN"


class HomeAssistantError(RuntimeError):
    pass


def supervisor_token(path=S6_TOKEN):
    """The token from the environment, else from s6's saved copy of it."""
    token = os.environ.get("SUPERVISOR_TOKEN", "").strip()
    if token:
        return token
    try:
        with open(path, "r", encoding="utf-8") as handle:
            return handle.read().strip()
    except OSError:
        return ""


class HomeAssistant:
    def __init__(self, entity_id, base_url="http://supervisor/core/api", token=None, session=None):
        self.entity_id = entity_id
        self.base_url = base_url.rstrip("/")
        self.token = token if token is not None else supervisor_token()
        self.http = session or requests.Session()

    def _post(self, path, data):
        try:
            resp = self.http.post(
                "%s/%s" % (self.base_url, path),
                headers={"Authorization": "Bearer " + self.token, "Content-Type": "application/json"},
                json=data, timeout=TIMEOUT,
            )
        except requests.RequestException as err:
            raise HomeAssistantError("Home Assistant is niet bereikbaar: %s" % err) from err
        if resp.status_code >= 300:
            raise HomeAssistantError("%s gaf %s: %s" % (path, resp.status_code, resp.text[:200]))

    def fire_event(self, event_type, data):
        """Fire a Home Assistant event, for automations to react to."""
        self._post("events/%s" % event_type, data)

    def notify(self, service, title, message, data=None):
        """Call a notify service, e.g. notify.mobile_app_pocof7."""
        domain, _, name = str(service).partition(".")
        if domain != "notify" or not name:
            raise HomeAssistantError("Ongeldige notify-dienst: %s" % service)
        body = {"title": title, "message": message}
        if data:
            body["data"] = data
        self._post("services/notify/%s" % name, body)

    def _call(self, service, data, response=False):
        url = "%s/services/todo/%s" % (self.base_url, service)
        if response:
            url += "?return_response"
        try:
            resp = self.http.post(
                url,
                headers={"Authorization": "Bearer " + self.token, "Content-Type": "application/json"},
                json=dict(data, entity_id=self.entity_id),
                timeout=TIMEOUT,
            )
        except requests.RequestException as err:
            raise HomeAssistantError("Home Assistant is niet bereikbaar: %s" % err) from err
        if resp.status_code == 401:
            raise HomeAssistantError(
                "Home Assistant weigert de add-on (401). %s"
                % ("Er is geen Supervisor-token." if not self.token else
                   "Herinstalleer de add-on, zodat homeassistant_api actief wordt.")
            )
        if resp.status_code >= 300:
            raise HomeAssistantError(
                "todo.%s op %s gaf %s: %s" % (service, self.entity_id, resp.status_code, resp.text[:200])
            )
        return resp.json() if resp.content else {}

    def items(self):
        """[{uid, summary, status}] — status is needs_action or completed."""
        body = self._call("get_items", {"status": ["needs_action", "completed"]}, response=True)
        found = (body.get("service_response") or {}).get(self.entity_id) or {}
        return [
            {
                "uid": item.get("uid") or item.get("summary"),
                "summary": item.get("summary") or "",
                "status": item.get("status") or "needs_action",
            }
            for item in found.get("items") or []
        ]

    def add(self, summary):
        self._call("add_item", {"item": summary})

    def rename(self, uid, summary):
        self._call("update_item", {"item": uid, "rename": summary})

    def remove(self, uid):
        self._call("remove_item", {"item": [uid]})

    def set_status(self, uid, completed):
        self._call("update_item", {"item": uid, "status": "completed" if completed else "needs_action"})
