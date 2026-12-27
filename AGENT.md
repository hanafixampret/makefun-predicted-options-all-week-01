# AGENT.md — Cakra Theta Desk (predicted-options-all-week-01)

- Sandbox entrypoint (`main.py`) only copies `PREDICTED.json` to `/output/`.
  No secrets in the repo; the live bot reads `CT_API_KEY` + `RACE_COMMIT8`
  from env.
- Live bot: `bot.py` — defined-risk short-vol credit spreads (iron-condor
  shape) on Deribit BTC/ETH USDC options expiring 8 Jan 2027 (24/7) and
  SPY listed options expiring 15 Jan 2027 (NYSE regular session only).
  Short strikes ~11–13% (crypto) / 5.5% (SPY) from spot at entry, long
  wings cap every spread, wings bought before shorts are sold, crypto
  legs only while the Deribit spread is ≤9.5% of mid, breach stops per
  spread, whole-book flatten at +0.6% / −0.8% equity or
  2027-01-04T19:30Z. Orders tagged `mf1.<commit8>.<n>`, persistent seq
  in a gitignored state file, saved before each send.
- Bind: `PREDICTED.json` at root holds `{handle, order, receipt}` for the
  fresh agent; the resting bind order carries the deterministic
  `mf1:<base32>` nonce.
- Gates to keep: avatar + logical display name set, ≥10 option window
  fills including at least one US listed option, ≥80% tagged orders,
  zero out-of-class fills, no liquidation.
