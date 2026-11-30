"""Strategy 3 (previous-month high breakout): one test (or more) per decision the owner approved on
2026-11-30. Synthetic data only, to check rule mechanics; never used for reported results."""
from __future__ import annotations

import sqlite3

import numpy as np
import pandas as pd
import pytest

from quant_engine.breakout.backtest import run_backtest, write_report
from quant_engine.breakout.config import BreakoutConfig, PMHConfig, StrategyParams, load_breakout_config
from quant_engine.breakout.pmh import SIGNAL_EXPIRED, PMHStrategy, pmh_levels
from quant_engine.breakout.risk import Exposure, RiskCandidate, RiskEngine
from quant_engine.breakout.rules import strategies
from quant_engine.breakout.scan import GENERATED, IGNORED, prepare, scan
from quant_engine.breakout.service import BreakoutService
from quant_engine.breakout.store import SIGNAL_EXPIRED as ST_EXPIRED
from quant_engine.breakout.store import UNSIZABLE, SignalStore, StoreError
from quant_engine.breakout.trade import SL, StopManagement, TradeCosts, simulate_long
from quant_engine.config import ConfigError

from .breakout_helpers import flat_days, m5_from_daily
from .test_breakout import monthly_series, spec
from .test_breakout_service import FakeCollector

UTC = "UTC"
COSTS = TradeCosts(spread_floor=0.08, slippage=0.02)
QUIET = (2004.0, 2008.0, 1996.0, 2005.0)


def _series(feb: dict[str, tuple]) -> tuple[list, list]:
    """Dec 2023 + Jan 2024 quiet (Jan high 2010 on 17 Jan); February days from ``feb`` (others quiet
    below the level); March quiet."""
    days = list(pd.bdate_range("2023-12-01", "2024-03-29"))
    ohlc = []
    for d in days:
        k = d.strftime("%m-%d")
        if d == pd.Timestamp("2024-01-17"):
            ohlc.append((2004.0, 2010.0, 1996.0, 2005.0))
        elif d.month == 2 and k in feb:
            ohlc.append(feb[k])
        elif d.month == 2:
            ohlc.append((2004.0, 2007.0, 1999.0, 2003.0))
        else:
            ohlc.append(QUIET)
    return days, ohlc


# Feb: breakout 6th, stopped out 7th (close back below the level), back above on the 9th, quiet,
# dip on the 20th, back above on the 21st.
FAIL_RECLAIM = {"02-06": (2005.0, 2022.0, 2003.0, 2020.0), "02-07": (2020.0, 2021.0, 1985.0, 1990.0),
                "02-08": (1990.0, 2001.0, 1988.0, 2000.0), "02-09": (2000.0, 2016.0, 1999.0, 2015.0),
                **{f"02-{d:02d}": (2015.0, 2019.0, 2012.0, 2017.0) for d in (12, 13, 14, 15, 16, 19)},
                "02-20": (2017.0, 2018.0, 1990.0, 1992.0), "02-21": (1992.0, 2020.0, 1991.0, 2019.0)}


def _run(pmh: dict | None = None, feb: dict | None = None, m5: pd.DataFrame | None = None, **cfg_kw):
    cfg = BreakoutConfig(pmh=pmh or {}, **cfg_kw)
    if m5 is None:
        m5 = m5_from_daily(*_series(feb or FAIL_RECLAIM))
    d1, m = prepare(m5, cfg)
    s = strategies(cfg)[0]
    return scan(s, d1, m, cfg, COSTS), cfg


def _keys(res) -> list[str]:
    return [e.key for e in res.events]


# ------------------------------------------------- replacement of Strategy A
def test_strategy3_replaces_prev_month_high_and_channel_stays_separate(tmp_path):
    cfg = load_breakout_config("config")
    assert [s.id for s in strategies(cfg)] == ["pmh_breakout", "channel_20d"]
    assert isinstance(strategies(cfg)[0], PMHStrategy)
    assert cfg.risk.primary_order == ["pmh_breakout", "channel_20d"]
    ch = cfg.strategies.channel_20d                     # 20-day channel unchanged (spec 2026-11-27)
    assert ch == StrategyParams(reset_mode="close_below_level")
    assert ch.rule_hash() == StrategyParams(reset_mode="close_below_level").rule_hash()
    (tmp_path / "breakout.yaml").write_text("strategies:\n  prev_month_high:\n    enabled: true\n")
    with pytest.raises(ConfigError, match="prev_month_high"):
        load_breakout_config(tmp_path)
    (tmp_path / "breakout.yaml").write_text("pmh:\n  version: '9'\n")
    (tmp_path / "pmh_breakout.yaml").write_text("version: '1.0.0'\n")
    with pytest.raises(ConfigError, match="pmh_breakout.yaml only"):
        load_breakout_config(tmp_path)


