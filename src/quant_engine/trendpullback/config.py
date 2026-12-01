"""Typed settings for the trend-pullback module (``config/trendpullback.yaml``).

The validator enforces the owner's hard rules for this module: BUY only, signals only,
manual approval always on, 0.5% / 1% risk ceilings, and an ATR stop that is never
smaller than 1x ATR (the approved default is 1.5x and must not be tightened to fit
the account).
"""
from __future__ import annotations

from pathlib import Path
from typing import Literal

import yaml
from pydantic import BaseModel, Field, model_validator

DEFAULT_PATH = Path(__file__).resolve().parents[3] / "config" / "trendpullback.yaml"


class EmaSettings(BaseModel):
    d1_fast: int = Field(50, gt=1)
    d1_slow: int = Field(200, gt=1)
    h4_fast: int = Field(20, gt=1)
    h4_slow: int = Field(50, gt=1)
    warmup_multiple: float = Field(3.0, ge=1.0)

    @model_validator(mode="after")
    def _fast_below_slow(self) -> "EmaSettings":
        if self.d1_fast >= self.d1_slow or self.h4_fast >= self.h4_slow:
            raise ValueError("fast EMA period must be shorter than slow EMA period")
        return self


class SetupSettings(BaseModel):
    touch_lookback_bars: int = Field(0, ge=0, le=5)
    touch_ema_ref: Literal["current", "previous"] = "current"
    touch_tolerance_atr: float = Field(0.0, ge=0.0)
    ema_order_bars: int = Field(1, ge=1, le=10)
    trend_required_at_touch: bool = False
    h4_min_m5_bars: int = Field(30, ge=1, le=48)
    d1_min_m5_bars: int = Field(100, ge=1, le=288)
    max_d1_age_days: float = Field(4.0, gt=0)
    rearm_bars_away: int = Field(3, ge=1)
    rearm_on_close_below_slow: bool = True
    max_open_signals: int = Field(1, ge=1)


class EntrySettings(BaseModel):
    max_entry_delay_minutes: float = Field(65.0, ge=0)
    skip_weekend_gap: bool = True


class CostSettings(BaseModel):
    point: float = Field(0.01, gt=0)
    min_spread: float = Field(0.08, ge=0)
    commission_per_lot: float = Field(0.0, ge=0)


class AccountSettings(BaseModel):
    balance: float = Field(500.0, gt=0)
    leverage: float = Field(500.0, gt=0)
    contract_size: float = Field(100.0, gt=0)
    volume_min: float = Field(0.01, gt=0)
    volume_step: float = Field(0.01, gt=0)


class BreakevenSettings(BaseModel):
    enabled: bool = True
    trigger_r: float = Field(1.0, gt=0)
    offset: float = Field(0.0, ge=0)


class TrailingSettings(BaseModel):
    enabled: bool = False
    mode: Literal["atr", "ema20"] = "atr"
    start_r: float = Field(1.5, ge=0)
    atr_mult: float = Field(2.0, gt=0)
    ema_buffer_atr: float = Field(0.25, ge=0)


class RiskSettings(BaseModel):
    risk_per_trade_pct: float = Field(0.5, gt=0, le=0.5)
    max_combined_open_pct: float = Field(1.0, gt=0, le=1.0)
    atr_period: int = Field(14, gt=1)
    stop_mode: Literal["atr", "pullback_low"] = "atr"
    stop_atr_mult: float = Field(1.5, ge=1.0)
    pullback_low_buffer_atr: float = Field(0.25, ge=0)
    tp_r: float = Field(2.0, gt=0)
    breakeven: BreakevenSettings = Field(default_factory=BreakevenSettings)
    trailing: TrailingSettings = Field(default_factory=TrailingSettings)
    tp_with_trail: bool = False
    max_hold_h4_bars: int = Field(30, ge=1)
    close_before_weekend: bool = True
    weekend_close_ny: str = Field("16:45", pattern=r"^\d{2}:\d{2}$")
    max_spread: float = Field(0.40, gt=0)
    max_spread_pct_of_stop: float = Field(5.0, gt=0)
    expiry_minutes: float = Field(60.0, gt=0)
    max_chase_r: float = Field(0.25, ge=0)


class SlopeFilter(BaseModel):
    enabled: bool = False
    lookback_days: int = Field(20, ge=1)


class TrendStrengthFilter(BaseModel):
    enabled: bool = False
    min_ema_gap_atr: float = Field(0.5, ge=0)


