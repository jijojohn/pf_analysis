"""Tests for the main portfolio HTML report layout."""

import pandas as pd

from html_report_generator import HTMLReportGenerator


def test_portfolio_report_tabs_filters_and_links(comprehensive_dataset, tmp_path, monkeypatch):
    monkeypatch.chdir(tmp_path)
    ds = comprehensive_dataset.assign(Allocation_Pct=[30.0, 50.0, 20.0], volatility=[25.0, 40.0, 30.0])
    gen = HTMLReportGenerator()
    charts = {'allocation': gen._create_allocation_chart(ds),
              'technical_summary': gen._create_technical_summary_chart(ds)}
    insights = {'portfolio_summary': {'total_stocks': 3, 'total_investment': 1000, 'current_value': 1200,
                                      'total_pnl': 200, 'portfolio_return_pct': 20.0}}
    path = gen.generate_html_report(ds, insights, charts, 'reports/portfolio_report_test.html')
    html = (tmp_path / path).read_text(encoding='utf-8')
    for panel in ('overview', 'holdings', 'charts', 'guide'):
        assert f"data-tab-panel='pr:{panel}'" in html
    assert "data-filter-for='pr-holdings'" in html and "data-tag='strong-buy'" in html and "data-tag='s4'" in html
    assert "action_center_" in html
    assert html.count('cdn.plot.ly') == 1 and '<html' not in html.split('<body>', 1)[1]
    assert '25.0%' in html  # volatility already in percent is not re-scaled


def test_volatility_fraction_is_scaled():
    s = HTMLReportGenerator._vol_pct(pd.Series([0.25, 0.3]))
    assert list(s.round(1)) == [25.0, 30.0]


def test_allocation_chart_groups_others():
    df = pd.DataFrame({'Symbol': [f'S{i}.NS' for i in range(20)], 'Allocation_Pct': [5.0] * 20})
    fig = HTMLReportGenerator()._create_allocation_chart(df, top_n=15)
    assert len(fig.data[0].labels) == 16 and fig.data[0].labels[-1].startswith('Others')
