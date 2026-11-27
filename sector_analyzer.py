#!/usr/bin/env python3
"""
Sector Rotation Analyzer
========================
Groups portfolio holdings by sector and surfaces macro themes that per-stock
reports hide — e.g. "all IT names are in Stage 2 while banks are in Stage 4".

Sector resolution order: (1) user override map in config.json
(``sector_settings.sector_map``: { "RELIANCE": "Energy", ... }), (2) the
``Industry`` column carried from the portfolio file, (3)
``sector_settings.default_sector`` ("Unclassified").

Forward-looking view: each sector also gets a weight-weighted weekly RRG
position (RS-Ratio / RS-Momentum vs NIFTY 500) so you can see which themes are
rotating in or out, plus capital in Stage 4 and fresh stage changes.

Output: sector_rotation_YYYYMMDD.html — sector leaderboard (by avg RS / composite
score) and a stage-distribution breakdown per sector.
"""

import os
from collections import defaultdict
from datetime import date, datetime
from typing import Dict

import numpy as np
import pandas as pd

from config_manager import get_config
from data_utils import safe_float
from report_style import (
    get_base_css, get_sortable_table_js, get_nav_bar, get_how_it_works, render_table,
    render_tabs, render_kpis, symbol_link, html_escape,
)


def _base_symbol(symbol: str) -> str:
    for suffix in ('.NS', '.BO'):
        if symbol.endswith(suffix):
            return symbol[:-len(suffix)]
    return symbol


