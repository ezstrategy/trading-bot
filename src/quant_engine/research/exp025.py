"""EXP-025 C/D: intraday rules meant to catch big gold days (research only, signals only).

C. PDB: previous-day range breakout in the direction of the D1 trend.
D. VEC: volatility-expansion M15 candle continuation in the direction of the D1 trend.

Plan (written before the run): docs/EXPERIMENT_LOG.md, EXP-025. Rules are fixed; nothing is tuned here.

    PYTHONPATH=src python -m quant_engine.research.exp025 --m5 data/raw/XAUUSD/M5.parquet --out reports/exp025

No look-ahead: D1 trend/ATR come from completed D1 candles before the trading day; an M15 candle is used
only after it closes; entry is the next M5 open; M15 ATR uses candles before the signal candle.
"""
from __future__ import annotations

import argparse
import json
from dataclasses import dataclass
from pathlib import Path

import numpy as np
import pandas as pd

NY = "America/New_York"


@dataclass(frozen=True)
class Params:
    """Fixed EXP-025 rule settings (from the pre-registered plan)."""

    min_spread: float = 0.08
    point: float = 0.01
    ema_fast: int = 20
    ema_slow: int = 50
    atr_period: int = 14
    pdb_stop_atr: float = 0.5
    vec_range_atr: float = 2.0
    vec_close_frac: float = 0.25
    target_r: float = 2.0
    last_signal_ny_hour: int = 12
    vec_first_ny_hour: int = 3
    flat_ny_hour: int = 16
    risk_usd: float = 2.50        # 0.5% of $500
    usd_per_point_min_lot: float = 1.0  # 0.01 lot x 100 oz: $1 per $1 move


def mirror_bars(m5: pd.DataFrame, k: float = 10000.0) -> pd.DataFrame:
    """Price-mirrored copy (p' = k - p, high/low swapped) so a BUY-only backtester tests the SELL side."""
    m = m5.copy()
    m["open"], m["close"] = k - m5["open"], k - m5["close"]
    m["high"], m["low"] = k - m5["low"], k - m5["high"]
    return m


def prepare(m5: pd.DataFrame) -> pd.DataFrame:
    """Add New York time, trading day (17:00 NY boundary) and the spread in price units."""
    df = m5.sort_values("time").reset_index(drop=True).copy()
    df["time"] = pd.to_datetime(df["time"], utc=True)
    ny = df["time"].dt.tz_convert(NY)
    df["ny"] = ny
    df["day"] = (ny.dt.tz_localize(None) + pd.Timedelta(hours=7)).dt.normalize()
    return df


def daily_context(df: pd.DataFrame, p: Params) -> pd.DataFrame:
    """Per trading day: previous completed D1 high/low, trend (+1/-1/0) and ATR, known at the day open."""
    d1 = df.groupby("day").agg(open=("open", "first"), high=("high", "max"), low=("low", "min"),
                               close=("close", "last"), n=("close", "size"))
    pc = d1["close"].shift(1)
    tr = pd.concat([d1["high"] - d1["low"], (d1["high"] - pc).abs(), (d1["low"] - pc).abs()], axis=1).max(axis=1)
    atr = tr.rolling(p.atr_period).mean()
    ef = d1["close"].ewm(span=p.ema_fast, adjust=False).mean()
    es = d1["close"].ewm(span=p.ema_slow, adjust=False).mean()
    trend = np.where((d1["close"] < es) & (ef < es), -1, np.where((d1["close"] > es) & (ef > es), 1, 0))
    ctx = pd.DataFrame({"prev_high": d1["high"], "prev_low": d1["low"], "trend": trend, "atr": atr}, index=d1.index)
    ctx = ctx.shift(1)  # values of the previous completed day only
    ctx.iloc[: p.ema_slow * 2] = np.nan  # EMA warm-up
    return ctx


def m15_candles(df: pd.DataFrame, p: Params) -> pd.DataFrame:
    """Completed M15 candles built from M5 with the M5 index of the next bar (entry bar)."""
    g = df.assign(b=df["time"].dt.floor("15min")).groupby("b")
    m = g.agg(open=("open", "first"), high=("high", "max"), low=("low", "min"), close=("close", "last"),
              last_idx=("open", lambda s: s.index[-1]), day=("day", "last"))
    m["close_time"] = m.index + pd.Timedelta(minutes=15)
    pc = m["close"].shift(1)
    tr = pd.concat([m["high"] - m["low"], (m["high"] - pc).abs(), (m["low"] - pc).abs()], axis=1).max(axis=1)
    m["atr_prev"] = tr.rolling(p.atr_period).mean().shift(1)
    m["entry_idx"] = m["last_idx"] + 1
    m["ny_open"] = m.index.tz_convert(NY)
    m["ny_close"] = m["close_time"].dt.tz_convert(NY)
    return m.reset_index(names="open_time")


