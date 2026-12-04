"""Multi-strategy live mode: Strategy 3 and Strategy 4 next to the London breakout (no MT5 needed)."""
from __future__ import annotations

import pandas as pd
import pytest

from quant_engine.breakout.config import BreakoutConfig
from quant_engine.config import load_config
from quant_engine.live.addons import PMH, TP, PMHAddon, TrendPullbackAddon
from quant_engine.live.engine import SignalEngine
from quant_engine.live.risk import OpenRiskBook
from quant_engine.live.state import CLOSED, OPEN, EngineState

from .breakout_helpers import m5_from_daily
from .live_helpers import SYMBOL, Recorder
from .test_breakout import monthly_series, spec
from .test_breakout_service import FakeCollector
from .trendpullback_helpers import Builder, cfg_small

UTC = "UTC"


class Clock:
    def __init__(self, t):
        self.t = pd.Timestamp(t)

    def __call__(self):
        return self.t


def _engine(tmp_path, clock, balance=500.0):
    cfg = load_config("config", load_env_file=False)
    cfg.engine.live.state_dir = str(tmp_path / "signals")
    cfg.engine.live.sizing_balance = None      # these tests feed the balance through MT5
    cfg.engine.risk.open_risk_file = str(tmp_path / "open_risk.json")
    cfg.strategy.news.enabled = False
    rec = Recorder()
    eng = SignalEngine(cfg, None, SYMBOL, rec, now=clock, balance=lambda: balance)
    return eng, rec


# ------------------------------------------------------------------ config
def test_engine_yaml_runs_the_three_owner_strategies():
    cfg = load_config("config", load_env_file=False)
    assert cfg.strategy.mode == "london"
    assert cfg.engine.live.extra_strategies == ["pmh_breakout", "trend_pullback"]
    assert cfg.engine.execution_mode == "signals_only"
    assert cfg.engine.risk.per_trade_pct == 0.5 and cfg.engine.risk.max_open_risk_pct == 1.0


def test_unknown_extra_strategy_is_rejected():
    from pydantic import ValidationError

    from quant_engine.config import LiveConfig
    with pytest.raises(ValidationError):
        LiveConfig(extra_strategies=["swingbreak"])
    with pytest.raises(ValidationError):
        LiveConfig(extra_strategies=["orion"])


# ------------------------------------------------------------------ Strategy 3
@pytest.fixture
def pmh_m5():
    days, ohlc = monthly_series()
    return m5_from_daily(days, ohlc)


def _pmh(tmp_path, m5, clock, equity):
    eng, rec = _engine(tmp_path, clock, balance=equity)
    bcfg = BreakoutConfig(store={"path": str(tmp_path / "b" / "signals.sqlite")})
    add = PMHAddon.build(bcfg, FakeCollector(m5, clock), spec(), eng, equity=lambda: equity,
                         spread_now=lambda: 0.12)
    eng.addons = [add]
    return eng, rec, add


def test_pmh_paper_signal_is_sent_tagged_and_followed(tmp_path, pmh_m5):
    clock = Clock("2024-02-06 22:30+00:00")                 # breakout D1 closed 22:00 UTC
    eng, rec, add = _pmh(tmp_path, pmh_m5, clock, 500.0)
    assert eng._run_addons(clock()) == {PMH: 1}
    text = rec.sent[0][0]
    assert text.startswith("🏷 <b>Previous-month high breakout</b>")
    assert "PAPER ONLY" in text and "not tradable" in text
    assert "20-Day" not in text
    s = eng.state.signals[f"{PMH}|pmh_breakout:1.0.0:2024-02:initial"]
    assert s.sizing == "UNSIZABLE" and s.lots == 0.0
    assert eng.book.total() == 0.0                          # paper: no account risk
    # the 20-day channel is not part of live mode
    assert all(r["strategy_id"] == PMH for r in add.svc.store.all())
    # no duplicate on the next candle
    assert eng._run_addons(clock()) == {PMH: 0}
    clock.t = pd.Timestamp("2024-02-07 10:00+00:00")
    eng._run_addons(clock())
    assert "Entry at" in rec.sent[-1][0] and rec.sent[-1][1] == 1 and s.status == OPEN
    clock.t = pd.Timestamp("2024-02-20 10:00+00:00")
    eng._run_addons(clock())
    assert s.status == CLOSED and s.r is not None
    assert rec.sent[-1][1] == 1 and rec.sent[-1][0].startswith("🏷")
    eng.state.save()
    again = EngineState(eng.live.state_dir)                 # survives a restart
    assert again.signals[s.key].status == CLOSED and again.signals[s.key].key == s.key


def test_pmh_executable_signal_uses_the_shared_ledger(tmp_path, pmh_m5):
    clock = Clock("2024-02-06 22:30+00:00")
    eng, rec, add = _pmh(tmp_path, pmh_m5, clock, 100_000.0)
    eng._run_addons(clock())
    assert "PAPER ONLY" not in rec.sent[0][0] and "lot" in rec.sent[0][0]
    assert 0 < eng.book.total() <= 0.005 * 100_000 + 1e-6
    clock.t = pd.Timestamp("2024-02-20 10:00+00:00")
    eng._run_addons(clock())
    assert eng.book.total() == 0.0                          # freed when the paper trade ended


def test_pmh_never_sends_late(tmp_path, pmh_m5):
    clock = Clock("2024-02-09 12:00+00:00")                 # 3 days after the breakout
    eng, rec, _ = _pmh(tmp_path, pmh_m5, clock, 500.0)
    eng._run_addons(clock())
    assert rec.sent == []


