"""Historical run of swingbreak with the fixed baseline rules (no optimisation).

Owner decisions 2026-11-30 implemented here:

* 2015-2019 and 2020 onward are reported **separately** (plus the 2023+ main window);
* BUY-only results are compared with **buy-and-hold** gold over the same period, and with a
  **naive long control**: the same exits and guards, entered at the next M30 close after the
  previous control trade ended (shows whether the swing-break entry adds anything over just being
  long gold with this management);
* paper results (every signal, theoretical, and a 0.5%-per-trade reference account) and the
  **executable** $500 account (min-lot / UNSIZABLE rule applied) are reported separately;
* data coverage is measured per period and a period without enough data is reported as
  MISSING DATA: no result is invented for it.

Results are in R (multiples of the initial ATR stop) with spread, slippage and (when known) swap.
"""
from __future__ import annotations

import json
import math
from dataclasses import dataclass, field
from pathlib import Path

import numpy as np
import pandas as pd

from ..instruments import InstrumentSpec
from ..logging_setup import get_logger
from .bars import M30, NY, expected_slots
from .config import SwingbreakConfig
from .indicators import wilder_atr
from .manage import FINAL, Costs, M5Arrays, simulate_buy
from .risk import size_signal
from .rules import REJECTED, SIGNAL, ScanResult, costs_of, scan

log = get_logger(__name__)


@dataclass
class BacktestRun:
    results: dict
    signals: pd.DataFrame
    rejected: pd.DataFrame
    swings: pd.DataFrame
    control: pd.DataFrame
    data_info: dict = field(default_factory=dict)


def _streak(neg: np.ndarray) -> int:
    best = cur = 0
    for v in neg:
        cur = cur + 1 if v else 0
        best = max(best, cur)
    return best


def summary(tr: pd.DataFrame) -> dict:
    """Headline metrics of closed trades (``r`` = net R)."""
    t = tr[tr["status"].isin(FINAL)] if len(tr) else tr
    n = len(t)
    if n == 0:
        return {"trades": 0}
    t = t.sort_values("exit_time")
    r = t["r"].to_numpy(float)
    wins, losses = r[r > 0], r[r <= 0]
    cum = np.cumsum(r)
    dd = float((np.maximum.accumulate(np.r_[0.0, cum])[1:] - cum).max())
    hold = (pd.to_datetime(t["exit_time"]) - pd.to_datetime(t["entry_time"])).dt.total_seconds() / 3600
    sd = float(r.std(ddof=1)) if n > 1 else float("nan")
    return {"trades": n, "win_rate_pct": round(100 * len(wins) / n, 1),
            "profit_factor": round(float(wins.sum() / -losses.sum()), 2) if losses.sum() < 0 else None,
            "expectancy_r": round(float(r.mean()), 3), "net_r": round(float(r.sum()), 2),
            "max_drawdown_r": round(dd, 2), "max_losing_streak": _streak(r <= 0),
            "avg_hold_hours": round(float(hold.mean()), 1),
            "t_stat": round(float(r.mean() / (sd / math.sqrt(n))), 2) if n > 1 and sd > 0 else None,
            "exits": {k: int(v) for k, v in t["status"].value_counts().items()},
            "gross_r_per_trade": round(float(t["r_gross"].mean()), 3)}


def paper_account(tr: pd.DataFrame, start: float, pct: float) -> dict:
    """Theoretical account: every signal taken at exactly ``pct`` % risk (no lot rounding)."""
    eq, peak, dd = start, start, 0.0
    for r in tr.sort_values("exit_time")["r"]:
        eq *= 1 + pct / 100 * float(r)
        peak = max(peak, eq)
        dd = max(dd, (peak - eq) / peak)
    return {"start": start, "end": round(eq, 2), "return_pct": round(100 * (eq / start - 1), 2),
            "max_drawdown_pct": round(100 * dd, 2)}


