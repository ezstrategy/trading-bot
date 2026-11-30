"""Strategy 1 (Orion): entry rules, owner decisions, look-ahead, candle boundaries, data handling."""
from __future__ import annotations

import numpy as np
import pandas as pd
import pytest

from quant_engine.config import ConfigError
from quant_engine.orion import BUY, SELL, scan
from quant_engine.orion.bars import build_m15, clean_m5
from quant_engine.orion.config import OrionConfig, load_orion_config
from quant_engine.orion.indicators import atr_percentile, sma, true_range, wilder_atr
from quant_engine.orion.rules import (AFTER_CUTOFF, ATR_WARMUP, COUNTER_TREND, DUPLICATE, F_ATR_BAND, F_FALSE_BREAKOUT,
                                      F_MIN_DIST, F_NEWS, F_SESSION, GAP_OPEN, INCOMPLETE_DATA, MISSING_ENTRY,
                                      PREV_DAY_MISSING, SMA_INSUFFICIENT, SPREAD_VS_STOP, SPREAD_WIDE, Quote)

from .breakout_helpers import session_times
from .orion_helpers import (N, bars, cfg, day_rejections, day_signals, days, m15_close_of_bar, scenario,
                            trend_closes)

REPO_CONFIG = __import__("pathlib").Path(__file__).resolve().parents[1] / "config"


# ------------------------------------------------------------------ indicators
def test_sma_and_wilder_atr_exact():
    assert np.isnan(sma([1, 2, 3], 4)).all()
    assert sma([1, 2, 3, 4], 2).tolist()[1:] == [1.5, 2.5, 3.5]
    h, l, c = np.array([10., 12, 11, 15]), np.array([8., 9, 9, 12]), np.array([9., 11, 10, 14])
    assert true_range(h, l, c).tolist() == [2, 3, 2, 5]       # |15-10| = 5 for the gap bar
    atr = wilder_atr(h, l, c, 3)
    assert np.isnan(atr[:2]).all() and atr[2] == pytest.approx(7 / 3)
    assert atr[3] == pytest.approx((7 / 3 * 2 + 5) / 3)


def test_atr_percentile_uses_only_earlier_values():
    t = pd.date_range("2024-01-01", periods=4, freq="15min", tz="UTC")
    p = atr_percentile(np.array([1., 2, 3, 0.5]), t, pd.Timedelta(days=1))
    assert np.isnan(p[0]) and p[1] == 100 and p[2] == 100 and p[3] == 0


# ------------------------------------------------------------------ config
def test_repo_config_loads_with_approved_defaults():
    c = load_orion_config(REPO_CONFIG)
    assert c.mode == "paper" and c.trend.sma_period == 200 and c.trend.test == "close"
    assert c.entry.skip_gap_breakouts is True and c.entry.rearm == "once_per_day"
    assert (c.exit.stop_atr_mult, c.exit.target_r, c.exit.breakeven_at_r, c.exit.trailing_enabled) == (2.0, 2.0, 1.0, False)
    assert (c.exit.max_holding_hours, c.exit.force_close_ny, c.entry.last_signal_ny) == (8.0, "16:45", "15:30")
    assert (c.signal.expiry_minutes, c.signal.max_chase_r) == (15, 0.3)
    assert (c.guards.max_spread, c.guards.max_spread_pct_of_stop, c.guards.spread_floor) == (0.40, 10.0, 0.08)
    assert c.filters.enabled() == []                       # every optional filter off in the baseline
    assert c.risk.manual_approval_required is True        # amounts come from the shared engine.yaml rules


def test_shared_account_rules_read_from_engine_yaml():
    from quant_engine.config import load_config
    from quant_engine.orion.risk import AccountRules
    r = AccountRules.from_app(load_config(REPO_CONFIG, load_env_file=False))
    assert (r.per_trade_pct, r.max_open_risk_pct, r.equity_fallback) == (0.5, 1.0, 500)


