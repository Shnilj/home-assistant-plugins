# Boodschappen

Your Lidl Plus receipts tick off the shopping list.

1. **Every hour it fetches new tickets** from Lidl Plus and keeps them as plain
   JSON.
2. **It works out what each line is.** `HALFV. MELK 1L` becomes *Halfvolle
   melk*. Claude does this when an API key is set; without one, word matching
   and the receipt text itself are used.
3. **It ticks off what you bought** on a Home Assistant to-do list (the
   Shopping List by default): *melk* on the list, *HALFV. MELK 1L* on a ticket
   from yesterday → ticked. When that rests on a guess you have not confirmed
   yet, the panel asks: *HALFV. MELK 1L — is dit Halfvolle melk?* "Ja" makes
   the guess permanent; "nee" puts the item back on the list and never makes
   that guess again.
4. **It learns what you buy regularly.** Anything bought on three or more
   different days shows under *Vaak gekocht*, with how long it has been
   compared with how often you usually buy it. One tap puts it on the list.

Only tickets from the last `checkoff_days` days (default 2) tick anything off.
On the first run it imports up to 60 older tickets as history, without ticking
anything.

## Options

| Option | Default | What it does |
| --- | --- | --- |
| `todo_entity` | `todo.shopping_list` | The to-do list to read and tick off. Any `todo.` entity works. |
| `lidl_refresh_token` | — | Your Lidl Plus refresh token (see below). |
| `lidl_country` | `BE` | Country of your Lidl Plus account. |
| `lidl_language` | `nl` | Language for the Lidl API. |
| `lidl_app_version` | `16.45.5` | Version the add-on claims to be. Lidl refuses obviously fake ones; raise it if Lidl starts refusing. |
| `anthropic_api_key` | — | Optional. A Claude API key from console.anthropic.com. Billed separately from a Claude subscription. |
| `claude_model` | `claude-haiku-5-5` | The model that names receipt lines. A small model is plenty. |
| `poll_minutes` | `60` | How often to look for new tickets. |
| `checkoff_days` | `2` | How old a ticket may be and still tick things off. |

## Getting a Lidl Plus refresh token

Lidl has no public API. The add-on uses the endpoints of the Lidl Plus app, as
worked out by the open-source [lidl-plus](https://github.com/Andre0512/lidl-plus)
project. That means it **can stop working whenever Lidl changes the app**.

Signing in needs a real browser, because Lidl uses reCAPTCHA. So you sign in
once on your own computer and give the add-on the refresh token that comes out:

```sh
pip install "lidl-plus[auth]"
lidl-plus --language=nl --country=BE auth
```

It asks for your phone number or email, your password and the code Lidl
sends, and prints a refresh token. Paste that into `lidl_refresh_token`.

If that tool's automated login gets stuck on the captcha, check its issue
tracker for the current workaround. The add-on only needs the resulting token
and does not care how you got it.

**The token rotates.** Every time the add-on uses it, Lidl hands back a new one.
The add-on keeps the newest one privately in `/data` (not in your options,
not in backups of `/config`). If you paste a new token into the options, that
one wins again.

## What it stores

All in the add-on's own folder, `/addon_configs/<slug>_boodschappen/` on your
machine (Samba or the File editor add-on), included in backups:

- `receipts/2026-12-19_<id>.json`: one normalised receipt per file.
- `receipts/raw/<id>.json`: the ticket exactly as Lidl sent it, to debug the
  parser.
- `purchases.jsonl`: one line per bought article (date, store, receipt text,
  product, quantity, price). Rebuilt whenever a receipt or a name changes.
  **This is the file to give an AI as context**: small, flat, one fact per line.
- `boodschappen.json`: products, what each receipt text means (`aliases`, with
  `confirmed` and `source`: `ai`, `words`, `raw` or `user`), open questions,
  which list items a ticket ticked off, and a short log.

## What goes to Claude

Only when `anthropic_api_key` is set, and only for receipt lines it has never
seen: the line texts, the product names it already knows, and the open items
on the shopping list. No totals, no store address, no account details.

## Not yet

- Recipes and the openNutrition sync: the next step.
- Adding regular purchases to the list automatically: for now you tap **+**.
- Other stores: the receipt format is store-neutral, but only Lidl is fetched.
- MQTT entities.
