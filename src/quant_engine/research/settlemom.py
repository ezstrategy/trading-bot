"""Settle momentum 1.0.0 (EXP-024): does gold's COMEX-open half hour predict the half hour into settlement?

Step A (:func:`step_a`) is a go / no-go regression of the 13:00-13:30 New York return on the 08:20-08:50
return. Step B (:func:`step_b`) is the frozen trading rule with costs and controls. Both work on bid M5
bars (``time`` = UTC open time, MT5 ``spread`` column in points) and use only data known at decision time:
r1 is complete at 08:50, the |r1| threshold uses earlier days only, and the H1 ATR uses H1 bars that closed
by 13:00 New York.

Run: ``python -m quant_engine.research.settlemom --m5 data/raw/XAUUSD/M5.parquet --out reports/exp024``.
"""
from __future__ import annotations

import argparse
import json
import math
from dataclasses import dataclass
from pathlib import Path

import numpy as np
import pandas as pd
import yaml

from ..logging_setup import get_logger

log = get_logger(__name__)
NY = "America/New_York"


@dataclass(frozen=True)
class SettleMomConfig:
    """Settings from ``config/settlemom.yaml`` (times are New York local, ``HH:MM``)."""

    morning_start: str = "08:20"
    morning_end: str = "08:50"
    trade_start: str = "13:00"
    trade_end: str = "13:30"
    min_r1_percentile: float = 50
    lookback_days: int = 60
    stop_atr_mult: float = 0.5
    atr_period: int = 14
    min_spread: float = 0.08
    slippage: float = 0.02
    max_spread: float = 0.40
    point: float = 0.01
    account: float = 500.0
    risk_pct: float = 0.5
    min_lot_oz: float = 1.0
    random_resamples: int = 1000
    seed: int = 24

    @classmethod
    def load(cls, path: str | Path) -> "SettleMomConfig":
        """Read the ``settlemom`` block of a YAML file."""
        data = yaml.safe_load(Path(path).read_text())["settlemom"]
        return cls(**data)


def _mins(hhmm: str) -> int:
    h, m = hhmm.split(":")
    return int(h) * 60 + int(m)


def daily_table(m5: pd.DataFrame, cfg: SettleMomConfig) -> tuple[pd.DataFrame, dict]:
    """One row per usable New York weekday: prices at the four times, r1, r_last, entry-window bars.

    A day is usable only if every M5 bar from ``morning_start`` to ``trade_end`` (inclusive) exists.
    Returns the table and a dict of skip counts (days are skipped, never patched).
    """
    df = m5.copy()
    ny = pd.DatetimeIndex(df["time"]).tz_convert(NY)
    df["date"] = ny.tz_localize(None).normalize()
    df["m"] = ny.hour * 60 + ny.minute
    df["wd"] = ny.weekday
    t0, t1, t2, t3 = (_mins(cfg.morning_start), _mins(cfg.morning_end), _mins(cfg.trade_start), _mins(cfg.trade_end))
    need = (t3 - t0) // 5 + 1
    win = df[(df["m"] >= t0) & (df["m"] <= t3) & (df["wd"] < 5)]
    counts = win.groupby("date")["m"].nunique()
    all_days = df.loc[df["wd"] < 5, "date"].unique()
    full = counts[counts == need].index
    skips = {"weekdays_seen": int(len(all_days)), "usable_days": int(len(full)),
             "skipped_incomplete_window": int(len(all_days) - len(full))}
    w = win[win["date"].isin(full)]
    piv = w.pivot(index="date", columns="m", values="open")
    out = pd.DataFrame(index=piv.index)
    out["p_ms"], out["p_me"], out["p_ts"], out["p_te"] = piv[t0], piv[t1], piv[t2], piv[t3]
    out["r1"] = np.log(out["p_me"] / out["p_ms"])
    out["r_last"] = np.log(out["p_te"] / out["p_ts"])
    sp = w.pivot(index="date", columns="m", values="spread") * cfg.point
    out["spread_entry"] = sp[t2]
    out["spread_exit"] = sp[t3]
    trade_cols = [m for m in range(t2, t3, 5)]
    out["win_low"] = w.pivot(index="date", columns="m", values="low")[trade_cols].min(axis=1)
    hi = w.pivot(index="date", columns="m", values="high")[trade_cols]
    out["win_high_ask"] = (hi + sp[trade_cols]).max(axis=1)
    # entry time in UTC (for the ATR cut-off)
    out["t_entry"] = w[w["m"] == t2].set_index("date")["time"]
    return out, skips


