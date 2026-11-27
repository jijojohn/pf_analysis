#!/usr/bin/env python3
"""
Portfolio Optimization & Risk Management Report
===============================================
Risk-based, forward-looking view of the *current* portfolio (market-value weights):

* Correlation structure (1Y daily, highly-correlated pairs, average correlation)
* Per-stock risk: vol, drawdown, VaR/CVaR, Sharpe/Sortino (rf 6.5%), weekly beta & downside
  beta vs NIFTY 500, risk contribution (MCTR)
* Stress tests: beta / downside-beta scenarios, historical replays (COVID crash, worst
  week/month/quarter of the benchmark) with today's weights, parametric & historical VaR
* Allocation alternatives: Max-Sharpe and Min-Variance (shrunk covariance, shrunk expected
  returns, long-only, per-name cap), Inverse-Vol, 12-1 Momentum, Equal weight, and a
  Blended target (1/3 Max-Sharpe + 1/3 Min-Var + 1/3 Inverse-Vol) that is robust to
  estimation error.

Shared risk math lives in ``pf_drag_analyzer`` (unit tested).
"""

import os
from datetime import datetime

import numpy as np
import pandas as pd
from scipy.optimize import minimize

from config_manager import get_config
from report_style import (get_base_css, get_sortable_table_js, get_nav_bar, get_how_it_works,
                          render_tabs, render_filter_bar, render_table, render_kpis, tag_pill,
                          symbol_link, html_escape)
from pf_drag_analyzer import (TRADING_DAYS, RISK_FREE_RATE, PLOTLY_CDN, DEFAULT_BENCHMARK, SPIKE,
                              build_price_panels, load_benchmark_close, market_value_weights,
                              shrink_covariance, risk_contributions, portfolio_return_series,
                              compute_risk_table, weekly_returns, _r, _rl, _cell, dark_layout, plotly_div)

MIN_OBS_OPT = 120          # min daily observations (in the 1Y window) to enter the optimiser
MU_SHRINK = 0.5            # expected-return shrinkage toward the cross-sectional mean

OPT_TAGS = {
    'overweight': ('Overweight', '#f85149'),
    'underweight': ('Underweight', '#3fb950'),
    'high-risk': ('Risk > weight', '#d29922'),
    'neg-sharpe': ('Sharpe < 0', '#ff7b72'),
    'high-beta': ('High beta', '#a371f7'),
    'high-corr': ('Correlated pair', '#f0883e'),
}


def max_sharpe_weights(mu, cov, rf=RISK_FREE_RATE, cap=0.10):
    """Long-only max-Sharpe weights (sum 1, 0<=w<=cap) via SLSQP with analytic gradient."""
    mu, S = np.asarray(mu, float), np.asarray(cov, float)
    n = len(mu)
    cap = max(cap, 1.0 / n + 1e-9)

    def f(w):
        sd = np.sqrt(w @ S @ w)
        return -(w @ mu - rf) / sd

    def g(w):
        Sw = S @ w
        sd = np.sqrt(w @ Sw)
        ex = w @ mu - rf
        return -(mu * sd - ex * Sw / sd) / sd ** 2
    return _solve(f, g, n, cap)


def min_variance_weights(cov, cap=0.10):
    """Long-only minimum-variance weights (sum 1, 0<=w<=cap)."""
    S = np.asarray(cov, float)
    n = len(S)
    cap = max(cap, 1.0 / n + 1e-9)
    return _solve(lambda w: w @ S @ w, lambda w: 2 * S @ w, n, cap)


def _solve(f, g, n, cap):
    x0 = np.full(n, 1.0 / n)
    cons = ({'type': 'eq', 'fun': lambda w: w.sum() - 1, 'jac': lambda w: np.ones_like(w)},)
    res = minimize(f, x0, jac=g, method='SLSQP', bounds=[(0, cap)] * n, constraints=cons,
                   options={'maxiter': 500, 'ftol': 1e-10})
    w = np.clip(res.x, 0, cap)
    w = w / w.sum() if w.sum() > 0 else x0
    w[w < 1e-5] = 0
    return w / w.sum(), bool(res.success)


