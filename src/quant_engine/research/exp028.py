"""EXP-028: buy the bounce off the Asian range low (owner's idea, 07 Dec 2026). Research only, signals only.

Plan (written before this code): docs/EXPERIMENT_LOG.md, EXP-028. Eight fixed versions, nothing tuned:
confirmation C1 (wick below the range low, close back inside) or C2 (touch within 10% of the range width
plus a bullish close), target = other side of the range or 2R, with or without the live H4 trend filter.
Sells are the mirror on the range high and are reported separately.

    PYTHONPATH=src python -m quant_engine.research.exp028 --m5 data/raw/XAUUSD/M5.parquet --out reports/exp028

No look-ahead: the Asian range (20:00-01:00 New York) is complete before the first signal candle closes
(01:05 NY); signals use closed M5 candles only; entry is the next M5 open; the H4 trend is the one of the
last H4 candle closed by 01:00 NY. Simulator and metrics are reused from EXP-025 (spread $0.08 minimum).
"""
from __future__ import annotations

import argparse
import json
from dataclasses import dataclass, replace
from pathlib import Path

import numpy as np
import pandas as pd

from quant_engine.research.exp025 import Params as SimParams
from quant_engine.research.exp025 import prepare, simulate, windows
from quant_engine.strategy.regime import BULLISH, BEARISH, trend_regime_series

NY = "America/New_York"


@dataclass(frozen=True)
class Rules:
    """Fixed EXP-028 settings (from the pre-registered plan)."""

    range_start_min: int = 20 * 60   # NY time, evening before
    range_end_min: int = 1 * 60      # NY time; last range candle opens 00:55
    last_signal_close_min: int = 12 * 60
    min_range_candles: int = 50
    touch_frac: float = 0.10
    buffer_pct: float = 0.02
    target_r: float = 2.0
    regime_ema: int = 50
    regime_slope_bars: int = 10
    regime_min_slope_atr: float = 0.5
    placebo_draws: int = 200
    seed: int = 28


def h4_from_m5(df: pd.DataFrame) -> pd.DataFrame:
    """H4 candles in broker alignment (17:00 NY day start, 4-hour blocks) built from M5 candles."""
    ny = df["ny"].dt.tz_localize(None)
    shifted = ny + pd.Timedelta(hours=7)
    blk = (shifted - shifted.dt.normalize()).dt.total_seconds() // 14400
    start = shifted.dt.normalize() + pd.to_timedelta(blk * 4 - 7, unit="h")
    g = df.groupby(start.to_numpy()).agg(open=("open", "first"), high=("high", "max"), low=("low", "min"),
                                         close=("close", "last"))
    g.index = pd.DatetimeIndex(g.index).tz_localize(NY, ambiguous="NaT", nonexistent="shift_forward").tz_convert("UTC")
    g = g[g.index.notna()]
    return g.rename_axis("time").reset_index()


def trend_at(h4: pd.DataFrame, when: pd.Series, r: Rules) -> np.ndarray:
    """Live-engine H4 trend of the last H4 candle closed at each time in ``when`` (UTC)."""
    reg = trend_regime_series(h4, r.regime_ema, r.regime_slope_bars, r.regime_min_slope_atr).to_numpy()
    closes = (pd.DatetimeIndex(h4["time"]) + pd.Timedelta(hours=4)).as_unit("ns")
    k = closes.searchsorted(pd.DatetimeIndex(when).as_unit("ns"), side="right") - 1
    out = np.where(k >= 0, reg[np.clip(k, 0, None)], "neutral")
    return out


def asian_ranges(df: pd.DataFrame, r: Rules) -> pd.DataFrame:
    """Asian range per trading day (20:00-01:00 NY) with its completion time (01:00 NY)."""
    nym = df["ny"].dt.hour * 60 + df["ny"].dt.minute
    inr = (nym >= r.range_start_min) | (nym < r.range_end_min)
    g = df[inr].groupby("day").agg(hi=("high", "max"), lo=("low", "min"), n=("high", "size"))
    g = g[g["n"] >= r.min_range_candles]
    ready = pd.DatetimeIndex(g.index).tz_localize(NY) + pd.Timedelta(minutes=r.range_end_min)
    g["ready_utc"] = ready.tz_convert("UTC")
    return g


