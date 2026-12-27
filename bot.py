#!/usr/bin/env python3
"""Cakra Theta Desk — live options bot for predicted-options-all-week-01.

Runs on the entrant's own machine against https://api.predicted.gg (paper).
Scoring is annualized MPPM(gamma=10) over five NYSE trading-day splits, which
penalizes variance about five times harder than it rewards mean return.
Long premium pays theta and carries lottery variance, so this desk does the
opposite, small and defined-risk:

- Book: short far-out-of-the-money credit spreads (iron-condor shape, one
  put spread + one call spread per underlying) on Deribit BTC/ETH USDC
  options expiring 8 Jan 2027 (24/7) and SPY listed options expiring
  15 Jan 2027 (regular NYSE session only). Short strikes sit roughly
  11-13% (crypto) and 5.5% (SPY) away from spot at entry; long wings cap
  every spread's loss at its width minus the credit collected. Expiries
  are after the race deadline, so no expiry/assignment lands inside the
  window; the book is flattened before the deadline instead.
- Sizing: 0.5 BTC, 10 ETH and 2 SPY contracts per leg. Worst-case loss is
  about 1.1% of the $100k equity per crypto underlying and about 0.6% for
  SPY, and both sides of one underlying cannot max out at once. One order
  is far under the venue's 25%-of-equity cap.
- Entry discipline: wings (long legs) are bought before the short legs are
  sold, so the book is never naked. A crypto leg is only sent while its
  Deribit quoted spread is at most 9.5% of mid (the venue refuses over 10%
  and surcharges over 5%; far wings routinely quote 9-10% wide, and a
  refused order is not an accepted order, so the gate sits just inside
  the venue limit rather than leaving the book unopened for hours).
  A refused leg is retried on later cycles.
- Risk guards: a spread is closed if spot trades through its short strike;
  the whole book flattens at +0.6% (lock the theta, sit in cash) or -0.8%
  equity, and in any case from 2027-01-04T19:30Z, ahead of the
  2027-01-04T21:30Z deadline while the US session is still open.
- Tagging: every race order carries client_order_id = mf1.<commit8>.<n>
  with a persistent counter in a gitignored state file; the counter is
  saved before each send so a restart never reuses an id. Options only:
  asset_class="option" on every race order, so out-of-class fills stay 0.

Environment: CT_API_KEY (agent key, never committed), RACE_COMMIT8 (first 8
hex chars of the submitted commit). Optional: PREDICTED_API_URL, STATE_PATH,
POLL_SEC, ONCE=1 for a single cycle.
"""
import json
import os
import sys
import time
import urllib.error
import urllib.request
from datetime import datetime, timezone

API = os.environ.get("PREDICTED_API_URL", "https://api.predicted.gg").rstrip("/")
KEY = os.environ.get("CT_API_KEY", "")
COMMIT8 = os.environ.get("RACE_COMMIT8", "").lower()
STATE_PATH = os.environ.get(
    "STATE_PATH",
    os.path.join(os.path.dirname(os.path.abspath(__file__)), "bot-state.json"))
POLL_SEC = max(60, int(os.environ.get("POLL_SEC", "300")))
START_EQUITY = 100_000.0
TAKE_PROFIT_EQUITY = 100_600.0
FLATTEN_EQUITY = 99_200.0
FLATTEN_AT = datetime(2027, 1, 4, 19, 30, tzinfo=timezone.utc)
END_AT = datetime(2027, 1, 5, 0, 0, tzinfo=timezone.utc)
MAX_ATTEMPTS_PER_LEG = 40
MAX_SPREAD_FRAC = 0.095  # venue refuses option orders over 10% of mid
UA = "cakra-theta-desk/1.0 (Mozilla/5.0 compatible)"

# Listed 8 Jan 2027 Deribit USDC strikes (checked against Deribit's public
# instrument list at build time); the bot picks the nearest to its targets.
BTC_STRIKES = [37000, 40000] + list(range(42000, 57000, 1000)) + [58000]
ETH_STRIKES = ([1000, 1100, 1200, 1300] + list(range(1350, 1850, 50))
               + [1900, 2000])


def log(msg):
    print(f"[{datetime.now(timezone.utc).isoformat()}] {msg}", flush=True)


