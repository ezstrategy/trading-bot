"""A data session on a REST feed: the non-MT5 counterpart of :func:`session.open_session`."""
from __future__ import annotations

from dataclasses import dataclass
from typing import Any, Callable

import pandas as pd

from ..config import AppConfig
from ..data.storage import ParquetStore
from ..logging_setup import get_logger
from ..mt5.symbols import BrokerSymbol
from .collector import FeedCollector
from .config import FeedConfig
from .providers import make_feed

log = get_logger(__name__)


def feed_symbol(fcfg: FeedConfig) -> BrokerSymbol:
    """The instrument as configured in ``feed.yaml`` (a REST feed has no broker ``symbol_info``)."""
    s = fcfg.symbol
    return BrokerSymbol(name=s.name, description=f"{s.name} via {fcfg.source}", digits=s.digits, point=s.point,
                        contract_size=s.contract_size, volume_min=s.volume_min, volume_step=s.volume_step,
                        currency_profit="USD", trade_mode=0, visible=True)


@dataclass
class FeedSession:
    """Same shape as :class:`session.EngineSession` where the live engine needs it; ``client`` is None."""

    cfg: AppConfig
    feed_cfg: FeedConfig
    symbol: BrokerSymbol
    collector: FeedCollector
    client: Any = None
    clock: Any = None

    @property
    def is_feed(self) -> bool:
        return True

    def spread_now(self) -> float | None:
        """Spread in price units used for 'spread now' checks (broker spread unless spread_mode: feed)."""
        pts = self.feed_cfg.broker_spread_points
        if self.feed_cfg.spread_mode == "feed" and not self.collector.m5.empty:
            pts = float(self.collector.m5["spread"].iat[-1])
        return round(pts * self.symbol.point, 5)

    def close(self) -> None:
        self.collector.save()

    def __enter__(self) -> "FeedSession":
        return self

    def __exit__(self, *exc: object) -> None:
        self.close()


def feed_app_config(cfg: AppConfig, fcfg: FeedConfig) -> AppConfig:
    """``cfg`` with the bar store pointed at the feed's own store, so feed candles never mix with MT5's."""
    data = cfg.data.model_copy(update={"storage": cfg.data.storage.model_copy(update={"root": fcfg.store_dir()})})
    return cfg.model_copy(update={"data": data})


def open_feed_session(cfg: AppConfig, fcfg: FeedConfig, now: Callable[[], pd.Timestamp] | None = None,
                      feed: Any | None = None, warmup: bool = True) -> FeedSession:
    """Build the feed, load its stored candles and download the missing history (``warmup``)."""
    now = now or (lambda: pd.Timestamp.now(tz="UTC"))
    feed = feed or make_feed(fcfg)
    store = ParquetStore(fcfg.store_dir())
    col = FeedCollector(feed, fcfg, store, cfg.engine.instrument, now=now)
    if warmup:
        col.warmup()
    log.info("feed_session_ready", extra=col.status())
    return FeedSession(cfg, fcfg, feed_symbol(fcfg), col)
