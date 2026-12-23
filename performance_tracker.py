#!/usr/bin/env python3
"""
Performance Tracker Module
Persists key portfolio metrics across runs and generates trend reports.
Storage: performance_history.json (append-only, one entry per run date).
"""

import json
import os
import pandas as pd
import numpy as np
from datetime import datetime, date
from typing import Dict, List, Optional
from config_manager import get_config
from report_style import (
    get_base_css, get_sortable_table_js, get_nav_bar, get_how_it_works,
    render_tabs, render_table, render_kpis,
)


HISTORY_FILE = "performance_history.json"
# Metrics added after the history file existed; older entries lack them
_NEW_KEYS = ('stage1_count', 'stage2_count', 'stage3_count', 'stage4_count',
             'stage4_capital_pct', 'at_risk_capital_pct', 'avg_tt_score')
PLOTLY_CDN = "https://cdn.plot.ly/plotly-3.1.0.min.js"


def _json_default(o):
    """Serialise numpy scalars (int64/float64) that pandas aggregations return."""
    return o.item() if hasattr(o, 'item') else str(o)


class PerformanceTracker:
    """Track portfolio metrics across runs and generate trend analysis."""

    def __init__(self, comprehensive_dataset: pd.DataFrame):
        self.dataset = comprehensive_dataset.copy()
        self.config = get_config()
        self.reports_dir = self.config.get_setting("system_settings.reports_directory", "reports")
        self.history = self._load_history()

    # ------------------------------------------------------------------
    # Public API
    # ------------------------------------------------------------------
    def save_run_metrics(self) -> Dict:
        """Compute and persist metrics for the current run. Returns the metrics dict."""
        metrics = self._compute_current_metrics()
        # Deduplicate: if entry for today exists, replace it
        self.history = [e for e in self.history if e.get('date') != metrics['date']]
        self.history.append(metrics)
        # Keep last 365 entries max
        self.history = self.history[-365:]
        self._save_history()
        print(f"✅ Performance metrics saved for {metrics['date']}")
        return metrics

    def generate_report(self) -> str:
        """Generate performance_trend_YYYYMMDD.html and return its path."""
        if len(self.history) < 1:
            print("⚠️  No performance history available for trend report")
            return ""

        html = self._build_html()
        os.makedirs(self.reports_dir, exist_ok=True)
        ts = date.today().strftime('%Y%m%d')
        filepath = os.path.join(self.reports_dir, f"performance_trend_{ts}.html")
        with open(filepath, 'w', encoding='utf-8') as f:
            f.write(html)
        print(f"✅ Performance trend report saved: {filepath}")
        return filepath

    # Run-to-run deltas surfaced in the report: (key, label, unit, higher_is_better)
    DELTA_METRICS = [
        ('portfolio_return_pct', 'Portfolio Return', '%', True),
        ('total_pnl', 'Total P&L', '₹', True),
        ('avg_composite_score', 'Avg Composite Score', '', True),
        ('stage2_count', 'Stage 2 (Advancing)', '', True),
        ('stage4_count', 'Stage 4 (Declining)', '', False),
        ('stage4_capital_pct', 'Capital in Stage 4', '%', False),
        ('at_risk_capital_pct', 'Capital at Risk (S3+S4)', '%', False),
        ('sell_count', 'Sell Signals', '', False),
        ('buy_count', 'Buy Signals', '', True),
    ]

    def get_trend_summary(self) -> Dict:
        """Get a brief comparison: current vs last run vs 5-run average."""
        if not self.history:
            return {}
        current = self.history[-1]
        previous = self.history[-2] if len(self.history) >= 2 else current
        last5 = self.history[-5:] if len(self.history) >= 5 else self.history

        def delta(key):
            c = current.get(key)
            p = previous.get(key)
            if c is None or p is None:
                return None if key in _NEW_KEYS else 0
            return round(c - p, 2)

        def avg5(key):
            vals = [e.get(key, 0) for e in last5]
            return round(sum(vals) / max(len(vals), 1), 2)

        summary = {
            'current_date': current.get('date', ''),
            'previous_date': previous.get('date', ''),
            'total_runs': len(self.history),
            'pnl_current': current.get('total_pnl', 0),
            'pnl_delta': delta('total_pnl'),
            'return_current': current.get('portfolio_return_pct', 0),
            'return_delta': delta('portfolio_return_pct'),
            'health_current': current.get('avg_composite_score', 0),
            'health_delta': delta('avg_composite_score'),
            'avg_rsi_current': current.get('avg_rsi', 0),
            'avg_sharpe_current': current.get('avg_sharpe', 0),
            'buy_count': current.get('buy_count', 0),
            'sell_count': current.get('sell_count', 0),
            'hold_count': current.get('hold_count', 0),
            'avg5_return': avg5('portfolio_return_pct'),
            'avg5_health': avg5('avg_composite_score'),
        }
        # Stage / risk deltas (None when the previous run predates these metrics)
        for key in _NEW_KEYS:
            summary[f'{key}_current'] = current.get(key)
            summary[f'{key}_delta'] = delta(key)
        return summary

    # ------------------------------------------------------------------
    # Metrics computation
    # ------------------------------------------------------------------
    def _compute_current_metrics(self) -> Dict:
        df = self.dataset
        today_str = date.today().strftime('%Y-%m-%d')

        # Aggregate return is calculated only on known-cost positions. Unknown
        # cost holdings still count toward the portfolio market value but cannot
        # truthfully contribute to P&L/return.
        cost_col = 'Buy_Price' if 'Buy_Price' in df.columns else 'Hold_Price'
        cost = (pd.to_numeric(df[cost_col], errors='coerce')
                if cost_col in df.columns else pd.Series(0.0, index=df.index))
        known_cost = cost.gt(0)
        total_investment = (df.loc[known_cost, 'DP_Bal'] * cost[known_cost]).sum() if 'DP_Bal' in df.columns else 0
        known_current = (df.loc[known_cost, 'DP_Bal'] * df.loc[known_cost, 'CMP']).sum() if 'DP_Bal' in df.columns else 0
        current_value = (df['DP_Bal'] * df['CMP']).sum() if 'DP_Bal' in df.columns else 0
        total_pnl = df['Profit/Loss'].sum() if 'Profit/Loss' in df.columns else 0
        ret_pct = ((known_current - total_investment) / total_investment * 100) if total_investment > 0 else 0

        # Averages
        avg_rsi = df['RSI'].mean() if 'RSI' in df.columns else 50
        avg_sharpe = df['Sharpe_Ratio'].mean() if 'Sharpe_Ratio' in df.columns else 0
        avg_score = df['Composite_Score'].mean() if 'Composite_Score' in df.columns else 50

        # Signal distribution
        sig_dist = {}
        if 'Signal' in df.columns:
            sig_dist = df['Signal'].value_counts().to_dict()

        # Stage mix & capital at risk (by market value; falls back to allocation %)
        stage_metrics = {}
        if 'Stage' in df.columns:
            stages = pd.to_numeric(df['Stage'], errors='coerce')
            if 'DP_Bal' in df.columns and 'CMP' in df.columns:
                weight = (pd.to_numeric(df['DP_Bal'], errors='coerce') * pd.to_numeric(df['CMP'], errors='coerce')).fillna(0)
            elif 'Percentage_Allocation' in df.columns:
                weight = pd.to_numeric(df['Percentage_Allocation'], errors='coerce').fillna(0)
            else:
                weight = pd.Series(1.0, index=df.index)
            wsum = float(weight.sum()) or 1.0
            for st in (1, 2, 3, 4):
                stage_metrics[f'stage{st}_count'] = int((stages == st).sum())
            stage_metrics['stage4_capital_pct'] = round(float(weight[stages == 4].sum()) / wsum * 100, 2)
            stage_metrics['at_risk_capital_pct'] = round(float(weight[stages.isin([3, 4])].sum()) / wsum * 100, 2)
        if 'TT_Score' in df.columns:
            stage_metrics['avg_tt_score'] = round(float(pd.to_numeric(df['TT_Score'], errors='coerce').mean()), 2)

        return {
            'date': today_str,
            'stock_count': len(df),
            'total_pnl': round(total_pnl, 2),
            'portfolio_return_pct': round(ret_pct, 2),
            'unknown_cost_count': int((~known_cost).sum()),
            'unknown_cost_market_value': round(float((df.loc[~known_cost, 'DP_Bal'] * df.loc[~known_cost, 'CMP']).sum()), 2)
            if 'DP_Bal' in df.columns else 0.0,
            'avg_composite_score': round(avg_score, 1),
            'avg_rsi': round(avg_rsi, 1),
            'avg_sharpe': round(avg_sharpe, 2),
            'buy_count': sig_dist.get('Strong Buy', 0) + sig_dist.get('Buy', 0),
            'sell_count': sig_dist.get('Strong Sell', 0) + sig_dist.get('Sell', 0),
            'hold_count': sig_dist.get('Hold', 0),
            **stage_metrics,
        }

    # ------------------------------------------------------------------
    # Persistence
    # ------------------------------------------------------------------
    def _load_history(self) -> List[Dict]:
        if os.path.exists(HISTORY_FILE):
            try:
                with open(HISTORY_FILE, 'r') as f:
                    return json.load(f)
            except (json.JSONDecodeError, IOError):
                return []
        return []

    def _save_history(self):
        with open(HISTORY_FILE, 'w') as f:
            json.dump(self.history, f, indent=2, default=_json_default)

    # ------------------------------------------------------------------
    # HTML builder
    # ------------------------------------------------------------------
    def _build_html(self) -> str:
        ts = datetime.now().strftime('%Y-%m-%d %H:%M')
        hist = self.history
        summary = self.get_trend_summary()

        def series(key, default=None):
            return [e.get(key, default) for e in hist]

        data = {
            'dates': series('date', ''),
            'pnl': series('total_pnl', 0), 'ret': series('portfolio_return_pct', 0),
            'score': series('avg_composite_score'), 'tt': series('avg_tt_score'),
            'rsi': series('avg_rsi'), 'sharpe': series('avg_sharpe'),
            's1': series('stage1_count'), 's2': series('stage2_count'),
            's3': series('stage3_count'), 's4': series('stage4_count'),
            's4cap': series('stage4_capital_pct'), 'riskcap': series('at_risk_capital_pct'),
            'buy': series('buy_count', 0), 'hold': series('hold_count', 0), 'sell': series('sell_count', 0),
        }

        def fmt(val, unit):
            if val is None:
                return 'n/a'
            if unit == '₹':
                return f'₹{val:,.0f}'
            return f'{val:,.2f}{unit}' if isinstance(val, float) else f'{val}{unit}'

        def delta_sub(d, unit, good_up):
            if d is None:
                return 'first run with this metric'
            if d == 0:
                return '— unchanged vs last run'
            good = (d > 0) == good_up
            col = '#3fb950' if good else '#f85149'
            arrow = '▲' if d > 0 else '▼'
            val = f'₹{abs(d):,.0f}' if unit == '₹' else f'{abs(d):,.2f}{unit}'.replace('.00', '')
            return f"<span style='color:{col}'>{arrow} {val}</span> vs last run"

        key_map = {'portfolio_return_pct': 'return', 'total_pnl': 'pnl', 'avg_composite_score': 'health'}
        kpis = []
        for key, label, unit, good_up in self.DELTA_METRICS:
            short = key_map.get(key)
            if short:
                cur, d = summary.get(f'{short}_current'), summary.get(f'{short}_delta')
            elif key in _NEW_KEYS:
                cur, d = summary.get(f'{key}_current'), summary.get(f'{key}_delta')
            else:
                cur = summary.get(key)
                prev = hist[-2].get(key) if len(hist) >= 2 else cur
                d = (cur - prev) if (cur is not None and prev is not None) else None
            if cur is None:
                continue
            color = '#58a6ff'
            if d:
                color = '#3fb950' if (d > 0) == good_up else '#f85149'
            kpis.append((label, fmt(cur, unit), delta_sub(d, unit, good_up), color))
        kpi_html = render_kpis(kpis)

        # Run-history table (last 30)
        rows = []
        for e in reversed(hist[-30:]):
            def num(key, f='{:.1f}', cls=None):
                v = e.get(key)
                if v is None:
                    return '—'
                return {'text': f.format(v), 'class': cls} if cls else f.format(v)
            pnl, ret = e.get('total_pnl', 0), e.get('portfolio_return_pct', 0)
            rows.append([
                e.get('date', ''), e.get('stock_count', 0),
                {'text': f'₹{pnl:,.0f}', 'class': 'positive' if pnl >= 0 else 'negative'},
                {'text': f'{ret:.2f}%', 'class': 'positive' if ret >= 0 else 'negative'},
                num('avg_composite_score'), num('avg_rsi', '{:.0f}'), num('avg_sharpe', '{:.2f}'),
                num('stage2_count', '{}', 'positive'), num('stage4_count', '{}', 'negative'),
                num('stage4_capital_pct', '{:.1f}%'), num('at_risk_capital_pct', '{:.1f}%'),
                {'text': e.get('buy_count', 0), 'class': 'positive'},
                {'text': e.get('sell_count', 0), 'class': 'negative'},
                {'text': e.get('hold_count', 0), 'class': 'neutral'},
            ])
        table = render_table(['Date', 'Stocks', 'P&L', 'Return%', 'Score', 'RSI', 'Sharpe', 'S2', 'S4',
                              'S4 Capital', 'At-Risk Capital', 'Buy', 'Sell', 'Hold'], rows)

        how = get_how_it_works('How This Report Works', [
            ('Tracking', 'After each analysis run, key portfolio metrics are saved to performance_history.json (one entry per day)'),
            ('KPIs', '▲/▼ compare the current run with the previous run; green = improving, red = deteriorating'),
            ('Stage mix', 'Count of holdings per Minervini stage and % of capital (market value) in Stage 4 / Stage 3+4'),
            ('At-risk capital', 'Rising capital in Stage 3+4 means the portfolio is drifting into topping/declining names — trim/exit candidates'),
            ('Charts', 'Each tab shows one trend; hover for crosshair values'),
        ])

        def chart(div):
            return f"<div id='{div}' style='height:380px'></div>"

        tabs = render_tabs('pt', [
            ('💰 P&amp;L &amp; Return', chart('pnlChart'), None),
            ('🧭 Stage Mix', chart('stageChart'), None),
            ('🎯 Score', chart('scoreChart'), None),
            ('📶 Signals', chart('signalChart'), None),
            ('📉 RSI &amp; Sharpe', chart('rsiSharpeChart'), None),
            ('📋 Run History', table, min(len(hist), 30)),
            ('📖 Guide', how, None),
        ])

        return f"""<!DOCTYPE html>
<html lang="en">
<head>
<meta charset="UTF-8"><meta name="viewport" content="width=device-width, initial-scale=1.0">
<title>Performance Trend Report</title>
<script src="{PLOTLY_CDN}"></script>
<style>{get_base_css()}</style>
<script>{get_sortable_table_js()}</script>
</head>
<body>
{get_nav_bar('Performance Trend')}
<div class="container">
<h1>📈 Performance Trend Report</h1>
<p class="subtitle">Generated {ts} | {len(hist)} runs tracked | last compared: {summary.get('previous_date', '')} → {summary.get('current_date', '')}</p>
{kpi_html}
{tabs}
<div class="footer">Performance Trend Report &bull; Generated by Portfolio Analysis System</div>
</div>
<script>
const D = {json.dumps(data, separators=(',', ':'), default=_json_default)};
const SPK = {{showspikes:true, spikemode:'across', spikesnap:'cursor', spikethickness:1, spikedash:'dot', spikecolor:'#8b949e', gridcolor:'#21262d'}};
function L(title, extra) {{
  return Object.assign({{template:'plotly_dark', paper_bgcolor:'#161b22', plot_bgcolor:'#0d1117', font:{{color:'#c9d1d9'}},
    hovermode:'closest', height:380, margin:{{t:40,b:40,l:60,r:60}}, title:{{text:title, font:{{size:14}}}},
    legend:{{bgcolor:'rgba(22,27,34,0.9)', orientation:'h', y:-0.15}}, xaxis:Object.assign({{}}, SPK),
    yaxis:Object.assign({{}}, SPK)}}, extra || {{}});
}}
const CFG = {{responsive:true, displaylogo:false}};
const line = (y, name, color, extra) => Object.assign({{x:D.dates, y:y, type:'scatter', mode:'lines+markers', name:name,
  line:{{color:color, width:2}}, connectgaps:false}}, extra || {{}});
Plotly.newPlot('pnlChart', [line(D.pnl, 'P&L (₹)', '#3fb950'), line(D.ret, 'Return %', '#58a6ff', {{yaxis:'y2'}})],
  L('P&L and Return % Over Time', {{yaxis:Object.assign({{title:{{text:'P&L (₹)'}}}}, SPK),
    yaxis2:{{title:{{text:'Return %'}}, overlaying:'y', side:'right', gridcolor:'#21262d'}}}}), CFG);
Plotly.newPlot('stageChart', [
  {{x:D.dates, y:D.s2, type:'bar', name:'Stage 2', marker:{{color:'#3fb950'}}}},
  {{x:D.dates, y:D.s1, type:'bar', name:'Stage 1', marker:{{color:'#8b949e'}}}},
  {{x:D.dates, y:D.s3, type:'bar', name:'Stage 3', marker:{{color:'#d29922'}}}},
  {{x:D.dates, y:D.s4, type:'bar', name:'Stage 4', marker:{{color:'#f85149'}}}},
  line(D.s4cap, 'Capital in S4 %', '#ff7b72', {{yaxis:'y2'}}), line(D.riskcap, 'Capital S3+S4 %', '#f0883e', {{yaxis:'y2', line:{{dash:'dot', color:'#f0883e'}}}})
], L('Stage Mix & Capital at Risk', {{barmode:'stack', yaxis:Object.assign({{title:{{text:'Holdings'}}}}, SPK),
    yaxis2:{{title:{{text:'% of capital'}}, overlaying:'y', side:'right', range:[0,100], gridcolor:'#21262d'}}}}), CFG);
Plotly.newPlot('scoreChart', [line(D.score, 'Avg Composite Score', '#d29922', {{fill:'tozeroy', fillcolor:'rgba(210,153,34,0.1)'}}),
  line(D.tt, 'Avg TT Score (0-8)', '#a371f7', {{yaxis:'y2'}})],
  L('Avg Composite & Trend-Template Score', {{yaxis:Object.assign({{title:{{text:'Score'}}, range:[0,100]}}, SPK),
    yaxis2:{{title:{{text:'TT'}}, overlaying:'y', side:'right', range:[0,8], gridcolor:'#21262d'}}}}), CFG);
Plotly.newPlot('signalChart', [
  {{x:D.dates, y:D.buy, type:'bar', name:'Buy', marker:{{color:'#3fb950'}}}},
  {{x:D.dates, y:D.hold, type:'bar', name:'Hold', marker:{{color:'#d29922'}}}},
  {{x:D.dates, y:D.sell, type:'bar', name:'Sell', marker:{{color:'#f85149'}}}}
], L('Signal Distribution', {{barmode:'stack'}}), CFG);
Plotly.newPlot('rsiSharpeChart', [line(D.rsi, 'Avg RSI', '#a371f7'), line(D.sharpe, 'Avg Sharpe', '#39c5cf', {{yaxis:'y2'}})],
  L('RSI and Sharpe Ratio Trends', {{yaxis:Object.assign({{title:{{text:'RSI'}}}}, SPK),
    yaxis2:{{title:{{text:'Sharpe'}}, overlaying:'y', side:'right', gridcolor:'#21262d'}}}}), CFG);
</script>
</body></html>"""