def h1_atr_at(m5: pd.DataFrame, when: pd.Series, period: int) -> pd.Series:
    """Wilder ATR of H1 bars (built from M5, UTC hours) that closed at or before each ``when``."""
    s = m5.set_index("time")[["open", "high", "low", "close"]]
    h1 = s.resample("1h", label="left", closed="left").agg(
        {"open": "first", "high": "max", "low": "min", "close": "last"}).dropna()
    prev = h1["close"].shift()
    tr = pd.concat([h1["high"] - h1["low"], (h1["high"] - prev).abs(), (h1["low"] - prev).abs()], axis=1).max(axis=1)
    atr = tr.ewm(alpha=1 / period, adjust=False, min_periods=period).mean()
    close_time = atr.index + pd.Timedelta(hours=1)
    atr_by_close = pd.Series(atr.values, index=close_time).dropna()
    idx = atr_by_close.index.searchsorted(pd.DatetimeIndex(when), side="right") - 1
    vals = np.where(idx >= 0, atr_by_close.values[np.clip(idx, 0, None)], np.nan)
    return pd.Series(vals, index=when.index)


def ols(x: np.ndarray, y: np.ndarray) -> dict:
    """Slope, White-robust t, plain t, R² and n of y = a + b x."""
    n = len(x)
    if n < 10:
        return {"n": n, "slope": np.nan, "t_robust": np.nan, "t_plain": np.nan, "r2": np.nan}
    X = np.column_stack([np.ones(n), x])
    beta, *_ = np.linalg.lstsq(X, y, rcond=None)
    e = y - X @ beta
    xtx_inv = np.linalg.inv(X.T @ X)
    s2 = e @ e / (n - 2)
    se_plain = math.sqrt(s2 * xtx_inv[1, 1])
    meat = X.T @ (X * (e ** 2)[:, None])
    se_rob = math.sqrt((xtx_inv @ meat @ xtx_inv)[1, 1])
    r2 = 1 - (e @ e) / ((y - y.mean()) @ (y - y.mean()))
    return {"n": n, "slope": round(float(beta[1]), 5), "t_robust": round(float(beta[1] / se_rob), 2),
            "t_plain": round(float(beta[1] / se_plain), 2), "r2": round(float(r2), 5)}


def step_a(days: pd.DataFrame) -> tuple[pd.DataFrame, bool]:
    """Regression table by period and year, and the pre-registered GO decision."""
    rows = []
    yr = days.index.year
    periods = {"2015-2022": yr <= 2022, "2023+": yr >= 2023, "2015-2019": yr <= 2019,
               "2020-2022": (yr >= 2020) & (yr <= 2022), "all": yr > 0}
    for name, mask in periods.items():
        d = days[mask]
        rows.append({"period": name, **ols(d["r1"].to_numpy(), d["r_last"].to_numpy())})
    for y in sorted(set(yr)):
        d = days[yr == y]
        rows.append({"period": str(y), **ols(d["r1"].to_numpy(), d["r_last"].to_numpy())})
    tab = pd.DataFrame(rows)
    dev = tab.set_index("period").loc["2015-2022"]
    rec = tab.set_index("period").loc["2023+"]
    go = bool(dev["slope"] > 0 and dev["t_robust"] > 2 and rec["slope"] > 0)
    return tab, go


