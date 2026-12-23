"""Tests for performance tracker metrics, run-to-run deltas and tabbed report."""

import pandas as pd
import pytest

import performance_tracker as pt


@pytest.fixture
def tracker(comprehensive_dataset, tmp_path, monkeypatch):
    monkeypatch.setattr(pt, "HISTORY_FILE", str(tmp_path / "history.json"))
    ds = comprehensive_dataset.assign(DP_Bal=[10, 10, 10], Hold_Price=[100, 100, 100],
                                      **{"Profit/Loss": [500, -200, 1000]})
    t = pt.PerformanceTracker(ds)
    t.reports_dir = str(tmp_path)
    return t


def test_stage_and_capital_metrics(tracker):
    m = tracker._compute_current_metrics()
    assert (m['stage2_count'], m['stage3_count'], m['stage4_count']) == (1, 1, 1)
    # Market value: AAA 1500, BBB 800, CCC 2000 -> S4 = 800/4300
    assert m['stage4_capital_pct'] == round(800 / 4300 * 100, 2)
    assert m['at_risk_capital_pct'] == round(2800 / 4300 * 100, 2)
    assert m['avg_tt_score'] == round((8 + 1 + 4) / 3, 2)


def test_deltas_between_runs(tracker):
    cur = tracker._compute_current_metrics()
    prev = dict(cur, date='2000-01-01', stage4_count=cur['stage4_count'] + 2,
                stage4_capital_pct=cur['stage4_capital_pct'] - 5, avg_composite_score=cur['avg_composite_score'] - 3)
    tracker.history = [prev, cur]
    s = tracker.get_trend_summary()
    assert s['stage4_count_delta'] == -2
    assert s['stage4_capital_pct_delta'] == 5
    assert s['health_delta'] == 3


def test_legacy_history_gives_none_delta(tracker):
    cur = tracker._compute_current_metrics()
    legacy = {k: v for k, v in cur.items() if k not in pt._NEW_KEYS}
    tracker.history = [dict(legacy, date='2000-01-01'), cur]
    s = tracker.get_trend_summary()
    assert s['stage4_count_delta'] is None
    assert s['return_delta'] == 0


def test_save_and_report_tabs(tracker):
    tracker.save_run_metrics()
    path = tracker.generate_report()
    html = open(path, encoding='utf-8').read()
    assert "data-tab-panel='pt:" in html and 'stageChart' in html and 'kpi-row' in html


def test_aggregate_return_excludes_unknown_cost(comprehensive_dataset):
    ds = comprehensive_dataset.assign(
        DP_Bal=[10, 10, 100],
        CMP=[120, 120, 100],
        Hold_Price=[100, 0, 100],
        Buy_Price=[100, 0, 100],
        **{"Profit/Loss": [200, None, 0]},
    )
    m = pt.PerformanceTracker(ds)._compute_current_metrics()
    # Known-cost rows: (1200 + 10000) current / 11000 invested = 1.818%
    assert m['unknown_cost_count'] == 1
    assert m['unknown_cost_market_value'] == 1200
    assert m['portfolio_return_pct'] == round((11200 - 11000) / 11000 * 100, 2)
