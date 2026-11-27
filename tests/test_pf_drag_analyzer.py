"""Tests for pf_drag_analyzer risk math and report generation (synthetic data, no network)."""

import os

import numpy as np
import pandas as pd
import pytest

import pf_drag_analyzer as pda


def _bench_and_stocks(n=400, seed=1):
    rng = np.random.default_rng(seed)
    dates = pd.bdate_range('2025-01-01', periods=n)
    mkt = rng.normal(0.0004, 0.01, n)
    bench = pd.Series(10000 * np.cumprod(1 + mkt), index=dates)
    rets = {
        'HIBETA': 2 * mkt + rng.normal(0, 0.002, n),
        'LOBETA': 0.5 * mkt + rng.normal(0, 0.004, n),
        'LOSER': mkt - 0.004 + rng.normal(0, 0.01, n),
        'WINNER': mkt + 0.003 + rng.normal(0, 0.01, n),
    }
    closes = pd.DataFrame({k: 100 * np.cumprod(1 + v) for k, v in rets.items()}, index=dates)
    return bench, closes


def _long_history(closes):
    parts = []
    for s in closes.columns:
        c = closes[s]
        parts.append(pd.DataFrame({'date': c.index, 'open': c.values, 'high': c.values * 1.01,
                                   'low': c.values * 0.99, 'close': c.values, 'volume': 1e5,
                                   'Symbol': f'{s}.NS'}))
    return pd.concat(parts, ignore_index=True)


def _dataset(closes, qty=None):
    qty = qty or {s: 100 for s in closes.columns}
    return pd.DataFrame({'Symbol': [f'{s}.NS' for s in closes.columns],
                         'CMP': closes.iloc[-1].values,
                         'DP_Bal': [qty[s] for s in closes.columns],
                         'Percentage_Allocation': 25.0,
                         '52wHCh%': -5.0, '52wLCh%': 20.0, 'Profit_Loss_Pct': 10.0})


def test_beta_of_2x_series_is_2():
    rng = np.random.default_rng(0)
    m = pd.Series(rng.normal(0, 0.02, 60))
    assert pda.beta(2 * m, m) == pytest.approx(2.0, abs=1e-9)
    assert pda.downside_beta(2 * m, m) == pytest.approx(2.0, abs=1e-9)


def test_weekly_beta_of_2x_daily_series_close_to_2():
    bench, closes = _bench_and_stocks()
    b = pda.beta(pda.weekly_returns(closes['HIBETA']).iloc[-52:], pda.weekly_returns(bench))
    assert b == pytest.approx(2.0, abs=0.15)


def test_risk_contributions_sum_to_portfolio_vol():
    rng = np.random.default_rng(3)
    A = rng.normal(size=(5, 5))
    cov = A @ A.T / 100
    w = np.array([0.1, 0.2, 0.3, 0.25, 0.15])
    sigma, rc = pda.risk_contributions(w, cov)
    assert sigma == pytest.approx(np.sqrt(w @ cov @ w))
    assert rc.sum() == pytest.approx(sigma)


def test_shrink_covariance_is_psd_and_keeps_variances():
    _, closes = _bench_and_stocks()
    rets = closes.pct_change().iloc[1:]
    rets.iloc[:200, 0] = np.nan  # partial history
    cov, delta = pda.shrink_covariance(rets)
    assert 0.1 <= delta <= 0.8
    assert np.linalg.eigvalsh(cov.values).min() > 0
    np.testing.assert_allclose(np.diag(cov.values), rets.var().values, rtol=1e-6)


def test_leave_one_out_sign():
    _, closes = _bench_and_stocks()
    rets = closes.pct_change().iloc[1:]
    w = pd.Series(0.25, index=closes.columns)
    impact = pda.leave_one_out_impact(rets, w)
    assert impact['LOSER'] > 0      # removing the loser improves the portfolio -> drag
    assert impact['WINNER'] < 0     # removing the winner hurts
    # Consistency with the direct computation
    cum_all = (1 + pda.portfolio_return_series(rets, w)).prod() - 1
    cum_wo = (1 + pda.portfolio_return_series(rets.drop(columns='LOSER'), w.drop('LOSER'))).prod() - 1
    assert impact['LOSER'] == pytest.approx((cum_wo - cum_all) * 100, rel=1e-9)


def test_market_value_weights_use_current_value():
    ds = pd.DataFrame({'Symbol': ['A.NS', 'B.NS'], 'CMP': [100.0, 50.0], 'DP_Bal': [10, 60],
                       'Percentage_Allocation': [90.0, 10.0]})
    w = pda.market_value_weights(ds)
    assert w['A'] == pytest.approx(0.25) and w['B'] == pytest.approx(0.75)


def test_drawdown_stats():
    s = pd.Series([100, 120, 90, 108], index=pd.bdate_range('2026-01-01', periods=4))
    d = pda.drawdown_stats(s)
    assert d['max_drawdown'] == pytest.approx(-25.0)
    assert d['current_drawdown'] == pytest.approx(-10.0)


def test_compute_risk_table_and_get_risk_metrics():
    bench, closes = _bench_and_stocks()
    ds, hd = _dataset(closes), _long_history(closes)
    df, port, _ = pda.compute_risk_table(ds, hd, bench)
    assert df['risk_contrib_pct'].sum() == pytest.approx(100.0)
    assert df.loc['HIBETA', 'beta'] == pytest.approx(2.0, abs=0.2)
    assert df.loc['HIBETA', 'risk_contrib_pct'] > df.loc['LOBETA', 'risk_contrib_pct']
    assert port['vol_ann'] > 0 and np.isfinite(port['beta'])
    assert 'drag' in df.loc['LOSER', 'tags']
    rm = pda.get_risk_metrics(ds, hd, benchmark_data=bench)
    assert set(rm) == set(closes.columns)
    assert {'beta', 'risk_contrib_pct', 'vol_60d', 'is_top_risk', 'tags'} <= set(rm['HIBETA'])


def test_does_not_mutate_inputs():
    bench, closes = _bench_and_stocks()
    ds, hd = _dataset(closes), _long_history(closes)
    ds0, hd0 = ds.copy(), hd.copy()
    pda.PortfolioDragAnalyzer(ds, hd, benchmark_data=bench).analyze()
    pd.testing.assert_frame_equal(ds, ds0)
    pd.testing.assert_frame_equal(hd, hd0)


def test_generate_report_has_tabs(tmp_path):
    bench, closes = _bench_and_stocks()
    a = pda.PortfolioDragAnalyzer(_dataset(closes), _long_history(closes), benchmark_data=bench)
    fn = a.generate_report(output_dir=str(tmp_path))
    assert os.path.basename(fn).startswith('portfolio_drag_analysis_') and os.path.exists(fn)
    html = open(fn, encoding='utf-8').read()
    for tab in ('overview', 'drag-ranking', 'drawdowns', 'risk-contribution', 'guide'):
        assert f"data-tab-panel='drag:{tab}'" in html
    assert "class='kpi-row'" in html and 'tbl-risk' in html and 'index.html' in html
    assert html.count('cdn.plot.ly') == 1
