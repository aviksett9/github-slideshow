# ML Adaptive SuperTrend: trading strategies

This turns AlgoAlpha's **Machine Learning Adaptive SuperTrend** indicator into a TradingView strategy you can backtest. The script, `ml_adaptive_supertrend_strategy.pine`, has four strategy modes and shared risk management. It also handles the NSE intraday session.

> For education and research only. This is not investment advice. Past backtest results do not predict future returns. Consult a SEBI-registered advisor before trading.

---

## 1. What the original indicator does

1. **Volatility** is the ATR (default 10 bars).
2. **K-means with 3 clusters** runs over the last 100 ATR values. It finds three typical volatility levels: High (cluster 3), Medium (2) and Low (1). The starting guesses are the 75th, 50th and 25th percentile of the ATR range.
3. Each bar is assigned to the **nearest cluster**. That cluster's *centroid* replaces the raw ATR.
4. A normal **SuperTrend** (factor 3) is drawn with that centroid ATR. The bands therefore widen and narrow in steps as the volatility regime changes, instead of moving with every ATR tick.
5. **▲ / ▼ labels** mark direction changes. The number under each bar is the volatility cluster (1 = Low, 3 = High).

The "ML" part only decides **how wide the bands are**. It does not predict direction. This is still a lagging trend-following tool: it makes money in sustained trends and loses in sideways markets. The strategy modes below try to reduce those sideways losses.

---

## 2. The four strategies

All entries happen on a **confirmed bar close** and fill at the **next bar's open**, so there is no repainting. *Bullish* means price is above the SuperTrend line (`dir = -1`).

### A. Trend Flip (baseline)
| | Rule |
|---|---|
| Long entry | SuperTrend flips bullish (▲) |
| Short entry | SuperTrend flips bearish (▼) (only when direction allows shorts) |
| Exit | Opposite flip, stop loss, or take profit (see Risk Management) |
| Best for | Strongly trending instruments and timeframes |
| Weakness | Many whipsaws in ranges, and every flip is taken |

### B. Volatility Filter
Same as Trend Flip, but a flip is traded only when the **current volatility cluster is allowed**. By default Low and Medium are allowed and High is not.

- **Why:** flips that happen in the high-volatility cluster often come late, after a big candle. Their stops are also the widest, so the risk/reward is poor.
- **Variant:** allow only *High* to trade momentum bursts, for example on news-driven stocks.

### C. Squeeze Breakout
A flip is traded only when the **Low-volatility cluster appeared within the last N bars** (default 10).

- **Idea:** volatility contraction tends to come before expansion. A trend change right after a quiet period is more likely to start a real move than a flip in the middle of chaos.
- Takes fewer trades than A or B, with tighter initial stops (the bands are narrow when volatility is low).

### D. Trend Pullback
This mode **does not trade the flip itself.** While the trend holds, it buys dips back to the SuperTrend line:

| | Rule |
|---|---|
| Long entry | Trend is bullish, the bar's low comes within `zone x cluster ATR` of the SuperTrend line (default 0.5x), the bar closes **above** the line, and it is a green candle |
| Short entry | Mirror image in a bearish trend |
| Limit | At most `N` entries per trend leg (default 2) |
| Exit | Stop just below the SuperTrend line (risk is small), take profit, or a trend flip |
| Best for | Established trends where you missed the flip; gives a tight stop and a high R multiple |

### Filter for all modes: EMA trend filter
Optional. Longs are taken only above the EMA (default 200) and shorts only below it. This cuts counter-trend flips.

---

## 3. Risk management (applies to every mode)

| Setting | Options | Notes |
|---|---|---|
| **Stop loss** | `SuperTrend Trail` (default), `Fixed ATR`, `None (exit on flip)` | The trail sits on the SuperTrend line and only moves in your favour. Fixed ATR is set at entry (default 2x ATR). |
| **Take profit** | R multiple (0 = off) and % to book | R = entry minus initial stop. For example, `2R, 50%` books half at twice the risk and lets the rest trail. |
| **Position sizing** | `% of Equity` or `Risk % per Trade` | Risk mode sizes so that hitting the stop loses about `risk %` of equity. Size automatically shrinks in high-volatility regimes because the stops are wider. |
| **Lot size** | integer | Quantity rounds down to a multiple. Use the exchange lot size for futures. |
| **Intraday mode** | entry window `09:20-14:45`, square-off `15:15` IST | For 5m / 15m / 1h charts. All positions close at square-off. |

**Costs:** the default is 0.03% commission per side plus 1 tick of slippage, which roughly matches intraday equity or futures. **Delivery trades cost more** because STT is 0.1% on both the buy and the sell, so raise commission to about 0.12% per side for swing tests on cash stocks.

