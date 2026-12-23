"""
Mark Minervini Stage Analysis Module
=====================================
Implements the 4-stage stock cycle framework and 8-point Trend Template
from Mark Minervini's methodology (Trade Like a Stock Market Wizard).

Stages:
  Stage 1 (Basing/Accumulation): Price consolidating, MAs flattening
  Stage 2 (Advancing): Bullish MA stack, trending up — BUY ZONE
  Stage 3 (Topping/Distribution): MAs converging, price losing momentum
  Stage 4 (Declining): Bearish MA stack, price below all MAs — AVOID

Trend Template (8 criteria for Stage 2 qualification):
  1. Price > SMA150 and Price > SMA200
  2. SMA150 > SMA200
  3. SMA200 trending up for ≥1 month (22 trading days)
  4. SMA50 > SMA150 and SMA50 > SMA200
  5. Price > SMA50
  6. Price ≥30% above 52-week low
  7. Price within 25% of 52-week high
  8. RS > 0 (outperforming benchmark)
"""

import os
import pandas as pd
import numpy as np
from datetime import datetime
from typing import Dict, List, Tuple, Optional
from report_style import (
    get_base_css, get_sortable_table_js, get_nav_bar, get_how_it_works,
    render_tabs, render_filter_bar, render_table, render_kpis, tag_pill, symbol_link, base_symbol,
)


STAGE_META = {
    1: {'name': 'Stage 1 — Basing',
        'description': 'Consolidation phase. Price basing below/around a flattening SMA200.',
        'action': 'Watch — wait for Stage 2 breakout'},
    2: {'name': 'Stage 2 — Advancing',
        'description': 'Uptrend confirmed. Bullish MA stack with strong trend template.',
        'action': 'Buy / Add on pullbacks to SMA50'},
    3: {'name': 'Stage 3 — Topping',
        'description': 'Distribution phase. SMA200 flattening, price chopping around SMA50/150.',
        'action': 'Take profits / Tighten stop-loss'},
    4: {'name': 'Stage 4 — Declining',
        'description': 'Downtrend confirmed. Price below a falling SMA200, avoid new positions.',
        'action': 'Sell / Exit — do not hold'},
}


