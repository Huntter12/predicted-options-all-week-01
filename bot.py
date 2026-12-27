#!/usr/bin/env python3
"""Arunika Intrinsic Value - deep-ITM options bot for predicted-options-all-week-01.

The race is ranked by annualized MPPM(gamma=10) over five NYSE session
splits (28, 29, 30, 31 Dec 2026 and 4 Jan 2027; 252 trading days/year),
paid places require MPPM > 0, and ties break on lower max drawdown.
Gamma=10 applies roughly a 5*sigma^2 daily variance penalty, so the
winning shape is steady delta with the smallest possible bleed: no
lottery tickets, no short volatility, no expiry-week theta.

First-principles shape of this bot
----------------------------------
* Long deep-in-the-money calls expiring 29 Jan 2027 (25 days after the
  deadline) are synthetic stock: delta near 0.9, extrinsic value only a
  few percent of spot, theta a rounding error, no assignment risk inside
  the window, and the position is held to the deadline mark instead of
  paying the bid side of the spread to exit. Most of the premium paid is
  intrinsic value, which is collateral-like, not at-risk: the extrinsic
  actually at risk across the whole book is roughly 1-2% of equity.
* Diversified delta across SPY (core), GLD, IWM, WMT and TLT, sized so
  total delta notional is around one times equity: at gamma=10 the
  MPPM-optimal equity fraction under a modest positive drift prior is
  near one half for a pure index, and paid places require MPPM > 0, so
  conditional on the up-week that makes anyone paid, fuller delta ranks
  higher, while a down week leaves almost nobody above par anyway.
* Far out-of-the-money SPY/QQQ puts (strike near 85% of spot, premium
  capped at $180 a contract) are cheap crash insurance for the left
  tail gamma=10 punishes most.
* predicted.gg serves no quotes, so the bot never guesses a price and
  never sends a market buy. Spot is estimated from the option chain
  itself (the midpoint of the finest strike-spacing band, where strikes
  are listed $1 apart around the money), a deep-ITM strike is chosen
  from listed strikes, and entry is a geometric limit ladder: bid
  cap/32, double every cycle, cancel/repost, never above the premium
  cap. A buy fills at the ask, so the ladder discovers the touch
  empirically and a fill certifies the premium was inside budget; a
  non-fill costs nothing. If a full ladder does not fill, the strike
  steps 7% closer to the money and ladders again.
* Discipline: equity at or above +1.2% locks the week (flatten all,
  stay flat - remaining splits read zero, not negative); equity at or
  below -1.8% halts the same way to cap the tail. Otherwise hold.
* US listed options only, regular session only (14:30-21:00 UTC on the
  five session days). No Deribit leg: weekend crypto-option marks
  would land in the first NYSE split as uncompensated variance, and a
  US fill signs the window on the 252-day NYSE grid the scorer uses.
  Outside the sessions the bot places no orders at all.

Every race order carries client_order_id "mf1.<commit8>.<n>" with a
monotonic counter persisted to the state file before the order is
sent, so a crash-and-retry cannot reuse an id. The only untagged order
on the account is the resting BTC-USD bind order, which never fills.

One cycle per process run (a 5-minute cron stepper drives it), state in
a JSON file outside the repo. Transport is curl: urllib on this class
of machine dies with IncompleteRead on larger predicted.gg responses.

Environment: CT_API_KEY (required), RACE_COMMIT8 (required, 8 hex),
PREDICTED_API_URL / CT_API_URL (default https://api.predicted.gg),
BOT_STATE (default ./bot-state.json), DRY_RUN=1 to print without
sending, BOT_SIM_NOW ISO-8601 UTC clock override for rehearsals.
"""

from __future__ import annotations

import base64
import json
import os
import subprocess
import sys
import time
from datetime import datetime, timezone
from pathlib import Path

UA = "Mozilla/5.0 (X11; Linux x86_64) AppleWebKit/537.36 Chrome/126 Safari/537.36"
START_EQUITY = 100_000.0
PROFIT_LOCK_EQUITY = 101_200.0   # +1.2%: flatten, lock the week
HALT_EQUITY = 98_200.0           # -1.8%: flatten, cap the tail
LADDER_STEPS = 6                 # cap/32, cap/16, ..., cap: full ladder
                                 # inside ~25 minutes of the open, so the
                                 # book is on for most of session one
STRIKE_STEP_UP = 0.07            # fallback strike moves this much closer
MAX_STRIKE_ROUNDS = 3