class SectorAnalyzer:
    """Aggregate portfolio metrics by sector and rank sector strength."""

    def __init__(self, comprehensive_dataset: pd.DataFrame):
        self.dataset = comprehensive_dataset  # read-only reference
        self.config = get_config()
        self.reports_dir = self.config.get_setting("system_settings.reports_directory", "reports")
        sec_cfg = self.config.get_setting("sector_settings", {})
        self.sector_map: Dict[str, str] = sec_cfg.get("sector_map", {}) or {}
        self.default_sector: str = sec_cfg.get("default_sector", "Unclassified")

    def _sector_for(self, symbol: str, row=None) -> str:
        if symbol in self.sector_map:
            return self.sector_map[symbol]
        base = _base_symbol(symbol)
        if base in self.sector_map:
            return self.sector_map[base]
        if row is not None:
            ind = row.get('Industry')
            if isinstance(ind, str) and ind.strip() and ind.strip() != 'nan':
                return ind.strip()
        return self.default_sector

    # ------------------------------------------------------------------
    # Aggregation
    # ------------------------------------------------------------------
    def aggregate(self) -> Dict[str, Dict]:
        """Return {sector: {metrics...}} sorted by avg RS descending."""
        buckets: Dict[str, list] = defaultdict(list)
        if self.dataset.empty or 'Symbol' not in self.dataset.columns:
            return {}
        for _, row in self.dataset.iterrows():
            sector = self._sector_for(str(row.get('Symbol', '')), row)
            buckets[sector].append(row)

        agg: Dict[str, Dict] = {}
        for sector, rows in buckets.items():
            n = len(rows)
            rs_vals = [safe_float(r.get('RS')) for r in rows]
            comp_vals = [safe_float(r.get('Composite_Score'), 50.0) for r in rows]
            pl_vals = [safe_float(r.get('Profit_Loss_Pct', r.get('Profit/Loss'))) for r in rows]
            alloc_vals = [safe_float(r.get('Percentage_Allocation')) for r in rows]
            stage_counts = defaultdict(int)
            for r in rows:
                stage = r.get('Stage')
                try:
                    stage = int(stage) if not pd.isna(stage) else 0
                except (TypeError, ValueError):
                    stage = 0
                stage_counts[stage] += 1
            weights = [safe_float(r.get('Weight_%'), safe_float(r.get('Percentage_Allocation'))) for r in rows]
            wsum = sum(weights)
            def wavg(col):
                pairs = [(safe_float(r.get(col), np.nan), w) for r, w in zip(rows, weights)]
                pairs = [(v, w) for v, w in pairs if not np.isnan(v)]
                if not pairs:
                    return np.nan
                tw = sum(w for _, w in pairs)
                return sum(v * w for v, w in pairs) / tw if tw > 0 else float(np.mean([v for v, _ in pairs]))
            stage4_w = sum(w for r, w in zip(rows, weights) if safe_float(r.get('Stage')) == 4)
            bullish = stage_counts.get(1, 0) + stage_counts.get(2, 0)
            bearish = stage_counts.get(3, 0) + stage_counts.get(4, 0)
            agg[sector] = {
                'count': n,
                'avg_rs': round(float(np.mean(rs_vals)), 2) if rs_vals else 0.0,
                'avg_score': round(float(np.mean(comp_vals)), 1) if comp_vals else 0.0,
                'avg_pl': round(float(np.mean(pl_vals)), 2) if pl_vals else 0.0,
                'allocation': round(float(np.sum(alloc_vals)), 2),
                'stage_counts': dict(stage_counts),
                'bullish': bullish,
                'bearish': bearish,
                'symbols': [str(r.get('Symbol', '')) for r in rows],
                'weight': round(wsum, 2),
                'rs_ratio': round(wavg('RS_Ratio'), 2) if not np.isnan(wavg('RS_Ratio')) else None,
                'rs_momentum': round(wavg('RS_Momentum'), 2) if not np.isnan(wavg('RS_Momentum')) else None,
                'stage4_weight_pct': round(stage4_w / wsum * 100, 1) if wsum > 0 else 0.0,
                'fresh_changes': sum(1 for r in rows if str(r.get('Stage_Change', '') or '')),
            }
            rr, rm = agg[sector]['rs_ratio'], agg[sector]['rs_momentum']
            agg[sector]['quadrant'] = ('—' if rr is None or rm is None else
                                       ('Leading' if rr >= 100 and rm >= 100 else 'Weakening' if rr >= 100
                                        else 'Improving' if rm >= 100 else 'Lagging'))

        # Sort by avg RS desc
        return dict(sorted(agg.items(), key=lambda kv: kv[1]['avg_rs'], reverse=True))

    # ------------------------------------------------------------------
    # Reporting
    # ------------------------------------------------------------------
    def generate_report(self) -> str:
        agg = self.aggregate()
        os.makedirs(self.reports_dir, exist_ok=True)
        ts = date.today().strftime('%Y%m%d')
        filepath = os.path.join(self.reports_dir, f"sector_rotation_{ts}.html")
        with open(filepath, 'w', encoding='utf-8') as f:
            f.write(self._build_html(agg))
        mapped = sum(1 for _, r in self.dataset.iterrows()
                     if self._sector_for(str(r.get('Symbol', '')), r) != self.default_sector) if not self.dataset.empty else 0
        print(f"✅ Sector rotation report saved: {filepath} ({len(agg)} sectors, {mapped} mapped symbols)")
        return filepath

    def _rrg_chart(self, agg: Dict[str, Dict]) -> str:
        pts = [(k, v) for k, v in agg.items() if v.get('rs_ratio') is not None and v.get('rs_momentum') is not None]
        if not pts:
            return "<p style='color:#8b949e'>RRG data unavailable.</p>"
        import plotly.graph_objects as go
        colors = {'Leading': '#3fb950', 'Weakening': '#d29922', 'Lagging': '#f85149', 'Improving': '#58a6ff'}
        xs = [v['rs_ratio'] for _, v in pts]; ys = [v['rs_momentum'] for _, v in pts]
        span = max([abs(x - 100) for x in xs] + [abs(y - 100) for y in ys] + [0.5]) * 1.25
        fig = go.Figure(go.Scatter(
            x=xs, y=ys, mode='markers+text', text=[k for k, _ in pts], textposition='top center',
            textfont=dict(size=10, color='#e6edf3'),
            marker=dict(size=[max(10, min(48, 8 + v['weight'] * 2.2)) for _, v in pts],
                        color=[colors.get(v['quadrant'], '#8b949e') for _, v in pts], opacity=0.75,
                        line=dict(color='#e6edf3', width=1)),
            customdata=[[v['count'], v['weight'], v['stage4_weight_pct']] for _, v in pts],
            hovertemplate='<b>%{text}</b><br>RS-Ratio %{x:.2f} · RS-Mom %{y:.2f}<br>'
                          '%{customdata[0]} holdings · %{customdata[1]:.1f}% weight<br>'
                          'Stage 4: %{customdata[2]:.0f}% of sector weight<extra></extra>'))
        for x0, x1, y0, y1, c in ((100, 200, 100, 200, 'rgba(63,185,80,0.07)'), (100, 200, 0, 100, 'rgba(210,153,34,0.07)'),
                                  (0, 100, 0, 100, 'rgba(248,81,73,0.07)'), (0, 100, 100, 200, 'rgba(88,166,255,0.07)')):
            fig.add_shape(type='rect', x0=x0, x1=x1, y0=y0, y1=y1, fillcolor=c, line=dict(width=0), layer='below')
        spike = dict(showspikes=True, spikemode='across', spikesnap='cursor', spikethickness=1, spikedash='dot',
                     spikecolor='#8b949e', gridcolor='rgba(48,54,61,0.45)', zeroline=False)
        fig.update_layout(template='plotly_dark', paper_bgcolor='#161b22', plot_bgcolor='#0d1117',
                          font=dict(color='#c9d1d9'), hovermode='closest', height=560, showlegend=False,
                          legend=dict(bgcolor='rgba(22,27,34,0.9)'), margin=dict(l=50, r=20, t=20, b=45),
                          xaxis=dict(title='RS-Ratio (weight-avg)', range=[100 - span, 100 + span], **spike),
                          yaxis=dict(title='RS-Momentum (weight-avg)', range=[100 - span, 100 + span], **spike))
        fig.add_hline(y=100, line=dict(color='#484f58', dash='dash')); fig.add_vline(x=100, line=dict(color='#484f58', dash='dash'))
        return fig.to_html(include_plotlyjs='cdn', full_html=False, config={'displaylogo': False})

    def _build_html(self, agg: Dict[str, Dict]) -> str:
        ts = datetime.now().strftime('%Y-%m-%d %H:%M')
        nav = get_nav_bar('Sector Rotation')
        qcol = {'Leading': '#3fb950', 'Weakening': '#d29922', 'Lagging': '#f85149', 'Improving': '#58a6ff'}
        how = get_how_it_works('How Sector Rotation Works', [
            ('Sector source', 'config sector_map override → portfolio Industry column → "Unclassified".'),
            ('Sector RRG', 'Weight-weighted average of holdings\' weekly RS-Ratio / RS-Momentum vs NIFTY 500. Bubble size = portfolio weight.'),
            ('Stage 4 weight', 'Share of the sector\'s capital sitting in Stage 4 downtrends — where the portfolio bleeds next.'),
            ('Fresh changes', 'Holdings whose Minervini stage changed within the last month.'),
            ('Use', 'Overweight themes in Leading/Improving; cut themes in Lagging with high Stage-4 weight.'),
        ])
        rows = []
        for sector, m in agg.items():
            sc = m['stage_counts']
            q = m.get('quadrant', '—')
            rows.append([
                {'text': f"<b>{html_escape(sector)}</b>", 'html': True},
                str(m['count']), f"{m.get('weight', m['allocation']):.1f}%",
                {'text': f"<span style='color:{qcol.get(q, '#8b949e')}'>{q}</span>", 'html': True},
                '—' if m.get('rs_ratio') is None else f"{m['rs_ratio']:.2f}",
                '—' if m.get('rs_momentum') is None else f"{m['rs_momentum']:.2f}",
                {'text': f"{m['avg_rs']:+.2f}", 'class': 'positive' if m['avg_rs'] > 0 else 'negative'},
                f"{m['avg_score']:.0f}",
                {'text': f"{m['avg_pl']:+.1f}%", 'class': 'positive' if m['avg_pl'] > 0 else 'negative'},
                f"{sc.get(1, 0)}/{sc.get(2, 0)}/{sc.get(3, 0)}/{sc.get(4, 0)}",
                {'text': f"{m.get('stage4_weight_pct', 0):.0f}%", 'class': 'negative' if m.get('stage4_weight_pct', 0) >= 50 else ''},
                str(m.get('fresh_changes', 0)),
                {'text': ' '.join(symbol_link(x) for x in m['symbols']), 'html': True, 'class': 'syms'},
            ])
        table = render_table(['Sector', 'Holdings', 'Weight', 'RRG', 'RS-Ratio', 'RS-Mom', 'Avg RS', 'Avg Score',
                              'Avg P&L', 'Stages 1/2/3/4', 'Stage-4 wt', 'Fresh chg', 'Holdings'],
                             rows, table_id='sec-table') if rows else "<p>No data.</p>"
        top = sorted(agg.items(), key=lambda kv: -kv[1].get('weight', 0))
        risky = [k for k, v in top if v.get('stage4_weight_pct', 0) >= 50][:3]
        lead = [k for k, v in agg.items() if v.get('quadrant') in ('Leading', 'Improving')]
        kpis = render_kpis([
            ('Sectors', len(agg), f"{sum(1 for k in agg if k != self.default_sector)} classified", '#58a6ff'),
            ('Leading / Improving', len(lead), ', '.join(lead[:3]) or '—', '#3fb950'),
            ('Largest sector', top[0][0] if top else '—', f"{top[0][1].get('weight', 0):.1f}% weight" if top else '', '#d29922'),
            ('Stage-4 heavy', len([k for k, v in agg.items() if v.get('stage4_weight_pct', 0) >= 50]), ', '.join(risky) or '—', '#f85149'),
        ])
        tabs = render_tabs('sector', [
            ('🧭 Sector RRG', self._rrg_chart(agg)),
            ('📋 Leaderboard', table, len(rows)),
            ('📖 Guide', how),
        ])
        return f"""<!DOCTYPE html>
<html lang="en">
<head>
<meta charset="UTF-8"><meta name="viewport" content="width=device-width, initial-scale=1.0">
<title>Sector Rotation</title>
<style>{get_base_css()}
  td.syms {{ white-space:normal; min-width:320px; font-size:0.85em; }}
</style>
<script>{get_sortable_table_js()}</script>
</head>
<body>
{nav}
<div class="container">
<h1>🏭 Sector Rotation</h1>
<p class="subtitle">Generated {ts} &bull; {len(agg)} sectors</p>
{kpis}
{tabs}
</div>
</body></html>"""
