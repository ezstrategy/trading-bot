"""Trend pullback: candle building (NY-close day, DST), EMA maths and indicators."""
import numpy as np
import pandas as pd
import pytest

from quant_engine.trendpullback import indicators as ind
from quant_engine.trendpullback.bars import (alignment_report, build_d1, build_h4, is_friday_close,
                                             label_m5, session_index)

from .trendpullback_helpers import m5_for_h4, slot_opens


def _utc(s):
    return pd.Timestamp(s, tz="UTC")


# ------------------------------------------------------------------ EMA (spec section 1)
def test_ema_is_sma_seeded_and_exact():
    e = ind.ema(pd.Series([1.0, 2, 3, 4, 5, 6]), 3)
    assert np.isnan(e.iloc[0]) and np.isnan(e.iloc[1])
    assert e.iloc[2] == pytest.approx(2.0)                 # SMA seed of 1,2,3
    assert e.iloc[3] == pytest.approx(0.5 * 4 + 0.5 * 2)   # alpha = 2/(3+1)
    assert list(e.iloc[4:]) == pytest.approx([4.0, 5.0])


def test_ema_alpha_matches_spec_for_production_periods():
    x = pd.Series(np.arange(300, dtype=float))
    for n in (20, 50, 200):
        e = ind.ema(x, n)
        a = 2 / (n + 1)
        assert e.iloc[n] == pytest.approx(a * x.iloc[n] + (1 - a) * e.iloc[n - 1])


def test_ema_is_causal_truncation_never_changes_past_values():
    x = pd.Series(np.random.default_rng(1).normal(0, 1, 500).cumsum() + 2000)
    full = ind.ema(x, 50)
    part = ind.ema(x.iloc[:300], 50)
    assert np.allclose(full.iloc[:300].dropna(), part.dropna())


def test_warmup_mask_three_times_period():
    m = ind.usable(10, 2, 3.0)
    assert not m[:5].any() and m[5:].all()


def test_wilder_atr_rsi_adx_basic_values():
    bars = pd.DataFrame({"high": [11.0] * 30, "low": [9.0] * 30, "close": [10.0] * 30})
    assert ind.atr(bars, 14).iloc[-1] == pytest.approx(2.0)
    up = pd.Series(np.arange(40, dtype=float))
    assert ind.rsi(up, 14).iloc[-1] == pytest.approx(100.0)
    trend = pd.DataFrame({"high": np.arange(60.0) + 1, "low": np.arange(60.0) - 1, "close": np.arange(60.0)})
    assert ind.adx(trend, 14).iloc[-1] > 90


def test_trailing_percentile_uses_only_earlier_values():
    s = pd.Series([1.0, 2, 3, 4, 10])
    p = ind.trailing_percentile(s, 4)
    assert p.iloc[4] == 100.0 and np.isnan(p.iloc[3])


# ------------------------------------------------------------------ candles
def test_h4_slots_follow_new_york_close_in_winter_and_summer():
    winter = slot_opens("2026-01-06", 6)
    assert winter[0] == _utc("2026-01-05 22:00")           # 17:00 EST
    assert [t.hour for t in winter] == [22, 2, 6, 10, 14, 18]
    summer = slot_opens("2026-07-07", 6)
    assert summer[0] == _utc("2026-07-06 21:00")           # 17:00 EDT
    assert [t.hour for t in summer] == [21, 1, 5, 9, 13, 17]


def test_built_h4_matches_slots_and_first_slot_has_daily_break():
    opens = slot_opens("2026-07-07", 6)
    m5 = pd.concat([m5_for_h4(t, 2000, 2001, 1999, 2000.5) for t in opens], ignore_index=True)
    h4 = build_h4(m5)
    assert list(h4["time"]) == opens
    assert h4["m5_count"].iloc[0] == 36                    # 17:00-18:00 NY is closed
    assert (h4["m5_count"].iloc[1:] == 48).all()
    assert (h4["close_time"] - h4["time"] == pd.Timedelta(hours=4)).all()


def test_sunday_evening_belongs_to_monday_and_d1_closes_at_17_ny_across_dst():
    # US DST started Sunday 2026-03-08: Friday closes 22:00 UTC, Monday's day ends 21:00 UTC
    fri = slot_opens("2026-03-06", 6)
    mon = slot_opens("2026-03-09", 6)
    m5 = pd.concat([m5_for_h4(t, 2000, 2001, 1999, 2000) for t in fri + mon], ignore_index=True)
    lab = label_m5(m5)
    sunday = lab.loc[lab["time"] == _utc("2026-03-08 22:00")]
    assert sunday["trading_day"].iloc[0] == pd.Timestamp("2026-03-09")
    d1 = build_d1(m5)
    assert list(d1["close_time"]) == [_utc("2026-03-06 22:00"), _utc("2026-03-09 21:00")]
    assert list(d1["time"]) == [_utc("2026-03-05 22:00"), _utc("2026-03-08 21:00")]


def test_forming_candles_are_never_returned():
    opens = slot_opens("2026-01-06", 6)
    m5 = pd.concat([m5_for_h4(t, 2000, 2001, 1999, 2000) for t in opens], ignore_index=True)
    now = opens[3] + pd.Timedelta(hours=2)                 # inside the 4th H4
    h4 = build_h4(m5, now)
    assert h4["time"].iloc[-1] == opens[2]
    assert (h4["close_time"] <= now).all()
    assert build_d1(m5, now).empty                         # the day has not closed yet
    assert len(build_d1(m5, opens[5] + pd.Timedelta(hours=4))) == 1


def test_forming_m5_bar_is_not_used_in_h4():
    t0 = slot_opens("2026-01-06", 1)[0]
    m5 = m5_for_h4(t0, 2000, 2001, 1999, 2000)
    h4_all = build_h4(m5, t0 + pd.Timedelta(hours=4))
    spiked = m5.copy()
    spiked.loc[spiked.index[-1], "high"] = 9999.0          # last M5 bar still forming at now
    h4 = build_h4(spiked, spiked["time"].iloc[-1] + pd.Timedelta(minutes=4))
    assert h4.empty and len(h4_all) == 1


def test_friday_close_detection():
    assert is_friday_close(_utc("2026-01-09 22:00"))       # Friday 17:00 EST
    assert not is_friday_close(_utc("2026-01-08 22:00"))   # Thursday 17:00 EST
    assert not is_friday_close(_utc("2026-01-09 18:00"))   # Friday 13:00 EST
    assert is_friday_close(_utc("2026-07-10 21:00"))       # Friday 17:00 EDT


def test_session_index_treats_weekend_as_consecutive():
    days = pd.Series(pd.to_datetime(["2026-01-09", "2026-01-12", "2026-01-12"]))
    idx = session_index(days, pd.Series([5, 0, 1]))
    assert list(np.diff(idx)) == [1, 1]


def test_alignment_report_detects_matching_and_shifted_brokers():
    opens = slot_opens("2026-01-06", 6)
    m5 = pd.concat([m5_for_h4(t, 2000 + i, 2002 + i, 1999 + i, 2001 + i) for i, t in enumerate(opens)],
                   ignore_index=True)
    ours = build_h4(m5)
    assert alignment_report(ours, ours[["time", "open", "high", "low", "close"]])["ohlc_match"] == 1.0
    shifted = ours[["time", "open", "high", "low", "close"]].assign(time=ours["time"] + pd.Timedelta(hours=1))
    assert alignment_report(ours, shifted)["time_match"] == 0.0