# (underlying, option_type, contracts, strike_factor_of_spot_est,
#  premium cap USD per contract)
# Strike factor < 1: deep-ITM calls (delta ~0.9, tiny extrinsic) and
# far-OTM protective puts. Caps are hard: the ladder never bids above.
TARGETS = [
    ("SPY", "call", 1, 0.90, 7_000.0),   # core index delta
    ("GLD", "call", 1, 0.88, 6_000.0),   # gold delta, diversifier
    ("IWM", "call", 1, 0.88, 3_000.0),   # small-cap delta
    ("WMT", "call", 2, 0.88, 2_200.0),   # defensive single name, 2 fills
    ("TLT", "call", 2, 0.90, 1_400.0),   # long-bond delta, low vol, 2 fills
    ("SPY", "put", 3, 0.85, 180.0),      # crash hedge, 3 fills
    ("QQQ", "put", 1, 0.85, 180.0),      # crash hedge
]
# Expiry preference: 29 Jan 2027 first (liquid, 25 days past deadline),
# then other expiries at least 11 days past the 4 Jan deadline.
EXPIRY_PREF = ["270129", "270122", "270205", "270219", "270115"]

# The five scoring sessions, UTC (NYSE 9:30-16:00 ET, EST = UTC-5).
SESSIONS = [
    (datetime(2026, 12, 28, 14, 30, tzinfo=timezone.utc),
     datetime(2026, 12, 28, 21, 0, tzinfo=timezone.utc)),
    (datetime(2026, 12, 29, 14, 30, tzinfo=timezone.utc),
     datetime(2026, 12, 29, 21, 0, tzinfo=timezone.utc)),
    (datetime(2026, 12, 30, 14, 30, tzinfo=timezone.utc),
     datetime(2026, 12, 30, 21, 0, tzinfo=timezone.utc)),
    (datetime(2026, 12, 31, 14, 30, tzinfo=timezone.utc),
     datetime(2026, 12, 31, 21, 0, tzinfo=timezone.utc)),
    (datetime(2027, 1, 4, 14, 30, tzinfo=timezone.utc),
     datetime(2027, 1, 4, 21, 0, tzinfo=timezone.utc)),
]


def utcnow() -> datetime:
    sim = os.environ.get("BOT_SIM_NOW", "")
    if sim:
        return datetime.fromisoformat(sim.replace("Z", "+00:00"))
    return datetime.now(timezone.utc)


def api(base: str, key: str, path: str, payload: dict | None = None,
        method: str | None = None) -> dict:
    """One JSON call via curl with bounded retries (see module docstring)."""
    verb = method or ("POST" if payload is not None else "GET")
    last = ""
    for attempt in range(4):
        cmd = ["curl", "-sS", "--max-time", "30", "-X", verb,
               "-H", f"Authorization: Bearer {key}", "-H", f"User-Agent: {UA}",
               "-H", "Content-Type: application/json",
               "-w", "\n%{http_code}", base.rstrip("/") + path]
        if payload is not None:
            cmd += ["--data-binary", "@-"]
        proc = subprocess.run(
            cmd, input=json.dumps(payload) if payload is not None else None,
            capture_output=True, text=True, timeout=45)
        body, _, code = proc.stdout.rpartition("\n")
        if proc.returncode == 0 and code.isdigit():
            if int(code) < 300:
                try:
                    return json.loads(body)
                except json.JSONDecodeError:
                    last = f"bad JSON from {path}"
            elif int(code) < 500:
                raise RuntimeError(f"HTTP {code} {path}: {body[:300]}")
            else:
                last = f"HTTP {code} {path}"
        else:
            last = proc.stderr.strip()[:200] or f"curl exit {proc.returncode}"
        time.sleep(2 * (attempt + 1))
    raise RuntimeError(f"{path} unreachable after retries: {last}")


def fnum(value: object, default: float = 0.0) -> float:
    try:
        return float(value)  # type: ignore[arg-type]
    except (TypeError, ValueError):
        return default


def load_state(path: Path) -> dict:
    if path.exists():
        try:
            return json.loads(path.read_text())
        except json.JSONDecodeError:
            pass
    return {"seq": 0, "cycles": 0, "targets": {}, "chains": {}, "flat": False}


def save_state(path: Path, state: dict) -> None:
    tmp = path.with_suffix(".tmp")
    tmp.write_text(json.dumps(state, indent=1, sort_keys=True))
    tmp.replace(path)


def fetch_chain(base: str, key: str, underlying: str, expiry: str) -> list[dict]:
    """Listed contracts for one underlying+expiry via cursor pagination.

    The instruments cursor is base64 of the last symbol, so a cursor
    built from "<U><YYMMDD>C00000000" jumps straight to that expiry.
    """
    items: list[dict] = []
    cursor = base64.b64encode(f"{underlying}{expiry}C00000000".encode()).decode()
    prefix = underlying + expiry
    for _ in range(12):
        page = api(base, key,
                   f"/v1/instruments?underlying={underlying}&asset_class=option"
                   f"&limit=200&cursor={cursor}")
        batch = page.get("items", [])
        items += [i for i in batch if str(i.get("symbol", "")).startswith(prefix)]
        cursor = page.get("next_cursor") or ""
        if not page.get("has_more") or not cursor or len(batch) == 0:
            break
        if not str(batch[-1].get("symbol", "")).startswith(prefix):
            break
    return items


