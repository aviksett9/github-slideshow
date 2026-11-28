"""Python port of AlgoAlpha's ML Adaptive SuperTrend + the strategy modes, for sanity-checking.

Fills: signal on bar close -> market fill at next bar open (TradingView default).
Stops/targets: checked intrabar; if both could hit on one bar, the stop is assumed first.
"""
import sys
import numpy as np
import pandas as pd


def rma_atr(df, n):
    h, l, c = df.high.values, df.low.values, df.close.values
    tr = np.empty(len(df))
    tr[0] = h[0] - l[0]
    for i in range(1, len(df)):
        tr[i] = max(h[i] - l[i], abs(h[i] - c[i - 1]), abs(l[i] - c[i - 1]))
    atr = np.full(len(df), np.nan)
    if len(df) >= n:
        atr[n - 1] = tr[:n].mean()
        for i in range(n, len(df)):
            atr[i] = (atr[i - 1] * (n - 1) + tr[i]) / n
    return atr


def kmeans_cluster(vol, N, hv0=0.75, mv0=0.5, lv0=0.25, max_iter=50):
    n = len(vol)
    cluster = np.full(n, -1)
    centroid = np.full(n, np.nan)
    for t in range(n):
        if t < N - 1 or np.isnan(vol[t]) or vol[t] <= 0:
            continue
        win = vol[t - N + 1:t + 1]
        if np.isnan(win).any():
            continue
        lo, hi = win.min(), win.max()
        means = np.array([lo + (hi - lo) * hv0, lo + (hi - lo) * mv0, lo + (hi - lo) * lv0])
        for _ in range(max_iter):
            d = np.abs(win[:, None] - means[None, :])
            new = means.copy()
            for k in range(3):
                others = [j for j in range(3) if j != k]
                mask = (d[:, k] < d[:, others[0]]) & (d[:, k] < d[:, others[1]])  # strict, as in Pine
                if mask.any():
                    new[k] = win[mask].mean()
            if np.allclose(new, means, rtol=0, atol=1e-12):
                break
            means = new
        dist = np.abs(vol[t] - means)
        k = int(np.argmin(dist))  # 0 high, 1 medium, 2 low
        cluster[t], centroid[t] = k, means[k]
    return cluster, centroid


def supertrend(df, factor, atr):
    hl2 = ((df.high + df.low) / 2).values
    c = df.close.values
    n = len(df)
    st = np.full(n, np.nan)
    d = np.zeros(n, dtype=int)
    pu = pl = 0.0
    pst = np.nan
    for i in range(n):
        if np.isnan(atr[i]):
            continue
        up, lo = hl2[i] + factor * atr[i], hl2[i] - factor * atr[i]
        pc = c[i - 1] if i else c[i]
        lo = lo if (lo > pl or pc < pl) else pl
        up = up if (up < pu or pc > pu) else pu
        if i == 0 or np.isnan(atr[i - 1]):
            di = 1
        elif pst == pu:
            di = -1 if c[i] > up else 1
        else:
            di = 1 if c[i] < lo else -1
        st[i] = lo if di == -1 else up
        d[i] = di
        pu, pl, pst = up, lo, st[i]
    return st, d


def signals(df, atr_len=10, fact=3.0, N=100):
    vol = rma_atr(df, atr_len)
    cl, cen = kmeans_cluster(vol, N)
    st, d = supertrend(df, fact, cen)
    out = df.copy()
    out["atr"], out["cluster"], out["centroid"], out["st"], out["dir"] = vol, cl, cen, st, d
    prev = out["dir"].shift(1).fillna(0)
    valid = ~np.isnan(st)
    out["bullFlip"] = valid & (out.dir < 0) & (prev >= 0) & (prev != 0)
    out["bearFlip"] = valid & (out.dir > 0) & (prev <= 0) & (prev != 0)
    return out


