"""Command-line actions of the Orion strategy (wired into ``quant_engine.cli``).

* ``orion-scan``: replay the rules over stored M5 history and write every signal and rejected
  setup to CSV (a list of signals only; no performance numbers: the unified backtest comes later);
* ``orion-run``: paper signal service on live MT5 data (never trades);
* ``orion-status``: recent signals, rejections and the paper / executable summaries;
* ``orion-approve KEY`` / ``orion-decline KEY``: record the owner's manual decision.
"""
from __future__ import annotations

import json
from pathlib import Path
from typing import Any, Callable

import pandas as pd

from ..config import AppConfig
from ..data.quality import validate_bars
from ..instruments import InstrumentSpec, load_instruments
from ..timeframes import Timeframe
from .config import load_orion_config
from .rules import Quote, scan
from .store import OrionStore, StoreError


def add_parsers(sub: Any) -> None:
    """Add the orion-* sub-commands."""
    s = sub.add_parser("orion-scan", help="Strategy 1 (Orion): list signals + rejected setups over stored M5 history")
    s.add_argument("--dataset", help="dataset version id from the catalog (default: stored MT5 M5 bars)")
    s.add_argument("--start", help="first M5 candle to load (UTC date)")
    s.add_argument("--end", help="load candles before this UTC date")
    s.add_argument("--out", help="output folder (default reports/orion/<time>)")
    r = sub.add_parser("orion-run", help="Strategy 1 (Orion): paper signal service (never trades)")
    r.add_argument("--once", action="store_true", help="run one cycle and exit")
    r.add_argument("--poll", type=float, default=30.0, help="seconds between cycles")
    b = sub.add_parser("orion-backtest", help="Strategy 1 (Orion): baseline backtest on stored M5 history (fixed rules)")
    b.add_argument("--dataset", help="dataset version id from the catalog (default: stored MT5 M5 bars)")
    b.add_argument("--start", help="first M5 candle to load (UTC date)")
    b.add_argument("--end", help="load candles before this UTC date")
    b.add_argument("--out", help="report folder (default reports/orion/backtest_<time>)")
    sub.add_parser("orion-status", help="Strategy 1 (Orion): stored signals and summaries")
    a = sub.add_parser("orion-approve", help="record your manual approval of an Orion signal")
    a.add_argument("key")
    a.add_argument("--note", default="")
    d = sub.add_parser("orion-decline", help="record that you declined an Orion signal")
    d.add_argument("key")
    d.add_argument("--note", default="")


def news_lookup(cfg_news: Any) -> Callable[[pd.Timestamp], str | None] | None:
    """Blackout lookup from the calendar CSV (time, currency, impact, title), or None if absent."""
    p = Path(cfg_news.calendar_file)
    if not cfg_news.enabled or not p.exists():
        return None
    cal = pd.read_csv(p)
    cal["time"] = pd.to_datetime(cal["time"], utc=True)
    cal = cal[cal["currency"].isin(cfg_news.currencies) & cal["impact"].isin(cfg_news.impact)]
    before, after = pd.Timedelta(minutes=cfg_news.before_minutes), pd.Timedelta(minutes=cfg_news.after_minutes)
    starts, ends = (cal["time"] - before).to_numpy(), (cal["time"] + after).to_numpy()
    titles = cal["title"].astype(str).to_numpy()

    def lookup(t: pd.Timestamp) -> str | None:
        x = pd.Timestamp(t).to_datetime64()
        hit = (starts <= x) & (x < ends)
        return f"news blackout: {titles[hit.argmax()]}" if hit.any() else None
    return lookup


def year_coverage(m5: pd.DataFrame) -> dict[str, int]:
    """M5 candles per calendar year (to report missing history, e.g. 2015-2019)."""
    if m5.empty:
        return {}
    return {str(k): int(v) for k, v in pd.DatetimeIndex(m5["time"]).year.value_counts().sort_index().items()}


