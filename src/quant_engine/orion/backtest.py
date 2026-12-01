"""Baseline backtest of Orion 1.0.0 on stored M5 history (fixed rules, nothing fitted).

Every signal comes from the same :func:`.rules.scan` the paper service uses, and every outcome from
:func:`.manage.simulate` (BUY at the ask / exit on the bid, SELL at the bid / exit on the ask, with
each candle's own MT5 spread floored at ``guards.spread_floor``; stop first when both levels are inside
one M5 candle). Slippage is charged on both fills (``slippage_points`` x tick size, from the broker
spec; GUESS 2 points). Commission from the broker spec (owner: 0). No swap: every trade is closed
before the 17:00 New York rollover.

Results, in R per trade (1R = the signal's own stop distance):

* windows: **2023+ (main, owner 2026-11-27)**, full history, and 2015-2019 / 2020-2022 blocks;
* the rulebook metrics: trades, win rate, profit factor, expectancy, total R, max drawdown (R and %
  at a fixed 0.5% per trade), longest losing streak, t-statistic, BUY vs SELL, session, year, month,
  exit type;
* paper (every signal) vs executable on the $500 account under the shared account rules
  (:func:`quant_engine.research.lb_natural.account_run`: 0.5% per trade, 1% combined, UNSIZABLE).

No result here is a forecast.
"""
from __future__ import annotations

import json
import math
from dataclasses import dataclass, field
from pathlib import Path

import numpy as np
import pandas as pd

from ..instruments import InstrumentSpec
from .config import OrionConfig
from .manage import simulate
from .rules import ScanResult, scan

NY = "America/New_York"
WINDOWS: list[tuple[str, str | None, str | None]] = [
    ("2023+ (main)", "2023-01-01", None),
    ("full history", None, None),
    ("2015-2019", "2015-01-01", "2020-01-01"),
    ("2020-2022", "2020-01-01", "2023-01-01"),
]


def session_of(t: pd.Timestamp) -> str:
    """Session of a UTC time by New York / London clock (DST-correct)."""
    ny = t.tz_convert(NY)
    ldn = t.tz_convert("Europe/London")
    h_ny, h_l = ny.hour + ny.minute / 60, ldn.hour + ldn.minute / 60
    if 8 <= h_l < 13:
        return "London"
    if 13 <= h_l < 16.5 and 8 <= h_ny < 12:
        return "London/NY overlap"
    if 8 <= h_ny < 17:
        return "New York"
    return "Asia"


def trades_frame(res: ScanResult, m5: pd.DataFrame, cfg: OrionConfig, spec: InstrumentSpec,
                 point: float = 0.01) -> pd.DataFrame:
    """One row per signal with its simulated paper outcome and costs."""
    m5 = m5.sort_values("time").reset_index(drop=True)
    times = pd.DatetimeIndex(m5["time"])
    slip = spec.execution.slippage_points * spec.tick_size
    rows = []
    for s in res.signals:
        i = times.searchsorted(s.signal_time)
        j = times.searchsorted(min(s.max_hold_until, s.force_close_at) + pd.Timedelta(hours=1))
        r = simulate(s, m5.iloc[i:j + 1], cfg, point=point)
        if not r.final:
            continue                                        # data ended with the trade open
        cost_r = (2 * slip + 2 * spec.commission_per_lot / (spec.contract_size or 1)) / s.risk_price
        rows.append({"key": s.key, "direction": s.direction, "day": s.day, "entry_time": s.signal_time,
                     "exit_time": pd.Timestamp(r.exit_time), "entry": s.entry, "stop": s.stop, "target": s.target,
                     "risk": s.risk_price, "atr": s.atr, "spread": s.spread, "exit": r.exit_price,
                     "exit_type": r.status, "r_gross": r.r_multiple, "cost_r": round(cost_r, 4),
                     "r": round(r.r_multiple - cost_r, 4), "session": session_of(s.signal_time)})
    return pd.DataFrame(rows)


