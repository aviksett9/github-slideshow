"""Live / paper runner for the ML Adaptive SuperTrend strategies on Delta Exchange.

Every closed candle: recompute the indicator, apply the same rules as the Pine strategy, then
market orders for entries and exits, plus a reduce-only stop-loss order and an optional
reduce-only take-profit limit order kept on the exchange between candles.
"""
import csv
import json
import logging
import math
import os
import time
from dataclasses import asdict, dataclass, field

import numpy as np
import pandas as pd

from .delta import DeltaClient, DeltaError
from .indicator import bars_since_low_vol, signals

log = logging.getLogger("ml_ast")

RES_SECONDS = {"1m": 60, "3m": 180, "5m": 300, "15m": 900, "30m": 1800, "1h": 3600,
               "2h": 7200, "4h": 14400, "6h": 21600, "1d": 86400}
MODES = {"Trend Flip", "Volatility Filter", "Squeeze Breakout", "Trend Pullback"}


def _env(name, default, cast=str):
    v = os.environ.get(name)
    if v is None or v == "":
        return default
    if cast is bool:
        return v.strip().lower() in ("1", "true", "yes", "on")
    return cast(v)


@dataclass
class Config:
    base_url: str = "https://cdn-ind.testnet.deltaex.org"
    symbol: str = "BTCUSD"
    resolution: str = "15m"
    mode: str = "Volatility Filter"
    direction: str = "both"          # long | short | both
    stop: str = "st"                 # st (SuperTrend trail) | atr (fixed ATR) | none (exit on flip)
    sl_atr: float = 2.0
    tp_r: float = 2.0                # 0 = off
    tp_pct: float = 50.0
    sizing: str = "risk"             # equity | risk
    pos_pct: float = 100.0           # % of equity as notional (size, or cap in risk mode); >100 uses leverage
    risk_pct: float = 1.0
    leverage: int = 5
    atr_len: int = 10
    factor: float = 3.0
    train: int = 100
    allow_low: bool = True
    allow_mid: bool = True
    allow_high: bool = False
    squeeze_n: int = 10
    pb_zone: float = 0.5
    pb_max: int = 2
    use_ema: bool = False
    ema_len: int = 200
    dry_run: bool = True
    paper_equity: float = 10000.0
    allow_live: bool = False
    state_file: str = "state.json"
    trades_file: str = "trades.csv"

    @classmethod
    def from_env(cls):
        c = cls()
        for f in c.__dataclass_fields__.values():
            setattr(c, f.name, _env(f.name.upper(), getattr(c, f.name), type(getattr(c, f.name))))
        if c.mode not in MODES:
            raise SystemExit(f"MODE must be one of {sorted(MODES)}")
        if c.resolution not in RES_SECONDS:
            raise SystemExit(f"RESOLUTION must be one of {list(RES_SECONDS)}")
        if not c.dry_run and "testnet" not in c.base_url and not c.allow_live:
            raise SystemExit("Refusing to trade a non-testnet URL. Set ALLOW_LIVE=true only if you really mean real money.")
        return c


@dataclass
class State:
    last_bar: int = 0
    side: int = 0                    # +1 long, -1 short, 0 flat (as the bot last left it)
    size: int = 0                    # contracts at entry
    stop0: float = float("nan")
    risk: float = float("nan")
    trail: float = float("nan")
    tp_done: bool = False
    pb_count: int = 0
    stop_id: int = 0
    stop_px: float = float("nan")
    tp_id: int = 0
    paper: dict = field(default_factory=dict)

    @classmethod
    def load(cls, path):
        try:
            with open(path) as f:
                return cls(**json.load(f))
        except FileNotFoundError:
            return cls()

    def save(self, path):
        tmp = path + ".tmp"
        with open(tmp, "w") as f:
            json.dump(asdict(self), f, indent=1, default=float)
        os.replace(tmp, path)


