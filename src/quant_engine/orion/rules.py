"""Orion-inspired breakout rules: candles as of a time -> signals and rejected setups.

This is a pure function of the data (no I/O, no clock): the paper service and any later backtest
call the same :func:`scan`, so live and historical signals follow identical rules.

Decision timeline for an M15 candle that closes at ``t`` inside trading day ``D``:

* Trend: ``Close(D-1)`` vs ``SMA200`` of D1 closes up to and including ``D-1`` (both final at the
  start of day ``D``, so they are known at ``t``).
* Levels: ``PDH`` / ``PDL`` = high / low of day ``D-1``.
* Breakout: the M15 candle (final at ``t``) closes strictly beyond the level.
* Entry: the M5 candle that opens at ``t`` (the next available M5 open, up to
  ``entry_max_delay_minutes`` later). Only its OPEN price is used, which is known at its open.
* ATR: Wilder ATR of completed M15 candles up to and including the breakout candle.

See ``docs/ORION_STRATEGY.md`` for the full rules and every decision.
"""
from __future__ import annotations

from dataclasses import asdict, dataclass, field
from typing import Callable

import numpy as np
import pandas as pd

from .bars import M5, DataIssues, build_d1, build_m15, clean_m5, day_close_time, trading_day
from .config import OrionConfig
from .indicators import atr_percentile, sma, wilder_atr

NY = "America/New_York"
BUY, SELL = "BUY", "SELL"
STRATEGY_ID = "orion"

# rejection codes (documented in docs/ORION_STRATEGY.md)
NO_TREND, COUNTER_TREND, GAP_OPEN, DUPLICATE = "trend_none", "counter_trend", "gap_open", "duplicate"
PREV_DAY_MISSING, INCOMPLETE_DATA, SMA_INSUFFICIENT = "prev_day_missing", "incomplete_data", "sma_data_insufficient"
ATR_WARMUP, AFTER_CUTOFF, MISSING_ENTRY = "atr_warmup", "after_cutoff", "missing_entry_bar"
SPREAD_WIDE, SPREAD_VS_STOP = "spread_wide", "spread_vs_stop"
F_ATR_BAND, F_MIN_DIST, F_FALSE_BREAKOUT = "filter_atr_band", "filter_min_breakout_distance", "filter_false_breakout"
F_NEWS, F_SESSION = "filter_news", "filter_session"

NewsLookup = Callable[[pd.Timestamp], "str | None"]


@dataclass
class Quote:
    """Live bid/ask observed at ``time`` (used only when the entry M5 candle is not in the data yet)."""
    time: pd.Timestamp
    bid: float
    ask: float


@dataclass
class OrionSignal:
    """A generated signal (needs the owner's manual approval; nothing is ever executed)."""
    key: str
    direction: str
    day: str                         # trading day D (YYYY-MM-DD)
    breakout_open_time: pd.Timestamp  # M15 open (UTC)
    breakout_close_time: pd.Timestamp  # M15 close (UTC) = decision time
    signal_time: pd.Timestamp        # open of the entry M5 candle (UTC)
    level_name: str                  # PDH | PDL
    level: float
    breakout_close: float
    entry: float                     # BUY: ask at the M5 open; SELL: bid at the M5 open
    entry_source: str                # m5_open | live_quote
    stop: float
    target: float
    risk_price: float                # 1R in price units
    rr: float
    atr: float
    sma: float
    prev_close: float
    spread: float                    # price units
    expires_at: pd.Timestamp
    max_hold_until: pd.Timestamp
    force_close_at: pd.Timestamp
    reason: str
    checks: dict = field(default_factory=dict)
    strategy: str = STRATEGY_ID
    version: str = ""
    rule_hash: str = ""

    def to_dict(self) -> dict:
        d = asdict(self)
        return {k: (v.isoformat() if isinstance(v, pd.Timestamp) else v) for k, v in d.items()}


@dataclass
class Rejection:
    """A breakout setup that did not become a signal, with its reason code."""
    key: str
    direction: str
    day: str
    time: pd.Timestamp               # decision time (M15 close)
    code: str
    detail: str
    level: float | None = None
    strategy: str = STRATEGY_ID
    version: str = ""

    def to_dict(self) -> dict:
        d = asdict(self)
        d["time"] = self.time.isoformat()
        return d


