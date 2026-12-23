#!/usr/bin/env python3
"""
Portfolio Drag & Risk-Contribution Analyzer
===========================================
Answers two questions for the *current* portfolio (current market-value weights):

1. Backward: which holdings dragged the last 1Y / 3M return?  (leave-one-out impact)
2. Forward:  where is the next loss most likely to come from?  (risk contribution)

All risk math lives in module-level functions so it can be unit-tested and reused by
``pf_optimizer.py`` and by the Action Center via :func:`get_risk_metrics`.

Conventions
-----------
* Weights: current market value ``CMP x DP_Bal`` (fallback ``Percentage_Allocation``,
  then equal weight), normalised to 1.
* Portfolio return series: constant current weights, rebalanced daily, renormalised over
  holdings that have a price on that day (newly listed stocks do not bias the series).
* Beta / downside beta: **weekly** returns over the last 52 weeks vs the configured
  benchmark (NIFTY 500 ``^CRSLDX``). Weekly data reduces the non-synchronous-trading bias
  of daily betas for small/mid caps.
* Covariance: last 252 trading days, pairwise sample covariance shrunk toward a
  constant-correlation target (Ledoit-Wolf style, intensity ``N/(N+T)`` clipped to
  [0.1, 0.8]) and repaired to be positive semi-definite.
* Risk contribution (Euler / MCTR decomposition): ``RC_i = w_i (Σw)_i / σ_p``;
  ``Σ RC_i = σ_p``. ``risk_contrib_pct = RC_i / σ_p x 100``.
* Annualisation: 252 trading days. Volatility is ``std x sqrt(252)``.
"""

import json
import os
from datetime import datetime

import numpy as np
import pandas as pd

from config_manager import get_config
from report_style import (get_base_css, get_sortable_table_js, get_nav_bar, get_how_it_works,
                          render_tabs, render_filter_bar, render_table, render_kpis, tag_pill,
                          symbol_link, base_symbol, html_escape)

TRADING_DAYS = 252
RISK_FREE_RATE = float(get_config().get_setting(
    'risk_metrics.sharpe_ratio.risk_free_rate', 0.065))
PLOTLY_CDN = "https://cdn.plot.ly/plotly-3.1.0.min.js"
DEFAULT_BENCHMARK = "^CRSLDX"

SPIKE = dict(showspikes=True, spikemode='across', spikesnap='cursor', spikethickness=1,
             spikedash='dot', spikecolor='#8b949e')

# Tag definitions shared by drag tables and the Action Center export
TAG_STYLE = {
    'drag': ('Drag', '#f85149'),
    'top-risk': ('Top risk', '#f0883e'),
    'high-risk': ('Risk > weight', '#d29922'),
    'diversifier': ('Diversifier', '#3fb950'),
    'high-beta': ('High beta', '#a371f7'),
    'deep-dd': ('Deep drawdown', '#ff7b72'),
}


# ──────────────────────────────────────────────────────────────────────
# Small helpers
# ──────────────────────────────────────────────────────────────────────
def _r(x, n=2):
    """Round to ``n`` decimals; NaN/inf/None -> None (JSON null)."""
    try:
        if x is None:
            return None
        xf = float(x)
        if not np.isfinite(xf):
            return None
        return round(xf, n)
    except (TypeError, ValueError):
        return None


def _rl(values, n=2):
    return [_r(v, n) for v in values]


def dark_layout(height=420, **kw) -> dict:
    """Plotly layout dict following the project dark-theme conventions."""
    layout = dict(
        template='plotly_dark', paper_bgcolor='#161b22', plot_bgcolor='#0d1117',
        font=dict(color='#c9d1d9', size=12), hovermode='closest', height=height,
        margin=dict(l=60, r=30, t=50, b=50),
        legend=dict(bgcolor='rgba(22,27,34,0.9)', bordercolor='#30363d', borderwidth=1),
        xaxis=dict(gridcolor='#21262d', **SPIKE), yaxis=dict(gridcolor='#21262d', **SPIKE),
    )
    for k, v in kw.items():
        if isinstance(v, dict) and isinstance(layout.get(k), dict):
            layout[k] = {**layout[k], **v}
        else:
            layout[k] = v
    return layout


def plotly_div(div_id: str, traces: list, layout: dict) -> str:
    """Inline Plotly chart (plain JSON lists — no binary arrays, small and CDN-version-safe)."""
    cfg = {'responsive': True, 'displaylogo': False}
    return (f"<div id='{div_id}' class='chart-container' style='min-height:{layout.get('height', 400)}px'></div>"
            f"<script>Plotly.newPlot('{div_id}',{json.dumps(traces, separators=(',', ':'))},"
            f"{json.dumps(layout, separators=(',', ':'))},{json.dumps(cfg)});</script>")


def _cell(v, suffix='%', dec=2, good_if_positive=True, thresholds=None, plus=False):
    """Numeric table cell with colour class. ``thresholds`` = (bad, warn) for custom rules."""
    rv = _r(v, dec)
    if rv is None:
        return {'text': '—', 'class': 'neutral'}
    txt = f"{'+' if plus and rv > 0 else ''}{rv:.{dec}f}{suffix}"
    if thresholds is not None:
        bad, warn = thresholds
        cls = 'negative' if rv >= bad else ('neutral' if rv >= warn else '')
    elif good_if_positive is None:
        cls = ''
    else:
        pos = rv > 0 if good_if_positive else rv < 0
        cls = 'positive' if pos else ('negative' if rv != 0 else '')
    return {'text': txt, 'class': cls}