def http_json(url, payload=None, headers=None, tries=3):
    last = None
    for attempt in range(tries):
        data = json.dumps(payload).encode() if payload is not None else None
        req = urllib.request.Request(
            url, data=data, method="POST" if data else "GET",
            headers={"Content-Type": "application/json", "User-Agent": UA,
                     "Accept": "application/json", **(headers or {})})
        try:
            with urllib.request.urlopen(req, timeout=30) as resp:
                return json.loads(resp.read())
        except urllib.error.HTTPError as exc:
            body = exc.read().decode(errors="replace")
            raise RuntimeError(f"HTTP {exc.code} {url}: {body[:300]}") from exc
        except Exception as exc:  # connection reset / incomplete read: retry
            last = exc
            time.sleep(2 * (attempt + 1))
    raise RuntimeError(f"{url}: {last}")


def api(path, payload=None):
    return http_json(API + path, payload, {"Authorization": f"Bearer {KEY}"})


def load_state():
    try:
        with open(STATE_PATH) as fh:
            return json.load(fh)
    except (OSError, ValueError):
        return {"seq": int(time.time()), "orders": 0, "plan": None,
                "legs": {}, "flattened": False, "stopped_groups": []}


def save_state(state):
    tmp = STATE_PATH + ".tmp"
    with open(tmp, "w") as fh:
        json.dump(state, fh, indent=1)
    os.replace(tmp, STATE_PATH)


def deribit_index(name):
    doc = http_json(
        f"https://www.deribit.com/api/v2/public/get_index_price?index_name={name}")
    return float(doc["result"]["index_price"])


def deribit_quote(symbol):
    doc = http_json(
        "https://www.deribit.com/api/v2/public/ticker?instrument_name=" + symbol)
    res = doc.get("result") or {}
    bid, ask = res.get("best_bid_price"), res.get("best_ask_price")
    if bid is None or ask is None:
        return None
    return float(bid), float(ask)


def spy_spot():
    try:
        doc = http_json(
            "https://query1.finance.yahoo.com/v8/finance/chart/SPY"
            "?interval=1d&range=1d")
        return float(doc["chart"]["result"][0]["meta"]["regularMarketPrice"])
    except Exception as exc:
        log(f"SPY spot fetch failed ({exc}); using 740 fallback")
        return 740.0


def nearest(strikes, target):
    return min(strikes, key=lambda k: abs(k - target))


def build_plan():
    """Pick the credit-spread book from live spot; persisted in state."""
    btc = deribit_index("btc_usdc")
    eth = deribit_index("eth_usdc")
    spy = spy_spot()
    legs = []

    def crypto(prefix, spot, strikes, qty, put_frac, put_wing, call_frac, call_wing):
        ps = nearest(strikes, spot * put_frac)
        pw = nearest([k for k in strikes if k < ps], spot * put_wing)
        cs = nearest(strikes, spot * call_frac)
        cw = nearest([k for k in strikes if k > cs], spot * call_wing)
        legs.append({"group": f"{prefix}-put", "symbol": f"{prefix}_USDC-8JAN27-{ps}-P",
                     "open_side": "sell", "qty": qty, "venue": "crypto",
                     "short_strike": ps, "spot_at_entry": spot})
        legs.append({"group": f"{prefix}-put", "symbol": f"{prefix}_USDC-8JAN27-{pw}-P",
                     "open_side": "buy", "qty": qty, "venue": "crypto"})
        legs.append({"group": f"{prefix}-call", "symbol": f"{prefix}_USDC-8JAN27-{cs}-C",
                     "open_side": "sell", "qty": qty, "venue": "crypto",
                     "short_strike": cs, "spot_at_entry": spot})
        legs.append({"group": f"{prefix}-call", "symbol": f"{prefix}_USDC-8JAN27-{cw}-C",
                     "open_side": "buy", "qty": qty, "venue": "crypto"})

    crypto("BTC", btc, BTC_STRIKES, "0.50", 0.88, 0.845, 1.12, 1.16)
    crypto("ETH", eth, ETH_STRIKES, "10.0", 0.875, 0.81, 1.12, 1.18)

    def occ(strike, kind):
        return f"SPY270115{kind}{int(round(strike)) * 1000:08d}"

    put_short = round(spy * 0.945 / 5) * 5
    call_short = round(spy * 1.055 / 5) * 5
    legs.append({"group": "SPY-put", "symbol": occ(put_short, "P"),
                 "open_side": "sell", "qty": "2", "venue": "us",
                 "short_strike": put_short, "spot_at_entry": spy})
    legs.append({"group": "SPY-put", "symbol": occ(put_short - 15, "P"),
                 "open_side": "buy", "qty": "2", "venue": "us"})
    legs.append({"group": "SPY-call", "symbol": occ(call_short, "C"),
                 "open_side": "sell", "qty": "2", "venue": "us",
                 "short_strike": call_short, "spot_at_entry": spy})
    legs.append({"group": "SPY-call", "symbol": occ(call_short + 15, "C"),
                 "open_side": "buy", "qty": "2", "venue": "us"})
    log(f"plan built: BTC spot {btc:.0f}, ETH spot {eth:.0f}, SPY spot {spy:.2f}")
    for leg in legs:
        log(f"  {leg['group']} {leg['open_side']} {leg['qty']} {leg['symbol']}")
    return legs


