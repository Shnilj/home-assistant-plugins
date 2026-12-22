# Boodschappen

Your receipts tick off the shopping list. They get in two ways:

- **Share them from your phone** (any store: Lidl, Albert Heijn, Colruyt, a
  photo of a paper receipt). Claude reads the image or PDF. Needs a Claude API
  key.
- **Lidl Plus fetched automatically**, with a refresh token (optional, see below).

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
   Only the last year counts, and what you stopped buying drops off (after three
   times its usual gap, and at least 60 days).

Only tickets from the last `checkoff_days` days (default 2) tick anything off.
On the first run it imports up to 60 older tickets as history, without ticking
anything.

## Inzichten

What you spent this month against the same day last month, spending and
savings per month, prices that changed since you first bought something, how
much of a receipt was on your list (only receipts ticked against the list
count, so only recent ones), what costs the most and, with several stores,
spending per store. Comparisons mean more after a few months of receipts.

## Searching your receipts

The search field at the top of **Tickets** looks through every receipt, by
product name and by the text as printed. A hit shows that text, how often and
when you last bought it, the price and the store. Tap it to fix the guess.

## Connecting Albert Heijn

Same idea as Lidl Plus, also unofficial: the add-on uses the API of the AH app
as documented by community projects (gwillem/appie-go,
danieltyukov/albertheijn-mcp). Set `ah_site` to `be` or `nl` to match your
account, then Tickets → *Koppel Albert Heijn* on a computer: open the AH login,
open the developer tools' **Console**, sign in, copy the
`appie://login-exit?code=…` address from the red line, paste it back.

Kassabonnen come from AH's GraphQL API (`posReceiptsPage`,
`posReceiptDetails`). Bonus discounts are listed per receipt and count as
saved in Inzichten. The Belgian site is the least tested by those projects.

## Producten

**Producten → Alle producten** lists every product. Search, sort, and tap one
to rename it, merge it with another, confirm Claude's guess (*Klopt*), mark it
*geen boodschap*, or move one of its receipt texts elsewhere. *Selecteren*
merges several at once.

## Promo's

Once a day, from 9 in the morning, the add-on looks for promotions on products
you bought on at least two different days in the last 60 (`promo_days`). They are under **Producten → Promo's**, and
one notification sums up what is new. A deal you were told about is not
announced again while it runs.

| Source | Needs | Notes |
| --- | --- | --- |
| AH bonus | Albert Heijn connected | The national bonus, plus your personal bonus when AH gives it. |
| Lidl Plus coupons | Lidl Plus connected | Coupons still have to be activated in the Lidl Plus app; the add-on never does that. |
| Lidl folder | `lidl_folder` on, and a Claude key | **Experimental.** Lidl publishes the folder as pictures, so Claude reads every page, once per folder. That takes many more tokens than everything else here. |

None of these are public APIs, so any of them can stop working. A source that
fails says so on the page and leaves the others alone; its last answer is kept
in `promos/raw/`.

There is no comparison with what you paid: one product can cover articles of
very different prices, so the promo price is shown as is.

*Vaak gekocht* shows the matches; *Alle promo's* shows every promotion that was
found, with search and a store filter, also when nothing matched. There, **+**
puts the promotion itself on the list when it is not for a product you know.

Tap a promotion to put the product on your list, to say it does not belong to
that product (remembered for that deal), or to get no promotions for it at all.

If the folder is not found, put the address of the page on lidl.be that lists
the folders in `lidl_folder_url`.

## Fixing a wrong guess

Open a ticket under **Tickets** and tap the line. Pick the right product
(search as you type), type a new name, or choose *Geen boodschap* for
deposits, bags and the like. It holds for every receipt with that text, past
ones too. *Naam van … wijzigen* renames the product itself; renaming it to
the name of another product merges the two. Products under *Vaak gekocht*
can be tapped to rename them as well.

## Sharing a receipt

**From the panel:** the receipt button next to "Iets toevoegen", or *Ticket
toevoegen* in Tickets, opens your photos and files. Share the receipt from
the Lidl or AH app to your gallery or Files first, then pick it.