def test_config_files_hold_every_approved_default():
    p = load_breakout_config("config").pmh
    assert p == PMHConfig()                                   # yaml documents exactly the approved defaults
    assert (p.reclaim_mode, p.be_enabled, p.trail_enabled) == ("none", False, False)
    assert (p.max_spread, p.entry_wait_minutes, p.stop_atr_mult, p.target_r, p.max_sessions) == (0.5, 15, 1.5, 2.0, 5)
    f = p.filters
    assert not any([f.sma200_enabled, f.break_distance_enabled, f.atr_regime_enabled, f.tick_volume_enabled,
                    f.spread_regime_enabled]) and f.false_breakout_mode == "off"
    r = load_breakout_config("config").risk
    assert (r.account_equity_fallback, r.leverage, r.per_trade_pct, r.max_combined_open_pct) == (500, 500, 0.5, 1.0)
    with pytest.raises(Exception):
        PMHConfig(reclaim_mode="always")


# ------------------------------------------------- one signal per monthly level
def test_one_signal_per_monthly_level_baseline_no_reentry():
    res, _ = _run()
    assert _keys(res) == ["pmh_breakout:1.0.0:2024-02:initial"]
    e = res.signals[0]
    assert e.label == "initial" and e.level == 2010.0 and e.trade.status == SL
    dec = {d["day"]: d for d in res.decisions}
    assert dec["2024-02-06"]["action"] == "signal"
    assert dec["2024-02-09"]["action"] == "above_level_used"          # back above: level already used
    assert dec["2024-02-21"]["action"] == "above_level_used"
    assert dec["2024-01-17"]["action"] == "below_level" or dec["2024-01-17"]["action"] == "no_level"


def test_price_staying_above_the_level_never_repeats():
    days, ohlc = monthly_series()                                     # above the level all February
    res, _ = _run(m5=m5_from_daily(days, ohlc))
    assert _keys(res) == ["pmh_breakout:1.0.0:2024-02:initial"]
    assert sum(d["action"] == "above_level_used" for d in res.decisions) >= 10


def test_reclaim_after_failure_option_reenters_once():
    res, _ = _run({"reclaim_mode": "after_failure"})
    assert _keys(res) == ["pmh_breakout:1.0.0:2024-02:initial", "pmh_breakout:1.0.0:2024-02:reentry1"]
    re = res.signals[1]
    assert re.label == "reentry1" and re.day == pd.Timestamp("2024-02-09")
    assert any(d["action"] == "reclaim_armed" for d in res.decisions)
    # the re-entry expired (no stop-loss), so after_failure does not re-arm again on the 20th/21st
    assert {d["day"]: d["action"] for d in res.decisions}["2024-02-21"] == "above_level_used"


def test_reclaim_after_close_below_respects_max_reentries():
    one, _ = _run({"reclaim_mode": "after_close_below", "max_reentries": 1})
    assert [e.label for e in one.events] == ["initial", "reentry1"]
    two, _ = _run({"reclaim_mode": "after_close_below", "max_reentries": 2})
    assert [e.label for e in two.events] == ["initial", "reentry1", "reentry2"]
    assert two.events[2].day == pd.Timestamp("2024-02-21")