def spot_estimate(calls: list[dict]) -> float | None:
    """Spot proxy: midpoint of the finest strike-spacing band.

    Exchanges list $1-spaced strikes around the money and wider spacing
    away from it, so the finest band brackets spot. When the finest
    spacing covers the whole chain (far expiries), the band is useless
    and the caller falls back to a nearer expiry's estimate.
    """
    strikes = sorted({fnum(c.get("strike")) for c in calls if fnum(c.get("strike")) > 0})
    if len(strikes) < 8:
        return None
    diffs = [(strikes[i + 1] - strikes[i], strikes[i]) for i in range(len(strikes) - 1)]
    finest = min(d for d, _ in diffs)
    band = [k for d, k in diffs if d == finest]
    lo, hi = min(band), max(band) + finest
    if hi - lo > 0.6 * (strikes[-1] - strikes[0]):
        return None
    return (lo + hi) / 2.0


def resolve_target(base: str, key: str, state: dict, underlying: str,
                   option_type: str, factor: float) -> dict | None:
    """Pick expiry, spot estimate and listed strike for one target leg."""
    cache = state.setdefault("chains", {})
    for expiry in EXPIRY_PREF:
        cache_key = f"{underlying}-{expiry}"
        if cache_key not in cache:
            contracts = fetch_chain(base, key, underlying, expiry)
            calls = [c for c in contracts if c.get("option_type") == "call"]
            cache[cache_key] = {
                "spot_est": spot_estimate(calls),
                "strikes": sorted({fnum(c.get("strike")) for c in contracts}),
                "symbols": {f"{c.get('option_type')}:{fnum(c.get('strike'))}": c.get("symbol")
                            for c in contracts},
            }
        entry = cache[cache_key]
        spot = entry.get("spot_est")
        if not spot:
            continue
        wanted = spot * factor
        strikes = [s for s in entry["strikes"] if s > 0]
        if not strikes:
            continue
        strike = min(strikes, key=lambda s: abs(s - wanted))
        symbol = entry["symbols"].get(f"{option_type}:{strike}")
        if symbol:
            return {"symbol": symbol, "strike": strike, "spot_est": spot,
                    "expiry": expiry}
    return None


