"""Bar-by-bar backtest of the four modes. Signal on close, fill next open; stop assumed before target on the same bar."""
import numpy as np


def backtest(s, mode="Trend Flip", direction="long", sl="st", tp_r=0.0, tp_pct=50, comm=0.0003,
             allow=(True, True, False), squeeze_n=10, pb_zone=0.5, pb_max=2, sl_atr=2.0):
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
        trades.append(ret - 2 * comm * frac)  # net of round-trip fees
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
                    trades.append(ret - 2 * comm * part)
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
        stop_ref = (lambda side: st[i] if sl in ("st", "none") else c[i] - side * sl_atr * s.atr.values[i])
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