@dataclass
class DayState:
    """Trend and levels of one trading day as seen at its start."""
    day: str
    trend: str                       # BULL | BEAR | NONE
    block: str | None                # day-wide problem code, if any
    pdh: float | None = None
    pdl: float | None = None
    prev_close: float | None = None
    sma: float | None = None
    gap: str | None = None           # up | down | None


@dataclass
class ScanResult:
    signals: list[OrionSignal] = field(default_factory=list)
    rejections: list[Rejection] = field(default_factory=list)
    days: list[DayState] = field(default_factory=list)
    issues: DataIssues = field(default_factory=DataIssues)
    as_of: pd.Timestamp | None = None
    undecided: list[str] = field(default_factory=list)   # breakouts waiting for their entry candle


def _ny_time_on(day: pd.Timestamp, hhmm: str) -> pd.Timestamp:
    """UTC moment of ``hhmm`` New York time on the calendar date of trading day ``day``."""
    h, m = (int(x) for x in hhmm.split(":"))
    return (pd.Timestamp(day).normalize() + pd.Timedelta(hours=h, minutes=m)).tz_localize(NY).tz_convert("UTC")


def _holidays(cfg: OrionConfig, years: range) -> list[np.datetime64]:
    return [np.datetime64(f"{y}-{md}") for y in years for md in cfg.day.holidays_mmdd]


def _in_windows(t: pd.Timestamp, windows: list[str]) -> bool:
    minute = t.hour * 60 + t.minute
    for w in windows:
        a, _, b = w.partition("-")
        lo = int(a[:2]) * 60 + int(a[3:])
        hi = int(b[:2]) * 60 + int(b[3:])
        if (lo <= minute < hi) if lo <= hi else (minute >= lo or minute < hi):
            return True
    return False


def _day_states(d1: pd.DataFrame, days: list[pd.Timestamp], cfg: OrionConfig) -> dict[pd.Timestamp, DayState]:
    """Trend/levels for each trading day in ``days`` using only D1 candles that closed before it."""
    out: dict[pd.Timestamp, DayState] = {}
    if d1.empty:
        for d in days:
            out[d] = DayState(str(d.date()), "NONE", PREV_DAY_MISSING)
        return out
    d1days = pd.DatetimeIndex(d1["day"])
    closes = d1["close"].to_numpy(float)
    avg = sma(closes, cfg.trend.sma_period)
    incomplete = pd.Series(~d1["complete"].to_numpy(bool)).rolling(cfg.trend.sma_period, min_periods=1).sum().to_numpy()
    years = range(d1days[0].year - 1, max(d.year for d in days) + 2) if days else range(0)
    hol = _holidays(cfg, years)
    for d in days:
        j = d1days.searchsorted(d) - 1          # last D1 strictly before day D
        if j < 0:
            out[d] = DayState(str(d.date()), "NONE", PREV_DAY_MISSING)
            continue
        prev = d1.iloc[j]
        st = DayState(str(d.date()), "NONE", None, float(prev["high"]), float(prev["low"]), float(prev["close"]),
                      None if np.isnan(avg[j]) else float(avg[j]))
        # weekdays strictly between D-1 and D that are not configured holidays = missing sessions
        missing = int(np.busday_count(np.datetime64(d1days[j].date()) + np.timedelta64(1, "D"),
                                      np.datetime64(d.date()), holidays=hol))
        if missing > 0:
            st.block = PREV_DAY_MISSING
        elif not bool(prev["complete"]):
            st.block = INCOMPLETE_DATA
        elif np.isnan(avg[j]) or incomplete[j] > cfg.trend.max_incomplete_days_in_window:
            st.block = SMA_INSUFFICIENT
        else:
            if cfg.trend.test == "close":
                up, down = prev["close"] > avg[j], prev["close"] < avg[j]
            else:
                up, down = prev["low"] > avg[j], prev["high"] < avg[j]
            st.trend = "BULL" if up else "BEAR" if down else "NONE"
            if st.trend == "NONE":
                st.block = NO_TREND
        out[d] = st
    return out


