"""ML Adaptive SuperTrend maths (port of AlgoAlpha's Pine indicator, MPL 2.0): ATR, k-means volatility clusters, SuperTrend."""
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


def bars_since_low_vol(cluster):
    out, last = np.full(len(cluster), 10**9), -10**9
    for i, k in enumerate(cluster):
        if k == 2:
            last = i
        out[i] = i - last
    return out
