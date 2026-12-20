"""Boodschappen entry point: read the options, wire the parts, serve."""

from __future__ import annotations

import json
import logging
import os
import sys

from .claude import Claude
from .controller import Controller
from .homeassistant import HomeAssistant
from .lidl import LidlClient
from .store import Store
from .web import server

OPTIONS_PATH = "/data/options.json"
TOKEN_PATH = "/data/lidl_token.json"
DEFAULTS = {
    "log_level": "info",
    "todo_entity": "todo.shopping_list",
    "lidl_refresh_token": "",
    "lidl_country": "BE",
    "lidl_language": "nl",
    "lidl_app_version": "16.45.5",
    "anthropic_api_key": "",
    "claude_model": "claude-haiku-5-5",
    "poll_minutes": 60,
    "checkoff_days": 2,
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
    return Controller(store, lidl=lidl, ha=ha, claude=claude,
                      checkoff_days=int(options["checkoff_days"]))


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
    server.serve(controller, port=int(os.environ.get("PORT", "8095")),
                 poll_minutes=int(options["poll_minutes"]))


if __name__ == "__main__":
    main()
