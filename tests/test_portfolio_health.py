"""Tests for the capital-weighted portfolio health dashboard."""

import os

import pandas as pd

from portfolio_health import PortfolioHealthDashboard, traffic_light


def test_traffic_light_is_trend_and_stop_driven():
    assert traffic_light({'Stage': 4, 'Composite_Score': 90}) == 'red'
    assert traffic_light({'Stage': 3, 'Risk_To_Stop_%': -1, 'Composite_Score': 50}) == 'red'
    assert traffic_light({'Stage': 2, 'Risk_To_Stop_%': 5, 'Composite_Score': 70}) == 'green'
    assert traffic_light({'Stage': 2, 'Risk_To_Stop_%': -2, 'Composite_Score': 70}) == 'yellow'


def test_capital_weighted_metrics(comprehensive_dataset):
    m = PortfolioHealthDashboard(comprehensive_dataset)._compute_health_metrics()
    total = sum(m['stage_weight'].values())
    assert abs(total - 100) < 0.5
    # BBB (Stage 4) holds 14 of 28 allocation points -> 50% of capital
    assert abs(m['stage_weight'][4] - 50.0) < 0.5
    assert m['effective_n'] <= 3


def test_report_has_tabs(comprehensive_dataset, tmp_path, monkeypatch):
    d = PortfolioHealthDashboard(comprehensive_dataset)
    monkeypatch.setattr(d, 'reports_dir', str(tmp_path))
    html = open(d.generate_report(), encoding='utf-8').read()
    assert "data-tab-group='health'" in html and 'hl-table' in html
