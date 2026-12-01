"""H4 and D1 candles built from M5, aligned to the 17:00 New York trading day.

Why build them here instead of reading MT5's H4/D1: the trading-day boundary must be
explicit and DST-correct, and every candle needs an exact ``close_time`` and a count of
the M5 bars inside it, so the rules can refuse forming or thin candles.

Alignment (``day_boundary: ny_close``): trading day D runs from 17:00 New York on the
previous calendar day to 17:00 New York on D. Sunday-evening trading belongs to
Monday. H4 candles open at 17:00, 21:00, 01:00, 05:00, 09:00 and 13:00 New York,
which is 00/04/08/12/16/20 on a GMT+2/+3 broker server, i.e. the broker's own H4.
GUESS: the owner's broker uses that server time; ``alignment_report`` checks it
against MT5's H4 on the owner's PC.

All inputs and outputs are UTC (tz-aware). ``time`` is the candle OPEN time.
"""
from __future__ import annotations

import numpy as np
import pandas as pd

NY = "America/New_York"
M5 = pd.Timedelta(minutes=5)
H4 = pd.Timedelta(hours=4)
SLOTS_PER_DAY = 6

BAR_OUT = ["time", "close_time", "open", "high", "low", "close", "spread", "m5_count",
           "trading_day", "slot"]


def _shift_and_tz(day_boundary: str) -> tuple[pd.Timedelta, str]:
    if day_boundary == "ny_close":
        return pd.Timedelta(hours=7), NY        # 17:00 NY + 7h = next day 00:00
    if day_boundary == "utc_midnight":
        return pd.Timedelta(0), "UTC"
    raise ValueError(f"unknown day_boundary {day_boundary!r}")


def _to_utc_from_local(local_naive: pd.Series, tz: str) -> pd.Series:
    return (local_naive.dt.tz_localize(tz, ambiguous=False, nonexistent="shift_forward")
            .dt.tz_convert("UTC"))


