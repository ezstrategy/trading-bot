"""``config/feed.yaml``: which price feed the live engine reads (MT5 by default)."""
from __future__ import annotations

import os
from pathlib import Path
from typing import Literal

import yaml
from pydantic import BaseModel, Field

from ..config import ConfigError

FEED_SOURCES = ("mt5", "oanda", "twelvedata")


class FeedSymbol(BaseModel):
    """Instrument figures the engine sizes with (a REST feed has no broker ``symbol_info``)."""

    name: str = "XAUUSD"
    digits: int = 2
    point: float = Field(0.01, gt=0)
    contract_size: float = Field(100.0, gt=0)
    volume_min: float = Field(0.01, gt=0)
    volume_step: float = Field(0.01, gt=0)


class OandaConfig(BaseModel):
    environment: Literal["practice", "live"] = "practice"
    instrument: str = "XAU_USD"
    price: Literal["bid", "mid"] = "bid"


class TwelveDataConfig(BaseModel):
    symbol: str = "XAU/USD"
    max_requests_per_minute: int = Field(8, ge=1)


class CloudConfig(BaseModel):
    """Cloud mode (``python -m quant_engine cloud``): state copy and health rules."""

    instant_paths: list[str] = Field(default_factory=lambda: ["data/signals/messages.jsonl", "data/open_risk.json"])
    periodic_paths: list[str] = Field(default_factory=lambda: ["data/signals/state.json", "data/breakout"])
    bulky_paths: list[str] = Field(default_factory=lambda: ["data/feed"])
    periodic_minutes: float = Field(60.0, gt=0)
    bulky_hours: float = Field(6.0, gt=0)
    health_stale_minutes: float = Field(15.0, gt=0)
    warmup_grace_minutes: float = Field(30.0, gt=0)


class FeedConfig(BaseModel):
    source: Literal["mt5", "oanda", "twelvedata"] = "mt5"
    symbol: FeedSymbol = Field(default_factory=FeedSymbol)
    spread_mode: Literal["broker", "feed"] = "broker"
    broker_spread_points: float = Field(8.0, ge=0)
    store_root: str = "data/feed"
    history_days: int = Field(1100, ge=1)
    resample_days: int = Field(260, ge=1)
    dashboard_days: int = Field(90, ge=1)
    chunk_days: int = Field(15, ge=1, le=17)        # 17 days x 288 = 4896 M5 candles < 5000 per request
    settle_seconds: float = Field(3.0, ge=0)
    min_fetch_seconds: float = Field(20.0, ge=0)
    closed_market_fetch_minutes: float = Field(30.0, ge=0)
    request_timeout_seconds: float = Field(20.0, gt=0)
    max_retries: int = Field(4, ge=1)
    retry_backoff_seconds: float = Field(2.0, ge=0)
    oanda: OandaConfig = Field(default_factory=OandaConfig)
    twelvedata: TwelveDataConfig = Field(default_factory=TwelveDataConfig)
    cloud: CloudConfig = Field(default_factory=CloudConfig)

    @property
    def is_mt5(self) -> bool:
        return self.source == "mt5"

    def store_dir(self) -> str:
        """Storage root of this feed's candles (kept apart from the MT5 ``data/raw`` store)."""
        return str(Path(self.store_root) / self.source)


def load_feed_config(config_dir: str | Path | None = None) -> FeedConfig:
    """Read ``feed.yaml`` (missing file = MT5 defaults); ``QE_FEED`` overrides ``source``."""
    root = Path(config_dir or os.getenv("QE_CONFIG_DIR", "config"))
    path = root / "feed.yaml"
    raw: dict = {}
    if path.exists():
        try:
            raw = yaml.safe_load(path.read_text(encoding="utf-8")) or {}
        except yaml.YAMLError as exc:
            raise ConfigError(f"Invalid YAML in {path}: {exc}") from exc
    env = os.getenv("QE_FEED", "").strip().lower()
    if env:
        if env not in FEED_SOURCES:
            raise ConfigError(f"QE_FEED must be one of {', '.join(FEED_SOURCES)}, not {env!r}")
        raw["source"] = env
    try:
        return FeedConfig(**raw)
    except Exception as exc:  # pydantic ValidationError
        raise ConfigError(f"Invalid configuration in {path}: {exc}") from exc
