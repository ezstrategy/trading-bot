"""Baseline backtest report for the trend-pullback strategy (rules exactly as configured).

It replays the rules with :func:`rules.scan` (each decision uses only data closed by then),
then measures the paper trades. Nothing is optimised here.

Reported per period (2023+ is the owner's primary window, full history secondary):
trades, win/loss/flat, win rate, profit factor, expectancy (R), total R, max drawdown (R and %
at 0.5% fixed-fractional risk), longest losing streak, average hold, exit reasons, by year,
by session of the signal, and two benchmarks:

* buy-and-hold of gold over the same period;
* random BUY entries (same count, same stop/target/management, entered at random H4 closes
  while the D1 trend filter is bullish), repeated with fixed seeds. If the strategy is not
  clearly better than this, its result is mostly "gold went up".

Costs: entry at the ask (bar spread, floored at 0.08), exits at the bid, commission 0.
Not included: swap and extra slippage (owner: no swap for this baseline).
"""
from __future__ import annotations

from dataclasses import dataclass

import numpy as np
import pandas as pd

from .config import TrendPullbackConfig
from .manage import simulate_trade
from .rules import ScanResult, Signal, scan

PERIODS = {
    "2023_onward (primary)": ("2023-01-01", None),
    "full_history": (None, None),
    "2015_2019": ("2015-01-01", "2020-01-01"),
    "2020_2022": ("2020-01-01", "2023-01-01"),
}


def _session(t: pd.Timestamp) -> str:
    h = t.hour
    if 7 <= h < 12:
        return "london"
    if 12 <= h < 16:
        return "london_ny_overlap"
    if 16 <= h < 21:
        return "new_york"
    return "asia"


def trade_table(signals: list[Signal], balance: float = 500.0) -> pd.DataFrame:
    """One row per closed paper trade."""
    rows = []
    for s in signals:
        t = s.trade
        if t is None or t.status != "closed":
            continue
        rows.append({"signal_time": s.signal_time, "entry_time": t.entry_time, "exit_time": t.exit_time,
                     "entry": s.entry, "stop": s.stop, "tp": s.tp, "r_price": s.r_price, "atr": s.atr,
                     "spread": s.spread, "exit_price": t.exit_price, "exit_reason": t.exit_reason,
                     "r": float(t.r_multiple), "mfe_r": t.max_favourable_r, "be_moved": t.breakeven_moved,
                     "size_status": s.size_status, "executable": s.executable, "lots": s.lots,
                     "risk_money": s.risk_money, "min_lot_risk_pct": s.min_lot_risk_pct,
                     "min_lot_risk_money": s.min_lot_risk_pct / 100 * balance,
                     "session": _session(s.signal_time)})
    return pd.DataFrame(rows)


def metrics(r: pd.Series, hold: pd.Series | None = None, risk_pct: float = 0.5) -> dict:
    """Standard metrics for a series of trade results in R (time-ordered)."""
    r = pd.Series(r, dtype=float).reset_index(drop=True)
    n = len(r)
    if n == 0:
        return {"trades": 0}
    gains, losses = r[r > 0].sum(), -r[r < 0].sum()
    cum = r.cumsum()
    dd_r = float((cum.cummax().clip(lower=0) - cum).max())
    eq = (1 + risk_pct / 100 * r).cumprod()
    dd_pct = float(((eq.cummax() - eq) / eq.cummax()).max() * 100)
    streak = best = 0
    for x in r:
        streak = streak + 1 if x < 0 else 0
        best = max(best, streak)
    out = {"trades": n, "wins": int((r > 0).sum()), "losses": int((r < 0).sum()), "flat": int((r == 0).sum()),
           "win_rate_pct": round(100 * float((r > 0).mean()), 1),
           "profit_factor": round(float(gains / losses), 3) if losses > 0 else None,
           "expectancy_r": round(float(r.mean()), 4), "total_r": round(float(r.sum()), 2),
           "max_drawdown_r": round(dd_r, 2),
           "return_pct_at_0.5pct_risk": round(float((eq.iloc[-1] - 1) * 100), 2),
           "max_drawdown_pct_at_0.5pct_risk": round(dd_pct, 2),
           "longest_losing_streak": best}
    if hold is not None and len(hold):
        out["avg_hold_hours"] = round(float(hold.dt.total_seconds().mean() / 3600), 1)
    return out


def _slice(df: pd.DataFrame, col: str, start: str | None, end: str | None) -> pd.DataFrame:
    m = pd.Series(True, index=df.index)
    if start:
        m &= df[col] >= pd.Timestamp(start, tz="UTC")
    if end:
        m &= df[col] < pd.Timestamp(end, tz="UTC")
    return df.loc[m]


def buy_and_hold(m5: pd.DataFrame, start: str | None, end: str | None) -> dict:
    """Gold price change over the period (first M5 open to last M5 close)."""
    d = _slice(m5, "time", start, end)
    if d.empty:
        return {}
    a, b = float(d["open"].iloc[0]), float(d["close"].iloc[-1])
    return {"from": round(a, 2), "to": round(b, 2), "change_pct": round(100 * (b / a - 1), 1)}


