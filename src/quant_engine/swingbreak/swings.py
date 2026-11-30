"""Confirmed fractal swing highs on M30 (spec section 1). Append-only: never repaints.

Candle ``i`` (position in the series of existing complete M30 candles) is a swing high when:

(a) ``i - left >= 0`` and candle ``i + right`` exists (and is closed);
(b) ``High[i] > max(High[i-left .. i-1])`` (strictly higher than every left candle);
(c) ``High[i] >= max(High[i+1 .. i+right])`` with ``tie_rule: first_of_plateau`` (a flat top
    gives exactly one swing, at its first candle), or ``>`` with ``tie_rule: strict``;
(d) no in-session data gap inside ``[i-left, i+right]`` (``reject_on_data_gap``);
(e) optional depth: ``High[i] - min(Low[i+1 .. i+right]) >= min_depth_atr * ATR[i+right]``.

The swing is **known** at the close of candle ``i + right`` (``known_at``) and must never be used
before that. Nothing after ``known_at`` enters the test, so a confirmed swing can never change.
"""
from __future__ import annotations

from dataclasses import asdict, dataclass

import numpy as np
import pandas as pd
from numpy.lib.stride_tricks import sliding_window_view

from .bars import M30
from .config import SwingSettings

CONFIRMED, REJECTED = "confirmed", "rejected"


@dataclass(frozen=True)
class Swing:
    """One swing-high candidate that passed (a)-(c)."""
    idx: int                      # M30 row of the swing candle
    time: pd.Timestamp            # its open time (UTC)
    level: float                  # its high (bid)
    confirm_idx: int              # idx + right
    known_at: pd.Timestamp        # close time of the confirm candle (UTC)
    depth: float                  # High[i] - min(Low[i+1 .. i+right])
    status: str                   # confirmed | rejected
    reason: str = ""              # data_gap | depth (rejected only)

    @property
    def key(self) -> str:
        return f"{self.time.isoformat()}|{self.level:.5f}"

    def to_dict(self) -> dict:
        d = asdict(self)
        d["time"], d["known_at"] = self.time.isoformat(), self.known_at.isoformat()
        d["key"] = self.key
        return d


def _rolling_max(x: np.ndarray, w: int) -> np.ndarray:
    """max of x[k .. k+w-1] for each start k (length n-w+1)."""
    return sliding_window_view(x, w).max(axis=1)


def _rolling_min(x: np.ndarray, w: int) -> np.ndarray:
    return sliding_window_view(x, w).min(axis=1)


def find_swings(m30: pd.DataFrame, s: SwingSettings, atr: np.ndarray | None = None) -> list[Swing]:
    """All swing-high candidates of ``m30`` (complete, closed candles), sorted by ``known_at``.

    ``atr`` (aligned with ``m30``) is needed only when ``s.min_depth_atr > 0``.
    """
    n = len(m30)
    L, R = s.left, s.right
    if n < L + R + 1:
        return []
    h = m30["high"].to_numpy(float)
    lo = m30["low"].to_numpy(float)
    t = pd.DatetimeIndex(m30["time"])
    gap = m30["gap_before"].to_numpy(bool) if "gap_before" in m30 else np.zeros(n, bool)
    idx = np.arange(L, n - R)
    left_max = _rolling_max(h, L)[idx - L]            # max h[i-L .. i-1]
    right_max = _rolling_max(h, R)[idx + 1]           # max h[i+1 .. i+R]
    right_min = _rolling_min(lo, R)[idx + 1]
    hi = h[idx]
    ok = hi > left_max
    ok &= (hi >= right_max) if s.tie_rule == "first_of_plateau" else (hi > right_max)
    # gap inside window: any gap_before[k] for k in (i-L, i+R]
    gcum = np.r_[0, np.cumsum(gap)]
    gaps_in = gcum[idx + R + 1] - gcum[idx - L + 1]
    out = []
    for j in np.flatnonzero(ok):
        i = int(idx[j])
        depth = float(hi[j] - right_min[j])
        status, reason = CONFIRMED, ""
        if s.reject_on_data_gap and gaps_in[j] > 0:
            status, reason = REJECTED, "data_gap"
        elif s.min_depth_atr > 0:
            a = float(atr[i + R]) if atr is not None else float("nan")
            if not np.isfinite(a) or depth < s.min_depth_atr * a:
                status, reason = REJECTED, "depth"
        out.append(Swing(i, t[i], float(hi[j]), i + R, t[i + R] + M30, depth, status, reason))
    out.sort(key=lambda x: (x.confirm_idx, x.idx))
    return out


def known_at(swings: list[Swing], when: pd.Timestamp) -> list[Swing]:
    """Confirmed swings that are known at instant ``when`` (``known_at <= when``)."""
    w = pd.Timestamp(when)
    return [x for x in swings if x.status == CONFIRMED and x.known_at <= w]