def _ny_minutes(ts: pd.Series) -> pd.Series:
    return ts.dt.hour * 60 + ts.dt.minute


def signals_pdb(df: pd.DataFrame, ctx: pd.DataFrame, m15: pd.DataFrame, p: Params) -> pd.DataFrame:
    """C: first M15 close beyond the previous D1 high/low in the trend direction, up to 12:00 NY."""
    m = m15.join(ctx, on="day")
    closem = _ny_minutes(m["ny_close"])
    in_window = (closem <= p.last_signal_ny_hour * 60) | (closem >= 18 * 60)  # day opens 18:00 NY
    sell = (m["trend"] == -1) & (m["close"] < m["prev_low"])
    buy = (m["trend"] == 1) & (m["close"] > m["prev_high"])
    m["direction"] = np.where(sell, -1, np.where(buy, 1, 0))
    s = m[in_window & (m["direction"] != 0) & m["atr"].notna()].groupby("day").head(1).copy()
    s["stop_dist"] = p.pdb_stop_atr * s["atr"]
    return s


def signals_vec(df: pd.DataFrame, ctx: pd.DataFrame, m15: pd.DataFrame, p: Params) -> pd.DataFrame:
    """D: M15 candle with range >= 2 x ATR closing in its outer 25% with the D1 trend, 03:00-12:00 NY."""
    m = m15.join(ctx, on="day")
    om, cm = _ny_minutes(m["ny_open"]), _ny_minutes(m["ny_close"])
    in_window = (om >= p.vec_first_ny_hour * 60) & (cm <= p.last_signal_ny_hour * 60)
    rng = m["high"] - m["low"]
    big = rng >= p.vec_range_atr * m["atr_prev"]
    pos = (m["close"] - m["low"]) / rng.replace(0, np.nan)
    sell = (m["trend"] == -1) & (pos <= p.vec_close_frac)
    buy = (m["trend"] == 1) & (pos >= 1 - p.vec_close_frac)
    m["direction"] = np.where(sell, -1, np.where(buy, 1, 0))
    s = m[in_window & big & (m["direction"] != 0)].groupby("day").head(1).copy()
    s["stop_level"] = np.where(s["direction"] == -1, s["high"], s["low"])
    return s


def simulate(df: pd.DataFrame, sig: pd.DataFrame, p: Params, stop_from_level: bool = False) -> pd.DataFrame:
    """Simulate each signal on M5 bars: entry next M5 open, stop first, flat at 16:00 New York."""
    o, h, l, c = (df[k].to_numpy() for k in ("open", "high", "low", "close"))
    spr = np.maximum(df["spread"].to_numpy() * p.point, p.min_spread)
    nym = _ny_minutes(df["ny"]).to_numpy()
    days = df["day"].to_numpy()
    rows = []
    n = len(df)
    for _, s in sig.iterrows():
        i = int(s["entry_idx"])
        if i >= n or days[i] != np.datetime64(s["day"]) or nym[i] >= p.flat_ny_hour * 60 and nym[i] < 18 * 60:
            continue  # entry bar must be in the same trading day and before the flat time
        d = int(s["direction"])
        entry = o[i] + spr[i] if d == 1 else o[i]
        if stop_from_level:
            stop = float(s["stop_level"])
            if (entry - stop) * d <= 0:
                continue
        else:
            stop = entry - d * float(s["stop_dist"])
        risk = abs(entry - stop)
        tp_level = s.get("tp_level", np.nan) if hasattr(s, "get") else np.nan
        tp_dist = s.get("tp_dist", np.nan) if hasattr(s, "get") else np.nan
        if tp_dist is not None and np.isfinite(tp_dist):
            tp_level = entry + d * float(tp_dist)  # fixed-distance target from the actual entry (EXP-028b)
        if tp_level is not None and np.isfinite(tp_level):
            tp = float(tp_level)  # level target (EXP-028); skip if entry is already beyond it
            if (tp - entry) * d <= 0:
                continue
        else:
            tp = entry + d * p.target_r * risk
        exit_px, reason, j = None, "flat", i
        for j in range(i, n):
            if days[j] != days[i] or (p.flat_ny_hour * 60 <= nym[j] < 18 * 60):
                exit_px = o[j] if d == 1 else o[j] + spr[j]
                if days[j] != days[i]:  # winter: the broker break starts at 16:00 NY, use the last close
                    j -= 1
                    exit_px = c[j] if d == 1 else c[j] + spr[j]
                break
            if d == 1:
                if l[j] <= stop:
                    exit_px, reason = stop, "stop"
                    break
                if h[j] >= tp:
                    exit_px, reason = tp, "tp"
                    break
            else:
                if h[j] + spr[j] >= stop:
                    exit_px, reason = stop, "stop"
                    break
                if l[j] + spr[j] <= tp:
                    exit_px, reason = tp, "tp"
                    break
        if exit_px is None:
            continue  # open at data end
        r = (exit_px - entry) * d / risk
        rows.append({"signal_close": s["close_time"], "day": s["day"], "direction": "BUY" if d == 1 else "SELL",
                     "entry_time": df["time"].iat[i], "entry": entry, "stop": stop, "tp": tp,
                     "exit_time": df["time"].iat[j], "exit": exit_px, "reason": reason, "r": r, "stop_usd": risk,
                     "tp_r": (tp - entry) * d / risk,
                     "executable": risk * p.usd_per_point_min_lot <= p.risk_usd})
    return pd.DataFrame(rows)