def test_level_resets_each_month_and_across_the_year_change():
    days = list(pd.bdate_range("2023-11-01", "2024-02-29"))
    ohlc = []
    for d in days:
        if d == pd.Timestamp("2023-12-12"):
            ohlc.append((2004.0, 2011.0, 1996.0, 2005.0))
        elif d == pd.Timestamp("2024-01-03"):
            ohlc.append((2005.0, 2016.0, 2003.0, 2014.0))            # first close above December's high
        elif d.year == 2024 and d.month == 1 and d.day > 3:
            ohlc.append((2014.0, 2015.0, 2009.0, 2012.0))
        else:
            ohlc.append(QUIET)
    res, cfg = _run(m5=m5_from_daily(days, ohlc))
    e = res.signals[0]
    assert e.key == "pmh_breakout:1.0.0:2024-01:initial" and e.level == 2011.0
    assert "December 2023" in e.explanation
    lv = {r["month"]: r for r in res.level_records}
    assert lv["2024-01"]["source_month"] == "2023-12" and lv["2024-01"]["value"] == 2011.0
    assert lv["2024-01"]["high_day"] == "2023-12-12"
    assert lv["2023-11"]["valid"] is False                            # no previous month in the data
    assert lv["2024-02"]["value"] == 2016.0                           # January's high, new level
    # levels never use the current month: the same records from data cut at 31 Jan
    d1, _ = prepare(m5_from_daily(days, ohlc), cfg)
    cut = d1[d1["day"] <= "2024-01-31"]
    assert pmh_levels(cut)[:3] == pmh_levels(d1)[:3]


# ------------------------------------------------- spread $0.50, 15 min wait, expiry
def _wide_spread(m5: pd.DataFrame, start: str, n: int, points: int = 80) -> pd.DataFrame:
    m5 = m5.copy()
    t0 = pd.Timestamp(start, tz=UTC)
    idx = m5.index[pd.DatetimeIndex(m5["time"]) >= t0][:n]
    m5.loc[idx, "spread"] = points
    return m5


def test_spread_wait_up_to_15_minutes_then_enter():
    days, ohlc = monthly_series()
    m5 = _wide_spread(m5_from_daily(days, ohlc), "2024-02-06 23:00", 2)      # 0.80 for 10 minutes
    res, _ = _run(m5=m5)
    t = res.signals[0].trade
    assert t.entry_time == pd.Timestamp("2024-02-06 23:10", tz=UTC) and t.spread == pytest.approx(0.10)


def test_spread_above_050_for_15_minutes_expires_the_signal_and_uses_the_level():
    days, ohlc = monthly_series()
    m5 = _wide_spread(m5_from_daily(days, ohlc), "2024-02-06 23:00", 3)      # 23:00, 23:05, 23:10 wide
    res, cfg = _run(m5=m5)
    assert len(res.events) == 1
    e = res.events[0]
    assert e.kind == GENERATED and e.trade.status == SIGNAL_EXPIRED and "15 minutes" in e.trade.note
    assert "expired" in e.explanation
    assert any(c["ok"] is False and "0.50" in c["check"] for c in e.checks)
    assert {d["day"]: d["action"] for d in res.decisions}["2024-02-07"] == "above_level_used"
    # the 20-day channel keeps its own 1.00 limit and still enters at 23:00
    d1, m = prepare(m5, cfg)
    ch = scan(strategies(cfg)[1], d1, m, cfg, COSTS)
    assert ch.signals and ch.signals[0].trade.entry_time == pd.Timestamp("2024-02-06 23:00", tz=UTC)


def test_spread_wait_window_still_open_at_data_end_is_pending():
    days, ohlc = monthly_series()
    m5 = _wide_spread(m5_from_daily(days, ohlc), "2024-02-06 23:00", 1)
    m5 = m5[pd.DatetimeIndex(m5["time"]) < pd.Timestamp("2024-02-06 23:05", tz=UTC)]
    res, _ = _run(m5=m5)
    t = res.signals[0].trade
    assert t.status == "no_fill" and "window still open" in t.note


# ------------------------------------------------- break-even and trailing: built, off
def test_break_even_and_trailing_disabled_by_default():
    res, _ = _run(m5=m5_from_daily(*monthly_series()))
    assert res.signals[0].trade.stop_moves == []
    d = strategies(BreakoutConfig())[0].describe()
    assert "break-even and trailing disabled" in d["exit"]


def _m(days, ohlc, path=None):
    m5 = m5_from_daily(days, ohlc, path=path)
    cfg = BreakoutConfig()
    d1, m = prepare(m5, cfg)
    return d1, m


def test_break_even_when_enabled_moves_stop_up_only():
    days = list(pd.bdate_range("2024-03-04", periods=4))
    # day 2: up to +1.3R, then back down through entry
    ohlc = [(2000, 2001, 1999, 2000), (2000, 2014, 1999, 2000), (2000, 2001, 1980, 1985), (1985, 1986, 1984, 1985)]
    path = [None, [2000, 2014, 1999, 2000], [2000, 2001, 1980, 1985], None]
    d1, m = _m(days, ohlc, path)
    after = d1["close_time"].iat[0]
    base = simulate_long(m, after, 6.0, 1.5, 2.0, 5, COSTS)                   # risk 9
    be = simulate_long(m, after, 6.0, 1.5, 2.0, 5, COSTS, manage=StopManagement(be_trigger_r=1.0, be_offset_r=0.1))
    assert base.status == SL and base.r < -0.9
    assert be.status == SL and be.r == pytest.approx(0.1 - 0.02 / 9, abs=1e-6)
    stops = [x["stop"] for x in be.stop_moves]
    assert stops == sorted(stops) and stops[0] > be.stop