def executable_account(tr: pd.DataFrame, spec: InstrumentSpec, cfg: SwingbreakConfig, start: float) -> dict:
    """The owner's account: lots from the broker spec at 0.5%, UNSIZABLE signals skipped (paper only)."""
    eq, peak, dd, taken, unsizable, min_risk = start, start, 0.0, 0, 0, []
    slip = cfg.guards.slippage_points * spec.tick_size
    for _, row in tr.sort_values("exit_time").iterrows():
        d = size_signal(spec, cfg.risk, eq, row["entry"], row["stop0"], 0.0, extra_cost=slip)
        min_risk.append(d.min_lot_risk_pct)
        if not d.executable:
            unsizable += 1
            continue
        taken += 1
        eq += float(row["r"]) * float(row["risk"]) * spec.money_per_price_unit(d.lots) - spec.commission(d.lots)
        peak = max(peak, eq)
        dd = max(dd, (peak - eq) / peak if peak > 0 else 0.0)
    return {"start": start, "end": round(eq, 2), "return_pct": round(100 * (eq / start - 1), 2),
            "max_drawdown_pct": round(100 * dd, 2), "taken": taken, "unsizable_paper_only": unsizable,
            "median_min_lot_risk_pct": round(float(np.median(min_risk)), 2) if min_risk else None}


def buy_and_hold(m30: pd.DataFrame) -> dict:
    """Gold bought at the first M30 open of the period and held to the last close."""
    if m30.empty:
        return {}
    c = m30["close"].to_numpy(float)
    first = float(m30["open"].iat[0])
    peak = np.maximum.accumulate(np.r_[first, c])[1:]
    return {"first_open": round(first, 2), "last_close": round(float(c[-1]), 2),
            "return_pct": round(float(100 * (c[-1] / first - 1)), 2),
            "max_drawdown_pct": round(float(100 * ((peak - c) / peak).max()), 2)}


def naive_long_control(m5: pd.DataFrame, m30: pd.DataFrame, cfg: SwingbreakConfig, costs: Costs,
                       point: float) -> pd.DataFrame:
    """Same exits and time guards, entered at the next M30 close after the previous trade ended."""
    if m30.empty:
        return pd.DataFrame()
    x = cfg.exits
    ma = M5Arrays.build(m5, point)
    atr = wilder_atr(*(m30[k].to_numpy(float) for k in ("high", "low", "close")), x.atr_period)
    closes = pd.DatetimeIndex(m30["time"]) + M30
    r0, r1 = (int(v[:2]) + int(v[3:]) / 60 for v in x.rollover_block_ny)
    fri = int(x.no_new_signal_friday_after_ny[:2]) + int(x.no_new_signal_friday_after_ny[3:]) / 60
    ny = closes.tz_convert(NY)
    hm = ny.hour.to_numpy() + ny.minute.to_numpy() / 60
    wd = ny.weekday.to_numpy()
    allowed = ~(((hm >= r0) & (hm < r1)) | ((wd == 4) & (hm >= fri)) | (wd == 5))
    rows, j = [], x.atr_warmup_bars - 1
    n = len(m30)
    while j < n:
        if not allowed[j] or not np.isfinite(atr[j]):
            j += 1
            continue
        e = ma.index_at_or_after(closes[j])
        if e < 0 or ma.t[e] > closes[j] + pd.Timedelta(minutes=cfg.entry.entry_bar_max_delay_min):
            j += 1
            continue
        tr = simulate_buy(ma, e, float(atr[j]), x, costs)
        if not tr.is_final:
            break
        rows.append(tr.to_dict() | {"signal_time": closes[j].isoformat()})
        j = int(closes.searchsorted(pd.Timestamp(tr.exit_time), side="left"))
    return pd.DataFrame(rows)


def _within(df: pd.DataFrame, col: str, start: str | None, end: str | None) -> pd.DataFrame:
    if df.empty:
        return df
    t = pd.to_datetime(df[col], utc=True)
    m = np.ones(len(df), bool)
    if start:
        m &= (t >= pd.Timestamp(start, tz="UTC")).to_numpy()
    if end:
        m &= (t < pd.Timestamp(end, tz="UTC")).to_numpy()
    return df[m].reset_index(drop=True)


def coverage(m30: pd.DataFrame, start: pd.Timestamp, end: pd.Timestamp) -> dict:
    """Share of expected in-session M30 slots in ``[start, end)`` that have a complete candle."""
    exp = expected_slots(start, end)
    t = pd.DatetimeIndex(m30["time"]) if len(m30) else pd.DatetimeIndex([], tz="UTC")
    have = int(((t >= start) & (t < end)).sum())
    first = t[(t >= start) & (t < end)].min() if have else None
    last = t[(t >= start) & (t < end)].max() if have else None
    return {"expected_m30": exp, "complete_m30": have,
            "coverage_pct": round(100 * have / exp, 1) if exp else 0.0,
            "first_bar": None if first is None else first.isoformat(),
            "last_bar": None if last is None else last.isoformat()}