def main() -> int:
    base = os.environ.get("PREDICTED_API_URL") or os.environ.get("CT_API_URL") \
        or "https://api.predicted.gg"
    key = os.environ.get("CT_API_KEY", "").strip()
    commit8 = os.environ.get("RACE_COMMIT8", "").strip().lower()
    dry = os.environ.get("DRY_RUN") == "1"
    if not key or len(commit8) != 8:
        print("CT_API_KEY and RACE_COMMIT8 (8 hex) are required", file=sys.stderr)
        return 2
    state_path = Path(os.environ.get("BOT_STATE", "bot-state.json"))
    state = load_state(state_path)
    state["cycles"] = int(state.get("cycles", 0)) + 1
    now = utcnow()
    ts = now.isoformat(timespec="seconds")

    in_session = any(open_ <= now < close for open_, close in SESSIONS)
    if not in_session:
        print(f"[{ts}] cycle {state['cycles']} waiting_no_session")
        save_state(state_path, state)
        return 0

    account = api(base, key, "/v1/account")
    equity = fnum(account.get("equity"), START_EQUITY)
    positions = {p["symbol"]: p
                 for p in api(base, key, "/v1/positions").get("items", [])
                 if fnum(p.get("qty")) != 0}
    orders = api(base, key, "/v1/orders?limit=200").get("items", [])
    print(f"[{ts}] cycle {state['cycles']} equity={equity:.2f} "
          f"positions={len(positions)} flat={state.get('flat')}")

    def send(order: dict, label: str) -> dict | None:
        state["seq"] = int(state.get("seq", 0)) + 1
        order["client_order_id"] = f"mf1.{commit8}.{state['seq']}"
        save_state(state_path, state)  # counter persisted before send
        if dry:
            print(f"  DRY {label} {order}")
            return {"order": {"status": "dry"}}
        try:
            accepted = api(base, key, "/v1/orders", order)
        except RuntimeError as exc:
            print(f"  REFUSED {label}: {exc}", file=sys.stderr)
            return None
        info = accepted.get("order", {})
        print(f"  {label} id={order['client_order_id']} status={info.get('status')} "
              f"filled={info.get('filled_qty')} "
              f"avg={info.get('avg_fill_price') or info.get('average_price')}")
        return accepted

    # --- lock / halt: flatten everything once, then stay flat
    if state.get("flat"):
        print("  flat after lock/halt; no orders")
        save_state(state_path, state)
        return 0
    if equity >= PROFIT_LOCK_EQUITY or equity <= HALT_EQUITY:
        reason = "profit_lock" if equity >= PROFIT_LOCK_EQUITY else "halt"
        print(f"  {reason}: equity {equity:.2f}; flattening {len(positions)} positions")
        for symbol, pos in positions.items():
            qty = fnum(pos.get("qty"))
            if qty > 0:
                send({"symbol": symbol, "asset_class": "option", "side": "sell",
                      "type": "market", "qty": str(int(qty)),
                      "time_in_force": "day"}, f"SELL {symbol} qty={int(qty)}")
        # Cancel any resting ladder bids so nothing refills after flatten.
        for order in orders:
            if order.get("status") in ("accepted", "open", "pending") \
                    and order.get("asset_class") == "option" and not dry:
                try:
                    api(base, key, f"/v1/orders/{order['id']}", method="DELETE")
                except RuntimeError as exc:
                    print(f"  cancel failed {order.get('symbol')}: {exc}",
                          file=sys.stderr)
        state["flat"] = True
        save_state(state_path, state)
        return 0

    # --- entries: geometric limit ladder per target leg
    # Cancel/repost each cycle: a resting bid below the ask is stale
    # information, and the ladder step is the price discovery.
    if not dry:
        for order in orders:
            if order.get("status") in ("accepted", "open", "pending") \
                    and order.get("side") == "buy" \
                    and order.get("asset_class") == "option" \
                    and fnum(order.get("filled_qty")) == 0:
                try:
                    api(base, key, f"/v1/orders/{order['id']}", method="DELETE")
                except RuntimeError as exc:
                    print(f"  cancel failed {order.get('symbol')}: {exc}",
                          file=sys.stderr)

    held_qty = {sym: int(fnum(p.get("qty"))) for sym, p in positions.items()}
    for underlying, option_type, contracts, factor, cap in TARGETS:
        for leg in range(contracts):
            leg_id = f"{underlying}-{option_type}-{leg}"
            leg_state = state.setdefault("targets", {}).setdefault(
                leg_id, {"step": 0, "round": 0, "done": False})
            if leg_state.get("done"):
                continue
            leg_factor = factor + STRIKE_STEP_UP * int(leg_state.get("round", 0))
            resolved = resolve_target(base, key, state, underlying,
                                      option_type, leg_factor)
            if not resolved:
                print(f"  {leg_id}: no listed contract resolved; retry next cycle")
                continue
            symbol = resolved["symbol"]
            already = held_qty.get(symbol, 0)
            # Legs of the same target share one symbol; count filled legs
            # of this target already held before bidding for another.
            filled_legs = sum(
                1 for other in range(contracts)
                if state["targets"].get(f"{underlying}-{option_type}-{other}", {})
                .get("done"))
            if already > filled_legs:
                leg_state["done"] = True
                leg_state["symbol"] = symbol
                print(f"  {leg_id}: {symbol} already held qty={already}; leg done")
                continue
            step = int(leg_state.get("step", 0))
            limit = cap / 100.0 / (2 ** (LADDER_STEPS - 1 - step))
            limit = round(limit, 2)
            accepted = send(
                {"symbol": symbol, "asset_class": "option", "side": "buy",
                 "type": "limit", "qty": "1", "limit_price": f"{limit:.2f}",
                 "time_in_force": "day"},
                f"BID {leg_id} {symbol} strike={resolved['strike']:.0f} "
                f"spot_est={resolved['spot_est']:.0f} limit={limit:.2f} "
                f"cap={cap:.0f} step={step} round={leg_state.get('round', 0)}")
            if accepted is None:
                continue
            info = accepted.get("order", {})
            if dry or fnum(info.get("filled_qty")) >= 1:
                if not dry:
                    leg_state["done"] = True
                    leg_state["symbol"] = symbol
                    leg_state["fill_price"] = info.get("avg_fill_price") \
                        or info.get("average_price")
                    held_qty[symbol] = already + 1
                continue
            # Not filled yet (may fill asynchronously; next cycle checks
            # positions first). Advance the ladder.
            step += 1
            if step >= LADDER_STEPS:
                leg_state["step"] = 0
                leg_state["round"] = int(leg_state.get("round", 0)) + 1
                if leg_state["round"] >= MAX_STRIKE_ROUNDS:
                    leg_state["done"] = True
                    print(f"  {leg_id}: ladder exhausted at cap {cap:.0f}; "
                          f"giving up this leg (premium above budget)")
            else:
                leg_state["step"] = step

    save_state(state_path, state)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
