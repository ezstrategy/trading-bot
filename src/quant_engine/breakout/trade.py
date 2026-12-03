"""Simulation of one breakout trade on M5 candles (shared by the backtest and paper tracking).

Price convention: candles are BID prices (MT5 charts). A BUY fills at the ask = bid open +
spread, plus slippage. Stops and targets of a long are triggered by the bid. Rules:

* entry at the open of the first M5 candle at or after the breakout D1 close;
* stop = entry - ``stop_atr_mult`` x ATR, target = entry + ``target_r`` x (entry - stop);
* each candle from the entry candle on: if its low reaches the stop the trade is stopped
  (at the stop, or at the open when the candle gaps below it), else if its high reaches the
  target it takes profit at the target. **Stop and target in the same M5 candle = stop first**;
* if neither happened, the trade is closed at the close of the last M5 candle of session
  ``max_sessions`` (the entry session is session 1);
* exits pay slippage (targets too: conservative); swap is charged for every rollover crossed
  (triple on ``swap_triple_weekday``), commission per lot round turn.

Results are in R (multiples of the initial risk ``entry - stop``), so they do not depend on the
lot size; :class:`TradeCosts` converts money costs per lot into R.
"""
from __future__ import annotations

from dataclasses import asdict, dataclass, field

import numpy as np
import pandas as pd

OPEN, TP, SL, EXPIRED, NO_FILL = "open", "tp_hit", "sl_hit", "expired", "no_fill"


@dataclass(frozen=True)
class TradeCosts:
    """Cost assumptions for one simulation (all recorded in results)."""
    spread_floor: float = 0.08            # price units
    slippage: float = 0.02                # price units per fill
    commission_per_lot: float = 0.0       # account currency, round turn
    money_per_price_unit_lot: float = 100.0   # account currency per 1.0 price move per 1.00 lot
    swap_long_points: float | None = None     # per lot per night, MT5 points (negative = cost)
    point: float = 0.01
    swap_triple_weekday: int = 2

    def to_dict(self) -> dict:
        return asdict(self)


@dataclass
class TradeResult:
    """Outcome of one simulated trade."""
    status: str
    entry_idx: int = -1
    entry_time: pd.Timestamp | None = None
    entry_bid: float = float("nan")
    entry: float = float("nan")
    spread: float = float("nan")
    spread_from_data: bool = False
    stop: float = float("nan")
    target: float = float("nan")
    risk: float = float("nan")
    exit_idx: int = -1
    exit_time: pd.Timestamp | None = None
    exit: float = float("nan")
    nights: int = 0
    swap_nights_weighted: int = 0
    r_price: float = float("nan")          # (exit - entry) / risk: spread and slippage included
    r_swap: float = 0.0
    r_commission: float = 0.0
    r: float = float("nan")                # net R: price + swap - commission
    r_gross: float = float("nan")          # before spread, slippage, swap and commission
    r_spread: float = 0.0
    r_slippage: float = 0.0
    swap_included: bool = False
    mae_r: float = 0.0
    mfe_r: float = 0.0
    sessions_held: int = 0
    note: str = ""
    stop_moves: list = field(default_factory=list)     # break-even / trailing moves (time, new stop)
    current_stop: float = float("nan")

    @property
    def is_final(self) -> bool:
        return self.status in (TP, SL, EXPIRED)

    def to_dict(self) -> dict:
        d = asdict(self)
        for k in ("entry_time", "exit_time"):
            d[k] = None if d[k] is None else pd.Timestamp(d[k]).isoformat()
        return d


