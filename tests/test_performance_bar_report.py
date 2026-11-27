"""Tests for the period-return bar report (benchmark-relative toggle + tabs)."""

import json

import numpy as np
import pandas as pd

from performance_bar_report import PerformanceBarReport


def _bench(n=300):
    closes = 100 * (1.001 ** np.arange(n))
    return pd.DataFrame({"date": pd.bdate_range("2023-01-02", periods=n), "close": closes})


def test_benchmark_returns_use_trading_day_lookbacks():
    bench = _bench()
    out = PerformanceBarReport.compute_benchmark_returns(bench)
    for col, days in PerformanceBarReport.PERIOD_DAYS.items():
        expected = round((1.001 ** days - 1) * 100, 2)
        assert out[col] == expected
    assert PerformanceBarReport.PERIOD_DAYS == {'1W%': 5, '1M%': 21, '3M%': 63, '6M%': 126, '1Y%': 252}


def test_short_benchmark_skips_long_periods():
    out = PerformanceBarReport.compute_benchmark_returns(_bench(30))
    assert '1M%' in out and '3M%' not in out and '1Y%' not in out


def test_relative_returns_are_excess_over_benchmark(comprehensive_dataset):
    ds = comprehensive_dataset.assign(**{'1W%': [2.0, -1.0, 0.5], '1M%': [5.0, -4.0, 1.0],
                                        '3M%': [9.0, -8.0, 2.0], '6M%': [12.0, -9.0, 3.0], '1Y%': [20.0, -15.0, 4.0]})
    rep = PerformanceBarReport(ds, benchmark_data=_bench())
    df = rep._prepare(rep.dataset)
    b = rep.benchmark_returns['3M%']
    row = df[df['Symbol'] == 'AAA.NS'].iloc[0]
    assert abs(row['3M%_rel'] - (9.0 - b)) < 1e-9


def test_report_has_tabs_toggle_and_table(comprehensive_dataset, tmp_path, monkeypatch):
    monkeypatch.chdir(tmp_path)
    ds = comprehensive_dataset.assign(**{c: [1.0, -2.0, 0.5] for c in PerformanceBarReport.PERIOD_COLS})
    path = PerformanceBarReport(ds, benchmark_data=_bench()).generate_report('20990101')
    html = (tmp_path / path).read_text(encoding='utf-8')
    assert "data-tab-panel='pb:chart'" in html and "data-tab-panel='pb:table'" in html
    assert "Relative vs" in html and "id='perfChart'" in html
    assert html.count('cdn.plot.ly') == 1
    payload = json.loads(html.split('const PB = ', 1)[1].split(';\n', 1)[0])
    assert set(payload['rel']) == set(PerformanceBarReport.PERIOD_COLS)


def test_report_without_benchmark_has_no_relative_mode(comprehensive_dataset, tmp_path, monkeypatch):
    monkeypatch.chdir(tmp_path)
    rep = PerformanceBarReport(comprehensive_dataset, benchmark_data=pd.DataFrame())
    html = (tmp_path / rep.generate_report('20990101')).read_text(encoding='utf-8')
    assert "data-v='rel'" not in html
