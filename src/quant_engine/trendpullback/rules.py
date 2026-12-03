"""Signal rules: D1 trend, H4 pullback to EMA20, confirmation, entry at the next M5 open.

``scan`` replays every completed H4 candle in time order and decides each one using only
data whose close time is <= that candle's close (``t``). Every indicator is causal and
the pullback-episode state is built strictly forward, so adding future data never
changes a past decision (tested by truncation).

Rules at the close ``t`` of H4 candle C (P = previous completed H4):
  H1  EMA20(C) > EMA50(C)
  H2  Low(C) <= EMA20(C)                (same candle; owner decision 2026-11-30)
  H3  Close(C) > EMA20(C)
  H4  Close(C) > High(P)                (owner decision: same candle as the touch)
  H5  C not thin; P is the immediately preceding H4 slot
  H6  first signal of this pullback episode
  H7  D1 EMA50 > EMA200 on the newest D1 whose close <= t
Entry: open of the first M5 bar at/after t (ask = open + spread).
"""
from __future__ import annotations

from dataclasses import asdict, dataclass, field

import numpy as np
import pandas as pd

from ..logging_setup import get_logger
from . import indicators as ind
from .bars import build_d1, build_h4, is_friday_close, session_index
from .config import TrendPullbackConfig
from .manage import Trade, simulate_trade
from .risk import size_signal

log = get_logger(__name__)
STRATEGY = "trend_pullback"


@dataclass
class Signal:
    """A BUY signal (advice only; this module never trades)."""

    key: str
    version: str
    direction: str
    episode_start: pd.Timestamp
    candle_open: pd.Timestamp
    candle_close: pd.Timestamp
    signal_time: pd.Timestamp
    entry_bar_time: pd.Timestamp
    entry: float
    stop: float
    tp: float | None
    r_price: float
    atr: float
    spread: float
    ema_d1_fast: float
    ema_d1_slow: float
    ema_h4_fast: float
    ema_h4_slow: float
    close: float
    low: float
    prev_high: float
    lots: float
    risk_money: float
    risk_pct: float
    min_lot_risk_pct: float
    size_status: str
    executable: bool
    expiry_time: pd.Timestamp
    filters: dict
    reason: str
    status: str = "pending_approval"
    trade: Trade | None = None

    def to_dict(self) -> dict:
        """JSON-friendly dict."""
        d = asdict(self)
        d["trade"] = self.trade.to_dict() if self.trade else None
        for k, v in list(d.items()):
            if isinstance(v, pd.Timestamp):
                d[k] = v.isoformat()
        return d


@dataclass
class Rejection:
    """A candle that reached the pullback stage but produced no signal."""

    time: pd.Timestamp          # close of the H4 candle
    reason: str
    details: dict = field(default_factory=dict)

    def to_dict(self) -> dict:
        """JSON-friendly dict."""
        return {"time": self.time.isoformat(), "reason": self.reason, "details": self.details}


@dataclass
class ScanResult:
    signals: list[Signal]
    rejections: list[Rejection]
    h4: pd.DataFrame
    d1: pd.DataFrame
    counts: dict

    @property
    def trades(self) -> list[Trade]:
        return [s.trade for s in self.signals if s.trade is not None]


def signal_key(version: str, episode_start: pd.Timestamp) -> str:
    """Duplicate key: one signal per pullback episode, ever."""
    return f"{STRATEGY}|{version}|BUY|{pd.Timestamp(episode_start).isoformat()}"


def _prep_h4(h4: pd.DataFrame, cfg: TrendPullbackConfig) -> pd.DataFrame:
    h4 = h4.copy()
    e = cfg.ema
    h4["ema_fast"] = ind.ema(h4["close"], e.h4_fast)
    h4["ema_slow"] = ind.ema(h4["close"], e.h4_slow)
    h4["atr"] = ind.atr(h4, cfg.risk.atr_period)
    h4["usable"] = (ind.usable(len(h4), e.h4_slow, e.warmup_multiple)
                    & ind.usable(len(h4), e.h4_fast, e.warmup_multiple)
                    & ind.usable(len(h4), cfg.risk.atr_period, 1.0))
    f = cfg.filters
    h4["adx"] = ind.adx(h4, f.adx.period)
    h4["rsi"] = ind.rsi(h4["close"], f.rsi.period)
    h4["atr_pct"] = ind.trailing_percentile(h4["atr"], f.atr_volatility.lookback_bars)
    h4["thin"] = h4["m5_count"] < cfg.setup.h4_min_m5_bars
    h4["sess"] = session_index(h4["trading_day"], h4["slot"]) if len(h4) else []
    return h4


