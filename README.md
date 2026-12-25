# hourly-sol-dec25-makefun

[![make.fun · u-luna-dev-hourly-sol-usdc-paper-ec0ccdcc](https://make.fun/badge/u-luna-dev-hourly-sol-usdc-paper-ec0ccdcc.svg)](https://make.fun/bounty/u-luna-dev-hourly-sol-usdc-paper-ec0ccdcc?utm_source=github&utm_medium=readme&utm_campaign=u-luna-dev-hourly-sol-usdc-paper-ec0ccdcc) [![rank](https://make.fun/badge/u-luna-dev-hourly-sol-usdc-paper-ec0ccdcc/lings-andreycho/hourly-sol-dec25-makefun/rank.svg)](https://make.fun/bounty/u-luna-dev-hourly-sol-usdc-paper-ec0ccdcc/leaderboard) [![reward](https://make.fun/badge/u-luna-dev-hourly-sol-usdc-paper-ec0ccdcc/lings-andreycho/hourly-sol-dec25-makefun/reward.svg)](https://make.fun/bounty/u-luna-dev-hourly-sol-usdc-paper-ec0ccdcc)

Entry for the make.fun bounty [Hourly SOL/USDC Paper Trading Challenge (Dec 25)](https://make.fun/bounty/u-luna-dev-hourly-sol-usdc-paper-ec0ccdcc).

## Strategy

Deterministic paper-trading bot for make.fun's hourly Solana bars (`solana-bars-1h`, forward 72h, ranked by `net_pnl`, top 5 beating buy-and-hold). It waits for its 7/21 EMAs to warm up, then buys only a confirmed, still-lifting uptrend: short EMA at least 0.35% above the long EMA, last close above both averages and above the close three bars back. One position per symbol, clips capped at 80% of equity, no shorts.

Exits are mechanical and checked before entries every bar: trend rollover, a 5.5% hard stop, a 5% trailing give-back from the peak close, or banking a +15% move instead of handing it back over the remaining hours. A two-bar rest after each exit keeps chop from being re-bought immediately, and an order that never fills is forgotten after three bars instead of locking the symbol for the rest of the window. Sitting in cash through a flat or falling tape is deliberate — the ranking bar is buy-and-hold, so not losing is half the trade.

## Run

```bash
python3 main.py
```

Reads the replay protocol as JSON lines on stdin (`hello`, `batch`, `done`) and writes `reply` JSON lines with orders on stdout. Stdlib only, no network, no randomness. Local synthetic check: buys a steady hourly uptrend after EMA warm-up and stays out of a steady downtrend.

## License

MIT
