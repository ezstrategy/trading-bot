"""Candles used by the Orion strategy, all built from M5 so every timeframe shares one clock.

* **M5 input** is checked first: rows with missing/invalid prices or duplicated times are reported
  and excluded from decisions (never patched).
* **M15** candles are the three M5 candles opening at :00/:05/:10, :15/:20/:25 ... (UTC). An M15
  is ``complete`` only if all three exist; incomplete M15 candles are reported, never used.
* **D1** candles come from the shared day builder (:mod:`quant_engine.breakout.daily`, 17:00 New
  York boundary by default) and are final only at their official close time.
"""
from __future__ import annotations

from dataclasses import dataclass, field

import numpy as np
import pandas as pd

from ..breakout.daily import build_daily, day_close_time, trading_day

M15 = pd.Timedelta(minutes=15)
M5 = pd.Timedelta(minutes=5)
REQUIRED = ("time", "open", "high", "low", "close")


@dataclass
class DataIssues:
    """Data problems found while preparing candles (reported, never silently fixed)."""
    invalid_m5: int = 0
    duplicate_m5: int = 0
    incomplete_m15: int = 0
    notes: list[str] = field(default_factory=list)

    def to_dict(self) -> dict:
        return {"invalid_m5": self.invalid_m5, "duplicate_m5": self.duplicate_m5,
                "incomplete_m15": self.incomplete_m15, "notes": list(self.notes)}


def clean_m5(m5: pd.DataFrame, as_of: pd.Timestamp | None = None) -> tuple[pd.DataFrame, DataIssues]:
    """Closed, valid, time-sorted M5 candles plus a report of what was excluded and why.

    Excluded: candles not closed at ``as_of``; NaN/non-positive prices; ``high < max(open, close)``
    or ``low > min(open, close)``; repeated open times (all copies excluded, the true one is unknown).
    """
    issues = DataIssues()
    missing = [c for c in REQUIRED if c not in m5.columns]
    if missing:
        raise ValueError(f"M5 data lacks columns {missing}")
    df = m5.copy()
    df["time"] = pd.to_datetime(df["time"])
    if df["time"].dt.tz is None:
        raise ValueError("M5 times must be tz-aware UTC")
    df["time"] = df["time"].dt.tz_convert("UTC")
    if "spread" not in df.columns:
        df["spread"] = np.nan
    if as_of is not None:
        df = df[df["time"] + M5 <= pd.Timestamp(as_of)]
    df = df.sort_values("time", kind="stable")
    dup = df["time"].duplicated(keep=False)
    if dup.any():
        issues.duplicate_m5 = int(dup.sum())
        issues.notes.append(f"{int(dup.sum())} M5 rows share an open time; all excluded")
        df = df[~dup]
    o, h, l, c = (df[k].astype(float) for k in ("open", "high", "low", "close"))
    bad = (o.isna() | h.isna() | l.isna() | c.isna() | (o <= 0) | (h <= 0) | (l <= 0) | (c <= 0)
           | (h < np.maximum(o, c)) | (l > np.minimum(o, c)))
    if bad.any():
        issues.invalid_m5 = int(bad.sum())
        issues.notes.append(f"{int(bad.sum())} M5 rows have invalid prices; excluded")
        df = df[~bad]
    return df.reset_index(drop=True), issues


def build_m15(m5: pd.DataFrame, issues: DataIssues | None = None) -> pd.DataFrame:
    """M15 candles from clean M5 (UTC open ``time``; ``close_time`` = open + 15 min).

    ``spread`` is the spread (in MT5 points, as the input) of the last M5 inside the M15.
    Only complete candles (3 M5) are returned; the count of incomplete ones goes to ``issues``.
    """
    cols = ["time", "close_time", "open", "high", "low", "close", "spread"]
    if m5.empty:
        return pd.DataFrame(columns=cols)
    g = m5.assign(slot=m5["time"].dt.floor("15min")).groupby("slot", sort=True)
    out = pd.DataFrame({"open": g["open"].first(), "high": g["high"].max(), "low": g["low"].min(),
                        "close": g["close"].last(), "spread": g["spread"].last(), "n": g["time"].size()})
    out.index.name = "time"
    out = out.reset_index()
    complete = out["n"] == 3
    if issues is not None:
        issues.incomplete_m15 += int((~complete).sum())
    out = out[complete].reset_index(drop=True)
    out["close_time"] = out["time"] + M15
    return out[cols]


def build_d1(m5: pd.DataFrame, boundary: str, min_bars: int, as_of: pd.Timestamp | None) -> pd.DataFrame:
    """Final D1 candles (``close_time <= as_of``) from clean M5, via the shared day builder."""
    return build_daily(m5, boundary=boundary, min_bars=min_bars, as_of=as_of)


__all__ = ["DataIssues", "clean_m5", "build_m15", "build_d1", "trading_day", "day_close_time", "M5", "M15"]
