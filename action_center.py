#!/usr/bin/env python3
"""
Action Center
=============
Single drill-down hub that answers "what needs my attention right now?" from
every perspective the system computes, one row per holding:

    action & priority  (RebalanceAdvisor: EXIT / TRIM / ADD / HOLD, P1-P3)
    alerts             (AlertEngine, consolidated, de-noised severity)
    trend              (Minervini stage + fresh stage change)
    rotation           (weekly RRG quadrant + heading vs NIFTY 500)
    risk               (chandelier stop, risk-to-stop, weight vs equal weight)
    setup              (distance to pivot, volatility contraction)

Tabs: Act now → Exit backlog → Protect → Opportunities → All holdings.
Every report's symbol links here (``?s=SYMBOL``); each row links back out to the
RRG / Alerts / Rebalance views pre-filtered to that symbol.

Also writes ``action_summary_YYYYMMDD.json`` consumed by the index page.

Output: action_center_YYYYMMDD.html
"""

import json
import os
from datetime import date, datetime
from typing import Dict, List, Optional

import pandas as pd

from alert_engine import AlertEngine
from config_manager import get_config
from rebalance_advisor import RebalanceAdvisor
from report_style import (
    get_base_css, get_sortable_table_js, get_nav_bar, get_how_it_works, render_table, render_tabs,
    render_filter_bar, render_kpis, tag_pill, base_symbol, html_escape, _slug,
)

SEV_COLOR = {'Critical': '#f85149', 'Warning': '#d29922', 'Info': '#58a6ff'}
ACT_COLOR = {'EXIT': '#f85149', 'TRIM': '#d29922', 'ADD': '#3fb950', 'HOLD': '#8b949e'}
QUAD_COLOR = {'Leading': '#3fb950', 'Improving': '#58a6ff', 'Weakening': '#d29922', 'Lagging': '#f85149'}
STAGE_COLOR = {1: '#8b949e', 2: '#3fb950', 3: '#d29922', 4: '#f85149'}
PROTECT_TYPES = {'Profit at Risk', 'Leadership Fading', 'Stop Breached', 'New Stage 3 — Topping',
                 'Below SMA 200 (fresh)', 'Relative Underperformance', 'Death Cross'}
OPPORTUNITY_TYPES = {'Breakout Setup', 'Rotating Into Leadership', 'Prime Uptrend', 'Volume Thrust',
                     'Reclaimed SMA 200', 'Golden Cross', 'Crossed Above SMA 50'}


def _num(v, default=0.0):
    try:
        return default if v is None or pd.isna(v) else float(v)
    except (TypeError, ValueError):
        return default


