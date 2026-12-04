"""Trade management of one swingbreak BUY on M5 candles (paper tracking and the backtest).

Price convention: candles are BID (MT5 charts). The BUY fills at the ask = bid open + spread
(never below the spread floor), plus slippage. Stops and targets are triggered by the bid.

Rules, checked on every M5 candle from the entry candle on, in this order:

1. **Friday close**: at the first candle opening at/after Friday 16:30 New York (of the entry
   week) the trade is closed at that candle's open.
2. **Max hold**: at the first candle opening at/after entry + ``max_hold_hours`` it is closed at
   that candle's open. Overnight holding is allowed (owner decision 2026-11-30).
3. **Stop**: low <= stop -> exit at the stop (or at the open if the candle opened below it).
4. **Target**: high >= target -> exit at the target. **Stop and target in one candle = stop first.**
5. After the candle (if still open): break-even and the optional trailing stop are updated; the new
   stop applies from the NEXT candle. Break-even moves the stop to entry + ``offset_r`` x R. The
   trailing stop (OFF in the baseline) follows the highest M5 close by ``atr_mult`` x the signal
   ATR once the high reached ``start_r``, and never loosens.

Every exit pays slippage. Swap is charged per 17:00 New York rollover crossed (triple on Wednesday)
when a broker swap value is known; otherwise results say "swap not included".
"""
from __future__ import annotations

from dataclasses import asdict, dataclass

import numpy as np
import pandas as pd

from .bars import NY
from .config import ExitSettings

OPEN, TP, SL, BE, TRAIL, MAX_HOLD, FRIDAY, NO_FILL = (
    "open", "tp_hit", "sl_hit", "be_exit", "trail_exit", "max_hold", "friday_close", "no_fill")
FINAL = (TP, SL, BE, TRAIL, MAX_HOLD, FRIDAY)


@dataclass
class M5Arrays:
    """M5 candles as arrays (spread in price units, NaN where unknown)."""
    t: pd.DatetimeIndex
    o: np.ndarray
    h: np.ndarray
    l: np.ndarray
    c: np.ndarray
    spread: np.ndarray

    @classmethod
    def build(cls, m5: pd.DataFrame, point: float = 0.01) -> "M5Arrays":
        sp = m5["spread"].to_numpy(float) * point if "spread" in m5 else np.full(len(m5), np.nan)
        return cls(pd.DatetimeIndex(m5["time"]), *(m5[k].to_numpy(float, copy=True)
                                                   for k in ("open", "high", "low", "close")), sp)

    def index_at_or_after(self, when: pd.Timestamp) -> int:
        i = int(self.t.searchsorted(pd.Timestamp(when), side="left"))
        return i if i < len(self.t) else -1


@dataclass
class Costs:
    spread_floor: float = 0.08
    slippage: float = 0.02                 # price units per fill
    swap_long_points: float | None = None
    point: float = 0.01


@dataclass
class TradeResult:
    status: str
    entry_idx: int = -1
    entry_time: pd.Timestamp | None = None
    entry: float = float("nan")
    spread: float = float("nan")
    stop0: float = float("nan")
    stop: float = float("nan")
    target: float | None = None
    risk: float = float("nan")
    exit_idx: int = -1
    exit_time: pd.Timestamp | None = None
    exit: float = float("nan")
    r: float = float("nan")              # net R (spread, slippage, swap included)
    r_gross: float = float("nan")        # before spread and slippage
    r_swap: float = 0.0
    swap_included: bool = False
    rollovers: int = 0
    be_moved: bool = False
    mfe_r: float = 0.0
    mae_r: float = 0.0
    note: str = ""

    @property
    def is_final(self) -> bool:
        return self.status in FINAL

    def to_dict(self) -> dict:
        d = asdict(self)
        for k in ("entry_time", "exit_time"):
            d[k] = None if d[k] is None else pd.Timestamp(d[k]).isoformat()
        return d


def friday_cutoff(entry_time: pd.Timestamp, hhmm: str) -> pd.Timestamp:
    """The first Friday ``hhmm`` New York at or after ``entry_time`` (UTC)."""
    ny = pd.Timestamp(entry_time).tz_convert(NY)
    hh, mm = (int(x) for x in hhmm.split(":"))
    day = ny.normalize().tz_localize(None)
    day = day + pd.Timedelta(days=(4 - day.weekday()) % 7)
    cut = (day + pd.Timedelta(hours=hh, minutes=mm)).tz_localize(NY)
    if cut < ny:   # entry on Friday after the cut (should not happen: no new signals Friday pm)
        cut = (day + pd.Timedelta(days=7, hours=hh, minutes=mm)).tz_localize(NY)
    return cut.tz_convert("UTC")


