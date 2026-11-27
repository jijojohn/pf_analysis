"""Tests for the signal backtest engine."""

import numpy as np
import pandas as pd

from backtest_engine import SignalBacktester


def test_summarize_known_values():
    bt = SignalBacktester(pd.DataFrame())
    res = bt._summarize([10.0, -5.0, 20.0, -2.0])
    assert res["count"] == 4
    assert res["win_rate"] == 50.0
    assert res["avg"] == 5.75
    # expectancy = 0.5*15 + 0.5*(-3.5) = 5.75
    assert res["expectancy"] == 5.75


def test_summarize_empty():
    bt = SignalBacktester(pd.DataFrame())
    res = bt._summarize([])
    assert res == {"count": 0, "win_rate": 0.0, "avg": 0.0, "median": 0.0, "expectancy": 0.0}


def test_run_returns_expected_setups(uptrend_history):
    bt = SignalBacktester(uptrend_history)
    results = bt.run()
    assert set(results.keys()) == {
        "SMA50 Reclaim", "SMA200 Reclaim", "Golden Cross", "RSI Oversold Bounce",
    }
    # Each setup has a result for every configured horizon
    for setup, by_h in results.items():
        for h in bt.horizons:
            assert "win_rate" in by_h[h]
            assert by_h[h]["count"] >= 0


def test_dip_series_produces_oversold_bounce(uptrend_history):
    bt = SignalBacktester(uptrend_history)
    results = bt.run()
    # The engineered dip-and-recover series should yield at least one bounce event
    total_bounces = results["RSI Oversold Bounce"][bt.horizons[0]]["count"]
    assert total_bounces >= 1


def test_generate_report_writes_file(uptrend_history, tmp_path, monkeypatch):
    bt = SignalBacktester(uptrend_history)
    monkeypatch.setattr(bt, "reports_dir", str(tmp_path))
    path = bt.generate_report()
    assert path.endswith(".html")
    with open(path, encoding="utf-8") as f:
        content = f.read()
    assert "Signal Backtest" in content


def _series(closes, start="2023-01-02"):
    return pd.Series(np.asarray(closes, dtype=float), index=pd.bdate_range(start, periods=len(closes)))


def test_no_look_ahead_in_event_detection(uptrend_history):
    bt = SignalBacktester(uptrend_history, benchmark_data=False)
    close = next(iter(bt.history.values()))
    full = bt._detect_events(close)
    cut = 200
    truncated = bt._detect_events(close.iloc[:cut])
    for setup in full:
        assert [i for i in full[setup] if i < cut] == truncated[setup]


def test_cooldown_deduplicates_whipsaw_events():
    bt = SignalBacktester(pd.DataFrame(), benchmark_data=False)
    # Flat base then a sawtooth around the SMA50 -> reclaim fires every 2 bars without cooldown
    closes = np.r_[np.full(60, 100.0), np.tile([99.0, 101.0], 20)]
    bt.cooldown = 0
    raw = bt._detect_events(_series(closes))["SMA50 Reclaim"]
    bt.cooldown = 10
    dedup = bt._detect_events(_series(closes))["SMA50 Reclaim"]
    assert len(raw) > len(dedup) >= 1
    assert all(b - a > 10 for a, b in zip(dedup, dedup[1:]))


def test_excess_returns_vs_benchmark():
    # Sawtooth around SMA50 guarantees reclaim events; benchmark rises 0.1%/bar
    closes = np.r_[np.full(60, 100.0), np.tile([99.0, 101.0], 30), np.full(80, 101.0)]
    hist = pd.DataFrame({"date": pd.bdate_range("2023-01-02", periods=len(closes)),
                         "close": closes, "Symbol": "SAW.NS"})
    bench = pd.DataFrame({"date": pd.bdate_range("2023-01-02", periods=len(closes)),
                          "close": 1000 * (1.001 ** np.arange(len(closes)))})
    bt = SignalBacktester(hist, benchmark_data=bench)
    m = bt.run()["SMA50 Reclaim"][bt.horizons[0]]
    assert m["count"] > 0
    assert m["excess_count"] == m["count"]
    bench_ret = (1.001 ** bt.horizons[0] - 1) * 100
    assert abs((m["avg"] - m["excess_avg"]) - bench_ret) < 0.02
    assert m["small_sample"] is (m["count"] < SignalBacktester.SMALL_SAMPLE)


def test_no_benchmark_gives_none_excess(uptrend_history):
    bt = SignalBacktester(uptrend_history, benchmark_data=False)
    m = bt.run()["SMA50 Reclaim"][bt.horizons[0]]
    assert m["excess_avg"] is None and m["beat_rate"] is None


def test_report_uses_tabs(uptrend_history, tmp_path, monkeypatch):
    bt = SignalBacktester(uptrend_history, benchmark_data=False)
    monkeypatch.setattr(bt, "reports_dir", str(tmp_path))
    html = open(bt.generate_report(), encoding="utf-8").read()
    assert "class='ui-tabs'" in html and "data-tab-panel='bt:" in html
