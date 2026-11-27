#!/usr/bin/env python3
"""
Performance Bar Chart Report
=============================
Period returns (1W%, 1M%, 3M%, 6M%, 1Y%) for every holding, shown as ONE
interactive Plotly bar chart with period buttons and an Absolute / Relative
(vs NIFTY 500) toggle, plus a compact sortable/filterable table.

Period returns come from the comprehensive dataset and use trading-day
lookbacks of 5 / 21 / 63 / 126 / 252 bars (see
``TechnicalAnalyzer._calculate_period_returns``). Benchmark returns are
computed here with the same lookbacks from the cached NIFTY 500 series, so
"Relative" = stock return − benchmark return (percentage points, same
convention as RS).
"""

import json
import os
from datetime import datetime
from typing import Dict, Optional

import numpy as np
import pandas as pd

from report_style import (
    get_base_css, get_sortable_table_js, get_nav_bar, get_how_it_works,
    render_tabs, render_filter_bar, render_table, render_kpis, tag_pill, symbol_link, base_symbol,
)

PLOTLY_CDN = "https://cdn.plot.ly/plotly-3.1.0.min.js"


class PerformanceBarReport:
    """Generate an HTML report with period-return bars for each stock."""

    PERIOD_COLS = ['1W%', '1M%', '3M%', '6M%', '1Y%']
    PERIOD_LABELS = {'1W%': '1 Week', '1M%': '1 Month', '3M%': '3 Month', '6M%': '6 Month', '1Y%': '1 Year'}
    PERIOD_DAYS = {'1W%': 5, '1M%': 21, '3M%': 63, '6M%': 126, '1Y%': 252}
    STAGE_COLORS = {1: '#8b949e', 2: '#3fb950', 3: '#d29922', 4: '#f85149'}
    SIGNAL_COLORS = {'Strong Buy': '#3fb950', 'Buy': '#56d364', 'Hold': '#d29922',
                     'Sell': '#f0883e', 'Strong Sell': '#f85149'}

    def __init__(self, dataset: pd.DataFrame, benchmark_data: Optional[pd.DataFrame] = None,
                 benchmark_name: Optional[str] = None):
        """
        Args:
            dataset: comprehensive dataset (needs Symbol + period-return columns).
            benchmark_data: optional benchmark OHLCV frame / close Series. If
                omitted, the cached NIFTY 500 pickle is read (no network).
            benchmark_name: display name (defaults to config rs_benchmark_name).
        """
        self.dataset = dataset.copy()
        self.benchmark_symbol, cfg_name, cache_dir = self._benchmark_config()
        self.benchmark_name = benchmark_name or cfg_name
        if benchmark_data is None:
            benchmark_data = self._load_cached_benchmark(cache_dir)
        self.benchmark_returns = self.compute_benchmark_returns(benchmark_data)

    # ------------------------------------------------------------------ #
    #  Benchmark                                                          #
    # ------------------------------------------------------------------ #
    @staticmethod
    def _benchmark_config():
        try:
            from config_manager import get_config
            cfg = get_config()
            return (cfg.get_setting('benchmark_settings.rs_benchmark_index', '^CRSLDX'),
                    cfg.get_setting('benchmark_settings.rs_benchmark_name', 'NIFTY 500'),
                    cfg.get_setting('system_settings.cache_directory', 'price_cache'))
        except Exception:
            return '^CRSLDX', 'NIFTY 500', 'price_cache'

    def _load_cached_benchmark(self, cache_dir: str):
        path = os.path.join(cache_dir, f"{self.benchmark_symbol}_data.pkl")
        try:
            return pd.read_pickle(path) if os.path.exists(path) else None
        except Exception:
            return None

    @classmethod
    def compute_benchmark_returns(cls, data) -> Dict[str, float]:
        """Benchmark % returns with the same trading-day lookbacks as the stocks."""
        if data is None:
            return {}
        if isinstance(data, pd.DataFrame):
            if data.empty or 'close' not in data.columns:
                return {}
            df = data.set_index('date') if 'date' in data.columns else data
            closes = df['close']
        else:
            closes = data
        closes = pd.to_numeric(closes, errors='coerce')
        try:
            closes.index = pd.to_datetime(closes.index)
            closes = closes.sort_index()
        except Exception:
            pass
        closes = closes.dropna()
        out: Dict[str, float] = {}
        for col, days in cls.PERIOD_DAYS.items():
            if len(closes) > days and closes.iloc[-(days + 1)] > 0:
                out[col] = round(float((closes.iloc[-1] / closes.iloc[-(days + 1)] - 1) * 100), 2)
        return out

    # ------------------------------------------------------------------ #
    #  Public API                                                         #
    # ------------------------------------------------------------------ #
    def generate_report(self, timestamp: str = None) -> str:
        """Build and save the performance bar chart HTML report. Returns the file path."""
        if timestamp is None:
            timestamp = datetime.now().strftime('%Y%m%d')
        output_path = f'reports/performance_bar_chart_{timestamp}.html'

        df = self._prepare(self.dataset)
        html = self._build_html(df, timestamp)

        os.makedirs('reports', exist_ok=True)
        with open(output_path, 'w', encoding='utf-8') as f:
            f.write(html)
        print(f"   📊 Performance bar chart report: {output_path}")
        return output_path

    # ------------------------------------------------------------------ #
    #  Helpers                                                            #
    # ------------------------------------------------------------------ #
    def _prepare(self, df: pd.DataFrame) -> pd.DataFrame:
        df = df.copy()
        for col in self.PERIOD_COLS:
            df[col] = pd.to_numeric(df[col], errors='coerce').fillna(0.0) if col in df.columns else 0.0
            bench = self.benchmark_returns.get(col)
            df[f'{col}_rel'] = (df[col] - bench) if bench is not None else np.nan
        return df.sort_values('1W%', ascending=False).reset_index(drop=True)

    @staticmethod
    def _cell(v, suffix='%'):
        if v is None or (isinstance(v, float) and np.isnan(v)):
            return {'text': '—'}
        return {'text': f'{v:+.2f}{suffix}', 'class': 'positive' if v >= 0 else 'negative'}

    def _chart_payload(self, df: pd.DataFrame) -> Dict:
        has_rel = bool(self.benchmark_returns)
        payload = {
            'sym': [base_symbol(s) for s in df.get('Symbol', [])],
            'stage': [int(s) if pd.notna(s) else 0 for s in df.get('Stage', pd.Series([0] * len(df)))],
            'abs': {c: [round(float(v), 2) for v in df[c]] for c in self.PERIOD_COLS},
            'rel': ({c: [round(float(v), 2) for v in df[f'{c}_rel']] for c in self.PERIOD_COLS} if has_rel else {}),
            'bench': self.benchmark_returns,
            'labels': self.PERIOD_LABELS,
        }
        return payload

    def _build_html(self, df: pd.DataFrame, timestamp: str) -> str:
        n = len(df)
        bench = self.benchmark_returns
        bname = self.benchmark_name
        avg = {c: float(df[c].mean()) if n else 0.0 for c in self.PERIOD_COLS}

        # KPIs: breadth + average vs benchmark
        kpis = [('Stocks', n, f'{int((df["1W%"] > 0).sum())} up / {int((df["1W%"] < 0).sum())} down this week', '#58a6ff')]
        for c in self.PERIOD_COLS:
            b = bench.get(c)
            sub = (f'{bname} {b:+.2f}% · {int((df[c] > b).sum())}/{n} beat' if b is not None
                   else f'{int((df[c] > 0).sum())}/{n} positive')
            kpis.append((f'Avg {self.PERIOD_LABELS[c]}', f'{avg[c]:+.2f}%', sub, '#3fb950' if avg[c] >= 0 else '#f85149'))
        kpi_html = render_kpis(kpis)

        # Chart tab
        period_btns = ''.join(
            f"<button class='ui-chip{' active' if c == '1M%' else ''}' data-pb='period' data-v='{c}' "
            f"onclick=\"pbSet('period','{c}')\">{self.PERIOD_LABELS[c]}</button>" for c in self.PERIOD_COLS)
        mode_btns = ("<button class='ui-chip active' data-pb='mode' data-v='abs' onclick=\"pbSet('mode','abs')\">Absolute</button>"
                     + (f"<button class='ui-chip' data-pb='mode' data-v='rel' onclick=\"pbSet('mode','rel')\">Relative vs {bname}</button>"
                        if bench else ''))
        chart_html = (f"<div class='ui-filter' style='position:static'><div class='grp'><span class='lbl'>Period</span>{period_btns}</div>"
                      f"<div class='grp'><span class='lbl'>Mode</span>{mode_btns}</div>"
                      f"<div class='grp'><span class='lbl'>Colour</span>"
                      f"<button class='ui-chip active' data-pb='color' data-v='sign' onclick=\"pbSet('color','sign')\">+/−</button>"
                      f"<button class='ui-chip' data-pb='color' data-v='stage' onclick=\"pbSet('color','stage')\">Stage</button></div></div>"
                      "<div id='perfChart' style='height:560px'></div>"
                      "<p class='sort-hint'>Bars sorted by the selected period. Dotted line = benchmark return (Absolute mode). "
                      "Drag to zoom; double-click to reset.</p>")

        # Table tab
        columns = ['Symbol', 'CMP'] + [self.PERIOD_LABELS[c] for c in self.PERIOD_COLS]
        if bench:
            columns += [f'{self.PERIOD_LABELS[c]} vs {bname}' for c in self.PERIOD_COLS]
        columns += ['Stage', 'Signal', 'Swing']
        rows, attrs = [], []
        stage_counts, sig_counts = {}, {}
        for _, r in df.iterrows():
            stage = int(r['Stage']) if 'Stage' in df.columns and pd.notna(r.get('Stage')) else 0
            sig = str(r.get('Signal', '') or '')
            swing = str(r.get('Swing_Trend', '') or '')
            stage_counts[stage] = stage_counts.get(stage, 0) + 1
            if sig:
                sig_counts[sig] = sig_counts.get(sig, 0) + 1
            cmp = pd.to_numeric(r.get('CMP', 0), errors='coerce')
            row = [{'text': symbol_link(r.get('Symbol', '')), 'html': True},
                   f'{cmp:,.2f}' if pd.notna(cmp) else '—']
            row += [self._cell(float(r[c])) for c in self.PERIOD_COLS]
            if bench:
                row += [self._cell(float(r[f'{c}_rel'])) for c in self.PERIOD_COLS]
            row += [{'text': f'S{stage}' if stage else '—', 'class': f'st{stage}'},
                    {'text': tag_pill(sig, self.SIGNAL_COLORS.get(sig, '#8b949e')) if sig else '', 'html': True},
                    {'text': swing, 'class': 'positive' if swing == 'Bullish' else 'negative' if swing == 'Bearish' else 'neutral'}]
            rows.append(row)
            tags = [f's{stage}'] + ([sig.lower().replace(' ', '-')] if sig else [])
            beat = bench.get('3M%')
            if beat is not None and float(r['3M%']) > beat:
                tags.append('beat3m')
            attrs.append({'data-tags': ' '.join(tags), 'data-sym': base_symbol(r.get('Symbol', ''))})
        groups = [('Stage', [(f's{s}', f'S{s}', stage_counts[s], self.STAGE_COLORS.get(s, '#8b949e'))
                             for s in sorted(stage_counts) if s])]
        if sig_counts:
            groups.append(('Signal', [(k.lower().replace(' ', '-'), k, sig_counts[k], self.SIGNAL_COLORS.get(k, '#8b949e'))
                                      for k in self.SIGNAL_COLORS if k in sig_counts]))
        if bench.get('3M%') is not None:
            groups.append((f'vs {bname}', [('beat3m', 'Beat over 3M', sum('beat3m' in a['data-tags'] for a in attrs), '#3fb950')]))
        table_html = render_filter_bar('pb-table', groups) + render_table(columns, rows, table_id='pb-table', row_attrs=attrs)

        guide = get_how_it_works('How This Report Works', [
            ('Period Returns', '1W/1M/3M/6M/1Y = % change vs the close 5/21/63/126/252 trading days ago'),
            ('Relative', f'Stock return − {bname} return over the same lookback (percentage points). Positive = outperformed the market'),
            ('Chart', 'Pick a period and Absolute/Relative mode; bars re-sort automatically. Colour by sign or by Minervini stage'),
            ('Swing Trading', 'Use 1W/1M to spot momentum shifts; stocks flipping from red to green may signal entries'),
            ('Long-Term View', '6M/1Y reveal sustained trends; persistent negative relative returns = laggards to trim/exit'),
            ('Table', 'Filter by stage/signal or "Beat over 3M"; click a symbol to open the Action Center'),
        ])

        tabs = render_tabs('pb', [('📊 Chart', chart_html, None), ('📋 Table', table_html, n), ('📖 Guide', guide, None)])
        payload = json.dumps(self._chart_payload(df), separators=(',', ':'))

        return f"""<!DOCTYPE html>
<html lang="en">
<head>
<meta charset="UTF-8">
<meta name="viewport" content="width=device-width, initial-scale=1.0">
<title>Performance Bar Chart - {timestamp}</title>
<script src="{PLOTLY_CDN}"></script>
<style>{get_base_css()}
.st1 {{ color:#8b949e; }} .st2 {{ color:#3fb950; }} .st3 {{ color:#d29922; }} .st4 {{ color:#f85149; }}
</style>
<script>{get_sortable_table_js()}</script>
</head>
<body>
{get_nav_bar('Performance Bar Chart')}
<div class="container">
<h1>📊 Period Returns</h1>
<p class="subtitle">{n} holdings · benchmark {bname} · Generated {datetime.now().strftime('%Y-%m-%d %H:%M')}</p>
{kpi_html}
{tabs}
<div class="footer">Performance Bar Chart Report &bull; Portfolio Analysis System</div>
</div>
<script>
const PB = {payload};
const PB_STAGE = {{0:'#8b949e',1:'#8b949e',2:'#3fb950',3:'#d29922',4:'#f85149'}};
const pbState = {{period:'1M%', mode:'abs', color:'sign'}};
function pbSet(k, v) {{
  pbState[k] = v;
  document.querySelectorAll('[data-pb="'+k+'"]').forEach(b => b.classList.toggle('active', b.dataset.v === v));
  pbDraw();
}}
function pbDraw() {{
  const src = (pbState.mode === 'rel' && PB.rel[pbState.period]) ? PB.rel : PB.abs;
  const vals = src[pbState.period];
  const idx = vals.map((v, i) => i).sort((a, b) => vals[b] - vals[a]);
  const x = idx.map(i => PB.sym[i]), y = idx.map(i => vals[i]);
  const colors = idx.map(i => pbState.color === 'stage' ? PB_STAGE[PB.stage[i]] : (vals[i] >= 0 ? '#3fb950' : '#f85149'));
  const label = PB.labels[pbState.period] + (pbState.mode === 'rel' ? ' vs {bname} (pp)' : ' return (%)');
  const shapes = [];
  const b = PB.bench[pbState.period];
  if (pbState.mode === 'abs' && b !== undefined) shapes.push({{type:'line', xref:'paper', x0:0, x1:1, y0:b, y1:b,
      line:{{color:'#58a6ff', width:1.5, dash:'dot'}}}});
  Plotly.react('perfChart', [{{type:'bar', x:x, y:y, marker:{{color:colors}},
      customdata: idx.map(i => 'S' + PB.stage[i]),
      hovertemplate:'<b>%{{x}}</b><br>%{{y:+.2f}}%<br>%{{customdata}}<extra></extra>'}}], {{
    template:'plotly_dark', paper_bgcolor:'#161b22', plot_bgcolor:'#0d1117', font:{{color:'#c9d1d9'}},
    hovermode:'closest', margin:{{t:30, b:90, l:55, r:20}}, height:560, shapes:shapes,
    title:{{text:label + (b !== undefined && pbState.mode === 'abs' ? ' · {bname} ' + (b>=0?'+':'') + b.toFixed(2) + '%' : ''), font:{{size:14}}}},
    xaxis:{{tickangle:-90, tickfont:{{size:8}}, dtick:1, automargin:true, gridcolor:'#21262d', showspikes:true, spikemode:'across', spikesnap:'cursor',
           spikethickness:1, spikedash:'dot', spikecolor:'#8b949e'}},
    yaxis:{{title:{{text:label}}, gridcolor:'#21262d', zerolinecolor:'#484f58', showspikes:true, spikemode:'across',
           spikesnap:'cursor', spikethickness:1, spikedash:'dot', spikecolor:'#8b949e'}},
    legend:{{bgcolor:'rgba(22,27,34,0.9)'}}
  }}, {{responsive:true, displaylogo:false}});
}}
document.addEventListener('DOMContentLoaded', pbDraw);
</script>
</body>
</html>"""