@pytest.mark.parametrize("bad", [{"mode": "live"}, {"risk": {"max_combined_open_pct": 1.5}},
                                 {"risk": {"manual_approval_required": False}},
                                 {"risk": {"per_trade_pct": 2.0}}, {"entry": {"last_signal_ny": "25:00"}},
                                 {"filters": {"atr_band": {"enabled": True, "min_pct": 90, "max_pct": 20}}},
                                 {"unknown": 1}])
def test_config_refuses_unsafe_or_invalid_values(tmp_path, bad):
    import yaml
    (tmp_path / "orion.yaml").write_text(yaml.safe_dump(bad))
    with pytest.raises(ConfigError):
        load_orion_config(tmp_path)


def test_rule_hash_changes_with_rules_not_with_risk():
    a = OrionConfig()
    assert a.rule_hash() != cfg(exit__stop_atr_mult=1.5).rule_hash()
    assert a.rule_hash() == OrionConfig(store={"path": "elsewhere.sqlite"}).rule_hash()


# ------------------------------------------------------------------ BUY / SELL
def test_buy_signal_exact_fields():
    m5, dl, info = scenario(BUY, breakout_bar=120)
    res = scan(m5, cfg())
    sigs = day_signals(res, dl[-1])
    assert len(sigs) == 1
    s = sigs[0]
    t = m15_close_of_bar(dl[-1], 120)
    assert s.direction == BUY and s.breakout_close_time == t and s.signal_time == t     # next M5 open
    assert s.level_name == "PDH" and s.level == pytest.approx(info["pdh"])
    m5_open = float(m5.loc[m5["time"] == t, "open"].iat[0])
    assert s.entry == pytest.approx(m5_open + 0.10)        # ask = bid open + spread (10 points)
    assert s.stop == pytest.approx(s.entry - 2 * s.atr) and s.target == pytest.approx(s.entry + 4 * s.atr)
    assert s.rr == 2.0 and s.risk_price == pytest.approx(2 * s.atr)
    assert s.expires_at == t + pd.Timedelta(minutes=15) and s.max_hold_until == t + pd.Timedelta(hours=8)
    assert s.force_close_at == pd.Timestamp(f"{dl[-1].date()} 16:45", tz="America/New_York").tz_convert("UTC")
    assert "above SMA5" in s.reason and "previous day's high" in s.reason
    assert s.key == f"orion|1.0.0|BUY|{dl[-1].date()}|0"


def test_sell_signal_mirror():
    m5, dl, info = scenario(SELL, breakout_bar=150)
    s = day_signals(scan(m5, cfg()), dl[-1])
    assert len(s) == 1 and s[0].direction == SELL and s[0].level_name == "PDL"
    t = m15_close_of_bar(dl[-1], 150)
    assert s[0].entry == pytest.approx(float(m5.loc[m5["time"] == t, "open"].iat[0]))   # bid
    assert s[0].stop == pytest.approx(s[0].entry + 2 * s[0].atr) and s[0].target < s[0].entry


def test_close_equal_to_level_is_not_a_breakout():
    m5, dl, info = scenario(BUY, beyond=0.0)
    # the jump bar sits exactly on the level; wick goes above but the CLOSE must be strictly above
    assert day_signals(scan(m5, cfg()), dl[-1]) == []


def test_counter_trend_breakout_is_rejected_and_logged():
    m5, dl, info = scenario(SELL)                    # downtrend
    t0 = session_times(dl[-1])[120]
    # make the test day break the HIGH instead (counter-trend BUY breakout)
    test = m5["time"] >= session_times(dl[-1])[0]
    m5b = m5.copy()
    hi = info["pdh"] + 3
    late = m5b["time"] >= t0
    m5b.loc[test & late, "close"] = hi
    m5b.loc[test & late, "open"] = hi
    m5b.loc[test & late, "high"] = hi + 1
    m5b.loc[test & late, "low"] = hi - 1
    res = scan(m5b, cfg())
    assert day_signals(res, dl[-1]) == []
    assert [r.direction for r in day_rejections(res, dl[-1], COUNTER_TREND)] == [BUY]


