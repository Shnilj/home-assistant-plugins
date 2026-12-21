# Boodschappen

Lidl Plus receipts tick off the Home Assistant shopping list. A Home Assistant
add-on, sibling of `trippack/` and `stash/` in this repository, and the first
one built on the shared house style ("Add-on huisstijl": `app/web/static/hs.css`
plus the tokens at the top of `style.css`).

See `DOCS.md` for setup, options and what is stored where.

## Layout

```
boodschappen/
├── config.yaml            add-on manifest (ingress on 8095, homeassistant_api)
├── Dockerfile             Debian base, pure-Python deps
├── run.sh                 entry point
├── app/
│   ├── lidl.py            Lidl Plus client: rotating refresh token, tickets
│   ├── ah.py              Albert Heijn client: login code, kassabonnen via GraphQL
│   ├── receipts.py        Lidl ticket (itemsLine or printed HTML) -> receipt
│   ├── matching.py        word matching between receipt, products and list
│   ├── claude.py          names unknown receipt lines in one request
│   ├── homeassistant.py   todo.get_items / add_item / update_item via Supervisor
│   ├── frequency.py       what is bought regularly, and is it time again
│   ├── store.py           boodschappen.json, receipts/, purchases.jsonl
│   ├── controller.py      sync, tick off, questions, the panel's view
│   ├── main.py            options -> wiring -> server + hourly sync
│   └── web/               Flask API and the single-page UI
└── tests/                 pytest with fake Lidl, HA and Claude
```

## Tests

```
cd boodschappen && python3 -m pytest -q
```

Needs `pytest`, `flask` and `requests`.

## Status

v0.1.0. Tested against fakes, not yet against the real Lidl API from Belgium
or a real Supervisor. The first real sync will show whether Belgian tickets
come back as `itemsLine` or as printed HTML; both are parsed, and the raw
answer is kept in `receipts/raw/` in case neither fits.
