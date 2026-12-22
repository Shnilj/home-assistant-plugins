# Changelog

## 0.12.2 — 2026-12-22

- Adding to the list shows at most five suggestions of our own, most bought
  first, instead of the browser's endless list. One tap adds it. On a phone
  the field moves to the top, clear of the keyboard.
- A refresh of the page no longer clears what you are typing.

## 0.12.1 — 2026-12-22

- *Vaak gekocht* no longer lists products you stopped buying. Only the last
  year counts, and a product drops off after three times its usual gap without
  a purchase, with a minimum of 60 days. Old products also pushed current ones
  off the list.
- Dates from another year now show the year.

## 0.12.0 — 2026-12-22

**All promotions in one list.** *Producten → Promo's* has a filter: *Vaak
gekocht* works as before, *Alle promo's* shows everything that was found, with
search and a store filter. Any promotion can go on the list with **+**.
Notifications still cover only what you often buy.

## 0.11.0 — 2026-12-22

**Promotions for what you actually buy.**

- Once a day the add-on fetches the Albert Heijn bonus and your Lidl Plus
  coupons, and matches them with products you bought at least twice in the last
  60 days. *Producten → Promo's* lists them, with **+** to put one on the list.
- One notification sums up what is new; a running deal is not repeated. Also as
  the event `boodschappen_promos`.
- Tap a promotion to say it does not belong to that product, or to stop
  promotions for a product.
- Promo prices are shown but never compared with what you paid.
- Experimental, off by default: `lidl_folder` lets Claude read the weekly Lidl
  folder, page by page.
- New options: `promos`, `promo_days`, `lidl_folder`, `lidl_folder_url`.

## 0.10.1 — 2026-12-21

**Discounts per ticket.** The ticket list shows what each ticket saved
("€ 1,19 voordeel"). Open a ticket and every discounted line shows the price
paid, the price before and the discount; receipt-wide discounts (AH bonus)
get their own line, and the total advantage closes the ticket.

## 0.10.0 — 2026-12-21

**Two boxes per item: in the cart, and bought.**

- Left, round: *in je winkelwagen*. Items move to their own section, *In je
  winkelwagen*. The add-on keeps this; Home Assistant's list has no such state.
- Right, square: *gekocht* (done in Home Assistant). By hand it can only be
  ticked for what is in the cart; a ticket still ticks it straight away and
  takes the item out of the cart.
- *Alles afvinken* ticks off the whole cart at once, for a shop without a
  ticket coming in.

## 0.9.0 — 2026-12-21

**A phone notification for every ticket fetched from Lidl or Albert Heijn.**

- New option `notify_service`, e.g. `notify.mobile_app_pocof7`. Each fetched
  ticket sends "Nieuw ticket: Lidl Oostkamp — € 46,96 · 28 artikels ·
  3 afgevinkt op je lijst". A round with more than three (the first import)
  sends one summary instead. Tapping it opens the Boodschappen panel.
- Every fetched ticket also fires a `boodschappen_receipt` event (store,
  date, total, articles, ticked), for automations of your own.
- Shared receipts don't notify: HTTP Shortcuts already shows what was read.

## 0.8.1 — 2026-12-21

**Edit the shopping list itself.** Tap an item on *Lijst* (open or bought):

- rename it,
- or swap it for an existing product: matching products are suggested as
  you type, so the list uses the same names as your receipts and ticks off
  more reliably,
- or remove it from the list.

The add field suggests your existing products while you type.

## 0.8.0 — 2026-12-21

**Producten: every product, to go through and tidy.** The *Vaak gekocht* tab
is now *Producten*, with *Vaak gekocht* and *Alle producten* side by side.

- *Alle producten*: search by name or receipt text, sort by most bought, A–Z
  or most recent. Each product shows how often it was bought, how many
  receipt texts point at it, the last price, and a *gok* or *tekst* tag when
  Claude guessed or only the receipt text is known.
- Tap a product: rename it, merge it with another, confirm Claude's guess
  (*Klopt*), mark it *geen boodschap*, or move one of its receipt texts to
  another product.
- *Selecteren*: tick two or more products and merge them in one go, keeping
  one of their names or a new one.

## 0.7.1 — 2026-12-21

**Fix: a shared receipt and the same one fetched from Lidl or AH were both
kept.** Two causes:

- They only counted as the same purchase at the very same minute and with
  the exact store name. Now: same chain (Lidl, Lidl Oostkamp, LIDL are one;
  AH and Albert Heijn are one), same day, within 90 minutes, totals within
  5 cents.