@dataclass
class RandomBenchmark:
    mean_total_r: float
    mean_expectancy_r: float
    pct_runs_strategy_beats: float
    runs: int


def random_entries(res: ScanResult, m5: pd.DataFrame, cfg: TrendPullbackConfig, n_trades: int,
                   start: str | None, end: str | None, runs: int = 20, seed: int = 11,
                   strategy_total_r: float | None = None) -> RandomBenchmark | None:
    """Random BUYs at H4 closes with a bullish D1 filter, same stop/TP/management as the strategy."""
    h4, d1 = res.h4, res.d1
    if n_trades == 0 or h4.empty:
        return None
    d1_close = d1["close_time"].to_numpy(dtype="datetime64[ns]")
    bull = (d1["usable"] & (d1["ema_fast"] > d1["ema_slow"])).to_numpy()
    idx = np.searchsorted(d1_close, h4["close_time"].to_numpy(dtype="datetime64[ns]"), side="right") - 1
    ok = (idx >= 0) & h4["usable"].to_numpy() & ~np.isnan(h4["atr"].to_numpy(float))
    ok[ok] &= bull[idx[ok]]
    cand = h4.index[ok]
    ct = h4.loc[cand, "close_time"]
    if start:
        cand = cand[(ct >= pd.Timestamp(start, tz="UTC")).to_numpy()]
        ct = h4.loc[cand, "close_time"]
    if end:
        cand = cand[(ct < pd.Timestamp(end, tz="UTC")).to_numpy()]
    if len(cand) < n_trades:
        return None
    times = m5["time"].to_numpy(dtype="datetime64[ns]")
    spread_px = np.maximum(m5["spread"].to_numpy(float) * cfg.costs.point, cfg.costs.min_spread)
    rng = np.random.default_rng(seed)
    totals, exps = [], []
    for _ in range(runs):
        picks = np.sort(rng.choice(cand, size=n_trades, replace=False))
        rs = []
        for k in picks:
            t = h4["close_time"].iat[k]
            ei = int(np.searchsorted(times, t.to_datetime64(), side="left"))
            if ei >= len(m5) or m5["time"].iat[ei] - t > pd.Timedelta(minutes=65):
                continue
            entry = float(m5["open"].iat[ei]) + float(spread_px[ei])
            a = float(h4["atr"].iat[k])
            stop = entry - cfg.risk.stop_atr_mult * a
            tp = entry + cfg.risk.tp_r * (entry - stop)
            hk = k + cfg.risk.max_hold_h4_bars
            dl = h4["close_time"].iat[hk] if hk < len(h4) else None
            tr = simulate_trade(m5, ei, entry, stop, tp, a, cfg, dl)
            if tr.status == "closed":
                rs.append(tr.r_multiple)
        totals.append(sum(rs))
        exps.append(float(np.mean(rs)) if rs else 0.0)
    beats = None if strategy_total_r is None else 100 * float(np.mean([strategy_total_r > x for x in totals]))
    return RandomBenchmark(round(float(np.mean(totals)), 2), round(float(np.mean(exps)), 4),
                           round(beats, 1) if beats is not None else None, runs)


def run_backtest(m5: pd.DataFrame, cfg: TrendPullbackConfig, random_runs: int = 20) -> dict:
    """Full baseline report as a JSON-friendly dict, plus the trade table under ``trades``."""
    m5 = m5.sort_values("time").reset_index(drop=True)
    res = scan(m5, cfg)
    tt = trade_table(res.signals, cfg.account.balance)
    out: dict = {"data": {"m5_bars": len(m5), "first": str(m5["time"].iat[0]), "last": str(m5["time"].iat[-1])},
                 "counts": res.counts, "periods": {}}
    for name, (a, b) in PERIODS.items():
        part = _slice(tt, "signal_time", a, b) if len(tt) else tt
        if part.empty:
            out["periods"][name] = {"trades": 0, "buy_and_hold": buy_and_hold(m5, a, b)}
            continue
        m = metrics(part["r"], part["exit_time"] - part["entry_time"])
        m["exit_reasons"] = part["exit_reason"].value_counts().to_dict()
        m["by_session"] = {k: metrics(g["r"]) for k, g in part.groupby("session")}
        m["executable_on_500"] = {"trades": int(part["executable"].sum()),
                                  "unsizable": int((part["size_status"] == "UNSIZABLE").sum()),
                                  "median_min_lot_risk_usd": round(float(part["min_lot_risk_money"].median()), 2),
                                  "median_stop_distance_usd": round(float(part["r_price"].median()), 2)}
        m["buy_and_hold"] = buy_and_hold(m5, a, b)
        rb = random_entries(res, m5, cfg, len(part), a, b, runs=random_runs, strategy_total_r=m["total_r"])
        m["random_entry_benchmark"] = None if rb is None else rb.__dict__
        out["periods"][name] = m
    out["by_year"] = {int(y): metrics(g["r"]) for y, g in tt.groupby(tt["signal_time"].dt.year)} if len(tt) else {}
    out["trades"] = tt
    return out