# ──────────────────────────────────────────────────────────────────────
# Data preparation
# ──────────────────────────────────────────────────────────────────────
def build_price_panels(historical_data: pd.DataFrame, symbols=None, lookback_days=None,
                       fields=('close', 'high', 'low')) -> dict:
    """Long OHLCV frame (``Symbol`` column, ``date`` column or DatetimeIndex) -> wide panels.

    Returns ``{field: DataFrame(date x BASE_SYMBOL)}``. ``historical_data`` is not mutated.
    """
    hd = historical_data
    if hd is None or len(hd) == 0 or 'Symbol' not in hd.columns:
        return {f: pd.DataFrame() for f in fields}
    if 'date' in hd.columns:
        dates = hd['date']
    elif 'Date' in hd.columns:
        dates = hd['Date']
    elif not isinstance(hd.index, pd.RangeIndex):
        dates = hd.index.to_series(index=hd.index)
    else:
        raise ValueError("Historical data must have a 'date' column or DatetimeIndex")
    dates = pd.to_datetime(pd.Series(np.asarray(dates)), errors='coerce')
    try:
        dates = dates.dt.tz_localize(None)
    except (TypeError, AttributeError):
        pass
    long = pd.DataFrame({'date': dates.dt.normalize().values,
                         'sym': hd['Symbol'].astype(str).map(base_symbol).values})
    for f in fields:
        long[f] = pd.to_numeric(hd[f], errors='coerce').values if f in hd.columns else np.nan
    long = long.dropna(subset=['date'])
    if symbols is not None:
        wanted = {base_symbol(s) for s in symbols}
        long = long[long['sym'].isin(wanted)]
    if lookback_days is not None and len(long):
        long = long[long['date'] >= long['date'].max() - pd.Timedelta(days=lookback_days)]
    long = long.dropna(subset=['close'])
    grouped = long.groupby(['date', 'sym'])[list(fields)].last()
    panels = {}
    for f in fields:
        p = grouped[f].unstack('sym').sort_index()
        p = p.where(p > 0)
        panels[f] = p
    return panels


def load_benchmark_close(benchmark_data=None, symbol: str = None) -> pd.Series:
    """Benchmark close series (DatetimeIndex). Uses ``benchmark_data`` if given, else cache."""
    if symbol is None:
        try:
            symbol = get_config().get_setting('benchmark_settings.primary_benchmark', DEFAULT_BENCHMARK)
        except Exception:
            symbol = DEFAULT_BENCHMARK
    df = benchmark_data
    if df is None:
        try:
            from data_fetcher import get_stock_data_smart
            df = get_stock_data_smart(symbol, force_update=False)
        except Exception as e:
            print(f"⚠️  Benchmark {symbol} unavailable: {e}")
            return pd.Series(dtype=float)
    if isinstance(df, pd.Series):
        s = df.copy()
    elif df is None or len(df) == 0 or 'close' not in df.columns:
        return pd.Series(dtype=float)
    else:
        s = df.set_index('date')['close'] if 'date' in df.columns else df['close']
    s = pd.to_numeric(s, errors='coerce')
    idx = pd.to_datetime(s.index, errors='coerce')
    try:
        idx = idx.tz_localize(None)
    except (TypeError, AttributeError):
        pass
    s.index = idx.normalize()
    s = s[~s.index.isna()].dropna()
    s = s[s > 0]
    return s[~s.index.duplicated(keep='last')].sort_index()


def market_value_weights(dataset: pd.DataFrame) -> pd.Series:
    """Current portfolio weights indexed by BASE symbol, summing to 1.

    Priority: CMP x DP_Bal (live market value) -> Percentage_Allocation -> equal weight.
    """
    syms = dataset['Symbol'].astype(str).map(base_symbol)
    w = None
    if {'CMP', 'DP_Bal'}.issubset(dataset.columns):
        mv = pd.to_numeric(dataset['CMP'], errors='coerce') * pd.to_numeric(dataset['DP_Bal'], errors='coerce')
        if mv.fillna(0).clip(lower=0).sum() > 0:
            w = mv.fillna(0).clip(lower=0)
    if w is None and 'Percentage_Allocation' in dataset.columns:
        pa = pd.to_numeric(dataset['Percentage_Allocation'], errors='coerce').fillna(0).clip(lower=0)
        if pa.sum() > 0:
            w = pa
    if w is None:
        w = pd.Series(1.0, index=dataset.index)
    out = pd.Series(w.values, index=syms.values, dtype=float)
    out = out.groupby(level=0).sum()
    return out / out.sum()


# ──────────────────────────────────────────────────────────────────────
# Risk math (pure functions — unit tested)
# ──────────────────────────────────────────────────────────────────────
def weekly_returns(closes):
    """Friday-close weekly simple returns (Series or DataFrame)."""
    wk = closes.resample('W-FRI').last()
    return wk.pct_change(fill_method=None).iloc[1:]


def beta(stock_ret: pd.Series, bench_ret: pd.Series, min_obs: int = 20) -> float:
    """OLS beta = Cov(r_i, r_m) / Var(r_m) on aligned observations."""
    df = pd.concat([stock_ret, bench_ret], axis=1, join='inner').dropna()
    if len(df) < min_obs:
        return np.nan
    x, y = df.iloc[:, 1].values, df.iloc[:, 0].values
    vx = np.var(x, ddof=1)
    return float(np.cov(y, x, ddof=1)[0, 1] / vx) if vx > 0 else np.nan


def downside_beta(stock_ret: pd.Series, bench_ret: pd.Series, min_obs: int = 8) -> float:
    """Beta measured only on periods when the benchmark fell (downside capture of risk)."""
    df = pd.concat([stock_ret, bench_ret], axis=1, join='inner').dropna()
    df = df[df.iloc[:, 1] < 0]
    if len(df) < min_obs:
        return np.nan
    x, y = df.iloc[:, 1].values, df.iloc[:, 0].values
    vx = np.var(x, ddof=1)
    return float(np.cov(y, x, ddof=1)[0, 1] / vx) if vx > 0 else np.nan