def scan_cmd(cfg: AppConfig, config_dir: str | None, args: Any, out: Callable[[str], None] = print) -> int:
    from ..breakout.commands import load_m5
    ocfg = load_orion_config(config_dir)
    m5, info = load_m5(cfg, args.dataset, args.start, args.end)
    if m5.empty:
        out("No M5 candles found. Download MT5 history first (python -m quant_engine download --timeframes M5).")
        return 1
    q = validate_bars(m5, Timeframe.M5, cfg.data.quality, dataset="M5")
    if ocfg.filters.news.enabled and not Path(ocfg.filters.news.calendar_file).exists():
        out(f"News filter is on but {ocfg.filters.news.calendar_file} is missing: the filter cannot run.")
        return 1
    res = scan(m5, ocfg, news=news_lookup(ocfg.filters.news))
    folder = Path(args.out or Path("reports/orion") / pd.Timestamp.now(tz="UTC").strftime("%Y%m%dT%H%M%S"))
    folder.mkdir(parents=True, exist_ok=True)
    pd.DataFrame([s.to_dict() for s in res.signals]).to_csv(folder / "signals.csv", index=False)
    pd.DataFrame([r.to_dict() for r in res.rejections]).to_csv(folder / "rejections.csv", index=False)
    cov = year_coverage(m5)
    summary = {"data": info, "quality": q.counts(), "data_issues": res.issues.to_dict(), "m5_per_year": cov,
               "version": ocfg.version, "rule_hash": ocfg.rule_hash(), "signals": len(res.signals),
               "buy": sum(s.direction == "BUY" for s in res.signals),
               "sell": sum(s.direction == "SELL" for s in res.signals),
               "rejections_by_code": pd.Series([r.code for r in res.rejections]).value_counts().to_dict()
               if res.rejections else {}}
    (folder / "summary.json").write_text(json.dumps(summary, indent=1, default=str), encoding="utf-8")
    missing = [str(y) for y in range(2015, 2020) if str(y) not in cov]
    out(f"Orion {ocfg.version}: {summary['signals']} signals ({summary['buy']} BUY / {summary['sell']} SELL), "
        f"{len(res.rejections)} rejected setups. No performance figures: the unified backtest comes later.")
    if missing:
        out(f"Missing M5 history for {', '.join(missing)}: not tested, nothing invented.")
    out(f"Files: {folder}")
    return 0


def backtest_cmd(cfg: AppConfig, config_dir: str | None, args: Any, out: Callable[[str], None] = print) -> int:
    """Baseline backtest (rules exactly as in orion.yaml; nothing optimised)."""
    from ..breakout.commands import load_m5
    from .backtest import run_backtest, write_report
    from .risk import AccountRules
    ocfg = load_orion_config(config_dir)
    m5, info = load_m5(cfg, args.dataset, args.start, args.end)
    if m5.empty:
        out("No M5 candles found. Download MT5 history first (python -m quant_engine download --timeframes M5).")
        return 1
    q = validate_bars(m5, Timeframe.M5, cfg.data.quality, dataset="M5")
    info["quality"] = ("OK" if q.ok else "ISSUES REPORTED (bars used as they are, nothing patched)") + f" {q.counts()}"
    spec = load_instruments(config_dir).get(None)
    rules = AccountRules.from_app(cfg)
    bt = run_backtest(m5, ocfg, spec, balance=rules.equity_fallback, per_trade_pct=rules.per_trade_pct,
                      max_open_risk_pct=rules.max_open_risk_pct, point=spec.point,
                      news=news_lookup(ocfg.filters.news), data_info=info)
    folder = Path(args.out or Path("reports/orion") / ("backtest_" + pd.Timestamp.now(tz="UTC").strftime("%Y%m%dT%H%M%S")))
    rep = write_report(bt, folder, rules.per_trade_pct)
    for name, w in bt.results["windows"].items():
        a = w["all"]
        out(f"{name}: {a.get('trades', 0)} trades, PF {a.get('PF')}, {a.get('exp_R')} R/trade, total {a.get('total_R')} R, "
            f"max DD {a.get('max_dd_R')} R | {w.get('screening', '')}")
    if bt.data["missing_years_2015_2019"]:
        out(f"Missing M5 history for {', '.join(bt.data['missing_years_2015_2019'])}: not tested, nothing invented.")
    out(f"Report: {rep}")
    return 0


