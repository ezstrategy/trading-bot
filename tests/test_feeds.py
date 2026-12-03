"""REST price feeds (no network): config, read-only HTTP, provider parsing, the feed collector's time rules."""
from __future__ import annotations

import json
import re
from pathlib import Path

import pandas as pd
import pytest

from quant_engine.config import ConfigError
from quant_engine.data.storage import ParquetStore
from quant_engine.feeds.collector import FeedCollector
from quant_engine.feeds.config import FeedConfig, load_feed_config
from quant_engine.feeds.http import FeedError, ForbiddenFeedRequest, check_url, redact, safe_get
from quant_engine.feeds.providers import OandaFeed, TwelveDataFeed, make_feed
from quant_engine.timeframes import Timeframe

from .feed_helpers import FakeFeed

SRC = Path(__file__).resolve().parents[1] / "src" / "quant_engine" / "feeds"
UTC = "UTC"


class Clock:
    def __init__(self, t):
        self.now = pd.Timestamp(t, tz=UTC)

    def __call__(self):
        return self.now


@pytest.fixture(autouse=True)
def _env(monkeypatch):
    for k in ("QE_FEED", "OANDA_API_TOKEN", "OANDA_ENV", "TWELVEDATA_API_KEY"):
        monkeypatch.delenv(k, raising=False)


def fcfg(**kw) -> FeedConfig:
    base = {"source": "oanda", "history_days": 20, "resample_days": 20, "dashboard_days": 5,
            "min_fetch_seconds": 0, "settle_seconds": 0}
    base.update(kw)
    return FeedConfig(**base)


# ----------------------------------------------------------------- config
def test_feed_config_defaults_to_mt5(config_dir):
    c = load_feed_config(config_dir)
    assert c.source == "mt5" and c.is_mt5 and c.broker_spread_points == 8


def test_env_overrides_source(config_dir, monkeypatch):
    monkeypatch.setenv("QE_FEED", "TwelveData")
    assert load_feed_config(config_dir).source == "twelvedata"
    monkeypatch.setenv("QE_FEED", "yahoo")
    with pytest.raises(ConfigError):
        load_feed_config(config_dir)


def test_missing_file_is_mt5(tmp_path):
    assert load_feed_config(tmp_path).is_mt5


def test_store_dir_is_separate_from_mt5_store():
    assert FeedConfig(source="oanda").store_dir().replace("\\", "/") == "data/feed/oanda"


# ------------------------------------------------------- read-only HTTP
@pytest.mark.parametrize("url", [
    "https://api-fxpractice.oanda.com/v3/accounts/101-1/orders",
    "https://api-fxpractice.oanda.com/v3/accounts/101-1/trades",
    "https://api-fxpractice.oanda.com/v3/accounts/101-1/positions",
    "https://api-fxpractice.oanda.com/v3/accounts",
    "https://api.twelvedata.com/quote",
])
def test_only_candle_endpoints_allowed(url):
    with pytest.raises(ForbiddenFeedRequest):
        check_url(url)
    called = []
    with pytest.raises(ForbiddenFeedRequest):
        safe_get(url, get=lambda u, h: called.append(u) or (200, b"{}"))
    assert called == []          # refused before any request


def test_candle_endpoints_pass():
    check_url("https://api-fxpractice.oanda.com/v3/instruments/XAU_USD/candles?granularity=M5")
    check_url("https://api.twelvedata.com/time_series?symbol=XAU/USD")


def test_feeds_never_send_anything_but_get():
    text = "\n".join(p.read_text(encoding="utf-8") for p in SRC.rglob("*.py"))
    assert not re.search(r"method=\"(POST|PUT|PATCH|DELETE)\"", text)
    assert 'method="GET"' in text
    assert not re.search(r"[\"'f]/v3/accounts", text)      # no account / order / trade endpoint is ever built


def test_redact_hides_key():
    assert "secret" not in redact("https://api.twelvedata.com/time_series?symbol=X&apikey=secret")


def test_safe_get_retries_then_fails():
    n = []
    with pytest.raises(FeedError):
        safe_get("https://api.twelvedata.com/time_series", get=lambda u, h: n.append(1) or (503, b"busy"),
                 retries=3, sleep=lambda s: None)
    assert len(n) == 3


def test_safe_get_auth_error_not_retried():
    n = []
    with pytest.raises(FeedError, match="401"):
        safe_get("https://api.twelvedata.com/time_series", get=lambda u, h: n.append(1) or (401, b"no"),
                 retries=3, sleep=lambda s: None)
    assert len(n) == 1


# -------------------------------------------------------------- OANDA
def _oanda_doc(times, complete=True):
    return {"instrument": "XAU_USD", "granularity": "M5", "candles": [
        {"complete": complete if i == len(times) - 1 else True, "volume": 12, "time": f"{pd.Timestamp(t).timestamp():.9f}",
         "bid": {"o": "2650.10", "h": "2651.00", "l": "2649.90", "c": "2650.50"},
         "ask": {"o": "2650.40", "h": "2651.30", "l": "2650.20", "c": "2650.85"}} for i, t in enumerate(times)]}