# ------------------------------------------------------------------ owner decision 1: D1 close vs SMA
def _close_vs_whole_candle_data():
    dl = days("2024-03-04", 8)
    closes = trend_closes(6, 2000.0, 6.0)
    # day 7: dips far below everything, closes just above the 5-day SMA of closes
    d7 = np.linspace(2036.0, 1990.0, N)
    d7[-40:] = np.linspace(1990.0, 2030.0, 40)
    closes.append(d7)
    flat = np.full(N, 2025.0)
    flat[150:] = 2040.0                         # day 8 breaks day 7's high (2037)
    closes.append(flat)
    return bars(dl, closes), dl


def test_trend_uses_completed_d1_close_by_default():
    m5, dl = _close_vs_whole_candle_data()
    res = scan(m5, cfg())
    st = [d for d in res.days if d.day == str(dl[-1].date())][0]
    assert st.prev_close > st.sma and st.pdl < st.sma         # close above, low below
    assert st.trend == "BULL" and len(day_signals(res, dl[-1])) == 1
    st2 = [d for d in scan(m5, cfg(trend__test="whole_candle")).days if d.day == str(dl[-1].date())][0]
    assert st2.trend == "NONE"


def test_sma_needs_full_window():
    m5, dl, _ = scenario(BUY, n_hist=4)                # 4 days < SMA5
    res = scan(m5, cfg())
    assert day_signals(res, dl[-1]) == [] and day_rejections(res, dl[-1], SMA_INSUFFICIENT)


# ------------------------------------------------------------------ owner decision 2: gap opens
def test_gap_open_beyond_level_skips_that_days_breakout():
    m5, dl, info = scenario(BUY, gap=4.0)
    res = scan(m5, cfg())
    assert day_signals(res, dl[-1]) == []
    rj = day_rejections(res, dl[-1], GAP_OPEN)
    assert len(rj) == 1 and rj[0].direction == BUY
    assert len(day_signals(scan(m5, cfg(entry__skip_gap_breakouts=False)), dl[-1])) == 1


def test_gap_down_also_skips_sell():
    m5, dl, _ = scenario(SELL, gap=4.0)
    res = scan(m5, cfg())
    assert day_signals(res, dl[-1]) == [] and day_rejections(res, dl[-1], GAP_OPEN)[0].direction == SELL


# ------------------------------------------------------------------ duplicates
def test_one_signal_per_breakout_and_duplicates_logged():
    m5, dl, _ = scenario(BUY)
    res = scan(m5, cfg())
    assert len(day_signals(res, dl[-1])) == 1
    d = day_rejections(res, dl[-1], DUPLICATE)
    assert len(d) == 1 and "later M15 closes" in d[0].detail


def test_reentry_after_close_back_inside_only_when_configured():
    m5, dl, info = scenario(BUY)
    t = session_times(dl[-1])
    m5b = m5.copy()
    back = (m5b["time"] >= t[150]) & (m5b["time"] < t[180])          # falls back inside
    m5b.loc[back, ["open", "close"]] = info["pdh"] - 3
    m5b.loc[back, "high"] = info["pdh"] - 2
    m5b.loc[back, "low"] = info["pdh"] - 4
    assert len(day_signals(scan(m5b, cfg()), dl[-1])) == 1
    again = day_signals(scan(m5b, cfg(entry__rearm="after_close_inside")), dl[-1])
    assert len(again) == 2 and again[1].key.endswith("|1")


def test_signal_keys_are_stable_across_replays():
    m5, dl, _ = scenario(BUY)
    a = scan(m5, cfg())
    b = scan(m5, cfg(), as_of=m5["time"].iat[-1] + pd.Timedelta(days=1))
    assert [s.key for s in a.signals] == [s.key for s in b.signals]


# ------------------------------------------------------------------ look-ahead / completed candles
def test_no_signal_before_the_m15_candle_closes():
    m5, dl, _ = scenario(BUY, breakout_bar=120)       # bar 120 = first M5 of its M15
    t = m15_close_of_bar(dl[-1], 120)
    for as_of in (t - pd.Timedelta(minutes=10), t - pd.Timedelta(minutes=5)):
        assert day_signals(scan(m5, cfg(), as_of=as_of), dl[-1]) == []


