#!/usr/bin/env python3
"""
Relative Rotation Graph (RRG) Analyzer
======================================
Weekly JdK-style RRG of every holding against the configured benchmark
(NIFTY 500 by default), with selectable 3-week / 6-week tails.

Calculation (weekly closes, Friday-anchored, stock & benchmark date-aligned):
    RS           = 100 * Stock / Benchmark
    RS-Ratio     = 100 + z-score(RS, N)                 (trend of relative strength)
    RS-Momentum  = 100 + z-score(ROC1(RS-Ratio), N)     (rate of change of RS-Ratio)
    z-score(x,N) = (x - SMA(x,N)) / StdDev(x,N, ddof=0)

Quadrants (centre = 100,100):
    Leading   (Ratio >= 100, Mom >= 100)   Weakening (Ratio >= 100, Mom < 100)
    Lagging   (Ratio <  100, Mom <  100)   Improving (Ratio <  100, Mom >= 100)
Normal clockwise rotation: Leading → Weakening → Lagging → Improving → Leading.

Enrichment: heading (direction of last weekly move), tail velocity, distance
from centre, weeks in quadrant, quadrant transitions, 4/13/26-week relative
performance, benchmark regime (vs 30-week SMA) and stage/signal/score/allocation
from the comprehensive dataset.

Output: rrg_analysis_YYYYMMDD.html
"""

import json
import math
import os
from datetime import date, datetime
from typing import Dict, List, Optional

import numpy as np
import pandas as pd

from config_manager import get_config
from data_utils import safe_float
from report_style import (
    get_base_css, get_sortable_table_js, get_nav_bar, get_how_it_works, render_table, html_escape,
    symbol_link,
)

QUADRANTS = {
    'Leading':   ('🟢', '#3fb950', 'rgba(63,185,80,0.08)'),
    'Weakening': ('🟡', '#d29922', 'rgba(210,153,34,0.08)'),
    'Lagging':   ('🔴', '#f85149', 'rgba(248,81,73,0.08)'),
    'Improving': ('🔵', '#58a6ff', 'rgba(88,166,255,0.08)'),
}
QUADRANT_ORDER = ['Leading', 'Improving', 'Weakening', 'Lagging']


def _base(sym: str) -> str:
    s = str(sym).upper()
    for suf in ('.NS', '.BO'):
        if s.endswith(suf):
            return s[: -len(suf)]
    return s


def _zscore(x: pd.Series, n: int) -> pd.Series:
    sd = x.rolling(n).std(ddof=0)
    return (x - x.rolling(n).mean()) / sd.replace(0, np.nan)


def quadrant_of(ratio: float, mom: float) -> str:
    if ratio >= 100:
        return 'Leading' if mom >= 100 else 'Weakening'
    return 'Improving' if mom >= 100 else 'Lagging'


def heading_deg(d_ratio: float, d_mom: float) -> float:
    """Direction of travel in degrees (0 = east/+Ratio, 90 = north/+Momentum)."""
    return (math.degrees(math.atan2(d_mom, d_ratio)) + 360.0) % 360.0