def test_oanda_parse_bid_and_spread_modes():
    times = ["2026-12-02 10:00", "2026-12-02 10:05", "2026-12-02 10:10"]
    times = [pd.Timestamp(t, tz=UTC) for t in times]
    f = OandaFeed("tok", fcfg())
    df = f.parse(_oanda_doc(times, complete=False))
    assert len(df) == 2                                        # the forming candle is dropped
    assert str(df["time"].dt.tz) == "UTC" and df["time"].iat[0] == times[0]
    assert df["close"].iat[0] == 2650.50                       # bid prices, like MT5 charts
    assert (df["spread"] == 8).all()                           # broker spread by default
    df2 = OandaFeed("tok", fcfg(spread_mode="feed")).parse(_oanda_doc(times))
    assert df2["spread"].iat[0] == 35                          # 2650.85 - 2650.50 = 0.35 = 35 points


def test_oanda_request_is_read_only_and_clamped():
    seen = {}

    def get(url, headers):
        seen["url"], seen["headers"] = url, headers
        return 200, json.dumps(_oanda_doc([pd.Timestamp("2026-12-02 10:00", tz=UTC)])).encode()

    f = OandaFeed("tok", fcfg(), get=get)
    now = pd.Timestamp("2026-12-02 10:07", tz=UTC)
    df = f.fetch_chunk(pd.Timestamp("2026-12-02 09:00", tz=UTC), now + pd.Timedelta(hours=1), now)
    assert "/v3/instruments/XAU_USD/candles" in seen["url"] and "price=BA" in seen["url"]
    assert f"to={int(now.timestamp()) - 1}" in seen["url"]      # never a `to` in the future
    assert seen["headers"]["Authorization"] == "Bearer tok"
    assert seen["headers"]["Accept-Datetime-Format"] == "UNIX"
    assert len(df) == 1


def test_oanda_needs_token_and_valid_env(monkeypatch):
    with pytest.raises(FeedError):
        OandaFeed.from_env(fcfg())
    monkeypatch.setenv("OANDA_API_TOKEN", "t")
    monkeypatch.setenv("OANDA_ENV", "live")
    assert OandaFeed.from_env(fcfg()).base == "https://api-fxtrade.oanda.com"
    monkeypatch.setenv("OANDA_ENV", "x")
    with pytest.raises(FeedError):
        OandaFeed.from_env(fcfg())


# --------------------------------------------------------- Twelve Data
def _td_doc(times):
    return {"meta": {"symbol": "XAU/USD", "interval": "5min", "exchange_timezone": "UTC"}, "status": "ok",
            "values": [{"datetime": f"{pd.Timestamp(t):%Y-%m-%d %H:%M:%S}", "open": "2650.1", "high": "2651",
                        "low": "2649.9", "close": "2650.5"} for t in times]}


def test_twelvedata_drops_forming_candle_and_uses_utc():
    calls = []

    def get(url, headers):
        calls.append(url)
        return 200, json.dumps(_td_doc(["2026-12-02 10:00", "2026-12-02 10:05"])).encode()

    f = TwelveDataFeed("key", fcfg(source="twelvedata"), get=get)
    now = pd.Timestamp("2026-12-02 10:08", tz=UTC)
    df = f.fetch_chunk(pd.Timestamp("2026-12-02 09:00", tz=UTC), now, now)
    assert list(df["time"]) == [pd.Timestamp("2026-12-02 10:00", tz=UTC)]   # 10:05 still forming
    assert "timezone=UTC" in calls[0] and "interval=5min" in calls[0]
    assert (df["spread"] == 8).all()


def test_twelvedata_errors():
    f = TwelveDataFeed("key", fcfg(source="twelvedata"),
                       get=lambda u, h: (200, b'{"status":"error","code":400,"message":"No data is available on the specified dates"}'))
    now = pd.Timestamp("2026-12-05 12:00", tz=UTC)
    assert f.fetch_chunk(now - pd.Timedelta(hours=2), now, now).empty
    f2 = TwelveDataFeed("key", fcfg(source="twelvedata"),
                        get=lambda u, h: (200, b'{"status":"error","code":429,"message":"run out of API credits"}'))
    with pytest.raises(FeedError, match="429"):
        f2.fetch_chunk(now - pd.Timedelta(hours=2), now, now)


def test_twelvedata_throttles_to_free_plan():
    t = [0.0]
    slept = []
    f = TwelveDataFeed("key", fcfg(source="twelvedata"), get=lambda u, h: (200, b'{"status":"ok","values":[]}'),
                       sleep=lambda s: (slept.append(s), t.__setitem__(0, t[0] + s)), clock=lambda: t[0])
    now = pd.Timestamp("2026-12-02 10:00", tz=UTC)
    for _ in range(9):
        f.fetch_chunk(now - pd.Timedelta(hours=1), now, now)
    assert len(slept) == 1 and slept[0] > 59      # the 9th request waits for the minute to pass


def test_make_feed(monkeypatch):
    monkeypatch.setenv("TWELVEDATA_API_KEY", "k")
    assert make_feed(fcfg(source="twelvedata")).name == "twelvedata"
    with pytest.raises(FeedError):
        make_feed(FeedConfig(source="mt5"))