def signals(df: pd.DataFrame, r: Rules, confirm: str, h4_filter: bool, level_target: bool,
            h4: pd.DataFrame | None = None) -> pd.DataFrame:
    """First qualifying BUY and first SELL candle per trading day for one version."""
    rng = asian_ranges(df, r)
    hi, lo = df["day"].map(rng["hi"]), df["day"].map(rng["lo"])
    width = hi - lo
    ct = df["time"] + pd.Timedelta(minutes=5)
    ctm = (df["ny"] + pd.Timedelta(minutes=5))
    cmin = ctm.dt.hour * 60 + ctm.dt.minute
    in_win = (cmin > r.range_end_min) & (cmin <= r.last_signal_close_min) & hi.notna()
    o, h, l, c = df["open"], df["high"], df["low"], df["close"]
    if confirm == "C1":
        buy = (l < lo) & (c > lo)
        sell = (h > hi) & (c < hi)
    else:
        buy = (l <= lo + r.touch_frac * width) & (c > o) & (c > lo)
        sell = (h >= hi - r.touch_frac * width) & (c < o) & (c < hi)
    both = buy & sell
    buy, sell = buy & ~both & in_win, sell & ~both & in_win
    if h4_filter:
        tr = pd.Series(trend_at(h4, rng["ready_utc"], r), index=rng.index)
        t = df["day"].map(tr)
        buy, sell = buy & (t == BULLISH), sell & (t == BEARISH)
    buf = r.buffer_pct / 100.0 * c
    out = []
    for d, mask in ((1, buy), (-1, sell)):
        s = df[mask].groupby("day").head(1)
        s = pd.DataFrame({"day": s["day"], "close_time": ct[s.index], "entry_idx": s.index + 1, "direction": d,
                          "stop_level": np.where(d == 1, l[s.index] - buf[s.index], h[s.index] + buf[s.index]),
                          "tp_level": (hi if d == 1 else lo)[s.index] if level_target else np.nan,
                          "range_width": width[s.index]})
        out.append(s)
    return pd.concat(out).sort_values("close_time")


def _long_r(o, h, l, c, spr, day, flatm, i: int, stop_d: float, tgt_d: float) -> float | None:
    """R of one BUY entered at bar i open with the given stop/target distances (EXP-025 conventions)."""
    entry = o[i] + spr[i]
    stop, tp = entry - stop_d, entry + tgt_d
    j = i
    while j < len(o):
        if day[j] != day[i] or flatm[j]:
            if day[j] != day[i]:
                j -= 1
                return (c[j] - entry) / stop_d
            return (o[j] - entry) / stop_d
        if l[j] <= stop:
            return -1.0 if stop_d else None
        if h[j] >= tp:
            return tgt_d / stop_d
        j += 1
    return None


def placebo(df: pd.DataFrame, trades: pd.DataFrame, sp: SimParams, r: Rules) -> dict:
    """Same days, BUY at a random window candle with the same stop and target distances (per window)."""
    rng = np.random.default_rng(r.seed)
    o, h, l, c = (df[k].to_numpy() for k in ("open", "high", "low", "close"))
    spr = np.maximum(df["spread"].to_numpy() * sp.point, sp.min_spread)
    nym = (df["ny"].dt.hour * 60 + df["ny"].dt.minute).to_numpy()
    flatm = (nym >= sp.flat_ny_hour * 60) & (nym < 18 * 60)
    day = df["day"].to_numpy()
    ctm = df["ny"] + pd.Timedelta(minutes=5)
    cmin = ctm.dt.hour * 60 + ctm.dt.minute
    win = df[(cmin > r.range_end_min) & (cmin <= r.last_signal_close_min)]
    cand = {k: win.index.to_numpy()[v] for k, v in win.groupby("day").indices.items()}
    t = trades[[pd.Timestamp(d) in cand for d in trades["day"]]].reset_index(drop=True)
    yrs = pd.to_datetime(t["day"]).dt.year.to_numpy()
    sd = t["stop_usd"].to_numpy()
    td = (t["tp_r"] * t["stop_usd"]).to_numpy()
    pools = [cand[pd.Timestamp(d)] for d in t["day"]]
    sums = np.zeros((r.placebo_draws, 2))
    for k in range(r.placebo_draws):
        res = np.zeros(len(t))
        for n, pool in enumerate(pools):
            i = int(pool[rng.integers(0, len(pool))]) + 1
            v = _long_r(o, h, l, c, spr, day, flatm, i, sd[n], td[n]) if i < len(o) else None
            res[n] = 0.0 if v is None else v
        sums[k] = res[yrs >= 2023].sum(), res.sum()
    act = t["r"].to_numpy()
    out = {}
    for col, (name, mask) in enumerate({"main 2023+": yrs >= 2023, "full": np.ones(len(t), bool)}.items()):
        a = float(act[mask].sum())
        out[name] = {"trades": int(mask.sum()), "actual_net_r": round(a, 1),
                     "placebo_mean_r": round(float(sums[:, col].mean()), 1),
                     "p_placebo_ge_actual": round(float((sums[:, col] >= a).mean()), 3)}
    return out