@dataclass
class M5Arrays:
    """M5 candles as arrays plus each candle's session ordinal and the sessions' dates."""
    t: pd.DatetimeIndex
    o: np.ndarray
    h: np.ndarray
    l: np.ndarray
    c: np.ndarray
    spread: np.ndarray        # price units, NaN where unknown
    session: np.ndarray       # session ordinal per candle
    session_days: pd.DatetimeIndex   # trading-day date per ordinal (final D1 days, then forming days)

    @classmethod
    def build(cls, m5: pd.DataFrame, session: np.ndarray, session_days: pd.DatetimeIndex,
              point: float) -> "M5Arrays":
        sp = m5["spread"].to_numpy(float) * point if "spread" in m5 else np.full(len(m5), np.nan)
        return cls(pd.DatetimeIndex(m5["time"]), *(m5[k].to_numpy(float, copy=True) for k in ("open", "high", "low", "close")),
                   sp, np.asarray(session, dtype="int64"), pd.DatetimeIndex(session_days))


def entry_index(m: M5Arrays, after: pd.Timestamp) -> int:
    """First M5 candle opening at or after ``after`` (-1 if none yet)."""
    i = int(m.t.searchsorted(pd.Timestamp(after), side="left"))
    return i if i < len(m.t) else -1


@dataclass(frozen=True)
class StopManagement:
    """Optional stop moves (both off unless given). Stops only ever move up.

    * break-even: once an M5 candle's high reaches entry + ``be_trigger_r`` x risk, the stop moves to
      entry + ``be_offset_r`` x risk from the NEXT candle (no intrabar look-ahead);
    * trailing: at each D1 close (last M5 candle of a session) where close - entry >= ``trail_start_r``
      x risk, stop = max(stop, D1 close - ``trail_atr_mult`` x that session's D1 ATR), from the next candle.
    """
    be_trigger_r: float | None = None
    be_offset_r: float = 0.1
    trail_start_r: float | None = None
    trail_atr_mult: float = 2.0