def r_stats(r: np.ndarray, risk_pct: float = 0.5) -> dict:
    """Rulebook metrics of a sequence of R results (time order)."""
    r = np.asarray(r, dtype=float)
    if not len(r):
        return {"trades": 0}
    g, lo = r[r > 0].sum(), -r[r < 0].sum()
    eq = np.cumsum(r)
    dd_r = float(np.max(np.maximum.accumulate(np.concatenate([[0.0], eq])) - np.concatenate([[0.0], eq])))
    acct = np.cumprod(1 + r * risk_pct / 100)
    peak = np.maximum.accumulate(np.concatenate([[1.0], acct]))
    dd_pct = float(np.max(1 - np.concatenate([[1.0], acct]) / peak)) * 100
    streak = run = 0
    for x in r:
        run = run + 1 if x < 0 else 0
        streak = max(streak, run)
    sd = r.std(ddof=1) if len(r) > 1 else float("nan")
    t = float(r.mean() / (sd / math.sqrt(len(r)))) if len(r) > 1 and sd > 0 else float("nan")
    return {"trades": int(len(r)), "win%": round(100 * float((r > 0).mean()), 1),
            "PF": round(float(g / lo), 2) if lo > 0 else None, "exp_R": round(float(r.mean()), 3),
            "total_R": round(float(r.sum()), 1), "max_dd_R": round(dd_r, 1),
            f"max_dd%_at_{risk_pct:g}%": round(dd_pct, 1), "return%_at_fixed_risk": round(100 * (acct[-1] - 1), 1),
            "max_losing_streak": int(streak), "t_stat": round(t, 2) if np.isfinite(t) else None}


def _window(tr: pd.DataFrame, start: str | None, end: str | None) -> pd.DataFrame:
    x = tr
    if start:
        x = x[x["entry_time"] >= pd.Timestamp(start, tz="UTC")]
    if end:
        x = x[x["entry_time"] < pd.Timestamp(end, tz="UTC")]
    return x


def screening(s: dict, risk_pct: float = 0.5) -> str:
    """Rulebook screening (PF > 1.3, max DD < 10% at 0.5% risk, >= 200 trades)."""
    if not s.get("trades"):
        return "no trades"
    ok = [(s.get("PF") or 0) > 1.3, s.get(f"max_dd%_at_{risk_pct:g}%", 100) < 10, s["trades"] >= 200]
    return "PASSES screening" if all(ok) else "fails screening (" + ", ".join(
        n for n, o in zip(["PF <= 1.3", "DD >= 10%", "< 200 trades"], ok) if not o) + ")"


@dataclass
class OrionBacktest:
    trades: pd.DataFrame
    results: dict = field(default_factory=dict)
    rejections: dict = field(default_factory=dict)
    data: dict = field(default_factory=dict)


def run_backtest(m5: pd.DataFrame, cfg: OrionConfig, spec: InstrumentSpec, *, balance: float = 500.0,
                 per_trade_pct: float = 0.5, max_open_risk_pct: float = 1.0, point: float = 0.01,
                 news=None, data_info: dict | None = None) -> OrionBacktest:
    """Scan, simulate and summarise (see module docstring)."""
    from ..research.lb_natural import account_run
    res = scan(m5, cfg, point=point, news=news)
    tr = trades_frame(res, m5, cfg, spec, point)
    out: dict = {"version": cfg.version, "rule_hash": cfg.rule_hash(), "windows": {}}
    years = pd.DatetimeIndex(m5["time"]).year.value_counts().sort_index()
    data = {**(data_info or {}), "first_m5": str(m5["time"].min()), "last_m5": str(m5["time"].max()),
            "m5_per_year": {str(k): int(v) for k, v in years.items()}, "issues": res.issues.to_dict(),
            "missing_years_2015_2019": [str(y) for y in range(2015, 2020) if y not in years.index],
            "open_at_end": len(res.signals) - len(tr)}
    for name, a, b in WINDOWS:
        x = _window(tr, a, b) if len(tr) else tr
        if not len(x):
            out["windows"][name] = {"all": {"trades": 0}}
            continue
        x = x.sort_values("entry_time")
        w = {"all": r_stats(x["r"].to_numpy(), per_trade_pct)}
        w["screening"] = screening(w["all"], per_trade_pct)
        w["gross_before_slippage"] = r_stats(x["r_gross"].to_numpy(), per_trade_pct)
        for d in ("BUY", "SELL"):
            w[d] = r_stats(x.loc[x["direction"] == d, "r"].to_numpy(), per_trade_pct)
        w["by_session"] = {k: r_stats(v["r"].to_numpy(), per_trade_pct) for k, v in x.groupby("session")}
        w["by_year"] = {str(k): r_stats(v["r"].to_numpy(), per_trade_pct)
                        for k, v in x.groupby(x["entry_time"].dt.year)}
        w["exit_types"] = x["exit_type"].value_counts().to_dict()
        acc, _ = account_run(x.assign(entry_time=x["entry_time"], exit_time=x["exit_time"]), balance,
                             per_trade_pct, max_open_risk_pct, contract=spec.contract_size,
                             volume_min=spec.min_lot, volume_step=spec.lot_step)
        w["account"] = acc
        out["windows"][name] = w
    main = _window(tr, "2023-01-01", None) if len(tr) else tr
    if len(main):
        out["monthly_2023+"] = {str(k): round(float(v), 2) for k, v in
                                main.groupby(main["entry_time"].dt.strftime("%Y-%m"))["r"].sum().items()}
    rej = pd.Series([r.code for r in res.rejections]).value_counts().to_dict() if res.rejections else {}
    return OrionBacktest(tr, out, rej, data)