# ------------------------------------------------------------------ Strategy 4
def _tp_data():
    b = Builder()
    b.trend(61)
    b.dip(2)
    i = b.signal_candle()
    b.trend(12)                                             # rally afterwards: target or breakeven
    return b, i


def _tp(tmp_path, b, clock, balance=500.0, max_age=30.0):
    eng, rec = _engine(tmp_path, clock, balance=balance)
    coll = FakeCollector(b.m5(), clock)
    add = TrendPullbackAddon(cfg_small(), coll, history_days=400, max_signal_age_minutes=max_age)
    eng.addons = [add]
    return eng, rec, add, coll


def test_trend_pullback_signal_sent_tagged_then_closed(tmp_path):
    b, i = _tp_data()
    t = b.close_time_of(i)
    clock = Clock(t + pd.Timedelta(minutes=10))
    eng, rec, add, coll = _tp(tmp_path, b, clock)
    assert eng._run_addons(clock()) == {TP: 1}
    text = rec.sent[0][0]
    assert text.startswith("🏷 <b>D1/H4 trend pullback</b>") and "BUY" in text
    assert "PAPER ONLY" in text                             # 1.5 x ATR stop is far too wide for $500 at 0.5%
    s = next(iter(eng.state.signals.values()))
    assert s.signal.strategy == TP and s.sizing == "UNSIZABLE" and eng.book.total() == 0.0
    calls = coll.calls
    clock.t = pd.Timestamp(b.m5()["time"].iat[-1]) + pd.Timedelta(minutes=5)
    eng._run_addons(clock())
    assert coll.calls == calls + 1                          # incremental top-up, not a full reload
    assert s.status == CLOSED and s.r is not None
    assert all(m[1] == 1 for m in rec.sent[1:])             # follow-ups are replies to the signal
    assert sum("Target hit" in m[0] or "breakeven" in m[0] or "Stopped" in m[0] or "close" in m[0]
               for m in rec.sent[1:]) >= 1


def test_trend_pullback_never_sends_late(tmp_path):
    b, i = _tp_data()
    clock = Clock(b.close_time_of(i) + pd.Timedelta(hours=3))
    eng, rec, _, _ = _tp(tmp_path, b, clock)
    eng._run_addons(clock())
    assert rec.sent == []


def test_trend_pullback_respects_combined_open_risk(tmp_path):
    b, i = _tp_data()
    clock = Clock(b.close_time_of(i) + pd.Timedelta(minutes=10))
    eng, rec, _, _ = _tp(tmp_path, b, clock, balance=100_000.0)
    eng.book.add("london", "x", 1000.0)                     # the whole 1% already open elsewhere
    eng._run_addons(clock())
    s = next(iter(eng.state.signals.values()))
    assert s.sizing == "BLOCKED_OPEN_RISK" and "PAPER ONLY" in rec.sent[0][0]
    assert eng.book.total() == pytest.approx(1000.0)


def test_trend_pullback_executable_adds_and_frees_risk(tmp_path):
    b, i = _tp_data()
    clock = Clock(b.close_time_of(i) + pd.Timedelta(minutes=10))
    eng, rec, _, _ = _tp(tmp_path, b, clock, balance=100_000.0)
    eng._run_addons(clock())
    s = next(iter(eng.state.signals.values()))
    assert s.sizing == "EXECUTABLE" and 0 < eng.book.total() <= 500.0 + 1e-6
    clock.t = pd.Timestamp(b.m5()["time"].iat[-1]) + pd.Timedelta(minutes=5)
    eng._run_addons(clock())
    assert s.status == CLOSED and eng.book.total() == 0.0


def test_trend_pullback_seed_history_is_merged(tmp_path):
    b, i = _tp_data()
    m5 = b.m5()
    t = b.close_time_of(i)
    clock = Clock(t + pd.Timedelta(minutes=10))
    eng, rec = _engine(tmp_path, clock)
    seed = m5[m5["time"] < t - pd.Timedelta(days=5)]
    coll = FakeCollector(m5[m5["time"] >= t - pd.Timedelta(days=6)].reset_index(drop=True), clock)
    eng.addons = [TrendPullbackAddon(cfg_small(), coll, history_days=400, seed=seed)]
    eng._run_addons(clock())
    assert len(rec.sent) == 1                                # needs the seeded history for the EMAs


# ------------------------------------------------------------------ engine
def test_failing_strategy_never_stops_the_others(tmp_path):
    clock = Clock("2024-02-06 22:30+00:00")
    eng, rec = _engine(tmp_path, clock)

    class Boom:
        name = "boom"

        def on_candle(self, eng, now):
            raise RuntimeError("x")

    class Ok:
        name = "ok"

        def on_candle(self, eng, now):
            return 2

    eng.addons = [Boom(), Ok()]
    assert eng._run_addons(clock()) == {"ok": 2}


def test_london_messages_carry_the_strategy_name(tmp_path):
    clock = Clock("2024-02-06 22:30+00:00")
    eng, rec = _engine(tmp_path, clock)
    eng._send("signal", "hello", "k", strategy="london")
    assert rec.sent[0][0] == "🏷 <b>London breakout</b>\nhello"


def test_open_risk_book_is_one_file_for_all(tmp_path):
    clock = Clock("2024-02-06 22:30+00:00")
    eng, _ = _engine(tmp_path, clock)
    eng.book.add(TP, "a", 2.0)
    assert OpenRiskBook(eng.cfg.engine.risk.open_risk_file).total() == pytest.approx(2.0)