def _prep_d1(d1: pd.DataFrame, cfg: TrendPullbackConfig) -> pd.DataFrame:
    d1 = d1.copy()
    e = cfg.ema
    d1["ema_fast"] = ind.ema(d1["close"], e.d1_fast)
    d1["ema_slow"] = ind.ema(d1["close"], e.d1_slow)
    d1["usable"] = ind.usable(len(d1), e.d1_slow, e.warmup_multiple)
    d1["thin"] = d1["m5_count"] < cfg.setup.d1_min_m5_bars
    return d1


def _trend_logs(d1: pd.DataFrame, log_from: pd.Timestamp | None) -> None:
    prev = None
    for row in d1.itertuples():
        if not row.usable:
            continue
        bull = bool(row.ema_fast > row.ema_slow)
        if (log_from is None or row.close_time >= log_from):
            log.info("tp_trend_state", extra={"d1_close": row.close_time.isoformat(), "bull": bull,
                                              "changed": prev is not None and bull != prev,
                                              "ema50": round(row.ema_fast, 3), "ema200": round(row.ema_slow, 3),
                                              "thin": bool(row.thin)})
        prev = bull


def scan(m5: pd.DataFrame, cfg: TrendPullbackConfig, now: pd.Timestamp | None = None,
         open_risk_money: float = 0.0, log_from: pd.Timestamp | None = None) -> ScanResult:
    """Replay all completed H4 candles visible at ``now`` and return signals and rejections.

    Args:
        m5: M5 bars (UTC, bid, engine bar schema). May include the forming bar.
        cfg: module settings.
        now: decision clock; ``None`` = end of the data (research replay).
        open_risk_money: risk already open in other strategies (account money, from the shared
            ``OpenRiskBook``), for the 1% combined limit. With ``max_open_signals: 1`` this
            module never has its own trade open when a new signal is sized.
        log_from: only log events at/after this time (avoid re-logging history in live loops).
    """
    m5 = m5.sort_values("time").reset_index(drop=True)
    if now is not None:
        now = pd.Timestamp(now)
        m5_vis = m5.loc[m5["time"] <= now].reset_index(drop=True)   # entry bar open is known at its open
    else:
        m5_vis = m5
    h4 = _prep_h4(build_h4(m5_vis, now, cfg.day_boundary), cfg)
    d1 = _prep_d1(build_d1(m5_vis, now, cfg.day_boundary), cfg)
    _trend_logs(d1, log_from)
    st, f = cfg.setup, cfg.filters
    m5_times = m5_vis["time"].to_numpy(dtype="datetime64[ns]") if len(m5_vis) else np.array([], "datetime64[ns]")
    m5_hour_ny = m5_vis["time"].dt.tz_convert("America/New_York").dt.hour.to_numpy() if len(m5_vis) else np.array([])
    m5_spread_px = np.maximum(m5_vis["spread"].to_numpy(float) * cfg.costs.point, cfg.costs.min_spread) \
        if len(m5_vis) else np.array([])
    d1_close = d1["close_time"].to_numpy(dtype="datetime64[ns]") if len(d1) else np.array([], "datetime64[ns]")

    signals: list[Signal] = []
    rejections: list[Rejection] = []
    counts: dict[str, int] = {}
    ep_start: int | None = None
    ep_signalled = False
    ep_trend_bull = False
    away = 0
    busy_until: pd.Timestamp | None = None     # end of the open paper trade (None = flat)
    busy_open = False
    signalled_keys: set[str] = set()

    lo, hi, cl = h4["low"].to_numpy(float), h4["high"].to_numpy(float), h4["close"].to_numpy(float)
    ef, es, atr = h4["ema_fast"].to_numpy(float), h4["ema_slow"].to_numpy(float), h4["atr"].to_numpy(float)

    def ref_ema(j: int) -> float:
        if st.touch_ema_ref == "previous":
            return ef[j - 1] if j >= 1 else np.nan
        return ef[j]

    def touches(j: int) -> bool:
        r = ref_ema(j)
        return bool(j >= 0 and not np.isnan(r) and lo[j] <= r + st.touch_tolerance_atr * np.nan_to_num(atr[j]))

    def h4_order(j: int) -> bool:
        js = range(j - st.ema_order_bars + 1, j + 1)
        return all(jj >= 0 and ef[jj] > es[jj] for jj in js)

    def d1_at(t: pd.Timestamp) -> int:
        return int(np.searchsorted(d1_close, t.to_datetime64(), side="right")) - 1

    def d1_bull(i: int) -> bool:
        return i >= 0 and bool(d1["usable"].iat[i]) and d1["ema_fast"].iat[i] > d1["ema_slow"].iat[i]

    def reject(t: pd.Timestamp, reason: str, store: bool = True, **details) -> None:
        counts[reason] = counts.get(reason, 0) + 1
        if store:
            rejections.append(Rejection(t, reason, details))
            if log_from is None or t >= log_from:
                log.info("tp_rejected", extra={"candle_close": t.isoformat(), "reason": reason, **details})

    for k in range(len(h4)):
        t = h4["close_time"].iat[k]
        row_ok = not (np.isnan(ef[k]) or np.isnan(es[k]))
        # ---- pullback-episode state (built forward, candle k included) ----
        if row_ok:
            if ep_start is not None:
                if st.rearm_on_close_below_slow and cl[k] < es[k]:
                    ep_start, ep_signalled, away = None, False, 0
                elif not touches(k):
                    away += 1
                    if away >= st.rearm_bars_away:
                        ep_start, ep_signalled, away = None, False, 0
                else:
                    away = 0
            if ep_start is None and touches(k) and h4_order(k) and not (cl[k] < es[k]):
                ep_start, ep_signalled, away = k, False, 0
                ep_trend_bull = d1_bull(d1_at(t))
                if log_from is None or t >= log_from:
                    log.info("tp_pullback_detected", extra={
                        "candle_close": t.isoformat(), "low": float(lo[k]), "ema20": round(ef[k], 3),
                        "ema50": round(es[k], 3), "atr": round(float(atr[k]), 3)})
        # ---- signal decision for candle k at time t ----
        if busy_until is not None and t >= busy_until and not busy_open:
            busy_until = None
        di = d1_at(t)
        if not (row_ok and h4["usable"].iat[k] and not np.isnan(atr[k])
                and di >= 0 and bool(d1["usable"].iat[di])):
            reject(t, "warmup", store=False)
            continue
        if not h4_order(k):
            reject(t, "h4_ema_order", store=False)
            continue
        touch_js = [j for j in range(k - st.touch_lookback_bars, k + 1) if j >= 0 and touches(j)]
        if not touch_js:
            reject(t, "no_touch", store=False)
            continue
        base = {"low": float(lo[k]), "close": float(cl[k]), "ema20": round(ef[k], 3), "ema50": round(es[k], 3)}
        if not cl[k] > ef[k]:
            reject(t, "no_reclaim", **base)
            continue
        if k == 0 or h4["sess"].iat[k] - h4["sess"].iat[k - 1] != 1:
            reject(t, "incomplete_data", what="previous H4 missing", **base)
            continue
        if not cl[k] > hi[k - 1]:
            reject(t, "no_break_prev_high", prev_high=float(hi[k - 1]), **base)
            continue
        if bool(h4["thin"].iat[k]):
            reject(t, "thin_candle", m5_count=int(h4["m5_count"].iat[k]), **base)
            continue
        if (t - d1["close_time"].iat[di]) > pd.Timedelta(days=st.max_d1_age_days):
            reject(t, "incomplete_data", what="D1 too old", **base)
            continue
        if not d1_bull(di):
            reject(t, "trend_lost" if (ep_start is not None and ep_trend_bull) else "trend_not_bull",
                   d1_ema50=round(float(d1["ema_fast"].iat[di]), 3),
                   d1_ema200=round(float(d1["ema_slow"].iat[di]), 3), **base)
            continue
        if st.touch_lookback_bars > 0 and st.trend_required_at_touch and not d1_bull(d1_at(h4["close_time"].iat[touch_js[0]])):
            reject(t, "trend_not_bull_at_touch", **base)
            continue
        if ep_start is None:                       # touch window without an open episode (lookback > 0)
            ep_start, ep_signalled, away, ep_trend_bull = touch_js[0], False, 0, True
        key = signal_key(cfg.version, h4["time"].iat[ep_start])
        if ep_signalled or key in signalled_keys:
            reject(t, "duplicate", episode_start=h4["time"].iat[ep_start].isoformat(), **base)
            continue
        if busy_until is not None or busy_open:
            reject(t, "already_in_trade", **base)
            continue
        if cfg.entry.skip_weekend_gap and is_friday_close(t, cfg.day_boundary):
            reject(t, "weekend_gap", **base)
            continue
        log.debug("tp_confirmation", extra={"candle_close": t.isoformat(), "prev_high": float(hi[k - 1]), **base})
        ei = int(np.searchsorted(m5_times, t.to_datetime64(), side="left"))
        max_delay = pd.Timedelta(minutes=cfg.entry.max_entry_delay_minutes)
        if ei >= len(m5_vis):
            if now is not None and now < t + max_delay:
                counts["pending_entry_bar"] = counts.get("pending_entry_bar", 0) + 1
                continue                           # decided on a later call; nothing recorded
            reject(t, "missing_entry_bar", **base)
            continue
        entry_bar_time = m5_vis["time"].iat[ei]
        if entry_bar_time - t > max_delay:
            reject(t, "missing_entry_bar", next_bar=entry_bar_time.isoformat(), **base)
            continue
        spread = float(m5_spread_px[ei])
        entry = round(float(m5_vis["open"].iat[ei]) + spread, 5)
        a = float(atr[k])
        if cfg.risk.stop_mode == "atr":
            stop = entry - cfg.risk.stop_atr_mult * a
        else:
            stop = float(lo[ep_start:k + 1].min()) - cfg.risk.pullback_low_buffer_atr * a
        stop = round(stop, 5)
        r = entry - stop
        if r <= 0:
            reject(t, "invalid_stop", entry=entry, stop=stop, **base)
            continue
        tp = None if (cfg.risk.trailing.enabled and not cfg.risk.tp_with_trail) else round(entry + cfg.risk.tp_r * r, 5)
        if spread > cfg.risk.max_spread:
            reject(t, "spread_wide", spread=spread, **base)
            continue
        if spread > cfg.risk.max_spread_pct_of_stop / 100.0 * r:
            reject(t, "spread_vs_stop", spread=spread, r_price=round(r, 3), **base)
            continue
        fvals = _filters(cfg, h4, d1, k, di, ep_start, entry_bar_time, spread, m5_times, m5_hour_ny, m5_spread_px)
        failed = [n for n in f.enabled_names() if not fvals[n]["pass"]]
        if failed:
            reject(t, f"filter_{failed[0]}", filters=fvals, **base)
            continue
        size = size_signal(cfg, entry, stop, open_risk_money)
        d1f, d1s = float(d1["ema_fast"].iat[di]), float(d1["ema_slow"].iat[di])
        reason = (f"BUY: D1 EMA{cfg.ema.d1_fast} {d1f:,.2f} > EMA{cfg.ema.d1_slow} {d1s:,.2f}; "
                  f"H4 EMA{cfg.ema.h4_fast} {ef[k]:,.2f} > EMA{cfg.ema.h4_slow} {es[k]:,.2f}; "
                  f"H4 low {lo[k]:,.2f} touched EMA{cfg.ema.h4_fast}, closed {cl[k]:,.2f} above it "
                  f"and above previous high {hi[k - 1]:,.2f}. {size.note}")
        hold_k = k + cfg.risk.max_hold_h4_bars
        hold_deadline = h4["close_time"].iat[hold_k] if hold_k < len(h4) else None
        trade = simulate_trade(m5_vis, ei, entry, stop, tp, a, cfg, hold_deadline,
                               h4[["close_time", "ema_fast"]].iloc[k + 1:])
        if hold_deadline is None and trade.status == "open" and now is None:
            pass  # data ends before the holding limit; trade stays open
        sig = Signal(
            key=key, version=cfg.version, direction="BUY", episode_start=h4["time"].iat[ep_start],
            candle_open=h4["time"].iat[k], candle_close=t, signal_time=t, entry_bar_time=entry_bar_time,
            entry=entry, stop=stop, tp=tp, r_price=round(r, 5), atr=round(a, 5), spread=spread,
            ema_d1_fast=round(d1f, 5), ema_d1_slow=round(d1s, 5), ema_h4_fast=round(float(ef[k]), 5),
            ema_h4_slow=round(float(es[k]), 5), close=float(cl[k]), low=float(lo[k]), prev_high=float(hi[k - 1]),
            lots=size.lots, risk_money=size.risk_money, risk_pct=size.risk_pct,
            min_lot_risk_pct=size.min_lot_risk_pct, size_status=size.status, executable=size.executable,
            expiry_time=t + pd.Timedelta(minutes=cfg.risk.expiry_minutes), filters=fvals, reason=reason,
            trade=trade)
        signals.append(sig)
        signalled_keys.add(key)
        ep_signalled = True
        counts["signal"] = counts.get("signal", 0) + 1
        if trade.status == "closed":
            busy_until, busy_open = trade.exit_time, False
        else:
            busy_until, busy_open = None, True
        if log_from is None or t >= log_from:
            log.info("tp_signal", extra={"key": key, "entry": entry, "stop": stop, "tp": tp,
                                         "size_status": size.status, "lots": size.lots, "reason": reason})
    return ScanResult(signals, rejections, h4, d1, counts)