def simulate_thirds(df: pd.DataFrame, sig: pd.DataFrame, sp: SimParams, move_to_be: bool,
                    targets: tuple[float, ...] = (1.0, 2.0, 3.0)) -> pd.DataFrame:
    """EXP-028c: close equal parts at each R target; optional stop to entry after the first target.

    Entry next M5 open (+ spread for buys), stop from ``stop_level``, flat 16:00 New York. On each bar the
    stop in force at the bar's start is checked first (conservative), then the targets in order.
    """
    o, h, l, c = (df[k].to_numpy() for k in ("open", "high", "low", "close"))
    spr = np.maximum(df["spread"].to_numpy() * sp.point, sp.min_spread)
    nym = (df["ny"].dt.hour * 60 + df["ny"].dt.minute).to_numpy()
    flat = (nym >= sp.flat_ny_hour * 60) & (nym < 18 * 60)
    days = df["day"].to_numpy()
    n, part = len(df), 1.0 / len(targets)
    rows = []
    for _, s in sig.iterrows():
        i = int(s["entry_idx"])
        if i >= n or days[i] != np.datetime64(s["day"]) or flat[i]:
            continue
        d = int(s["direction"])
        entry = o[i] + spr[i] if d == 1 else o[i]
        stop = float(s["stop_level"])
        risk = (entry - stop) * d
        if risk <= 0:
            continue
        tps = [entry + d * t * risk for t in targets]
        left, k, r, reason, j, done = 1.0, 0, 0.0, "flat", i, False
        for j in range(i, n):
            if days[j] != days[i] or flat[j]:
                if days[j] != days[i]:
                    j -= 1
                    px = c[j] if d == 1 else c[j] + spr[j]
                else:
                    px = o[j] if d == 1 else o[j] + spr[j]
                r += left * (px - entry) * d / risk
                done = True
                break
            lo, hi = (l[j], h[j]) if d == 1 else (l[j] + spr[j], h[j] + spr[j])
            if (d == 1 and lo <= stop) or (d == -1 and hi >= stop):
                r += left * (stop - entry) * d / risk
                reason, done = ("stop" if k == 0 else f"stop_after_tp{k}"), True
                break
            while k < len(tps) and ((d == 1 and hi >= tps[k]) or (d == -1 and lo <= tps[k])):
                r += part * targets[k]
                left -= part
                k += 1
                if k == 1 and move_to_be:
                    stop = entry
            if k == len(tps):
                reason, done = "tp3", True
                break
        if not done:
            continue  # still open at data end
        if reason == "flat" and k:
            reason = f"flat_after_tp{k}"
        rows.append({"signal_close": s["close_time"], "day": s["day"], "direction": "BUY" if d == 1 else "SELL",
                     "entry_time": df["time"].iat[i], "entry": entry, "stop": float(s["stop_level"]),
                     "exit_time": df["time"].iat[j], "reason": reason, "targets_hit": k, "r": r,
                     "stop_usd": risk, "tp_r": targets[-1],
                     "executable": risk * sp.usd_per_point_min_lot <= sp.risk_usd})
    return pd.DataFrame(rows)