def test_trailing_stop_follows_d1_closes_upwards_only():
    days = list(pd.bdate_range("2024-03-04", periods=5))
    ohlc = [(2000, 2001, 1999, 2000), (2000, 2012, 1999, 2011), (2011, 2025, 2010, 2024),
            (2024, 2025, 2015, 2018), (2018, 2019, 1990, 1995)]
    d1, m = _m(days, ohlc)
    atr = np.full(len(d1), 4.0)
    tr = simulate_long(m, d1["close_time"].iat[0], 8.0, 1.5, None, 5, COSTS,
                       manage=StopManagement(trail_start_r=1.0, trail_atr_mult=2.0), session_atr=atr)
    stops = [x["stop"] for x in tr.stop_moves]
    assert stops and stops == sorted(stops)
    assert tr.status == SL and tr.exit > tr.entry                          # trailed stop locked in profit


# ------------------------------------------------- risk: $500, 1:500, 0.5%, 1%, UNSIZABLE
def test_500_account_risk_is_250_and_unsizable_when_min_lot_too_big():
    eng = RiskEngine(BreakoutConfig().risk, spec())
    ok = eng.assess(RiskCandidate("pmh_breakout", 1, 2000.0, 1999.0), [], 500)    # $1 stop: $1/0.01 lot
    assert ok.approved and ok.lots == 0.02 and ok.risk_money == pytest.approx(2.0) and ok.risk_pct <= 0.5
    d = eng.assess(RiskCandidate("pmh_breakout", 1, 2000.0, 1982.0), [], 500)     # $18 stop = 1.5 x ATR 12
    assert not d.approved and d.unsizable and d.reason.startswith("UNSIZABLE") and "3.60%" in d.reason


def test_combined_open_risk_never_above_one_percent():
    eng = RiskEngine(BreakoutConfig().risk, spec())
    open_exp = [Exposure("channel_20d", 10, 0.6)]
    d = eng.assess(RiskCandidate("pmh_breakout", 50, 2000.0, 1990.0), open_exp, 1e5)
    assert d.approved and d.risk_pct <= 0.4 + 1e-9                          # only 0.4% left of the 1% cap
    full = [Exposure("channel_20d", 10, 0.5), Exposure("x", 30, 0.5)]
    assert "combined" in eng.assess(RiskCandidate("pmh_breakout", 50, 2000.0, 1990.0), full, 1e5).reason


def test_margin_at_leverage_reduces_lots_or_makes_signal_unsizable():
    s = BreakoutConfig().risk
    assert RiskEngine(s, spec()).margin_per_lot(2000.0) == pytest.approx(400.0)     # 100 oz x 2000 / 500
    low = RiskEngine(s.model_copy(update={"leverage": 10}), spec())
    d = low.assess(RiskCandidate("pmh_breakout", 1, 2000.0, 1999.5), [], 1e5)    # risk wants 10 lots
    assert d.approved and d.lots == 5.0 and d.margin == pytest.approx(1e5)
    taken = low.assess(RiskCandidate("pmh_breakout", 1, 2000.0, 1999.5), [Exposure("channel_20d", 90, 0.1, "", 99_990)], 1e5)
    assert not taken.approved and taken.unsizable and "margin" in taken.reason


# ------------------------------------------------- store: UNSIZABLE paper, separate performance
def _row(key, **kw):
    base = {"key": key, "source": "paper", "strategy_id": "pmh_breakout", "strategy_name": "S3", "version": "1.0.0",
            "side": "BUY", "day": "2024-02-06", "signal_time": "2024-02-06T22:00:00+00:00", "breakout_level": 2010.0,
            "d1_close": 2020.0, "atr": 12.0, "entry_est": 2020.1, "stop_est": 2002.1, "target_est": 2056.1,
            "generated": 1, "risk_reason": "ok", "suggested_lots": 0.01, "risk_pct": 0.36}
    return {**base, **kw}