**In one tap from the share menu (Android, at home):** the add-on listens on
port 8094 for `POST /upload` with the upload key. The free app
[HTTP Shortcuts](https://http-shortcuts.rmy.ch/) can put that in the share
menu:

1. New shortcut → *Regular Shortcut*, name it "Boodschappen".
2. Method `POST`, URL `http://<Home Assistant IP>:8094/upload`.
3. Request headers: `Authorization` = `Bearer <upload key>` (Tickets tab →
   *Kopieer sleutel*).
4. Request body: *File* (the shared file as the body). A form with a file
   field works too; the add-on takes the first file it finds.
5. Trigger & execution settings: allow it in the share menu for files.
6. Response handling: show the response as a toast. It says what was read and
   how much was ticked off.

The port is only reachable on your home network. Away from home, use the
panel. Set the host port empty in the add-on's network settings to switch it
off.

The same purchase shared twice, or shared and also fetched from Lidl Plus, is
recognised (same store, minute and total) and stored once.

The image itself is not kept unless you turn on `keep_images`: receipts show
the last digits of your cards and your meal-voucher balance.

## Options

| Option | Default | What it does |
| --- | --- | --- |
| `todo_entity` | `todo.shopping_list` | The to-do list to read and tick off. Any `todo.` entity works. |
| `lidl_refresh_token` | — | Your Lidl Plus refresh token (see below). |
| `lidl_country` | `BE` | Country of your Lidl Plus account. |
| `lidl_language` | `nl` | Language for the Lidl API. |
| `lidl_app_version` | `16.45.5` | Version the add-on claims to be. Lidl refuses obviously fake ones; raise it if Lidl starts refusing. |
| `anthropic_api_key` | — | A Claude API key from console.anthropic.com, billed separately from a Claude subscription. Needed to read shared receipts; optional for Lidl Plus. |
| `claude_model` | `claude-haiku-5-5` | The model that names receipt lines. A small model is plenty. |
| `poll_minutes` | `60` | How often to look for new tickets. |
| `checkoff_days` | `2` | How old a ticket may be and still tick things off. |
| `promos` | `true` | Look for promotions once a day. |
| `promo_days` | `60` | How far back to look for products you buy. |
| `lidl_folder` | `false` | Let Claude read the weekly Lidl folder (experimental, uses many tokens). |
| `lidl_folder_url` | — | The page that lists the folders, when it is not found by itself. |
| `upload_key` | — | Key for the share port. Empty: the add-on makes one and shows it under Tickets. |
| `keep_images` | `false` | Also store shared images and PDFs in `receipts/images/`. |

## Connecting Lidl Plus

Lidl has no public API. The add-on uses the endpoints of the Lidl Plus app, as
worked out by the open-source [lidl-plus](https://github.com/Andre0512/lidl-plus)
project. That means it **can stop working whenever Lidl changes the app**.

**From the panel (easiest):** Tickets → *Koppel Lidl Plus*, on a computer in
Chrome, Edge or Firefox.

1. *Open de Lidl-login* opens Lidl's own login page in a new tab.
2. In that tab, open the developer tools (⌥⌘I on a Mac, F12 on Windows) and
   pick **Console**. Then sign in as in the app: phone or email, password,
   the code Lidl sends.
3. The page ends up blank: it tries to hand the login back to the Lidl app,
   which a computer does not have. The console shows a red line with
   `com.lidlplus.app://callback?code=…`. Copy that address. (No such line? In
   **Network**, find the request with *callback* and copy its `location`
   header.)
4. Paste it in the panel and tap *Koppel*. The code works once, for a few
   minutes.

You sign in at Lidl itself; the add-on never sees your password.

**From the command line:** `pip install "lidl-plus[auth]"`, then
`lidl-plus --language=nl --country=BE auth`, and paste the token in the
`lidl_refresh_token` option. Its browser automation breaks on new Python
versions (3.15), so prefer the panel.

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
- `promos/promos.json`: current promotions, what they match, and what you were
  told about.
- `boodschappen.json`: products, what each receipt text means (`aliases`, with
  `confirmed` and `source`: `ai`, `words`, `raw` or `user`), open questions,
  which list items a ticket ticked off, and a short log.

## Notifications

Set `notify_service` to your phone's notify service (Developer tools →
Actions, search "notify.mobile_app"), e.g. `notify.mobile_app_pocof7`. Every
ticket fetched from Lidl or Albert Heijn then sends a notification; tapping it
opens the panel. A round with more than three tickets sends one summary.

Every fetched ticket also fires the event `boodschappen_receipt` with
`id`, `store`, `store_name`, `date`, `total`, `articles`, `ticked` and
`source`, for your own automations.

New promotions send one notification a day at most, and fire the event
`boodschappen_promos` with `count` and `offers`.

## Following along

While the add-on fetches tickets or Claude names lines, **Tickets** shows what
it is doing, with a progress bar, and how many tokens Claude used since the
last start. The add-on's **Log** tab has a line per Claude call. Set
`log_level` to `debug` to see the full text sent to Claude and its answer
there (receipt images are shown as `[image]`).

## What goes to Claude

Only when `anthropic_api_key` is set:

- A shared receipt, as the image or PDF you shared, to read it.
- Receipt lines it has never seen, with the product names it already knows
  and the open items on the shopping list, to name them.
- Promotions it has not judged yet, with the names and receipt texts of the
  products you bought at least twice lately, to match them. No prices paid,
  no dates.
- With `lidl_folder` on: the pages of the weekly Lidl folder.

## Not yet

- Recipes and the openNutrition sync: the next step.
- Adding regular purchases to the list automatically: for now you tap **+**.
- Fetching other stores automatically: only Lidl is fetched; others come in by sharing.
- MQTT entities.