def _filters(cfg: TrendPullbackConfig, h4: pd.DataFrame, d1: pd.DataFrame, k: int, di: int,
             ep_start: int, t: pd.Timestamp, spread: float, m5_times: np.ndarray,
             m5_hour_ny: np.ndarray, m5_spread_px: np.ndarray) -> dict:
    """Value and pass/fail of every optional filter (recorded even when the filter is off).

    ``t`` is the entry-bar time: the relative-spread median uses M5 bars strictly before it
    in the same New York hour over the lookback window.
    """
    f = cfg.filters
    out: dict[str, dict] = {}
    a = float(h4["atr"].iat[k])

    lb = f.d1_ema200_slope.lookback_days
    if di - lb >= 0 and not np.isnan(d1["ema_slow"].iat[di - lb]):
        slope = float(d1["ema_slow"].iat[di] - d1["ema_slow"].iat[di - lb])
        out["d1_ema200_slope"] = {"value": round(slope, 4), "pass": bool(slope > 0)}
    else:
        out["d1_ema200_slope"] = {"value": None, "pass": False}

    gap = float((h4["ema_fast"].iat[k] - h4["ema_slow"].iat[k]) / a)
    out["h4_trend_strength"] = {"value": round(gap, 4), "pass": bool(gap >= f.h4_trend_strength.min_ema_gap_atr)}

    adx_v = h4["adx"].iat[k]
    out["adx"] = {"value": None if np.isnan(adx_v) else round(float(adx_v), 3),
                  "pass": bool(not np.isnan(adx_v) and adx_v >= f.adx.min)}

    rsi_v = h4["rsi"].iat[k]
    out["rsi"] = {"value": None if np.isnan(rsi_v) else round(float(rsi_v), 3),
                  "pass": bool(not np.isnan(rsi_v) and f.rsi.min <= rsi_v <= f.rsi.max)}

    pct = h4["atr_pct"].iat[k]
    out["atr_volatility"] = {"value": None if np.isnan(pct) else round(float(pct), 2),
                             "pass": bool(not np.isnan(pct) and f.atr_volatility.min_pct <= pct <= f.atr_volatility.max_pct)}

    sl = f.min_pullback_depth.swing_lookback_bars
    if ep_start - sl >= 0:
        swing = float(h4["high"].iloc[ep_start - sl:ep_start].max())
        depth = (swing - float(h4["low"].iloc[ep_start:k + 1].min())) / a
        out["min_pullback_depth"] = {"value": round(depth, 4), "pass": bool(depth >= f.min_pullback_depth.min_atr)}
    else:
        out["min_pullback_depth"] = {"value": None, "pass": False}

    start = (t - pd.Timedelta(days=f.relative_spread.lookback_days)).to_datetime64()
    i0 = int(np.searchsorted(m5_times, start, side="left"))
    i1 = int(np.searchsorted(m5_times, t.to_datetime64(), side="left"))
    hour = t.tz_convert("America/New_York").hour
    window = m5_spread_px[i0:i1][m5_hour_ny[i0:i1] == hour]
    if len(window):
        med = float(np.median(window))
        out["relative_spread"] = {"value": round(spread / med, 4) if med else None,
                                  "pass": bool(spread <= f.relative_spread.max_vs_median * med)}
    else:
        out["relative_spread"] = {"value": None, "pass": False}
    return out