def test_unsizable_is_kept_as_paper_signal_and_cannot_be_approved(tmp_path):
    st = SignalStore(tmp_path / "s.sqlite")
    k = "pmh_breakout:1.0.0:2024-02:initial"
    st.insert(_row(k, risk_reason="UNSIZABLE: minimum lot 0.01 would risk 3.60%", unsizable=1, suggested_lots=0))
    assert st.get(k)["status"] == UNSIZABLE
    with pytest.raises(StoreError, match="UNSIZABLE"):
        st.approve(k)
    assert [r["key"] for r in st.open_signals()] == [k] and st.open_exposure_rows() == []
    st.update_paper(k, {"entry_time": "2024-02-06T23:00:00+00:00", "entry": 2020.2, "stop": 2002.2,
                        "target": 2056.2, "spread": 0.1, "status": "tp_hit", "exit_time": "2024-02-08T10:00:00+00:00",
                        "exit": 2056.18, "r": 1.99})
    r = st.get(k)
    assert r["paper_status"] == "tp_hit" and r["status"] == UNSIZABLE and st.open_signals() == []


def test_performance_reports_paper_executable_and_manual_separately(tmp_path):
    st = SignalStore(tmp_path / "s.sqlite")
    st.insert(_row("a", paper_status="tp_hit", paper_r=2.0))
    st.insert(_row("b", unsizable=1, risk_reason="UNSIZABLE: x", paper_status="sl_hit", paper_r=-1.0))
    st.insert(_row("c", strategy_id="channel_20d", risk_reason="correlated with pmh_breakout", paper_status="tp_hit",
                   paper_r=2.0))
    p = st.performance()
    assert p["paper"]["trades"] == 3 and p["paper"]["net_r"] == 3.0
    assert p["executable"]["trades"] == 1 and p["executable"]["net_r"] == 2.0
    assert p["manual"] == {"trades": 0} and p["unsizable"] == 1
    assert p["by_strategy"]["pmh_breakout"]["paper"]["trades"] == 2
    assert p["by_strategy"]["pmh_breakout"]["executable"]["trades"] == 1


def test_expired_signal_status_and_not_approvable(tmp_path):
    st = SignalStore(tmp_path / "s.sqlite")
    st.insert(_row("e", paper_status="signal_expired", risk_reason="signal expired before entry (spread)"))
    assert st.get("e")["status"] == ST_EXPIRED and st.open_signals() == []
    with pytest.raises(StoreError):
        st.approve("e")
    assert st.performance()["signal_expired"] == 1


def test_monthly_levels_are_frozen_and_decisions_logged_once(tmp_path):
    st = SignalStore(tmp_path / "s.sqlite")
    rec = {"strategy_id": "pmh_breakout", "month": "2024-02", "source_month": "2024-01", "value": 2010.0,
           "high_day": "2024-01-17", "n_days": 22, "complete_days": 22, "valid": True, "reason": ""}
    assert st.record_levels([rec]) == []
    mism = st.record_levels([{**rec, "value": 2011.0}])
    assert mism and mism[0]["stored_value"] == 2010.0 and st.levels()[0]["value"] == 2010.0
    with sqlite3.connect(tmp_path / "s.sqlite") as c, pytest.raises(sqlite3.DatabaseError):
        c.execute("UPDATE levels SET value = 1 WHERE month = '2024-02'")
    d = {"strategy_id": "pmh_breakout", "day": "2024-02-06", "action": "signal", "label": "initial", "reason": "x"}
    assert st.record_decisions([d, d]) == 1 and st.decisions()[0]["action"] == "signal"


# ------------------------------------------------- service: $500 account, 2 h signal age
def _svc(tmp_path, m5, clock, equity=None):
    cfg = BreakoutConfig(store={"path": str(tmp_path / "b" / "signals.sqlite")})
    st = SignalStore(cfg.store.path)
    return BreakoutService(cfg, FakeCollector(m5, lambda: clock[0]), spec(), st, now=lambda: clock[0],
                           equity=lambda: equity, spread_now=lambda: 0.12), st