def heading_label(deg: float) -> str:
    return ['E', 'NE', 'N', 'NW', 'W', 'SW', 'S', 'SE'][int(((deg + 22.5) % 360) // 45)]


def weekly_close(df: pd.DataFrame, anchor: str = 'W-FRI') -> pd.Series:
    """Daily OHLCV frame (date index or 'date' column) -> weekly last close."""
    if df is None or df.empty or 'close' not in df.columns:
        return pd.Series(dtype=float)
    d = df.set_index('date') if 'date' in df.columns else df
    s = pd.Series(pd.to_numeric(d['close'], errors='coerce').values,
                  index=pd.to_datetime(d.index)).dropna()
    s = s[~s.index.duplicated(keep='last')].sort_index()
    return s.resample(anchor).last().dropna()


def compute_rrg(stock_close: pd.Series, bench_close: pd.Series, window: int = 14) -> pd.DataFrame:
    """Weekly RS-Ratio / RS-Momentum for one stock. Inputs are weekly closes."""
    aligned = pd.concat([stock_close.rename('s'), bench_close.rename('b')], axis=1, join='inner').dropna()
    if len(aligned) < 2 * window + 2:
        return pd.DataFrame()
    rs = 100.0 * aligned['s'] / aligned['b']
    ratio = 100.0 + _zscore(rs, window)
    roc = 100.0 * (ratio / ratio.shift(1) - 1.0)
    mom = 100.0 + _zscore(roc, window)
    out = pd.DataFrame({'close': aligned['s'], 'bench': aligned['b'], 'rs': rs,
                        'rs_ratio': ratio, 'rs_momentum': mom}).dropna()
    return out


class RRGAnalyzer:
    """Build weekly RRG metrics for all holdings vs the configured benchmark."""

    def __init__(self, historical_data: pd.DataFrame, benchmark_data: Optional[pd.DataFrame],
                 comprehensive_dataset: Optional[pd.DataFrame] = None):
        self.history = historical_data  # read-only reference
        self.benchmark = benchmark_data
        self.dataset = comprehensive_dataset if comprehensive_dataset is not None else pd.DataFrame()
        self.config = get_config()
        self.reports_dir = self.config.get_setting("system_settings.reports_directory", "reports")
        self.window = int(self.config.get_setting("rrg_settings.window_weeks", 14))
        tails = self.config.get_setting("rrg_settings.tail_weeks", [3, 6]) or [3, 6]
        self.tails = sorted({int(t) for t in tails if int(t) > 0}) or [3, 6]
        self.anchor = self.config.get_setting("rrg_settings.weekly_anchor", "W-FRI")
        self.bench_symbol = self.config.get_setting("benchmark_settings.rs_benchmark_index", "^CRSLDX")
        self.bench_name = self.config.get_setting("benchmark_settings.rs_benchmark_name", "NIFTY 500")

    # ------------------------------------------------------------------
    def _meta(self) -> Dict[str, Dict]:
        meta = {}
        if self.dataset is None or self.dataset.empty or 'Symbol' not in self.dataset.columns:
            return meta
        for _, r in self.dataset.iterrows():
            meta[_base(r.get('Symbol'))] = {
                'stage': r.get('Stage'), 'signal': str(r.get('Signal', '') or '—'),
                'score': safe_float(r.get('Composite_Score'), np.nan),
                'alloc': safe_float(r.get('Percentage_Allocation')),
            }
        return meta

    @staticmethod
    def _action(quadrant: str, head: float, stage) -> str:
        try:
            st = int(stage)
        except (TypeError, ValueError):
            st = 0
        if st == 4:
            return 'Exit / avoid (Stage 4)'
        ne = 0 <= head <= 90
        north = 0 <= head <= 180
        if quadrant == 'Leading':
            return 'Hold / add on dips' if ne else 'Hold — momentum cooling'
        if quadrant == 'Weakening':
            return 'Hold — re-accelerating' if north else 'Tighten stops / trim'
        if quadrant == 'Improving':
            return 'Accumulate on breakout' if ne else 'Watchlist'
        return 'Early turn — watchlist' if ne else 'Avoid / exit on rallies'

    def benchmark_regime(self) -> Dict:
        wb = weekly_close(self.benchmark, self.anchor)
        if len(wb) < 31:
            return {}
        sma10, sma30 = wb.rolling(10).mean(), wb.rolling(30).mean()
        last = float(wb.iloc[-1])
        ret = lambda k: (last / float(wb.iloc[-1 - k]) - 1) * 100 if len(wb) > k else np.nan
        slope_up = bool(sma30.iloc[-1] > sma30.iloc[-5])
        above = last > sma30.iloc[-1]
        regime = ('Bullish' if above and slope_up and sma10.iloc[-1] > sma30.iloc[-1]
                  else 'Bearish' if not above and not slope_up else 'Neutral')
        return {'last': last, 'date': wb.index[-1].date(), 'sma30': float(sma30.iloc[-1]),
                'above30': bool(above), 'slope_up': slope_up, 'regime': regime,
                'r4': ret(4), 'r13': ret(13), 'r26': ret(26)}

    def analyze(self) -> List[Dict]:
        """Return one dict per holding with RRG metrics and full tail path."""
        wb = weekly_close(self.benchmark, self.anchor)
        if wb.empty or self.history is None or self.history.empty or 'Symbol' not in self.history.columns:
            return []
        meta = self._meta()
        max_tail = max(self.tails)
        rows = []
        for sym, grp in self.history.groupby('Symbol', sort=True):
            rrg = compute_rrg(weekly_close(grp, self.anchor), wb, self.window)
            if len(rrg) < max_tail + 1:
                continue
            r, m = rrg['rs_ratio'].values, rrg['rs_momentum'].values
            quads = [quadrant_of(a, b) for a, b in zip(r, m)]
            q = quads[-1]
            weeks_in = 1
            for prev in reversed(quads[:-1]):
                if prev != q:
                    break
                weeks_in += 1
            head = heading_deg(r[-1] - r[-2], m[-1] - m[-2])
            steps = np.hypot(np.diff(r[-(max_tail + 1):]), np.diff(m[-(max_tail + 1):]))
            c, b = rrg['close'].values, rrg['bench'].values
            rel = lambda k: ((c[-1] / c[-1 - k]) / (b[-1] / b[-1 - k]) - 1) * 100 if len(c) > k else np.nan
            md = meta.get(_base(sym), {})
            rows.append({
                'symbol': str(sym), 'quadrant': q, 'rs_ratio': float(r[-1]), 'rs_momentum': float(m[-1]),
                'distance': float(math.hypot(r[-1] - 100, m[-1] - 100)),
                'heading': head, 'heading_label': heading_label(head),
                'velocity': float(steps[-min(3, len(steps)):].mean()),
                'weeks_in_quadrant': weeks_in,
                'prev_quadrants': {t: quads[-1 - t] for t in self.tails},
                'rel_4w': rel(4), 'rel_13w': rel(13), 'rel_26w': rel(26),
                'stage': md.get('stage'), 'signal': md.get('signal', '—'),
                'score': md.get('score', np.nan), 'alloc': md.get('alloc', 0.0),
                'action': self._action(q, head, md.get('stage')),
                'dates': [d.strftime('%Y-%m-%d') for d in rrg.index[-(max_tail + 1):]],
                'path_ratio': [float(x) for x in r[-(max_tail + 1):]],
                'path_mom': [float(x) for x in m[-(max_tail + 1):]],
                'as_of': rrg.index[-1].date(),
            })
        order = {k: i for i, k in enumerate(QUADRANT_ORDER)}
        rows.sort(key=lambda x: (order[x['quadrant']], -x['distance']))
        return rows

    # ------------------------------------------------------------------
    def _figure_html(self, rows: List[Dict]) -> str:
        import plotly.graph_objects as go
        if not rows:
            return "<p style='color:#8b949e'>Insufficient data for RRG chart.</p>"
        fig = go.Figure()
        meta = []
        t0 = min(self.tails)
        for t in [0] + self.tails:  # 0 = heads only
            for h in rows:
                color = QUADRANTS[h['quadrant']][1]
                rgb = tuple(int(color[i:i + 2], 16) for i in (1, 3, 5))
                xs, ys, ds = h['path_ratio'][-(t + 1):], h['path_mom'][-(t + 1):], h['dates'][-(t + 1):]
                k = len(xs)
                label = _base(h['symbol'])
                fade = [round(0.2 + 0.55 * i / max(k - 1, 1), 2) for i in range(k - 1)]
                fig.add_trace(go.Scatter(
                    x=xs, y=ys, mode='lines+markers', name=label, showlegend=False, visible=(t == t0),
                    line=dict(color=f"rgba({rgb[0]},{rgb[1]},{rgb[2]},0.45)", width=1.1, dash='dot'),
                    marker=dict(size=[3] * (k - 1) + [9], color=color, opacity=fade + [1.0],
                                line=dict(color=['rgba(0,0,0,0)'] * (k - 1) + ['#e6edf3'],
                                          width=[0] * (k - 1) + [1])),
                    text=[''] * (k - 1) + [label], textposition='top center',
                    textfont=dict(size=10, color='#e6edf3', family='Inter, Segoe UI, sans-serif'),
                    customdata=[[d, quadrant_of(x, y)] for d, x, y in zip(ds, xs, ys)],
                    hoverlabel=dict(bgcolor='#161b22', bordercolor=color, font=dict(color='#e6edf3')),
                    hovertemplate=(f"<b>{html_escape(label)}</b> · %{{customdata[1]}}<br>%{{customdata[0]}}<br>"
                                   "RS-Ratio <b>%{x:.2f}</b> · RS-Mom <b>%{y:.2f}</b><br>"
                                   f"{html_escape(h['heading_label'])} {h['heading']:.0f}° · {html_escape(h['action'])}"
                                   "<extra></extra>"),
                ))
                meta.append({'s': label, 'q': h['quadrant'], 't': t})
        span = max([abs(v - 100) for h in rows for v in h['path_ratio'][-(t0 + 1):] + h['path_mom'][-(t0 + 1):]]
                   + [1.0]) * 1.12
        big = 1000
        for qn, (x0, x1, y0, y1) in {'Leading': (100, big, 100, big), 'Weakening': (100, big, -big, 100),
                                     'Lagging': (-big, 100, -big, 100), 'Improving': (-big, 100, 100, big)}.items():
            fig.add_shape(type='rect', x0=x0, x1=x1, y0=y0, y1=y1, fillcolor=QUADRANTS[qn][2],
                          line=dict(width=0), layer='below')
        for qn, (px, py, xa, ya) in {'Leading': (0.99, 0.99, 'right', 'top'), 'Weakening': (0.99, 0.01, 'right', 'bottom'),
                                     'Lagging': (0.01, 0.01, 'left', 'bottom'), 'Improving': (0.01, 0.99, 'left', 'top')}.items():
            fig.add_annotation(xref='paper', yref='paper', x=px, y=py, xanchor=xa, yanchor=ya, showarrow=False,
                               text=f"<b>{qn.upper()}</b>", opacity=0.55,
                               font=dict(color=QUADRANTS[qn][1], size=18, family='Inter, Segoe UI, sans-serif'))
        for kw in ({'x0': 100, 'x1': 100, 'y0': -big, 'y1': big}, {'x0': -big, 'x1': big, 'y0': 100, 'y1': 100}):
            fig.add_shape(type='line', line=dict(color='#484f58', width=1, dash='dash'), layer='below', **kw)
        axis = dict(zeroline=False, showline=False, gridcolor='rgba(48,54,61,0.45)', tickfont=dict(color='#8b949e'),
                    showspikes=True, spikemode='across', spikesnap='cursor', spikethickness=1,
                    spikedash='dot', spikecolor='#8b949e')
        fig.update_layout(
            template='plotly_dark', paper_bgcolor='#161b22', plot_bgcolor='#0d1117',
            font=dict(color='#c9d1d9', family='Inter, Segoe UI, sans-serif'), hovermode='closest',
            height=760, margin=dict(l=55, r=20, t=20, b=50), showlegend=False,
            legend=dict(bgcolor='rgba(22,27,34,0.9)'),
            xaxis=dict(title='JdK RS-Ratio →', range=[100 - span, 100 + span], **axis),
            yaxis=dict(title='JdK RS-Momentum →', range=[100 - span, 100 + span], **axis),
        )
        cfg = {'displaylogo': False, 'responsive': True,
               'modeBarButtonsToRemove': ['lasso2d', 'select2d', 'autoScale2d']}
        chart = fig.to_html(include_plotlyjs='cdn', full_html=False, div_id='rrg-chart', config=cfg)
        return chart + f"<script>window.RRG_META={json.dumps(meta)};window.RRG_TAIL={t0};</script>"

    def _controls_html(self, rows: List[Dict]) -> str:
        chips = "<button class='chip active' data-all onclick='rrgAll()'>All</button>"
        for qn in QUADRANT_ORDER:
            icon, color, _ = QUADRANTS[qn]
            cnt = sum(1 for h in rows if h['quadrant'] == qn)
            chips += (f"<button class='chip active' data-quad='{qn}' style='--c:{color}' "
                      f"onclick=\"rrgQuad('{qn}')\">{icon} {qn} <span class='cnt'>{cnt}</span></button>")
        tails = "<button class='chip' data-tail='0' onclick='rrgTail(0)'>Heads only</button>" + ''.join(f"<button class='chip{' active' if t == min(self.tails) else ''}' data-tail='{t}' "
                        f"onclick='rrgTail({t})'>{t}-week tail</button>" for t in self.tails)
        return f"""<div class='rrg-bar'>
  <div class='grp'><span class='lbl'>Quadrants</span>{chips}</div>
  <div class='grp'><span class='lbl'>Tail</span>{tails}
    <button class='chip' id='rrg-lbl' onclick='rrgLabels()'>Labels: Auto</button>
    <input id='rrg-search' type='search' placeholder='Symbols e.g. BSE, BEL' oninput='rrgSearch(this.value)'>
    <span id='rrg-count' class='lbl'></span></div>
</div>"""

    @staticmethod
    def _controls_js() -> str:
        return """
(function(){
  const ALL=['Leading','Improving','Weakening','Lagging'];
  const st={tail:window.RRG_TAIL||3, quads:new Set(ALL), labels:'auto', q:[]};
  const match=s=>!st.q.length||st.q.some(x=>s.toUpperCase().includes(x));
  function apply(){
    const gd=document.getElementById('rrg-chart'); const M=window.RRG_META||[];
    if(gd&&window.Plotly&&gd.data){
      const vis=M.map(m=>m.t===st.tail&&st.quads.has(m.q)&&match(m.s));
      const n=vis.filter(Boolean).length;
      const lbl=st.labels==='on'||(st.labels==='auto'&&n<=35);
      let span=1; vis.forEach((v,i)=>{if(!v)return;const d=gd.data[i];
        d.x.forEach(x=>span=Math.max(span,Math.abs(x-100)));d.y.forEach(y=>span=Math.max(span,Math.abs(y-100)));});
      span*=1.12;
      Plotly.update(gd,{visible:vis,mode:lbl?'lines+markers+text':'lines+markers'},
        {'xaxis.range':[100-span,100+span],'yaxis.range':[100-span,100+span]});
      document.getElementById('rrg-count').textContent=n+' on chart';
      document.getElementById('rrg-lbl').textContent='Labels: '+(st.labels==='auto'?'Auto':st.labels==='on'?'On':'Off');
    }
    let shown=0;
    document.querySelectorAll('#rrg-table tbody tr').forEach(tr=>{
      const ok=st.quads.has(tr.cells[1].textContent.trim())&&match(tr.cells[0].textContent.trim());
      tr.style.display=ok?'':'none'; if(ok)shown++;});
    const tc=document.getElementById('rrg-table-count'); if(tc)tc.textContent=shown+' rows';
    document.querySelectorAll('[data-quad]').forEach(b=>b.classList.toggle('active',st.quads.has(b.dataset.quad)));
    document.querySelectorAll('[data-all]').forEach(b=>b.classList.toggle('active',st.quads.size===ALL.length));
    document.querySelectorAll('[data-tail]').forEach(b=>b.classList.toggle('active',+b.dataset.tail===st.tail));
  }
  window.rrgQuad=q=>{ if(st.quads.size===ALL.length){st.quads=new Set([q]);}
    else if(st.quads.has(q)){st.quads.delete(q); if(!st.quads.size)st.quads=new Set(ALL);} else st.quads.add(q); apply(); };
  window.rrgAll=()=>{st.quads=new Set(ALL);apply();};
  window.rrgTail=t=>{st.tail=t;apply();};
  window.rrgLabels=()=>{st.labels={auto:'on',on:'off',off:'auto'}[st.labels];apply();};
  window.rrgSearch=v=>{st.q=v.split(',').map(x=>x.trim().toUpperCase()).filter(Boolean);apply();};
  let focusT=null;
  function focus(idx){
    const gd=document.getElementById('rrg-chart'); if(!gd||!gd.data)return;
    const op=gd.data.map((d,i)=>idx===null?1:(i===idx?1:0.12));
    Plotly.restyle(gd,{opacity:op});
  }
  window.addEventListener('load',()=>{
    const qs=new URLSearchParams(location.search).get('s');
    if(qs){const sb=document.getElementById('rrg-search'); if(sb){sb.value=qs;} st.q=qs.split(',').map(x=>x.trim().toUpperCase()).filter(Boolean);}
    apply();
    const gd=document.getElementById('rrg-chart'); if(!gd||!gd.on)return;
    gd.on('plotly_hover',e=>{clearTimeout(focusT);const i=e.points[0].curveNumber;focusT=setTimeout(()=>focus(i),60);});
    gd.on('plotly_unhover',()=>{clearTimeout(focusT);focusT=setTimeout(()=>focus(null),120);});
  });
})();
"""

    def _build_html(self, rows: List[Dict]) -> str:
        nav = get_nav_bar('Relative Rotation Graph')
        reg = self.benchmark_regime()
        as_of = rows[0]['as_of'] if rows else reg.get('date', '—')
        how = get_how_it_works('How This RRG Works', [
            ('Benchmark', f"{html_escape(self.bench_name)} ({html_escape(self.bench_symbol)}), weekly closes ({self.anchor})."),
            ('RS-Ratio (x)', f"100 + z-score of RS line (100×Stock/Benchmark) over {self.window} weeks. >100 = outperforming trend."),
            ('RS-Momentum (y)', f"100 + z-score of 1-week ROC of RS-Ratio over {self.window} weeks. >100 = relative trend accelerating."),
            ('Chart controls', f"Quadrant chips filter chart + table (click one to isolate, more to add). Tail: Heads only / {' / '.join(map(str, self.tails))}-week dotted path; outlined dot = latest week. Hover a stock to focus it; search to isolate symbols."),
            ('Heading', 'Direction of last weekly move. NE (0–90°) is the strongest; SW (180–270°) the weakest.'),
            ('Velocity / Distance', 'Avg weekly tail step (speed of rotation) and distance from 100,100 (strength of the move). Long, fast tails = conviction.'),
            ('Rotation', 'Typical clockwise cycle: Leading → Weakening → Lagging → Improving → Leading.'),
            ('Swing use', 'Prefer Improving→Leading heading NE in Stage 2; trim Leading→Weakening heading SW; avoid Lagging unless hooking NE.'),
        ])

        # Benchmark regime + quadrant cards
        cards = []
        if reg:
            rc = {'Bullish': '#3fb950', 'Bearish': '#f85149'}.get(reg['regime'], '#d29922')
            cards.append(
                f"<div class='qcard' style='border-left:4px solid {rc}'>"
                f"<div class='qtitle' style='color:{rc}'>📈 {html_escape(self.bench_name)}: {reg['regime']}</div>"
                f"<div class='qstat'>{reg['last']:,.1f} &bull; {'above' if reg['above30'] else 'below'} 30W SMA "
                f"({'rising' if reg['slope_up'] else 'falling'})</div>"
                f"<div class='qaction'>4W {reg['r4']:+.1f}% &bull; 13W {reg['r13']:+.1f}% &bull; 26W {reg['r26']:+.1f}%</div></div>")
        tot_alloc = sum(h['alloc'] for h in rows) or 0.0
        for qn in QUADRANT_ORDER:
            icon, color, _ = QUADRANTS[qn]
            hs = [h for h in rows if h['quadrant'] == qn]
            alloc = sum(h['alloc'] for h in hs)
            cards.append(
                f"<div class='qcard' style='border-left:4px solid {color}'>"
                f"<div class='qtitle' style='color:{color}'>{icon} {qn}</div>"
                f"<div class='qstat'>{len(hs)} holdings &bull; {alloc:.1f}% allocation</div></div>")
        if rows and tot_alloc > 0:
            cx = sum(h['rs_ratio'] * h['alloc'] for h in rows) / tot_alloc
            cy = sum(h['rs_momentum'] * h['alloc'] for h in rows) / tot_alloc
            pq = quadrant_of(cx, cy)
            cards.append(
                f"<div class='qcard' style='border-left:4px solid {QUADRANTS[pq][1]}'>"
                f"<div class='qtitle'>🎯 Portfolio centroid</div>"
                f"<div class='qstat'>Ratio {cx:.2f} &bull; Mom {cy:.2f} → {pq}</div>"
                f"<div class='qaction'>Allocation-weighted RRG position</div></div>")
        cards_html = f"<div class='qgrid'>{''.join(cards)}</div>"

        # Rotation alerts: quadrant changes vs shortest tail
        t0 = min(self.tails)
        moves = [h for h in rows if h['prev_quadrants'][t0] != h['quadrant']]
        alert_rows = [[
            {'text': f"<b>{html_escape(h['symbol'])}</b>", 'html': True},
            f"{h['prev_quadrants'][t0]} → {h['quadrant']}",
            {'text': f"{h['heading_label']} ({h['heading']:.0f}°)"},
            {'text': h['action']},
        ] for h in moves]
        alerts_html = (render_table(['Symbol', f'Transition ({t0}W)', 'Heading', 'Action'], alert_rows, sort_hint=False)
                       if alert_rows else "<p style='color:#8b949e'>No quadrant transitions in the last "
                                          f"{t0} weeks.</p>")

        def _cls(v):
            return 'positive' if v > 0 else 'negative' if v < 0 else 'neutral'

        def _pct(v):
            return {'text': '—'} if pd.isna(v) else {'text': f"{v:+.1f}%", 'class': _cls(v)}

        trows = []
        for h in rows:
            color = QUADRANTS[h['quadrant']][1]
            try:
                st = str(int(h['stage'])) if not pd.isna(h['stage']) else '—'
            except (TypeError, ValueError):
                st = '—'
            trows.append([
                {'text': symbol_link(h['symbol']), 'html': True},
                {'text': f"<span style='color:{color}'>{h['quadrant']}</span>", 'html': True},
                {'text': f"{h['rs_ratio']:.2f}", 'class': _cls(h['rs_ratio'] - 100)},
                {'text': f"{h['rs_momentum']:.2f}", 'class': _cls(h['rs_momentum'] - 100)},
                f"{h['heading_label']} {h['heading']:.0f}°",
                f"{h['velocity']:.2f}", f"{h['distance']:.2f}", str(h['weeks_in_quadrant']),
                *[h['prev_quadrants'][t] for t in self.tails],
                _pct(h['rel_4w']), _pct(h['rel_13w']), _pct(h['rel_26w']),
                st, h['signal'], '—' if pd.isna(h['score']) else f"{h['score']:.0f}",
                f"{h['alloc']:.1f}%", h['action'],
            ])
        cols = (['Symbol', 'Quadrant', 'RS-Ratio', 'RS-Mom', 'Heading', 'Velocity', 'Distance', 'Wks in Q']
                + [f'Q {t}W ago' for t in self.tails]
                + ['Rel 4W', 'Rel 13W', 'Rel 26W', 'Stage', 'Signal', 'Score', 'Alloc', 'Action'])
        table = render_table(cols, trows) if trows else "<p style='color:#8b949e'>No holdings with sufficient history.</p>"

        return f"""<!DOCTYPE html>
<html lang="en">
<head>
<meta charset="UTF-8"><meta name="viewport" content="width=device-width, initial-scale=1.0">
<title>Relative Rotation Graph</title>
<style>{get_base_css()}
  .qgrid {{ display:grid; grid-template-columns:repeat(auto-fit,minmax(200px,1fr)); gap:12px; margin:16px 0; }}
  .qcard {{ background:#161b22; padding:12px 14px; border-radius:8px; }}
  .qtitle {{ font-weight:bold; font-size:1.05em; margin-bottom:4px; }}
  .qstat {{ color:#c9d1d9; font-size:0.9em; margin-bottom:4px; }}
  .qaction {{ color:#8b949e; font-size:0.85em; }}
  .rrg-bar {{ position:sticky; top:42px; z-index:90; display:flex; flex-wrap:wrap; gap:10px 22px; align-items:center;
             background:rgba(13,17,23,0.92); backdrop-filter:blur(8px); border:1px solid #30363d; border-radius:12px;
             padding:10px 14px; margin:14px 0; }}
  .rrg-bar .grp {{ display:flex; flex-wrap:wrap; gap:6px; align-items:center; }}
  .rrg-bar .lbl {{ color:#8b949e; font-size:0.78em; text-transform:uppercase; letter-spacing:.06em; margin-right:4px; }}
  .chip {{ --c:#58a6ff; background:#161b22; color:#8b949e; border:1px solid #30363d; border-radius:999px;
          padding:5px 12px; font-size:0.85em; cursor:pointer; transition:all .15s ease; }}
  .chip:hover {{ border-color:var(--c); color:#e6edf3; }}
  .chip.active {{ background:color-mix(in srgb, var(--c) 18%, #161b22); border-color:var(--c); color:#e6edf3;
                 box-shadow:0 0 0 1px color-mix(in srgb, var(--c) 35%, transparent); }}
  .chip .cnt {{ background:#30363d; border-radius:999px; padding:0 7px; margin-left:4px; font-size:0.85em; }}
  #rrg-search {{ background:#0d1117; color:#e6edf3; border:1px solid #30363d; border-radius:999px; padding:5px 12px;
                min-width:190px; font-size:0.85em; }}
  #rrg-search:focus {{ outline:none; border-color:#58a6ff; }}
  .chart-card {{ background:#161b22; border:1px solid #30363d; border-radius:14px; padding:8px; }}
  @media (max-width:768px) {{ .rrg-bar {{ top:36px; }} #rrg-search {{ min-width:120px; }} }}
</style>
<script>{get_sortable_table_js()}</script>
</head>
<body>
{nav}
<div class="container">
<h1>🔄 Relative Rotation Graph vs {html_escape(self.bench_name)}</h1>
<p class="subtitle">Weekly RRG &bull; window {self.window}W &bull; data as of {as_of} &bull; generated {datetime.now().strftime('%Y-%m-%d %H:%M')}</p>
{how}
{cards_html}
{self._controls_html(rows)}
<div class="chart-card">{self._figure_html(rows)}</div>
<div class="section"><h2>⚡ Rotation Alerts</h2>{alerts_html}</div>
<div class="section"><h2>📋 RRG Metrics <span id="rrg-table-count" style="font-size:0.55em;color:#8b949e"></span></h2>
<p style="color:#8b949e;font-size:0.85em">Filtered by the quadrant chips / symbol search above.</p><div id="rrg-table">{table}</div></div>
<script>{self._controls_js()}</script>
</div>
</body>
</html>"""

    def generate_report(self) -> str:
        rows = self.analyze()
        os.makedirs(self.reports_dir, exist_ok=True)
        filepath = os.path.join(self.reports_dir, f"rrg_analysis_{date.today().strftime('%Y%m%d')}.html")
        with open(filepath, 'w', encoding='utf-8') as f:
            f.write(self._build_html(rows))
        counts = {q: sum(1 for h in rows if h['quadrant'] == q) for q in QUADRANT_ORDER}
        print(f"✅ RRG report saved: {filepath} ({len(rows)} holdings: "
              + ", ".join(f"{v} {k.lower()}" for k, v in counts.items()) + ")")
        return filepath
