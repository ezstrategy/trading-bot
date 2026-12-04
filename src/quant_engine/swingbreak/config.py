"""Settings of the swingbreak strategy (``config/swingbreak.yaml``), validated with pydantic.

The validators enforce the owner's fixed decisions (2026-11-30): signals only, BUY only, manual
approval, only the most recent swing high, 0.5% per trade and a 1% combined cap.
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

STRATEGY_ID = "swingbreak"
STRATEGY_NAME = "Strategy 2: swing breakout (Happy Gold-inspired)"
_HM = re.compile(r"^([01]\d|2[0-3]):[0-5]\d$")


class _Strict(BaseModel):
    model_config = ConfigDict(extra="forbid")


def _hm(v: str) -> str:
    if not _HM.match(v):
        raise ValueError(f"time {v!r} must be HH:MM")
    return v


class SwingSettings(_Strict):
    """Fractal swing-high detection on M30."""
    left: int = Field(12, ge=1)
    right: int = Field(12, ge=1)
    tie_rule: Literal["first_of_plateau", "strict"] = "first_of_plateau"
    min_depth_atr: float = Field(0.0, ge=0)
    reject_on_data_gap: bool = True
    level_selection: Literal["most_recent"] = "most_recent"
    max_level_age_bars: int = Field(0, ge=0)


class EntrySettings(_Strict):
    skip_gap_breakouts: bool = True
    consume_on_rejected: bool = True
    max_open_signals: int = Field(1, ge=1)
    entry_bar_max_delay_min: float = Field(10, gt=0)


class BreakevenSettings(_Strict):
    enabled: bool = True
    trigger_r: float = Field(1.0, gt=0)
    offset_r: float = Field(0.0, ge=0)


class TrailingSettings(_Strict):
    enabled: bool = False
    start_r: float = Field(1.5, gt=0)
    atr_mult: float = Field(2.0, gt=0)


class ExitSettings(_Strict):
    atr_period: int = Field(14, ge=1)
    atr_warmup_bars: int = Field(100, ge=1)
    stop_atr_mult: float = Field(2.0, gt=0)
    tp_r: float | None = Field(3.0, gt=0)
    breakeven: BreakevenSettings = Field(default_factory=BreakevenSettings)
    trailing: TrailingSettings = Field(default_factory=TrailingSettings)
    max_hold_hours: float = Field(24, gt=0)
    friday_close_ny: str = "16:30"
    no_new_signal_friday_after_ny: str = "12:00"
    rollover_block_ny: list[str] = Field(default_factory=lambda: ["16:30", "18:00"])
    expiry_minutes: float = Field(15, gt=0)
    max_chase_r: float = Field(0.3, ge=0)

    @field_validator("friday_close_ny", "no_new_signal_friday_after_ny")
    @classmethod
    def _t(cls, v: str) -> str:
        return _hm(v)

    @field_validator("rollover_block_ny")
    @classmethod
    def _rb(cls, v: list[str]) -> list[str]:
        if len(v) != 2:
            raise ValueError("rollover_block_ny needs [start, end]")
        return [_hm(x) for x in v]

    @model_validator(mode="after")
    def _exit(self) -> "ExitSettings":
        if self.tp_r is None and not self.trailing.enabled:
            raise ValueError("tp_r: null (no target) needs trailing.enabled: true")
        return self


class GuardSettings(_Strict):
    max_spread: float = Field(0.40, gt=0)
    max_spread_pct_of_stop: float = Field(10, gt=0)
    spread_floor: float = Field(0.08, ge=0)
    slippage_points: float = Field(2, ge=0)
    max_feed_age_min: float = Field(10, gt=0)


class RiskSettings(_Strict):
    account_equity: float = Field(500, gt=0)
    risk_per_trade_pct: float = Field(0.5, gt=0)
    max_combined_open_pct: float = Field(1.0, gt=0)
    paper_equity: float = Field(10000, gt=0)

    @model_validator(mode="after")
    def _caps(self) -> "RiskSettings":
        # Owner decision 2026-11-30: 0.5% per trade, combined open risk never above 1%.
        if self.risk_per_trade_pct > 0.5:
            raise ValueError("risk_per_trade_pct may not exceed 0.5 (owner decision 2026-11-30)")
        if self.max_combined_open_pct > 1.0:
            raise ValueError("max_combined_open_pct may not exceed 1.0 (owner decision 2026-11-30)")
        if self.risk_per_trade_pct > self.max_combined_open_pct:
            raise ValueError("risk_per_trade_pct is above max_combined_open_pct")
        return self


class D1Trend(_Strict):
    enabled: bool = False
    sma_period: int = Field(50, ge=2)


class Momentum(_Strict):
    enabled: bool = False
    rsi_period: int = Field(14, ge=2)
    min_rsi: float = Field(55, ge=0, le=100)


class MinDistance(_Strict):
    enabled: bool = False
    atr_mult: float = Field(0.10, ge=0)


class AtrBand(_Strict):
    enabled: bool = False
    lookback_days: int = Field(20, ge=1)
    min_pct: float = Field(20, ge=0, le=100)
    max_pct: float = Field(90, ge=0, le=100)


class StrictSpread(_Strict):
    enabled: bool = False
    max_spread: float = Field(0.20, gt=0)


class FalseBreak(_Strict):
    enabled: bool = False
    mode: Literal["strong_close", "confirm_close"] = "strong_close"
    strong_close_top_pct: float = Field(30, gt=0, le=100)


class FilterSettings(_Strict):
    """Optional quality filters; all OFF by default (test one at a time later)."""
    d1_trend: D1Trend = Field(default_factory=D1Trend)
    m30_momentum: Momentum = Field(default_factory=Momentum)
    min_break_distance: MinDistance = Field(default_factory=MinDistance)
    atr_band: AtrBand = Field(default_factory=AtrBand)
    strict_spread: StrictSpread = Field(default_factory=StrictSpread)
    false_break: FalseBreak = Field(default_factory=FalseBreak)

    def enabled_names(self) -> list[str]:
        return [k for k in type(self).model_fields if getattr(self, k).enabled]


class Period(_Strict):
    name: str
    start: str | None = None
    end: str | None = None


class BacktestSettings(_Strict):
    periods: list[Period] = Field(default_factory=lambda: [
        Period(name="2015-2019", start="2015-01-01", end="2020-01-01"),
        Period(name="2020+", start="2020-01-01"),
        Period(name="2023+ (main window)", start="2023-01-01")])
    min_coverage_pct: float = Field(90, ge=0, le=100)


class StoreSettings(_Strict):
    path: str = "data/swingbreak/signals.sqlite"


class SwingbreakConfig(_Strict):
    """Whole ``swingbreak.yaml``."""
    version: str = "1.0.0"
    symbol: str = "XAUUSD"
    execution_mode: str = "signals_only"
    direction: str = "buy_only"
    manual_approval_required: bool = True
    mode: Literal["off", "paper"] = "paper"
    swings: SwingSettings = Field(default_factory=SwingSettings)
    entry: EntrySettings = Field(default_factory=EntrySettings)
    exits: ExitSettings = Field(default_factory=ExitSettings)
    guards: GuardSettings = Field(default_factory=GuardSettings)
    risk: RiskSettings = Field(default_factory=RiskSettings)
    filters: FilterSettings = Field(default_factory=FilterSettings)
    backtest: BacktestSettings = Field(default_factory=BacktestSettings)
    store: StoreSettings = Field(default_factory=StoreSettings)
    reports_dir: str = "reports/swingbreak"

    @model_validator(mode="after")
    def _fixed(self) -> "SwingbreakConfig":
        if self.execution_mode != "signals_only":
            raise ValueError("execution_mode must be signals_only (this module never trades)")
        if self.direction != "buy_only":
            raise ValueError("direction must be buy_only (owner spec: BUY signals only)")
        if not self.manual_approval_required:
            raise ValueError("manual_approval_required cannot be switched off")
        if self.symbol.upper() != "XAUUSD":
            raise ValueError("swingbreak is specified for XAUUSD only")
        return self

    def rule_hash(self) -> str:
        """Short hash of every rule parameter (identifies an exact rule set)."""
        d = self.model_dump(include={"version", "swings", "entry", "exits", "guards", "filters"})
        return hashlib.sha256(json.dumps(d, sort_keys=True).encode()).hexdigest()[:12]


def load_swingbreak_config(config_dir: str | Path | None = None) -> SwingbreakConfig:
    """Read ``swingbreak.yaml`` (defaults when the file is missing)."""
    root = Path(config_dir or os.getenv("QE_CONFIG_DIR", "config"))
    p = root / "swingbreak.yaml"
    if not p.exists():
        return SwingbreakConfig()
    try:
        return SwingbreakConfig(**(yaml.safe_load(p.read_text(encoding="utf-8")) or {}))
    except Exception as exc:
        raise ConfigError(f"Invalid {p}: {exc}") from exc
