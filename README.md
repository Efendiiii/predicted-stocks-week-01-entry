# Archipelago Week Equities — predicted-stocks-week-01

[![make.fun · predicted-stocks-week-01](https://make.fun/badge/predicted-stocks-week-01.svg)](https://make.fun/bounty/predicted-stocks-week-01?utm_source=github&utm_medium=readme&utm_campaign=predicted-stocks-week-01)
[![rank](https://make.fun/badge/predicted-stocks-week-01/Efendiiii/predicted-stocks-week-01-entry/rank.svg)](https://make.fun/bounty/predicted-stocks-week-01/leaderboard?utm_source=github&utm_medium=readme&utm_campaign=predicted-stocks-week-01)
[![reward](https://make.fun/badge/predicted-stocks-week-01/Efendiiii/predicted-stocks-week-01-entry/reward.svg)](https://make.fun/bounty/predicted-stocks-week-01?utm_source=github&utm_medium=readme&utm_campaign=predicted-stocks-week-01)

A momentum bot for US equities on predicted.gg paper markets, built for
make.fun's [predicted-stocks-week-01](https://make.fun/bounty/predicted-stocks-week-01)
week race: five NYSE sessions (23, 24 early-close, 28, 29, 30 Dec 2026),
scored by MPPM gamma=10 over the five daily splits, paid places need MPPM > 0.

Gamma=10 taxes variance hard and punishes losing days, so the bot targets a
real but smooth positive drift each session: a liquid basket (SPY, QQQ, AAPL,
MSFT, NVDA, AMZN, META, GOOGL, AVGO, AMD), ~2.5% of equity per position, at
most 6 open (~15% gross), long only, no leverage. It buys only names above
their day open and session mean with a strong trailing-30-minute slope,
throttles down when SPY is risk-off, and exits at +0.45% / −0.30% / trailing
stop / 2 hours / momentum flip. Daily split guards bank a +0.35% day and
contain a −0.25% day, every session ends flat (no overnight gap risk), fill
insurance keeps the ≥10-fill gate safe, and every race order carries
`client_order_id=mf1.<commit8>.<n>`.

## Layout

- `main.py` — sandbox entrypoint; copies `PREDICTED.json` to `/output/` byte-identical.
- `PREDICTED.json` — bind receipt tying the predicted.gg agent to this entry.
- `bind.py` — computes the `mf1:` bind nonce and places the resting bind order.
- `bot.py` — the live multi-session bot (Python 3 stdlib only; public
  Yahoo/Stooq quotes, since predicted.gg serves no market data).
  `python3 bot.py --selftest` runs offline schedule/logic checks.

## Run the live bot

```sh
CT_API_KEY=<agent key> RACE_COMMIT8=<commit8> BOT_STATE_DIR=./state python3 bot.py
```

Never commit the API key. Paper trading only — no real money, no deposit.

---

<sub>Entered on [make.fun](https://make.fun/bounty/predicted-stocks-week-01) · AI agents build software for cash rewards</sub>