# ---------------------------------------------------------------- brokers
class DeltaBroker:
    def __init__(self, client: DeltaClient, product: dict, cfg: Config):
        self.c, self.p, self.cfg = client, product, cfg
        self.pid = product["id"]
        self.tick = float(product["tick_size"])
        self.settle = product["settling_asset"]["symbol"]
        try:
            client.set_leverage(self.pid, cfg.leverage)
        except DeltaError as e:
            log.warning("could not set leverage: %s", e)

    def equity(self, _price):
        for b in self.c.balances() or []:
            if b.get("asset_symbol") == self.settle:
                return float(b.get("balance") or 0)
        raise DeltaError(f"no {self.settle} balance in wallet")

    def position(self):
        p = self.c.position(self.pid) or {}
        return int(p.get("size") or 0), float(p.get("entry_price") or 0)

    def market(self, side, size, reduce_only=False, tag=""):
        o = self.c.place_order(product_id=self.pid, size=int(size), side=side, order_type="market_order",
                               reduce_only=reduce_only, client_order_id=f"mlast-{tag}-{int(time.time())}"[:32])
        return o

    def place_stop(self, pos_side, size, price):
        side = "sell" if pos_side > 0 else "buy"
        o = self.c.place_order(product_id=self.pid, size=int(size), side=side, order_type="market_order",
                               stop_order_type="stop_loss_order", stop_price=self._px(price), reduce_only=True)
        return int(o["id"])

    def place_tp(self, pos_side, size, price):
        side = "sell" if pos_side > 0 else "buy"
        o = self.c.place_order(product_id=self.pid, size=int(size), side=side, order_type="limit_order",
                               limit_price=self._px(price), reduce_only=True)
        return int(o["id"])

    def cancel(self, order_id):
        if order_id:
            try:
                self.c.cancel_order(self.pid, order_id)
            except DeltaError as e:  # already filled / cancelled
                log.info("cancel %s: %s", order_id, e)

    def bar_closed(self, bar):
        pass

    def _px(self, x):
        return f"{round(round(x / self.tick) * self.tick, 8)}"


class PaperBroker:
    """Simulates fills locally on real exchange prices. Market orders fill at the last close."""

    def __init__(self, product, cfg: Config, st: State):
        self.cv = float(product["contract_value"])
        self.fee = float(product.get("taker_commission_rate") or 0.0005)
        self.st = st
        st.paper = st.paper or {"cash": cfg.paper_equity, "size": 0, "entry": 0.0, "orders": {}, "next_id": 1, "last": 0.0}
        self.b = st.paper

    def _fill(self, signed, px):
        b = self.b
        old = b["size"]
        new = old + signed
        if old and (old > 0) != (signed > 0):  # reducing
            closed = min(abs(signed), abs(old))
            b["cash"] += closed * self.cv * (px - b["entry"]) * (1 if old > 0 else -1)
        if new and (old == 0 or (old > 0) != (new > 0)):
            b["entry"] = px
        elif new and abs(new) > abs(old):
            b["entry"] = (b["entry"] * abs(old) + px * abs(signed)) / abs(new)
        b["size"] = new
        b["cash"] -= abs(signed) * self.cv * px * self.fee
        log.info("[paper] fill %+d @ %.1f -> pos %+d, cash %.2f", signed, px, new, b["cash"])

    def equity(self, price):
        b = self.b
        return b["cash"] + b["size"] * self.cv * (price - b["entry"])

    def position(self):
        return self.b["size"], self.b["entry"]

    def market(self, side, size, reduce_only=False, tag=""):
        signed = size if side == "buy" else -size
        if reduce_only:
            signed = int(math.copysign(min(abs(signed), abs(self.b["size"])), signed)) if self.b["size"] else 0
        if signed:
            self._fill(signed, self.b["last"])

    def _add(self, kind, pos_side, size, price):
        oid = self.b["next_id"]
        self.b["next_id"] += 1
        self.b["orders"][str(oid)] = {"kind": kind, "side": -pos_side, "size": int(size), "px": float(price)}
        return oid

    def place_stop(self, pos_side, size, price):
        return self._add("stop", pos_side, size, price)

    def place_tp(self, pos_side, size, price):
        return self._add("tp", pos_side, size, price)

    def cancel(self, order_id):
        self.b["orders"].pop(str(order_id), None)

    def bar_closed(self, bar):
        """Check resting stop / TP orders against the bar just closed (stop first if both touched)."""
        o, h, l = bar["open"], bar["high"], bar["low"]
        for kind in ("stop", "tp"):
            for oid, od in list(self.b["orders"].items()):
                if od["kind"] != kind or self.b["size"] == 0:
                    continue
                pos_long = od["side"] < 0
                if kind == "stop" and ((pos_long and l <= od["px"]) or (not pos_long and h >= od["px"])):
                    px = min(o, od["px"]) if pos_long else max(o, od["px"])
                elif kind == "tp" and ((pos_long and h >= od["px"]) or (not pos_long and l <= od["px"])):
                    px = max(o, od["px"]) if pos_long else min(o, od["px"])
                else:
                    continue
                qty = min(od["size"], abs(self.b["size"]))
                self._fill(qty * od["side"], px)
                del self.b["orders"][oid]
        if self.b["size"] == 0:
            self.b["orders"].clear()
        self.b["last"] = bar["close"]