**Shorts in India:** overnight shorts are not possible in cash-market delivery. Use `Long & Short` only with intraday mode on, or on futures and options.

---

## 4. Backtest check (Python port)

I ported the indicator logic to Python (`backtest/mlast.py`) and ran it on **daily NSE index data** (NSE bhavcopy).

- **Data window:** Nov 2024 to Nov 2026.
- **Trading window:** after the warm-up (10-bar ATR plus 100-bar training window), 9 May 2025 to 27 Nov 2026, which is 385 bars.
- **Setup:** long-only, 100% of equity, SuperTrend-trail stop, 0.03% per side.

| Mode | Nifty 50: return / PF / max DD | Nifty 50 + TP 2R (50%) | Nifty Bank: return / PF / max DD | Nifty Bank + TP 2R (50%) |
|---|---|---|---|---|
| Buy & hold | +4.9% | | +15.3% | |
| A. Trend Flip | -7.6% / 0.11 / -12.5% | -3.8% / 0.61 | -5.2% / 0.54 / -12.9% | -1.0% / 0.96 |
| B. Volatility Filter | -3.6% / 0.22 / -3.9% | -3.6% / 0.22 | -0.4% / 1.02 / -8.4% | **+4.0% / 1.81** |
| C. Squeeze Breakout | -3.6% / 0.22 / -3.9% | -3.6% / 0.22 | **+2.8% / 2.23 / -5.7%** | +3.1% / 2.31 |
| D. Trend Pullback | +0.4% / 1.83 / -4.3% | **+2.3% / 4.93 / -2.4%** | -2.1% / 0.87 / -11.2% | -1.9% / 0.87 |

What this shows, read with caution:
- **The raw flip strategy lost money** in this choppy, mostly sideways period. Adding shorts (`Long & Short`) made every mode worse on both indices.
- The **volatility filters (B, C) cut max drawdown by about 35-70%** against the raw flip. On Nifty Bank, Squeeze Breakout was positive, and so was Volatility Filter with a take profit.
- A **partial take profit at 2R** helped in 6 of 8 rows and made no difference in the other 2.
- **No mode beat buy & hold** over this window.
- **The sample is tiny.** There were only 11-15 SuperTrend flips per index, so none of these numbers is statistically meaningful. They show that the logic behaves sensibly, not that any mode is profitable.

---

## 5. How to use it in TradingView

1. Open **Pine Editor**, paste `ml_adaptive_supertrend_strategy.pine`, click **Add to chart**.
2. Open **Strategy Tester**, pick a mode, and compare results across modes.
3. Suggested **starting points to test** (not recommendations):
   - *Intraday index futures (NIFTY1!, BANKNIFTY1!) on 15m:* mode B or C, `Long & Short`, intraday mode on, SuperTrend trail, TP 1.5-2R at 50%, risk 0.5-1%, lot size set.
   - *Swing trading cash stocks on 1h or daily:* mode C or D, `Long Only`, EMA 200 filter, risk 1%, TP 2R at 50%, commission about 0.12%.
4. **Validate before trading:**
   - Aim for **at least 100 trades**.
   - Look for a profit factor above about 1.3 **after costs**, and check the result against buy & hold.
   - Split the data: tune on the first 70% and check on the last 30%.
   - Check that results hold when the factor is nudged (2.5 / 3 / 3.5) and the ATR length changes (7 / 10 / 14). A spike at one exact setting usually means overfitting.
5. **Alerts:** create an alert on the strategy with *"Order fills and alert() function calls"*. Trend shifts and volatility-regime changes send messages. Order fills can feed a broker webhook.

---

## 6. Changes and fixes to the original code

- Converted from `indicator()` to `strategy()`. The k-means and SuperTrend maths are unchanged.
- **Cluster-size column fixed:** the original table showed the *Low* cluster's size in the *High* row and vice versa.
- **k-means loop capped at 100 iterations** to avoid a "loop takes too long" runtime error if the centroids never settle exactly.
- **Alerts moved to `alert()`** because `alertcondition()` is meant for indicators. The duplicated "Low Volatility" alert was removed.
- Removed the unused `import TradingView/ta/7`. Moved `ta.atr(7)` out of the per-bar label call so it is computed every bar.
- New display toggles: cluster labels, the table, and stop/target lines.

The original code is © AlgoAlpha under the **Mozilla Public License 2.0**. This modified file keeps that licence and header.

---

## 7. Re-running the Python check

```bash
python3 backtest/mlast.py Nifty_50.csv Nifty_Bank.csv
```

Each CSV needs `date,open,high,low,close` columns with daily rows in ascending date order. The script prints results for every mode, direction (long or both) and exit combination.
