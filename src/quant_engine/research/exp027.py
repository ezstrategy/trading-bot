"""EXP-027: two rules from the owner's old Antigravity bot (research only, signals only).

A. TR20H: 20-hour (H1) channel breakout in the direction of the M5 EMA50/EMA200 trend ("Trend Rider").
B. AFO: Asian-range fake-out reversal in London hours (old GOLD_SMC_TREND / DISPLACEMENT / ILM_XAU core).

Plan (written before the run): docs/EXPERIMENT_LOG.md, EXP-027. Rules are fixed; nothing is tuned here.

    PYTHONPATH=src python -m quant_engine.research.exp027 --m5 data/raw/XAUUSD/M5.parquet --out reports/exp027

No look-ahead: every rule reads only closed M5 bars; the H1 channel uses H1 bars completed before the hour
of the signal bar; the Asian range is complete (06:55 London bar closed) before the 07:00 window opens;
entry is the next M5 open. Simulator, metrics and windows are reused unchanged from EXP-025.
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

LONDON = "Europe/London"


@dataclass(frozen=True)
class Rules:
    """Fixed EXP-027 settings (from the pre-registered plan)."""

    channel_hours: int = 20
    ema_fast: int = 50
    ema_slow: int = 200
    slope_bars: int = 5
    atr_period: int = 14
    min_body_frac: float = 0.5
    max_range_atr: float = 2.0
    tr_stop_atr: float = 2.0
    tr_target_r: float = 2.0
    asian_end_min: int = 7 * 60       # London time, Asian range 00:00-06:55
    window_end_min: int = 16 * 60     # London time, signal bars open 07:00-15:55
    min_asian_bars: int = 60
    afo_buffer_usd: float = 3.0
    afo_target_r: float = 3.0
    control_draws: int = 2000
    seed: int = 27


def wilder_atr(df: pd.DataFrame, period: int) -> pd.Series:
    """ATR with Wilder smoothing, as in the old bot (value at a bar uses that bar and earlier only)."""
    pc = df["close"].shift(1)
    tr = pd.concat([df["high"] - df["low"], (df["high"] - pc).abs(), (df["low"] - pc).abs()], axis=1).max(axis=1)
    return tr.ewm(alpha=1 / period, adjust=False).mean()


def _close_time(df: pd.DataFrame) -> pd.Series:
    return df["time"] + pd.Timedelta(minutes=5)


def h1_channel(df: pd.DataFrame, hours: int) -> tuple[pd.Series, pd.Series]:
    """Highest high / lowest low of the `hours` H1 bars completed before the hour of each M5 bar."""
    hb = df["time"].dt.floor("1h")
    h1 = df.groupby(hb).agg(high=("high", "max"), low=("low", "min"))
    hi = h1["high"].rolling(hours).max().shift(1)
    lo = h1["low"].rolling(hours).min().shift(1)
    return hb.map(hi), hb.map(lo)


def signals_tr20h(df: pd.DataFrame, r: Rules = Rules()) -> pd.DataFrame:
    """A: first closed M5 bar per trading day that breaks the 20-hour channel with the M5 trend."""
    ch_hi, ch_lo = h1_channel(df, r.channel_hours)
    ef = df["close"].ewm(span=r.ema_fast, adjust=False).mean()
    es = df["close"].ewm(span=r.ema_slow, adjust=False).mean()
    atr = wilder_atr(df, r.atr_period)
    rng = df["high"] - df["low"]
    body = (df["close"] - df["open"]).abs()
    valid = (body >= r.min_body_frac * rng) & (rng > 0) & (rng <= r.max_range_atr * atr)
    bull = (ef > es) & (ef > ef.shift(r.slope_bars)) & (df["close"] > ef)
    bear = (ef < es) & (ef < ef.shift(r.slope_bars)) & (df["close"] < ef)
    buy = bull & valid & (df["close"] > ch_hi)
    sell = bear & valid & (df["close"] < ch_lo)
    ct = _close_time(df)
    cm = ct.dt.tz_convert("America/New_York")
    cmin = cm.dt.hour * 60 + cm.dt.minute
    allowed = ~((cmin >= 16 * 60) & (cmin < 18 * 60))
    warm = pd.Series(np.arange(len(df)) >= r.ema_slow * 2, index=df.index)
    d = np.where(buy, 1, np.where(sell, -1, 0))
    s = df.assign(direction=d, stop_dist=r.tr_stop_atr * atr, close_time=ct)
    s = s[(s["direction"] != 0) & allowed & warm & ch_hi.notna()].groupby("day").head(1).copy()
    s["entry_idx"] = s.index + 1
    return s[["day", "close_time", "entry_idx", "direction", "stop_dist"]]


def signals_afo(df: pd.DataFrame, r: Rules = Rules()) -> pd.DataFrame:
    """B: first London-hours M5 bar per day that sweeps the Asian high/low and closes back inside."""
    lt = df["time"].dt.tz_convert(LONDON)
    ldate = lt.dt.tz_localize(None).dt.normalize()
    lmin = lt.dt.hour * 60 + lt.dt.minute
    asian = lmin < r.asian_end_min
    rng = df[asian].groupby(ldate[asian]).agg(a_hi=("high", "max"), a_lo=("low", "min"), n=("high", "size"))
    rng = rng[rng["n"] >= r.min_asian_bars]
    a_hi, a_lo = ldate.map(rng["a_hi"]), ldate.map(rng["a_lo"])
    es = df["close"].ewm(span=r.ema_slow, adjust=False).mean()
    in_win = (lmin >= r.asian_end_min) & (lmin < r.window_end_min)
    swept_lo = (df["low"] < a_lo) & (df["close"] > a_lo)
    swept_hi = (df["high"] > a_hi) & (df["close"] < a_hi)
    buy = swept_lo & ~swept_hi & (df["close"] > es)
    sell = swept_hi & ~swept_lo & (df["close"] < es)
    warm = pd.Series(np.arange(len(df)) >= r.ema_slow * 2, index=df.index)
    d = np.where(buy, 1, np.where(sell, -1, 0))
    stop = np.where(d == 1, df["low"] - r.afo_buffer_usd, df["high"] + r.afo_buffer_usd)
    s = df.assign(direction=d, stop_level=stop, close_time=_close_time(df))
    s = s[(s["direction"] != 0) & in_win & warm & a_hi.notna()].groupby("day").head(1).copy()
    s["entry_idx"] = s.index + 1
    return s[["day", "close_time", "entry_idx", "direction", "stop_level"]]


def both_sides(df: pd.DataFrame, sig: pd.DataFrame, sp: SimParams) -> pd.DataFrame:
    """Each signal simulated as BUY and as SELL with the same stop distance (for the random control)."""
    s = sig.copy()
    if "stop_dist" not in s:
        o = df["open"].to_numpy()
        s["stop_dist"] = np.abs(o[s["entry_idx"].clip(upper=len(df) - 1).to_numpy()] - s["stop_level"].to_numpy())
    s = s[s["stop_dist"] > 0]
    out = {}
    for d in (1, -1):
        t = simulate(df, s.assign(direction=d)[["day", "close_time", "entry_idx", "direction", "stop_dist"]], sp)
        out[d] = t.set_index("signal_close")["r"]
    both = pd.concat({"buy_r": out[1], "sell_r": out[-1]}, axis=1).dropna()
    return both


def random_control(actual: pd.DataFrame, both: pd.DataFrame, r: Rules) -> dict:
    """Percentile of the actual net R against random directions on the same bars, per window."""
    rng = np.random.default_rng(r.seed)
    b = both.loc[both.index.intersection(actual["signal_close"])]
    yrs = pd.to_datetime(b.index).year
    res = {}
    act = actual.set_index("signal_close")["r"]
    for name, mask in {"main 2023+": yrs >= 2023, "full": np.ones(len(b), bool)}.items():
        bb = b[mask]
        if len(bb) < 10:
            res[name] = None
            continue
        pick = rng.integers(0, 2, size=(r.control_draws, len(bb))).astype(bool)
        sims = np.where(pick, bb["buy_r"].to_numpy(), bb["sell_r"].to_numpy()).sum(axis=1)
        a = float(act.loc[bb.index].sum())
        res[name] = {"actual_net_r": round(a, 1), "random_mean_r": round(float(sims.mean()), 1),
                     "p_random_ge_actual": round(float((sims >= a).mean()), 4)}
    return res


def run(m5: pd.DataFrame, r: Rules = Rules()) -> dict:
    """Run both rules once; returns trades, metrics and random-direction controls."""
    df = prepare(m5)
    base = SimParams()
    out = {}
    specs = {"A_tr20h": (signals_tr20h(df, r), replace(base, target_r=r.tr_target_r), False),
             "B_afo": (signals_afo(df, r), replace(base, target_r=r.afo_target_r), True)}
    for name, (sig, sp, from_level) in specs.items():
        t = simulate(df, sig, sp, stop_from_level=from_level)
        out[name] = {"trades": t, "metrics": windows(t),
                     "control": random_control(t, both_sides(df, sig, sp), r) if len(t) else None}
    return out


def main(argv: list[str] | None = None) -> int:
    """CLI entry point."""
    ap = argparse.ArgumentParser()
    ap.add_argument("--m5", required=True)
    ap.add_argument("--out", required=True)
    a = ap.parse_args(argv)
    m5 = pd.read_parquet(a.m5)
    res = run(m5)
    out = Path(a.out)
    out.mkdir(parents=True, exist_ok=True)
    rep = {}
    for k, v in res.items():
        v["trades"].to_csv(out / f"{k}_trades.csv", index=False)
        rep[k] = {"metrics": v["metrics"], "random_control": v["control"]}
    rep["data"] = {"m5_bars": len(m5), "first": str(m5["time"].iloc[0]), "last": str(m5["time"].iloc[-1])}
    (out / "report.json").write_text(json.dumps(rep, indent=2, default=str), encoding="utf-8")
    print(json.dumps(rep, indent=2, default=str))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