class AdxFilter(BaseModel):
    enabled: bool = False
    period: int = Field(14, gt=1)
    min: float = Field(20.0, ge=0)


class RsiFilter(BaseModel):
    enabled: bool = False
    period: int = Field(14, gt=1)
    min: float = Field(50.0, ge=0, le=100)
    max: float = Field(75.0, ge=0, le=100)


class AtrVolatilityFilter(BaseModel):
    enabled: bool = False
    lookback_bars: int = Field(120, ge=10)
    min_pct: float = Field(20.0, ge=0, le=100)
    max_pct: float = Field(90.0, ge=0, le=100)


class PullbackDepthFilter(BaseModel):
    enabled: bool = False
    swing_lookback_bars: int = Field(10, ge=1)
    min_atr: float = Field(1.0, ge=0)


class RelativeSpreadFilter(BaseModel):
    enabled: bool = False
    max_vs_median: float = Field(2.0, gt=0)
    lookback_days: int = Field(20, ge=1)


class FilterSettings(BaseModel):
    d1_ema200_slope: SlopeFilter = Field(default_factory=SlopeFilter)
    h4_trend_strength: TrendStrengthFilter = Field(default_factory=TrendStrengthFilter)
    adx: AdxFilter = Field(default_factory=AdxFilter)
    rsi: RsiFilter = Field(default_factory=RsiFilter)
    atr_volatility: AtrVolatilityFilter = Field(default_factory=AtrVolatilityFilter)
    min_pullback_depth: PullbackDepthFilter = Field(default_factory=PullbackDepthFilter)
    relative_spread: RelativeSpreadFilter = Field(default_factory=RelativeSpreadFilter)

    def enabled_names(self) -> list[str]:
        """Names of the filters that are switched on."""
        return [name for name in type(self).model_fields if getattr(self, name).enabled]


class StorageSettings(BaseModel):
    db_path: str = "data/trendpullback/signals.sqlite"


class TrendPullbackConfig(BaseModel):
    """Everything the trend-pullback module needs. Strategy-specific only."""

    strategy: Literal["trend_pullback"] = "trend_pullback"
    version: str = "1.0.0"
    symbol: Literal["XAUUSD"] = "XAUUSD"
    direction: Literal["buy_only"] = "buy_only"
    execution_mode: Literal["signals_only"] = "signals_only"
    manual_approval_required: Literal[True] = True
    day_boundary: Literal["ny_close", "utc_midnight"] = "ny_close"
    ema: EmaSettings = Field(default_factory=EmaSettings)
    setup: SetupSettings = Field(default_factory=SetupSettings)
    entry: EntrySettings = Field(default_factory=EntrySettings)
    costs: CostSettings = Field(default_factory=CostSettings)
    account: AccountSettings = Field(default_factory=AccountSettings)
    risk: RiskSettings = Field(default_factory=RiskSettings)
    filters: FilterSettings = Field(default_factory=FilterSettings)
    storage: StorageSettings = Field(default_factory=StorageSettings)

    model_config = {"extra": "forbid"}

    @model_validator(mode="after")
    def _risk_ceiling(self) -> "TrendPullbackConfig":
        if self.risk.risk_per_trade_pct > self.risk.max_combined_open_pct:
            raise ValueError("risk_per_trade_pct cannot exceed max_combined_open_pct")
        if self.filters.rsi.min >= self.filters.rsi.max:
            raise ValueError("filters.rsi.min must be below filters.rsi.max")
        if self.filters.atr_volatility.min_pct >= self.filters.atr_volatility.max_pct:
            raise ValueError("filters.atr_volatility.min_pct must be below max_pct")
        return self


def load_trendpullback_config(path: str | Path | None = None,
                              overrides: dict | None = None) -> TrendPullbackConfig:
    """Load and validate ``config/trendpullback.yaml`` (or ``path``).

    Args:
        path: YAML file; defaults to the repository's ``config/trendpullback.yaml``.
        overrides: optional nested dict merged on top (tests and research scripts).
    """
    p = Path(path) if path else DEFAULT_PATH
    data = yaml.safe_load(p.read_text(encoding="utf-8")) or {}
    if overrides:
        data = _deep_merge(data, overrides)
    return TrendPullbackConfig.model_validate(data)


def _deep_merge(base: dict, extra: dict) -> dict:
    out = dict(base)
    for k, v in extra.items():
        out[k] = _deep_merge(out[k], v) if isinstance(v, dict) and isinstance(out.get(k), dict) else v
    return out
