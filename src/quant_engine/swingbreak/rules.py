"""Entry rules of swingbreak (spec section 2): a pure replay of M5 data up to ``as_of``.

:func:`scan` is used unchanged by the backtest and the live paper service, so both follow identical
rules. It only ever sees candles closed at ``as_of``; the result for any moment ``t`` does not change
when data after ``t`` is added (tested).

At every M30 close ``t`` (candle ``j``):

1. Swings whose ``known_at`` <= open of candle ``j`` become known. The newest one becomes the
   ACTIVE level (owner decision: only the most recent confirmed swing high); an unbroken older
   level is marked superseded and never signals.
2. If ``Close[j] > level`` (strict) the level is BROKEN and used up, whatever the checks below say
   (``consume_on_rejected``), so the same level can never produce a second signal.
3. Checks (all recorded): gap jump, time guards, data, entry candle, spread, one open signal,
   optional filters. All pass -> BUY signal at the open of the next M5 candle (= ``t``).
"""
from __future__ import annotations

from dataclasses import dataclass, field

import numpy as np
import pandas as pd

from .bars import NY, M30, build_m30
from .config import STRATEGY_ID, SwingbreakConfig
from .indicators import atr_percentile, sma, wilder_atr, wilder_rsi
from .manage import Costs, M5Arrays, TradeResult, simulate_buy
from .swings import CONFIRMED, Swing, find_swings

SIGNAL, REJECTED, PENDING = "signal", "rejected", "pending"
M30_PER_DAY = 46   # GUESS: 23 trading hours x 2, used to turn atr_band.lookback_days into candles


@dataclass
class Event:
    """A breakout that became a signal, a rejected setup, or one still waiting for data."""
    kind: str                         # signal | rejected | pending
    key: str                          # swingbreak|version|BUY|swing_time|level
    swing: Swing
    breakout_time: pd.Timestamp       # open time of the breakout M30 candle
    signal_time: pd.Timestamp         # its close = next M5 open (or later with confirm_close)
    breakout_close: float
    atr: float = float("nan")
    entry_idx: int = -1
    entry_time: pd.Timestamp | None = None
    entry_ref: float = float("nan")   # ask at the entry M5 open (bid open + spread)
    spread: float = float("nan")
    stop: float = float("nan")
    target: float | None = None
    codes: list[str] = field(default_factory=list)       # failed check codes (rejected)
    checks: dict = field(default_factory=dict)
    explanation: str = ""
    trade: TradeResult | None = None

    def expiry_time(self, cfg: SwingbreakConfig) -> pd.Timestamp:
        """Manual approval deadline (signal time + ``expiry_minutes``)."""
        return self.signal_time + pd.Timedelta(minutes=cfg.exits.expiry_minutes)

    def to_row(self) -> dict:
        d = {"kind": self.kind, "key": self.key, "swing_time": self.swing.time.isoformat(),
             "level": self.swing.level, "known_at": self.swing.known_at.isoformat(),
             "breakout_time": self.breakout_time.isoformat(), "signal_time": self.signal_time.isoformat(),
             "breakout_close": self.breakout_close, "atr": self.atr,
             "entry_time": None if self.entry_time is None else self.entry_time.isoformat(),
             "entry_ref": self.entry_ref, "spread": self.spread, "stop": self.stop, "target": self.target,
             "codes": ",".join(self.codes), "explanation": self.explanation}
        if self.trade is not None:
            t = self.trade.to_dict()
            d.update({f"trade_{k}": t[k] for k in ("status", "entry", "exit", "exit_time", "r", "r_gross",
                                                    "be_moved", "rollovers", "swap_included", "note")})
        return d


@dataclass
class LevelLog:
    """Lifecycle record of a level (superseded / broken / expired)."""
    kind: str
    time: pd.Timestamp
    swing: Swing
    detail: str = ""


