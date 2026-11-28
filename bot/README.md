# ML Adaptive SuperTrend bot: Delta Exchange (BTC, demo)

This is a Python version of the four strategies in [`strategies/ml-adaptive-supertrend`](../strategies/ml-adaptive-supertrend/README.md). It runs 24/7 on a Linux server and trades the **BTCUSD perpetual** on Delta Exchange India's **demo (testnet)** account.

> For education and testing only. This is not investment advice. Crypto futures with leverage can lose more than you expect.

## How it works

- Once per closed candle (default **1h**), the bot:
  1. downloads candles;
  2. recomputes the indicator (ATR, then 3-cluster k-means, then SuperTrend);
  3. applies the selected mode's rules, which are the same as the Pine strategy.
- **Entries and exits** are market orders.
- **A reduce-only stop-loss order stays on the exchange** between candles. With the SuperTrend trail it moves each candle and only ever moves in your favour.
  - When the bot moves the stop, it places the new one before cancelling the old one, so the position is always covered.
- An optional **reduce-only take-profit** limit order can be added (`TP_R`).
- **Position size:**
  - `SIZING=risk`: hitting the stop loses about `RISK_PCT` of the wallet.
  - `SIZING=equity`: the position is `POS_PCT`% of the wallet.
  - Either way the size is converted to whole contracts (1 contract = 0.001 BTC).
- **Saved state:** `state.json` keeps state across restarts. `trades.csv` logs every action.
- **Restarts and outside changes:** if the stop fills or you close the position by hand, the bot notices on the next candle and resets. If it finds a position it didn't open, it puts a SuperTrend stop on it.
- **Safety:**
  - `DRY_RUN=true` (paper trading on real demo prices) is the default.
  - Real orders go out only if you set `DRY_RUN=false`.
  - The bot refuses any non-testnet URL unless you also set `ALLOW_LIVE=true`.

## One-year BTC backtest (Delta BTCUSD, Nov 2025 to Nov 2026, 0.05% fee per side, SuperTrend-trail stop)

Buy & hold over this period: **-34%**.

| Timeframe | Best result | Notes |
|---|---|---|
| 15m | all modes -24% to -35% | ~250-800 trades; fees wipe out any edge |
| **1h** | **Volatility Filter, long only: +8.0%** (65 trades, PF 1.22, max DD -16%) | Squeeze Breakout, long and short: +3.1%. Trend Flip: -11% to -20% |
| 4h | Squeeze Breakout, long and short: +6.1% (36 trades, PF 1.20, max DD -18%) | most other modes negative |
| any | Trend Pullback: -11% to -30% | does not suit BTC with these settings |

A 2R take profit made most of the good rows worse on BTC, so it is off by default (`TP_R=0`). Picking the best row out of 48 tested is itself a kind of overfitting. Treat the demo run as the real test.

Re-run the backtest: `python3 backtest_btc.py --resolution 1h --days 365`

## Install on your server (Ubuntu, as root)

```bash
curl -fsSL https://raw.githubusercontent.com/aviksett9/github-slideshow/claude/upbeat-brahmagupta-vy5f49/bot/deploy/install.sh | bash
```

This creates a `mlast` system user and installs to `/opt/ml-ast-bot`. It also starts the `ml-ast-bot` service in **paper mode**. Running the same command again updates the bot.

### Switch to demo orders

1. Create API keys at **demo.delta.exchange**, under Account, then API Keys:
   - permission: **Trading** only, no withdrawals;
   - whitelist your server's IP.
2. Edit the config: `nano /opt/ml-ast-bot/.env`
   - set `DELTA_API_KEY=...` and `DELTA_API_SECRET=...`
   - change `DRY_RUN=true` to `DRY_RUN=false`
3. Restart and watch the log:
   ```bash
   systemctl restart ml-ast-bot
   ```
   ```bash
   journalctl -u ml-ast-bot -f
   ```
   On the first candle it should log your wallet `equity` with no errors.

Other useful commands:
- stop: `systemctl stop ml-ast-bot`
- trade log: `cat /opt/ml-ast-bot/data/trades.csv`
- reset the paper account or bot state: `rm /opt/ml-ast-bot/data/state.json`

When switching from paper to demo, delete `state.json` once, so the paper position isn't carried over.

## Settings

All settings live in `.env`. See [`.env.example`](.env.example) for the full list with comments. The main ones are `RESOLUTION`, `MODE`, `DIRECTION`, `STOP`, `TP_R`, `SIZING`, `RISK_PCT` and `LEVERAGE`.