def backtest(s, mode="Trend Flip", direction="long", sl="st", tp_r=0.0, tp_pct=50, comm=0.0003,
             allow=(True, True, False), squeeze_n=10, pb_zone=0.5, pb_max=2):
    o, h, l, c = s.open.values, s.high.values, s.low.values, s.close.values
    st, d, cl, cen = s.st.values, s.dir.values, s.cluster.values, s.centroid.values
    bf, sf = s.bullFlip.values, s.bearFlip.values
    n = len(s)
    lowvol_ago = np.full(n, 10**9)
    last = -10**9
    for i in range(n):
        if cl[i] == 2:
            last = i
        lowvol_ago[i] = i - last
    eq = 1.0
    pos, entry_px, stop, tp, frac, risk = 0, 0.0, np.nan, np.nan, 0.0, 0.0
    pending = None  # (side, stop0, risk)
    pb_count = 0
    trades, curve = [], []

    def vol_ok(i):
        return (cl[i] == 2 and allow[0]) or (cl[i] == 1 and allow[1]) or (cl[i] == 0 and allow[2])

    def close_pos(px, why):
        nonlocal eq, pos, frac
        ret = pos * (px / entry_px - 1) * frac
        eq *= (1 + ret) * (1 - comm * frac)
        trades.append(ret)
        pos, frac = 0, 0.0

    for i in range(n):
        # 1) fill pending order at this bar's open
        if pending is not None:
            side, stop0, r = pending
            if pos != 0 and pos != side:
                close_pos(o[i], "rev")
            if pos == 0:
                pos, entry_px, frac = side, o[i], 1.0
                eq *= (1 - comm)
                risk = r
                stop = stop0
                tp = entry_px + side * tp_r * r if tp_r > 0 else np.nan
            pending = None
        # 2) intrabar stop / take-profit
        if pos != 0:
            if sl != "none" and not np.isnan(stop):
                hit = (pos > 0 and l[i] <= stop) or (pos < 0 and h[i] >= stop)
                if hit:
                    px = min(o[i], stop) if pos > 0 else max(o[i], stop)
                    close_pos(px, "sl")
            if pos != 0 and not np.isnan(tp):
                hit = (pos > 0 and h[i] >= tp) or (pos < 0 and l[i] <= tp)
                if hit:
                    px = max(o[i], tp) if pos > 0 else min(o[i], tp)
                    part = tp_pct / 100 * frac
                    ret = pos * (px / entry_px - 1) * part
                    eq *= (1 + ret) * (1 - comm * part)
                    trades.append(ret)
                    frac -= part
                    tp = np.nan
                    if frac <= 1e-9:
                        pos, frac = 0, 0.0
        curve.append(eq * (1 + (pos * (c[i] / entry_px - 1) * frac if pos else 0)))
        if np.isnan(st[i]):
            continue
        # 3) bar-close logic
        if bf[i] or sf[i]:
            pb_count = 0
        if mode == "Trend Flip":
            L, S = bf[i], sf[i]
        elif mode == "Volatility Filter":
            L, S = bf[i] and vol_ok(i), sf[i] and vol_ok(i)
        elif mode == "Squeeze Breakout":
            L, S = bf[i] and lowvol_ago[i] <= squeeze_n, sf[i] and lowvol_ago[i] <= squeeze_n
        else:  # Trend Pullback
            z = pb_zone * cen[i]
            L = d[i] < 0 and not bf[i] and l[i] <= st[i] + z and c[i] > st[i] and c[i] > o[i] and pb_count < pb_max and pos == 0
            S = d[i] > 0 and not sf[i] and h[i] >= st[i] - z and c[i] < st[i] and c[i] < o[i] and pb_count < pb_max and pos == 0
        if direction == "long":
            S = False
        if direction == "short":
            L = False
        stop_ref = (lambda side: st[i] if sl in ("st", "none") else c[i] - side * 2.0 * s.atr.values[i])
        if L and pos <= 0:
            s0 = stop_ref(1)
            pending = (1, s0, max(c[i] - s0, 1e-9))
            if mode == "Trend Pullback":
                pb_count += 1
        elif S and pos >= 0:
            s0 = stop_ref(-1)
            pending = (-1, s0, max(s0 - c[i], 1e-9))
            if mode == "Trend Pullback":
                pb_count += 1
        # exit on opposite flip when not reversing (strategy.close -> fills at next open)
        reversing = pending is not None and pending[0] == -pos
        flip_exit = not reversing and ((pos > 0 and sf[i]) or (pos < 0 and bf[i]))
        # trailing stop update for next bar
        if sl == "st" and pos != 0:
            stop = st[i] if (pos > 0 and d[i] < 0) or (pos < 0 and d[i] > 0) else stop
        if flip_exit and i + 1 < n:
            close_pos(o[i + 1], "flip")
    tr = np.array(trades)
    curve = np.array(curve)
    dd = (curve / np.maximum.accumulate(curve) - 1).min() if len(curve) else 0
    wins, losses = tr[tr > 0], tr[tr <= 0]
    pf = wins.sum() / -losses.sum() if losses.sum() < 0 else np.inf
    return dict(ret_pct=(eq - 1) * 100, trades=len(tr), win_pct=(len(wins) / len(tr) * 100) if len(tr) else 0,
                pf=pf, max_dd_pct=dd * 100)


if __name__ == "__main__":
    for path in sys.argv[1:]:
        df = pd.read_csv(path)
        s = signals(df)
        name = path.rsplit("/", 1)[-1].replace("_tail.csv", "")
        start = s.st.first_valid_index()
        bh = (s.close.iloc[-1] / s.open.iloc[start + 1] - 1) * 100
        print(f"\n=== {name}: {s.date.iloc[start]} -> {s.date.iloc[-1]} ({len(s) - start} bars tested), buy&hold {bh:+.1f}%")
        print("cluster share (0=High,1=Med,2=Low):", s.cluster[s.cluster >= 0].value_counts(normalize=True).round(2).to_dict())
        print("flips: bull", int(s.bullFlip.sum()), "bear", int(s.bearFlip.sum()))
        rows = []
        for mode in ["Trend Flip", "Volatility Filter", "Squeeze Breakout", "Trend Pullback"]:
            for direction in ["long", "both"]:
                for sl, tp in [("st", 0.0), ("st", 2.0), ("none", 0.0)]:
                    r = backtest(s, mode, direction, sl, tp)
                    rows.append(dict(mode=mode, dir=direction, stop=sl, tpR=tp, **r))
        print(pd.DataFrame(rows).round(2).to_string(index=False))