# ------------------------------------------------------- feed collector
def _collector(tmp_path, now="2026-12-02 12:03", feed=None, **kw):
    clock = Clock(now)
    feed = feed or FakeFeed()
    return FeedCollector(feed, fcfg(**kw), ParquetStore(tmp_path), "XAUUSD", now=clock), clock, feed


def test_warmup_downloads_history_and_only_closed_candles(tmp_path):
    c, clock, feed = _collector(tmp_path)
    c.warmup()
    m5 = c.bars(Timeframe.M5, clock.now - pd.Timedelta(days=30), clock.now)
    assert m5["time"].iat[-1] == pd.Timestamp("2026-12-02 11:55", tz=UTC)     # 12:00 candle still forming
    assert m5["time"].iat[0] >= clock.now - pd.Timedelta(days=21)
    assert str(m5["time"].dt.tz) == "UTC"
    assert len(feed.calls) >= 2                     # 20 days in 15-day chunks


def test_higher_timeframes_grids(tmp_path):
    c, clock, _ = _collector(tmp_path)
    c.warmup()
    h1 = c.bars(Timeframe.H1, clock.now - pd.Timedelta(days=5), clock.now)
    assert (h1["time"].dt.minute == 0).all() and h1["time"].iat[-1] == pd.Timestamp("2026-12-02 11:00", tz=UTC)
    h4 = c.bars(Timeframe.H4, clock.now - pd.Timedelta(days=10), clock.now)
    ny_hours = set(h4["time"].dt.tz_convert("America/New_York").dt.hour)
    assert ny_hours <= {17, 21, 1, 5, 9, 13}         # MT5 broker on New York close grid
    # an H4 candle holds all its M5 candles: high is the max of the M5 highs inside it
    m5 = c.bars(Timeframe.M5, clock.now - pd.Timedelta(days=10), clock.now)
    row = h4.iloc[-2]
    inside = m5[(m5["time"] >= row["time"]) & (m5["time"] < row["time"] + pd.Timedelta(hours=4))]
    assert row["high"] == inside["high"].max() and row["close"] == inside["close"].iat[-1]


def test_late_feed_never_builds_a_half_candle(tmp_path):
    feed = FakeFeed(delay=pd.Timedelta(minutes=15))       # newest 3 candles not delivered yet
    c, clock, _ = _collector(tmp_path, now="2026-12-02 12:07", feed=feed)
    c.warmup()
    assert c.newest_close() == pd.Timestamp("2026-12-02 11:50", tz=UTC)
    h1 = c.bars(Timeframe.H1, clock.now - pd.Timedelta(days=2), clock.now)
    assert h1["time"].iat[-1] == pd.Timestamp("2026-12-02 10:00", tz=UTC)    # 11:00 H1 lacks 11:50-12:00


def test_requests_only_when_a_candle_is_due(tmp_path):
    c, clock, feed = _collector(tmp_path)
    c.warmup()
    n = len(feed.calls)
    c.bars(Timeframe.M5, clock.now - pd.Timedelta(days=1), clock.now)
    assert len(feed.calls) == n                      # 12:00 candle not closed yet: no request
    clock.now = pd.Timestamp("2026-12-02 12:05:30", tz=UTC)
    m5 = c.bars(Timeframe.M5, clock.now - pd.Timedelta(days=1), clock.now)
    assert len(feed.calls) == n + 1 and m5["time"].iat[-1] == pd.Timestamp("2026-12-02 12:00", tz=UTC)


def test_weekend_requests_are_rare(tmp_path):
    c, clock, feed = _collector(tmp_path, now="2026-12-05 12:00", closed_market_fetch_minutes=30)
    c.warmup()
    n = len(feed.calls)
    clock.now += pd.Timedelta(minutes=10)
    c.refresh()
    assert len(feed.calls) == n
    clock.now += pd.Timedelta(minutes=25)
    c.refresh()
    assert len(feed.calls) > n


def test_feed_error_is_logged_not_raised(tmp_path):
    c, clock, feed = _collector(tmp_path)
    c.warmup()
    feed.fail = True
    clock.now = pd.Timestamp("2026-12-02 12:30", tz=UTC)
    m5 = c.bars(Timeframe.M5, clock.now - pd.Timedelta(days=1), clock.now)
    assert not m5.empty and "401" in c.status()["last_error"]


def test_cache_survives_restart_and_tops_up(tmp_path):
    c, clock, feed = _collector(tmp_path)
    c.warmup()
    rows = len(c.m5)
    clock2 = Clock("2026-12-02 13:03")
    feed2 = FakeFeed()
    c2 = FeedCollector(feed2, fcfg(), ParquetStore(tmp_path), "XAUUSD", now=clock2)
    assert len(c2.m5) == rows                         # loaded from the store
    c2.warmup()
    assert len(feed2.calls) == 1                      # only the missing hour was asked for
    assert c2.newest_close() == pd.Timestamp("2026-12-02 13:00", tz=UTC)
    assert ParquetStore(tmp_path).bars_path("XAUUSD", Timeframe.H4).exists()   # dashboard store