def test_entry_waits_for_next_m5_open_or_live_quote():
    m5, dl, _ = scenario(BUY, breakout_bar=120)
    t = m15_close_of_bar(dl[-1], 120)
    res = scan(m5, cfg(), as_of=t)                    # entry candle not known yet
    assert day_signals(res, dl[-1]) == [] and res.undecided
    q = scan(m5, cfg(), as_of=t, quote=Quote(t + pd.Timedelta(seconds=3), 2052.0, 2052.2))
    s = day_signals(q, dl[-1])[0]
    assert s.entry_source == "live_quote" and s.entry == pytest.approx(2052.2)
    s2 = day_signals(scan(m5, cfg(), as_of=t + pd.Timedelta(minutes=5)), dl[-1])[0]
    assert s2.entry_source == "m5_open" and s2.key == s.key


def test_future_data_never_changes_past_decisions():
    m5, dl, _ = scenario(BUY)
    full = scan(m5, cfg())
    extra_day = pd.bdate_range(dl[-1] + pd.Timedelta(days=1), periods=1)[0]
    crazy = bars([extra_day], [np.full(N, 9999.0)], first_open=9999.0)
    more = scan(pd.concat([m5, crazy], ignore_index=True), cfg())
    assert [s.to_dict() for s in full.signals] == [s.to_dict() for s in more.signals if s.day != str(extra_day.date())]


def test_forming_day_never_used_for_trend_or_levels():
    m5, dl, info = scenario(BUY)
    t = m15_close_of_bar(dl[-1], 120)
    res = scan(m5, cfg(), as_of=t + pd.Timedelta(minutes=5))
    st = [d for d in res.days if d.day == str(dl[-1].date())][0]
    assert st.pdh == pytest.approx(info["pdh"])      # previous day only, not today's running high
    # changing the rest of today after the decision changes nothing
    m5b = m5.copy()
    m5b.loc[m5b["time"] > t + pd.Timedelta(minutes=5), ["open", "high", "low", "close"]] = 5000.0
    s1 = day_signals(scan(m5, cfg(), as_of=t + pd.Timedelta(minutes=5)), dl[-1])
    s2 = day_signals(scan(m5b, cfg(), as_of=t + pd.Timedelta(minutes=5)), dl[-1])
    assert [x.to_dict() for x in s1] == [x.to_dict() for x in s2]


# ------------------------------------------------------------------ day boundary
def test_monday_uses_friday_and_sunday_evening_belongs_to_monday():
    m5, dl, info = scenario(BUY, start="2024-03-04", n_hist=5)     # test day = Monday 2024-03-11
    assert dl[-1].weekday() == 0
    res = scan(m5, cfg())
    st = [d for d in res.days if d.day == "2024-03-11"][0]
    assert st.block is None and st.pdh == pytest.approx(info["pdh"])   # Friday's high
    first = session_times(dl[-1])[0].tz_convert("America/New_York")
    assert first.weekday() == 6 and first.hour == 18          # Sunday 18:00 NY candle -> Monday's day


def test_dst_change_week_boundaries():
    # US DST started Sunday 2024-03-10: the day boundary moves from 22:00 to 21:00 UTC
    m5, dl, _ = scenario(BUY, start="2024-03-04", n_hist=6)
    s = day_signals(scan(m5, cfg()), dl[-1])
    assert len(s) == 1
    assert session_times(pd.Timestamp("2024-03-08"))[-1] + pd.Timedelta(minutes=5) == pd.Timestamp("2024-03-08 22:00", tz="UTC")
    assert session_times(pd.Timestamp("2024-03-12"))[-1] + pd.Timedelta(minutes=5) == pd.Timestamp("2024-03-12 21:00", tz="UTC")


