"""Owner's account rules of 2026-11-30 (live/risk.py): 0.5% per trade, 1% combined open risk,
UNSIZABLE signals kept as paper, stops never tightened."""
import pandas as pd
import pytest

from quant_engine.live.risk import BLOCKED, EXECUTABLE, UNSIZABLE, OpenRiskBook, size_signal

KW = dict(per_trade_pct=0.5, max_open_risk_pct=1.0, contract_size=100, volume_min=0.01, volume_step=0.01)


def test_half_percent_per_trade_at_the_strategy_stop():
    d = size_signal(10_000, 2400.0, 2390.0, **KW)          # $50 allowed, $1,000 per lot
    assert d.status == EXECUTABLE and d.lots == 0.05 and d.risk_money == pytest.approx(50.0)
    assert d.risk_pct <= 0.5 + 1e-9


def test_unsizable_when_min_lot_exceeds_half_percent_on_500():
    d = size_signal(500, 2400.0, 2397.0, **KW)              # 0.01 lot = $3.00 > $2.50
    assert d.status == UNSIZABLE and d.paper and d.lots == 0 and "paper signal only" in d.note
    assert d.min_lot_risk_pct == pytest.approx(0.6)
    ok = size_signal(500, 2400.0, 2397.6, **KW)              # $2.40 stop -> 0.01 lot = $2.40, fits
    assert ok.status == EXECUTABLE and ok.lots == 0.01


def test_costs_count_toward_the_limit():
    assert size_signal(500, 2400.0, 2397.6, cost_per_unit=0.12, **KW).status == UNSIZABLE   # $2.52 > $2.50


def test_combined_open_risk_never_above_one_percent():
    d = size_signal(10_000, 2400.0, 2390.0, open_risk_money=70.0, **KW)    # 0.7% open -> 0.3% room
    assert d.status == EXECUTABLE and d.lots == 0.03 and 70 + d.risk_money <= 100 + 1e-9 and "reduced" in d.note
    full = size_signal(10_000, 2400.0, 2390.0, open_risk_money=95.0, **KW)  # room $5 < $10 for 0.01 lot
    assert full.status == BLOCKED and full.paper and full.lots == 0
    assert size_signal(10_000, 2400.0, 2390.0, open_risk_money=100.0, **KW).status == BLOCKED


def test_stop_is_never_changed():
    # whatever the account, the decision only changes lots; there is no stop in the result to move
    for eq in (500, 5_000, 50_000):
        d = size_signal(eq, 2400.0, 2380.0, **KW)
        assert not hasattr(d, "stop") and (d.lots == 0 or d.risk_money / d.lots == pytest.approx(2000.0))


def test_open_risk_book_is_shared_and_persistent(tmp_path):
    f = tmp_path / "open_risk.json"
    a = OpenRiskBook(f)
    a.add("london", "2026-11-30T06:00", 2.5)
    b = OpenRiskBook(f)                                     # another strategy's engine reads the same file
    b.add("orion", "2026-11-30T13:00", 2.0)
    assert OpenRiskBook(f).total() == pytest.approx(4.5)
    b.update("orion", "2026-11-30T13:00", 0.0)              # stop moved to entry
    a2 = OpenRiskBook(f)
    a2.close("london", "2026-11-30T06:00")
    assert OpenRiskBook(f).total() == 0.0


def test_config_defaults_and_validation(config_dir):
    from quant_engine.config import RiskConfig, load_config
    r = load_config(config_dir).engine.risk
    assert (r.per_trade_pct, r.max_open_risk_pct, r.leverage) == (0.5, 1.0, 500)
    assert load_config(config_dir).engine.live.balance_fallback == 500
    with pytest.raises(ValueError):
        RiskConfig(per_trade_pct=2.0, max_open_risk_pct=1.0)


def test_london_account_run_paper_vs_executable(tmp_path):
    from quant_engine.research.lb_natural import account_run, run_lb_account
    t = pd.date_range("2024-01-01 07:00", periods=4, freq="D", tz="UTC")
    tr = pd.DataFrame({"entry_time": t, "exit_time": t + pd.Timedelta(hours=5), "entry": 2000.0,
                       "stop": [1998.0, 1980.0, 1998.0, 1998.0], "risk": [2.0, 20.0, 2.0, 2.0],
                       "r": [3.0, 3.0, -1.0, 3.0], "cost_r": 0.0})
    s, led = account_run(tr, 500.0)
    assert list(led["status"]) == [EXECUTABLE, UNSIZABLE, EXECUTABLE, EXECUTABLE]
    assert s["paper_all"]["trades"] == 4 and s["executable"]["trades"] == 3
    assert s["paper_only_unsizable"]["trades"] == 1 and s["paper_only_unsizable"]["exp_R"] == 3.0
    assert s["executable"]["end_balance"] == pytest.approx(500 + 0.01 * 100 * 2 * (3 - 1 + 3))
    assert s["executable"]["max_risk%"] <= 0.5 + 1e-9
    # overlapping positions: the second one sees the first one's open risk
    ov = tr.assign(exit_time=t + pd.Timedelta(days=10), stop=1998.0, risk=2.0)
    _, led2 = account_run(ov, 1000.0)       # $5 per trade allowed, $10 combined; 0.02 lot = $4
    assert list(led2["status"]) == [EXECUTABLE, EXECUTABLE, EXECUTABLE, BLOCKED]
    assert list(led2["lots"]) == [0.02, 0.02, 0.01, 0.0]          # third squeezed into the $2 left
    assert (led2["risk_pct"].cumsum() <= 1.0 + 1e-9).all()
    tr.to_csv(tmp_path / "t.csv", index=False)
    res = run_lb_account(tmp_path / "t.csv", tmp_path / "out")
    md = (tmp_path / "out" / "report.md").read_text()
    assert "paper_all" in md and "executable" in md and "UNSIZABLE" in md and res["all history"]["signals"] == 4


def test_engine_sends_unsizable_signal_as_paper_and_frees_risk(tmp_path):
    from quant_engine.notify import messages as msg
    from quant_engine.strategy.entry import Signal
    s = Signal(pd.Timestamp("2026-11-23 13:00", tz="UTC"), 1, 1, 2650.0, 2640.0, 2660.0, 2670.0, None, 70,
               "A", 0, 2647.5, "newyork_kz", 0.3)
    text = msg.signal_text(s, "XAUUSD", 0.0, 0.5, paper=True, size_note="UNSIZABLE: minimum lot 0.01 ...")
    assert "PAPER ONLY" in text and "not tradable" in text and "0 lot" not in text