def yearly_coverage(m30: pd.DataFrame, first_year: int, last_year: int, data_end: pd.Timestamp | None = None) -> dict:
    """% coverage per calendar year; the last year is measured only up to ``data_end`` (the data's end),
    so an unfinished year is not reported as missing just because it has not ended yet."""
    out = {}
    for y in range(first_year, last_year + 1):
        s, e = pd.Timestamp(f"{y}-01-01", tz="UTC"), pd.Timestamp(f"{y + 1}-01-01", tz="UTC")
        if data_end is not None:
            e = min(e, pd.Timestamp(data_end))
        out[str(y)] = coverage(m30, s, e)["coverage_pct"] if e > s else 0.0
    return out


def run_backtest(m5: pd.DataFrame, cfg: SwingbreakConfig, spec: InstrumentSpec, data_info: dict | None = None,
                 control: bool = True) -> BacktestRun:
    """Replay the whole history once with the configured (fixed) rules."""
    point = spec.point
    costs = costs_of(cfg, spec.tick_size, point, spec.swap_long_points)
    res: ScanResult = scan(m5, cfg, point=point, costs=costs)
    m30 = res.m30
    sig_rows = []
    for ev in res.events:
        if ev.kind == SIGNAL and ev.trade is not None:
            row = ev.to_row()
            t = ev.trade.to_dict()
            row.update({k: t[k] for k in ("status", "entry", "stop0", "risk", "exit", "exit_time", "r", "r_gross",
                                          "be_moved", "rollovers", "swap_included")})
            row["entry_time"] = t["entry_time"]
            sig_rows.append(row)
    signals = pd.DataFrame(sig_rows)
    rejected = pd.DataFrame([e.to_row() for e in res.events if e.kind == REJECTED])
    swings = pd.DataFrame([s.to_dict() for s in res.swings])
    ctrl = naive_long_control(m5, m30, cfg, costs, point) if control else pd.DataFrame()
    end_all = res.as_of
    periods = {}
    for p in cfg.backtest.periods:
        s = pd.Timestamp(p.start, tz="UTC") if p.start else (pd.Timestamp(m30["time"].iat[0]) if len(m30) else end_all)
        e = pd.Timestamp(p.end, tz="UTC") if p.end else end_all
        e = min(e, end_all)
        cov = coverage(m30, s, e) if e > s else {"expected_m30": 0, "complete_m30": 0, "coverage_pct": 0.0,
                                                 "first_bar": None, "last_bar": None}
        entry: dict = {"start": s.isoformat(), "end": e.isoformat(), "coverage": cov}
        if cov["coverage_pct"] < cfg.backtest.min_coverage_pct:
            entry["status"] = "MISSING DATA"
            entry["note"] = (f"only {cov['coverage_pct']}% of expected M30 candles present "
                             f"(minimum {cfg.backtest.min_coverage_pct}%); no result reported for this period")
            periods[p.name] = entry
            continue
        tr = _within(signals, "signal_time", p.start, p.end) if len(signals) else signals
        tr = tr[tr["status"].isin(FINAL)] if len(tr) else tr
        pm30 = m30[(m30["time"] >= s) & (m30["time"] < e)]
        ct = _within(ctrl, "signal_time", p.start, p.end) if len(ctrl) else ctrl
        rj = _within(rejected, "signal_time", p.start, p.end) if len(rejected) else rejected
        entry.update({
            "status": "OK",
            "strategy": summary(tr),
            "paper_account": paper_account(tr, cfg.risk.paper_equity, cfg.risk.risk_per_trade_pct) if len(tr) else {},
            "executable_account": executable_account(tr, spec, cfg, cfg.risk.account_equity) if len(tr) else {},
            "buy_and_hold": buy_and_hold(pm30),
            "naive_long_control": summary(ct) if len(ct) else {"trades": 0},
            "rejected_setups": {k: int(v) for k, v in
                                (rj["codes"].str.split(",").explode().value_counts().items() if len(rj) else [])},
        })
        periods[p.name] = entry
    first_year = pd.Timestamp(m30["time"].iat[0]).year if len(m30) else 2015
    results = {
        "strategy": "swingbreak", "version": cfg.version, "rule_hash": cfg.rule_hash(),
        "filters_enabled": cfg.filters.enabled_names(),
        "costs": {"spread_floor": costs.spread_floor, "slippage_per_fill": costs.slippage,
                  "swap": "included" if costs.swap_long_points is not None else "NOT INCLUDED (no broker swap value)"},
        "data": {"m5_rows": len(m5), "m30_complete": len(m30), "m30_incomplete_skipped": res.n_incomplete_m30,
                 "first": None if m5.empty else pd.Timestamp(m5["time"].iat[0]).isoformat(),
                 "last": None if m5.empty else pd.Timestamp(m5["time"].iat[-1]).isoformat(),
                 "yearly_coverage_pct": yearly_coverage(m30, min(first_year, 2015), end_all.year, end_all)},
        "swings": {"confirmed": int((swings["status"] == "confirmed").sum()) if len(swings) else 0,
                   "rejected": int((swings["status"] != "confirmed").sum()) if len(swings) else 0},
        "periods": periods,
    }
    missing = [y for y, v in results["data"]["yearly_coverage_pct"].items()
               if v < cfg.backtest.min_coverage_pct]
    results["data"]["years_below_min_coverage"] = missing
    log.info("swingbreak_backtest_done", extra={"signals": len(signals), "rejected": len(rejected),
                                                "missing_years": missing})
    return BacktestRun(results, signals, rejected, swings, ctrl, data_info or {})