# ------------------------------------------------------------------ missing / invalid data
def test_missing_previous_weekday_blocks_the_day():
    m5, dl, _ = scenario(BUY, n_hist=8)
    prev = dl[-2]
    t = session_times(prev)
    m5b = m5[~m5["time"].isin(t)].reset_index(drop=True)
    res = scan(m5b, cfg())
    assert day_signals(res, dl[-1]) == [] and day_rejections(res, dl[-1], PREV_DAY_MISSING)


def test_configured_holiday_is_not_a_gap():
    # 2024-12-25 is a Wednesday: no data that day, the 26th still uses the 24th
    m5, dl, _ = scenario(BUY, start="2024-12-13", n_hist=9)
    assert pd.Timestamp("2024-12-25") in dl
    i = dl.index(pd.Timestamp("2024-12-25"))
    m5b = m5[~m5["time"].isin(session_times(dl[i]))].reset_index(drop=True)
    st = [d for d in scan(m5b, cfg()).days if d.day == "2024-12-26"][0]
    assert st.block is None
    st2 = [d for d in scan(m5b, cfg(day__holidays_mmdd=[])).days if d.day == "2024-12-26"][0]
    assert st2.block == PREV_DAY_MISSING


def test_short_previous_day_is_incomplete():
    m5, dl, _ = scenario(BUY)
    t = session_times(dl[-2])
    m5b = m5[~m5["time"].isin(t[:200])].reset_index(drop=True)      # 76 bars < 100
    res = scan(m5b, cfg())
    assert day_signals(res, dl[-1]) == [] and day_rejections(res, dl[-1], INCOMPLETE_DATA)


def test_incomplete_m15_is_never_used():
    m5, dl, _ = scenario(BUY, breakout_bar=120)
    t = session_times(dl[-1])
    m5b = m5[m5["time"] != t[121]].reset_index(drop=True)          # breakout M15 loses one M5
    res = scan(m5b, cfg())
    s = day_signals(res, dl[-1])
    assert len(s) == 1 and s[0].breakout_close_time == m15_close_of_bar(dl[-1], 123)
    assert res.issues.incomplete_m15 >= 1


def test_invalid_and_duplicate_rows_are_reported_not_patched():
    m5, dl, _ = scenario(BUY)
    bad = m5.copy()
    bad.loc[5, "high"] = bad.loc[5, "low"] - 1          # high below low
    bad.loc[6, "close"] = np.nan
    bad = pd.concat([bad, bad.iloc[[10]]], ignore_index=True)
    clean, issues = clean_m5(bad)
    assert issues.invalid_m5 == 2 and issues.duplicate_m5 == 2 and len(clean) == len(m5) - 3
    assert len(build_m15(clean)) < len(build_m15(clean_m5(m5)[0]))
    with pytest.raises(ValueError):
        clean_m5(m5.assign(time=m5["time"].dt.tz_localize(None)))


def test_missing_entry_candle_rejects():
    m5, dl, _ = scenario(BUY, breakout_bar=120)
    t = m15_close_of_bar(dl[-1], 120)
    gap = (m5["time"] >= t) & (m5["time"] <= t + pd.Timedelta(minutes=10))
    res = scan(m5[~gap].reset_index(drop=True), cfg())
    assert day_signals(res, dl[-1]) == [] and day_rejections(res, dl[-1], MISSING_ENTRY)


def test_empty_data_is_safe():
    res = scan(pd.DataFrame(columns=["time", "open", "high", "low", "close"]).astype(
        {"time": "datetime64[ns, UTC]"}), cfg())
    assert res.signals == [] and res.rejections == []


# ------------------------------------------------------------------ guards
def test_spread_guards():
    m5, dl, _ = scenario(BUY)
    res = scan(m5.assign(spread=60), cfg())                          # 0.60 > 0.40
    assert day_signals(res, dl[-1]) == [] and day_rejections(res, dl[-1], SPREAD_WIDE)
    res = scan(m5.assign(spread=30), cfg(guards__max_spread_pct_of_stop=1.0))   # 0.30 > 1% of stop
    assert day_rejections(res, dl[-1], SPREAD_VS_STOP)
    lo = day_signals(scan(m5.assign(spread=1), cfg()), dl[-1])[0]
    assert lo.spread == pytest.approx(0.08)                         # floored at the broker spread