VERSIONS = {f"{c}_{t}_{f}": (c, f == "H4", t == "range")
            for c in ("C1", "C2") for t in ("range", "2R") for f in ("all", "H4")}
PRIMARY = "C1_range_H4"
# EXP-028b: fixed targets from the entry. P = 1 pip $0.10 (primary), Q = 1 pip $1.
FIXED_TARGETS = {"P10pip": 1.0, "P20pip": 2.0, "Q10pip": 10.0, "Q20pip": 20.0}
# EXP-028c: thirds at 1R/2R/3R; S0 = stop stays (primary), BE = stop to entry after TP1.
THIRDS_VERSIONS = {f"{c}_thirds{x}_{f}": (c, f == "H4", x == "BE")
                   for c in ("C1", "C2") for x in ("S0", "BE") for f in ("all", "H4")}
FIXED_VERSIONS = {f"{c}_{t}_{f}": (c, f == "H4", d)
                  for c in ("C1", "C2") for t, d in FIXED_TARGETS.items() for f in ("all", "H4")}


def run(m5: pd.DataFrame, r: Rules = Rules(), with_placebo: bool = True) -> dict:
    """Run all eight versions once; returns trades and metrics per version and side."""
    df = prepare(m5)
    h4 = h4_from_m5(df)
    sp = replace(SimParams(), target_r=r.target_r)
    out = {}
    for name, (conf, filt, lvl) in VERSIONS.items():
        sig = signals(df, r, conf, filt, lvl, h4)
        t = simulate(df, sig, sp, stop_from_level=True)
        res = {"trades": t, "both": windows(t)}
        for side in ("BUY", "SELL"):
            res[side] = windows(t[t["direction"] == side]) if len(t) else {}
        if len(t):
            res["median_target_r"] = round(float(t["tp_r"].median()), 2)
        out[name] = res
    for name, (conf, filt, dist) in FIXED_VERSIONS.items():
        sig = signals(df, r, conf, filt, False, h4).assign(tp_dist=dist)
        t = simulate(df, sig, sp, stop_from_level=True)
        res = {"trades": t, "both": windows(t)}
        for side in ("BUY", "SELL"):
            res[side] = windows(t[t["direction"] == side]) if len(t) else {}
        if len(t):
            res["median_target_r"] = round(float(t["tp_r"].median()), 2)
        out[name] = res
    for name, (conf, filt, be) in THIRDS_VERSIONS.items():
        sig = signals(df, r, conf, filt, False, h4)
        t = simulate_thirds(df, sig, sp, be)
        res = {"trades": t, "both": windows(t)}
        for side in ("BUY", "SELL"):
            res[side] = windows(t[t["direction"] == side]) if len(t) else {}
        if len(t):
            res["exits"] = {k: round(float(v), 3) for k, v in t["reason"].value_counts(normalize=True).items()}
        out[name] = res
    if with_placebo:
        pt = out[PRIMARY]["trades"]
        out[PRIMARY]["placebo"] = placebo(df, pt[pt["direction"] == "BUY"].reset_index(drop=True), sp, r)
    return out


def main(argv: list[str] | None = None) -> int:
    """CLI entry point."""
    ap = argparse.ArgumentParser()
    ap.add_argument("--m5", required=True)
    ap.add_argument("--out", required=True)
    ap.add_argument("--no-placebo", action="store_true")
    a = ap.parse_args(argv)
    m5 = pd.read_parquet(a.m5)
    res = run(m5, with_placebo=not a.no_placebo)
    out = Path(a.out)
    out.mkdir(parents=True, exist_ok=True)
    rep = {}
    for k, v in res.items():
        v["trades"].to_csv(out / f"{k}_trades.csv", index=False)
        rep[k] = {kk: vv for kk, vv in v.items() if kk != "trades"}
    rep["data"] = {"m5_bars": len(m5), "first": str(m5["time"].iloc[0]), "last": str(m5["time"].iloc[-1])}
    (out / "report.json").write_text(json.dumps(rep, indent=2, default=str), encoding="utf-8")
    print(json.dumps(rep, indent=2, default=str))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