def scan(m5: pd.DataFrame, cfg: OrionConfig, as_of: pd.Timestamp | None = None, *, point: float = 0.01,
         news: NewsLookup | None = None, quote: Quote | None = None) -> ScanResult:
    """Replay the Orion rules over ``m5`` as they would have been decided up to ``as_of``.

    ``m5``: MT5 M5 candles (UTC open ``time``, bid OHLC, ``spread`` in points). Only candles closed
    at ``as_of`` are used (default: the close of the last candle). ``news`` returns a description
    when a news blackout covers a time (used only if the news filter is on). ``quote`` supplies the
    live entry price when the entry M5 candle is not in the data yet.
    """
    m5c, issues = clean_m5(m5, as_of)
    res = ScanResult(issues=issues)
    if m5c.empty:
        return res
    as_of = pd.Timestamp(as_of) if as_of is not None else m5c["time"].iat[-1] + M5
    res.as_of = as_of
    b = cfg.day.boundary
    d1 = build_d1(m5c, b, cfg.day.min_m5_bars_per_day, as_of)
    m15 = build_m15(m5c, issues)
    if m15.empty:
        return res
    ex, en, g, fl = cfg.exit, cfg.entry, cfg.guards, cfg.filters
    hi, lo, cl, op = (m15[k].to_numpy(float) for k in ("high", "low", "close", "open"))
    atr = wilder_atr(hi, lo, cl, ex.atr_period)
    atr[: ex.atr_warmup_bars - 1] = np.nan
    pct = (atr_percentile(atr, pd.DatetimeIndex(m15["time"]), pd.Timedelta(days=fl.atr_band.lookback_days))
           if fl.atr_band.enabled else None)
    m15_day = trading_day(pd.DatetimeIndex(m15["time"]), b)
    m5_day = trading_day(pd.DatetimeIndex(m5c["time"]), b)
    first_open = pd.Series(m5c["open"].to_numpy(float), index=m5_day).groupby(level=0).first()
    m5_times = pd.DatetimeIndex(m5c["time"])
    m5_open = m5c["open"].to_numpy(float)
    m5_spread = m5c["spread"].to_numpy(float)
    days = sorted(set(m15_day))
    states = _day_states(d1, days, cfg)
    res.days = [states[d] for d in days]
    tag = f"{STRATEGY_ID}|{cfg.version}"
    rh = cfg.rule_hash()

    def spread_price(points: float) -> float:
        sp = points * point if np.isfinite(points) else 0.0
        return max(sp, g.spread_floor)

    for d in days:
        st = states[d]
        dstr = str(d.date())
        if st.pdh is None:                      # no previous day at all: levels unknown
            continue
        open_d = float(first_open.get(d, np.nan))
        st.gap = "up" if open_d > st.pdh else "down" if open_d < st.pdl else None
        cutoff = _ny_time_on(d, en.last_signal_ny)
        force_close = _ny_time_on(d, ex.force_close_ny)
        if force_close >= day_close_time(pd.DatetimeIndex([d]), b)[0]:
            force_close = day_close_time(pd.DatetimeIndex([d]), b)[0] - M5
        idx = np.flatnonzero(m15_day == d)
        for side in (BUY, SELL):
            level = st.pdh if side == BUY else st.pdl
            armed, fired, pending, dup_logged, dup_count = True, 0, None, None, 0
            last_was_signal = False
            for i in idx:
                t = m15["close_time"].iat[i]
                beyond = (cl[i] > level) if side == BUY else (cl[i] < level)
                if not armed:
                    if beyond:
                        dup_count += 1
                        if last_was_signal and dup_logged is None:
                            dup_logged = Rejection(f"{tag}|{side}|{dstr}|{t.isoformat()}|{DUPLICATE}", side, dstr, t,
                                                   DUPLICATE, "", level, version=cfg.version)
                            res.rejections.append(dup_logged)
                    elif en.rearm == "after_close_inside" and fired <= en.max_rearms:
                        armed = True
                    continue
                confirmed = False
                if pending is not None:              # two_closes: this close decides
                    first_t = m15["close_time"].iat[pending]
                    pending = None
                    if not beyond:
                        res.rejections.append(Rejection(
                            f"{tag}|{side}|{dstr}|{t.isoformat()}|{F_FALSE_BREAKOUT}", side, dstr, t, F_FALSE_BREAKOUT,
                            f"breakout close at {first_t.isoformat()} not confirmed by the next M15 close",
                            level, version=cfg.version))
                        armed, last_was_signal = False, False
                        continue
                    confirmed = True
                elif not beyond:
                    continue
                # ---- a breakout setup on this side
                code, detail = None, ""
                if st.block:
                    code = st.block
                    detail = {NO_TREND: "previous D1 close equals the SMA", PREV_DAY_MISSING: "previous trading day missing",
                              INCOMPLETE_DATA: "previous D1 built from too few M5 candles",
                              SMA_INSUFFICIENT: "not enough complete D1 candles for the SMA"}.get(st.block, "")
                elif (side == BUY) != (st.trend == "BULL"):
                    code, detail = COUNTER_TREND, f"trend is {st.trend}"
                elif en.skip_gap_breakouts and st.gap == ("up" if side == BUY else "down"):
                    code, detail = GAP_OPEN, f"day opened at {open_d:.2f}, beyond the level {level:.2f}"
                if code is None and not confirmed and fl.false_breakout.enabled \
                        and fl.false_breakout.mode == "two_closes":
                    pending = i                       # wait for the next M15 close
                    continue
                if code is None:
                    out = _evaluate(side, i, t, d, dstr, level, st, m15, atr, pct, cfg, cutoff, force_close,
                                    m5_times, m5_open, m5_spread, spread_price, as_of, news, quote, tag, rh, fired)
                    if out is None:                   # entry candle not known yet: decide next time
                        res.undecided.append(f"{tag}|{side}|{dstr}")
                        break
                    if isinstance(out, OrionSignal):
                        res.signals.append(out)
                        armed, fired, last_was_signal, dup_logged = False, fired + 1, True, None
                        continue
                    code, detail = out
                res.rejections.append(Rejection(f"{tag}|{side}|{dstr}|{t.isoformat()}|{code}", side, dstr, t, code,
                                                detail, level, version=cfg.version))
                armed, last_was_signal = False, False
            if dup_logged is not None and dup_count > 1:
                dup_logged.detail = f"{dup_count} later M15 closes beyond the level ignored (one signal per breakout)"
            elif dup_logged is not None:
                dup_logged.detail = "later M15 close beyond the level ignored (one signal per breakout)"
    res.signals.sort(key=lambda s: s.signal_time)
    res.rejections.sort(key=lambda r: r.time)
    return res


