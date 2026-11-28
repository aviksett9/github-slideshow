"""Backtest all four modes on Delta Exchange BTCUSD candles (public data, no keys needed).

    python3 backtest_btc.py --resolution 1h --days 365
"""
import argparse
import time

import pandas as pd

from ml_ast.backtest import backtest
from ml_ast.delta import DeltaClient
from ml_ast.indicator import signals
from ml_ast.live import RES_SECONDS

ap = argparse.ArgumentParser()
ap.add_argument("--base-url", default="https://api.india.delta.exchange")
ap.add_argument("--symbol", default="BTCUSD")
ap.add_argument("--resolution", default="1h")
ap.add_argument("--days", type=int, default=365)
ap.add_argument("--fee", type=float, default=0.0005, help="per side, incl. slippage allowance")
ap.add_argument("--csv", help="also save candles here")
a = ap.parse_args()

c = DeltaClient(a.base_url)
res = RES_SECONDS[a.resolution]
end = int(time.time()) // res * res
start = end - a.days * 86400
rows, t = [], start
while t < end:
    chunk_end = min(end, t + 1900 * res)
    rows += c.candles(a.symbol, a.resolution, t, chunk_end)
    t = chunk_end
df = pd.DataFrame(rows).drop_duplicates("time").sort_values("time")
df = df[df.time + res <= time.time()].reset_index(drop=True)
df["date"] = pd.to_datetime(df.time, unit="s")
if a.csv:
    df.to_csv(a.csv, index=False)

s = signals(df)
k = s.st.first_valid_index()
bh = (s.close.iloc[-1] / s.open.iloc[k + 1] - 1) * 100
print(f"{a.symbol} {a.resolution}: {s.date.iloc[k]} -> {s.date.iloc[-1]}, {len(s) - k} bars, "
      f"flips {int(s.bullFlip.sum() + s.bearFlip.sum())}, buy&hold {bh:+.1f}%, fee {a.fee:.4%}/side")
out = []
for mode in ["Trend Flip", "Volatility Filter", "Squeeze Breakout", "Trend Pullback"]:
    for direction in ["long", "both"]:
        for sl, tp in [("st", 0.0), ("st", 2.0)]:
            r = backtest(s, mode, direction, sl, tp, comm=a.fee)
            out.append(dict(mode=mode, dir=direction, stop=sl, tpR=tp, **r))
print(pd.DataFrame(out).round(2).to_string(index=False))