def metrics(t: pd.DataFrame) -> dict:
    """Rulebook-style summary of a list of trades (R multiples)."""
    if t.empty:
        return {"trades": 0}
    r = t["r"].to_numpy()
    eq = np.cumsum(r)
    dd = float(np.max(np.maximum.accumulate(np.concatenate([[0], eq]))[1:] - eq)) if len(eq) else 0.0
    streak = best = 0
    for x in r:
        streak = streak + 1 if x < 0 else 0
        best = max(best, streak)
    gp, gl = r[r > 0].sum(), -r[r < 0].sum()
    return {"trades": int(len(r)), "win_rate_pct": round(100 * (r > 0).mean(), 1),
            "profit_factor": round(gp / gl, 2) if gl else None, "expectancy_r": round(r.mean(), 3),
            "net_r": round(r.sum(), 1), "max_dd_r": round(dd, 1), "max_losing_streak": best,
            "t_stat": round(r.mean() / (r.std(ddof=1) / np.sqrt(len(r))), 2) if len(r) > 2 else None,
            "buys": int((t["direction"] == "BUY").sum()), "buy_net_r": round(t.loc[t.direction == "BUY", "r"].sum(), 1),
            "sells": int((t["direction"] == "SELL").sum()), "sell_net_r": round(t.loc[t.direction == "SELL", "r"].sum(), 1),
            "median_stop_usd": round(float(t["stop_usd"].median()), 2), "executable_on_500": int(t["executable"].sum())}


def windows(t: pd.DataFrame) -> dict:
    """Metrics for development, validation, main (2023+), full history and each year."""
    y = pd.to_datetime(t["day"]).dt.year if len(t) else pd.Series(dtype=int)
    out = {"development 2015-2020": metrics(t[y <= 2020]), "validation 2021-2022": metrics(t[(y >= 2021) & (y <= 2022)]),
           "main 2023+": metrics(t[y >= 2023]), "full": metrics(t)}
    out["by_year"] = {int(k): round(float(v), 1) for k, v in t.groupby(y)["r"].sum().items()} if len(t) else {}
    return out


def run(m5: pd.DataFrame, p: Params = Params()) -> dict:
    """Run C (PDB) and D (VEC); returns trades and metrics per rule."""
    df = prepare(m5)
    ctx = daily_context(df, p)
    m15 = m15_candles(df, p)
    pdb = simulate(df, signals_pdb(df, ctx, m15, p), p)
    vec = simulate(df, signals_vec(df, ctx, m15, p), p, stop_from_level=True)
    return {"pdb": pdb, "vec": vec}


def main(argv: list[str] | None = None) -> int:
    """CLI entry point."""
    ap = argparse.ArgumentParser()
    ap.add_argument("--m5", required=True)
    ap.add_argument("--out", required=True)
    ap.add_argument("--write-mirror", help="only write the mirrored M5 parquet here (EXP-025 A/B) and exit")
    a = ap.parse_args(argv)
    m5 = pd.read_parquet(a.m5)
    if a.write_mirror:
        mirror_bars(m5).to_parquet(a.write_mirror)
        return 0
    res = run(m5)
    out = Path(a.out)
    out.mkdir(parents=True, exist_ok=True)
    rep = {}
    for k, t in res.items():
        t.to_csv(out / f"{k}_trades.csv", index=False)
        rep[k] = windows(t)
    rep["data"] = {"m5_bars": len(m5), "first": str(m5["time"].iloc[0]), "last": str(m5["time"].iloc[-1])}
    (out / "report.json").write_text(json.dumps(rep, indent=2, default=str), encoding="utf-8")
    print(json.dumps(rep, indent=2, default=str))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