def realized_vol(returns, window: int):
    """Annualised volatility (%) of the last ``window`` daily returns (Series or DataFrame)."""
    tail = returns.iloc[-window:]
    return tail.std(ddof=1) * np.sqrt(TRADING_DAYS) * 100


def atr_pct(high: pd.DataFrame, low: pd.DataFrame, close: pd.DataFrame, period: int = 14) -> pd.Series:
    """Wilder ATR(14) as % of last close, per column."""
    prev = close.shift(1)
    tr = pd.concat([(high - low).stack(), (high - prev).abs().stack(), (low - prev).abs().stack()],
                   axis=1).max(axis=1).unstack()
    tr = tr.reindex(index=close.index, columns=close.columns)
    atr = tr.ewm(alpha=1 / period, adjust=False).mean()
    last_close = close.ffill().iloc[-1]
    return atr.ffill().iloc[-1] / last_close * 100


def shrink_covariance(returns: pd.DataFrame, min_periods: int = 60, delta: float = None):
    """Constant-correlation shrinkage of the pairwise sample covariance (daily units).

    Shrinks the correlation matrix toward its average off-diagonal correlation (keeping
    each asset's own variance), then clips eigenvalues to guarantee a PSD matrix.

    Returns:
        (cov DataFrame, shrinkage intensity used)
    """
    cols = list(returns.columns)
    n = len(cols)
    if n == 0:
        return pd.DataFrame(), 0.0
    S = returns.cov(min_periods=min_periods).values.astype(float)
    var = np.diag(S).copy()
    fallback = np.nanmedian(var[var > 0]) if np.any(var > 0) else 1e-4
    var = np.where(np.isfinite(var) & (var > 0), var, fallback)
    sd = np.sqrt(var)
    with np.errstate(invalid='ignore', divide='ignore'):
        C = S / np.outer(sd, sd)
    C = np.clip(C, -1, 1)
    off = ~np.eye(n, dtype=bool)
    finite_off = C[off & np.isfinite(C)]
    rbar = float(np.mean(finite_off)) if finite_off.size else 0.0
    C = np.where(np.isfinite(C), C, rbar)
    np.fill_diagonal(C, 1.0)
    if delta is None:
        t = int(returns.notna().any(axis=1).sum())
        delta = float(np.clip(n / (n + max(t, 1)), 0.1, 0.8)) if n > 1 else 0.0
    target = np.full((n, n), rbar)
    np.fill_diagonal(target, 1.0)
    Cs = (1 - delta) * C + delta * target
    Cs = (Cs + Cs.T) / 2
    vals, vecs = np.linalg.eigh(Cs)
    if vals.min() < 1e-8:
        vals = np.clip(vals, 1e-8, None)
        Cs = vecs @ np.diag(vals) @ vecs.T
        d = np.sqrt(np.diag(Cs))
        Cs = Cs / np.outer(d, d)
    cov = Cs * np.outer(sd, sd)
    return pd.DataFrame(cov, index=cols, columns=cols), float(delta)


def risk_contributions(weights, cov):
    """Euler risk decomposition.

    Args:
        weights: 1-D array of portfolio weights.
        cov: covariance matrix (any consistent units).
    Returns:
        (sigma_p, rc) where ``rc_i = w_i (Σw)_i / σ_p`` and ``rc.sum() == σ_p``.
    """
    w = np.asarray(weights, dtype=float)
    S = np.asarray(cov, dtype=float)
    sw = S @ w
    var = float(w @ sw)
    if var <= 0:
        return 0.0, np.zeros_like(w)
    sigma = np.sqrt(var)
    return sigma, w * sw / sigma


def portfolio_return_series(returns: pd.DataFrame, weights: pd.Series) -> pd.Series:
    """Constant-weight (daily rebalanced) portfolio returns, renormalised over available names."""
    w = weights.reindex(returns.columns).fillna(0).values
    R = returns.values
    M = np.isfinite(R)
    R0 = np.where(M, R, 0.0)
    num = R0 @ w
    den = M.astype(float) @ w
    with np.errstate(invalid='ignore', divide='ignore'):
        rp = np.where(den > 0, num / den, np.nan)
    return pd.Series(rp, index=returns.index).dropna()


def leave_one_out_impact(returns: pd.DataFrame, weights: pd.Series) -> pd.Series:
    """Cumulative-return change (percentage points) from removing each holding.

    Positive => the portfolio would have done better without the stock (a drag).
    Remaining weights are renormalised each day, consistent with
    :func:`portfolio_return_series`.
    """
    if returns.empty:
        return pd.Series(dtype=float)
    w = weights.reindex(returns.columns).fillna(0).values
    R = returns.values
    M = np.isfinite(R)
    R0 = np.where(M, R, 0.0)
    num = R0 @ w
    den = M.astype(float) @ w
    with np.errstate(invalid='ignore', divide='ignore'):
        rp = np.where(den > 0, num / den, 0.0)
        num_loo = num[:, None] - R0 * w
        den_loo = den[:, None] - M * w
        r_loo = np.where(den_loo > 1e-12, num_loo / den_loo, 0.0)
    cum_all = np.prod(1 + rp) - 1
    cum_loo = np.prod(1 + r_loo, axis=0) - 1
    return pd.Series((cum_loo - cum_all) * 100, index=returns.columns)