class PortfolioOptimizer:
    """Advanced Portfolio Optimization and Risk Management"""

    def __init__(self, comprehensive_dataset: pd.DataFrame, historical_data: pd.DataFrame,
                 benchmark_data=None, risk_free_rate: float = RISK_FREE_RATE, max_weight: float = 0.10):
        self.dataset = comprehensive_dataset  # read-only reference
        self.config = get_config()
        self.rf = risk_free_rate
        self.max_weight = max_weight
        self.benchmark_symbol = self.config.get_setting('benchmark_settings.primary_benchmark', DEFAULT_BENCHMARK)
        self.benchmark_name = self.config.get_setting('benchmark_settings.benchmark_name', 'NIFTY 500')
        # Full-history close panel kept only for historical stress replays; no copy of historical_data
        self.panels_full = build_price_panels(historical_data, symbols=comprehensive_dataset['Symbol'])
        last = self.panels_full['close'].index.max() if len(self.panels_full['close']) else None
        self.panels = ({k: v.loc[v.index >= last - pd.Timedelta(days=400)] for k, v in self.panels_full.items()}
                       if last is not None else self.panels_full)
        self.benchmark_close = load_benchmark_close(benchmark_data, self.benchmark_symbol)
        self.weights_all = market_value_weights(comprehensive_dataset)
        self.returns_matrix = self.calculate_returns_matrix()
        self.correlation_matrix = self.calculate_correlation_matrix()
        self.cov_daily, self.shrinkage = shrink_covariance(self.returns_matrix)
        self._risk = None
        self._opt = None
        self._metrics = None
        self._reb = None

    # ── Inputs ──
    def calculate_returns_matrix(self) -> pd.DataFrame:
        """Daily simple returns, last 252 trading days, columns = BASE symbols (NaN kept)."""
        closes = self.panels['close']
        if closes.empty:
            return pd.DataFrame()
        rets = closes.pct_change(fill_method=None).iloc[1:].iloc[-TRADING_DAYS:]
        return rets.loc[:, rets.notna().sum() >= 20]

    def calculate_correlation_matrix(self) -> pd.DataFrame:
        return self.returns_matrix.corr(min_periods=60)

    def _risk_table(self):
        if self._risk is None:
            self._risk = compute_risk_table(self.dataset, benchmark_close=self.benchmark_close, panels=self.panels)
        return self._risk

    # ── Per-stock metrics ──
    def calculate_risk_metrics(self) -> dict:
        """Per-stock risk metrics keyed by BASE symbol."""
        if self._metrics is not None:
            return self._metrics
        df, _, _ = self._risk_table()
        if df.empty:
            return {}
        rets = self.returns_matrix
        closes = self.panels['close']
        rf_d = self.rf / TRADING_DAYS
        out = {}
        for s, r in df.iterrows():
            x = rets[s].dropna() if s in rets.columns else pd.Series(dtype=float)
            if len(x) > 20:
                ann_ret = x.mean() * TRADING_DAYS
                sd = x.std(ddof=1) * np.sqrt(TRADING_DAYS)
                sharpe = (ann_ret - self.rf) / sd if sd > 0 else np.nan
                dd_dev = np.sqrt(np.mean(np.minimum(x - rf_d, 0) ** 2)) * np.sqrt(TRADING_DAYS)
                sortino = (ann_ret - self.rf) / dd_dev if dd_dev > 0 else np.nan
                var95 = np.percentile(x, 5) * 100
                cvar95 = x[x <= np.percentile(x, 5)].mean() * 100
            else:
                sharpe = sortino = var95 = cvar95 = np.nan
            c = closes[s].dropna()
            mom = (c.iloc[-22] / c.iloc[-TRADING_DAYS - 1] - 1) * 100 if len(c) > TRADING_DAYS else np.nan
            out[s] = {
                'volatility': r['vol_1y'], 'vol_60d': r['vol_60d'], 'max_drawdown': r['max_drawdown'],
                'current_drawdown': r['current_drawdown'], 'var_95': var95, 'cvar_95': cvar95,
                'sharpe_ratio': sharpe, 'sortino_ratio': sortino, 'beta': r['beta'],
                'downside_beta': r['downside_beta'], 'return_1y': r['return_1y'], 'momentum_12_1': mom,
                'from_52w_high': r['from_52w_high'], 'from_52w_low': r['from_52w_low'],
                'current_return': r['pnl_pct'], 'current_allocation': r['weight_pct'],
                'risk_contrib_pct': r['risk_contrib_pct'], 'risk_to_weight': r['risk_to_weight'],
                'obs': len(x),
            }
        self._metrics = out
        return out

    # ── Portfolio beta / stress ──
    def calculate_portfolio_beta(self) -> dict:
        df, port, _ = self._risk_table()
        if df.empty or not np.isfinite(port.get('beta', np.nan)):
            return {'error': 'Benchmark or price data not available', 'portfolio_beta': float('nan')}
        w = df['weight_pct'] / 100
        db = df['downside_beta']
        dbeta = float((w[db.notna()] * db.dropna()).sum() / w[db.notna()].sum()) if db.notna().any() else np.nan
        return {
            'portfolio_beta': _r(port['beta'], 3),
            'weighted_beta': _r(port['beta_weighted'], 3),
            'downside_beta': _r(dbeta, 3),
            'individual_betas': {s: {'beta': _r(r['beta'], 3), 'weight': _r(r['weight_pct'])} for s, r in df.iterrows()},
            'benchmark': self.benchmark_symbol,
            'interpretation': self._interpret_beta(port['beta']),
        }

    @staticmethod
    def _interpret_beta(beta: float) -> str:
        if beta < 0.8:
            return "Low beta — defensive vs market"
        if beta < 1.2:
            return "Neutral beta — moves in line with market"
        if beta < 1.5:
            return "High beta — amplifies market moves"
        return "Very high beta — strongly amplifies market moves"

    @staticmethod
    def _assess_risk_level(expected_move: float) -> str:
        if expected_move < -15:
            return "🔴 Critical"
        if expected_move < -8:
            return "🟠 High"
        if expected_move < -3:
            return "🟡 Moderate"
        if expected_move < 0:
            return "🟢 Low"
        return "🟢 Positive"

    def _historical_windows(self) -> list:
        b = self.benchmark_close
        if len(b) < 30:
            return []
        wins = []
        covid = b.loc['2020-02-19':'2020-03-23']
        if len(covid) > 10 and b.index.min() <= pd.Timestamp('2020-02-20'):
            wins.append(('COVID crash (Feb–Mar 2020)', covid.index[0], covid.index[-1]))
        last1y = b.index.max() - pd.Timedelta(days=365)
        last3y = b.index.max() - pd.Timedelta(days=3 * 365)
        for k, label, since in ((63, 'Worst 3-month fall (3Y)', last3y), (21, 'Worst 1-month fall (3Y)', last3y),
                                (5, 'Worst week (1Y)', last1y)):
            r = b / b.shift(k) - 1
            if since is not None:
                r = r.loc[since:]
            r = r.dropna()
            if r.empty:
                continue
            end = r.idxmin()
            start = b.index[b.index.get_loc(end) - k]
            wins.append((f"{label} ({start:%b %Y})", start, end))
        return wins

    def generate_stress_test_scenarios(self) -> dict:
        beta_data = self.calculate_portfolio_beta()
        if 'error' in beta_data:
            return {'error': beta_data['error']}
        df, port, _ = self._risk_table()
        pb, dbeta = beta_data['portfolio_beta'], beta_data['downside_beta'] or beta_data['portfolio_beta']
        mv = port['market_value'] if np.isfinite(port['market_value']) else np.nan
        names = {-20: 'Severe crash', -10: 'Moderate crash', -5: 'Correction', 5: 'Moderate rally',
                 10: 'Strong rally', 20: 'Bull run'}
        scenarios = {}
        for m, n in names.items():
            exp = m * (dbeta if m < 0 else pb)
            scenarios[n] = {'name': n, 'market_move': m, 'expected_portfolio_move': _r(exp),
                            'beta_move': _r(m * pb), 'rupee_impact': _r(exp / 100 * mv, 0),
                            'risk_level': self._assess_risk_level(exp)}

        # Historical replays with today's weights
        w = df['weight_pct'] / 100
        betas = df['beta'].fillna(1.0)
        closes = self.panels_full['close']
        replays = []
        for label, s0, e0 in self._historical_windows():
            mkt = (self.benchmark_close.loc[e0] / self.benchmark_close.loc[s0] - 1) * 100
            stock_r, covered = {}, 0.0
            for s in df.index:
                c = closes[s].loc[:e0].dropna() if s in closes.columns else pd.Series(dtype=float)
                c0 = c.loc[:s0]
                if len(c0) and (s0 - c0.index[-1]).days <= 5 and c.index[-1] >= e0 - pd.Timedelta(days=5):
                    stock_r[s] = (c.iloc[-1] / c0.iloc[-1] - 1) * 100
                    covered += w[s]
                else:
                    stock_r[s] = betas[s] * mkt
            sr = pd.Series(stock_r)
            pmove = float((w * sr).sum())
            worst = (w * sr).sort_values().head(3)
            replays.append({'name': label, 'start': s0.strftime('%Y-%m-%d'), 'end': e0.strftime('%Y-%m-%d'),
                            'market_move': _r(mkt), 'portfolio_move': _r(pmove), 'coverage': _r(covered * 100, 1),
                            'rupee_impact': _r(pmove / 100 * mv, 0), 'worst': list(worst.index),
                            'risk_level': self._assess_risk_level(pmove)})

        # Loss contributors in a -10% market (downside beta)
        dbs = df['downside_beta'].fillna(df['beta']).fillna(1.0)
        contrib = (w * dbs * -10).sort_values().head(10)
        loss_contrib = [{'symbol': s, 'weight': _r(df.loc[s, 'weight_pct']), 'downside_beta': _r(dbs[s]),
                         'loss_pp': _r(v, 3), 'rupee': _r(v / 100 * mv, 0)} for s, v in contrib.items()]

        rp = portfolio_return_series(self.returns_matrix, self.weights_all.reindex(self.returns_matrix.columns).fillna(0))
        sigma_d = port['vol_ann'] / 100 / np.sqrt(TRADING_DAYS)
        q = np.percentile(rp, 5) if len(rp) > 20 else np.nan
        var = {'param_1d': 1.645 * sigma_d * 100, 'param_10d': 1.645 * sigma_d * np.sqrt(10) * 100,
               'hist_1d': -q * 100 if np.isfinite(q) else np.nan,
               'cvar_1d': -rp[rp <= q].mean() * 100 if np.isfinite(q) else np.nan}
        var = {k: _r(v) for k, v in var.items()}
        var.update({f'{k}_rupee': _r(v / 100 * mv, 0) if v is not None else None for k, v in list(var.items())})
        return {'portfolio_beta': pb, 'downside_beta': dbeta, 'benchmark': beta_data['benchmark'],
                'interpretation': beta_data['interpretation'], 'scenarios': scenarios,
                'historical': replays, 'loss_contributors': loss_contrib, 'var': var, 'market_value': mv}

    # ── Optimisation ──
    def _opt_inputs(self):
        rets = self.returns_matrix
        U = [c for c in rets.columns if rets[c].notna().sum() >= MIN_OBS_OPT]
        mu_hist = rets[U].mean() * TRADING_DAYS
        mu = (1 - MU_SHRINK) * mu_hist + MU_SHRINK * mu_hist.mean()
        S = self.cov_daily.loc[U, U].values * TRADING_DAYS
        return U, mu.values, S

    def _stats(self, w, mu, S, U, betas):
        w = np.asarray(w, float)
        ret = float(w @ mu)
        sig, rc = risk_contributions(w, S)
        b = betas.reindex(U).fillna(1.0).values
        top5 = float(np.sort(rc)[::-1][:5].sum() / sig * 100) if sig > 0 else np.nan
        return {'expected_return': _r(ret * 100), 'volatility': _r(sig * 100), 'sharpe_ratio': _r((ret - self.rf) / sig) if sig > 0 else None,
                'beta': _r(float(w @ b)), 'max_weight': _r(w.max() * 100), 'names': int((w > 0.005).sum()),
                'top5_risk_pct': _r(top5, 1)}

    def optimize_portfolio_weights(self) -> dict:
        """Max-Sharpe and Min-Variance (long-only, cap per name) on shrunk inputs."""
        if self._opt is not None:
            return self._opt
        U, mu, S = self._opt_inputs()
        if len(U) < 2:
            self._opt = {'success': False}
            return self._opt
        df, _, _ = self._risk_table()
        betas = df['beta'] if not df.empty else pd.Series(dtype=float)
        try:
            w_ms, ok1 = max_sharpe_weights(mu, S, self.rf, self.max_weight)
            w_mv, ok2 = min_variance_weights(S, self.max_weight)
        except Exception as e:
            print(f"Optimization error: {e}")
            self._opt = {'success': False}
            return self._opt
        vol = np.sqrt(np.diag(S))
        w_iv = (1 / vol) / (1 / vol).sum()
        w_cur = self.weights_all.reindex(U).fillna(0).values
        w_cur = w_cur / w_cur.sum() if w_cur.sum() > 0 else np.full(len(U), 1 / len(U))
        w_eq = np.full(len(U), 1 / len(U))
        risk = self.calculate_risk_metrics()
        mom = pd.Series({s: risk.get(s, {}).get('momentum_12_1', np.nan) for s in U})
        winners = mom[mom >= mom.median()].dropna().index if mom.notna().sum() >= 4 else pd.Index(U)
        w_mom = pd.Series(0.0, index=U)
        w_mom[winners] = (1 / pd.Series(vol, index=U)[winners])
        w_mom = (w_mom / w_mom.sum()).values
        w_blend = (w_ms + w_mv + w_iv) / 3
        strategies = {'current': w_cur, 'blended': w_blend, 'max_sharpe': w_ms, 'min_variance': w_mv,
                      'inverse_vol': w_iv, 'momentum_12_1': w_mom, 'equal_weight': w_eq}
        self._opt = {
            'success': ok1 or ok2, 'universe': U,
            'excluded': [s for s in self.weights_all.index if s not in U],
            'weights': {k: pd.Series(v, index=U) for k, v in strategies.items()},
            'stats': {k: self._stats(v, mu, S, U, betas) for k, v in strategies.items()},
            'optimal_weights': {s: _r(v * 100) for s, v in zip(U, w_ms)},
            'mu_shrink': MU_SHRINK, 'cap': max(self.max_weight, 1 / len(U)),
        }
        st = self._opt['stats']['max_sharpe']
        self._opt.update({'expected_return': st['expected_return'], 'volatility': st['volatility'],
                          'sharpe_ratio': st['sharpe_ratio']})
        return self._opt

    def generate_allocation_strategies(self) -> dict:
        opt = self.optimize_portfolio_weights()
        if not opt.get('weights'):
            return {}
        return {k: {s: _r(v * 100) for s, v in w.items()} for k, w in opt['weights'].items()}

    def _high_corr_pairs(self, threshold=0.7, limit=40):
        c = self.returns_matrix.corr(min_periods=MIN_OBS_OPT)
        if c.empty:
            return []
        a = c.values
        iu = np.triu_indices_from(a, k=1)
        vals = a[iu]
        ok = np.isfinite(vals) & (np.abs(vals) >= threshold)
        idx = np.argsort(-np.abs(vals[ok]))[:limit]
        cols = c.columns
        i, j, v = iu[0][ok][idx], iu[1][ok][idx], vals[ok][idx]
        return [{'stock1': cols[x], 'stock2': cols[y], 'correlation': _r(z)} for x, y, z in zip(i, j, v)]

    def generate_rebalancing_suggestions(self) -> dict:
        """Per-symbol target (Blended) vs current with tags: overweight/underweight/high-risk..."""
        if self._reb is not None:
            return self._reb
        opt = self.optimize_portfolio_weights()
        risk = self.calculate_risk_metrics()
        pairs = self._high_corr_pairs()
        in_pair = {p['stock1'] for p in pairs} | {p['stock2'] for p in pairs}
        target = opt.get('weights', {}).get('blended', pd.Series(dtype=float)) * 100
        rows, reduce, increase, hold = [], [], [], []
        for s, m in risk.items():
            cur = m['current_allocation']
            tgt = target.get(s, np.nan)
            delta = tgt - cur if np.isfinite(tgt) else np.nan
            tags = []
            if np.isfinite(delta) and delta < -1.0:
                tags.append('overweight')
            if np.isfinite(delta) and delta > 0.5:
                tags.append('underweight')
            if (m['risk_to_weight'] or 0) >= 1.5 and m['risk_contrib_pct'] >= 0.5:
                tags.append('high-risk')
            if m['sharpe_ratio'] is not None and np.isfinite(m['sharpe_ratio']) and m['sharpe_ratio'] < 0:
                tags.append('neg-sharpe')
            if np.isfinite(m['beta']) and m['beta'] >= 1.3:
                tags.append('high-beta')
            if s in in_pair:
                tags.append('high-corr')
            row = {'symbol': s, 'current_allocation': _r(cur), 'target': _r(tgt), 'delta': _r(delta), 'tags': tags}
            rows.append(row)
            (reduce if 'overweight' in tags else increase if 'underweight' in tags else hold).append(row)
        self._reb = {'rows': rows, 'reduce_positions': reduce, 'increase_positions': increase,
                     'hold_positions': hold, 'diversification_opportunities': pairs}
        return self._reb

    # ── Report ──
    def generate_report(self, output_dir: str = 'reports') -> str:
        """Generate the optimisation report; returns the filename."""
        print("🔧 Generating Portfolio Optimization Report...")
        data = {
            'risk_metrics': self.calculate_risk_metrics(),
            'optimization': self.optimize_portfolio_weights(),
            'rebalancing': self.generate_rebalancing_suggestions(),
            'stress_test': self.generate_stress_test_scenarios(),
            'generation_time': datetime.now().strftime("%Y-%m-%d %H:%M"),
        }
        html = self.create_html_report(data)
        os.makedirs(output_dir, exist_ok=True)
        filename = os.path.join(output_dir, f"portfolio_optimization_report_{datetime.now().strftime('%Y%m%d')}.html")
        with open(filename, 'w', encoding='utf-8') as fh:
            fh.write(html)
        print(f"✅ Portfolio Optimization Report saved: {filename}")
        return filename

    @staticmethod
    def _tags_html(tags):
        return ''.join(tag_pill(OPT_TAGS[t][0], OPT_TAGS[t][1]) for t in tags if t in OPT_TAGS)

    @staticmethod
    def _f(v, suf='%', dec=2):
        return f"{v:.{dec}f}{suf}" if v is not None and np.isfinite(v) else '—'

    def create_html_report(self, data: dict) -> str:
        _, port, _ = self._risk_table()
        risk, opt, st = data['risk_metrics'], data['optimization'], data['stress_test']
        nav = get_nav_bar('Portfolio Optimization')
        f = self._f
        if not risk:
            body = "<div class='section'><p>No portfolio price data available for analysis.</p></div>"
        else:
            pairs = data['rebalancing']['diversification_opportunities']
            avg_corr = self._avg_corr()
            cur, bl = opt.get('stats', {}).get('current', {}), opt.get('stats', {}).get('blended', {})
            ten = next((s for s in st.get('scenarios', {}).values() if s['market_move'] == -10), None) if 'error' not in st else None
            kpis = render_kpis([
                ('Portfolio vol (ann.)', f(port['vol_ann']), f"shrunk Σ · realised {f(port['vol_realized'])}", '#d29922', '?tab=opt:risk-beta'),
                (f'Beta vs {self.benchmark_name}', f(port['beta'], '', 2),
                 f"downside β {f(st.get('downside_beta'), '', 2)}" if 'error' not in st else 'n/a', '#a371f7', '?tab=opt:stress-tests'),
                ('Max drawdown 1Y', f(port['max_drawdown']), f"current {f(port['current_drawdown'])}", '#f85149'),
                ('Top risk contributors', ', '.join(port['top_risk'][:3]), f"top 5 = {f(port['top5_risk_pct'], '%', 1)} of risk", '#f0883e', '?tab=opt:risk-beta'),
                ('Diversification ratio', f(port['diversification_ratio'], '', 2), f"avg pair ρ {f(avg_corr, '', 2)} · {len(pairs)} pairs ≥0.7", '#58a6ff', '?tab=opt:correlation'),
                ('Sharpe: current → target', f"{f(cur.get('sharpe_ratio'), '', 2)} → {f(bl.get('sharpe_ratio'), '', 2)}", f"blended target · vol {f(bl.get('volatility'))} · rf {self.rf*100:.1f}%", '#3fb950', '?tab=opt:optimal-weights'),
                (f'{self.benchmark_name} −10%', f(ten['expected_portfolio_move']) if ten else '—',
                 f"≈ ₹{ten['rupee_impact']/1e5:,.1f} L" if ten and ten['rupee_impact'] is not None else '', '#ff7b72', '?tab=opt:stress-tests'),
            ])
            tabs = render_tabs('opt', [
                ('Summary', self._summary_tab(data, port)),
                ('Correlation', self._corr_tab(pairs, avg_corr), len(pairs), '#f0883e'),
                ('Risk/Beta', self._risk_tab(risk)),
                ('Stress tests', self._stress_tab(st), None, '#f85149'),
                ('Optimal weights', self._weights_tab(data), len(data['rebalancing']['reduce_positions']), '#3fb950'),
                ('Guide', self._guide_tab()),
            ])
            body = kpis + tabs
        return f"""<!DOCTYPE html>
<html lang="en">
<head>
<meta charset="UTF-8">
<meta name="viewport" content="width=device-width, initial-scale=1.0">
<title>Portfolio Optimization &amp; Risk Management</title>
<script src="{PLOTLY_CDN}"></script>
<style>{get_base_css()}</style>
<script>{get_sortable_table_js()}</script>
</head>
<body>
{nav}
<div class="container">
<h1>📊 Portfolio Optimization &amp; Risk Management</h1>
<p class="subtitle">Current market-value weights · 1Y daily data · benchmark {html_escape(self.benchmark_name)} · generated {data['generation_time']}</p>
{body}
<div class="footer">Portfolio Optimization Report &bull; Generated by Portfolio Analysis System</div>
</div>
</body>
</html>"""

    def _avg_corr(self):
        c = self.correlation_matrix.values
        if c.size == 0:
            return np.nan
        v = c[np.triu_indices_from(c, k=1)]
        v = v[np.isfinite(v)]
        return float(v.mean()) if v.size else np.nan

    def _strategy_table(self, opt):
        labels = {'current': 'Current portfolio', 'blended': 'Blended target ★', 'max_sharpe': 'Max Sharpe',
                  'min_variance': 'Min Variance', 'inverse_vol': 'Inverse Vol', 'momentum_12_1': 'Momentum 12-1',
                  'equal_weight': 'Equal weight'}
        rows = []
        for k, lab in labels.items():
            s = opt['stats'].get(k)
            if not s:
                continue
            rows.append([lab, _cell(s['expected_return']), _cell(s['volatility'], good_if_positive=None),
                         _cell(s['sharpe_ratio'], suffix=''), _cell(s['beta'], suffix='', thresholds=(1.3, 1.0)),
                         _cell(s['max_weight'], good_if_positive=None), s['names'],
                         _cell(s['top5_risk_pct'], dec=1, good_if_positive=None)])
        return render_table(['Strategy', 'Exp. return*', 'Volatility', 'Sharpe', 'Beta', 'Max weight', 'Names >0.5%',
                             'Top-5 risk share'], rows, table_id='tbl-strat', sort_hint=False)

    def _summary_tab(self, data, port):
        opt, reb, st = data['optimization'], data['rebalancing'], data['stress_test']
        f = self._f
        parts = []
        if opt.get('stats'):
            parts.append("<div class='section'><h3>Strategy comparison (same shrunk μ and Σ)</h3>" + self._strategy_table(opt) +
                         f"<p class='sort-hint'>*Expected return = 1Y mean return shrunk {int(MU_SHRINK*100)}% toward the "
                         "cross-sectional mean — a weak signal; trust volatility/beta/risk-share more than return.</p></div>")
            # strategies on a risk/return map
            tr = [dict(type='scatter', mode='markers+text', x=[s['volatility'] for s in opt['stats'].values()],
                       y=[s['expected_return'] for s in opt['stats'].values()], text=list(opt['stats'].keys()),
                       textposition='top center', marker=dict(size=12, color='#58a6ff'),
                       hovertemplate='%{text}<br>Vol %{x:.2f}%<br>Exp. ret %{y:.2f}%<extra></extra>')]
            parts.append(plotly_div('opt-strat-map', tr, dark_layout(360, title=dict(text='Strategies: volatility vs expected return', font=dict(size=14)),
                                                                     xaxis=dict(title='Volatility %'), yaxis=dict(title='Expected return %'))))
        tips = []
        red = sorted(reb['reduce_positions'], key=lambda r: r['delta'] or 0)[:6]
        add = sorted(reb['increase_positions'], key=lambda r: -(r['delta'] or 0))[:6]
        if red:
            tips.append('<b>Trim toward target:</b> ' + ', '.join(f"{symbol_link(r['symbol'])} ({r['delta']:+.1f} pp)" for r in red))
        if add:
            tips.append('<b>Add toward target:</b> ' + ', '.join(f"{symbol_link(r['symbol'])} ({r['delta']:+.1f} pp)" for r in add))
        if 'error' not in st and st.get('historical'):
            h = min(st['historical'], key=lambda x: x['portfolio_move'] or 0)
            tips.append(f"<b>Worst historical replay:</b> {html_escape(h['name'])} — market {f(h['market_move'])}, current portfolio {f(h['portfolio_move'])}.")
        tips.append(f"<b>Risk concentration:</b> top 5 contributors = {f(port['top5_risk_pct'], '%', 1)} of risk on {f(port['top5_weight_pct'], '%', 1)} of capital.")
        if opt.get('excluded'):
            tips.append(f"{len(opt['excluded'])} holdings with &lt;{MIN_OBS_OPT} days of data excluded from optimisation (kept at current weight in practice).")
        parts.insert(0, "<div class='section'><h3>Actionable insights</h3><ul style='padding-left:20px'>" +
                     ''.join(f'<li>{t}</li>' for t in tips) + '</ul></div>')
        return ''.join(parts)

    def _corr_tab(self, pairs, avg_corr):
        w = self.weights_all.reindex(self.correlation_matrix.columns).fillna(0)
        top = w.sort_values(ascending=False).index[:30].tolist()
        c = self.correlation_matrix.loc[top, top]
        heat = [dict(type='heatmap', z=[_rl(r) for r in c.values], x=top, y=top, zmin=-1, zmax=1, zmid=0,
                     colorscale=[[0, '#1f6feb'], [0.5, '#0d1117'], [0.75, '#d29922'], [1, '#f85149']],
                     hovertemplate='%{x} vs %{y}<br>ρ = %{z:.2f}<extra></extra>', colorbar=dict(title='ρ'))]
        layout = dark_layout(640, title=dict(text=f'Correlation of top {len(top)} holdings by weight (1Y daily)', font=dict(size=14)),
                             xaxis=dict(tickangle=-60, tickfont=dict(size=9), showspikes=False),
                             yaxis=dict(autorange='reversed', tickfont=dict(size=9), showspikes=False), margin=dict(l=110, b=110))
        rows = [[{'text': symbol_link(p['stock1']), 'html': True}, {'text': symbol_link(p['stock2']), 'html': True},
                 _cell(p['correlation'], suffix='', thresholds=(0.85, 0.7))] for p in pairs]
        note = (f"<div class='methodology'>Average pairwise correlation ρ̄ = {self._f(avg_corr, '', 2)}. Pairs with ρ ≥ 0.7 "
                "behave like one position — size them together or keep the stronger one.</div>")
        table = render_table(['Stock 1', 'Stock 2', 'ρ (1Y)'], rows, table_id='tbl-pairs') if rows else '<p>No pairs with ρ ≥ 0.7.</p>'
        return plotly_div('corr-heatmap', heat, layout) + note + "<h3>Highly correlated pairs</h3>" + table

    def _risk_tab(self, risk):
        reb_tags = {r['symbol']: r['tags'] for r in self.generate_rebalancing_suggestions()['rows']}
        syms = sorted(risk, key=lambda s: -(risk[s]['risk_contrib_pct'] or 0))
        top_w = set(sorted(risk, key=lambda s: -risk[s]['current_allocation'])[:15])
        sc = [dict(type='scatter', mode='markers+text',
                   x=[_r(risk[s]['volatility'], 1) for s in syms], y=[_r(risk[s]['return_1y'], 1) for s in syms],
                   text=[s if s in top_w else '' for s in syms], customdata=syms, textposition='top center',
                   textfont=dict(size=9),
                   marker=dict(size=[max(6, min(30, risk[s]['current_allocation'] * 6)) for s in syms],
                               color=[_r(risk[s]['beta']) for s in syms], colorscale='Turbo', cmin=0, cmax=2,
                               showscale=True, colorbar=dict(title='β'), line=dict(width=0.5, color='#30363d')),
                   hovertemplate='%{customdata}<br>Vol %{x:.1f}%<br>1Y %{y:.1f}%<br>β %{marker.color:.2f}<extra></extra>')]
        chart = plotly_div('risk-scatter', sc, dark_layout(460, title=dict(text='1Y return vs volatility (size = weight, colour = beta)', font=dict(size=14)),
                                                          xaxis=dict(title='Volatility 1Y %'), yaxis=dict(title='Return 1Y %')))
        cols = ['Symbol', 'Weight', 'Risk Contrib', '1Y Ret', 'Mom 12-1', 'Vol 1Y', 'Max DD', 'VaR95 1d', 'CVaR95 1d',
                'Sharpe', 'Sortino', 'Beta', 'Down β', 'P&L', 'Tags']
        rows, attrs = [], []
        for s in syms:
            m = risk[s]
            t = reb_tags.get(s, [])
            rows.append([{'text': symbol_link(s), 'html': True}, _cell(m['current_allocation'], good_if_positive=None),
                         _cell(m['risk_contrib_pct'], good_if_positive=None), _cell(m['return_1y'], dec=1), _cell(m['momentum_12_1'], dec=1),
                         _cell(m['volatility'], dec=1, thresholds=(50, 35)), _cell(m['max_drawdown'], dec=1),
                         _cell(m['var_95']), _cell(m['cvar_95']), _cell(m['sharpe_ratio'], suffix=''), _cell(m['sortino_ratio'], suffix=''),
                         _cell(m['beta'], suffix='', thresholds=(1.3, 1.0)), _cell(m['downside_beta'], suffix='', thresholds=(1.3, 1.0)),
                         _cell(m['current_return'], dec=1), {'text': self._tags_html(t), 'html': True}])
            attrs.append({'data-tags': ' '.join(t), 'data-sym': s})
        return chart + self._filter_bar(reb_tags, 'tbl-risk') + render_table(cols, rows, table_id='tbl-risk', row_attrs=attrs)

    def _filter_bar(self, tags_by_sym, target):
        counts = {k: sum(k in t for t in tags_by_sym.values()) for k in OPT_TAGS}
        return render_filter_bar(target, [('Tags', [(k, v[0], counts[k], v[1]) for k, v in OPT_TAGS.items() if counts[k]])])

    def _stress_tab(self, st):
        if 'error' in st:
            return f"<p>⚠️ Stress test unavailable: {html_escape(st['error'])}</p>"
        f = self._f
        sc = list(st['scenarios'].values())
        hist = st['historical']
        x = [s['name'] for s in sc] + [h['name'] for h in hist]
        traces = [dict(type='bar', name=f"{self.benchmark_name}", x=x, y=[s['market_move'] for s in sc] + [h['market_move'] for h in hist],
                       marker=dict(color='#8b949e')),
                  dict(type='bar', name='Your portfolio', x=x, y=[s['expected_portfolio_move'] for s in sc] + [h['portfolio_move'] for h in hist],
                       marker=dict(color=['#f85149' if (v or 0) < 0 else '#3fb950' for v in
                                          [s['expected_portfolio_move'] for s in sc] + [h['portfolio_move'] for h in hist]]))]
        chart = plotly_div('stress-chart', traces, dark_layout(420, barmode='group', title=dict(
            text=f"Stress tests — β {f(st['portfolio_beta'], '', 2)}, downside β {f(st['downside_beta'], '', 2)}", font=dict(size=14)),
            yaxis=dict(title='Move %'), xaxis=dict(tickangle=-20), legend=dict(orientation='h', y=1.1, x=0)))
        rup = lambda v: f"₹{v/1e5:,.1f} L" if v is not None else '—'
        rows = [[s['name'], _cell(s['market_move'], dec=1, plus=True), _cell(s['expected_portfolio_move'], dec=1, plus=True),
                 _cell(s['beta_move'], dec=1, plus=True), rup(s['rupee_impact']), s['risk_level']] for s in sc]
        t1 = render_table(['Scenario', 'Market', 'Portfolio (β / downside β)', 'Portfolio (β only)', '₹ impact', 'Risk'], rows,
                          table_id='tbl-stress', sort_hint=False)
        hrows = [[h['name'], f"{h['start']} → {h['end']}", _cell(h['market_move'], dec=1, plus=True),
                  _cell(h['portfolio_move'], dec=1, plus=True), rup(h['rupee_impact']), _cell(h['coverage'], dec=0, good_if_positive=None),
                  {'text': ', '.join(symbol_link(s) for s in h['worst']), 'html': True}, h['risk_level']] for h in hist]
        t2 = (render_table(['Historical replay', 'Window', 'Market', 'Portfolio', '₹ impact', 'Data coverage', 'Worst contributors', 'Risk'],
                           hrows, table_id='tbl-hist', sort_hint=False) if hrows else '<p>No benchmark history for replays.</p>')
        lrows = [[{'text': symbol_link(l['symbol']), 'html': True}, _cell(l['weight'], good_if_positive=None),
                  _cell(l['downside_beta'], suffix=''), _cell(l['loss_pp'], suffix=' pp', dec=3), rup(l['rupee'])] for l in st['loss_contributors']]
        t3 = render_table(['Symbol', 'Weight', 'Downside β', 'Loss contribution', '₹'], lrows, table_id='tbl-loss', sort_hint=False)
        v = st['var']
        var_html = render_kpis([
            ('VaR 95% 1-day (param.)', f(v['param_1d']), rup(v.get('param_1d_rupee')), '#d29922'),
            ('VaR 95% 10-day (param.)', f(v['param_10d']), rup(v.get('param_10d_rupee')), '#f0883e'),
            ('VaR 95% 1-day (hist.)', f(v['hist_1d']), rup(v.get('hist_1d_rupee')), '#d29922'),
            ('CVaR 95% 1-day (hist.)', f(v['cvar_1d']), rup(v.get('cvar_1d_rupee')), '#f85149'),
        ])
        return (chart + var_html + "<h3>Beta scenarios</h3>" + t1 +
                "<h3>Historical replays (today's weights)</h3>" + t2 +
                f"<h3>Who loses most if {html_escape(self.benchmark_name)} falls 10%</h3>" + t3 +
                "<div class='methodology'>Falls use downside β (measured on weeks the index fell) — typically larger than β, so losses "
                "are not understated. Replays apply each stock's actual move in the window; stocks without data then use β × market move.</div>")

    def _weights_tab(self, data):
        opt, reb = data['optimization'], data['rebalancing']
        if not opt.get('weights'):
            return "<p>⚠️ Optimisation could not be completed (insufficient overlapping history).</p>"
        W = opt['weights']
        rows, attrs = [], []
        tags = {r['symbol']: r for r in reb['rows']}
        order = sorted(tags, key=lambda s: tags[s]['delta'] if tags[s]['delta'] is not None else 0)
        for s in order:
            r = tags[s]

            def wv(k):
                return W[k].get(s, np.nan) * 100 if s in W[k].index else np.nan
            rows.append([{'text': symbol_link(s), 'html': True}, _cell(r['current_allocation'], good_if_positive=None),
                         _cell(r['target'], good_if_positive=None), _cell(r['delta'], plus=True),
                         _cell(wv('max_sharpe'), good_if_positive=None), _cell(wv('min_variance'), good_if_positive=None),
                         _cell(wv('inverse_vol'), good_if_positive=None), _cell(wv('momentum_12_1'), good_if_positive=None),
                         {'text': self._tags_html(r['tags']), 'html': True}])
            attrs.append({'data-tags': ' '.join(r['tags']), 'data-sym': s})
        note = (f"<div class='methodology'>Long-only, max {opt['cap']*100:.0f}% per name, fully invested. Σ = 1Y shrunk covariance "
                f"(intensity {self.shrinkage:.2f}); μ shrunk {int(MU_SHRINK*100)}% to the mean. <b>Blended target</b> = ⅓ Max-Sharpe + ⅓ Min-Var + "
                "⅓ Inverse-Vol — averages out estimation error. Overweight = current exceeds target by &gt;1 pp; Underweight = target exceeds current by &gt;0.5 pp. "
                "Move gradually (e.g. ⅓ of the gap per month) and respect tax/stop-loss rules; see the Rebalance report for share counts.</div>")
        return (note + self._filter_bar({r['symbol']: r['tags'] for r in reb['rows']}, 'tbl-weights') +
                render_table(['Symbol', 'Current', 'Target ★', 'Δ pp', 'Max Sharpe', 'Min Var', 'Inv Vol', 'Mom 12-1', 'Tags'],
                             rows, table_id='tbl-weights', row_attrs=attrs))

    def _guide_tab(self):
        return get_how_it_works('How This Report Works', [
            ('Weights', 'Current market value (CMP × quantity), normalised. All statistics describe the portfolio you hold today.'),
            ('Covariance', f'Last {TRADING_DAYS} trading days; pairwise sample covariance shrunk toward a constant-correlation target (Ledoit-Wolf style) and repaired to PSD. Annualised ×252.'),
            ('Sharpe / Sortino', f'(annual mean − {self.rf*100:.1f}% rf) / annual vol; Sortino uses downside deviation √mean(min(r−rf,0)²).'),
            ('Beta / Downside β', f'Weekly returns, last 52 weeks vs {self.benchmark_name}; downside β only uses weeks the index fell.'),
            ('Risk contribution', 'w·(Σw)/σ<sub>p</sub> — each name\'s share of portfolio volatility. Risk/Weight &gt;1.5x = more risk than capital share.'),
            ('Stress tests', 'β-scenarios, historical replays (COVID crash, worst 3-month/1-month/1-week of the benchmark) with today\'s weights, parametric & historical VaR/CVaR.'),
            ('Optimisation', 'Max-Sharpe and Min-Variance (SLSQP), plus Inverse-Vol, Momentum 12-1 (top half by 12-1 return, inverse-vol weighted) and Equal weight. Use the Blended target as a direction, not an exact allocation.'),
            ('No look-ahead', 'All inputs use data up to the latest close; historical replays are scenario analysis, not backtests.'),
        ])


if __name__ == "__main__":
    print("Portfolio Optimizer module loaded successfully!")
