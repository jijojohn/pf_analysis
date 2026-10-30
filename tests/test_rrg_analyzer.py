"""Tests for the weekly Relative Rotation Graph analyzer."""

import os

import numpy as np
import pandas as pd

from rrg_analyzer import (
    RRGAnalyzer, compute_rrg, heading_deg, heading_label, quadrant_of, weekly_close,
)


def _daily(symbol, closes, start="2024-01-01"):
    dates = pd.bdate_range(start=start, periods=len(closes))
    return pd.DataFrame({"date": dates, "close": closes, "open": closes, "high": closes,
                         "low": closes, "volume": 1000, "Symbol": symbol})


def _bench(n):
    return _daily("^CRSLDX", 100 * (1.0005 ** np.arange(n))).set_index("date")


def test_quadrant_and_heading():
    assert quadrant_of(101, 101) == "Leading"
    assert quadrant_of(101, 99) == "Weakening"
    assert quadrant_of(99, 99) == "Lagging"
    assert quadrant_of(99, 101) == "Improving"
    assert heading_label(heading_deg(1, 1)) == "NE"
    assert heading_label(heading_deg(-1, -1)) == "SW"


def test_weekly_close_uses_last_trading_day():
    d = _daily("X", np.arange(1, 11, dtype=float))  # Mon 2024-01-01 .. Fri 2024-01-12
    w = weekly_close(d)
    assert list(w.values) == [5.0, 10.0]


def test_compute_rrg_matches_manual_formula():
    n = 600
    rng = np.random.default_rng(0)
    s = pd.Series(100 * np.cumprod(1 + rng.normal(0.001, 0.02, n)), index=pd.bdate_range("2023-01-02", periods=n))
    b = pd.Series(100 * np.cumprod(1 + rng.normal(0.0005, 0.01, n)), index=s.index)
    ws, wb = s.resample("W-FRI").last(), b.resample("W-FRI").last()
    out = compute_rrg(ws, wb, 14)
    rs = 100 * ws / wb
    z = lambda x: (x - x.rolling(14).mean()) / x.rolling(14).std(ddof=0)
    ratio = 100 + z(rs)
    mom = 100 + z(100 * (ratio / ratio.shift(1) - 1))
    assert abs(out["rs_ratio"].iloc[-1] - ratio.iloc[-1]) < 1e-9
    assert abs(out["rs_momentum"].iloc[-1] - mom.iloc[-1]) < 1e-9


def test_outperformer_vs_underperformer():
    n = 400
    bench = _bench(n)
    t = np.arange(n)
    # Outperformer accelerating in last ~6 weeks; underperformer falling.
    up = 100 * (1.0005 ** t) * np.where(t > n - 30, 1 + (t - (n - 30)) * 0.004, 1.0)
    down = 100 * (1.0005 ** t) * np.where(t > n - 30, 1 - (t - (n - 30)) * 0.004, 1.0)
    hist = pd.concat([_daily("UP.NS", up), _daily("DOWN.NS", down)], ignore_index=True)
    ds = pd.DataFrame([{"Symbol": "UP.NS", "Stage": 2, "Percentage_Allocation": 5.0},
                       {"Symbol": "DOWN.NS", "Stage": 4, "Percentage_Allocation": 3.0}])
    rows = {r["symbol"]: r for r in RRGAnalyzer(hist, bench, ds).analyze()}
    assert rows["UP.NS"]["rs_ratio"] > 100 > rows["DOWN.NS"]["rs_ratio"]
    assert rows["UP.NS"]["quadrant"] in ("Leading", "Weakening")
    assert rows["DOWN.NS"]["quadrant"] in ("Lagging", "Improving")
    assert rows["UP.NS"]["rel_4w"] > 0 > rows["DOWN.NS"]["rel_4w"]
    assert rows["DOWN.NS"]["action"].startswith("Exit")
    assert len(rows["UP.NS"]["path_ratio"]) == 7  # max tail (6) + current


def test_generate_report_writes_file(tmp_path, monkeypatch):
    n = 400
    hist = _daily("A.NS", 100 * (1.001 ** np.arange(n)))
    a = RRGAnalyzer(hist, _bench(n))
    monkeypatch.setattr(a, "reports_dir", str(tmp_path))
    path = a.generate_report()
    assert os.path.exists(path) and "rrg_analysis_" in path
    html = open(path, encoding="utf-8").read()
    assert "3-week tail" in html and "6-week tail" in html and "index.html" in html


def test_empty_inputs_are_safe(tmp_path, monkeypatch):
    a = RRGAnalyzer(pd.DataFrame(), None)
    assert a.analyze() == []
    monkeypatch.setattr(a, "reports_dir", str(tmp_path))
    assert os.path.exists(a.generate_report())


def test_report_has_filter_controls(tmp_path, monkeypatch):
    n = 400
    a = RRGAnalyzer(_daily("A.NS", 100 * (1.001 ** np.arange(n))), _bench(n))
    monkeypatch.setattr(a, "reports_dir", str(tmp_path))
    html = open(a.generate_report(), encoding="utf-8").read()
    for token in ("data-quad='Leading'", "data-quad='Lagging'", "rrgTail(", "rrg-search",
                  'id="rrg-table"', "window.RRG_META", "dash"):
        assert token in html