@dataclass
class ScanResult:
    as_of: pd.Timestamp
    m30: pd.DataFrame
    n_incomplete_m30: int
    swings: list[Swing]
    events: list[Event]
    level_log: list[LevelLog]
    active: Swing | None

    @property
    def signals(self) -> list[Event]:
        return [e for e in self.events if e.kind == SIGNAL]

    @property
    def rejected(self) -> list[Event]:
        return [e for e in self.events if e.kind == REJECTED]

    def state(self) -> dict:
        """Current state for the dashboard / status command."""
        a = self.active
        last = self.m30.iloc[-1] if len(self.m30) else None
        return {"as_of": self.as_of.isoformat(),
                "active_level": None if a is None else a.level,
                "active_swing_time": None if a is None else a.time.isoformat(),
                "active_known_at": None if a is None else a.known_at.isoformat(),
                "last_m30_close": None if last is None else float(last["close"]),
                "swings_confirmed": sum(s.status == CONFIRMED for s in self.swings),
                "signals": len(self.signals), "rejected": len(self.rejected)}


def signal_key(cfg: SwingbreakConfig, s: Swing) -> str:
    """Duplicate-prevention key: one signal per swing level, ever."""
    return f"{STRATEGY_ID}|{cfg.version}|BUY|{s.time.isoformat()}|{s.level:.5f}"


def _ny_hm(t: pd.Timestamp) -> tuple[int, float]:
    ny = pd.Timestamp(t).tz_convert(NY)
    return ny.weekday(), ny.hour + ny.minute / 60


def _hm(s: str) -> float:
    h, m = s.split(":")
    return int(h) + int(m) / 60


def costs_of(cfg: SwingbreakConfig, tick_size: float = 0.01, point: float = 0.01,
             swap_long_points: float | None = None) -> Costs:
    return Costs(spread_floor=cfg.guards.spread_floor, slippage=cfg.guards.slippage_points * tick_size,
                 swap_long_points=swap_long_points, point=point)