def drawdown_stats(close: pd.Series) -> dict:
    """Max/current drawdown (%) and days since peak for a price series."""
    s = close.dropna()
    if len(s) < 2:
        return {'max_drawdown': np.nan, 'current_drawdown': np.nan, 'days_since_peak': 0}
    peak = s.cummax()
    dd = (s / peak - 1) * 100
    last_peak_date = s.index[int(np.argmax(s.values))]
    cur = float(dd.iloc[-1])
    return {
        'max_drawdown': float(dd.min()),
        'current_drawdown': cur,
        'days_since_peak': int((s.index[-1] - last_peak_date).days) if cur < -0.1 else 0,
    }


# ──────────────────────────────────────────────────────────────────────
# Core computation
# ──────────────────────────────────────────────────────────────────────
def compute_risk_table(dataset: pd.DataFrame, historical_data: pd.DataFrame = None,
                       benchmark_close: pd.Series = None, panels: dict = None):
    """Per-stock risk/drag table + portfolio-level summary for the current holdings.

    Returns:
        (DataFrame indexed by BASE symbol, dict of portfolio metrics, dict of series for charts)
    """
    weights_all = market_value_weights(dataset)
    if panels is None:
        panels = build_price_panels(historical_data, symbols=dataset['Symbol'], lookback_days=400)
    closes = panels['close']
    syms = [s for s in weights_all.index if s in closes.columns and closes[s].notna().sum() >= 2]
    closes = closes[syms]
    weights = weights_all.reindex(syms).fillna(0)
    weights = weights / weights.sum() if weights.sum() > 0 else weights
    rets_all = closes.pct_change(fill_method=None).iloc[1:]
    rets_1y = rets_all.iloc[-TRADING_DAYS:]
    rets_3m = rets_all.iloc[-63:]
    closes_1y = closes.loc[rets_1y.index[0]:] if len(rets_1y) else closes

    bench = benchmark_close if benchmark_close is not None else pd.Series(dtype=float)
    bench_w = weekly_returns(bench.loc[closes.index.min():]) if len(bench) else pd.Series(dtype=float)
    stock_w = weekly_returns(closes).iloc[-52:]
    bench_w = bench_w.reindex(stock_w.index) if len(bench_w) else bench_w

    cov, delta = shrink_covariance(rets_1y)
    sigma_d, rc = risk_contributions(weights.values, cov.values) if len(syms) else (0.0, np.array([]))
    sigma_ann = sigma_d * np.sqrt(TRADING_DAYS) * 100
    rc_pct = rc / sigma_d * 100 if sigma_d > 0 else np.zeros_like(rc)
    asset_vol = np.sqrt(np.diag(cov.values)) * np.sqrt(TRADING_DAYS) * 100 if len(syms) else np.array([])

    port_1y = portfolio_return_series(rets_1y, weights)
    loo_1y = leave_one_out_impact(rets_1y, weights)
    loo_3m = leave_one_out_impact(rets_3m, weights)
    vol20 = realized_vol(rets_all, 20)
    vol60 = realized_vol(rets_all, 60)
    atr = atr_pct(panels['high'][syms], panels['low'][syms], closes) if 'high' in panels else pd.Series(dtype=float)

    ds = dataset.assign(_b=dataset['Symbol'].astype(str).map(base_symbol)).drop_duplicates('_b').set_index('_b')
    rows = []
    for i, s in enumerate(syms):
        c1 = closes_1y[s].dropna()
        dd = drawdown_stats(c1)
        ret_1y = (c1.iloc[-1] / c1.iloc[0] - 1) * 100 if len(c1) > 1 else np.nan
        c3 = closes[s].loc[rets_3m.index[0]:].dropna() if len(rets_3m) else c1
        ret_3m = (c3.iloc[-1] / c3.iloc[0] - 1) * 100 if len(c3) > 1 else np.nan
        b = beta(stock_w[s], bench_w) if len(bench_w) else np.nan
        db = downside_beta(stock_w[s], bench_w) if len(bench_w) else np.nan
        info = ds.loc[s] if s in ds.index else {}
        rows.append({
            'symbol': s,
            'weight_pct': weights[s] * 100,
            'return_1y': ret_1y,
            'return_3m': ret_3m,
            'contrib_1y': weights[s] * ret_1y if np.isfinite(ret_1y) else np.nan,
            'loo_impact_1y': loo_1y.get(s, np.nan),
            'loo_impact_3m': loo_3m.get(s, np.nan),
            'beta': b,
            'downside_beta': db,
            'vol_20d': vol20.get(s, np.nan),
            'vol_60d': vol60.get(s, np.nan),
            'vol_1y': asset_vol[i],
            'atr_pct': atr.get(s, np.nan),
            'max_drawdown': dd['max_drawdown'],
            'current_drawdown': dd['current_drawdown'],
            'days_since_peak': dd['days_since_peak'],
            'from_52w_high': pd.to_numeric(info.get('52wHCh%', np.nan), errors='coerce') if len(info) else np.nan,
            'from_52w_low': pd.to_numeric(info.get('52wLCh%', np.nan), errors='coerce') if len(info) else np.nan,
            'pnl_pct': pd.to_numeric(info.get('Profit_Loss_Pct', np.nan), errors='coerce') if len(info) else np.nan,
            'mctr': rc[i] * np.sqrt(TRADING_DAYS) * 100,       # contribution to annual vol, % points
            'risk_contrib_pct': rc_pct[i],
        })
    df = pd.DataFrame(rows).set_index('symbol') if rows else pd.DataFrame()
    if df.empty:
        return df, {'n': 0}, {}

    df['risk_to_weight'] = np.where(df['weight_pct'] > 0, df['risk_contrib_pct'] / df['weight_pct'], np.nan)
    top_risk = set(df['risk_contrib_pct'].nlargest(min(10, len(df))).index)

    def tags_for(s, r):
        t = []
        if r['loo_impact_1y'] > 0.05:
            t.append('drag')
        if s in top_risk:
            t.append('top-risk')
        if r['risk_to_weight'] >= 1.5 and r['risk_contrib_pct'] >= 0.5:
            t.append('high-risk')
        if r['risk_to_weight'] < 0.6:
            t.append('diversifier')
        if r['beta'] >= 1.3:
            t.append('high-beta')
        if r['current_drawdown'] <= -35:
            t.append('deep-dd')
        return t
    df['tags'] = [tags_for(s, r) for s, r in df.iterrows()]

    # Portfolio-level metrics
    cum = (1 + port_1y).cumprod()
    pdd = (cum / cum.cummax() - 1) * 100
    port_week = (1 + port_1y).resample('W-FRI').prod() - 1
    port_week = port_week.iloc[1:] if len(port_week) > 2 else port_week  # first bucket is partial
    p_beta = beta(port_week, bench_w.reindex(port_week.index)) if len(bench_w) else np.nan
    bench_1y = bench.loc[port_1y.index[0]:] if len(bench) and len(port_1y) else pd.Series(dtype=float)
    bench_ret = (bench_1y.iloc[-1] / bench_1y.iloc[0] - 1) * 100 if len(bench_1y) > 1 else np.nan
    mv_total = float((pd.to_numeric(dataset.get('CMP'), errors='coerce') *
                      pd.to_numeric(dataset.get('DP_Bal'), errors='coerce')).sum()) \
        if {'CMP', 'DP_Bal'}.issubset(dataset.columns) else np.nan
    rc_sorted = df['risk_contrib_pct'].sort_values(ascending=False)
    rc_share = df['risk_contrib_pct'].clip(lower=0) / 100
    port = {
        'n': len(df),
        'n_missing': int(len(weights_all) - len(syms)),
        'vol_ann': sigma_ann,
        'vol_realized': port_1y.std(ddof=1) * np.sqrt(TRADING_DAYS) * 100 if len(port_1y) > 2 else np.nan,
        'vol_20d': port_1y.iloc[-20:].std(ddof=1) * np.sqrt(TRADING_DAYS) * 100 if len(port_1y) > 20 else np.nan,
        'beta': p_beta,
        'beta_weighted': float(np.nansum(df['beta'] * df['weight_pct'] / 100) /
                               max(df.loc[df['beta'].notna(), 'weight_pct'].sum() / 100, 1e-9)),
        'return_1y': (cum.iloc[-1] - 1) * 100 if len(cum) else np.nan,
        'bench_return_1y': bench_ret,
        'max_drawdown': float(pdd.min()) if len(pdd) else np.nan,
        'current_drawdown': float(pdd.iloc[-1]) if len(pdd) else np.nan,
        'diversification_ratio': float((weights.values * asset_vol).sum() / sigma_ann) if sigma_ann > 0 else np.nan,
        'effective_bets': float(1 / (rc_share ** 2).sum()) if (rc_share ** 2).sum() > 0 else np.nan,
        'top_risk': list(rc_sorted.index[:5]),
        'top5_risk_pct': float(rc_sorted.iloc[:5].sum()),
        'top5_weight_pct': float(df.loc[rc_sorted.index[:5], 'weight_pct'].sum()),
        'var_95_1d': 1.645 * sigma_d * 100,
        'market_value': mv_total,
        'shrinkage': delta,
        'n_drag': int(sum('drag' in t for t in df['tags'])),
        'as_of': closes.index.max().strftime('%Y-%m-%d'),
    }
    series = {'port_cum': (cum - 1) * 100, 'port_dd': pdd,
              'bench_cum': (bench_1y / bench_1y.iloc[0] - 1) * 100 if len(bench_1y) > 1 else pd.Series(dtype=float)}
    return df, port, series