def test_service_on_500_account_stores_unsizable_paper_signal_and_levels(tmp_path):
    m5 = m5_from_daily(*monthly_series())
    clock = [pd.Timestamp("2024-02-06 22:30", tz=UTC)]
    svc, st = _svc(tmp_path, m5, clock)                      # no MT5 equity: $500 fallback
    out = svc.cycle()
    k = "pmh_breakout:1.0.0:2024-02:initial"
    assert k in out["new"]
    r = st.get(k)
    assert r["status"] == UNSIZABLE and r["unsizable"] == 1 and r["equity"] == 500 and r["label"] == "initial"
    assert r["suggested_lots"] == 0 and "UNSIZABLE" in r["risk_reason"]
    assert st.levels()[0]["month"] == "2024-02" and st.levels()[0]["value"] == 2010.0
    assert any(d["action"] == "signal" for d in st.decisions())
    clock[0] = pd.Timestamp("2024-02-20 10:00", tz=UTC)       # paper outcome still tracked
    svc.cycle()
    r = st.get(k)
    assert r["paper_status"] in ("tp_hit", "sl_hit", "expired") and r["status"] == UNSIZABLE
    assert st.performance()["executable"]["trades"] == 0


def test_service_issues_strategy3_signal_only_within_two_hours(tmp_path):
    m5 = m5_from_daily(*monthly_series())
    clock = [pd.Timestamp("2024-02-07 01:00", tz=UTC)]        # 3 h after the D1 close
    svc, st = _svc(tmp_path, m5, clock, equity=100_000.0)
    out = svc.cycle()
    assert not any(k.startswith("pmh_breakout") for k in out["new"])
    assert st.get("channel_20d:1.0.0:2024-02-06") is not None    # channel keeps its 20 h limit


# ------------------------------------------------- filters (off by default) and backtest outputs
def test_filters_reject_a_candle_without_using_the_level():
    feb = {"02-06": (2005.0, 2030.0, 2003.0, 2011.0),           # close 2011 in the low part of the range
           "02-07": (2011.0, 2016.0, 2010.0, 2015.0)}            # second close above, near the high
    base, _ = _run(feb=feb)
    assert [e.day for e in base.events] == [pd.Timestamp("2024-02-06")]
    loc, _ = _run({"filters": {"false_breakout_mode": "close_location"}}, feb=feb)
    assert [e.day for e in loc.events] == [pd.Timestamp("2024-02-07")]
    assert {d["day"]: d["action"] for d in loc.decisions}["2024-02-06"] == "filtered"
    two, _ = _run({"filters": {"false_breakout_mode": "two_closes"}}, feb=feb)
    assert [e.day for e in two.events] == [pd.Timestamp("2024-02-07")]
    assert {d["day"]: d["action"] for d in two.decisions}["2024-02-06"] == "awaiting_confirmation"
    dist, _ = _run({"min_break_distance": 3.0}, feb=feb)
    assert [e.day for e in dist.events] == [pd.Timestamp("2024-02-07")]


def test_ignored_while_position_open_still_uses_the_level():
    days = list(pd.bdate_range("2023-12-01", "2024-04-30"))
    ohlc = []
    for d in days:
        if d < pd.Timestamp("2024-02-06"):
            ohlc.append((2004.0, 2010.0 if d == pd.Timestamp("2024-01-17") else 2008.0, 1996.0, 2005.0))
        elif d == pd.Timestamp("2024-02-06"):
            ohlc.append((2005.0, 2022.0, 2003.0, 2020.0))
        elif d.month == 2:
            ohlc.append((2020.0, 2024.0, 2016.0, 2022.0))
        elif d == pd.Timestamp("2024-03-01"):
            ohlc.append((2022.0, 2030.0, 2021.0, 2029.0))              # above February's high 2024
        else:
            ohlc.append((2029.0, 2030.0, 2025.0, 2027.0))
    res, _ = _run({"max_sessions": 60, "target_r": None}, m5=m5_from_daily(days, ohlc))
    kinds = [(e.key, e.kind) for e in res.events]
    assert kinds == [("pmh_breakout:1.0.0:2024-02:initial", GENERATED), ("pmh_breakout:1.0.0:2024-03:initial", IGNORED)]
    assert {d["day"]: d["action"] for d in res.decisions}["2024-03-04"] == "above_level_used"