def test_no_new_signal_after_cutoff():
    t = session_times(pd.Timestamp("2024-03-14"))
    bar = int(np.flatnonzero(t >= pd.Timestamp("2024-03-14 15:45", tz="America/New_York"))[0])
    m5, dl, _ = scenario(BUY, breakout_bar=bar)
    res = scan(m5, cfg())
    assert day_signals(res, dl[-1]) == [] and day_rejections(res, dl[-1], AFTER_CUTOFF)


def test_atr_warmup():
    m5, dl, _ = scenario(BUY, n_hist=5)
    res = scan(m5, cfg(exit__atr_warmup_bars=100000))
    assert day_signals(res, dl[-1]) == [] and day_rejections(res, dl[-1], ATR_WARMUP)


# ------------------------------------------------------------------ optional filters (off by default)
def test_min_breakout_distance_filter():
    m5, dl, _ = scenario(BUY, beyond=0.5)
    assert len(day_signals(scan(m5, cfg()), dl[-1])) == 1
    c = cfg(filters__min_breakout_distance__enabled=True, filters__min_breakout_distance__atr_mult=1.0)
    res = scan(m5, c)
    assert day_signals(res, dl[-1]) == [] and day_rejections(res, dl[-1], F_MIN_DIST)


def test_two_closes_confirmation():
    m5, dl, info = scenario(BUY, breakout_bar=120)
    c = cfg(filters__false_breakout__enabled=True)
    s = day_signals(scan(m5, c), dl[-1])
    assert len(s) == 1 and s[0].breakout_close_time == m15_close_of_bar(dl[-1], 123)
    # the next M15 closes back inside -> failed
    t = session_times(dl[-1])
    m5b = m5.copy()
    back = m5b["time"] >= t[123]
    m5b.loc[back, ["open", "close"]] = info["pdh"] - 3
    m5b.loc[back, "high"], m5b.loc[back, "low"] = info["pdh"] - 2, info["pdh"] - 4
    res = scan(m5b, c)
    assert day_signals(res, dl[-1]) == [] and day_rejections(res, dl[-1], F_FALSE_BREAKOUT)


def test_strong_close_filter():
    m5, dl, info = scenario(BUY, breakout_bar=122)    # jump on the LAST M5 of the M15: close at the top
    c = cfg(filters__false_breakout__enabled=True, filters__false_breakout__mode="strong_close")
    assert len(day_signals(scan(m5, c), dl[-1])) == 1
    t = session_times(dl[-1])
    m5b = m5.copy()                                   # long upper wick on the breakout M15
    m5b.loc[m5b["time"] == t[122], "high"] = info["pdh"] + 30
    assert day_rejections(scan(m5b, c), dl[-1], F_FALSE_BREAKOUT)


def test_news_and_session_filters():
    m5, dl, _ = scenario(BUY, breakout_bar=120)
    t = m15_close_of_bar(dl[-1], 120)
    news = lambda x: "news blackout: CPI" if abs((x - t).total_seconds()) < 1800 else None   # noqa: E731
    assert len(day_signals(scan(m5, cfg(), news=news), dl[-1])) == 1                  # filter off
    res = scan(m5, cfg(filters__news__enabled=True), news=news)
    assert day_rejections(res, dl[-1], F_NEWS)[0].detail == "news blackout: CPI"
    res = scan(m5, cfg(filters__session__enabled=True, filters__session__windows_utc=["12:00-20:00"]))
    assert t.hour < 12 and day_rejections(res, dl[-1], F_SESSION)


def test_atr_band_filter():
    m5, dl, _ = scenario(BUY)
    res = scan(m5, cfg(filters__atr_band__enabled=True, filters__atr_band__min_pct=0, filters__atr_band__max_pct=1))
    assert day_signals(res, dl[-1]) == [] and day_rejections(res, dl[-1], F_ATR_BAND)
