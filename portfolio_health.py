#!/usr/bin/env python3
"""
Portfolio Health Dashboard
==========================
Capital-weighted, forward-looking health overview of the whole portfolio.

Weights are current market-value weights (``Weight_%``, falling back to
``Percentage_Allocation``). Each holding gets a traffic light driven by trend
state and its trailing stop — not by backward-looking ratios alone:

    RED    Stage 4, or price below its chandelier stop while in Stage 3
    GREEN  Stage 2, stop intact and composite score ≥ 60
    YELLOW everything else

Breadth/exposure metrics: capital by Minervini stage, capital by weekly RRG
quadrant (vs NIFTY 500), capital below its stop, capital in fresh breakdowns,
% of holdings above SMA 50/200, and concentration (HHI, effective N, top-10,
largest sector).

Output: portfolio_health_YYYYMMDD.html
"""

import os
from datetime import date, datetime
from typing import Dict

import numpy as np
import pandas as pd

from config_manager import get_config
from report_style import (
    get_base_css, get_sortable_table_js, get_nav_bar, get_how_it_works, render_table,
    render_tabs, render_filter_bar, render_kpis, symbol_link, base_symbol, tag_pill, html_escape,
)

LIGHT_COLOR = {'green': '#3fb950', 'yellow': '#d29922', 'red': '#f85149'}
STAGE_COLOR = {1: '#8b949e', 2: '#3fb950', 3: '#d29922', 4: '#f85149'}
QUAD_COLOR = {'Leading': '#3fb950', 'Improving': '#58a6ff', 'Weakening': '#d29922', 'Lagging': '#f85149'}


def _num(v, default=0.0) -> float:
    try:
        return default if v is None or pd.isna(v) else float(v)
    except (TypeError, ValueError):
        return default


def traffic_light(row) -> str:
    stage = int(_num(row.get('Stage'), 0))
    rts = row.get('Risk_To_Stop_%')
    stop_ok = True if rts is None or pd.isna(rts) else float(rts) > 0
    score = _num(row.get('Composite_Score'), 50)
    if stage == 4 or (stage == 3 and not stop_ok):
        return 'red'
    if stage == 2 and stop_ok and score >= 60:
        return 'green'
    return 'yellow'