def get_risk_metrics(comprehensive_dataset: pd.DataFrame, historical_data: pd.DataFrame,
                     benchmark_data=None) -> dict:
    """Per-symbol forward risk metrics for cross-report tagging (e.g. Action Center).

    Args:
        comprehensive_dataset: portfolio dataset (``Symbol``, ``CMP``, ``DP_Bal`` ...).
        historical_data: long OHLCV frame with ``Symbol`` (+ ``date``) as used by the pipeline.
        benchmark_data: optional benchmark OHLCV DataFrame/Series; loaded from cache if None.

    Returns:
        ``{BASE_SYMBOL: {'beta', 'downside_beta', 'risk_contrib_pct', 'mctr', 'weight_pct',
        'risk_to_weight', 'vol_20d', 'vol_60d', 'atr_pct', 'current_drawdown',
        'loo_impact_1y', 'is_top_risk', 'tags'}}`` (floats rounded, NaN -> None).
    """
    df, _, _ = compute_risk_table(comprehensive_dataset, historical_data, load_benchmark_close(benchmark_data))
    return _risk_dict(df)


def _risk_dict(df: pd.DataFrame) -> dict:
    keys = ['beta', 'downside_beta', 'risk_contrib_pct', 'mctr', 'weight_pct', 'risk_to_weight',
            'vol_20d', 'vol_60d', 'atr_pct', 'current_drawdown', 'loo_impact_1y']
    out = {}
    for s, r in df.iterrows():
        d = {k: _r(r[k], 3) for k in keys}
        d['tags'] = list(r['tags'])
        d['is_top_risk'] = 'top-risk' in r['tags']
        out[s] = d
    return out


