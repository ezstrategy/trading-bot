"""EXP-026 exit replay: matches the live London code, and the partial close is booked correctly."""
import numpy as np
import pandas as pd
import pytest

from quant_engine.config import load_config
from quant_engine.research import exp026
from quant_engine.strategy import london as lb
from quant_engine.timeframes import Timeframe

from .synthetic import synthetic_bars

SP = 0.08


@pytest.fixture(scope="module")
def strat():
    return load_config("config", load_env_file=False).strategy


@pytest.fixture(scope="module")
def bars():
    return synthetic_bars(days=120, seed=7)


@pytest.fixture(scope="module")
def tr(bars, strat):
    return exp026.trades(bars[Timeframe.M5], bars[Timeframe.H4], strat, SP)


def test_live_exit_reproduced(tr):
    assert len(tr) > 20
    np.testing.assert_allclose(tr[f"{exp026.BASE}|r_gross"], tr["live_r"])


@pytest.mark.parametrize("name", ["B 2R, BE 1R", "C 1.5R, BE 1R", "D 1R, no BE"])
def test_fixed_targets_match_live_code_with_that_setting(bars, strat, tr, name):
    v = exp026.VARIANTS[name]
    s = strat.model_copy(deep=True)
    s.london.target_r, s.london.breakeven_r = v["target_r"], v["be_r"]
    s.london.partial_r = None
    ref = lb.london_trades(bars[Timeframe.M5], bars[Timeframe.H4], s, SP)
    assert (pd.DatetimeIndex(ref["entry_time"]) == pd.DatetimeIndex(tr["entry_time"])).all()
    np.testing.assert_allclose(tr[f"{name}|r_gross"], ref["r"])


def _walk(highs, lows, v, entry=100.0, stop=99.0):
    n = len(highs)
    t = pd.date_range("2026-01-05 07:00", periods=n, freq="5min", tz="UTC")
    o = np.full(n, entry)
    c = (np.array(highs) + np.array(lows)) / 2
    return exp026.walk(1, entry, stop, np.arange(n), t, o, np.array(highs, float), np.array(lows, float), c, 0.0, v)


def test_partial_then_breakeven():
    v = exp026.VARIANTS["E half at 1R + BE, rest 3R"]
    r, hit, why, _ = _walk([100.2, 101.0, 100.5, 100.3], [99.9, 100.4, 100.1, 99.9], v)
    assert hit and why == "breakeven_stop" and r == pytest.approx(0.5)


def test_partial_then_target():
    v = exp026.VARIANTS["F half at 1R + BE, rest 2R"]
    r, hit, why, _ = _walk([100.2, 101.0, 102.1], [99.9, 100.4, 101.0], v)
    assert hit and why == "target" and r == pytest.approx(0.5 + 0.5 * 2.0)


def test_full_stop_before_partial():
    v = exp026.VARIANTS["E half at 1R + BE, rest 3R"]
    r, hit, why, _ = _walk([100.5, 100.2], [99.95, 98.9], v)
    assert not hit and why == "stop" and r == pytest.approx(-1.0)


def test_report_runs(tr):
    rep = exp026.report(tr)
    assert set(rep["verdict"]) == set(exp026.VARIANTS) - {exp026.BASE}
    assert "walk_forward" in rep


def test_live_default_is_variant_e(bars, strat, tr):
    """The live default (owner choice 2026-12-04) books exactly the EXP-026 variant E result."""
    assert strat.london.partial_r == 1.0 and strat.london.partial_frac == 0.5 and strat.london.is_tested_version()
    live = lb.london_trades(bars[Timeframe.M5], bars[Timeframe.H4], strat, SP)
    assert (pd.DatetimeIndex(live["entry_time"]) == pd.DatetimeIndex(tr["entry_time"])).all()
    np.testing.assert_allclose(live["r"], tr["E half at 1R + BE, rest 3R|r_gross"])
    assert live["tp1_hit"].any()


def test_tp1_messages(bars, strat):
    """Setup shows TP1/TP2; a TP1 event reads as a half close with the stop to entry."""
    from quant_engine.notify import messages as msg
    m5 = bars[Timeframe.M5]
    days = lb.days_known_at(m5, bars[Timeframe.H4], strat, SP, m5["time"].iat[-1] + Timeframe.M5.delta)
    d = next(x for x in days if any(e.kind == lb.PARTIAL for e in x.events))
    ev = next(e for e in d.events if e.kind == lb.PARTIAL)
    assert ev.r == pytest.approx(0.5, abs=0.2)
    assert "TP1 hit" in msg.london_event_text(ev, d) and "stop to entry" in msg.london_event_text(ev, d)
    for e in d.events:
        assert isinstance(msg.london_event_text(e, d), str)
    lvl = d.levels[d.side]
    assert lvl.tp1 == pytest.approx(lvl.entry + d.side * lvl.risk)
