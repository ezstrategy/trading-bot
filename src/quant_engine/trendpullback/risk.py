"""Sizing for trend-pullback signals through the shared account rules (``live/risk.py``).

Owner decisions 2026-11-30 (docs/RISK_RULES.md): $500 at 1:500, 0.5% per trade, combined open risk
across all strategies never above 1%. If the minimum lot would risk more than 0.5% the signal is
UNSIZABLE, a paper signal; the 1.5 x H4 ATR stop is never tightened to fit. If the per-trade risk
fits but the combined limit has no room, the signal is BLOCKED_OPEN_RISK, also a paper signal.

The entry is the ask and the stop is hit on the bid, so the spread is already inside the stop
distance; commission is 0 for the owner's broker. GUESS: no extra slippage allowance here
(``cost_per_unit`` 0); the unified backtest adds slippage.
"""
from __future__ import annotations

from dataclasses import dataclass

from ..live.risk import EXECUTABLE, OpenRiskBook, size_signal as shared_size_signal
from .config import TrendPullbackConfig

STRATEGY_ID = "trend_pullback"


@dataclass(frozen=True)
class SizeDecision:
    """What a signal shows about size, and whether the $500 account could take it."""

    lots: float
    risk_money: float
    risk_pct: float
    min_lot_risk_pct: float
    margin_required: float
    status: str               # EXECUTABLE | UNSIZABLE | BLOCKED_OPEN_RISK (shared names)
    note: str

    @property
    def executable(self) -> bool:
        return self.status == EXECUTABLE


def size_signal(cfg: TrendPullbackConfig, entry: float, stop: float,
                open_risk_money: float = 0.0) -> SizeDecision:
    """Size a BUY at ``entry`` with its own ``stop`` (never adjusted).

    Args:
        cfg: module settings (account and risk ceilings; validated <= 0.5% / 1%).
        entry: ask at entry.
        stop: stop price (bid).
        open_risk_money: risk already open across all strategies, from the shared
            :class:`OpenRiskBook` (live) or the replay's own open trades.
    """
    acc, risk = cfg.account, cfg.risk
    d = shared_size_signal(acc.balance, entry, stop, per_trade_pct=risk.risk_per_trade_pct,
                           max_open_risk_pct=risk.max_combined_open_pct, open_risk_money=open_risk_money,
                           contract_size=acc.contract_size, volume_min=acc.volume_min,
                           volume_step=acc.volume_step, commission_per_lot=cfg.costs.commission_per_lot)
    margin = d.lots * acc.contract_size * entry / acc.leverage
    note = d.note or f"{d.lots:g} lot risks {d.risk_money:.2f} ({d.risk_pct:.2f}%)"
    return SizeDecision(d.lots, round(d.risk_money, 2), round(d.risk_pct, 4), round(d.min_lot_risk_pct, 4),
                        round(margin, 2), d.status, note)


def sync_open_risk(book: OpenRiskBook, signals: list) -> None:
    """Keep the shared ledger in line with this module's executable signals (live use).

    Executable signals whose paper trade is still open are added; closed ones are removed.
    Paper signals (UNSIZABLE / BLOCKED_OPEN_RISK) never use open risk.
    """
    for s in signals:
        if not s.executable:
            continue
        if s.trade is not None and s.trade.status == "closed":
            book.close(STRATEGY_ID, s.key)
        else:
            book.add(STRATEGY_ID, s.key, s.risk_money)
