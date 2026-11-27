#!/usr/bin/env python3
"""
HTML Report Generator Module
Creates comprehensive HTML reports with interactive plotly charts
"""

import pandas as pd
import numpy as np
import plotly.graph_objects as go
import plotly.express as px
from plotly.subplots import make_subplots
import plotly.io as pio
from datetime import datetime, date
from typing import Dict, List, Optional
from report_style import (
    get_base_css, get_sortable_table_js, get_nav_bar, get_how_it_works,
    render_tabs, render_filter_bar, render_table, render_kpis, tag_pill, symbol_link, base_symbol,
)

PLOTLY_CDN = "https://cdn.plot.ly/plotly-3.1.0.min.js"

# Set plotly template
pio.templates.default = "plotly_dark"

class HTMLReportGenerator:
    """Generate comprehensive HTML reports with embedded charts"""
    
    def __init__(self):
        self.charts = {}
        self.insights = {}
    
    def create_portfolio_charts(self, analysis_df: pd.DataFrame, portfolio_manager) -> Dict:
        """Create all portfolio charts"""
        charts = {}
        
        if analysis_df.empty:
            return charts
        
        try:
            # Portfolio allocation pie chart
            charts['allocation'] = self._create_allocation_chart(analysis_df)
            
            # Returns distribution bar chart
            charts['returns'] = self._create_returns_chart(analysis_df)
            
            # Risk-return scatter plot
            charts['risk_return'] = self._create_risk_return_chart(analysis_df)
            
            # Cumulative returns line chart
            charts['cumulative'] = self._create_cumulative_returns_chart(analysis_df, portfolio_manager)
            
            # Technical indicators summary
            charts['technical_summary'] = self._create_technical_summary_chart(analysis_df)
            
            print("✅ All portfolio charts created successfully")
            
        except Exception as e:
            print(f"⚠️  Error creating charts: {e}")
        
        return charts
    
    # Shared Plotly dark-theme conventions (see copilot-instructions.md)
    _SPIKES = dict(showspikes=True, spikemode='across', spikesnap='cursor',
                   spikethickness=1, spikedash='dot', spikecolor='#8b949e', gridcolor='#21262d')

    def _style(self, fig: go.Figure, title: str, height: int = 450, spikes: bool = True) -> go.Figure:
        fig.update_layout(
            title={'text': title, 'x': 0.5, 'xanchor': 'center', 'font': {'size': 16}},
            template='plotly_dark', paper_bgcolor='#161b22', plot_bgcolor='#0d1117',
            font=dict(color='#c9d1d9'), hovermode='closest', height=height,
            legend=dict(bgcolor='rgba(22,27,34,0.9)', bordercolor='#30363d', borderwidth=1),
            margin=dict(t=60, b=50, l=55, r=30),
        )
        if spikes:
            fig.update_xaxes(**self._SPIKES)
            fig.update_yaxes(**self._SPIKES)
        return fig

    @staticmethod
    def _vol_pct(series: pd.Series) -> pd.Series:
        """Annualised volatility in percent (dataset stores %, legacy callers pass fractions)."""
        v = pd.to_numeric(series, errors='coerce')
        return v * 100 if v.abs().median() < 3 else v

    @staticmethod
    def _labels(series) -> List[str]:
        return [str(s).replace('.NS', '').replace('.BO', '') for s in series]

    def _create_allocation_chart(self, df: pd.DataFrame, top_n: int = 15) -> go.Figure:
        """Allocation donut: top N holdings + 'Others' (167 slices are unreadable)."""
        if 'Allocation_Pct' not in df.columns:
            return None
        alloc = df[['Symbol', 'Allocation_Pct']].dropna().sort_values('Allocation_Pct', ascending=False)
        top = alloc.head(top_n)
        labels = self._labels(top['Symbol'])
        values = [round(float(v), 2) for v in top['Allocation_Pct']]
        rest = float(alloc['Allocation_Pct'].iloc[top_n:].sum())
        if rest > 0:
            labels.append(f'Others ({len(alloc) - top_n})')
            values.append(round(rest, 2))
        fig = go.Figure(data=[go.Pie(
            labels=labels, values=values, hole=0.45, sort=False,
            textinfo='label+percent', textposition='inside',
            marker=dict(colors=px.colors.qualitative.Set3, line=dict(color='#0d1117', width=1)),
            hovertemplate='<b>%{label}</b><br>%{value:.2f}% of portfolio<extra></extra>',
        )])
        return self._style(fig, f'Portfolio Allocation (Top {top_n} + Others)', 480, spikes=False)

    def _create_returns_chart(self, df: pd.DataFrame) -> go.Figure:
        """Holding return (vs buy price) per stock, sorted."""
        if 'Profit_Loss_Pct' not in df.columns:
            return None
        d = df[['Symbol', 'Profit_Loss_Pct']].dropna().sort_values('Profit_Loss_Pct', ascending=False)
        y = [round(float(v), 2) for v in d['Profit_Loss_Pct']]
        fig = go.Figure(data=[go.Bar(
            x=self._labels(d['Symbol']), y=y,
            marker_color=['#3fb950' if v >= 0 else '#f85149' for v in y],
            hovertemplate='<b>%{x}</b><br>Return: %{y:+.2f}%<extra></extra>', name='Return',
        )])
        fig.add_hline(y=0, line_dash='dot', line_color='#8b949e')
        fig = self._style(fig, 'Holding Returns vs Buy Price', 460)
        fig.update_layout(showlegend=False, xaxis_title='', yaxis_title='Return (%)')
        fig.update_xaxes(tickangle=-60, tickfont=dict(size=9))
        return fig

    def _create_risk_return_chart(self, df: pd.DataFrame) -> go.Figure:
        """Risk vs return scatter (bubble = allocation); labels on hover to avoid clutter."""
        if 'Profit_Loss_Pct' not in df.columns or 'volatility' not in df.columns:
            return None
        d = df.dropna(subset=['Profit_Loss_Pct', 'volatility'])
        if d.empty:
            return None
        sizes = d['Allocation_Pct'].fillna(0) if 'Allocation_Pct' in d.columns else pd.Series(1.0, index=d.index)
        span = sizes.max() - sizes.min()
        bubble = ((sizes - sizes.min()) / span * 28 + 8) if span > 0 else pd.Series(14.0, index=d.index)
        fig = go.Figure(go.Scatter(
            x=[round(float(v), 2) for v in self._vol_pct(d['volatility'])],
            y=[round(float(v), 2) for v in d['Profit_Loss_Pct']],
            mode='markers', text=self._labels(d['Symbol']),
            marker=dict(size=[round(float(v), 1) for v in bubble],
                        color=[round(float(v), 2) for v in d['Profit_Loss_Pct']], colorscale='RdYlGn',
                        cmid=0, showscale=True, colorbar=dict(title='Return %'),
                        line=dict(width=1, color='#30363d')),
            hovertemplate='<b>%{text}</b><br>Volatility: %{x:.1f}%<br>Return: %{y:+.2f}%<extra></extra>',
            name='Stocks',
        ))
        if len(d) > 1:
            fig.add_vline(x=float(self._vol_pct(d['volatility']).mean()), line_dash='dot', line_color='#8b949e')
            fig.add_hline(y=float(d['Profit_Loss_Pct'].mean()), line_dash='dot', line_color='#8b949e')
        fig = self._style(fig, 'Risk vs Return (bubble = allocation)', 520)
        fig.update_layout(xaxis_title='Volatility (annualised, %)', yaxis_title='Return (%)')
        return fig

    def _create_cumulative_returns_chart(self, df: pd.DataFrame, portfolio_manager,
                                         top_n: int = 5, lookback_bars: int = 504) -> go.Figure:
        """Cumulative return of the top-N holdings by allocation over the last ~2 years."""
        fig = go.Figure()
        try:
            order = df.sort_values('Allocation_Pct', ascending=False) if 'Allocation_Pct' in df.columns else df
            for symbol in order['Symbol'].tolist()[:top_n]:
                stock_data = portfolio_manager.get_stock_data(symbol)
                if stock_data is None or stock_data.empty or 'close' not in stock_data.columns:
                    continue
                close = pd.to_numeric(stock_data['close'], errors='coerce').dropna().tail(lookback_bars)
                if close.empty or close.iloc[0] <= 0:
                    continue
                cum = (close / close.iloc[0] - 1) * 100
                fig.add_trace(go.Scatter(
                    x=[str(i)[:10] for i in close.index], y=[round(float(v), 2) for v in cum],
                    mode='lines', name=self._labels([symbol])[0], line=dict(width=2),
                    hovertemplate='<b>%{fullData.name}</b><br>%{x}<br>Cumulative: %{y:+.2f}%<extra></extra>',
                ))
            fig = self._style(fig, f'Cumulative Returns — Top {top_n} Holdings by Allocation (≈2y)', 520)
            fig.update_layout(yaxis_title='Cumulative Return (%)',
                              legend=dict(orientation='h', y=-0.12, bgcolor='rgba(22,27,34,0.9)'))
            fig.update_xaxes(type='date', rangeselector=dict(
                bgcolor='#21262d', activecolor='#30363d',
                buttons=[dict(count=1, label='1M', step='month', stepmode='backward'),
                         dict(count=3, label='3M', step='month', stepmode='backward'),
                         dict(count=6, label='6M', step='month', stepmode='backward'),
                         dict(count=1, label='1Y', step='year', stepmode='backward'),
                         dict(step='all')]))
        except Exception as e:
            print(f"⚠️  Error creating cumulative returns chart: {e}")
        return fig

    def _create_technical_summary_chart(self, df: pd.DataFrame) -> go.Figure:
        """Stage & signal distribution (falls back to an RSI histogram)."""
        if 'Stage' in df.columns and 'Signal' in df.columns:
            stages = pd.to_numeric(df['Stage'], errors='coerce').value_counts()
            sig_order = ['Strong Buy', 'Buy', 'Hold', 'Sell', 'Strong Sell']
            sigs = df['Signal'].value_counts()
            fig = make_subplots(rows=1, cols=2, subplot_titles=('Minervini Stage', 'Signal'))
            fig.add_trace(go.Bar(x=[f'Stage {s}' for s in (1, 2, 3, 4)],
                                 y=[int(stages.get(s, 0)) for s in (1, 2, 3, 4)],
                                 marker_color=[STAGE_COLORS[s] for s in (1, 2, 3, 4)], showlegend=False,
                                 hovertemplate='%{x}: %{y}<extra></extra>'), row=1, col=1)
            fig.add_trace(go.Bar(x=sig_order, y=[int(sigs.get(s, 0)) for s in sig_order],
                                 marker_color=[SIGNAL_COLORS[s] for s in sig_order], showlegend=False,
                                 hovertemplate='%{x}: %{y}<extra></extra>'), row=1, col=2)
            return self._style(fig, 'Stage & Signal Distribution', 400)
        if 'rsi' not in df.columns:
            return None
        fig = go.Figure(go.Histogram(x=[round(float(v), 1) for v in df['rsi'].dropna()], nbinsx=20,
                                     marker_color='#58a6ff'))
        fig.add_vline(x=70, line_dash='dot', line_color='#f85149')
        fig.add_vline(x=30, line_dash='dot', line_color='#3fb950')
        return self._style(fig, 'RSI Distribution', 400)

    def generate_html_report(self, portfolio_data, insights, charts, output_filename=None):
        """Generate the main portfolio HTML report (KPIs + tabs). Returns the filename."""
        if output_filename is None:
            timestamp = datetime.now().strftime("%Y%m%d")
            output_filename = f"reports/portfolio_report_{timestamp}.html"
        elif not output_filename.startswith('reports/'):
            output_filename = f"reports/{output_filename}"

        import os
        os.makedirs(os.path.dirname(output_filename) or 'reports', exist_ok=True)

        df = portfolio_data if isinstance(portfolio_data, pd.DataFrame) else pd.DataFrame(portfolio_data)
        insights = insights or {}
        charts = charts or {}

        overview = (self._generate_portfolio_verdict(df, insights)
                    + self._generate_performance_highlights(insights)
                    + self._generate_top_actions(df))
        holdings = self._generate_analysis_table(df)
        charts_html = self._generate_charts_section(charts)
        guide = get_how_it_works('How This Report Works', [
            ('KPIs', 'Portfolio totals — investment, value, P&L, return, average composite score and Minervini stage mix'),
            ('Overview', 'Portfolio verdict, best/worst performers and the top add / review candidates by composite score'),
            ('Holdings', 'Sortable, filterable table — chip filters by Signal and Stage (OR within a group, AND across groups); search by symbol'),
            ('Charts', 'Allocation, returns, risk-return, cumulative returns and stage/signal mix — one chart per sub-tab'),
            ('Composite Score', '0-100 across Relative Strength (vs NIFTY 500), Trend, Momentum (Minervini stage), Risk and Value/Volume — drives Buy/Hold/Sell'),
            ('Drill-down', 'Click any symbol to open it in the Action Center'),
        ])

        tabs = [('🎯 Overview', overview or "<p style='color:#8b949e'>No insights available.</p>", None)]
        if holdings:
            tabs.append(('📋 Holdings', holdings, len(df)))
        if charts_html:
            tabs.append(('📊 Charts', charts_html, None))
        tabs.append(('📖 Guide', guide, None))

        html_content = ''.join([
            self._get_html_header(),
            self._generate_summary_cards(insights, df),
            render_tabs('pr', tabs),
            self._get_html_footer(),
        ])
        with open(output_filename, 'w', encoding='utf-8') as f:
            f.write(html_content)

        print(f"✅ HTML report saved: {output_filename}")
        return output_filename

    def _get_html_header(self) -> str:
        """Get HTML header with shared dark-theme CSS (Plotly loaded once via CDN)."""
        nav = get_nav_bar('Portfolio Report')
        return f"""<!DOCTYPE html>
<html lang="en">
<head>
<meta charset="UTF-8">
<meta name="viewport" content="width=device-width, initial-scale=1.0">
<title>Portfolio Analysis Report</title>
<style>{get_base_css()}
    .chart-container {{ background:#161b22; border:1px solid #30363d; border-radius:10px; padding:16px; margin:12px 0; }}
    .chart-title {{ font-size:1.2em; color:#58a6ff; margin-bottom:10px; padding-bottom:6px; border-bottom:1px solid #30363d; font-weight:600; }}
    .st1 {{ color:{STAGE_COLORS[1]}; }} .st2 {{ color:{STAGE_COLORS[2]}; }} .st3 {{ color:{STAGE_COLORS[3]}; }} .st4 {{ color:{STAGE_COLORS[4]}; }}
</style>
<script>{get_sortable_table_js()}</script>
<script src="{PLOTLY_CDN}"></script>
</head>
<body>
{nav}
<div class="container">
    <h1>Portfolio Analysis Report</h1>
    <p class="subtitle">Generated on {datetime.now().strftime('%B %d, %Y at %I:%M %p')}</p>
"""

    def _generate_summary_cards(self, insights: Dict, df: Optional[pd.DataFrame] = None) -> str:
        """Top KPI row: portfolio totals + score / stage / signal mix."""
        items = []
        ps = insights.get('portfolio_summary') if insights else None
        if ps:
            ret = ps.get('portfolio_return_pct', 0)
            pnl_col = '#3fb950' if ret >= 0 else '#f85149'
            items += [
                ('Total Investment', f"₹{ps.get('total_investment', 0):,.0f}", 'cost basis', '#58a6ff'),
                ('Current Value', f"₹{ps.get('current_value', 0):,.0f}", f"{ps.get('total_stocks', 0)} stocks", '#58a6ff'),
                ('Total P&L', f"₹{ps.get('total_pnl', 0):,.0f}", 'unrealised', pnl_col),
                ('Portfolio Return', f"{ret:+.2f}%", 'vs buy price', pnl_col),
            ]
        if df is not None and not df.empty:
            if 'Composite_Score' in df.columns:
                avg = float(pd.to_numeric(df['Composite_Score'], errors='coerce').mean())
                items.append(('Avg Composite Score', f'{avg:.0f}', '0-100',
                              '#3fb950' if avg >= 65 else '#d29922' if avg >= 40 else '#f85149'))
            if 'Stage' in df.columns:
                st = pd.to_numeric(df['Stage'], errors='coerce')
                alloc = (pd.to_numeric(df['Allocation_Pct'], errors='coerce').fillna(0)
                         if 'Allocation_Pct' in df.columns else pd.Series(0.0, index=df.index))
                tot = float(alloc.sum()) or 1.0
                items.append(('Stage 2 · Advancing', int((st == 2).sum()),
                              f'{alloc[st == 2].sum() / tot * 100:.0f}% of capital', STAGE_COLORS[2]))
                items.append(('Stage 4 · Declining', int((st == 4).sum()),
                              f'{alloc[st == 4].sum() / tot * 100:.0f}% of capital', STAGE_COLORS[4]))
            if 'Signal' in df.columns:
                sig = df['Signal'].astype(str)
                b = int(sig.isin(['Strong Buy', 'Buy']).sum())
                sl = int(sig.isin(['Strong Sell', 'Sell']).sum())
                items.append(('Signals', f'{b} / {sl}', f'Buy / Sell · {int((sig == "Hold").sum())} Hold', '#a371f7'))
        return render_kpis(items) if items else ''

    def _generate_performance_highlights(self, insights: Dict) -> str:
        """Best / worst performer cards."""
        if not insights or 'performance' not in insights:
            return ""
        perf = insights['performance']
        best, worst = perf['best_performer'], perf['worst_performer']
        return render_kpis([
            ('🏆 Best Performer', symbol_link(best['symbol']), f"{best['return_pct']:+.2f}% return",
             '#3fb950' if best['return_pct'] >= 0 else '#f85149'),
            ('📉 Worst Performer', symbol_link(worst['symbol']), f"{worst['return_pct']:+.2f}% return",
             '#3fb950' if worst['return_pct'] >= 0 else '#f85149'),
        ])

    def _generate_portfolio_verdict(self, analysis_df: pd.DataFrame, insights: Dict) -> str:
        """Portfolio Verdict card: average composite score + signal mix."""
        if analysis_df.empty or 'Composite_Score' not in analysis_df.columns:
            return ""
        avg_score = float(pd.to_numeric(analysis_df['Composite_Score'], errors='coerce').mean())
        sig = analysis_df['Signal'].astype(str) if 'Signal' in analysis_df.columns else pd.Series(dtype=str)
        buy_count = int(sig.isin(['Strong Buy', 'Buy']).sum())
        sell_count = int(sig.isin(['Strong Sell', 'Sell']).sum())
        hold_count = int((sig == 'Hold').sum())
        score_color = '#3fb950' if avg_score >= 65 else '#d29922' if avg_score >= 40 else '#f85149'
        verdict_text = ('Portfolio is in strong shape — keep riding winners' if avg_score >= 65 else
                        'Portfolio is mixed — prune weak positions and monitor closely' if avg_score >= 40 else
                        'Portfolio needs urgent attention — several positions are deteriorating')
        return f"""
    <div class="chart-container" style="border-left:5px solid {score_color}">
        <div style="display:flex;gap:24px;align-items:center;flex-wrap:wrap">
            <div style="text-align:center;min-width:110px">
                <div style="font-size:2.6em;font-weight:bold;color:{score_color}">{avg_score:.0f}</div>
                <div style="color:#8b949e;font-size:0.85em">Avg Composite Score</div>
            </div>
            <div style="flex:1;min-width:250px">
                <p style="font-size:1.1em;margin:0 0 6px 0"><strong>🎯 {verdict_text}</strong></p>
                <p style="margin:0;color:#8b949e">Signals: <span class="positive">{buy_count} Buy</span> |
                    <span class="neutral">{hold_count} Hold</span> | <span class="negative">{sell_count} Sell</span></p>
                <p style="margin:6px 0 0;color:#8b949e;font-size:0.85em">Score = Relative Strength vs NIFTY 500, Trend,
                    Momentum (Minervini stage), Risk (Sharpe/Sortino) and Value/Volume. Signals combine the score with
                    trend/stage confirmations (Buy requires Stage 1/2).</p>
            </div>
        </div>
    </div>
"""

    def _generate_top_actions(self, df: pd.DataFrame, n: int = 5) -> str:
        """Top-N add candidates and bottom-N review candidates by composite score."""
        if df.empty or 'Composite_Score' not in df.columns:
            return ""
        d = df.assign(_score=pd.to_numeric(df['Composite_Score'], errors='coerce')).dropna(subset=['_score'])

        def chips(sub, color):
            out = []
            for _, r in sub.iterrows():
                stage = f" · S{int(r['Stage'])}" if 'Stage' in r and pd.notna(r.get('Stage')) else ''
                label = f"{r['_score']:.0f}{stage}"
                out.append(f"{symbol_link(r['Symbol'])} {tag_pill(label, color)}")
            return ' &nbsp; '.join(out)

        top = d.nlargest(n, '_score')
        bottom = d.nsmallest(n, '_score')
        return f"""
    <div class="section">
        <h3>⚡ Top Actions</h3>
        <p style="margin:6px 0"><strong class="positive">Highest scores (consider adding):</strong> {chips(top, '#3fb950')}</p>
        <p style="margin:6px 0"><strong class="negative">Lowest scores (review / exit):</strong> {chips(bottom, '#f85149')}</p>
    </div>
"""

    def _generate_charts_section(self, charts: Dict) -> str:
        """One sub-tab per chart (avoids a long vertical stack of charts)."""
        chart_titles = {
            'allocation': '🥧 Allocation',
            'returns': '📊 Returns',
            'risk_return': '🎯 Risk vs Return',
            'cumulative': '📈 Cumulative',
            'technical_summary': '🧭 Stage & Signal',
        }
        tabs = []
        for key, title in chart_titles.items():
            fig = charts.get(key) if charts else None
            if fig is None:
                continue
            body = fig.to_html(full_html=False, include_plotlyjs=False, div_id=f"{key}-chart",
                               config={'responsive': True, 'displaylogo': False})
            tabs.append((title, f'<div class="chart-container">{body}</div>', None))
        return render_tabs('prc', tabs) if tabs else ''

    def _generate_analysis_table(self, analysis_df: pd.DataFrame) -> str:
        """Holdings table with Signal/Stage chip filters and Action Center links."""
        if analysis_df.empty or 'Symbol' not in analysis_df.columns:
            return ""
        df = analysis_df
        if 'volatility' in df.columns:
            df = df.assign(volatility=self._vol_pct(df['volatility']))
        price_col = 'CMP' if 'CMP' in df.columns else 'current_price' if 'current_price' in df.columns else None
        alloc_col = 'Allocation_Pct' if 'Allocation_Pct' in df.columns else 'Percentage_Allocation' if 'Percentage_Allocation' in df.columns else None

        def num(v):
            v = pd.to_numeric(v, errors='coerce')
            return None if pd.isna(v) else float(v)

        def signed(v, suffix='%'):
            return '—' if v is None else {'text': f'{v:+.2f}{suffix}', 'class': 'positive' if v >= 0 else 'negative'}

        # (header, column, formatter)
        spec = [
            ('Price', price_col, lambda v: '—' if v is None else f'₹{v:,.2f}'),
            ('Return %', 'Profit_Loss_Pct', signed),
            ('P&L ₹', 'Profit/Loss', lambda v: '—' if v is None else {'text': f'{v:,.0f}', 'class': 'positive' if v >= 0 else 'negative'}),
            ('Alloc %', alloc_col, lambda v: '—' if v is None else f'{v:.2f}'),
            ('Score', 'Composite_Score', lambda v: '—' if v is None else f'{v:.0f}'),
            ('TT', 'TT_Score', lambda v: '—' if v is None else f'{v:.0f}/8'),
            ('RS', 'RS', lambda v: signed(v, '')),
            ('1M %', '1M%', signed),
            ('RSI', 'rsi' if 'rsi' in df.columns else 'RSI', lambda v: '—' if v is None else f'{v:.1f}'),
            ('Volatility', 'volatility', lambda v: '—' if v is None else f'{v:.1f}%'),
        ]
        spec = [x for x in spec if x[1] and x[1] in df.columns]
        has_stage, has_signal = 'Stage' in df.columns, 'Signal' in df.columns

        columns = ['Symbol'] + [h for h, _, _ in spec]
        if has_stage:
            columns.insert(1, 'Stage')
        if has_signal:
            columns.insert(2 if has_stage else 1, 'Signal')

        order = df.sort_values('Composite_Score', ascending=False) if 'Composite_Score' in df.columns else df
        rows, attrs = [], []
        stage_n, sig_n = {}, {}
        for _, r in order.iterrows():
            tags = []
            row = [{'text': symbol_link(r['Symbol']), 'html': True}]
            if has_stage:
                st = int(r['Stage']) if pd.notna(r.get('Stage')) else 0
                stage_n[st] = stage_n.get(st, 0) + 1
                row.append({'text': f'S{st}' if st else '—', 'class': f'st{st}'})
                tags.append(f's{st}')
            if has_signal:
                sig = str(r.get('Signal') or '')
                if sig:
                    sig_n[sig] = sig_n.get(sig, 0) + 1
                    tags.append(_tag(sig))
                row.append({'text': tag_pill(sig, SIGNAL_COLORS.get(sig, '#8b949e')) if sig else '', 'html': True})
            row += [fmt(num(r.get(col))) for _, col, fmt in spec]
            rows.append(row)
            attrs.append({'data-tags': ' '.join(tags), 'data-sym': base_symbol(r['Symbol'])})

        groups = []
        if sig_n:
            groups.append(('Signal', [(_tag(k), k, sig_n[k], SIGNAL_COLORS.get(k, '#8b949e'))
                                      for k in SIGNAL_COLORS if k in sig_n]))
        if stage_n:
            groups.append(('Stage', [(f's{k}', f'S{k}', stage_n[k], STAGE_COLORS.get(k, '#8b949e'))
                                     for k in sorted(stage_n) if k]))
        bar = render_filter_bar('pr-holdings', groups) if groups else ''
        return bar + render_table(columns, rows, table_id='pr-holdings', row_attrs=attrs)

    def _get_html_footer(self) -> str:
        """Get HTML footer"""
        return """
    <div class="footer">
        Generated by Portfolio Analysis System &bull; Not investment advice
    </div>
</div>
</body>
</html>
"""


