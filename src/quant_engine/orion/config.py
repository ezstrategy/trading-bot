"""Settings of the Orion-inspired breakout (``config/orion.yaml``), validated with pydantic.

These settings belong to this strategy only. Nothing here reads or changes the shared risk settings
in ``engine.yaml`` or another strategy's configuration.
"""
from __future__ import annotations

import hashlib
import json
import os
import re
from pathlib import Path
from typing import Literal

import yaml
from pydantic import BaseModel, ConfigDict, Field, field_validator, model_validator

from ..config import ConfigError

_HHMM = re.compile(r"^([01]\d|2[0-3]):[0-5]\d$")


def _check_hhmm(v: str) -> str:
    if not _HHMM.match(v):
        raise ValueError(f"time {v!r} must be HH:MM")
    return v


class _Strict(BaseModel):
    model_config = ConfigDict(extra="forbid")


class DayConfig(_Strict):
    """How D1 candles are built from M5."""
    boundary: Literal["new_york_17", "utc_midnight"] = "new_york_17"
    min_m5_bars_per_day: int = Field(100, ge=1)
    holidays_mmdd: list[str] = Field(default_factory=lambda: ["12-25", "01-01"])

    @field_validator("holidays_mmdd")
    @classmethod
    def _mmdd(cls, v: list[str]) -> list[str]:
        for x in v:
            if not re.match(r"^(0[1-9]|1[0-2])-(0[1-9]|[12]\d|3[01])$", x):
                raise ValueError(f"holiday {x!r} must be MM-DD")
        return v


class TrendConfig(_Strict):
    sma_period: int = Field(200, ge=2)
    test: Literal["close", "whole_candle"] = "close"
    max_incomplete_days_in_window: int = Field(5, ge=0)


class EntryConfig(_Strict):
    skip_gap_breakouts: bool = True
    rearm: Literal["once_per_day", "after_close_inside"] = "once_per_day"
    max_rearms: int = Field(1, ge=0)
    entry_max_delay_minutes: int = Field(10, ge=0)
    last_signal_ny: str = "15:30"

    @field_validator("last_signal_ny")
    @classmethod
    def _hhmm(cls, v: str) -> str:
        return _check_hhmm(v)


class ExitConfig(_Strict):
    atr_period: int = Field(14, ge=1)
    atr_warmup_bars: int = Field(100, ge=1)
    stop_atr_mult: float = Field(2.0, gt=0)
    target_r: float = Field(2.0, gt=0)
    breakeven_enabled: bool = True
    breakeven_at_r: float = Field(1.0, gt=0)
    trailing_enabled: bool = False
    trail_start_r: float = Field(1.0, ge=0)
    trail_atr_mult: float = Field(2.0, gt=0)
    max_holding_hours: float = Field(8.0, gt=0)
    force_close_ny: str = "16:45"

    @field_validator("force_close_ny")
    @classmethod
    def _hhmm(cls, v: str) -> str:
        return _check_hhmm(v)

    @model_validator(mode="after")
    def _atr_warmup(self) -> "ExitConfig":
        if self.atr_warmup_bars < self.atr_period:
            raise ValueError("atr_warmup_bars must be >= atr_period")
        return self


class SignalConfig(_Strict):
    expiry_minutes: float = Field(15, gt=0)
    max_chase_r: float = Field(0.3, ge=0)
    expire_on_stop_touch: bool = True


class GuardsConfig(_Strict):
    spread_floor: float = Field(0.08, ge=0)
    max_spread: float = Field(0.40, gt=0)
    max_spread_pct_of_stop: float = Field(10.0, gt=0)
    max_data_age_minutes: float = Field(10, gt=0)


class AtrBandFilter(_Strict):
    enabled: bool = False
    lookback_days: int = Field(20, ge=1)
    min_pct: float = Field(20, ge=0, le=100)
    max_pct: float = Field(90, ge=0, le=100)

    @model_validator(mode="after")
    def _order(self) -> "AtrBandFilter":
        if self.min_pct >= self.max_pct:
            raise ValueError("atr_band.min_pct must be below max_pct")
        return self


class MinDistanceFilter(_Strict):
    enabled: bool = False
    atr_mult: float = Field(0.10, ge=0)