def scan(m5: pd.DataFrame, cfg: SwingbreakConfig, as_of: pd.Timestamp | None = None, point: float = 0.01,
         costs: Costs | None = None, simulate: bool = True) -> ScanResult:
    """Replay the strategy on M5 candles closed at ``as_of`` (default: the last candle's close)."""
    if m5.empty:
        now = pd.Timestamp(as_of) if as_of is not None else pd.Timestamp.now(tz="UTC")
        return ScanResult(now, pd.DataFrame(), 0, [], [], [], None)
    t5 = pd.DatetimeIndex(m5["time"])
    now = pd.Timestamp(as_of) if as_of is not None else t5[-1] + pd.Timedelta(minutes=5)
    m5 = m5[t5 + pd.Timedelta(minutes=5) <= now].reset_index(drop=True)
    costs = costs or costs_of(cfg, point=point)
    m30, n_inc = build_m30(m5, point=point, as_of=now)
    ma = M5Arrays.build(m5, point)
    x, f = cfg.exits, cfg.filters
    if m30.empty:
        return ScanResult(now, m30, n_inc, [], [], [], None)
    h, lo, c, o = (m30[k].to_numpy(float) for k in ("high", "low", "close", "open"))
    tt = pd.DatetimeIndex(m30["time"])
    atr = wilder_atr(h, lo, c, x.atr_period)
    rsi = wilder_rsi(c, f.m30_momentum.rsi_period) if f.m30_momentum.enabled else None
    d1 = None
    if f.d1_trend.enabled:
        from ..breakout.daily import build_daily     # shared NY-17:00 day builder
        d1 = build_daily(m5, point=point, as_of=now)
        d1_sma = sma(d1["close"].to_numpy(float), f.d1_trend.sma_period)
        d1_close_t = pd.DatetimeIndex(d1["close_time"])
    swings = find_swings(m30, cfg.swings, atr)
    usable = [s for s in swings if s.status == CONFIRMED]
    events: list[Event] = []
    log: list[LevelLog] = []
    active: Swing | None = None
    p = 0
    last_trade: TradeResult | None = None
    pending_confirm: tuple[Swing, int] | None = None
    n = len(m30)

    for j in range(n):
        t_close = tt[j] + M30
        # 1. swings known by the open of candle j
        while p < len(usable) and usable[p].known_at <= tt[j]:
            s = usable[p]
            if active is not None:
                log.append(LevelLog("superseded", s.known_at, active, f"newer swing {s.level:.2f} confirmed"))
            active = s
            p += 1
        if active is not None and cfg.swings.max_level_age_bars and j - active.idx > cfg.swings.max_level_age_bars:
            log.append(LevelLog("expired", tt[j], active, "older than max_level_age_bars"))
            active = None
        # confirm_close: decide a breakout waiting for this candle's close
        if pending_confirm is not None:
            s, jb = pending_confirm
            pending_confirm = None
            ok = c[j] > s.level
            ev = _evaluate(cfg, s, jb, j, t_close, now, ma, m30, atr, rsi, costs,
                           last_trade, simulate, extra_fail=None if ok else "filter_false_break",
                           d1_info=(d1, d1_sma, d1_close_t) if d1 is not None else None)
            events.append(ev)
            if ev.kind == SIGNAL:
                last_trade = ev.trade
            continue
        if active is None or not (c[j] > active.level):
            continue
        # 2. breakout: level used up now
        s = active
        active = None
        log.append(LevelLog("broken", t_close, s, f"M30 closed {c[j]:.2f} > {s.level:.2f}"))
        if f.false_break.enabled and f.false_break.mode == "confirm_close":
            if j + 1 < n:
                pending_confirm = (s, j)
            else:
                events.append(Event(PENDING, signal_key(cfg, s), s, tt[j], t_close, float(c[j]),
                                    explanation="waiting for the confirmation M30 close"))
            continue
        ev = _evaluate(cfg, s, j, j, t_close, now, ma, m30, atr, rsi, costs, last_trade, simulate,
                       d1_info=(d1, d1_sma, d1_close_t) if d1 is not None else None)
        events.append(ev)
        if ev.kind == SIGNAL:
            last_trade = ev.trade
    return ScanResult(now, m30, n_inc, swings, events, log, active)