STAGE_COLORS = {0: '#8b949e', 1: '#8b949e', 2: '#3fb950', 3: '#d29922', 4: '#f85149'}
SIGNAL_COLORS = {'Strong Buy': '#3fb950', 'Buy': '#56d364', 'Hold': '#d29922', 'Sell': '#f0883e', 'Strong Sell': '#f85149'}


def _tag(text) -> str:
    return str(text).strip().lower().replace(' ', '-')


if __name__ == "__main__":
    # Test the HTML report generator
    print("🧪 Testing HTML Report Generator...")
    
    # Create sample data
    sample_data = pd.DataFrame({
        'Symbol': ['AEROFLEX.NS', 'WIPRO.NS', 'WONDERLA.NS'],
        'current_price': [175.50, 240.30, 820.75],
        'Profit_Loss_Pct': [15.5, -8.2, 22.1],
        'rsi': [65.2, 45.8, 72.3],
        'volatility': [0.25, 0.18, 0.35],
        'Allocation_Pct': [35.0, 40.0, 25.0]
    })
    
    sample_insights = {
        'portfolio_summary': {
            'total_stocks': 3,
            'total_investment': 100000,
            'current_value': 112000,
            'total_pnl': 12000,
            'portfolio_return_pct': 12.0
        },
        'performance': {
            'best_performer': {'symbol': 'WONDERLA.NS', 'return_pct': 22.1},
            'worst_performer': {'symbol': 'WIPRO.NS', 'return_pct': -8.2}
        }
    }
    
    generator = HTMLReportGenerator()
    
    # Create a simple chart for testing
    test_chart = go.Figure(data=[go.Bar(x=['A', 'B', 'C'], y=[1, 3, 2])])
    test_charts = {'allocation': test_chart}
    
    html_report = generator.generate_html_report(sample_data, sample_insights, test_charts)
    
    print("✅ Test HTML report generated in reports folder")