def _fmt(d: dict, keys: list[str]) -> str:
    return " | ".join(str(d.get(k, "")) for k in keys)


def write_report(run: BacktestRun, folder: Path) -> Path:
    """report.md + results.json + CSVs (signals, rejected setups, swings, control trades)."""
    folder.mkdir(parents=True, exist_ok=True)
    (folder / "results.json").write_text(json.dumps({**run.results, "data_info": run.data_info}, indent=1,
                                                    default=str), encoding="utf-8")
    for name, df in (("signals", run.signals), ("rejected", run.rejected), ("swings", run.swings),
                     ("control_trades", run.control)):
        df.to_csv(folder / f"{name}.csv", index=False)
    r = run.results
    lines = [f"# swingbreak {r['version']} historical run (baseline, nothing optimised)", "",
             f"Rule hash `{r['rule_hash']}`. Filters enabled: {r['filters_enabled'] or 'none'}. "
             f"Swap: {r['costs']['swap']}.", "",
             f"Data: {r['data']['first']} to {r['data']['last']}, {r['data']['m5_rows']} M5 rows, "
             f"{r['data']['m30_complete']} complete M30 ({r['data']['m30_incomplete_skipped']} incomplete skipped).", "",
             "Coverage by year (% of expected M30 candles): "
             + ", ".join(f"{y}: {v}" for y, v in r["data"]["yearly_coverage_pct"].items()), ""]
    if r["data"]["years_below_min_coverage"]:
        lines += [f"**MISSING DATA:** years below the coverage minimum: {', '.join(r['data']['years_below_min_coverage'])}. "
                  "No result is reported for a period without enough data.", ""]
    head = ["trades", "win_rate_pct", "profit_factor", "expectancy_r", "net_r", "max_drawdown_r", "max_losing_streak"]
    for name, p in r["periods"].items():
        lines += [f"## {name}", ""]
        if p["status"] != "OK":
            lines += [f"**{p['status']}**: {p['note']}", ""]
            continue
        lines += ["| | " + " | ".join(head) + " |", "|---" * (len(head) + 1) + "|",
                  "| swingbreak | " + _fmt(p["strategy"], head) + " |",
                  "| naive long control | " + _fmt(p["naive_long_control"], head) + " |", "",
                  f"Paper account (0.5% every signal): {p['paper_account']}", "",
                  f"Executable account: {p['executable_account']}", "",
                  f"Buy-and-hold gold: {p['buy_and_hold']}", "",
                  f"Rejected setups by reason: {p['rejected_setups']}", ""]
    out = folder / "report.md"
    out.write_text("\n".join(lines), encoding="utf-8")
    return out