class MinerviniAnalyzer:
    """Classifies stocks into Minervini's 4 stages and evaluates Trend Template criteria."""

    def __init__(self, config: dict = None):
        """Initialize with optional config overrides."""
        if config is None:
            from config_manager import get_config
            config = get_config().get_setting('minervini_settings', {}) or {}
        self.config = config
        # Configurable thresholds
        self.min_above_52w_low = self.config.get('min_above_52w_low', 30)   # Criterion 6: ≥30% above 52w low (Minervini)
        self.max_below_52w_high = self.config.get('max_below_52w_high', 25)  # Criterion 7: within 25% of 52w high
        self.sma200_trend_days = self.config.get('sma200_trend_days', 22)    # Criterion 3: ~1 month
        # |SMA200 1-month % change| within this band = "flat" (Stage 1/3); below -band = falling (Stage 4)
        self.sma200_flat_band = self.config.get('sma200_flat_band', 0.5)

    def evaluate_trend_template(self, row: pd.Series) -> Dict:
        """
        Evaluate the 8-point Trend Template for a single stock.
        
        Returns dict with:
          - criteria: list of 8 dicts (name, passed, value, threshold)
          - tt_score: count of passed criteria (0-8)
          - passed: True if tt_score >= 6
        """
        cmp = _safe(row, 'CMP', 0)
        sma50 = _safe(row, 'SMA50', 0)
        sma150 = _safe(row, 'SMA150', 0)
        sma200 = _safe(row, 'SMA200', 0)
        sma200_slope = _safe(row, 'SMA200_Slope', 0)
        high_52w_chg = _safe(row, '52wHCh%', -100)
        low_52w_chg = _safe(row, '52wLCh%', 0)
        rs = _safe(row, 'RS', 0)
        # Missing/zero MAs (insufficient history) must never pass MA-based criteria
        mas_ok = min(sma50, sma150, sma200) > 0

        criteria = [
            {
                'name': 'Price > SMA150 & SMA200',
                'passed': mas_ok and cmp > sma150 and cmp > sma200,
                'value': f'CMP={cmp:.1f}, SMA150={sma150:.1f}, SMA200={sma200:.1f}',
                'description': 'Stock trading above both long-term moving averages'
            },
            {
                'name': 'SMA150 > SMA200',
                'passed': mas_ok and sma150 > sma200,
                'value': f'SMA150={sma150:.1f}, SMA200={sma200:.1f}',
                'description': 'Medium-term trend stronger than long-term'
            },
            {
                'name': 'SMA200 trending up ≥1 month',
                'passed': mas_ok and sma200_slope > 0,
                'value': f'Slope={sma200_slope:.2f}%',
                'description': f'SMA200 rising over last {self.sma200_trend_days} trading days'
            },
            {
                'name': 'SMA50 > SMA150 & SMA200',
                'passed': mas_ok and sma50 > sma150 and sma50 > sma200,
                'value': f'SMA50={sma50:.1f}, SMA150={sma150:.1f}, SMA200={sma200:.1f}',
                'description': 'Short-term trend leading — bullish MA stack'
            },
            {
                'name': 'Price > SMA50',
                'passed': mas_ok and cmp > sma50,
                'value': f'CMP={cmp:.1f}, SMA50={sma50:.1f}',
                'description': 'Stock above short-term moving average'
            },
            {
                'name': f'Price ≥{self.min_above_52w_low}% above 52w Low',
                'passed': low_52w_chg >= self.min_above_52w_low,
                'value': f'{low_52w_chg:.1f}%',
                'description': 'Sufficient distance from 52-week low shows strength'
            },
            {
                'name': f'Price within {self.max_below_52w_high}% of 52w High',
                'passed': high_52w_chg >= -self.max_below_52w_high,
                'value': f'{high_52w_chg:.1f}%',
                'description': 'Near highs — not in deep correction'
            },
            {
                'name': 'RS > 0 (outperforming benchmark)',
                'passed': rs > 0,
                'value': f'RS={rs:.2f}',
                'description': 'Relative strength positive vs NIFTY 500'
            }
        ]

        tt_score = sum(1 for c in criteria if c['passed'])

        return {
            'criteria': criteria,
            'tt_score': tt_score,
            'passed': tt_score >= 6
        }

    def classify_stage(self, row: pd.Series) -> Dict:
        """
        Classify a stock into one of 4 Minervini/Weinstein stages.

        Decision order (first match wins):
          Stage 2 — bullish stack (SMA50 > SMA150 > SMA200), TT ≥6/8, price above
                    SMA200 and SMA200 not falling.
          Stage 4 — price below a *falling* SMA200 (slope < -flat band) AND below
                    SMA50 (no short-term recovery).
          Stage 3 — prior advance structure (SMA50 or SMA150 above SMA200),
                    SMA200 not falling, and price has lost SMA50 or SMA200 has
                    flattened (price chopping around SMA50/150).
          Stage 1 — everything else: basing below/around a flattening SMA200,
                    or rebounding above SMA50 while SMA200 is still declining.

        The SMA200 "flat band" (default ±0.5% change over ~1 month) separates a
        genuinely falling SMA200 from a flattening one.

        Returns dict with:
          - stage: int (1-4)
          - stage_name: str
          - description: str
          - action: str (recommended action)
          - reason: str (short human-readable rule that fired)
          - tt_result: trend template evaluation dict
        """
        tt = self.evaluate_trend_template(row)
        tt_score = tt['tt_score']

        cmp = _safe(row, 'CMP', 0)
        sma50 = _safe(row, 'SMA50', 0)
        sma150 = _safe(row, 'SMA150', 0)
        sma200 = _safe(row, 'SMA200', 0)
        sma200_slope = _safe(row, 'SMA200_Slope', 0)

        band = self.sma200_flat_band
        falling = sma200_slope < -band
        flat = abs(sma200_slope) <= band

        def result(stage, reason):
            meta = STAGE_META[stage]
            return {
                'stage': stage,
                'stage_name': meta['name'],
                'description': meta['description'],
                'action': meta['action'],
                'reason': reason,
                'tt_result': tt,
            }

        if min(cmp, sma50, sma150, sma200) <= 0:
            return result(1, 'Insufficient data for moving averages')

        # --- Stage 2 (Advancing) ---
        ma_stack_bullish = sma50 > sma150 > sma200
        if ma_stack_bullish and tt_score >= 6 and cmp > sma200 and not falling:
            return result(2, f'Bullish MA stack, TT {tt_score}/8, SMA200 slope {sma200_slope:+.2f}%')

        # --- Stage 4 (Declining) — price below a falling SMA200 ---
        if cmp < sma200 and falling and cmp < sma50:
            return result(4, f'Price below falling SMA200 (slope {sma200_slope:+.2f}%) and below SMA50')

        # --- Stage 3 (Topping/Distribution) ---
        prior_advance = sma50 > sma200 or sma150 > sma200
        if prior_advance and not falling and (cmp < sma50 or flat):
            why = 'price lost SMA50' if cmp < sma50 else 'SMA200 flattening'
            return result(3, f'Prior uptrend structure, {why} (slope {sma200_slope:+.2f}%)')

        # --- Stage 1 (Basing/Accumulation) ---
        if falling:
            return result(1, f'Rebounding above SMA50/SMA200 while SMA200 still declining ({sma200_slope:+.2f}%)')
        return result(1, f'Basing around flat/turning SMA200 (slope {sma200_slope:+.2f}%)')

    def analyze_dataset(self, dataset: pd.DataFrame) -> pd.DataFrame:
        """
        Add Minervini stage columns to the comprehensive dataset.
        
        Adds columns: Stage, Stage_Name, TT_Score, Stage_Action
        """
        if dataset.empty:
            dataset['Stage'] = []
            dataset['Stage_Name'] = []
            dataset['TT_Score'] = []
            dataset['Stage_Action'] = []
            return dataset

        stages = []
        stage_names = []
        tt_scores = []
        actions = []

        for _, row in dataset.iterrows():
            result = self.classify_stage(row)
            stages.append(result['stage'])
            stage_names.append(result['stage_name'])
            tt_scores.append(result['tt_result']['tt_score'])
            actions.append(result['action'])

        dataset['Stage'] = stages
        dataset['Stage_Name'] = stage_names
        dataset['TT_Score'] = tt_scores
        dataset['Stage_Action'] = actions

        # Print summary
        stage_counts = dataset['Stage'].value_counts().sort_index()
        print(f"\n📊 Minervini Stage Distribution:")
        stage_labels = {1: 'Basing', 2: 'Advancing', 3: 'Topping', 4: 'Declining'}
        for s in [1, 2, 3, 4]:
            count = stage_counts.get(s, 0)
            pct = (count / len(dataset)) * 100 if len(dataset) > 0 else 0
            print(f"   Stage {s} ({stage_labels[s]}): {count} stocks ({pct:.1f}%)")
        
        tt_pass = (dataset['TT_Score'] >= 7).sum()
        print(f"   📋 Full Trend Template (7+/8): {tt_pass} stocks")

        return dataset

    def generate_report(self, dataset: pd.DataFrame, timestamp: str = None) -> str:
        """
        Generate the Minervini Stage Analysis HTML report.

        Returns the output file path.
        """
        if timestamp is None:
            timestamp = datetime.now().strftime('%Y%m%d')

        output_path = f'reports/minervini_stage_analysis_{timestamp}.html'

        # Ensure stage columns exist
        if 'Stage' not in dataset.columns:
            dataset = self.analyze_dataset(dataset)

        html = self._build_report_html(dataset, timestamp)
        os.makedirs(os.path.dirname(output_path), exist_ok=True)
        with open(output_path, 'w', encoding='utf-8') as f:
            f.write(html)

        print(f"   📊 Minervini Stage Analysis report: {output_path}")
        return output_path

    # ------------------------------------------------------------------
    # Report building
    # ------------------------------------------------------------------
    def _build_report_html(self, dataset: pd.DataFrame, timestamp: str) -> str:
        total = len(dataset)
        stages = pd.to_numeric(dataset.get('Stage', pd.Series(dtype=float)), errors='coerce').fillna(1).astype(int)
        tt_scores = pd.to_numeric(dataset.get('TT_Score', pd.Series(dtype=float)), errors='coerce').fillna(0).astype(int)
        alloc_col = next((c for c in ('Percentage_Allocation', 'Allocation_Pct') if c in dataset.columns), None)
        alloc = (pd.to_numeric(dataset[alloc_col], errors='coerce').fillna(0) if alloc_col
                 else pd.Series(0.0, index=dataset.index))
        alloc_total = alloc.sum() or 1.0

        counts = {s: int((stages == s).sum()) for s in (1, 2, 3, 4)}
        pcts = {s: (counts[s] / total * 100) if total else 0.0 for s in counts}
        cap = {s: float(alloc[stages == s].sum() / alloc_total * 100) for s in counts}
        tt7 = int((tt_scores >= 7).sum())

        # Evaluate rules once per row (reason + criteria matrix)
        evals = [self.classify_stage(row) for _, row in dataset.iterrows()]

        kpis = render_kpis([
            ('Stage 2 · Advancing', counts[2], f'{pcts[2]:.0f}% of stocks · {cap[2]:.0f}% capital', STAGE_COLORS[2]),
            ('Stage 1 · Basing', counts[1], f'{pcts[1]:.0f}% · {cap[1]:.0f}% capital', STAGE_COLORS[1]),
            ('Stage 3 · Topping', counts[3], f'{pcts[3]:.0f}% · {cap[3]:.0f}% capital', STAGE_COLORS[3]),
            ('Stage 4 · Declining', counts[4], f'{pcts[4]:.0f}% · {cap[4]:.0f}% capital', STAGE_COLORS[4]),
            ('Trend Template 7+/8', tt7, 'strongest setups', '#58a6ff'),
            ('Capital at risk (S3+S4)', f'{cap[3] + cap[4]:.0f}%', 'of portfolio allocation', '#f0883e'),
        ])

        def subset(stage, sort_by, ascending=False):
            idx = [i for i, s in enumerate(stages) if s == stage]
            sub = dataset.iloc[idx].copy()
            sub['_reason'] = [evals[i]['reason'] for i in idx]
            sub['_alloc'] = alloc.iloc[idx].values
            if sort_by in sub.columns:
                sub = sub.sort_values(sort_by, ascending=ascending)
            return sub

        stage_notes = {
            2: '🟢 Bullish MA stack (SMA50 &gt; SMA150 &gt; SMA200), ≥6/8 Trend Template, price above a non-falling SMA200. Buy/add on pullbacks to SMA50; trail stops under SMA50.',
            1: '⚪ Basing below/around a flattening SMA200, or rebounding while SMA200 still declines. Watch for a breakout above SMA50/SMA150 on volume.',
            3: '🟡 Prior uptrend structure but SMA200 flattening or price lost SMA50 — distribution. Take partial profits, tighten stops to SMA150/SMA200.',
            4: '🔴 Price below a <b>falling</b> SMA200 and below SMA50 — confirmed downtrend. Exit or avoid; largest allocations listed first.',
        }
        tabs = [('📊 Overview', self._overview_html(counts, pcts, cap, tt7), None)]
        for stage, sort_by, asc in ((2, 'TT_Score', False), (1, 'TT_Score', False), (3, '_alloc', False), (4, '_alloc', False)):
            body = (f"<p class='methodology'>{stage_notes[stage]}</p>"
                    + self._stage_table(subset(stage, sort_by, asc), f'mv-s{stage}'))
            tabs.append((STAGE_META[stage]['name'].replace(' — ', ' · '), body, counts[stage], STAGE_COLORS[stage]))
        tabs.append(('📋 Trend Template', self._tt_matrix_html(dataset, stages, tt_scores, evals), tt7, '#58a6ff'))
        tabs.append(('📖 Guide', self._guide_html(), None))

        return f"""<!DOCTYPE html>
<html lang="en">
<head>
<meta charset="UTF-8">
<meta name="viewport" content="width=device-width, initial-scale=1.0">
<title>Minervini Stage Analysis - {timestamp}</title>
<script src="https://cdn.plot.ly/plotly-3.1.0.min.js"></script>
<style>{get_base_css()}
.ttm td.y {{ color:#3fb950; text-align:center; }} .ttm td.n {{ color:#f85149; text-align:center; }}
.st1 {{ color:{STAGE_COLORS[1]}; }} .st2 {{ color:{STAGE_COLORS[2]}; }} .st3 {{ color:{STAGE_COLORS[3]}; }} .st4 {{ color:{STAGE_COLORS[4]}; }}
</style>
<script>{get_sortable_table_js()}</script>
</head>
<body>
{get_nav_bar('Minervini Stage Analysis')}
<div class="container">
<h1>📈 Minervini Stage Analysis</h1>
<p class="subtitle">{total} holdings · Generated {datetime.now().strftime('%Y-%m-%d %H:%M')} · RS vs NIFTY 500</p>
{kpis}
{render_tabs('mv', tabs)}
<div class="footer">Mark Minervini Stage Analysis &bull; Portfolio Analysis System</div>
</div>
<script>
Plotly.newPlot('stageChart', [{{
    values: [{counts[1]}, {counts[2]}, {counts[3]}, {counts[4]}],
    labels: ['Stage 1 — Basing', 'Stage 2 — Advancing', 'Stage 3 — Topping', 'Stage 4 — Declining'],
    type: 'pie', hole: 0.45, sort: false,
    marker: {{ colors: ['{STAGE_COLORS[1]}', '{STAGE_COLORS[2]}', '{STAGE_COLORS[3]}', '{STAGE_COLORS[4]}'] }},
    textinfo: 'label+value+percent', textfont: {{ color: '#e6edf3', size: 12 }}
}}], {{
    template: 'plotly_dark', paper_bgcolor: '#161b22', plot_bgcolor: '#0d1117',
    font: {{ color: '#c9d1d9' }}, showlegend: false, height: 320,
    margin: {{ t: 20, b: 20, l: 20, r: 20 }}
}}, {{responsive: true, displayModeBar: false}});
</script>
</body>
</html>"""

    def _overview_html(self, counts, pcts, cap, tt7) -> str:
        return f"""
<div style="display:grid;grid-template-columns:repeat(auto-fit,minmax(320px,1fr));gap:16px;align-items:start">
  <div class="section"><div id="stageChart" style="min-height:320px"></div></div>
  <div class="section">
    <h3>🔑 Key Takeaways</h3>
    <ul style="padding-left:18px">
      <li><b>{counts[2]}</b> stocks ({pcts[2]:.0f}%, {cap[2]:.0f}% of capital) in Stage 2 — advancing; buy/add on pullbacks.</li>
      <li><b>{tt7}</b> stocks pass 7+/8 Trend Template criteria — highest-conviction setups.</li>
      <li><b>{counts[3] + counts[4]}</b> stocks ({pcts[3] + pcts[4]:.0f}%, <b>{cap[3] + cap[4]:.0f}% of capital</b>) in Stage 3/4 — tighten stops or exit.</li>
      <li><b>{counts[1]}</b> stocks ({pcts[1]:.0f}%) basing in Stage 1 — watchlist for Stage 2 breakouts.</li>
    </ul>
    <h3 style="margin-top:12px">Stage rules (first match wins)</h3>
    <ol style="padding-left:18px;color:#8b949e;font-size:0.9em">
      <li><b style="color:{STAGE_COLORS[2]}">Stage 2</b>: SMA50 &gt; SMA150 &gt; SMA200, TT ≥6/8, price &gt; SMA200, SMA200 not falling.</li>
      <li><b style="color:{STAGE_COLORS[4]}">Stage 4</b>: price &lt; SMA200, SMA200 falling (1-month slope &lt; −{self.sma200_flat_band}%), price &lt; SMA50.</li>
      <li><b style="color:{STAGE_COLORS[3]}">Stage 3</b>: prior advance (SMA50 or SMA150 &gt; SMA200), SMA200 not falling, and price &lt; SMA50 or SMA200 flat (|slope| ≤ {self.sma200_flat_band}%).</li>
      <li><b style="color:{STAGE_COLORS[1]}">Stage 1</b>: everything else — basing around a flat SMA200 or rebounding while it still declines.</li>
    </ol>
  </div>
</div>"""

    def _stage_table(self, df: pd.DataFrame, table_id: str) -> str:
        if df.empty:
            return "<p style='color:#8b949e;font-style:italic'>No stocks in this stage.</p>"
        sig_colors = {'Strong Buy': '#3fb950', 'Buy': '#56d364', 'Hold': '#d29922', 'Sell': '#f0883e', 'Strong Sell': '#f85149'}
        columns = ['Symbol', 'CMP', 'TT', 'Why', 'SMA200 Slope', 'vs SMA50', 'vs SMA200', '52wH%', '52wL%',
                   'RS', 'RS Trend', '1M%', 'Score', 'Signal', 'Alloc%', 'Action']
        rows, attrs = [], []
        signals = []
        for _, r in df.iterrows():
            cmp = _safe(r, 'CMP', 0)
            s50, s200 = _safe(r, 'SMA50', 0), _safe(r, 'SMA200', 0)
            tt = int(_safe(r, 'TT_Score', 0))
            sig = str(r.get('Signal', '') or '')
            signals.append(sig)
            rows.append([
                {'text': symbol_link(r.get('Symbol', '')), 'html': True},
                f'{cmp:,.2f}',
                {'text': f'{tt}/8', 'class': 'positive' if tt >= 7 else 'neutral' if tt >= 5 else 'negative'},
                {'text': r.get('_reason', '')},
                _signed(_safe(r, 'SMA200_Slope', 0), '%'),
                _signed((cmp / s50 - 1) * 100 if s50 > 0 else 0, '%'),
                _signed((cmp / s200 - 1) * 100 if s200 > 0 else 0, '%'),
                _signed(_safe(r, '52wHCh%', 0), '%'),
                _signed(_safe(r, '52wLCh%', 0), '%'),
                _signed(_safe(r, 'RS', 0), ''),
                str(r.get('RS_Trend', '') or ''),
                _signed(_safe(r, '1M%', 0), '%'),
                f"{_safe(r, 'Composite_Score', 0):.0f}",
                {'text': tag_pill(sig, sig_colors.get(sig, '#8b949e')) if sig else '', 'html': True},
                f"{_safe(r, '_alloc', 0):.2f}",
                str(r.get('Stage_Action', '') or ''),
            ])
            attrs.append({'data-tags': _slug_tag(sig), 'data-sym': base_symbol(r.get('Symbol', ''))})
        chips = [(_slug_tag(s), s, signals.count(s), sig_colors.get(s, '#8b949e'))
                 for s in ('Strong Buy', 'Buy', 'Hold', 'Sell', 'Strong Sell') if s in signals]
        bar = render_filter_bar(table_id, [('Signal', chips)]) if chips else ''
        return bar + render_table(columns, rows, table_id=table_id, row_attrs=attrs, sort_hint=False)

    def _tt_matrix_html(self, dataset, stages, tt_scores, evals) -> str:
        short = ['P>150&200', '150>200', '200↑', '50>150&200', 'P>50',
                 f'≥{self.min_above_52w_low}% 52wL', f'≤{self.max_below_52w_high}% 52wH', 'RS>0']
        columns = ['Symbol', 'Stage', 'TT'] + short
        order = sorted(range(len(dataset)), key=lambda i: (-tt_scores.iloc[i], stages.iloc[i]))
        rows, attrs = [], []
        for i in order:
            r = dataset.iloc[i]
            st, tt = int(stages.iloc[i]), int(tt_scores.iloc[i])
            crit = evals[i]['tt_result']['criteria']
            # Compact cells (short CSS classes) keep this 8-column matrix light
            cells = [base_symbol(r.get('Symbol', '')),
                     {'text': f'S{st}', 'class': f'st{st}'},
                     {'text': f'{tt}/8', 'class': 'positive' if tt >= 7 else 'neutral' if tt >= 5 else 'negative'}]
            for c in crit:
                cells.append({'text': '✓', 'class': 'y'} if c['passed'] else {'text': '✗', 'class': 'n'})
            rows.append(cells)
            band = 'tt8' if tt == 8 else 'tt7' if tt == 7 else 'tt6' if tt == 6 else 'ttlow'
            attrs.append({'data-tags': f's{st} {band}', 'data-sym': base_symbol(r.get('Symbol', ''))})
        n = lambda tag: sum(1 for a in attrs if f' {tag} ' in f" {a['data-tags']} ")
        bar = render_filter_bar('mv-tt', [
            ('Stage', [(f's{s}', f'S{s}', n(f's{s}'), STAGE_COLORS[s]) for s in (1, 2, 3, 4)]),
            ('TT score', [('tt8', '8/8', n('tt8'), '#3fb950'), ('tt7', '7/8', n('tt7'), '#56d364'),
                          ('tt6', '6/8', n('tt6'), '#d29922'), ('ttlow', '≤5', n('ttlow'), '#f85149')]),
        ])
        return ("<p class='methodology'>Pass/fail of each of the 8 Trend Template criteria for every holding. "
                "Filter by stage or score; ✓ = passed.</p>" + bar
                + "<div class='ttm'>" + render_table(columns, rows, table_id='mv-tt', row_attrs=attrs, sort_hint=False)
                + "</div>")

    def _guide_html(self) -> str:
        rows = [
            ['1', 'Price > SMA150 & SMA200', 'Stock above both long-term averages', 'Confirms long-term uptrend'],
            ['2', 'SMA150 > SMA200', 'Medium-term MA above long-term', 'Trend acceleration'],
            ['3', 'SMA200 trending up ≥1 month', f'SMA200 % change over {self.sma200_trend_days - 1} trading days > 0', 'Sustained institutional support'],
            ['4', 'SMA50 > SMA150 & SMA200', 'Short-term leading', 'Bullish MA stack confirmed'],
            ['5', 'Price > SMA50', 'Above short-term trend', 'Immediate momentum positive'],
            ['6', f'Price ≥{self.min_above_52w_low}% above 52w Low', 'Distance from bottom', 'Not languishing near lows'],
            ['7', f'Price within {self.max_below_52w_high}% of 52w High', 'Near highs territory', 'Strength, not deep correction'],
            ['8', 'RS > 0', 'Period return minus NIFTY 500 return', 'Relative strength vs market'],
        ]
        how = get_how_it_works('How This Report Works', [
            ('4-Stage Classification', 'Each stock is classified as Basing (1), Advancing (2), Topping (3), or Declining (4) — see rules in Overview'),
            ('8-Point Trend Template', 'Evaluates SMA 50/150/200, 52-week range, and RS vs NIFTY 500 to score trend strength (0-8)'),
            ('Buy Zone', 'Stage 2 with bullish MA stack — entries on pullbacks to SMA50'),
            ('Exit Candidates', 'Stage 3/4 — take profits or cut losses before further decline'),
            ('Stage Signals', 'Buy signals require Stage 1/2. Stage 3/4 generate bearish factors in the Signal Engine'),
            ('Symbols', 'Click a symbol to open it in the Action Center'),
        ])
        return how + render_table(['#', 'Criterion', 'What It Checks', 'Why It Matters'], rows, sort_hint=False)


STAGE_COLORS = {1: '#8b949e', 2: '#3fb950', 3: '#d29922', 4: '#f85149'}


def _slug_tag(text) -> str:
    return str(text).strip().lower().replace(' ', '-') or 'none'


def _signed(value: float, suffix: str = '%') -> Dict:
    """Signed, colour-coded table cell rounded to 2 decimals."""
    return {'text': f'{value:+.2f}{suffix}', 'class': 'positive' if value >= 0 else 'negative'}


def _safe(row, col, default=0):
    """Safely get a numeric value from a row."""
    try:
        val = row.get(col, default)
        if pd.isna(val):
            return default
        return float(val)
    except (ValueError, TypeError):
        return default