def simulate(days: pd.DataFrame, direction: np.ndarray, cfg: SettleMomConfig) -> np.ndarray:
    """R multiple of each trade for the given direction (+1 buy / -1 sell), costs included."""
    spread_in = np.maximum(days["spread_entry"].to_numpy(), cfg.min_spread)
    spread_out = np.maximum(days["spread_exit"].to_numpy(), cfg.min_spread)
    stop_d = days["stop_dist"].to_numpy()
    p_in, p_out = days["p_ts"].to_numpy(), days["p_te"].to_numpy()
    low, high_ask = days["win_low"].to_numpy(), days["win_high_ask"].to_numpy()
    buy = direction > 0
    entry = np.where(buy, p_in + spread_in + cfg.slippage, p_in - cfg.slippage)
    stop = np.where(buy, entry - stop_d, entry + stop_d)
    hit = np.where(buy, low <= stop, high_ask >= stop)
    exit_px = np.where(buy, p_out - cfg.slippage, p_out + spread_out + cfg.slippage)
    pnl_time = np.where(buy, exit_px - entry, entry - exit_px)
    pnl_stop = -stop_d - cfg.slippage
    pnl = np.where(hit, pnl_stop, pnl_time)
    return pnl / stop_d


def metrics(r: np.ndarray, risk_pct: float) -> dict:
    """Trades, PF, expectancy, t, max drawdown % (fixed risk_pct per trade) and longest losing streak."""
    n = len(r)
    if n == 0:
        return {"trades": 0}
    wins, losses = r[r > 0].sum(), -r[r < 0].sum()
    sd = r.std(ddof=1) if n > 1 else 0.0
    eq = np.cumsum(r) * risk_pct
    dd = float((np.maximum.accumulate(np.concatenate([[0.0], eq]))[1:] - eq).max())
    streak = best = 0
    for v in r:
        streak = streak + 1 if v < 0 else 0
        best = max(best, streak)
    return {"trades": n, "win_rate_pct": round(100 * float((r > 0).mean()), 1),
            "avg_r": round(float(r.mean()), 4), "total_r": round(float(r.sum()), 2),
            "profit_factor": round(float(wins / losses), 3) if losses > 0 else np.nan,
            "t": round(float(r.mean() / (sd / math.sqrt(n))), 2) if sd > 0 else np.nan,
            "max_dd_pct": round(dd, 2), "max_losing_streak": best}


def prepare_trades(days: pd.DataFrame, m5: pd.DataFrame, cfg: SettleMomConfig, use_filter: bool) -> pd.DataFrame:
    """Apply the |r1| filter (earlier days only), ATR stop and spread guard; return tradeable days."""
    d = days.copy()
    absr = d["r1"].abs()
    thr = absr.shift(1).rolling(cfg.lookback_days, min_periods=cfg.lookback_days).quantile(
        cfg.min_r1_percentile / 100)
    d["r1_threshold"] = thr
    d["stop_dist"] = cfg.stop_atr_mult * h1_atr_at(m5, d["t_entry"], cfg.atr_period)
    ok = d["stop_dist"].notna() & thr.notna() & (d["r1"] != 0)
    ok &= np.maximum(d["spread_entry"], cfg.min_spread) <= cfg.max_spread
    if use_filter:
        ok &= absr >= thr
    return d[ok].copy()


def step_b(days: pd.DataFrame, m5: pd.DataFrame, cfg: SettleMomConfig) -> dict:
    """Frozen rule (filter on) plus the one pre-declared alternative (filter off), with controls."""
    rng = np.random.default_rng(cfg.seed)
    out: dict = {"tables": {}, "trades": {}}
    for variant, use_filter in (("baseline", True), ("filter_off", False)):
        tr = prepare_trades(days, m5, cfg, use_filter)
        direction = np.sign(tr["r1"].to_numpy())
        tr["direction"] = np.where(direction > 0, "BUY", "SELL")
        tr["r"] = simulate(tr, direction, cfg)
        tr["r_long"] = simulate(tr, np.ones(len(tr)), cfg)
        tr["r_reversed"] = simulate(tr, -direction, cfg)
        tr["executable_500"] = (tr["stop_dist"] + cfg.slippage * 2 + cfg.min_spread) * cfg.min_lot_oz \
            <= cfg.account * cfg.risk_pct / 100
        rows = []
        yr = tr.index.year
        periods = {"2023+": yr >= 2023, "2015-2019": yr <= 2019, "2020-2022": (yr >= 2020) & (yr <= 2022),
                   "all": yr > 0}
        for name, mask in periods.items():
            sub = tr[mask]
            r = sub["r"].to_numpy()
            m = metrics(r, cfg.risk_pct)
            if len(sub):
                rnd = np.array([simulate(sub, rng.choice([-1.0, 1.0], len(sub)), cfg).mean()
                                for _ in range(cfg.random_resamples)])
                m["random_pctile"] = round(float((rnd < r.mean()).mean() * 100), 1)
                m["random_p95_avg_r"] = round(float(np.percentile(rnd, 95)), 4)
                m["always_long_avg_r"] = round(float(sub["r_long"].mean()), 4)
                m["reversed_avg_r"] = round(float(sub["r_reversed"].mean()), 4)
                m["long_trades"] = int((sub["direction"] == "BUY").sum())
                m["long_avg_r"] = round(float(sub.loc[sub["direction"] == "BUY", "r"].mean()), 4)
                m["short_avg_r"] = round(float(sub.loc[sub["direction"] == "SELL", "r"].mean()), 4)
                m["executable_500"] = int(sub["executable_500"].sum())
                m["median_stop"] = round(float(sub["stop_dist"].median()), 2)
            rows.append({"period": name, **m})
        for y in sorted(set(yr)):
            rows.append({"period": str(y), **metrics(tr.loc[yr == y, "r"].to_numpy(), cfg.risk_pct)})
        out["tables"][variant] = pd.DataFrame(rows)
        out["trades"][variant] = tr
    return out