class PortfolioHealthDashboard:
    """Generate a portfolio health dashboard report."""

    def __init__(self, comprehensive_dataset: pd.DataFrame):
        self.dataset = comprehensive_dataset  # read-only reference
        self.config = get_config()
        self.reports_dir = self.config.get_setting("system_settings.reports_directory", "reports")

    def generate_report(self) -> str:
        """Generate portfolio_health_YYYYMMDD.html and return its path."""
        if self.dataset is None or self.dataset.empty:
            print("⚠️  No data for health dashboard")
            return ""
        html = self._build_html(self._compute_health_metrics())
        os.makedirs(self.reports_dir, exist_ok=True)
        filepath = os.path.join(self.reports_dir, f"portfolio_health_{date.today().strftime('%Y%m%d')}.html")
        with open(filepath, 'w', encoding='utf-8') as f:
            f.write(html)
        print(f"✅ Portfolio health dashboard saved: {filepath}")
        return filepath

    # ------------------------------------------------------------------
    def _weights(self) -> pd.Series:
        df = self.dataset
        col = 'Weight_%' if 'Weight_%' in df.columns else 'Percentage_Allocation'
        w = pd.to_numeric(df[col], errors='coerce').fillna(0) if col in df.columns else pd.Series(1.0, index=df.index)
        tot = w.sum()
        return w / tot * 100 if tot > 0 else pd.Series(100.0 / len(df), index=df.index)

    def _compute_health_metrics(self) -> Dict:
        df = self.dataset
        w = self._weights()
        n = len(df)
        m: Dict = {'total_stocks': n}
        col = lambda c, d=np.nan: pd.to_numeric(df[c], errors='coerce') if c in df.columns else pd.Series(d, index=df.index)

        score = col('Composite_Score', 50).fillna(50)
        m['health_score'] = round(float((score * w).sum() / 100), 1)
        m['signal_dist'] = df['Signal'].value_counts().to_dict() if 'Signal' in df.columns else {}

        stage = col('Stage', 0).fillna(0).astype(int)
        m['stage_weight'] = {k: round(float(w[stage == k].sum()), 1) for k in (1, 2, 3, 4)}
        m['stage_count'] = {k: int((stage == k).sum()) for k in (1, 2, 3, 4)}
        quad = df['RRG_Quadrant'].fillna('—') if 'RRG_Quadrant' in df.columns else pd.Series('—', index=df.index)
        m['rrg_weight'] = {q: round(float(w[quad == q].sum()), 1) for q in QUAD_COLOR}
        rts = col('Risk_To_Stop_%')
        m['below_stop_weight'] = round(float(w[rts <= 0].sum()), 1)
        m['avg_risk_to_stop'] = round(float((rts.clip(lower=0).fillna(0) * w).sum() / 100), 1)
        fresh = (df['Stage_Change'].fillna('').astype(str) != '') if 'Stage_Change' in df.columns else pd.Series(False, index=df.index)
        m['fresh_break_weight'] = round(float(w[fresh & stage.isin([3, 4])].sum()), 1)

        cmp_ = col('CMP')
        m['pct_above_sma50'] = round(float((cmp_ > col('SMA50')).mean() * 100), 1)
        m['pct_above_sma200'] = round(float((cmp_ > col('SMA200')).mean() * 100), 1)
        m['pct_above_wema21'] = round(float((cmp_ > col('WEMA21')).mean() * 100), 1)
        m['pct_positive_rs'] = round(float((col('RS') > 0).mean() * 100), 1)

        frac = w / 100
        hhi = float((frac ** 2).sum())
        m['hhi'] = round(hhi * 10000)
        m['effective_n'] = round(1 / hhi, 1) if hhi > 0 else n
        m['top10_weight'] = round(float(w.nlargest(10).sum()), 1)
        m['max_weight'] = round(float(w.max()), 2)
        m['max_vs_ew'] = round(float(w.max() / (100 / n)), 1) if n else 0
        if 'Industry' in df.columns:
            sec = w.groupby(df['Industry'].fillna('Unclassified')).sum().sort_values(ascending=False)
            m['top_sector'] = (str(sec.index[0]), round(float(sec.iloc[0]), 1)) if len(sec) else ('—', 0)
        else:
            m['top_sector'] = ('—', 0)
        # Concentration is judged relative to equal weight and effective breadth, not absolute % (scales with N).
        m['concentration_risk'] = ('High' if m['max_vs_ew'] > 5 or m['effective_n'] < n * 0.3 or m['top_sector'][1] > 35
                                   else 'Medium' if m['max_vs_ew'] > 3 or m['effective_n'] < n * 0.5 or m['top_sector'][1] > 25
                                   else 'Low')

        traffic = []
        for (idx, row), wt in zip(df.iterrows(), w):
            traffic.append({
                'symbol': row.get('Symbol', '?'), 'light': traffic_light(row), 'weight': float(wt),
                'score': _num(row.get('Composite_Score'), 50), 'signal': row.get('Signal', '—') or '—',
                'stage': int(_num(row.get('Stage'), 0)), 'rrg': row.get('RRG_Quadrant', '—') or '—',
                'rts': row.get('Risk_To_Stop_%'), 'pl_pct': row.get('Profit_Loss_Pct'),
                'chg': str(row.get('Stage_Change', '') or ''), 'industry': row.get('Industry', '') or '',
                'verdict': row.get('Signal_Verdict', '') or '',
            })
        order = {'red': 0, 'yellow': 1, 'green': 2}
        m['traffic'] = sorted(traffic, key=lambda t: (order[t['light']], -t['weight']))
        for c in ('green', 'yellow', 'red'):
            m[f'{c}_count'] = sum(1 for t in traffic if t['light'] == c)
            m[f'{c}_weight'] = round(sum(t['weight'] for t in traffic if t['light'] == c), 1)
        # Back-compat keys
        m['top3_alloc'] = round(float(w.nlargest(3).sum()), 1)
        m['max_alloc'] = m['max_weight']
        m['neg_sharpe_count'] = int((col('Sharpe_Ratio') < 0).sum())
        m['high_drawdown_count'] = int((col('52wHCh%') < -30).sum())
        m['avg_sortino'] = round(float(col('Sortino_Ratio').mean()), 2) if 'Sortino_Ratio' in df.columns else 0
        m['issues'] = self._issues(m)
        return m

    @staticmethod
    def _issues(m: Dict):
        out = []
        if m['stage_weight'].get(4, 0) >= 25:
            out.append(f"{m['stage_weight'][4]:.0f}% of capital is in Stage 4 downtrends — work the exit backlog (Rebalance → Exit, P1 first).")
        if m['below_stop_weight'] >= 25:
            out.append(f"{m['below_stop_weight']:.0f}% of capital trades below its chandelier stop — stops are not being honoured.")
        if m['fresh_break_weight'] >= 5:
            out.append(f"{m['fresh_break_weight']:.0f}% of capital broke down (new Stage 3/4) in the last month.")
        if m['rrg_weight'].get('Lagging', 0) >= 40:
            out.append(f"{m['rrg_weight']['Lagging']:.0f}% of capital is RRG-Lagging vs NIFTY 500 — portfolio is losing relative strength.")
        if m['concentration_risk'] != 'Low':
            out.append(f"Concentration {m['concentration_risk']}: largest {m['max_weight']:.1f}% ({m['max_vs_ew']}× EW), top sector {m['top_sector'][0]} {m['top_sector'][1]:.0f}%.")
        if m['effective_n'] > 60:
            out.append(f"Over-diversified: effective N ≈ {m['effective_n']:.0f}. Many tiny positions dilute winners — consolidate into Stage 2 leaders.")
        return out or ['No major portfolio-level issues detected.']

    # ------------------------------------------------------------------
    @staticmethod
    def _stack_bar(parts) -> str:
        segs = ''.join(f"<div title='{html_escape(lbl)}: {v:.1f}%' style='width:{max(v, 0):.2f}%;background:{c}'></div>"
                       for lbl, v, c in parts if v > 0)
        legend = ' '.join(f"<span style='color:{c}'>■</span> {html_escape(lbl)} <b>{v:.1f}%</b>" for lbl, v, c in parts)
        return f"<div class='sbar'>{segs}</div><div class='sleg'>{legend}</div>"

    def _build_html(self, m: Dict) -> str:
        ts = datetime.now().strftime('%Y-%m-%d %H:%M')
        hs = m['health_score']
        hc = '#3fb950' if hs >= 60 else '#d29922' if hs >= 40 else '#f85149'
        kpis = render_kpis([
            ('Health score', f"{hs:.0f}", 'capital-weighted composite', hc),
            ('Red / capital', f"{m['red_count']}", f"{m['red_weight']:.1f}% of capital", '#f85149', '?tab=health:traffic-lights'),
            ('Stage 4 capital', f"{m['stage_weight'].get(4, 0):.0f}%", f"{m['stage_count'].get(4, 0)} holdings", '#f85149'),
            ('Below stop', f"{m['below_stop_weight']:.0f}%", 'capital under chandelier stop', '#d29922'),
            ('RRG Leading+Improving', f"{m['rrg_weight'].get('Leading', 0) + m['rrg_weight'].get('Improving', 0):.0f}%", 'capital vs NIFTY 500', '#58a6ff'),
            ('Effective N', f"{m['effective_n']:.0f}", f"of {m['total_stocks']} • {m['concentration_risk']} concentration", '#a371f7'),
        ])
        issues = ''.join(f"<li>{html_escape(i)}</li>" for i in m['issues'])
        overview = f"""
<div class='section'><h2>🩺 What needs attention</h2><ul class='issues'>{issues}</ul></div>
<div class='section'><h3>Capital by Minervini stage</h3>
{self._stack_bar([(f'Stage {k}', m['stage_weight'].get(k, 0), STAGE_COLOR[k]) for k in (2, 1, 3, 4)])}
<h3 style='margin-top:14px'>Capital by weekly RRG quadrant (vs NIFTY 500)</h3>
{self._stack_bar([(q, m['rrg_weight'].get(q, 0), QUAD_COLOR[q]) for q in ('Leading', 'Improving', 'Weakening', 'Lagging')])}
<h3 style='margin-top:14px'>Capital by traffic light</h3>
{self._stack_bar([('Green', m['green_weight'], '#3fb950'), ('Yellow', m['yellow_weight'], '#d29922'), ('Red', m['red_weight'], '#f85149')])}
<h3 style='margin-top:14px'>Breadth (holdings count)</h3>
<div class='breadth'>Above SMA 50 <b>{m['pct_above_sma50']:.0f}%</b> &bull; Above SMA 200 <b>{m['pct_above_sma200']:.0f}%</b>
 &bull; Above Weekly EMA 21 <b>{m['pct_above_wema21']:.0f}%</b> &bull; RS &gt; 0 <b>{m['pct_positive_rs']:.0f}%</b>
 &bull; Avg risk-to-stop <b>{m['avg_risk_to_stop']:.1f}%</b></div></div>"""

        rows, attrs = [], []
        for t in m['traffic']:
            rts = t['rts']
            rts_txt = '—' if rts is None or pd.isna(rts) else f"{float(rts):+.1f}%"
            rows.append([
                {'text': symbol_link(t['symbol']), 'html': True},
                {'text': f"<span style='color:{LIGHT_COLOR[t['light']]}'>●</span> {t['light'].title()}", 'html': True},
                f"{t['weight']:.2f}%", str(t['stage'] or '—'),
                {'text': tag_pill(t['chg'], '#d29922') if t['chg'] else '', 'html': True},
                {'text': f"<span style='color:{QUAD_COLOR.get(t['rrg'], '#8b949e')}'>{html_escape(t['rrg'])}</span>", 'html': True},
                {'text': rts_txt, 'class': 'negative' if rts_txt.startswith('-') else ''},
                f"{t['score']:.0f}", html_escape(t['signal']),
                {'text': ('—' if t['pl_pct'] is None or pd.isna(t['pl_pct'])
                         else f"{float(t['pl_pct']):+.1f}%"),
                 'class': ('' if t['pl_pct'] is None or pd.isna(t['pl_pct'])
                           else 'positive' if float(t['pl_pct']) > 0 else 'negative')},
                html_escape(t['industry']),
            ])
            attrs.append({'data-tags': f"{t['light']} stage{t['stage']} {str(t['rrg']).lower()}",
                          'data-sym': base_symbol(t['symbol'])})
        cnt = lambda key, val: sum(1 for t in m['traffic'] if t[key] == val)
        bar = render_filter_bar('hl-table', [
            ('Light', [(c, c.title(), m[f'{c}_count'], LIGHT_COLOR[c]) for c in ('red', 'yellow', 'green')]),
            ('Stage', [(f'stage{k}', f'S{k}', cnt('stage', k), STAGE_COLOR[k]) for k in (1, 2, 3, 4)]),
            ('RRG', [(q.lower(), q, cnt('rrg', q), QUAD_COLOR[q]) for q in QUAD_COLOR]),
        ])
        table = bar + render_table(['Symbol', 'Light', 'Weight', 'Stage', 'Stage chg', 'RRG', 'Risk to stop', 'Score',
                                    'Signal', 'P&L', 'Industry'], rows, table_id='hl-table', row_attrs=attrs, sort_hint=False)
        conc = f"""<div class='section'>
<div class='breadth'>HHI <b>{m['hhi']}</b> bp &bull; Effective N <b>{m['effective_n']:.0f}</b> of {m['total_stocks']}
 &bull; Top-10 weight <b>{m['top10_weight']:.1f}%</b> &bull; Largest <b>{m['max_weight']:.2f}%</b> ({m['max_vs_ew']}× equal weight)
 &bull; Top sector <b>{html_escape(m['top_sector'][0])}</b> {m['top_sector'][1]:.1f}% &bull; Risk <b>{m['concentration_risk']}</b></div></div>"""
        guide = get_how_it_works('How Health Is Measured', [
            ('Weights', 'Current market-value weights (DP balance × CMP).'),
            ('Traffic light', 'RED: Stage 4, or Stage 3 below its chandelier stop. GREEN: Stage 2, stop intact, score ≥ 60. YELLOW: everything else.'),
            ('Stage / RRG capital', 'Share of capital in each Minervini stage and each weekly RRG quadrant vs NIFTY 500 — where returns (or losses) are likely to come from next.'),
            ('Below stop', 'Capital whose close is under the Chandelier Exit (HighestHigh(22) − 3×ATR(22)).'),
            ('Concentration', 'Judged relative to equal weight & effective N (1/HHI) and the largest sector, so it scales with portfolio size.'),
        ])
        tabs = render_tabs('health', [
            ('🩺 Overview', overview), ('🚦 Traffic lights', table, len(rows)), ('🎯 Concentration', conc), ('📖 Guide', guide),
        ])
        return f"""<!DOCTYPE html>
<html lang="en">
<head>
<meta charset="UTF-8"><meta name="viewport" content="width=device-width, initial-scale=1.0">
<title>Portfolio Health Dashboard</title>
<style>{get_base_css()}
  .sbar {{ display:flex; height:22px; border-radius:6px; overflow:hidden; border:1px solid #30363d; margin:6px 0 4px; }}
  .sbar div {{ height:100%; }}
  .sleg {{ font-size:0.85em; color:#8b949e; }}
  .issues li {{ margin:4px 0 4px 18px; color:#e6edf3; }}
  .breadth {{ color:#c9d1d9; font-size:0.92em; }}
</style>
<script>{get_sortable_table_js()}</script>
</head>
<body>
{get_nav_bar('Portfolio Health')}
<div class="container">
<h1>🏥 Portfolio Health</h1>
<p class="subtitle">Generated {ts} &bull; {m['total_stocks']} holdings</p>
{kpis}
{tabs}
</div>
</body></html>"""
