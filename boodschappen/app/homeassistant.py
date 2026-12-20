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


class HomeAssistantError(RuntimeError):
    pass


class HomeAssistant:
    def __init__(self, entity_id, base_url="http://supervisor/core/api", token=None, session=None):
        self.entity_id = entity_id
        self.base_url = base_url.rstrip("/")
        self.token = token if token is not None else os.environ.get("SUPERVISOR_TOKEN", "")
        self.http = session or requests.Session()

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

    def set_status(self, uid, completed):
        self._call("update_item", {"item": uid, "status": "completed" if completed else "needs_action"})