def status_cmd(config_dir: str | None, out: Callable[[str], None] = print) -> int:
    ocfg = load_orion_config(config_dir)
    st = OrionStore(ocfg.store.path)
    for r in st.signals(20):
        out(f"{r['signal_time']} {r['direction']:4s} entry {r['entry']:.2f} SL {r['stop']:.2f} TP {r['target']:.2f} "
            f"{r['approval']:16s} {r['size_status']:12s} paper {r['paper_status']} | {r['key']}")
    for r in st.rejections(10):
        out(f"rejected {r['time']} {r['direction']} {r['code']}: {r['detail']}")
    out(json.dumps(st.performance()))
    return 0


def decision_cmd(cfg: AppConfig, config_dir: str | None, args: Any, approve: bool,
                 out: Callable[[str], None] = print) -> int:
    from .risk import STRATEGY, AccountRules, OpenRiskBook
    ocfg = load_orion_config(config_dir)
    st = OrionStore(ocfg.store.path)
    now = pd.Timestamp.now(tz="UTC")
    try:
        row = st.approve(args.key, now, args.note) if approve else st.decline(args.key, now, args.note)
    except StoreError as exc:
        out(f"Refused: {exc}")
        if st.get(args.key) and st.get(args.key)["approval"] == "expired":
            OpenRiskBook(AccountRules.from_app(cfg).open_risk_file).close(STRATEGY, args.key)
        return 1
    if not approve:
        OpenRiskBook(AccountRules.from_app(cfg).open_risk_file).close(STRATEGY, args.key)
    out(f"{row['key']}: {row['approval']} (recorded only; nothing is executed by the engine)")
    return 0


def run_cmd(cfg: AppConfig, config_dir: str | None, session: Any, args: Any, now: Callable[[], pd.Timestamp] | None,
            out: Callable[[str], None] = print) -> int:
    """Start the paper service on an open MT5 session (broker spec read from MT5)."""
    from .service import OrionService
    ocfg = load_orion_config(config_dir)
    if ocfg.mode == "off":
        out("orion.yaml mode is off: nothing to do.")
        return 0
    base = load_instruments(config_dir).get(None)
    info = session.client.call("symbol_info", session.symbol.name)
    acct = session.client.call("account_info", allow_none=True)
    spec = InstrumentSpec.from_symbol_info(info, getattr(acct, "currency", "") or "", name="mt5_live", base=base)

    def equity() -> float | None:
        a = session.client.call("account_info", allow_none=True)
        return float(getattr(a, "equity", 0) or getattr(a, "balance", 0) or 0) or None

    def quote() -> Quote | None:
        t = session.client.call("symbol_info_tick", session.symbol.name, allow_none=True)
        if t is None:
            return None
        return Quote((now or (lambda: pd.Timestamp.now(tz="UTC")))(), float(t.bid), float(t.ask))

    from .risk import AccountRules
    svc = OrionService(ocfg, session.collector, spec, OrionStore(ocfg.store.path), rules=AccountRules.from_app(cfg),
                       equity=equity, quote=quote,
                       news=news_lookup(ocfg.filters.news), now=now, point=session.symbol.point or None)
    if args.once:
        out(json.dumps(svc.cycle(), default=str))
        return 0
    out(f"Orion paper mode on {session.symbol.name} (signals only, never trades). Ctrl+C to stop.")
    try:
        svc.run_forever(args.poll)
    except KeyboardInterrupt:
        out("Stopped.")
    return 0
