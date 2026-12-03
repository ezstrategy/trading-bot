"""Build the live signal engine (London breakout + extra strategies) on an MT5 or a REST-feed session.

Used by ``python -m quant_engine run`` (PC, MT5 by default) and ``python -m quant_engine cloud``
(Render, REST feed). Both run exactly the same strategy code; only the data session differs.
SIGNALS ONLY: nothing here places, modifies or closes orders.
"""
from __future__ import annotations

from pathlib import Path
from typing import Any, Callable

import pandas as pd

from ..config import AppConfig
from ..logging_setup import get_logger
from ..notify.telegram import Notifier
from .engine import SignalEngine

log = get_logger(__name__)


def is_feed_session(session: Any) -> bool:
    """True for a :class:`feeds.session.FeedSession` (no MT5 client)."""
    return bool(getattr(session, "is_feed", False))


def _balance(session: Any) -> Callable[[], float | None]:
    if is_feed_session(session) or getattr(session, "client", None) is None:
        return lambda: None       # no broker account: engine.yaml live.balance_fallback is used

    def balance() -> float | None:
        info = session.client.call("account_info", allow_none=True)
        return float(getattr(info, "balance", 0) or 0) or None

    return balance


def build_addons(cfg: AppConfig, session: Any, eng: SignalEngine, config_dir: str | None) -> list:
    """Extra strategies of ``engine.yaml`` ``live.extra_strategies`` (live/addons.py), sharing the engine's
    Telegram notifier and open-risk ledger."""
    from . import addons as ad
    live, out = cfg.engine.live, []
    feed = is_feed_session(session)
    for name in live.extra_strategies:
        if name == ad.PMH:
            from ..breakout.commands import live_inputs, spec_for
            from ..breakout.config import load_breakout_config
            bcfg = load_breakout_config(config_dir)
            if feed:
                # no broker symbol_info / account: the configured instrument profile, balance fallback,
                # and the broker spread (or the feed's, spread_mode: feed) as "spread now"
                spec, equity, spread_now = spec_for(config_dir, bcfg), (lambda: None), session.spread_now
            else:
                spec, equity, spread_now = live_inputs(config_dir, bcfg, session)
            out.append(ad.PMHAddon.build(bcfg, session.collector, spec, eng, equity=equity, spread_now=spread_now,
                                         point=session.symbol.point or None))
        elif name == ad.TP:
            from ..trendpullback.config import load_trendpullback_config
            tcfg = load_trendpullback_config(Path(config_dir) / "trendpullback.yaml" if config_dir else None)
            # a feed collector already holds the full M5 history in memory: no separate seed file
            seed = None if feed else ad.load_seed(cfg.data.storage.root, cfg.engine.instrument)
            out.append(ad.TrendPullbackAddon(tcfg, session.collector, live.trend_pullback_history_days, seed,
                                             live.extra_max_signal_age_minutes))
    return out


def build_engine(cfg: AppConfig, session: Any, notifier: Notifier, config_dir: str | None = None,
                 now: Callable[[], pd.Timestamp] | None = None,
                 news_fetch: Callable[[str], str] | None = None) -> SignalEngine:
    """The live engine with its extra strategies, on ``session`` (MT5 or REST feed)."""
    eng = SignalEngine(cfg, session.collector, session.symbol, notifier, balance=_balance(session), now=now,
                       news_fetch=news_fetch)
    eng.addons = build_addons(cfg, session, eng, config_dir)
    return eng


def strategy_names(cfg: AppConfig, eng: SignalEngine) -> list[str]:
    """Names of the live strategies (for logs, /health and the CLI)."""
    return ["london" if cfg.strategy.mode == "london" else cfg.strategy.mode] + [a.name for a in eng.addons]