def _fmt(s: dict, risk_pct: float) -> str:
    if not s.get("trades"):
        return "| 0 | | | | | | | |"
    return (f"| {s['trades']} | {s['win%']} | {s['PF']} | {s['exp_R']} | {s['total_R']} | {s['max_dd_R']} | "
            f"{s[f'max_dd%_at_{risk_pct:g}%']} | {s['max_losing_streak']} | {s['t_stat']} |")


def write_report(bt: OrionBacktest, folder: str | Path, per_trade_pct: float = 0.5) -> Path:
    """report.md, summary.json and trades.csv in ``folder``."""
    f = Path(folder)
    f.mkdir(parents=True, exist_ok=True)
    bt.trades.to_csv(f / "trades.csv", index=False)
    (f / "summary.json").write_text(json.dumps({"results": bt.results, "rejections": bt.rejections,
                                                "data": bt.data}, indent=1, default=str), encoding="utf-8")
    hdr = "| trades | win% | PF | R/trade | total R | max DD (R) | max DD % | losing streak | t |\n|---|---|---|---|---|---|---|---|---|"
    md = [f"# Orion {bt.results['version']} baseline backtest (rule hash {bt.results['rule_hash']})\n",
          "Fixed rules, nothing fitted. R after spread (in the fills) and slippage; no swap (closed before "
          "rollover). Not a forecast.\n",
          f"- Data: {bt.data.get('dataset', '')}, {bt.data['first_m5']} to {bt.data['last_m5']}",
          f"- Missing years 2015-2019: {', '.join(bt.data['missing_years_2015_2019']) or 'none'}",
          f"- Data issues: {bt.data['issues']}; quality: {bt.data.get('quality', '')}",
          f"- Rejected setups by reason: {bt.rejections}\n"]
    for name, w in bt.results["windows"].items():
        md.append(f"## {name}\n")
        if not w["all"].get("trades"):
            md.append("No trades.\n")
            continue
        md += [hdr.replace("| trades", "| set | trades").replace("|---|", "|---|---|", 1)]
        md += [f"| {k} " + _fmt(w[k], per_trade_pct) for k in ("all", "BUY", "SELL")]
        md.append("")
        md.append(f"Screening (PF > 1.3, DD < 10%, >= 200 trades): **{w['screening']}**. "
                  f"Before slippage: {w['gross_before_slippage'].get('exp_R')} R/trade. Exits: {w['exit_types']}\n")
        md.append("By session: " + "; ".join(f"{k} {v['trades']} tr {v['exp_R']} R" for k, v in w["by_session"].items()))
        md.append("\nBy year: " + "; ".join(f"{k} {v['trades']} tr {v['total_R']} R" for k, v in w["by_year"].items()))
        a = w["account"]
        ex = a.get("executable", {})
        md.append(f"\n$500 account (shared rules): {a.get('unsizable%')}% UNSIZABLE; executable "
                  f"{ex.get('trades', 0)} trades, end balance {ex.get('end_balance')}, max DD {ex.get('max_dd%')}%\n")
    if "monthly_2023+" in bt.results:
        md.append("## Monthly R, 2023+\n")
        md.append(", ".join(f"{k}: {v}" for k, v in bt.results["monthly_2023+"].items()))
    (f / "report.md").write_text("\n".join(md) + "\n", encoding="utf-8")
    return f / "report.md"