def test_backtest_writes_decision_log_levels_and_unsizable_counts(tmp_path):
    days, ohlc = flat_days("2021-01-04", 520, drift=0.8, rng=18, seed=4)
    run = run_backtest(m5_from_daily(days, ohlc), BreakoutConfig(), spec(), extras=False)
    s500 = run.results["sized"]["full_history_500"]["summary"]
    assert s500["signals"] == s500["executable_signals"] + s500["skipped"]
    assert s500["unsizable_paper_signals"] >= 1
    assert any(k.startswith("UNSIZABLE") for k in s500["skipped_reasons"])
    out = write_report(run, tmp_path / "rep")
    assert (out / "decisions_pmh_breakout.csv").exists() and (out / "levels_pmh_breakout.csv").exists()
    dec = pd.read_csv(out / "decisions_pmh_breakout.csv")
    assert len(dec) == len(run.scans["pmh_breakout"].d1)
    keys = [e.key for e in run.scans["pmh_breakout"].events]
    months = [k.split(":")[2] for k in keys]
    assert len(months) == len(set(months))                    # never more than one per month (baseline)
    assert "executable" in (out / "report.md").read_text()


# ------------------------------------------------- shared account-wide sizing (live/risk.py, PR #8)
def _svc_book(tmp_path, m5, clock, other_risk_money):
    from quant_engine.live.risk import OpenRiskBook
    book = OpenRiskBook(tmp_path / "open_risk.json")
    if other_risk_money:
        book.add("london", "lb:2024-02-06", other_risk_money)
    cfg = BreakoutConfig(store={"path": str(tmp_path / "b" / "signals.sqlite")})
    st = SignalStore(cfg.store.path)
    svc = BreakoutService(cfg, FakeCollector(m5, lambda: clock[0]), spec(), st, now=lambda: clock[0],
                          equity=lambda: 100_000.0, spread_now=lambda: 0.12, risk_book=book, max_open_risk_pct=1.0)
    return svc, st, book


def test_shared_ledger_limits_combined_risk_across_strategies(tmp_path):
    m5 = m5_from_daily(*monthly_series())
    clock = [pd.Timestamp("2024-02-06 22:30", tz=UTC)]
    svc, st, book = _svc_book(tmp_path, m5, clock, 700.0)          # another strategy holds 0.7%
    svc.cycle()
    k = "pmh_breakout:1.0.0:2024-02:initial"
    r = st.get(k)
    assert r["sizing"] == "EXECUTABLE" and r["risk_pct"] <= 0.3 + 1e-9       # only 0.3% room left
    assert book.positions[f"breakout:{k}"].risk_money == pytest.approx(r["risk_money"], abs=0.01)
    assert book.total() <= 1000.0 + 1e-6
    clock[0] = pd.Timestamp("2024-02-20 10:00", tz=UTC)             # paper trade finished: released
    svc.cycle()
    assert f"breakout:{k}" not in book.positions and book.total() == pytest.approx(700.0)


def test_shared_ledger_full_marks_signal_blocked_open_risk_paper(tmp_path):
    from quant_engine.breakout.store import BLOCKED_PAPER
    m5 = m5_from_daily(*monthly_series())
    clock = [pd.Timestamp("2024-02-06 22:30", tz=UTC)]
    svc, st, book = _svc_book(tmp_path, m5, clock, 1000.0)         # 1% already open elsewhere
    svc.cycle()
    r = st.get("pmh_breakout:1.0.0:2024-02:initial")
    assert r["sizing"] == "BLOCKED_OPEN_RISK" and r["status"] == BLOCKED_PAPER and r["unsizable"] == 1
    assert r["suggested_lots"] == 0 and list(book.positions) == ["london:lb:2024-02-06"]
    with pytest.raises(StoreError):
        st.approve(r["key"])
    assert r["key"] in [x["key"] for x in st.open_signals()]        # paper outcome still followed


def test_backtest_reports_missing_history_instead_of_filling_it():
    from quant_engine.breakout.backtest import coverage, report_markdown
    days, ohlc = flat_days("2021-01-04", 300, seed=3)
    m5 = m5_from_daily(days, ohlc)
    t = pd.DatetimeIndex(m5["time"])
    gap = (t >= pd.Timestamp("2021-04-01", tz=UTC)) & (t < pd.Timestamp("2021-06-01", tz=UTC))
    run = run_backtest(m5[~gap], BreakoutConfig(), spec(), extras=False)
    assert {"2021-04", "2021-05"} <= set(run.data["short_months"])
    assert "2021-04" in report_markdown(run) and run.data["d1_by_year"][2021] < 230
    assert coverage(pd.DataFrame(columns=["day", "complete"])) == {"d1_by_year": {}, "short_months": []}
