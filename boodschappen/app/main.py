"""Boodschappen entry point: read the options, wire the parts, serve."""

from __future__ import annotations

import json
import logging
import os
import secrets
import sys

from .ah import AHClient
from .claude import Claude
from .controller import Controller
from .homeassistant import HomeAssistant
from .lidl import LidlClient
from .promos import LidlFolder
from .store import Store
from .web import server

OPTIONS_PATH = "/data/options.json"
TOKEN_PATH = "/data/lidl_token.json"
AH_TOKEN_PATH = "/data/ah_token.json"
UPLOAD_KEY_PATH = "/data/upload_key"
SHARE_PORT = 8094
DEFAULTS = {
    "log_level": "info",
    "todo_entity": "todo.shopping_list",
    "lidl_refresh_token": "",
    "lidl_country": "BE",
    "lidl_language": "nl",
    "lidl_app_version": "16.45.5",
    "ah_site": "be",
    "notify_service": "",
    "anthropic_api_key": "",
    "claude_model": "claude-haiku-5-5",
    "poll_minutes": 60,
    "checkoff_days": 2,
    "promos": True,
    "promo_days": 60,
    "lidl_folder": False,
    "lidl_folder_url": "",
    "upload_key": "",
    "keep_images": False,
    "data_folder": "/config",
}


def load_options(path=OPTIONS_PATH):
    options = dict(DEFAULTS)
    try:
        with open(path, "r", encoding="utf-8") as handle:
            options.update({k: v for k, v in json.load(handle).items() if v is not None})
    except (OSError, ValueError):
        pass
    return options


def setup_logging(level):
    logging.basicConfig(
        level=getattr(logging, str(level).upper(), logging.INFO),
        format="%(asctime)s %(levelname)-7s %(name)s: %(message)s",
        stream=sys.stdout,
    )


def upload_key(from_options, path=UPLOAD_KEY_PATH):
    """The key a phone needs to post a receipt: the option, else one made once and kept."""
    key = str(from_options or "").strip()
    if key:
        return key
    try:
        with open(path, "r", encoding="utf-8") as handle:
            key = handle.read().strip()
    except OSError:
        key = ""
    if not key:
        key = secrets.token_urlsafe(18)
        try:
            os.makedirs(os.path.dirname(path) or ".", exist_ok=True)
            with open(path, "w", encoding="utf-8") as handle:
                handle.write(key)
        except OSError:
            pass
    return key


def panel_path():
    """The add-on's own panel in Home Assistant, for a notification to open.

    The container's hostname is the add-on's full slug with dashes
    (``1a2b3c4d-boodschappen``); the panel lives at /hassio/ingress/<slug>.
    """
    host = os.environ.get("HOSTNAME", "")
    if "-" not in host:
        return ""
    return "/hassio/ingress/" + host.replace("-", "_")


def build(options):
    store = Store(options["data_folder"])
    lidl = LidlClient(
        str(options["lidl_refresh_token"] or "").strip(),
        country=options["lidl_country"],
        language=options["lidl_language"],
        app_version=options["lidl_app_version"],
        token_path=TOKEN_PATH,
    )
    claude = Claude(str(options["anthropic_api_key"] or "").strip(), model=options["claude_model"])
    ha = HomeAssistant(options["todo_entity"])
    ah = AHClient(site=str(options["ah_site"] or "be").lower(), token_path=AH_TOKEN_PATH)
    return Controller(store, lidl=lidl, ha=ha, claude=claude, ah=ah,
                      checkoff_days=int(options["checkoff_days"]),
                      notify_service=str(options["notify_service"] or ""),
                      panel_path=panel_path(),
                      promos=bool(options["promos"]), promo_days=int(options["promo_days"]),
                      folder=LidlFolder(options["lidl_country"], options["lidl_folder_url"])
                      if options["promos"] and options["lidl_folder"] else None)


def main():
    options = load_options()
    setup_logging(os.environ.get("LOG_LEVEL") or options["log_level"])
    log = logging.getLogger("boodschappen")
    controller = build(options)
    log.info(
        "Boodschappen klaar: lijst %s (Supervisor-token %s), Lidl %s, Claude %s, data in %s",
        options["todo_entity"],
        "aanwezig" if controller.ha.token else "ONTBREEKT",
        "ingesteld" if controller.lidl.configured else "niet ingesteld",
        "aan" if controller.claude.configured else "uit",
        options["data_folder"],
    )
    server.serve(
        controller,
        port=int(os.environ.get("PORT", "8095")),
        poll_minutes=int(options["poll_minutes"]),
        upload={"port": SHARE_PORT, "token": upload_key(options["upload_key"]),
                "keep_images": bool(options["keep_images"])},
    )


if __name__ == "__main__":
    main()
