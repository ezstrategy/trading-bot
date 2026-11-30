"""Trade management of an Orion signal on M5 candles (paper tracking; never sends orders).

Price sides: M5 candles are bid prices. A BUY entered at the ask exits on the bid; a SELL entered
at the bid exits on the ask (bid + spread of that candle, floored at ``guards.spread_floor``). So
spread is paid on both sides and a break-even stop at the entry price closes at 0 R.

Per M5 candle, from the entry candle on:

1. at or after the exit deadline (``max_hold_until`` or ``force_close_at``, whichever is first)
   the trade closes at that candle's open;
2. a candle that OPENS beyond the stop or target fills at the open (gaps are not given away);
3. if the stop and the target are both inside one candle, the stop is assumed hit first;
4. at the candle's close, break-even and the trailing stop are updated; they apply from the NEXT
   candle (an intrabar move cannot both trigger and use a new stop).

The candle at ``signal_time`` is the entry candle: its open is the entry price, so its high/low
can already hit the stop or target.
"""
from __future__ import annotations

from dataclasses import asdict, dataclass

import numpy as np
import pandas as pd

from .config import OrionConfig
from .rules import BUY, OrionSignal

OPEN, TP_HIT, SL_HIT, BE_HIT, TRAIL_HIT, TIME_EXIT, FORCE_CLOSE = (
    "open", "tp_hit", "sl_hit", "breakeven_exit", "trailing_exit", "max_hold_exit", "force_close_exit")
EXPIRED_TIME, EXPIRED_CHASE, EXPIRED_STOP = "expired_time", "expired_chase", "expired_stop_touch"


@dataclass
class TradeResult:
    """Theoretical (paper) outcome of a signal filled at its reference entry."""
    status: str
    exit_time: str | None = None
    exit_price: float | None = None
    r_multiple: float | None = None
    stop_now: float | None = None
    breakeven_moved: bool = False
    bars: int = 0

    @property
    def final(self) -> bool:
        return self.status != OPEN

    def to_dict(self) -> dict:
        return asdict(self)


def _spread(points: float, point: float, floor: float) -> float:
    return max(points * point if np.isfinite(points) else 0.0, floor)


def simulate(sig: OrionSignal, m5: pd.DataFrame, cfg: OrionConfig, as_of: pd.Timestamp | None = None,
             point: float = 0.01) -> TradeResult:
    """Follow ``sig`` on closed M5 candles (``time + 5min <= as_of``) and return its paper outcome."""
    ex, floor = cfg.exit, cfg.guards.spread_floor
    df = m5[m5["time"] >= sig.signal_time]
    if as_of is not None:
        df = df[df["time"] + pd.Timedelta(minutes=5) <= pd.Timestamp(as_of)]
    buy = sig.direction == BUY
    sgn = 1 if buy else -1
    entry, r, target = sig.entry, sig.risk_price, sig.target
    stop = sig.stop
    deadline = min(sig.max_hold_until, sig.force_close_at)
    best = entry
    be = False
    n = 0

    def done(status: str, t: pd.Timestamp, px: float) -> TradeResult:
        return TradeResult(status, t.isoformat(), round(px, 5), round(sgn * (px - entry) / r, 4), stop, be, n)

    def stop_status() -> str:
        if sgn * (stop - sig.stop) <= 1e-9:
            return SL_HIT
        return BE_HIT if abs(stop - entry) <= 1e-9 else TRAIL_HIT

    for t, o, h, l, c, sp in zip(df["time"], df["open"].to_numpy(float), df["high"].to_numpy(float),
                                 df["low"].to_numpy(float), df["close"].to_numpy(float),
                                 (df["spread"] if "spread" in df else pd.Series(np.nan, index=df.index)).to_numpy(float)):
        n += 1
        s = 0.0 if buy else _spread(sp, point, floor)        # exit side: bid for BUY, ask for SELL
        o_, h_, l_, c_ = o + s, h + s, l + s, c + s
        if t >= deadline:
            return done(FORCE_CLOSE if deadline == sig.force_close_at else TIME_EXIT, t, o_)
        if n > 1:                                            # entry candle opens AT the entry
            if sgn * (o_ - stop) <= 0:
                return done(stop_status(), t, o_)
            if sgn * (o_ - target) >= 0:
                return done(TP_HIT, t, o_)
        adverse, favour = (l_, h_) if buy else (h_, l_)
        if sgn * (adverse - stop) <= 0:
            return done(stop_status(), t, stop)
        if sgn * (favour - target) >= 0:
            return done(TP_HIT, t, target)
        best = max(best, favour) if buy else min(best, favour)
        if ex.breakeven_enabled and not be and sgn * (best - entry) >= ex.breakeven_at_r * r:
            if sgn * (entry - stop) > 0:
                stop = entry
            be = True
        if ex.trailing_enabled and sgn * (c_ - entry) >= ex.trail_start_r * r:
            trail = c_ - sgn * ex.trail_atr_mult * sig.atr
            if sgn * (trail - stop) > 0:
                stop = trail
    return TradeResult(OPEN, None, None, None, stop, be, n)


def approval_expiry(sig: OrionSignal, m5: pd.DataFrame, cfg: OrionConfig, now: pd.Timestamp,
                    point: float = 0.01) -> tuple[str, str] | None:
    """Why a not-yet-approved signal can no longer be approved at ``now`` (or ``None``).

    Expired when ``now >= expires_at``; or earlier if, on M5 candles closed by ``now`` inside the
    approval window, the entry-side price ran more than ``max_chase_r`` x R past the entry, or the
    stop was touched.
    """
    sc = cfg.signal
    buy = sig.direction == BUY
    sgn = 1 if buy else -1
    df = m5[(m5["time"] >= sig.signal_time) & (m5["time"] < sig.expires_at)
            & (m5["time"] + pd.Timedelta(minutes=5) <= pd.Timestamp(now))]
    for t, h, l, sp in zip(df["time"], df["high"].to_numpy(float), df["low"].to_numpy(float),
                           (df["spread"] if "spread" in df else pd.Series(np.nan, index=df.index)).to_numpy(float)):
        s = _spread(sp, point, cfg.guards.spread_floor)
        fill_far = (h + s) if buy else l                     # where a new fill would be (ask for BUY)
        exit_adverse = l if buy else (h + s)                 # where the stop is checked
        if sc.max_chase_r > 0 and sgn * (fill_far - sig.entry) > sc.max_chase_r * sig.risk_price:
            return EXPIRED_CHASE, f"price ran more than {sc.max_chase_r}R past entry at {t.isoformat()}"
        if sc.expire_on_stop_touch and sgn * (exit_adverse - sig.stop) <= 0:
            return EXPIRED_STOP, f"stop touched at {t.isoformat()} before approval"
    if pd.Timestamp(now) >= sig.expires_at:
        return EXPIRED_TIME, f"not approved within {sc.expiry_minutes:g} minutes"
    return None