def label_m5(m5: pd.DataFrame, day_boundary: str = "ny_close") -> pd.DataFrame:
    """Add ``trading_day`` (date), ``slot`` (0-5 H4 slot of that day) and ``h4_open`` (UTC)."""
    shift, tz = _shift_and_tz(day_boundary)
    local = m5["time"].dt.tz_convert(tz).dt.tz_localize(None)
    shifted = local + shift
    out = m5.copy()
    out["trading_day"] = shifted.dt.normalize()
    out["slot"] = (shifted.dt.hour // 4).astype(int)
    h4_local = shifted.dt.floor("4h") - shift
    out["h4_open"] = _to_utc_from_local(h4_local, tz)
    return out


def closed_m5(m5: pd.DataFrame, now: pd.Timestamp | None) -> pd.DataFrame:
    """M5 candles that are final at ``now`` (open + 5 min <= now). ``None`` = all."""
    if now is None or m5.empty:
        return m5
    return m5.loc[m5["time"] + M5 <= pd.Timestamp(now)].reset_index(drop=True)


def _aggregate(lab: pd.DataFrame, key: str) -> pd.DataFrame:
    g = lab.groupby(key, sort=True)
    return pd.DataFrame({
        "open": g["open"].first(), "high": g["high"].max(), "low": g["low"].min(),
        "close": g["close"].last(), "spread": g["spread"].max(), "m5_count": g["open"].size(),
        "trading_day": g["trading_day"].first(), "slot": g["slot"].first(),
    })


def build_h4(m5: pd.DataFrame, now: pd.Timestamp | None = None,
             day_boundary: str = "ny_close") -> pd.DataFrame:
    """Completed H4 candles from M5 as known at ``now``.

    A candle is included only when ``close_time = open + 4h <= now``; the forming
    candle never appears. Only closed M5 bars are used.
    """
    m5 = closed_m5(m5, now)
    if m5.empty:
        return pd.DataFrame(columns=BAR_OUT)
    lab = label_m5(m5, day_boundary)
    h4 = _aggregate(lab, "h4_open").reset_index().rename(columns={"h4_open": "time"})
    h4["close_time"] = h4["time"] + H4
    if now is not None:
        h4 = h4.loc[h4["close_time"] <= pd.Timestamp(now)]
    return h4[BAR_OUT].reset_index(drop=True)


def build_d1(m5: pd.DataFrame, now: pd.Timestamp | None = None,
             day_boundary: str = "ny_close") -> pd.DataFrame:
    """Completed D1 candles (trading days) from M5 as known at ``now``.

    ``time`` = 17:00 NY of the previous calendar day, ``close_time`` = 17:00 NY of the
    trading day (exact, DST-correct). A day is included only once ``close_time <= now``.
    """
    m5 = closed_m5(m5, now)
    if m5.empty:
        return pd.DataFrame(columns=BAR_OUT)
    shift, tz = _shift_and_tz(day_boundary)
    lab = label_m5(m5, day_boundary)
    d1 = _aggregate(lab, "trading_day").reset_index(drop=True)
    d1["time"] = _to_utc_from_local(d1["trading_day"] - shift, tz)
    d1["close_time"] = _to_utc_from_local(d1["trading_day"] + pd.Timedelta(days=1) - shift, tz)
    if now is not None:
        d1 = d1.loc[d1["close_time"] <= pd.Timestamp(now)]
    return d1[BAR_OUT].reset_index(drop=True)


def session_index(trading_day: pd.Series, slot: pd.Series) -> np.ndarray:
    """Running H4 slot number counted over weekdays only (Mon-Fri trading days).

    Two H4 candles are consecutive when their indices differ by exactly 1, which
    treats the weekend and the daily 17:00-18:00 NY break as normal, while a missing
    candle on a trading day (or a holiday) shows up as a gap.
    """
    days = pd.to_datetime(trading_day).dt.tz_localize(None).values.astype("datetime64[D]")
    bd = np.busday_count(np.datetime64("2000-01-03"), days)
    return bd * SLOTS_PER_DAY + np.asarray(slot, dtype=int)


def trading_day_of(ts: pd.Timestamp, day_boundary: str = "ny_close") -> pd.Timestamp:
    """Trading day (naive date) that the instant ``ts`` belongs to."""
    shift, tz = _shift_and_tz(day_boundary)
    return (pd.Timestamp(ts).tz_convert(tz).tz_localize(None) + shift).normalize()


def is_friday_close(close_time: pd.Timestamp, day_boundary: str = "ny_close") -> bool:
    """True if ``close_time`` is exactly the end of a Friday trading day (weekend follows)."""
    ts = pd.Timestamp(close_time)
    day = trading_day_of(ts - pd.Timedelta(minutes=1), day_boundary)
    return trading_day_of(ts, day_boundary) != day and day.dayofweek == 4


def alignment_report(built_h4: pd.DataFrame, broker_h4: pd.DataFrame, tol: float = 0.011) -> dict:
    """Compare our H4 with the broker's MT5 H4 (both UTC). Run on the owner's PC.

    Returns the share of broker candles whose open time exists in ours and whose OHLC
    agree within ``tol``. A low match rate means the broker's server day is not the
    17:00 NY boundary and ``day_boundary`` must be revisited before any backtest.
    """
    merged = broker_h4.merge(built_h4, on="time", suffixes=("_b", "_o"))
    if broker_h4.empty:
        return {"broker_bars": 0, "time_match": 0.0, "ohlc_match": 0.0}
    ok = np.ones(len(merged), dtype=bool)
    for c in ("open", "high", "low", "close"):
        ok &= (merged[f"{c}_b"] - merged[f"{c}_o"]).abs().to_numpy() <= tol
    return {"broker_bars": int(len(broker_h4)),
            "time_match": round(len(merged) / len(broker_h4), 4),
            "ohlc_match": round(float(ok.mean()) if len(merged) else 0.0, 4)}