class FalseBreakoutFilter(_Strict):
    enabled: bool = False
    mode: Literal["two_closes", "strong_close"] = "two_closes"
    strong_close_fraction: float = Field(0.30, gt=0, le=1)


class NewsFilter(_Strict):
    enabled: bool = False
    calendar_file: str = "data/news/calendar.csv"
    currencies: list[str] = Field(default_factory=lambda: ["USD"])
    impact: list[str] = Field(default_factory=lambda: ["High"])
    before_minutes: int = Field(30, ge=0)
    after_minutes: int = Field(30, ge=0)


class SessionFilter(_Strict):
    enabled: bool = False
    windows_utc: list[str] = Field(default_factory=lambda: ["07:00-20:00"])

    @field_validator("windows_utc")
    @classmethod
    def _windows(cls, v: list[str]) -> list[str]:
        for w in v:
            a, _, b = w.partition("-")
            _check_hhmm(a)
            _check_hhmm(b)
        return v


class FiltersConfig(_Strict):
    atr_band: AtrBandFilter = Field(default_factory=AtrBandFilter)
    min_breakout_distance: MinDistanceFilter = Field(default_factory=MinDistanceFilter)
    false_breakout: FalseBreakoutFilter = Field(default_factory=FalseBreakoutFilter)
    news: NewsFilter = Field(default_factory=NewsFilter)
    session: SessionFilter = Field(default_factory=SessionFilter)

    def enabled(self) -> list[str]:
        """Names of the optional filters that are switched on."""
        return [k for k in type(self).model_fields if getattr(self, k).enabled]


class RiskConfig(_Strict):
    account_equity_fallback: float = Field(500, gt=0)
    risk_per_trade_pct: float = Field(0.5, gt=0)
    max_combined_open_pct: float = Field(1.0, gt=0)
    manual_approval_required: bool = True

    @model_validator(mode="after")
    def _limits(self) -> "RiskConfig":
        if not self.manual_approval_required:
            raise ValueError("manual_approval_required cannot be switched off (signals only)")
        if self.risk_per_trade_pct > self.max_combined_open_pct:
            raise ValueError("risk_per_trade_pct is above max_combined_open_pct")
        if self.max_combined_open_pct > 1.0:
            raise ValueError("max_combined_open_pct may not exceed 1.0 (owner 2026-11-30)")
        return self


class StoreConfig(_Strict):
    path: str = "data/orion/signals.sqlite"


class OrionConfig(_Strict):
    """All Orion settings."""
    mode: Literal["off", "paper"] = "paper"
    version: str = "1.0.0"
    symbol: str = "XAUUSD"
    day: DayConfig = Field(default_factory=DayConfig)
    trend: TrendConfig = Field(default_factory=TrendConfig)
    entry: EntryConfig = Field(default_factory=EntryConfig)
    exit: ExitConfig = Field(default_factory=ExitConfig)
    signal: SignalConfig = Field(default_factory=SignalConfig)
    guards: GuardsConfig = Field(default_factory=GuardsConfig)
    filters: FiltersConfig = Field(default_factory=FiltersConfig)
    risk: RiskConfig = Field(default_factory=RiskConfig)
    store: StoreConfig = Field(default_factory=StoreConfig)

    def rule_hash(self) -> str:
        """Short hash of every rule parameter (identifies the exact rule set behind a signal)."""
        d = self.model_dump(include={"version", "day", "trend", "entry", "exit", "signal", "guards", "filters"})
        return hashlib.sha256(json.dumps(d, sort_keys=True).encode()).hexdigest()[:12]


def load_orion_config(config_dir: str | Path | None = None) -> OrionConfig:
    """Load ``orion.yaml`` from ``config_dir`` (default ``$QE_CONFIG_DIR`` or ``config``)."""
    folder = Path(config_dir or os.environ.get("QE_CONFIG_DIR", "config"))
    path = folder / "orion.yaml"
    if not path.exists():
        return OrionConfig()
    try:
        raw = yaml.safe_load(path.read_text(encoding="utf-8")) or {}
        return OrionConfig(**raw)
    except Exception as exc:  # pydantic.ValidationError, yaml errors
        raise ConfigError(f"{path}: {exc}") from exc