def _evaluate(side, i, t, d, dstr, level, st, m15, atr, pct, cfg, cutoff, force_close, m5_times, m5_open, m5_spread,
              spread_price, as_of, news, quote, tag, rule_hash, fired):
    """Guards and filters for one breakout; returns a signal, a (code, detail) rejection, or
    ``None`` when the entry M5 candle is not known yet."""
    ex, en, g, fl = cfg.exit, cfg.entry, cfg.guards, cfg.filters
    sgn = 1 if side == BUY else -1
    close, hi, lo = float(m15["close"].iat[i]), float(m15["high"].iat[i]), float(m15["low"].iat[i])
    checks: dict = {"filters_on": fl.enabled()}
    if t > cutoff:
        return AFTER_CUTOFF, f"after the {en.last_signal_ny} NY cut-off"
    a = atr[i]
    if not np.isfinite(a) or a <= 0:
        return ATR_WARMUP, f"fewer than {ex.atr_warmup_bars} completed M15 candles for the ATR"
    checks["atr"] = round(float(a), 4)
    if fl.session.enabled and not _in_windows(t, fl.session.windows_utc):
        return F_SESSION, f"{t:%H:%M} UTC outside {fl.session.windows_utc}"
    if fl.news.enabled and news is not None:
        hit = news(t)
        if hit:
            return F_NEWS, str(hit)
    if fl.min_breakout_distance.enabled:
        dist = sgn * (close - level)
        checks["breakout_distance_atr"] = round(dist / a, 3)
        if dist < fl.min_breakout_distance.atr_mult * a:
            return F_MIN_DIST, f"close only {dist:.2f} beyond the level (< {fl.min_breakout_distance.atr_mult} x ATR)"
    if fl.false_breakout.enabled and fl.false_breakout.mode == "strong_close":
        rng = hi - lo
        pos = (close - lo) / rng if rng > 0 else 0.5
        strong = pos >= 1 - fl.false_breakout.strong_close_fraction if side == BUY \
            else pos <= fl.false_breakout.strong_close_fraction
        checks["close_position_in_range"] = round(pos, 3)
        if not strong:
            return F_FALSE_BREAKOUT, f"close not in the outer {fl.false_breakout.strong_close_fraction:.0%} of the candle"
    if fl.atr_band.enabled:
        p = pct[i] if pct is not None else np.nan
        checks["atr_percentile"] = None if not np.isfinite(p) else round(float(p), 1)
        if not np.isfinite(p) or p < fl.atr_band.min_pct or p > fl.atr_band.max_pct:
            return F_ATR_BAND, f"ATR percentile {p:.0f} outside {fl.atr_band.min_pct:g}-{fl.atr_band.max_pct:g}"
    # entry: the next available M5 open within the allowed delay
    latest = t + pd.Timedelta(minutes=en.entry_max_delay_minutes)
    k = m5_times.searchsorted(t)
    if k < len(m5_times) and m5_times[k] <= latest:
        bid, spread, et, src = float(m5_open[k]), spread_price(m5_spread[k]), m5_times[k], "m5_open"
    elif quote is not None and t <= pd.Timestamp(quote.time) <= latest:
        spread = max(float(quote.ask) - float(quote.bid), g.spread_floor)
        bid, et, src = float(quote.bid), pd.Timestamp(quote.time), "live_quote"
    elif as_of < latest + M5:
        return None
    else:
        return MISSING_ENTRY, f"no M5 candle opened within {en.entry_max_delay_minutes} min after the breakout"
    entry = bid + spread if side == BUY else bid
    r = ex.stop_atr_mult * a
    stop, target = entry - sgn * r, entry + sgn * ex.target_r * r
    checks.update(spread=round(spread, 4), stop_distance=round(r, 4))
    if spread > g.max_spread:
        return SPREAD_WIDE, f"spread {spread:.2f} > max {g.max_spread:.2f}"
    if spread > g.max_spread_pct_of_stop / 100 * r:
        return SPREAD_VS_STOP, f"spread {spread:.2f} is more than {g.max_spread_pct_of_stop:g}% of the stop distance {r:.2f}"
    above = "above" if side == BUY else "below"
    lname = "PDH" if side == BUY else "PDL"
    word = "high" if side == BUY else "low"
    reason = (f"{side}: previous D1 close {st.prev_close:.2f} {above} SMA{cfg.trend.sma_period} {st.sma:.2f}; "
              f"M15 {m15['time'].iat[i]:%Y-%m-%d %H:%M} UTC closed {close:.2f} {above} the previous day's {word} "
              f"{level:.2f}; entry at the next M5 open {et:%H:%M} UTC; stop {ex.stop_atr_mult:g} x ATR(M15) "
              f"{a:.2f}, target {ex.target_r:g}R")
    return OrionSignal(
        key=f"{tag}|{side}|{dstr}|{fired}", direction=side, day=dstr, breakout_open_time=m15["time"].iat[i],
        breakout_close_time=t, signal_time=et, level_name=lname, level=float(level), breakout_close=close,
        entry=round(entry, 5), entry_source=src, stop=round(stop, 5), target=round(target, 5),
        risk_price=round(r, 5), rr=float(ex.target_r), atr=round(float(a), 5), sma=float(st.sma),
        prev_close=float(st.prev_close), spread=round(spread, 5),
        expires_at=et + pd.Timedelta(minutes=cfg.signal.expiry_minutes),
        max_hold_until=et + pd.Timedelta(hours=ex.max_holding_hours), force_close_at=force_close,
        reason=reason, checks=checks, version=cfg.version, rule_hash=rule_hash)