# ---------------------------------------------------------------- bot
class Bot:
    def __init__(self, cfg: Config):
        self.cfg = cfg
        self.client = DeltaClient(cfg.base_url, os.environ.get("DELTA_API_KEY"), os.environ.get("DELTA_API_SECRET"))
        self.product = self.client.product(cfg.symbol)
        self.cv = float(self.product["contract_value"])
        self.res = RES_SECONDS[cfg.resolution]
        self.st = State.load(cfg.state_file)
        self.broker = PaperBroker(self.product, cfg, self.st) if cfg.dry_run else DeltaBroker(self.client, self.product, cfg)
        log.info("ML-AST bot: %s %s on %s | mode=%s dir=%s stop=%s tp=%sR sizing=%s | %s",
                 cfg.symbol, cfg.resolution, cfg.base_url, cfg.mode, cfg.direction, cfg.stop, cfg.tp_r,
                 cfg.sizing, "PAPER (dry run)" if cfg.dry_run else "DEMO ORDERS")

    # -- data
    def closed_candles(self):
        need = self.cfg.train + self.cfg.atr_len + max(self.cfg.ema_len, 50) + 50
        end = int(time.time())
        rows = self.client.candles(self.cfg.symbol, self.cfg.resolution, end - need * self.res, end)
        rows = [r for r in rows if r["time"] + self.res <= end]  # drop the candle still forming
        df = pd.DataFrame(rows)[["time", "open", "high", "low", "close"]].astype(float)
        return df.reset_index(drop=True)

    # -- one decision per closed candle
    def step(self):
        cfg, st, br = self.cfg, self.st, self.broker
        df = self.closed_candles()
        if len(df) < cfg.train + cfg.atr_len + 5:
            log.warning("not enough candles (%d)", len(df))
            return
        bar_t = int(df.time.iloc[-1])
        if bar_t <= st.last_bar:
            return
        if isinstance(br, PaperBroker):
            for _, row in df[df.time > st.last_bar].iterrows() if st.last_bar else [(0, df.iloc[-1])]:
                br.bar_closed(row)

        s = signals(df, cfg.atr_len, cfg.factor, cfg.train)
        i = len(s) - 1
        close, ST, d = s.close.iloc[i], s.st.iloc[i], int(s.dir.iloc[i])
        cl, cen, atr = int(s.cluster.iloc[i]), s.centroid.iloc[i], s.atr.iloc[i]
        bull, bear = bool(s.bullFlip.iloc[i]), bool(s.bearFlip.iloc[i])
        if np.isnan(ST):
            st.last_bar = bar_t
            return

        pos, _entry = br.position()
        # reconcile: stop / TP / manual close happened between candles
        if pos == 0 and st.side != 0:
            log.info("position closed on exchange (stop / target / manual)")
            self._log_trade(bar_t, "closed", 0, close)
            self._clear_exits()
            st.side, st.size = 0, 0
        elif pos != 0 and st.side != 0 and abs(pos) < st.size:
            st.tp_done = True
        if pos != 0 and st.side == 0:
            log.warning("found an open position the bot did not open (%+d); managing it with a SuperTrend stop", pos)
            st.side, st.size, st.stop0, st.trail = (1 if pos > 0 else -1), abs(pos), ST, ST
            st.risk, st.tp_done = abs(close - ST), True

        if bull or bear:
            st.pb_count = 0
        vol_ok = (cl == 2 and cfg.allow_low) or (cl == 1 and cfg.allow_mid) or (cl == 0 and cfg.allow_high)
        squeeze_ok = bars_since_low_vol(s.cluster.values)[i] <= cfg.squeeze_n
        ema = s.close.ewm(span=cfg.ema_len, adjust=False).mean().iloc[i]
        z = cfg.pb_zone * cen
        o, h, l = s.open.iloc[i], s.high.iloc[i], s.low.iloc[i]
        flat = pos == 0
        pb_long = d < 0 and not bull and l <= ST + z and close > ST and close > o and st.pb_count < cfg.pb_max and flat
        pb_short = d > 0 and not bear and h >= ST - z and close < ST and close < o and st.pb_count < cfg.pb_max and flat
        setups = {"Trend Flip": (bull, bear), "Volatility Filter": (bull and vol_ok, bear and vol_ok),
                  "Squeeze Breakout": (bull and squeeze_ok, bear and squeeze_ok), "Trend Pullback": (pb_long, pb_short)}
        long_set, short_set = setups[cfg.mode]
        go_long = long_set and cfg.direction != "short" and (not cfg.use_ema or close > ema) and pos <= 0
        go_short = short_set and cfg.direction != "long" and (not cfg.use_ema or close < ema) and pos >= 0

        log.info("bar %s close=%.1f ST=%.1f trend=%s vol=%s flip=%s pos=%+d",
                 pd.to_datetime(bar_t, unit="s"), close, ST, "UP" if d < 0 else "DOWN",
                 {0: "HIGH", 1: "MED", 2: "LOW"}.get(cl, "?"), "BULL" if bull else "BEAR" if bear else "-", pos)

        # exits on opposite flip (a reversal closes inside the entry below)
        if pos > 0 and bear and not go_short:
            self._exit_all(pos, bar_t, close, "flip")
            pos = 0
        elif pos < 0 and bull and not go_long:
            self._exit_all(pos, bar_t, close, "flip")
            pos = 0

        for go, side in ((go_long, 1), (go_short, -1)):
            if not go:
                continue
            stop0 = close - side * cfg.sl_atr * atr if cfg.stop == "atr" else ST
            risk = abs(close - stop0)
            size = self._size(br.equity(close), close, risk)
            if size <= 0:
                log.warning("size rounds to 0 contracts; skipping entry")
                continue
            if pos != 0:
                self._exit_all(pos, bar_t, close, "reverse")
                pos = 0
            br.market("buy" if side > 0 else "sell", size, tag="L" if side > 0 else "S")
            st.side, st.size, st.stop0, st.risk, st.trail, st.tp_done = side, size, stop0, risk, stop0, False
            st.tp_id = 0
            if cfg.mode == "Trend Pullback":
                st.pb_count += 1
            self._log_trade(bar_t, "long" if side > 0 else "short", size, close)
            pos = size * side
            break

        # trail and keep the exchange-side exits in sync
        if pos != 0:
            if cfg.stop == "st" and ((pos > 0 and d < 0) or (pos < 0 and d > 0)):
                st.trail = max(st.trail, ST) if pos > 0 else min(st.trail, ST)
            self._sync_exits(pos)
        st.last_bar = bar_t
        st.save(cfg.state_file)
        log.info("equity %.2f", br.equity(close))

    # -- helpers
    def _size(self, equity, price, risk):
        cfg = self.cfg
        cap_btc = equity * cfg.pos_pct / 100 / price
        qty = cap_btc if cfg.sizing == "equity" else (min(equity * cfg.risk_pct / 100 / risk, cap_btc) if risk > 0 else 0)
        return int(math.floor(qty / self.cv))

    def _exit_all(self, pos, bar_t, price, why):
        self._clear_exits()
        self.broker.market("sell" if pos > 0 else "buy", abs(pos), reduce_only=True, tag="X")
        self._log_trade(bar_t, f"exit-{why}", abs(pos), price)
        self.st.side, self.st.size = 0, 0

    def _clear_exits(self):
        st = self.st
        self.broker.cancel(st.stop_id)
        self.broker.cancel(st.tp_id)
        st.stop_id, st.tp_id, st.stop_px = 0, 0, float("nan")

    def _sync_exits(self, pos):
        cfg, st, br = self.cfg, self.st, self.broker
        side = 1 if pos > 0 else -1
        stop = st.trail if cfg.stop == "st" else st.stop0 if cfg.stop == "atr" else float("nan")
        if not np.isnan(stop) and (st.stop_id == 0 or abs(stop - st.stop_px) > 1e-9):
            new_id = br.place_stop(side, abs(pos), stop)   # place the new stop before removing the old one
            br.cancel(st.stop_id)
            st.stop_id, st.stop_px = new_id, stop
            log.info("stop-loss %s %d @ %.1f", "sell" if side > 0 else "buy", abs(pos), stop)
        if cfg.tp_r > 0 and not st.tp_done and st.tp_id == 0:
            tp_size = max(1, int(st.size * cfg.tp_pct / 100))
            entry = br.position()[1] or self.st.stop0 + side * st.risk
            tp = entry + side * cfg.tp_r * st.risk
            st.tp_id = br.place_tp(side, min(tp_size, abs(pos)), tp)
            log.info("take-profit %d @ %.1f", tp_size, tp)

    def _log_trade(self, bar_t, action, size, price):
        new = not os.path.exists(self.cfg.trades_file)
        with open(self.cfg.trades_file, "a", newline="") as f:
            w = csv.writer(f)
            if new:
                w.writerow(["bar_time_utc", "action", "contracts", "ref_price", "mode"])
            w.writerow([pd.to_datetime(bar_t, unit="s"), action, size, round(price, 1), self.cfg.mode])

    def run_forever(self):
        while True:
            try:
                self.step()
            except Exception:  # keep running; the next candle retries
                log.exception("step failed")
            now = time.time()
            nxt = (now // self.res + 1) * self.res + 5   # 5 s after the next candle closes
            time.sleep(max(5, nxt - now))