def rollovers_between(t0: pd.Timestamp, t1: pd.Timestamp) -> tuple[int, int]:
    """(count, weighted count) of 17:00 New York rollovers in ``(t0, t1]``; Wednesday counts 3."""
    a, b = pd.Timestamp(t0).tz_convert(NY), pd.Timestamp(t1).tz_convert(NY)
    n = w = 0
    d = a.normalize().tz_localize(None)
    while True:
        ro = (d + pd.Timedelta(hours=17)).tz_localize(NY)
        if ro > b:
            break
        if ro > a and d.weekday() < 5:
            n += 1
            w += 3 if d.weekday() == 2 else 1
        d += pd.Timedelta(days=1)
    return n, w


def simulate_buy(m: M5Arrays, entry_idx: int, atr: float, x: ExitSettings, costs: Costs) -> TradeResult:
    """Simulate one BUY entered at the open of M5 candle ``entry_idx`` (see module docstring)."""
    if entry_idx < 0 or entry_idx >= len(m.t):
        return TradeResult(NO_FILL, note="no entry candle")
    e = entry_idx
    raw = m.spread[e]
    sp = max(raw, costs.spread_floor) if np.isfinite(raw) else costs.spread_floor
    slip = costs.slippage
    entry = float(m.o[e] + sp + slip)
    risk = float(x.stop_atr_mult * atr)
    res = TradeResult(OPEN, entry_idx=e, entry_time=m.t[e], entry=entry, spread=float(sp), risk=risk)
    if not (np.isfinite(risk) and risk > 0):
        res.status, res.note = NO_FILL, "ATR not available"
        return res
    stop = entry - risk
    target = entry + x.tp_r * risk if x.tp_r is not None else None
    res.stop0, res.stop, res.target = stop, stop, target
    fri = friday_cutoff(m.t[e], x.friday_close_ny)
    hold_end = m.t[e] + pd.Timedelta(hours=x.max_hold_hours)
    be_level = entry + x.breakeven.trigger_r * risk
    trail_level = entry + x.trailing.start_r * risk
    best_close = -np.inf
    mfe = mae = 0.0
    for k in range(e, len(m.t)):
        tk = m.t[k]
        if k > e and tk >= fri:
            return _close(res, m, k, float(m.o[k]) - slip, FRIDAY, mfe, mae, costs, at_open=True)
        if k > e and tk >= hold_end:
            return _close(res, m, k, float(m.o[k]) - slip, MAX_HOLD, mfe, mae, costs, at_open=True)
        lo, hi = m.l[k], m.h[k]
        mae, mfe = max(mae, entry - lo), max(mfe, hi - entry)
        if lo <= stop:
            px = min(float(m.o[k]), stop) if k > e else stop
            if res.be_moved:
                status = TRAIL if stop > entry + x.breakeven.offset_r * risk + 1e-9 else BE
            else:
                status = SL
            note = "stop and target in the same M5 candle: stop counted first" \
                if target is not None and hi >= target else ""
            return _close(res, m, k, px - slip, status, mfe, mae, costs, note=note)
        if target is not None and hi >= target:
            return _close(res, m, k, target - slip, TP, mfe, mae, costs)
        # updates take effect from the next candle
        best_close = max(best_close, float(m.c[k]))
        if x.breakeven.enabled and hi >= be_level:
            new = entry + x.breakeven.offset_r * risk
            if new > stop:
                stop, res.be_moved = new, True
        if x.trailing.enabled and mfe >= trail_level - entry:
            new = best_close - x.trailing.atr_mult * atr
            if new > stop:
                stop, res.be_moved = new, True
        res.stop = stop
    res.mfe_r, res.mae_r = mfe / risk, mae / risk
    res.note = "still open at the end of the data"
    return res


def _close(res: TradeResult, m: M5Arrays, k: int, px: float, status: str, mfe: float, mae: float,
           costs: Costs, at_open: bool = False, note: str = "") -> TradeResult:
    res.status, res.exit_idx, res.exit = status, k, float(px)
    res.exit_time = m.t[k] if at_open else m.t[k] + pd.Timedelta(minutes=5)
    risk = res.risk
    res.rollovers, weighted = rollovers_between(res.entry_time, res.exit_time)
    res.r = (px - res.entry) / risk
    if costs.swap_long_points is not None:
        res.swap_included = True
        res.r_swap = costs.swap_long_points * costs.point * weighted / risk
        res.r += res.r_swap
    res.r_gross = (px + costs.slippage - (res.entry - res.spread - costs.slippage)) / risk
    res.mfe_r, res.mae_r = mfe / risk, mae / risk
    res.note = note
    return res
