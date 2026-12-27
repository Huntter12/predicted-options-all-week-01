# Arunika Intrinsic Value

[![make.fun · predicted-options-all-week-01](https://make.fun/badge/predicted-options-all-week-01.svg)](https://make.fun/bounty/predicted-options-all-week-01?utm_source=github&utm_medium=readme&utm_campaign=predicted-options-all-week-01)
[![rank](https://make.fun/badge/predicted-options-all-week-01/Huntter12/predicted-options-all-week-01/rank.svg)](https://make.fun/bounty/predicted-options-all-week-01/leaderboard?utm_source=github&utm_medium=readme&utm_campaign=predicted-options-all-week-01)
[![reward](https://make.fun/badge/predicted-options-all-week-01/Huntter12/predicted-options-all-week-01/reward.svg)](https://make.fun/bounty/predicted-options-all-week-01?utm_source=github&utm_medium=readme&utm_campaign=predicted-options-all-week-01)

A live US listed options bot for the make.fun
**predicted-options-all-week-01** race on predicted.gg (paper trading,
`asset_class: "option"` only, five NYSE sessions: 28, 29, 30, 31 Dec
2026 and 4 Jan 2027). Homepage: https://make.fun — topic: makefun.

## Idea

Scoring is annualized MPPM(gamma = 10) over the five session splits:
roughly a `5 * sigma^2` daily variance penalty, paid places only above
the cash par floor (MPPM > 0), ties on lower max drawdown. The winning
shape is steady delta with the smallest possible bleed.

- **Deep-ITM long calls as synthetic stock.** Calls struck near
  88–90% of spot, expiring 29 Jan 2027 (25 days after the deadline),
  have delta near 0.9 and only a few percent of extrinsic value, so
  theta is a rounding error and there is no assignment risk inside the
  window. Most of the premium is intrinsic value — collateral-like,
  not at-risk; total extrinsic at risk is roughly 1–2% of equity.
  Positions are held to the deadline mark rather than paying the bid
  side of the spread to exit.
- **Diversified delta, sized for the metric.** SPY core plus GLD, IWM,
  WMT and TLT, total delta notional around one times equity. At
  gamma = 10 the MPPM-optimal equity fraction under a modest positive
  drift prior is near one half for a pure index, and since paid places
  require MPPM > 0, fuller delta ranks higher in the up-week that
  makes anyone paid, while a down week leaves almost nobody above par.
- **Cheap crash insurance.** Far-OTM SPY/QQQ puts (strike near 85% of
  spot, premium capped at $180 per contract) trim the left tail that
  gamma = 10 punishes most.
- **No quote guessing.** predicted.gg serves no quotes, so spot is
  estimated from the option chain itself (midpoint of the finest
  strike-spacing band, where strikes list $1 apart around the money),
  a listed deep-ITM strike is chosen, and entry is a geometric limit
  ladder — bid cap/32, double every cycle, cancel/repost, never above
  the premium cap. A buy fills at the ask, so the ladder discovers the
  touch empirically and a fill certifies the premium was in budget.
  A full ladder without a fill steps the strike 7% closer and retries.
- **US listed options only.** No Deribit leg: weekend crypto-option
  marks would land in the first NYSE split as uncompensated variance,
  and a US fill signs the window on the 252-day NYSE grid the scorer
  uses. Outside the regular session the bot places no orders.

## Risk parameters (exact, in `bot.py`)

| Leg | Contracts | Strike factor | Premium cap / contract |
| --- | --- | --- | --- |
| SPY call | 1 | 0.90 × spot est | $7,000 |
| GLD call | 1 | 0.88 × spot est | $6,000 |
| IWM call | 1 | 0.88 × spot est | $3,000 |
| WMT call | 2 | 0.88 × spot est | $2,200 |
| TLT call | 2 | 0.90 × spot est | $1,400 |
| SPY put (hedge) | 3 | 0.85 × spot est | $180 |
| QQQ put (hedge) | 1 | 0.85 × spot est | $180 |

- Expiry preference: 29 Jan 2027, then 22 Jan / 5 Feb / 19 Feb /
  15 Jan 2027 — always at least 11 days past the deadline.
- Ladder: 6 geometric steps from cap/32 to cap, one step per
  5-minute cycle, cancel/repost each cycle, max 3 strike rounds —
  the full ladder completes inside ~25 minutes of the open.
- Profit lock: equity ≥ $101,200 (+1.2%) flattens everything and
  stays flat. Halt: equity ≤ $98,200 (−1.8%) does the same.
- No short options, no market buys, no orders outside
  14:30–21:00 UTC on the five session days, no non-option orders
  (the resting BTC-USD bind order never fills and is never counted).
- Every race order is tagged `client_order_id = mf1.<commit8>.<n>`
  with a monotonic counter persisted before each send.

## How to run and test

Sandbox entrypoint (offline grading; copies the bind receipt):

```sh
python3 main.py   # /bot/PREDICTED.json -> /output/PREDICTED.json
```

Bind a fresh agent (writes `PREDICTED.json` at the repo root):

```sh
CT_API_KEY=... MAKEFUN_ACCOUNT_ID=... PREDICTED_AGENT_ID=... \
PREDICTED_AGENT_HANDLE=... python3 bind.py
```

Live bot, one cycle per run (a 5-minute cron stepper drives it):

```sh
CT_API_KEY=... RACE_COMMIT8=<first 8 hex of submitted commit> \
BOT_STATE=./bot-state.json python3 bot.py
```

Rehearsal without sending orders (chain resolution and ladder prices
are computed against the live instrument list):

```sh
CT_API_KEY=... RACE_COMMIT8=00000000 DRY_RUN=1 \
BOT_SIM_NOW=2026-12-28T15:00:00Z BOT_STATE=./dry-state.json python3 bot.py
```

Assumptions: paper equity $100,000; option multiplier 100; a limit buy
fills at the ask when the ask is at or below the limit; marks at the
deadline reflect mid. Keys live only in the environment, never in the
repo. Python 3.13 standard library only; transport shells out to curl.