def simulate_long(m: M5Arrays, after: pd.Timestamp, atr: float, stop_atr_mult: float, target_r: float | None,
                  max_sessions: int, costs: TradeCosts, max_spread: float | None = None,
                  side: int = 1, entry_wait_minutes: float | None = None,
                  manage: StopManagement | None = None, session_atr: np.ndarray | None = None) -> TradeResult:
    """Simulate one BUY entered at the first M5 open at/after ``after`` (see module docstring).

    ``entry_wait_minutes`` (None = off): when the first candle's spread is above ``max_spread``, later
    candles opening within that many minutes of the first one may be the entry instead; if none is
    within the limit the result is NO_FILL with an "expired" note. ``target_r=None`` = no target.
    """
    if side != 1:
        raise NotImplementedError("SELL strategies are disabled in this release")
    e0 = entry_index(m, after)
    if e0 < 0:
        return TradeResult(NO_FILL, note="no M5 candle after the breakout yet")
    n = len(m.t)

    def spread_at(k: int) -> tuple[float, bool]:
        raw = m.spread[k]
        ok = bool(np.isfinite(raw))
        return (max(raw, costs.spread_floor) if ok else costs.spread_floor), ok

    e = e0
    if max_spread is not None:
        limit = m.t[e0] + pd.Timedelta(minutes=entry_wait_minutes or 0)
        e = -1
        k = e0
        while k < n and (k == e0 or m.t[k] < limit):
            if spread_at(k)[0] <= max_spread:
                e = k
                break
            k += 1
        if e < 0:
            sp0 = spread_at(e0)[0]
            if k >= n and entry_wait_minutes and m.t[n - 1] < limit:
                return TradeResult(NO_FILL, note="waiting for an acceptable spread (entry window still open)")
            res = TradeResult(NO_FILL, entry_idx=e0, entry_time=m.t[e0], entry_bid=float(m.o[e0]), spread=float(sp0))
            res.note = (f"signal expired: spread above the maximum {max_spread:.2f} for "
                        f"{entry_wait_minutes or 0:g} minutes (first candle {sp0:.2f})" if entry_wait_minutes
                        else f"spread {sp0:.2f} above the maximum {max_spread:.2f} at entry")
            return res
    sp, from_data = spread_at(e)
    res = TradeResult(OPEN, entry_idx=e, entry_time=m.t[e], entry_bid=float(m.o[e]), spread=float(sp),
                      spread_from_data=from_data)
    slip = costs.slippage
    entry = float(m.o[e] + sp + slip)
    risk = float(stop_atr_mult * atr)
    stop = entry - risk
    target = entry + target_r * risk if target_r is not None else float("inf")
    res.entry, res.stop, res.target, res.risk = entry, stop, (target if target_r is not None else float("nan")), risk
    if not (np.isfinite(risk) and risk > 0 and stop < entry < target):
        res.status, res.note = NO_FILL, "stop/target not on the correct side of entry"
        return res
    mg = manage or StopManagement()
    last_session = int(m.session[e]) + max_sessions - 1
    mae = mfe = 0.0
    cur_stop, moves = stop, []
    for k in range(e, n):
        if m.session[k] > last_session:                 # session limit passed: close at previous candle
            _close(res, k - 1, float(m.c[k - 1]) - slip, EXPIRED, m, costs, mae, mfe)
            res.stop_moves = moves
            return res
        lo, hi = m.l[k], m.h[k]
        mae, mfe = max(mae, entry - lo), max(mfe, hi - entry)
        if lo <= cur_stop:
            px = min(float(m.o[k]), cur_stop) if k > e else cur_stop
            _close(res, k, px - slip, SL, m, costs, mae, mfe,
                   "stop and target in the same M5 candle: stop counted first" if hi >= target else "")
            res.stop_moves = moves
            return res
        if hi >= target:
            _close(res, k, target - slip, TP, m, costs, mae, mfe)
            res.stop_moves = moves
            return res
        # stop moves decided at this candle's close, effective from the next candle
        new = cur_stop
        if mg.be_trigger_r is not None and hi >= entry + mg.be_trigger_r * risk:
            new = max(new, entry + mg.be_offset_r * risk)
        session_end = k + 1 >= n or m.session[k + 1] != m.session[k]
        if (mg.trail_start_r is not None and session_end and k + 1 < n and session_atr is not None
                and m.session[k] < len(session_atr) and np.isfinite(session_atr[m.session[k]])
                and m.c[k] - entry >= mg.trail_start_r * risk):
            new = max(new, float(m.c[k] - mg.trail_atr_mult * session_atr[m.session[k]]))
        if new > cur_stop + 1e-12:
            moves.append({"time": (m.t[k] + pd.Timedelta(minutes=5)).isoformat(), "stop": round(new, 5)})
            cur_stop = new
    res.mae_r, res.mfe_r = mae / risk, mfe / risk
    res.sessions_held = int(m.session[n - 1] - m.session[e] + 1)
    res.stop_moves = moves
    res.current_stop = cur_stop
    res.note = "still open at the end of the data"
    return res


def _close(res: TradeResult, k: int, px: float, status: str, m: M5Arrays, costs: TradeCosts,
           mae: float, mfe: float, note: str = "") -> None:
    e, risk = res.entry_idx, res.risk
    res.status, res.exit_idx, res.exit_time, res.exit = status, k, m.t[k] + pd.Timedelta(minutes=5), float(px)
    s0, s1 = int(m.session[e]), int(m.session[k])
    res.sessions_held = s1 - s0 + 1
    res.nights = s1 - s0
    days = m.session_days
    res.swap_nights_weighted = int(sum(3 if (s < len(days) and days[s].weekday() == costs.swap_triple_weekday) else 1
                                       for s in range(s0, s1)))
    res.r_price = (px - res.entry) / risk
    if costs.swap_long_points is not None:
        res.swap_included = True
        res.r_swap = costs.swap_long_points * costs.point * res.swap_nights_weighted / risk
    res.r_commission = costs.commission_per_lot / (risk * costs.money_per_price_unit_lot) if costs.commission_per_lot else 0.0
    res.r = res.r_price + res.r_swap - res.r_commission
    res.r_spread = res.spread / risk
    res.r_slippage = 2 * costs.slippage / risk
    res.r_gross = res.r_price + res.r_spread + res.r_slippage
    res.mae_r, res.mfe_r = mae / risk, mfe / risk
    if note:
        res.note = note
