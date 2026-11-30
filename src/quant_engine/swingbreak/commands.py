"""Command-line actions of swingbreak (wired into ``quant_engine.cli``)."""
from __future__ import annotations

import json
from pathlib import Path
from typing import Any, Callable

import pandas as pd

from ..config import AppConfig
from ..data.quality import validate_bars
from ..instruments import InstrumentSpec, load_instruments
from ..timeframes import Timeframe
from .config import load_swingbreak_config
from .store import SwingbreakStore


def add_parsers(sub: Any) -> None:
    """Add the swingbreak-* sub-commands."""
    b = sub.add_parser("swingbreak-backtest", help="Strategy 2 (swingbreak): baseline historical run on M5 data")
    b.add_argument("--dataset", help="dataset version id from the catalog (default: stored MT5 M5 bars)")
    b.add_argument("--start", help="first M5 candle to load (UTC date)")
    b.add_argument("--end", help="load candles before this UTC date")
    b.add_argument("--profile", help="instruments.yaml profile (default profile otherwise)")
    b.add_argument("--out", help="report folder (default reports/swingbreak/<time>)")
    b.add_argument("--no-control", action="store_true", help="skip the naive long control")
    r = sub.add_parser("swingbreak-run", help="Strategy 2 (swingbreak) paper signal service (never trades)")
    r.add_argument("--once", action="store_true", help="run one cycle and exit")
    r.add_argument("--poll", type=float, default=60.0, help="seconds between cycles")
    sub.add_parser("swingbreak-status", help="Strategy 2 (swingbreak): active level and stored signals")


def backtest_cmd(cfg: AppConfig, config_dir: str | None, args: Any, out: Callable[[str], None] = print) -> int:
    from ..breakout.commands import load_m5
    from .backtest import run_backtest, write_report
    scfg = load_swingbreak_config(config_dir)
    spec = load_instruments(config_dir).get(args.profile or None)
    m5, info = load_m5(cfg, args.dataset, args.start or "2015-01-01", args.end)
    if m5.empty:
        out("No M5 candles found. Download MT5 history first (python -m quant_engine download --timeframes M5).")
        return 1
    q = validate_bars(m5, Timeframe.M5, cfg.data.quality, dataset="M5")
    info["quality"] = ("OK" if q.ok else "ISSUES REPORTED (bars used as they are, nothing patched)") + f" {q.counts()}"
    info["instrument_profile"] = spec.name
    run = run_backtest(m5, scfg, spec, data_info=info, control=not args.no_control)
    folder = Path(args.out or Path(scfg.reports_dir) / pd.Timestamp.now(tz="UTC").strftime("%Y%m%dT%H%M%S"))
    report = write_report(run, folder)
    for name, p in run.results["periods"].items():
        if p["status"] != "OK":
            out(f"{name}: {p['status']} ({p['coverage']['coverage_pct']}% coverage)")
            continue
        s, b = p["strategy"], p["buy_and_hold"]
        out(f"{name}: {s.get('trades', 0)} trades, PF {s.get('profit_factor')}, {s.get('expectancy_r')} R/trade | "
            f"buy-and-hold {b.get('return_pct')}% | executable $500: {p['executable_account'].get('taken')} taken, "
            f"{p['executable_account'].get('unsizable_paper_only')} unsizable")
    if run.results["data"]["years_below_min_coverage"]:
        out("MISSING DATA years: " + ", ".join(run.results["data"]["years_below_min_coverage"]))
    out(f"Report: {report}")
    return 0


def status_cmd(cfg: AppConfig, config_dir: str | None, out: Callable[[str], None] = print) -> int:
    from .service import state_path
    scfg = load_swingbreak_config(config_dir)
    p = state_path(scfg)
    if p.exists():
        st = json.loads(p.read_text(encoding="utf-8"))
        out(f"Active swing high: {st.get('active_level')} (swing {st.get('active_swing_time')}, "
            f"known {st.get('active_known_at')}); last M30 close {st.get('last_m30_close')}")
    else:
        out("No state yet: run python -m quant_engine swingbreak-run --once on the PC.")
    store = SwingbreakStore(scfg.store.path)
    for r in store.setups(20):
        out(f"{r['signal_time']} {r['kind']:8s} {r['status']:16s} level {r['level']:.2f} close {r['breakout_close']:.2f} "
            f"sizing {r['sizing'] or '-'} {r['codes'] or ''}")
    out(json.dumps(store.performance()))
    return 0


def run_cmd(cfg: AppConfig, config_dir: str | None, session: Any, args: Any, now: Callable[[], pd.Timestamp] | None,
            out: Callable[[str], None] = print) -> int:
    """Start the paper service on an open MT5 session (broker spec read from MT5)."""
    from .service import SwingbreakService
    scfg = load_swingbreak_config(config_dir)
    if scfg.mode == "off":
        out("swingbreak.yaml mode is off: nothing to do.")
        return 0
    base = load_instruments(config_dir).get()
    info = session.client.call("symbol_info", session.symbol.name)
    acct = session.client.call("account_info", allow_none=True)
    spec = InstrumentSpec.from_symbol_info(info, getattr(acct, "currency", "") or "", name="mt5_live", base=base)

    def equity() -> float | None:
        a = session.client.call("account_info", allow_none=True)
        return float(getattr(a, "equity", 0) or getattr(a, "balance", 0) or 0) or None

    from ..live.risk import OpenRiskBook
    er = cfg.engine.risk                     # shared account rules (docs/RISK_RULES.md)
    scfg = scfg.model_copy(update={"risk": scfg.risk.model_copy(update={
        "risk_per_trade_pct": min(scfg.risk.risk_per_trade_pct, er.per_trade_pct),
        "max_combined_open_pct": min(scfg.risk.max_combined_open_pct, er.max_open_risk_pct)})})
    svc = SwingbreakService(scfg, session.collector, spec, SwingbreakStore(scfg.store.path), equity=equity,
                            book=OpenRiskBook(er.open_risk_file), now=now, point=session.symbol.point or None)
    if args.once:
        out(json.dumps(svc.cycle(), default=str))
        return 0
    out(f"swingbreak paper mode on {session.symbol.name} (signals only, never trades). Ctrl+C to stop.")
    try:
        svc.run_forever(args.poll)
    except KeyboardInterrupt:
        out("Stopped.")
    return 0
