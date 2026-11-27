"""Tests for pf_optimizer (synthetic data, no network)."""

import os

import numpy as np
import pandas as pd
import pytest

import pf_optimizer as po
from tests.test_pf_drag_analyzer import _bench_and_stocks, _long_history, _dataset


@pytest.fixture
def optimizer():
    bench, closes = _bench_and_stocks(n=420)
    return po.PortfolioOptimizer(_dataset(closes), _long_history(closes), benchmark_data=bench)


def test_min_variance_weights_constraints_and_optimality():
    cov = np.diag([0.04, 0.09, 0.16])
    w, ok = po.min_variance_weights(cov, cap=1.0)
    assert w.sum() == pytest.approx(1.0) and (w >= 0).all()
    inv = 1 / np.diag(cov)
    np.testing.assert_allclose(w, inv / inv.sum(), atol=1e-4)  # analytic for diagonal Σ


def test_max_sharpe_respects_cap_and_prefers_better_asset():
    mu = np.array([0.30, 0.10, 0.08, 0.12])
    cov = np.diag([0.04, 0.04, 0.04, 0.04])
    w, _ = po.max_sharpe_weights(mu, cov, rf=0.065, cap=0.4)
    assert w.sum() == pytest.approx(1.0)
    assert w.max() <= 0.4 + 1e-6
    assert w[0] == pytest.approx(0.4, abs=1e-4)


def test_portfolio_beta_and_stress(optimizer):
    b = optimizer.calculate_portfolio_beta()
    assert 0.5 < b['portfolio_beta'] < 2.0
    st = optimizer.generate_stress_test_scenarios()
    ten = st['scenarios']['Moderate crash']
    assert ten['market_move'] == -10
    assert ten['expected_portfolio_move'] == pytest.approx(-10 * st['downside_beta'], abs=0.01)
    assert st['var']['param_10d'] > st['var']['param_1d'] > 0
    assert st['historical'], 'expected at least one historical replay window'


def test_risk_metrics_sortino_uses_downside_deviation(optimizer):
    m = optimizer.calculate_risk_metrics()
    x = optimizer.returns_matrix['LOSER'].dropna()
    rf_d = optimizer.rf / 252
    dd = np.sqrt(np.mean(np.minimum(x - rf_d, 0) ** 2)) * np.sqrt(252)
    expected = (x.mean() * 252 - optimizer.rf) / dd
    assert m['LOSER']['sortino_ratio'] == pytest.approx(expected)
    assert m['HIBETA']['beta'] == pytest.approx(2.0, abs=0.2)


def test_optimizer_strategies_sum_to_100(optimizer):
    strategies = optimizer.generate_allocation_strategies()
    for name in ('current', 'blended', 'max_sharpe', 'min_variance', 'inverse_vol', 'equal_weight'):
        assert sum(strategies[name].values()) == pytest.approx(100.0, abs=0.1)
    opt = optimizer.optimize_portfolio_weights()
    assert opt['stats']['min_variance']['volatility'] <= opt['stats']['equal_weight']['volatility'] + 1e-6


def test_generate_report_has_tabs(optimizer, tmp_path):
    fn = optimizer.generate_report(output_dir=str(tmp_path))
    assert os.path.basename(fn).startswith('portfolio_optimization_report_')
    html = open(fn, encoding='utf-8').read()
    for tab in ('summary', 'correlation', 'risk-beta', 'stress-tests', 'optimal-weights', 'guide'):
        assert f"data-tab-panel='opt:{tab}'" in html
    assert 'tbl-weights' in html and "class='kpi-row'" in html
    assert html.count('cdn.plot.ly') == 1