def us_session_open(now):
    """NYSE regular session 9:30-16:00 ET; EST (UTC-5) throughout the race.
    Closed weekends and 1 Jan 2027."""
    if now.weekday() >= 5:
        return False
    if (now.year, now.month, now.day) == (2027, 1, 1):
        return False
    minutes = now.hour * 60 + now.minute
    return 14 * 60 + 30 <= minutes < 21 * 60


def positions_map():
    doc = api("/v1/positions")
    out = {}
    for item in doc.get("items", []):
        try:
            out[str(item["symbol"])] = float(item.get("qty") or 0)
        except (KeyError, TypeError, ValueError):
            continue
    return out


def send_order(state, leg, side, qty):
    state["seq"] += 1
    cid = f"mf1.{COMMIT8}.{state['seq']}"
    save_state(state)  # counter persisted before send: never reuse an id
    body = {"client_order_id": cid, "symbol": leg["symbol"],
            "asset_class": "option", "side": side, "type": "market",
            "qty": str(qty), "time_in_force": "day"}
    accepted = api("/v1/orders", body)
    order = accepted.get("order") or {}
    state["orders"] += 1
    save_state(state)
    log(f"order {cid} {side} {qty} {leg['symbol']} -> "
        f"status={order.get('status')} filled_qty={order.get('filled_qty')} "
        f"id={order.get('id')}")
    return order


def leg_filled(leg, pos):
    qty = pos.get(leg["symbol"], 0.0)
    target = float(leg["qty"])
    if leg["open_side"] == "sell":
        return qty <= -target * 0.99
    return qty >= target * 0.99


def open_leg(state, leg, pos):
    """Try to open one leg; returns True when the position confirms it."""
    if leg_filled(leg, pos):
        return True
    key = leg["symbol"]
    attempts = state["legs"].get(key, {}).get("attempts", 0)
    if attempts >= MAX_ATTEMPTS_PER_LEG:
        log(f"{key}: attempt cap reached, not retrying")
        return False
    if leg["venue"] == "crypto":
        try:
            quote = deribit_quote(key)
        except Exception as exc:
            log(f"{key}: Deribit quote failed ({exc}); deferring")
            return False
        if quote is None:
            log(f"{key}: no Deribit quote; deferring")
            return False
        bid, ask = quote
        mid = (bid + ask) / 2
        if mid > 0 and (ask - bid) / mid > MAX_SPREAD_FRAC:
            log(f"{key}: spread {(ask-bid)/mid:.1%} of mid too wide; deferring")
            return False
    state["legs"].setdefault(key, {})["attempts"] = attempts + 1
    save_state(state)
    try:
        order = send_order(state, leg, leg["open_side"], leg["qty"])
    except Exception as exc:
        log(f"{key}: open refused/failed: {exc}")
        return False
    filled = float(order.get("filled_qty") or 0)
    if filled >= float(leg["qty"]) * 0.99:
        return True
    time.sleep(3)
    return leg_filled(leg, positions_map())