- The check only ran when sharing, not when a fetch brought in a receipt you
  had already shared. Every round now merges such pairs, the existing ones
  included: the fetched receipt stays (the store's own data), the shared one
  moves to `receipts/replaced/`.
- Albert Heijn times were stored in UTC, an hour off. They are now local
  time (Home Assistant's time zone), and earlier ones are corrected.

## 0.7.0 — 2026-12-21

**Albert Heijn kassabonnen, fetched like Lidl Plus.**

- Tickets → *Koppel Albert Heijn*: sign in on AH's own login page in your
  browser and paste back the `appie://login-exit?code=…` address it ends on.
  The add-on keeps the rotating refresh token in `/data/ah_token.json`.
- Every hourly round fetches new kassabonnen from both stores (up to 60 on
  the first run), names their lines, ticks off the list and feeds the same
  history, search and Inzichten. One store failing no longer stops the other.
- AH lists bonus discounts per receipt, not per line: they are kept with the
  receipt and counted as saved in Inzichten.
- New option `ah_site`: `be` (default) or `nl`, the two AH sites have their
  own accounts and hosts.
- *Lidl ophalen* is now *Nu ophalen* and fetches from every connected store.

## 0.6.3 — 2026-12-21

**See what the add-on is doing.**

- Under Tickets, a card shows the task in progress (fetching tickets from
  Lidl, Claude naming lines) with a count and a progress bar; the panel
  follows along every 3 seconds while it is busy.
- How many questions went to Claude since the add-on started, and how many
  tokens they used.
- The add-on log has a line per Claude call (what for, tokens in and out,
  time, why it stopped). With `log_level: debug` it also shows exactly what
  was sent and what came back.

## 0.6.2 — 2026-12-21

- **Fix: "Claude gaf geen JSON-lijst terug" on a first import.** Up to 80
  lines went to Claude at once and its answer could run out of room halfway,
  leaving a list without its end. Now 30 lines at a time with more room; an
  answer that still runs out is asked again in two halves, and whatever
  complete answers a cut-off list holds are kept.
- **Opnieuw benoemen.** Lines that only got their receipt text as a name,
  because Claude was off or failed, are retried after every hourly sync, or at
  once with the button under Tickets. Lines you fixed by hand are left alone.
- One log line per failed round instead of one per group.

## 0.6.1 — 2026-12-21

- **Fix: *Koppel* hung after a successful login.** The first sync started
  right away and held the add-on's lock while it fetched up to 60 tickets and
  asked Claude to name them, so the panel's answer waited for all of it. Lidl
  and Claude are now asked outside the lock: the panel stays usable during any
  sync, and a second sync started meanwhile is skipped instead of queued.

## 0.6.0 — 2026-12-21

**Connect Lidl Plus from the panel.** No Python, no command-line tool: under
Tickets, *Koppel Lidl Plus* gives you Lidl's own login link. Sign in in your
ordinary browser on a computer, copy the address it ends on
(`com.lidlplus.app://callback?code=…`, shown in the browser console) and paste
it back. The add-on trades the code for a refresh token, keeps it in `/data`
and fetches your tickets straight away.

- The `lidl-plus auth` route stays possible, but its browser automation breaks
  on new Python versions.

## 0.5.1 — 2026-12-21

- The monthly chart stacks what discounts saved you (orange) on top of what
  you paid (blue), with a legend: the whole bar is what it would have cost.
- Dark theme: the orange data colour is a step darker (`#d9782f`), so it sits
  in the same lightness band as the blue.

## 0.5.0 — 2026-12-21

**New tab: Inzichten.**

- This month so far against the same day last month, and what discounts saved
  you over six months.
- Spent per month, the last six months: tap a month for its numbers.
- Prices that moved: per product, the first and last price you paid and the
  change in percent, biggest moves first.
- On the list or impulse: of the receipts checked against the shopping list,
  how much was on it, and what you buy off-list again and again.
- What costs the most and, with more than one store, spending per store (90 days).

## 0.4.0 — 2026-12-21

**Search every receipt.** A search field at the top of Tickets finds a
product by its name or by what the receipt printed, ignoring case, accents,
spaces and dots ("proteinepasta" finds "PROTEINE PASTA 250G"). Each hit shows
the receipt text, how often and when it was last bought, the last unit price
and the store. Tap a hit to fix what it is.

## 0.3.0 — 2026-12-21

**Fix a wrong guess.** In Tickets, open a ticket and tap a line: pick an
existing product (with search), type a new name, or mark it as *geen
boodschap*. It holds for every receipt with that line, old ones included, and
*Vaak gekocht* and `purchases.jsonl` follow at once.

- Rename a product from the same sheet, or by tapping it under *Vaak
  gekocht*. Renaming it to another product's name merges the two.
- Products no receipt line points at any more are dropped.

## 0.2.1 — 2026-12-21

- **Fix: "Delen vanaf je gsm" disappeared** from the Tickets tab as soon as
  you ticked something or answered a question: only the first load carried
  the upload address and key. Every answer now does.
- The sharing card sits right under the Tickets summary instead of at the
  bottom.
- Asset URLs carry the add-on version, so an update is never shown with a
  cached script from the previous one.

## 0.2.0 — 2026-12-21

**Share a receipt from any store.** Claude reads a receipt image or PDF and it
goes through the same naming, ticking off and history as a Lidl Plus ticket.

- *Ticket toevoegen* in the panel (and a receipt button next to the add field)
  opens your photos and files.
- Port 8094 takes `POST /upload` with an upload key, for one-tap sharing from
  the Android share menu with HTTP Shortcuts. The key is made for you and
  shown under Tickets.
- The same purchase shared twice, or shared and fetched, is stored once.
- Images are not kept unless `keep_images` is on.
- Lidl Plus is now optional: no nagging on the list when it is not set up.

## 0.1.1 — 2026-12-20

- **Fix: every call to the shopping list failed with 401.** `run.sh` ran under
  plain bash, which under s6 starts without the container environment, so the
  add-on never saw its `SUPERVISOR_TOKEN`. It now starts with
  `with-contenv bashio` like the other add-ons, and also reads s6's saved copy
  of the token as a fallback.
- The log says at start whether the token is there, and a 401 now says what to
  do about it.

## 0.1.0 — 2026-12-20

First version.

- Fetches Lidl Plus tickets every hour with a refresh token; keeps the rotated
  token in `/data`.
- Stores each ticket as normalised JSON, the raw answer next to it, and one
  `purchases.jsonl` across all of them.
- Names receipt lines with Claude (optional), word matching or the receipt
  text itself, and remembers every answer.
- Ticks off items on a Home Assistant to-do list for tickets from the last two
  days; asks to confirm a tick that rests on a guess, and "nee" undoes it.
- *Vaak gekocht*: what you buy regularly and whether it is time again, with
  one-tap add.
- Panel in the new house style, light and dark following Home Assistant.
