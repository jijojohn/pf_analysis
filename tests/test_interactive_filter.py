"""Tests for interactive_filter: thresholds, de-duplication, manifest and report layout."""

import json
import os
import shutil
import uuid

import numpy as np
import pandas as pd
import pytest

from interactive_filter import (FILTER_CATEGORY_NAMES, FILTER_POLARITIES, InteractiveFilter,
                                manifest_filename)


def _dataset(n=10):
    """Synthetic comprehensive dataset with every column the filters/report use."""
    rng = np.random.default_rng(0)
    sym = [f"S{i:02d}.NS" for i in range(n)]
    cmp_ = np.linspace(100, 200, n)
    return pd.DataFrame({
        'Symbol': sym,
        'CMP': cmp_,
        'Daily_Change_%': rng.normal(0, 1, n),
        'WEMA21': cmp_ * 0.98, 'WEMA30': cmp_ * 0.97, 'SMA50': cmp_ * 1.02, 'SMA150': cmp_, 'SMA200': cmp_ * 0.9,
        '52wH': cmp_ * 1.1, '52wL': cmp_ * 0.7, '52wHCh%': np.linspace(-30, 0, n), '52wLCh%': np.linspace(2, 40, n),
        'RSI': np.linspace(20, 80, n), 'RS': np.linspace(-15, 15, n), 'RS_Trend': ['Rising'] * n,
        # ANNUALIZED volatility in percent (realistic range ~20–70)
        'Standard_Deviation': np.linspace(20, 70, n),
        'Sharpe_Ratio': np.linspace(-1, 2, n), 'Sortino_Ratio': np.linspace(-1, 3, n),
        'Profit/Loss': np.linspace(-500, 900, n), 'Profit_Loss_Pct': np.linspace(-20, 40, n),
        'Percentage_Allocation': np.full(n, 100.0 / n),
        'Relative_Volume': np.linspace(0.5, 4, n), 'Week_Threshold_Ratio': np.linspace(0.5, 1.5, n),
        'DMA200_Extension_Pct': np.linspace(-20, 50, n),
        '1W%': 1.0, '1M%': 2.0, '3M%': 3.0, '6M%': 4.0, '1Y%': 5.0,
        'HH': [True, False] * (n // 2), 'HL': [True, True, False, False, True] * (n // 5),
        'Swing_Trend': ['Bullish', 'Bearish'] * (n // 2),
        'Stage': [1, 2, 3, 4, 2] * (n // 5), 'TT_Score': list(range(n)),
        'Stage_Action': 'Hold', 'Composite_Score': np.linspace(10, 90, n), 'Score_Rank': range(1, n + 1),
        'Signal': ['Strong Buy', 'Buy', 'Hold', 'Sell', 'Strong Sell'] * (n // 5),
        'Signal_Confidence': 3, 'Signal_Reason': 'Score test', 'Signal_Verdict': 'Hold — test',
    })


def _history(symbols, days=300):
    dates = pd.bdate_range(end='2026-10-30', periods=days)
    parts = []
    for i, s in enumerate(symbols):
        close = 100 * np.cumprod(1 + np.full(days, 0.0005 * (i - 2)))
        parts.append(pd.DataFrame({'date': dates, 'close': close, 'Symbol': s}))
    return pd.concat(parts, ignore_index=True)


@pytest.fixture
def out_dir():
    """Project-local scratch output dir (removed afterwards)."""
    d = os.path.join(os.path.dirname(os.path.abspath(__file__)), f"_out_filter_{uuid.uuid4().hex[:8]}")
    os.makedirs(d)
    yield d
    shutil.rmtree(d, ignore_errors=True)


@pytest.fixture
def filt():
    return InteractiveFilter(_dataset())


def _name(f, prefix):
    matches = [n for n in f.filter_criteria if n.startswith(prefix)]
    assert len(matches) == 1, (prefix, matches)
    return matches[0]


def test_high_volatility_uses_annualized_threshold(filt):
    name = _name(filt, 'High Volatility')
    assert 'annualized' in name and '55' in name
    out = filt.apply_filter(name)
    assert len(out) > 0
    assert (out['Standard_Deviation'] > 55).all()
    # The old "> 3" unit bug matched everything — must not happen with realistic data
    assert len(out) < len(filt.dataset)


def test_high_volatility_threshold_reads_config(monkeypatch, filt):
    real = filt.config.get_setting

    def fake(path, default=None):
        if path == 'filter_thresholds.risk':
            return {'high_volatility_pct': 65}
        return real(path, default)

    monkeypatch.setattr(filt.config, 'get_setting', fake)
    f2 = InteractiveFilter.__new__(InteractiveFilter)
    f2.__dict__.update(filt.__dict__)
    names = [d.name for d in f2._create_filter_definitions()]
    assert any(n.startswith('High Volatility (>65%') for n in names)


def test_allocation_filters_relative_to_equal_weight():
    df = _dataset(10)  # equal weight = 10%
    df['Percentage_Allocation'] = [2.0, 4.0, 6.0, 10.0, 10.0, 10.0, 12.0, 15.0, 21.0, 10.0]
    f = InteractiveFilter(df)
    under = f.apply_filter(_name(f, 'Underweight'))
    over = f.apply_filter(_name(f, 'Overweight'))
    assert sorted(under['Percentage_Allocation']) == [2.0, 4.0]       # < 0.5 × 10%
    assert list(over['Percentage_Allocation']) == [21.0]              # > 2 × 10%
    assert not any('Low Allocation' in n or 'High Allocation' in n for n in f.filter_criteria)


def test_no_duplicate_or_removed_filters(filt):
    names = list(filt.filter_criteria)
    assert len(names) == len(set(names))
    assert 35 <= len(names) <= 40
    removed = ['RSI Above 50', 'RSI Below 50', 'Positive Sortino Ratio', 'Positive Sharpe Ratio',
               'Negative Sortino Ratio', 'High Volatility (>3%)', 'Low Allocation (<5%)']
    for r in removed:
        assert r not in names
    assert not any(n.startswith('RSI Neutral') for n in names)
    assert not any(n.startswith('52wHCh%') or n.startswith('52wLCh%') for n in names)
    assert 'All Stocks' in names
    near = [n for n in names if n.startswith('Near 52-Week')]
    assert sorted(near) == sorted(['Near 52-Week High (within 5%)', 'Near 52-Week High (within 10%)',
                                   'Near 52-Week Low (within 5%)', 'Near 52-Week Low (within 10%)'])
    # Exactly one Sharpe and one Sortino filter (no mirror pairs)
    assert sum('Sharpe' in n for n in names) == 1
    assert sum('Sortino' in n for n in names) == 1


def test_every_filter_has_category_and_polarity(filt):
    for name in filt.filter_criteria:
        meta = filt.filter_metadata[name]
        assert meta['category'] in FILTER_CATEGORY_NAMES
        assert meta['polarity'] in FILTER_POLARITIES
        assert meta['description']


def test_manifest_written_on_save(out_dir, filt):
    path = filt.save_filtered_report('All Stocks', _history(filt.dataset['Symbol']), out_dir)
    assert path and os.path.exists(path)
    mpath = os.path.join(out_dir, manifest_filename())
    assert os.path.exists(mpath)
    data = json.loads(open(mpath, encoding='utf-8').read())
    entries = data['filters']
    assert len(entries) == len(filt.filter_criteria)
    for e in entries:
        assert set(e) == {'name', 'file', 'count', 'category', 'polarity', 'description'}
        assert e['category'] in FILTER_CATEGORY_NAMES
        assert e['polarity'] in FILTER_POLARITIES
        assert (e['file'] is None) == (e['count'] == 0)
    all_stocks = next(e for e in entries if e['name'] == 'All Stocks')
    assert all_stocks['count'] == len(filt.dataset)
    assert all_stocks['file'] == os.path.basename(path)


def test_write_manifest_public_method(out_dir, filt):
    p = filt.write_manifest([{'name': 'x', 'file': None, 'count': 0, 'category': 'Risk',
                              'polarity': 'neutral', 'description': ''}], out_dir)
    assert json.loads(open(p, encoding='utf-8').read())['filters'][0]['name'] == 'x'


def test_report_html_has_tabs_filter_bar_and_symbol_links(out_dir, filt):
    path = filt.save_filtered_report('All Stocks', _history(filt.dataset['Symbol']), out_dir)
    html = open(path, encoding='utf-8').read()
    assert "class='ui-tabs'" in html
    for tab in ('flt:table', 'flt:charts', 'flt:working-vs-attention', 'flt:guide'):
        assert f"data-tab-panel='{tab}'" in html
    assert "class='ui-filter'" in html and "data-tags=" in html
    assert 'sig-strong-buy' in html and 'stage-2' in html and 'swing-bullish' in html
    assert "class='kpi-row'" in html
    assert 'action_center_' in html and '?s=S00' in html
    assert 'flt-select' in html and '<optgroup' in html
    # plotly.js loaded once from CDN, never inlined; figures present
    assert html.count('cdn.plot.ly') == 1
    assert 'cum-chart' in html and 'comparison-charts' in html
    assert len(html) < 400_000


def test_save_skips_unknown_and_empty_filters(out_dir, filt):
    assert filt.save_filtered_report('Does Not Exist', None, out_dir) is None
    df = _dataset()
    df['Stage'] = 1
    f = InteractiveFilter(df)
    assert f.save_filtered_report('Stage 4 — Declining (Exit)', None, out_dir) is None


def test_report_without_history_still_renders(out_dir, filt):
    path = filt.save_filtered_report('In Profit', None, out_dir)
    html = open(path, encoding='utf-8').read()
    assert 'No historical price data' in html