def news_split(trades: pd.DataFrame, news: pd.DataFrame) -> pd.DataFrame:
    """Average R on US high-impact news days vs other days (descriptive only)."""
    t = pd.to_datetime(news["time"], utc=True)
    us = news["currency"].eq("USD")
    days = set(t[us].dt.tz_convert(NY).dt.tz_localize(None).dt.normalize())
    flag = trades.index.isin(list(days))
    rows = []
    for name, mask in (("US news day", flag), ("no US news", ~flag)):
        rows.append({"group": name, **metrics(trades.loc[mask, "r"].to_numpy(), 0.5)})
    return pd.DataFrame(rows)


def main(argv: list[str] | None = None) -> int:
    """CLI: run Step A, and Step B only if Step A says GO (or ``--force-step-b``)."""
    ap = argparse.ArgumentParser(description=__doc__)
    ap.add_argument("--m5", required=True)
    ap.add_argument("--config", default="config/settlemom.yaml")
    ap.add_argument("--news", default=None)
    ap.add_argument("--out", required=True)
    ap.add_argument("--force-step-b", action="store_true",
                    help="run Step B even if Step A fails (reported as a deviation from the plan)")
    a = ap.parse_args(argv)
    cfg = SettleMomConfig.load(a.config)
    out = Path(a.out)
    out.mkdir(parents=True, exist_ok=True)
    m5 = pd.read_parquet(a.m5)
    m5["time"] = pd.to_datetime(m5["time"], utc=True)
    days, skips = daily_table(m5, cfg)
    tab, go = step_a(days)
    tab.to_csv(out / "step_a.csv", index=False)
    summary = {"data_first": str(m5["time"].min()), "data_last": str(m5["time"].max()), **skips, "step_a_go": go}
    print("STEP A (OLS of 13:00-13:30 NY return on 08:20-08:50 NY return)")
    print(tab.to_string(index=False))
    print(f"\nGO = {go}  (rule: slope > 0 and robust t > 2 on 2015-2022, and slope > 0 on 2023+)")
    if go or a.force_step_b:
        res = step_b(days, m5, cfg)
        for variant, t in res["tables"].items():
            t.to_csv(out / f"step_b_{variant}.csv", index=False)
            res["trades"][variant].to_csv(out / f"trades_{variant}.csv")
            print(f"\nSTEP B {variant}")
            print(t.to_string(index=False))
        if a.news:
            ns = news_split(res["trades"]["baseline"], pd.read_csv(a.news))
            ns.to_csv(out / "news_split.csv", index=False)
            print("\nNews split (baseline)\n" + ns.to_string(index=False))
        summary["step_b_run"] = True
        summary["step_b_forced"] = bool(a.force_step_b and not go)
    (out / "summary.json").write_text(json.dumps(summary, indent=2, default=str))
    print("\n" + json.dumps(summary, indent=2, default=str))
    log.info("settlemom done", extra={"go": go, "out": str(out)})
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
