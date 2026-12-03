"""Trade management after a signal: stop, 2R target, break-even, optional trailing,
maximum holding period, Friday close, and the pre-approval expiry check.

Prices: M5 bars are bid. The entry is the ask (bar open + spread); every exit is on the
bid. When the stop and the target fall inside the same M5 bar, the stop is assumed to
come first (conservative). Paper simulation assumes the signal is approved at the
reference entry; real fills will be later and worse.
"""
from __future__ import annotations

from dataclasses import asdict, dataclass

import numpy as np
import pandas as pd

from .bars import NY, trading_day_of
from .config import TrendPullbackConfig

M5 = pd.Timedelta(minutes=5)


@dataclass
class Trade:
    """Outcome of one paper trade (status ``open`` while the data has not reached an exit)."""

    entry_time: pd.Timestamp
    entry: float
    initial_stop: float
    tp: float | None
    status: str = "open"
    exit_time: pd.Timestamp | None = None
    exit_price: float | None = None
    exit_reason: str | None = None
    r_multiple: float | None = None
    breakeven_moved: bool = False
    final_stop: float | None = None
    max_favourable_r: float = 0.0

    def to_dict(self) -> dict:
        """JSON-friendly dict."""
        d = asdict(self)
        for k in ("entry_time", "exit_time"):
            d[k] = None if d[k] is None else pd.Timestamp(d[k]).isoformat()
        return d


def weekend_close_time(entry_time: pd.Timestamp, cfg: TrendPullbackConfig) -> pd.Timestamp:
    """Friday ``weekend_close_ny`` (New York) of the trading week that contains ``entry_time``."""
    day = trading_day_of(entry_time, cfg.day_boundary)
    friday = day + pd.Timedelta(days=(4 - day.dayofweek) % 7)
    hh, mm = (int(x) for x in cfg.risk.weekend_close_ny.split(":"))
    local = friday + pd.Timedelta(hours=hh, minutes=mm)
    return local.tz_localize(NY).tz_convert("UTC")


_CACHE: dict[int, tuple] = {}


def _arrays(m5: pd.DataFrame) -> tuple:
    """Numpy views of an M5 frame (times as int64 ns UTC), cached per frame object."""
    key = id(m5)
    hit = _CACHE.get(key)
    if hit is not None and hit[0] is m5:
        return hit[1]
    arrs = (pd.DatetimeIndex(m5["time"]).as_unit("ns").asi8,) + tuple(m5[k].to_numpy(float) for k in ("open", "high", "low", "close"))
    _CACHE.clear()
    _CACHE[key] = (m5, arrs)
    return arrs


def simulate_trade(m5: pd.DataFrame, entry_idx: int, entry: float, stop: float, tp: float | None,
                   atr: float, cfg: TrendPullbackConfig, hold_deadline: pd.Timestamp | None,
                   h4_trail: pd.DataFrame | None = None) -> Trade:
    """Walk M5 bars from the entry bar until an exit or the end of the data.

    Args:
        m5: M5 bars (bid) visible now, sorted by time.
        entry_idx: row of the entry bar in ``m5``.
        entry: ask at the entry bar open.
        stop: initial stop (bid).
        tp: target (bid) or None when trailing replaces it.
        atr: H4 ATR at the confirmation candle.
        cfg: settings.
        hold_deadline: first instant at which the max holding period is over (None = unknown yet).
        h4_trail: completed H4 with ``close_time`` and ``ema_fast`` (only for ``trail_mode: ema20``).
    """
    r = entry - stop
    trade = Trade(entry_time=m5["time"].iloc[entry_idx], entry=entry, initial_stop=stop, tp=tp)
    be, tr = cfg.risk.breakeven, cfg.risk.trailing
    wk_close = weekend_close_time(trade.entry_time, cfg) if cfg.risk.close_before_weekend else None
    times, o, h, l, c = _arrays(m5)
    trail_at = {}
    if tr.enabled and tr.mode == "ema20" and h4_trail is not None and len(h4_trail):
        trail_at = dict(zip((pd.DatetimeIndex(h4_trail["close_time"]).as_unit("ns").asi8 - M5.value).tolist(),
                            h4_trail["ema_fast"]))
    wk_ns = None if wk_close is None else pd.Timestamp(wk_close).value
    dl_ns = None if hold_deadline is None else pd.Timestamp(hold_deadline).value
    cur_stop, stop_kind = stop, "stop"
    best_high, best_close = -np.inf, -np.inf

    def close(i: int, price: float, reason: str) -> Trade:
        trade.status, trade.exit_time, trade.exit_price = "closed", m5["time"].iloc[i], float(price)
        trade.exit_reason, trade.final_stop = reason, cur_stop
        trade.r_multiple = round((price - entry) / r, 4)
        return trade

    for i in range(entry_idx, len(m5)):
        t = times[i]
        if wk_ns is not None and t >= wk_ns:
            return close(i, o[i], "weekend_close")
        if dl_ns is not None and t >= dl_ns:
            return close(i, o[i], "max_hold")
        if o[i] <= cur_stop:
            return close(i, o[i], stop_kind)
        if tp is not None and o[i] >= tp:
            return close(i, o[i], "tp")
        if l[i] <= cur_stop:
            return close(i, cur_stop, stop_kind)
        if tp is not None and h[i] >= tp:
            return close(i, tp, "tp")
        best_high, best_close = max(best_high, h[i]), max(best_close, c[i])
        trade.max_favourable_r = round(float(max(trade.max_favourable_r, (best_high - entry) / r)), 4)
        # stop updates take effect from the next bar
        if be.enabled and not trade.breakeven_moved and best_high >= entry + be.trigger_r * r:
            if entry + be.offset > cur_stop:
                cur_stop, stop_kind = entry + be.offset, "breakeven"
            trade.breakeven_moved = True
        if tr.enabled and best_high >= entry + tr.start_r * r:
            if tr.mode == "atr":
                cand = best_close - tr.atr_mult * atr
            else:
                ema_val = trail_at.get(int(t))
                cand = -np.inf if ema_val is None else ema_val - tr.ema_buffer_atr * atr
            if cand > cur_stop:
                cur_stop, stop_kind = cand, "trail"
    trade.final_stop = cur_stop
    return trade


def expiry_status(entry: float, stop: float, signal_time: pd.Timestamp, m5_since: pd.DataFrame,
                  now: pd.Timestamp, cfg: TrendPullbackConfig, spread: float) -> str:
    """Status of a signal still waiting for manual approval at ``now``.

    Returns ``pending``, ``expired_time`` (60 min passed), ``expired_chase`` (ask moved
    more than 0.25R above entry) or ``expired_stop`` (bid touched the stop).
    Only M5 bars that have closed by ``now`` are considered.
    """
    r = entry - stop
    seen = m5_since.loc[(m5_since["time"] >= signal_time) & (m5_since["time"] + M5 <= now)]
    if len(seen):
        if (seen["low"] <= stop).any():
            return "expired_stop"
        if (seen["high"] + spread > entry + cfg.risk.max_chase_r * r).any():
            return "expired_chase"
    if now >= signal_time + pd.Timedelta(minutes=cfg.risk.expiry_minutes):
        return "expired_time"
    return "pending"
