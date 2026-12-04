"""M30 candles built from M5, with completeness and in-session gap flags.

* An M30 candle (open at :00 or :30 UTC) is built only when **all six** of its M5 candles exist;
  otherwise the slot is missing (logged by the caller, never patched).
* Only M30 candles whose close (open + 30 min) is <= ``as_of`` are returned (no forming candle).
* ``gap_before[i]`` is True when at least one M30 slot inside normal market hours is missing
  between candle ``i-1`` and candle ``i``. The daily 17:00-18:00 New York break and the weekend
  (Fri 17:00 - Sun 18:00 New York) are closures, not gaps. Holidays without data show up as gaps,
  which is the conservative choice (a swing across them is not trusted).
"""
from __future__ import annotations

import numpy as np
import pandas as pd

NY = "America/New_York"
M30 = pd.Timedelta(minutes=30)
M5 = pd.Timedelta(minutes=5)
M30_COLUMNS = ["time", "open", "high", "low", "close", "spread", "gap_before"]


def market_open_at(t: pd.Timestamp) -> bool:
    """True when gold normally trades at UTC instant ``t`` (Sun 18:00 - Fri 17:00 New York,
    minus the daily 17:00-18:00 break)."""
    ny = pd.Timestamp(t).tz_convert(NY)
    wd, hm = ny.weekday(), ny.hour + ny.minute / 60
    if wd == 5 or (wd == 4 and hm >= 17) or (wd == 6 and hm < 18):
        return False
    return not (17 <= hm < 18)


def _slot_expected(open_time: pd.Timestamp) -> bool:
    return market_open_at(open_time) and market_open_at(open_time + M30 - pd.Timedelta(seconds=1))


def build_m30(m5: pd.DataFrame, point: float = 0.01, as_of: pd.Timestamp | None = None) -> tuple[pd.DataFrame, int]:
    """Aggregate M5 (UTC open ``time``) into complete M30 candles.

    Returns ``(m30, n_incomplete)``: the complete closed candles with columns
    :data:`M30_COLUMNS` (``spread`` = max M5 spread in price units, NaN if unknown) and the number
    of M30 slots skipped because an M5 candle was missing.
    """
    if m5.empty:
        return pd.DataFrame(columns=M30_COLUMNS), 0
    t = pd.DatetimeIndex(m5["time"])
    if t.tz is None:
        raise ValueError("M5 times must be tz-aware UTC")
    end = pd.Timestamp(as_of) if as_of is not None else t[-1] + M5
    sp = m5["spread"].to_numpy(float) * point if "spread" in m5 else np.full(len(m5), np.nan)
    df = pd.DataFrame({"slot": t.floor("30min"), "open": m5["open"].to_numpy(float),
                       "high": m5["high"].to_numpy(float), "low": m5["low"].to_numpy(float),
                       "close": m5["close"].to_numpy(float), "spread": sp})
    g = df.groupby("slot", sort=True)
    out = pd.DataFrame({"open": g["open"].first(), "high": g["high"].max(), "low": g["low"].min(),
                        "close": g["close"].last(), "spread": g["spread"].max(), "n": g["open"].size()})
    out.index.name = "time"
    out = out.reset_index()
    out = out[out["time"] + M30 <= end]
    n_incomplete = int((out["n"] < 6).sum())
    out = out[out["n"] == 6].drop(columns="n").reset_index(drop=True)
    out["gap_before"] = gap_flags(pd.DatetimeIndex(out["time"]))
    return out[M30_COLUMNS], n_incomplete


def gap_flags(times: pd.DatetimeIndex) -> np.ndarray:
    """``gap_before`` for consecutive M30 open times (see module docstring)."""
    n = len(times)
    out = np.zeros(n, dtype=bool)
    if n < 2:
        return out
    d = times[1:] - times[:-1]                     # unit-safe (pandas may store us or ns)
    for i in np.flatnonzero(d > M30) + 1:
        slot = times[i - 1] + M30
        while slot < times[i]:
            if _slot_expected(slot):
                out[i] = True
                break
            slot += M30
    return out


def expected_slots(start: pd.Timestamp, end: pd.Timestamp) -> int:
    """Number of M30 slots inside normal market hours in ``[start, end)`` (for coverage reports)."""
    rng = pd.date_range(pd.Timestamp(start).floor("30min"), pd.Timestamp(end), freq="30min", inclusive="left")
    if len(rng) == 0:
        return 0
    ny = rng.tz_convert(NY)
    wd = ny.weekday.to_numpy()
    hm = ny.hour.to_numpy() + ny.minute.to_numpy() / 60
    closed = (wd == 5) | ((wd == 4) & (hm >= 17)) | ((wd == 6) & (hm < 18)) | ((hm >= 17) & (hm < 18))
    # slot must also end inside the session: 16:30 slot ends 17:00 -> still fine (end exclusive)
    return int((~closed).sum())