# ──────────────────────────────────────────────────────────────────────
# Report
# ──────────────────────────────────────────────────────────────────────
class PortfolioDragAnalyzer:
    """Leave-one-out drag + forward risk-contribution report for the current portfolio."""

    def __init__(self, comprehensive_dataset: pd.DataFrame, historical_data: pd.DataFrame,
                 benchmark_data=None):
        self.dataset = comprehensive_dataset  # read-only reference
        self.config = get_config()
        self.benchmark_symbol = self.config.get_setting('benchmark_settings.primary_benchmark', DEFAULT_BENCHMARK)
        self.benchmark_name = self.config.get_setting('benchmark_settings.benchmark_name', 'NIFTY 500')
        # Wide panels for ~400 calendar days only (no full copy of historical_data)
        self.panels = build_price_panels(historical_data, symbols=comprehensive_dataset['Symbol'], lookback_days=400)
        self.benchmark_close = load_benchmark_close(benchmark_data, self.benchmark_symbol)
        self._cache = None

    def analyze(self):
        if self._cache is None:
            self._cache = compute_risk_table(self.dataset, benchmark_close=self.benchmark_close, panels=self.panels)
        return self._cache

    def get_risk_metrics(self) -> dict:
        """Same output as module-level :func:`get_risk_metrics` without recomputation."""
        return _risk_dict(self.analyze()[0])

    def calculate_stock_performance_impact(self) -> dict:
        """Backward-compatible dict view: {BASE: {'impact', 'is_dragger', ...}}."""
        df = self.analyze()[0]
        return {s: {'impact': _r(r['loo_impact_1y']), 'is_dragger': bool(r['loo_impact_1y'] > 0.05),
                    'individual_return': _r(r['return_1y']), 'max_drawdown': _r(r['max_drawdown']),
                    'current_drawdown': _r(r['current_drawdown']), 'from_52w_high': _r(r['from_52w_high']),
                    'from_52w_low': _r(r['from_52w_low']), 'drawdown_duration': int(r['days_since_peak'])}
                for s, r in df.iterrows()}

    # ── HTML pieces ──
    @staticmethod
    def _tags_html(tags):
        return ''.join(tag_pill(TAG_STYLE[t][0], TAG_STYLE[t][1]) for t in tags if t in TAG_STYLE)

    def _filter_bar(self, df, target):
        counts = {k: int(sum(k in t for t in df['tags'])) for k in TAG_STYLE}
        chips = [(k, v[0], counts[k], v[1]) for k, v in TAG_STYLE.items() if counts[k]]
        return render_filter_bar(target, [('Tags', chips)])

    def _row_attrs(self, df):
        return [{'data-tags': ' '.join(t), 'data-sym': s} for s, t in zip(df.index, df['tags'])]

    def _overview_tab(self, df, port, series):
        traces, bname = [], self.benchmark_name
        pc, bc, pdd = series.get('port_cum'), series.get('bench_cum'), series.get('port_dd')
        if pc is not None and len(pc):
            x = pc.index.strftime('%Y-%m-%d').tolist()
            traces.append(dict(type='scatter', mode='lines', name='Portfolio (current weights)', x=x,
                               y=_rl(pc.values), line=dict(color='#58a6ff', width=2.5)))
            if bc is not None and len(bc):
                traces.append(dict(type='scatter', mode='lines', name=bname, x=bc.index.strftime('%Y-%m-%d').tolist(),
                                   y=_rl(bc.values), line=dict(color='#8b949e', width=1.5, dash='dash')))
            traces.append(dict(type='scatter', mode='lines', name='Drawdown', x=x, y=_rl(pdd.values), yaxis='y2',
                               fill='tozeroy', line=dict(color='#f85149', width=1), fillcolor='rgba(248,81,73,0.25)'))
        layout = dark_layout(460, title=dict(text=f'1Y return of the current portfolio vs {bname}', font=dict(size=14)),
                             yaxis=dict(title='Cumulative %', domain=[0.32, 1]),
                             yaxis2=dict(title='DD %', domain=[0, 0.24], gridcolor='#21262d', **SPIKE),
                             legend=dict(orientation='h', y=1.08, x=0))
        chart = plotly_div('drag-overview-chart', traces, layout) if traces else '<p>No price history.</p>'

        top = df.sort_values('risk_contrib_pct', ascending=False).head(5)
        worst = df.sort_values('loo_impact_1y', ascending=False).head(3)
        hb = df[df['tags'].map(lambda t: 'deep-dd' in t and 'top-risk' in t)]
        fall_amt = port['beta'] * 0.10 * port['market_value'] if np.isfinite(port.get('beta', np.nan)) and np.isfinite(port['market_value']) else np.nan
        tips = [
            f"<b>Risk concentration:</b> top 5 names carry <b>{port['top5_risk_pct']:.1f}%</b> of portfolio risk on "
            f"{port['top5_weight_pct']:.1f}% of capital — {', '.join(symbol_link(s) for s in top.index)}.",
            f"<b>Biggest 1Y drags</b> (portfolio would be higher without them): "
            + ', '.join(f"{symbol_link(s)} (+{r['loo_impact_1y']:.2f} pp)" for s, r in worst.iterrows() if r['loo_impact_1y'] > 0) + '.',
        ]
        if np.isfinite(fall_amt):
            tips.append(f"<b>Market sensitivity:</b> β {port['beta']:.2f} → a 10% fall in {bname} implies ≈ "
                        f"{port['beta']*10:.1f}% (≈ ₹{fall_amt/1e5:,.1f} L) portfolio loss.")
        if len(hb):
            tips.append("<b>Review stops:</b> top risk contributors already in deep drawdown — "
                        + ', '.join(symbol_link(s) for s in hb.index) + '.')
        tips.append(f"<b>Diversification ratio</b> {port['diversification_ratio']:.2f} (≥1.5 is well diversified); "
                    f"effective independent risk bets ≈ {port['effective_bets']:.0f} of {port['n']} holdings.")
        return chart + "<div class='section'><h3>Key insights</h3><ul style='padding-left:20px'>" + \
            ''.join(f'<li>{t}</li>' for t in tips) + '</ul></div>'

    def _drag_tab(self, df):
        d = df.sort_values('loo_impact_1y', ascending=False)
        sel = pd.concat([d.head(12), d.tail(12)])
        sel = sel[~sel.index.duplicated()].sort_values('loo_impact_1y')
        traces = [dict(type='bar', orientation='h', y=list(sel.index), x=_rl(sel['loo_impact_1y']),
                       marker=dict(color=['#f85149' if v > 0 else '#3fb950' for v in sel['loo_impact_1y']]),
                       hovertemplate='%{y}: %{x:.2f} pp if removed<extra></extra>')]
        layout = dark_layout(max(380, 16 * len(sel)), title=dict(text='Leave-one-out impact on 1Y return (pp) — red = drag', font=dict(size=14)),
                             margin=dict(l=110), yaxis=dict(automargin=True, tickfont=dict(size=10)))
        cols = ['Symbol', 'Weight', '1Y Ret', '3M Ret', 'Contrib 1Y', 'Impact 1Y (pp)', 'Impact 3M (pp)', 'P&L', 'Tags']
        rows = [[{'text': symbol_link(s), 'html': True}, _cell(r['weight_pct'], good_if_positive=None),
                 _cell(r['return_1y']), _cell(r['return_3m']), _cell(r['contrib_1y'], suffix=' pp'),
                 _cell(r['loo_impact_1y'], suffix='', good_if_positive=False, plus=True),
                 _cell(r['loo_impact_3m'], suffix='', good_if_positive=False, plus=True), _cell(r['pnl_pct'], dec=1),
                 {'text': self._tags_html(r['tags']), 'html': True}] for s, r in d.iterrows()]
        return (plotly_div('drag-bar', traces, layout) + self._filter_bar(d, 'tbl-drag')
                + render_table(cols, rows, table_id='tbl-drag', row_attrs=self._row_attrs(d)))

    def _drawdown_tab(self, df):
        d = df.sort_values('current_drawdown')
        cols = ['Symbol', 'Weight', 'Current DD', 'Max DD 1Y', 'Days since peak', 'From 52W High',
                'From 52W Low', 'Vol 20d', 'Vol 60d', 'ATR %']
        rows = [[{'text': symbol_link(s), 'html': True}, _cell(r['weight_pct'], good_if_positive=None),
                 _cell(r['current_drawdown'], thresholds=None, good_if_positive=True),
                 _cell(r['max_drawdown']), {'text': int(r['days_since_peak'])},
                 _cell(r['from_52w_high']), _cell(r['from_52w_low']),
                 _cell(r['vol_20d'], dec=1, thresholds=(50, 35)), _cell(r['vol_60d'], dec=1, thresholds=(50, 35)),
                 _cell(r['atr_pct'], thresholds=(4, 2.5))] for s, r in d.iterrows()]
        return self._filter_bar(d, 'tbl-dd') + render_table(cols, rows, table_id='tbl-dd', row_attrs=self._row_attrs(d))

    def _risk_tab(self, df, port):
        d = df.sort_values('risk_contrib_pct', ascending=False)
        top = d.head(20).iloc[::-1]
        traces = [dict(type='bar', orientation='h', name='Weight %', y=list(top.index), x=_rl(top['weight_pct']),
                       marker=dict(color='#58a6ff')),
                  dict(type='bar', orientation='h', name='Risk contribution %', y=list(top.index),
                       x=_rl(top['risk_contrib_pct']), marker=dict(color='#f0883e'))]
        layout = dark_layout(max(420, 22 * len(top)), barmode='group',
                             title=dict(text='Top 20 risk contributors: share of risk vs share of capital', font=dict(size=14)),
                             margin=dict(l=110), legend=dict(orientation='h', y=1.06, x=0))
        cols = ['Symbol', 'Weight', 'Risk Contrib', 'Risk/Weight', 'MCTR (pp vol)', 'Beta', 'Downside β',
                'Vol 60d', 'Vol 1Y', 'Tags']
        rows = [[{'text': symbol_link(s), 'html': True}, _cell(r['weight_pct'], good_if_positive=None),
                 _cell(r['risk_contrib_pct'], good_if_positive=None),
                 _cell(r['risk_to_weight'], suffix='x', thresholds=(1.5, 1.2)),
                 _cell(r['mctr'], suffix='', dec=3, good_if_positive=None),
                 _cell(r['beta'], suffix='', thresholds=(1.3, 1.0)), _cell(r['downside_beta'], suffix='', thresholds=(1.3, 1.0)),
                 _cell(r['vol_60d'], dec=1, thresholds=(50, 35)), _cell(r['vol_1y'], dec=1, thresholds=(50, 35)),
                 {'text': self._tags_html(r['tags']), 'html': True}] for s, r in d.iterrows()]
        note = (f"<div class='methodology'>σ<sub>p</sub> = {port['vol_ann']:.2f}% (annualised, shrunk covariance, "
                f"intensity {port['shrinkage']:.2f}). Risk contributions sum to 100% of σ<sub>p</sub>; "
                f"Risk/Weight &gt; 1.5x = the stock adds more risk than its capital share.</div>")
        return (plotly_div('risk-bar', traces, layout) + note + self._filter_bar(d, 'tbl-risk')
                + render_table(cols, rows, table_id='tbl-risk', row_attrs=self._row_attrs(d)))

    def _guide_tab(self):
        return get_how_it_works('How This Report Works', [
            ('Weights', 'Current market value (CMP × quantity). History is replayed with these weights, so results describe the portfolio you hold today.'),
            ('Leave-one-out impact', 'Portfolio 1Y/3M return without the stock minus with it (pp). Positive = drag. Short-term (3M) drags that are also top risk contributors are the first trim candidates.'),
            ('Risk contribution (MCTR)', 'w<sub>i</sub>·(Σw)<sub>i</sub>/σ<sub>p</sub> — each holding\'s share of portfolio volatility. This is the forward-looking “where will the next loss come from” metric.'),
            ('Beta / Downside β', f'Weekly returns, last 52 weeks vs {self.benchmark_name}. Downside β uses only weeks the index fell.'),
            ('Volatility / ATR%', 'Realised 20d/60d annualised volatility (√252) and Wilder ATR(14) as % of price — use ATR% to size stops (e.g. 2–3× ATR).'),
            ('Diversification ratio', 'Σ w·σ / σ<sub>p</sub>. 1.0 = no diversification benefit; higher is better. Effective bets = 1/Σ(risk share²).'),
            ('Tags', 'Drag: 1Y leave-one-out impact &gt; +0.05 pp · Top risk: 10 largest risk contributors · Risk &gt; weight: risk share ≥1.5× capital share · Diversifier: &lt;0.6× · High beta: β ≥1.3 · Deep drawdown: ≥35% below 1Y peak.'),
            ('Actions', 'Trim names tagged Top risk + Drag + Deep drawdown; prefer adding Diversifiers; check the Optimization report for target weights.'),
        ])

    def generate_report(self, output_dir: str = 'reports') -> str:
        """Generate the HTML report and return its filename."""
        df, port, series = self.analyze()
        nav = get_nav_bar('Drag & Risk Analysis')
        now = datetime.now().strftime('%B %d, %Y at %I:%M %p')
        if df.empty:
            body = "<div class='section'><p>No price history available for the current holdings.</p></div>"
        else:
            def f(v, suf='%', dec=2):
                return f"{v:.{dec}f}{suf}" if v is not None and np.isfinite(v) else '—'
            alpha = port['return_1y'] - port['bench_return_1y'] if np.isfinite(port['bench_return_1y']) else np.nan
            kpis = render_kpis([
                ('Portfolio vol (ann.)', f(port['vol_ann']), f"20d realised {f(port['vol_20d'])}", '#d29922', '?tab=drag:risk-contribution'),
                (f'Beta vs {self.benchmark_name}', f(port['beta'], '', 2), f"Σwβ {f(port['beta_weighted'], '', 2)} · weekly 52w",
                 '#a371f7' if port['beta'] < 1.2 else '#f85149'),
                ('1Y return', f(port['return_1y']), f"{self.benchmark_name} {f(port['bench_return_1y'])} · α {f(alpha)}",
                 '#3fb950' if port['return_1y'] >= 0 else '#f85149', '?tab=drag:overview'),
                ('Max drawdown 1Y', f(port['max_drawdown']), f"current {f(port['current_drawdown'])}", '#f85149', '?tab=drag:drawdowns'),
                ('Top risk contributors', ', '.join(port['top_risk'][:3]), f"top 5 = {f(port['top5_risk_pct'], '%', 1)} of risk",
                 '#f0883e', '?tab=drag:risk-contribution'),
                ('Diversification ratio', f(port['diversification_ratio'], '', 2), f"≈{f(port['effective_bets'], '', 0)} effective bets",
                 '#58a6ff'),
                ('Draggers (1Y)', str(port['n_drag']), f"of {port['n']} holdings", '#f85149', '?tab=drag:drag-ranking'),
                ('1-day VaR 95%', f(port['var_95_1d']), 'parametric, shrunk Σ', '#ff7b72'),
            ])
            tabs = render_tabs('drag', [
                ('Overview', self._overview_tab(df, port, series)),
                ('Drag ranking', self._drag_tab(df), port['n_drag'], '#f85149'),
                ('Drawdowns', self._drawdown_tab(df), int(sum('deep-dd' in t for t in df['tags'])), '#ff7b72'),
                ('Risk contribution', self._risk_tab(df, port), int(sum('top-risk' in t for t in df['tags'])), '#f0883e'),
                ('Guide', self._guide_tab()),
            ])
            missing = (f" · {port['n_missing']} holdings without price history excluded" if port['n_missing'] else '')
            body = kpis + tabs
            now += f" · data as of {port['as_of']}{missing}"
        html = f"""<!DOCTYPE html>
<html lang="en">
<head>
<meta charset="UTF-8">
<meta name="viewport" content="width=device-width, initial-scale=1.0">
<title>Portfolio Drag &amp; Risk Contribution</title>
<script src="{PLOTLY_CDN}"></script>
<style>{get_base_css()}</style>
<script>{get_sortable_table_js()}</script>
</head>
<body>
{nav}
<div class="container">
<h1>🎯 Portfolio Drag &amp; Risk Contribution</h1>
<p class="subtitle">Backward drag (leave-one-out) and forward risk (MCTR) for current holdings — {html_escape(now)}</p>
{body}
<div class="footer">Portfolio Drag Analysis &bull; Generated by Portfolio Analysis System</div>
</div>
</body>
</html>"""
        os.makedirs(output_dir, exist_ok=True)
        filename = os.path.join(output_dir, f"portfolio_drag_analysis_{datetime.now().strftime('%Y%m%d')}.html")
        with open(filename, 'w', encoding='utf-8') as fh:
            fh.write(html)
        print(f"✅ Portfolio Drag Analysis Report saved: {filename}")
        return filename


def generate_portfolio_drag_report(comprehensive_dataset: pd.DataFrame, historical_data: pd.DataFrame,
                                   benchmark_data=None) -> str:
    """Generate the portfolio drag analysis report; returns the filename (or '' on error)."""
    try:
        return PortfolioDragAnalyzer(comprehensive_dataset, historical_data, benchmark_data).generate_report()
    except Exception as e:
        print(f"⚠️  Portfolio drag analysis failed: {e}")
        return ''


if __name__ == "__main__":
    print("Portfolio Drag Analyzer module loaded successfully!")