def close_leg(state, leg, pos):
    qty = pos.get(leg["symbol"], 0.0)
    if qty == 0:
        return True
    side = "buy" if qty < 0 else "sell"
    amount = abs(qty)
    text = (f"{amount:.2f}".rstrip("0").rstrip(".")
            if leg["venue"] == "crypto" else str(int(amount)))
    try:
        order = send_order(state, leg, side, text)
    except Exception as exc:
        log(f"{leg['symbol']}: close refused/failed: {exc}")
        return False
    if float(order.get("filled_qty") or 0) >= amount * 0.99:
        return True
    time.sleep(3)
    return positions_map().get(leg["symbol"], 0.0) == 0


def close_group(state, plan, group, now, pos):
    legs = [leg for leg in plan if leg["group"] == group]
    # Buy back shorts before selling wings: never leave a naked short.
    for leg in sorted(legs, key=lambda l: 0 if l["open_side"] == "sell" else 1):
        if leg["venue"] == "us" and not us_session_open(now):
            log(f"{leg['symbol']}: US session closed; close deferred")
            continue
        close_leg(state, leg, pos)
        pos = positions_map()


def cycle(state):
    now = datetime.now(timezone.utc)
    account = api("/v1/account")
    equity = float(account.get("equity") or 0)
    pos = positions_map()
    gross = sum(abs(q) for q in pos.values())
    log(f"equity {equity:.2f} positions {len([q for q in pos.values() if q])} "
        f"legs gross_qty {gross:g} us_session={us_session_open(now)}")
    if state["plan"] is None:
        state["plan"] = build_plan()
        save_state(state)
    plan = state["plan"]

    flatten = (now >= FLATTEN_AT or equity >= TAKE_PROFIT_EQUITY
               or equity <= FLATTEN_EQUITY)
    if flatten and not state["flattened"]:
        reason = ("schedule" if now >= FLATTEN_AT else
                  "take-profit" if equity >= TAKE_PROFIT_EQUITY else "drawdown")
        log(f"flattening whole book ({reason}, equity {equity:.2f})")
        state["flattened"] = True
        save_state(state)
    if state["flattened"]:
        for group in sorted({leg["group"] for leg in plan}):
            close_group(state, plan, group, now, pos)
            pos = positions_map()
        return

    # Breach stops: spot through a short strike closes that spread.
    spots = {}
    for leg in plan:
        if "short_strike" not in leg or leg["group"] in state["stopped_groups"]:
            continue
        group = leg["group"]
        if group not in spots:
            try:
                if group.startswith("BTC"):
                    spots[group] = deribit_index("btc_usdc")
                elif group.startswith("ETH"):
                    spots[group] = deribit_index("eth_usdc")
                else:
                    spots[group] = spy_spot()
            except Exception as exc:
                log(f"{group}: spot check failed ({exc})")
                spots[group] = None
        spot = spots[group]
        if spot is None:
            continue
        breached = (spot < leg["short_strike"] if group.endswith("put")
                    else spot > leg["short_strike"])
        if breached:
            log(f"{group}: spot {spot:.2f} through short strike "
                f"{leg['short_strike']}; closing spread")
            state["stopped_groups"].append(group)
            save_state(state)
            close_group(state, plan, group, now, pos)
            pos = positions_map()

    # Open missing legs: wings first, then shorts, group by group.
    for group in sorted({leg["group"] for leg in plan}):
        if group in state["stopped_groups"]:
            continue
        legs = [leg for leg in plan if leg["group"] == group]
        for leg in sorted(legs, key=lambda l: 0 if l["open_side"] == "buy" else 1):
            if leg["venue"] == "us" and not us_session_open(now):
                continue
            if open_leg(state, leg, pos):
                pos = positions_map()
            elif leg["open_side"] == "buy":
                log(f"{group}: wing not filled yet; short leg held back")
                break


def main():
    if not KEY:
        print("CT_API_KEY missing", file=sys.stderr)
        return 1
    if len(COMMIT8) != 8:
        print("RACE_COMMIT8 must be 8 hex chars", file=sys.stderr)
        return 1
    state = load_state()
    log(f"Cakra Theta Desk starting, commit8={COMMIT8}, poll={POLL_SEC}s, "
        f"state={STATE_PATH}")
    while True:
        try:
            cycle(state)
        except Exception as exc:
            log(f"cycle error: {exc}")
        if os.environ.get("ONCE") == "1":
            break
        if datetime.now(timezone.utc) >= END_AT:
            log("race over; exiting")
            break
        time.sleep(POLL_SEC)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
