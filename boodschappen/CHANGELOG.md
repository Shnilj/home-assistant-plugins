# Changelog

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