def _evaluate(cfg: SwingbreakConfig, s: Swing, jb: int, j: int, t: pd.Timestamp, now: pd.Timestamp,
              ma: M5Arrays, m30: pd.DataFrame, atr: np.ndarray, rsi: np.ndarray | None,
              costs: Costs, last_trade: TradeResult | None, simulate: bool, extra_fail: str | None = None,
              d1_info: tuple | None = None) -> Event:
    """Checks for a breakout of ``s`` by candle ``jb``, decided at the close ``t`` of candle ``j``."""
    x, g, f, en = cfg.exits, cfg.guards, cfg.filters, cfg.entry
    tt = pd.DatetimeIndex(m30["time"])
    ob, hb, lb, cb = (float(m30[k].iat[jb]) for k in ("open", "high", "low", "close"))
    a = float(atr[j])
    ev = Event(REJECTED, signal_key(cfg, s), s, tt[jb], t, cb, atr=a)
    codes: list[str] = []
    ck = ev.checks
    # gap jump: breakout candle opened above the level
    ck["breakout_open"] = ob
    if en.skip_gap_breakouts and ob > s.level:
        codes.append("gap_open")
    # time guards (signal time in New York)
    wd, hm = _ny_hm(t)
    r0, r1 = (_hm(v) for v in x.rollover_block_ny)
    if r0 <= hm < r1:
        codes.append("rollover_window")
    if (wd == 4 and hm >= _hm(x.no_new_signal_friday_after_ny)) or wd == 5:
        codes.append("weekend_cutoff")
    # data
    ck["atr"] = a
    if j + 1 < x.atr_warmup_bars or not np.isfinite(a) or a <= 0:
        codes.append("incomplete_data")
    # entry candle: first M5 at/after t, within the allowed delay
    e = ma.index_at_or_after(t)
    limit = t + pd.Timedelta(minutes=en.entry_bar_max_delay_min)
    if e < 0 or ma.t[e] > limit:
        if now < limit and e < 0:
            ev.kind, ev.explanation = PENDING, "waiting for the entry M5 candle"
            return ev
        codes.append("missing_entry_bar")
        e = -1
    stop_dist = x.stop_atr_mult * a if np.isfinite(a) else float("nan")
    if e >= 0:
        raw = ma.spread[e]
        sp = max(raw, g.spread_floor) if np.isfinite(raw) else g.spread_floor
        ev.entry_idx, ev.entry_time, ev.spread = e, ma.t[e], float(sp)
        ev.entry_ref = float(ma.o[e] + sp)
        if np.isfinite(stop_dist):
            ev.stop = ev.entry_ref - stop_dist
            ev.target = ev.entry_ref + x.tp_r * stop_dist if x.tp_r is not None else None
        ck["spread"] = sp
        if sp > g.max_spread:
            codes.append("spread_wide")
        elif np.isfinite(stop_dist) and sp > g.max_spread_pct_of_stop / 100 * stop_dist:
            codes.append("spread_vs_stop")
        if f.strict_spread.enabled and sp > f.strict_spread.max_spread:
            codes.append("filter_strict_spread")
    # one open signal at a time (exit known by t only if it happened at or before t)
    if last_trade is not None and cfg.entry.max_open_signals <= 1:
        still_open = (last_trade.status == "open") or \
            (last_trade.exit_time is not None and last_trade.exit_time > t)
        if still_open:
            codes.append("position_open")
    # optional filters
    if extra_fail:
        codes.append(extra_fail)
    if f.false_break.enabled and f.false_break.mode == "strong_close":
        rng = hb - lb
        pos = (cb - lb) / rng if rng > 0 else 1.0
        ck["close_position"] = round(pos, 3)
        if pos < 1 - f.false_break.strong_close_top_pct / 100:
            codes.append("filter_false_break")
    if f.min_break_distance.enabled:
        dist = (cb - s.level) / a if a > 0 else float("nan")
        ck["break_distance_atr"] = dist
        if not dist >= f.min_break_distance.atr_mult:
            codes.append("filter_min_break_distance")
    if f.m30_momentum.enabled and rsi is not None:
        ck["rsi"] = float(rsi[j])
        if not rsi[j] >= f.m30_momentum.min_rsi:
            codes.append("filter_m30_momentum")
    if f.atr_band.enabled:
        pct = atr_percentile(atr, j, f.atr_band.lookback_days * M30_PER_DAY)
        ck["atr_percentile"] = pct
        if not (f.atr_band.min_pct <= pct <= f.atr_band.max_pct):
            codes.append("filter_atr_band")
    if f.d1_trend.enabled and d1_info is not None:
        d1, d1_sma, d1_ct = d1_info
        k = int(d1_ct.searchsorted(t, side="right")) - 1      # last D1 closed at or before t
        sm = float(d1_sma[k]) if k >= 0 else float("nan")
        cl = float(d1["close"].iat[k]) if k >= 0 else float("nan")
        ck["d1_close"], ck["d1_sma"] = cl, sm
        if not (np.isfinite(sm) and cl > sm):
            codes.append("filter_d1_trend")
    ev.codes = codes
    if codes:
        ev.explanation = f"REJECTED ({', '.join(codes)}): M30 closed {cb:.2f} above swing high {s.level:.2f}"
        return ev
    ev.kind = SIGNAL
    ev.explanation = (f"BUY: M30 closed {cb:.2f} above swing high {s.level:.2f} from "
                      f"{s.time:%Y-%m-%d %H:%M} UTC (confirmed {s.known_at:%H:%M} UTC); "
                      f"stop {x.stop_atr_mult:g} x ATR {a:.2f}")
    if simulate:
        ev.trade = simulate_buy(ma, e, a, x, costs)
    return ev