class ActionCenter:
    """Merge alerts, rebalance actions, trend and rotation into one prioritized view."""

    def __init__(self, comprehensive_dataset: pd.DataFrame, historical_data: Optional[pd.DataFrame] = None,
                 benchmark_data: Optional[pd.DataFrame] = None, risk_metrics: Optional[Dict] = None):
        self.dataset = comprehensive_dataset  # read-only reference
        self.history = historical_data
        self.benchmark = benchmark_data
        self.risk_metrics = risk_metrics or {}
        self.config = get_config()
        self.reports_dir = self.config.get_setting("system_settings.reports_directory", "reports")
        self.ts = date.today().strftime('%Y%m%d')

    # ------------------------------------------------------------------
    def build(self) -> List[Dict]:
        df = self.dataset
        if df is None or df.empty or 'Symbol' not in df.columns:
            return []
        engine = AlertEngine(df, self.history, self.benchmark)
        alerts = {e['symbol']: e for e in engine.consolidate()}
        actions = {it['symbol']: it for it in RebalanceAdvisor(df).build_suggestions()}
        n = len(df)
        rows = []
        for _, r in df.iterrows():
            sym = r['Symbol']
            al = alerts.get(sym, {'severity': None, 'types': [], 'details': []})
            ac = actions.get(sym, {'action': 'HOLD', 'priority': '', 'reason': '', 'target': None})
            risk = self.risk_metrics.get(base_symbol(sym), {})
            weight = _num(r.get('Weight_%'), _num(r.get('Percentage_Allocation')))
            stage = int(_num(r.get('Stage'), 0))
            types = set(al['types'])
            buckets = []
            if al['severity'] == 'Critical' or ac.get('priority') == 'P1':
                buckets.append('act-now')
            if ac['action'] == 'EXIT':
                buckets.append('exit')
            if ac['action'] == 'TRIM' or types & PROTECT_TYPES:
                buckets.append('protect')
            if ac['action'] == 'ADD' or (types & OPPORTUNITY_TYPES and stage in (1, 2)):
                buckets.append('opportunity')
            urgency = ({'Critical': 3, 'Warning': 1.5, 'Info': 0, None: 0}[al['severity']]
                       + {'P1': 3, 'P2': 1.5, 'P3': 0.5, '': 0}[ac.get('priority', '')]) * (1 + weight / (100 / n))
            rows.append({
                'symbol': sym, 'base': base_symbol(sym), 'weight': weight, 'rel_w': weight / (100 / n),
                'action': ac['action'], 'priority': ac.get('priority', ''), 'reason': ac.get('reason', ''),
                'severity': al['severity'], 'types': al['types'], 'details': al['details'],
                'stage': stage, 'stage_change': str(r.get('Stage_Change', '') or ''),
                'rrg': str(r.get('RRG_Quadrant', '') or '—'), 'heading': str(r.get('RRG_Heading_Label', '') or ''),
                'signal': str(r.get('Signal', '') or '—'), 'score': _num(r.get('Composite_Score'), 50),
                'cmp': _num(r.get('CMP')), 'stop': _num(r.get('Stop_Level')), 'rts': r.get('Risk_To_Stop_%'),
                'pivot_dist': r.get('Dist_To_Pivot_%'), 'pl_pct': r.get('Profit_Loss_Pct'),
                'industry': str(r.get('Industry', '') or '—'), 'swing': str(r.get('Swing_Trend', '') or '—'),
                'beta': _num(risk.get('beta')), 'risk_contrib_pct': _num(risk.get('risk_contrib_pct')),
                'top_risk': bool(risk.get('is_top_risk')),
                'buckets': buckets, 'urgency': round(urgency, 2),
            })
        rows.sort(key=lambda x: (-x['urgency'], -x['weight']))
        return rows

    def summary(self, rows: List[Dict]) -> Dict:
        def agg(b):
            sel = [r for r in rows if b in r['buckets']]
            return {'count': len(sel), 'weight': round(sum(r['weight'] for r in sel), 1),
                    'top': [r['base'] for r in sel[:6]]}
        regime = {}
        try:
            from rrg_analyzer import RRGAnalyzer
            regime = RRGAnalyzer(pd.DataFrame(), self.benchmark).benchmark_regime()
            regime = {k: (str(v) if k == 'date' else v) for k, v in regime.items()}
        except Exception:
            pass
        return {
            'date': self.ts, 'holdings': len(rows),
            'act_now': agg('act-now'), 'exit': agg('exit'), 'protect': agg('protect'), 'opportunity': agg('opportunity'),
            'stage4_weight': round(sum(r['weight'] for r in rows if r['stage'] == 4), 1),
            'below_stop_weight': round(sum(r['weight'] for r in rows if r['rts'] is not None and not pd.isna(r['rts']) and float(r['rts']) <= 0), 1),
            'rrg_lead_improve_weight': round(sum(r['weight'] for r in rows if r['rrg'] in ('Leading', 'Improving')), 1),
            'regime': regime,
        }

    # ------------------------------------------------------------------
    def generate_report(self) -> str:
        rows = self.build()
        summ = self.summary(rows)
        os.makedirs(self.reports_dir, exist_ok=True)
        path = os.path.join(self.reports_dir, f"action_center_{self.ts}.html")
        with open(path, 'w', encoding='utf-8') as f:
            f.write(self._build_html(rows, summ))
        with open(os.path.join(self.reports_dir, f"action_summary_{self.ts}.json"), 'w', encoding='utf-8') as f:
            json.dump(summ, f, indent=1, default=str)
        print(f"✅ Action Center saved: {path} (act now {summ['act_now']['count']}, exit {summ['exit']['count']}, "
              f"protect {summ['protect']['count']}, opportunities {summ['opportunity']['count']})")
        return path

    # ------------------------------------------------------------------
    def _links(self, r) -> str:
        b = html_escape(r['base'])
        tab = {'EXIT': 'exit', 'TRIM': 'trim', 'ADD': 'add'}.get(r['action'], 'hold')
        return (f"<a class='lnk' title='RRG' href='rrg_analysis_{self.ts}.html?s={b}'>🔄</a>"
                f"<a class='lnk' title='Alerts' href='alert_conditions_{self.ts}.html?s={b}&tab=alerts:all'>🚨</a>"
                f"<a class='lnk' title='Rebalance' href='rebalance_suggestions_{self.ts}.html?s={b}&tab=rebal:{tab}'>⚖️</a>")

    def _table(self, rows: List[Dict], tid: str, chips: bool = True) -> str:
        if not rows:
            return "<p style='color:#3fb950;padding:18px'>✅ Nothing in this bucket.</p>"
        body, attrs = [], []
        for r in rows:
            rts = r['rts']
            rts_txt = '—' if rts is None or pd.isna(rts) else f"{float(rts):+.1f}%"
            pdist = r['pivot_dist']
            pd_txt = '—' if pdist is None or pd.isna(pdist) else f"{float(pdist):.1f}%"
            sev = r['severity']
            alerts_html = ''.join(tag_pill(t, SEV_COLOR[s]) for s, t, _ in r['details']) or '—'
            why = ' • '.join([d for _, _, d in r['details'][:2]] + ([r['reason']] if r['reason'] else []))
            body.append([
                {'text': f"<b>{html_escape(r['base'])}</b>", 'html': True},
                {'text': f"<span style='color:{ACT_COLOR[r['action']]};font-weight:700'>{r['action']}</span>"
                         + (f" {tag_pill(r['priority'], SEV_COLOR['Critical'] if r['priority'] == 'P1' else '#d29922' if r['priority'] == 'P2' else '#8b949e')}" if r['priority'] else ''),
                 'html': True},
                {'text': alerts_html, 'html': True},
                f"{r['weight']:.2f}%",
                {'text': f"<span style='color:{STAGE_COLOR.get(r['stage'], '#8b949e')}'>S{r['stage'] or '—'}</span>"
                         + (f" {tag_pill(r['stage_change'], '#d29922')}" if r['stage_change'] else ''), 'html': True},
                {'text': f"<span style='color:{QUAD_COLOR.get(r['rrg'], '#8b949e')}'>{html_escape(r['rrg'])}</span> "
                         f"<span style='color:#8b949e'>{html_escape(r['heading'])}</span>", 'html': True},
                f"₹{r['cmp']:,.1f}", f"₹{r['stop']:,.0f}" if r['stop'] else '—',
                {'text': rts_txt, 'class': 'negative' if rts_txt.startswith('-') else ''},
                pd_txt, f"{r['beta']:.2f}" if r['beta'] else '—',
                {'text': f"{r['risk_contrib_pct']:.1f}%", 'class': 'negative' if r['top_risk'] else ''},
                html_escape(r['signal']), f"{r['score']:.0f}",
                {'text': ('—' if r['pl_pct'] is None or pd.isna(r['pl_pct'])
                         else f"{float(r['pl_pct']):+.1f}%"),
                 'class': ('' if r['pl_pct'] is None or pd.isna(r['pl_pct'])
                           else 'positive' if float(r['pl_pct']) > 0 else 'negative')},
                html_escape(r['industry']),
                {'text': self._links(r), 'html': True},
                {'text': html_escape(why), 'class': 'why'},
            ])
            tags = [r['action'].lower(), f"stage{r['stage']}", _slug(r['rrg']),
                    f"sev-{(sev or 'none').lower()}", (r['priority'] or 'p0').lower()] + [_slug(t) for t in r['types']]
            if r['top_risk']:
                tags.append('top-risk')
            tags += [f"b-{b}" for b in r['buckets']]
            attrs.append({'data-tags': ' '.join(tags), 'data-sym': r['base']})
        bar = ''
        if chips:
            cnt = lambda f: sum(1 for r in rows if f(r))
            groups = [
                ('Action', [(a.lower(), a, cnt(lambda r, a=a: r['action'] == a), ACT_COLOR[a])
                            for a in ('EXIT', 'TRIM', 'ADD', 'HOLD') if cnt(lambda r, a=a: r['action'] == a)]),
                ('Alert', [(f"sev-{s.lower()}", s, cnt(lambda r, s=s: r['severity'] == s), SEV_COLOR[s])
                           for s in ('Critical', 'Warning', 'Info') if cnt(lambda r, s=s: r['severity'] == s)]),
                ('Stage', [(f'stage{k}', f'S{k}', cnt(lambda r, k=k: r['stage'] == k), STAGE_COLOR[k])
                           for k in (1, 2, 3, 4) if cnt(lambda r, k=k: r['stage'] == k)]),
                ('RRG', [(_slug(q), q, cnt(lambda r, q=q: r['rrg'] == q), QUAD_COLOR[q])
                         for q in QUAD_COLOR if cnt(lambda r, q=q: r['rrg'] == q)]),
                ('Risk', [('top-risk', 'Top contributor', cnt(lambda r: r['top_risk']), '#f0883e')]
                 if cnt(lambda r: r['top_risk']) else []),
            ]
            bar = render_filter_bar(tid, [g for g in groups if g[1]])
        cols = ['Symbol', 'Action', 'Alerts', 'Weight', 'Stage', 'RRG', 'CMP', 'Stop', 'Risk→Stop', 'To pivot',
                'Beta', 'Risk contrib', 'Signal', 'Score', 'P&L', 'Industry', 'Drill', 'Why']
        return bar + render_table(cols, body, table_id=tid, row_attrs=attrs, sort_hint=False)

    def _build_html(self, rows: List[Dict], s: Dict) -> str:
        reg = s.get('regime') or {}
        rc = {'Bullish': '#3fb950', 'Bearish': '#f85149'}.get(reg.get('regime'), '#d29922')
        bench = self.config.get_setting("benchmark_settings.rs_benchmark_name", "NIFTY 500")
        kpis = render_kpis([
            ('🔥 Act now', s['act_now']['count'], f"{s['act_now']['weight']:.1f}% of capital", '#f85149', '?tab=ac:act-now'),
            ('🛑 Exit backlog', s['exit']['count'], f"{s['exit']['weight']:.1f}% of capital", '#f0883e', '?tab=ac:exit'),
            ('🛡 Protect', s['protect']['count'], f"{s['protect']['weight']:.1f}% of capital", '#d29922', '?tab=ac:protect'),
            ('🎯 Opportunities', s['opportunity']['count'], f"{s['opportunity']['weight']:.1f}% of capital", '#3fb950', '?tab=ac:opportunity'),
            (f'{bench} regime', reg.get('regime', '—'),
             f"{'above' if reg.get('above30') else 'below'} 30W SMA • 13W {reg.get('r13', 0):+.1f}%" if reg else '', rc),
            ('Stage 4 / below stop', f"{s['stage4_weight']:.0f}% / {s['below_stop_weight']:.0f}%", 'of capital', '#a371f7'),
        ])
        cnt = lambda key: sum(1 for r in rows if key in r['buckets'])
        guide = get_how_it_works('How the Action Center Works', [
            ('Act now', 'Critical alert (new Stage 4 within 5 sessions, fresh stop breach in Stage 3, material Stage-4 position) or a P1 rebalance action. Sorted by urgency × weight.'),
            ('Exit backlog', 'Rebalance EXIT (Stage 4, Strong Sell, Sell with breached stop, very low score). Work P1 → P3.'),
            ('Protect', 'TRIM actions plus warnings: profit at risk, leadership fading (RRG Leading→Weakening), fresh stop breach in Stage 1/2, new Stage 3, SMA 200 loss.'),
            ('Opportunities', 'ADD candidates and Stage 1/2 setups: breakout setups near pivot with volatility contraction, RRG Improving heading NE, prime uptrends, volume thrusts.'),
            ('Columns', 'Stop = Chandelier Exit (HH22 − 3×ATR22). Risk→Stop = downside to the stop. To pivot = % below the 30-session high. RRG = weekly quadrant & heading vs ' + bench + '.'),
            ('Drill', '🔄 RRG, 🚨 Alerts, ⚖️ Rebalance — each opens pre-filtered to the symbol. Symbols in every other report link back here.'),
        ])
        views = [('act-now', '🔥 Act now', '#f85149'), ('exit', '🛑 Exit backlog', '#f0883e'),
                 ('protect', '🛡 Protect', '#d29922'), ('opportunity', '🎯 Opportunities', '#3fb950'), ('all', '📋 All holdings', '#58a6ff')]
        vbtn = ''.join(
            f"<button class='ui-tab{' active' if k == 'act-now' else ''}' style='--c:{c}' data-view='{k}' onclick=\"acView('{k}')\">"
            f"{lbl}<span class='cnt'>{len(rows) if k == 'all' else cnt(k)}</span></button>" for k, lbl, c in views)
        hidden = ''.join(f"<button class='ui-chip' style='display:none' data-filter-for='ac-all' data-group='view' "
                         f"data-tag='b-{k}'></button>" for k, _, _ in views if k != 'all')
        tabs = (f"<div class='ui-tabs'>{vbtn}</div>{hidden}" + self._table(rows, 'ac-all')
                + f"<details class='compact'><summary>📖 How the Action Center works</summary>{guide}</details>")
        return f"""<!DOCTYPE html>
<html lang="en">
<head>
<meta charset="UTF-8"><meta name="viewport" content="width=device-width, initial-scale=1.0">
<title>Action Center</title>
<style>{get_base_css()}
  td.why {{ white-space:normal; min-width:340px; color:#8b949e; font-size:0.85em; }}
  a.lnk {{ text-decoration:none; margin-right:6px; font-size:1.05em; }}
</style>
<script>{get_sortable_table_js()}
function acView(v) {{
  document.querySelectorAll('[data-view]').forEach(b => b.classList.toggle('active', b.dataset.view === v));
  document.querySelectorAll('.ui-chip[data-group="view"]').forEach(c => c.classList.toggle('active', c.dataset.tag === 'b-' + v));
  uiFilter('ac-all');
}}
document.addEventListener('DOMContentLoaded', () => {{
  const p = new URLSearchParams(location.search);
  const t = (p.get('tab') || '').split(':')[1];
  acView(p.get('s') && !t ? 'all' : (t || 'act-now'));
}});
</script>
</head>
<body>
{get_nav_bar('Action Center')}
<div class="container">
<h1>🎯 Action Center</h1>
<p class="subtitle">What needs attention now — {len(rows)} holdings, every perspective in one row &bull; {datetime.now().strftime('%Y-%m-%d %H:%M')}</p>
{kpis}
{tabs}
</div>
</body></html>"""
