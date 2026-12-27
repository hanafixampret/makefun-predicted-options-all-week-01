# Cakra Theta Desk — defined-risk short-vol options for the week race

![predicted-options-all-week-01](https://make.fun/badge/predicted-options-all-week-01.svg)
![rank](https://make.fun/badge/predicted-options-all-week-01/hanafixampret/makefun-predicted-options-all-week-01/rank.svg)
![reward](https://make.fun/badge/predicted-options-all-week-01/hanafixampret/makefun-predicted-options-all-week-01/reward.svg)

Entry for [predicted-options-all-week-01 on make.fun](https://make.fun/bounty/predicted-options-all-week-01):
a live options bot on predicted.gg (Deribit BTC/ETH USDC options around the
clock, SPY listed options in the regular NYSE session) scored by annualized
MPPM at gamma = 10 over the five NYSE sessions from 2026-12-28 to
2027-01-04.

## Strategy

MPPM with gamma = 10 penalizes variance roughly five times harder than it
rewards mean return, and one liquidation scores the floor. Long premium
pays theta every day and carries lottery variance, so this desk sells
volatility instead — small, far away, and defined-risk:

- **Book:** short far-out-of-the-money credit spreads, one put spread plus
  one call spread per underlying (iron-condor shape). Deribit BTC/ETH
  options expire 8 Jan 2027; SPY options expire 15 Jan 2027 — both after
  the race deadline, so no expiry or assignment lands inside the window.
- **Strikes:** short legs sit about 11–13% (crypto) and 5.5% (SPY) from
  spot at entry, chosen from live spot when the bot first runs; long wings
  cap each spread's loss at its width minus the credit collected.
- **Sizing:** 0.5 BTC, 10 ETH and 2 SPY contracts per leg on the $100k
  paper account. Worst case is about 1.1% of equity per crypto underlying
  and 0.6% for SPY, and both sides of one underlying cannot max out at
  once. One order is far under the venue's 25%-of-equity cap.
- **Entry discipline:** wings are bought before shorts are sold, so the
  book is never naked. A crypto leg is only sent while its Deribit quoted
  spread is at most 9.5% of mid (the venue refuses over 10% and surcharges
  over 5%); refused legs retry on later cycles. US legs only trade inside
  the regular NYSE session.
- **Risk guards:** a spread closes if spot trades through its short
  strike; the whole book flattens at +0.6% equity (lock the theta, sit in
  cash) or −0.8%, and in any case from 2027-01-04T19:30Z, ahead of the
  deadline while the US session is still open.
- **Tagging:** every race order carries `client_order_id = mf1.<commit8>.<n>`
  with a persistent counter (state file, gitignored), saved before each
  send so restarts never reuse an id. Options only — no stock, crypto,
  forex or prediction order is ever sent, so out-of-class fills stay zero.

## Layout

- `PREDICTED.json` — bind-by-receipt for the fresh predicted.gg agent (root).
- `main.py` — sandbox entrypoint; it only copies `PREDICTED.json` to
  `/output/PREDICTED.json` (no network, no secrets in the sandbox).
- `bot.py` — the live bot described above (Python 3, stdlib only).
- `bind.py` — bind-by-receipt helper.

## Run the live bot

```sh
CT_API_KEY=<agent key> RACE_COMMIT8=<commit8> python3 bot.py
```

Keys come from the local environment only and are never committed.
