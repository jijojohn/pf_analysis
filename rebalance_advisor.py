#!/usr/bin/env python3
"""
Rebalance Advisor
=================
Turns the system's diagnostics into concrete, transparent rebalancing actions.
The drag analyzer identifies laggards; this module goes one step further and
proposes specific trim / add / exit deltas with a projected target allocation.

Rules (all thresholds configurable via config.json → rebalance_settings).
Weights use current market value (Weight_%) and are judged *relative to equal
weight* (EW = 100/N), so the rules scale from 10 to 200 holdings:
  • EXIT  — Stage 4, Strong Sell, Sell with a breached chandelier stop, or score < exit_score.
            Exception: Stage 4 whose weekly RRG is Leading/Improving heading N/NE/E with the stop intact
            → TRIM (relative strength is recovering ahead of price; exit only if the stop breaks).
  • TRIM  — Stage 3, a Sell signal whose stop still holds, or overweight (> overweight_ew_multiple × EW)
            with score < trim_score.
  • ADD   — Stage 1/2 + Buy/Strong Buy, stop intact, below underweight_ew_multiple × EW, score >= add_score.
  • HOLD  — everything else.
EXIT/TRIM rows carry a Priority (P1 fresh breakdown or material size, P2 normal, P3 small/chronic)
so the largest, freshest problems are handled first.

Capital freed by exits/trims is redistributed to ADD candidates in proportion to
their composite score, capped at min(max_position_pct, max_position_ew_multiple × EW).
Suggestions are advisory only — they ignore taxes, lot sizes and liquidity.

Output: rebalance_suggestions_YYYYMMDD.html
"""

import os
from datetime import date, datetime
from typing import Dict, List

import pandas as pd

from config_manager import get_config
from data_utils import safe_float
from report_style import (
    get_base_css, get_sortable_table_js, get_nav_bar, get_how_it_works, render_table,
    render_tabs, render_filter_bar, render_kpis, symbol_link, base_symbol, tag_pill,
)


class RebalanceAdvisor:
    """Generate trim/add/exit suggestions from the comprehensive dataset."""

    SELL_SIGNALS = {"Sell", "Strong Sell"}
    BUY_SIGNALS = {"Buy", "Strong Buy"}

    def __init__(self, comprehensive_dataset: pd.DataFrame):
        self.dataset = comprehensive_dataset  # read-only reference
        self.config = get_config()
        self.reports_dir = self.config.get_setting("system_settings.reports_directory", "reports")
        cfg = self.config.get_setting("rebalance_settings", {})
        self.exit_score = cfg.get("exit_score", 35)
        self.trim_score = cfg.get("trim_score", 50)
        self.add_score = cfg.get("add_score", 65)
        self.overweight_pct = cfg.get("overweight_pct", 10.0)
        self.underweight_pct = cfg.get("underweight_pct", 4.0)
        self.trim_fraction = cfg.get("trim_fraction", 0.30)
        self.max_position_pct = cfg.get("max_position_pct", 12.0)
        self.overweight_ew = float(cfg.get("overweight_ew_multiple", 2.0))
        self.underweight_ew = float(cfg.get("underweight_ew_multiple", 0.75))
        self.max_position_ew = float(cfg.get("max_position_ew_multiple", 3.0))
        n = len(comprehensive_dataset) if comprehensive_dataset is not None else 0
        self.ew = 100.0 / n if n else 100.0
        self.position_cap = min(self.max_position_pct, self.max_position_ew * self.ew)

    # ------------------------------------------------------------------
    # Classification
    # ------------------------------------------------------------------
    def _classify(self, row) -> Dict:
        sym = str(row.get('Symbol', '?'))
        alloc = safe_float(row.get('Weight_%'), safe_float(row.get('Percentage_Allocation')))
        score = safe_float(row.get('Composite_Score'), 50.0)
        signal = str(row.get('Signal', '') or '')
        try:
            stage = int(row.get('Stage')) if not pd.isna(row.get('Stage')) else 0
        except (TypeError, ValueError):
            stage = 0
        rts = row.get('Risk_To_Stop_%')
        stop_ok = True if rts is None or pd.isna(rts) else float(rts) > 0
        chg = str(row.get('Stage_Change', '') or '')
        fresh = ((bool(chg) and str(row.get('Stage_Change_Age', '5D') or '5D') == '5D' and stage >= 3)
                 or (stage != 4 and 1 <= safe_float(row.get('Stop_Breached_Days')) <= 3))
        rel_w = alloc / self.ew if self.ew else 0.0

        hd = safe_float(row.get('RRG_Heading'), -1)
        rs_recovering = (str(row.get('RRG_Quadrant', '') or '') in ('Leading', 'Improving')
                         and (0 <= hd <= 120 or hd >= 330) and stop_ok)

        action, reason, target = 'HOLD', 'Within target — no action needed.', alloc
        if stage == 4 and rs_recovering and signal != 'Strong Sell':
            # Price trend lags; relative strength is already turning up and the trailing stop holds.
            action = 'TRIM'
            target = round(alloc * (1 - self.trim_fraction), 2)
            reason = (f'Stage 4 but RS recovering (RRG {row.get("RRG_Quadrant")} {row.get("RRG_Heading_Label", "")}, stop intact). '
                      f'Trim {int(self.trim_fraction*100)}%, exit if stop ₹{safe_float(row.get("Stop_Level")):.0f} breaks.')
        elif stage == 4 or signal == 'Strong Sell' or (signal == 'Sell' and not stop_ok) or score < self.exit_score:
            action, target = 'EXIT', 0.0
            if stage == 4:
                reason = f'Stage 4 (declining){" — new " + chg if chg.endswith("4") else ""}. Score {score:.0f}. Exit.'
            elif signal in self.SELL_SIGNALS:
                reason = f'{signal}{" with stop breached" if not stop_ok else ""}, score {score:.0f}. Close the position.'
            else:
                reason = f'Composite score {score:.0f} < {self.exit_score}. Weakest tier — exit.'
        elif stage == 3 or signal == 'Sell' or (rel_w > self.overweight_ew and score < self.trim_score):
            action = 'TRIM'
            target = round(alloc * (1 - self.trim_fraction), 2)
            if stage == 3:
                reason = f'Stage 3 (topping){" — new " + chg if chg.endswith("3") else ""}. Reduce by {int(self.trim_fraction*100)}%.'
            elif signal == 'Sell':
                reason = f'Sell signal but stop still holds — reduce by {int(self.trim_fraction*100)}%, exit on stop.'
            else:
                reason = f'Overweight ({rel_w:.1f}× equal weight) with mediocre score {score:.0f}. Trim.'
        elif (stage in (1, 2) and signal in self.BUY_SIGNALS and stop_ok
              and rel_w < self.underweight_ew and score >= self.add_score):
            action = 'ADD'
            reason = f'Stage {stage} + {signal}, underweight ({rel_w:.2f}× EW), score {score:.0f}. Accumulate.'
        else:
            reason = f'Stage {stage}, score {score:.0f}, signal "{signal or "n/a"}". Hold.'

        priority = ''
        if action in ('EXIT', 'TRIM'):
            material = rel_w >= 1.5 or alloc >= 2.0
            priority = 'P1' if (fresh or material) else ('P2' if rel_w >= 0.75 else 'P3')
        return {
            'symbol': sym, 'alloc': alloc, 'score': score, 'signal': signal,
            'stage': stage, 'action': action, 'reason': reason, 'target': target,
            'priority': priority, 'rel_w': round(rel_w, 2), 'fresh': fresh,
            'rrg': str(row.get('RRG_Quadrant', '') or '—'),
            'stop': safe_float(row.get('Stop_Level')), 'industry': str(row.get('Industry', '') or ''),
        }

    def build_suggestions(self) -> List[Dict]:
        if self.dataset.empty or 'Symbol' not in self.dataset.columns:
            return []
        items = [self._classify(row) for _, row in self.dataset.iterrows()]

        # Freed capital from exits and trims
        freed = 0.0
        for it in items:
            if it['action'] == 'EXIT':
                freed += it['alloc']
            elif it['action'] == 'TRIM':
                freed += it['alloc'] - it['target']

        # Redistribute to ADD candidates, weighted by score, capped per name
        adders = [it for it in items if it['action'] == 'ADD']
        if adders and freed > 0:
            total_score = sum(it['score'] for it in adders) or 1.0
            for it in adders:
                share = freed * (it['score'] / total_score)
                proposed = min(it['alloc'] + share, max(self.position_cap, it['alloc']))
                it['target'] = round(proposed, 2)

        for it in items:
            it['delta'] = round(it['target'] - it['alloc'], 2)
        # Order: EXIT, TRIM, ADD, HOLD then by allocation desc
        order = {'EXIT': 0, 'TRIM': 1, 'ADD': 2, 'HOLD': 3}
        items.sort(key=lambda it: (order.get(it['action'], 4), it['priority'] or 'P9', -it['alloc']))
        return items

    # ------------------------------------------------------------------
    # Reporting
    # ------------------------------------------------------------------
    def generate_report(self) -> str:
        items = self.build_suggestions()
        os.makedirs(self.reports_dir, exist_ok=True)
        ts = date.today().strftime('%Y%m%d')
        filepath = os.path.join(self.reports_dir, f"rebalance_suggestions_{ts}.html")
        with open(filepath, 'w', encoding='utf-8') as f:
            f.write(self._build_html(items))
        counts = {a: len([i for i in items if i['action'] == a]) for a in ('EXIT', 'TRIM', 'ADD', 'HOLD')}
        print(f"✅ Rebalance suggestions saved: {filepath} "
              f"({counts['EXIT']} exit, {counts['TRIM']} trim, {counts['ADD']} add, {counts['HOLD']} hold)")
        return filepath

    def _build_html(self, items: List[Dict]) -> str:
        ts = datetime.now().strftime('%Y-%m-%d %H:%M')
        nav = get_nav_bar('Rebalance Suggestions')
        how = get_how_it_works('How These Suggestions Are Built', [
            ('Weights', f'Current market-value weight vs equal weight (EW = {self.ew:.2f}% for {len(items)} holdings).'),
            ('EXIT', f'Stage 4, Strong Sell, Sell with breached chandelier stop, or score < {self.exit_score}. Stage 4 with RRG Leading/Improving heading NE and stop intact → TRIM instead (RS recovering).'),
            ('TRIM', f'Stage 3, Sell with stop intact, or > {self.overweight_ew:.1f}× EW with score < {self.trim_score}. Reduce by {int(self.trim_fraction*100)}%.'),
            ('ADD', f'Stage 1/2 + Buy/Strong Buy, stop intact, < {self.underweight_ew:.2f}× EW, score ≥ {self.add_score}.'),
            ('Priority', 'P1 = fresh breakdown (new Stage 3/4 within 5 sessions, or stop breached ≤3 sessions) or material size (≥1.5× EW or ≥2%); P2 = ≥0.75× EW; P3 = small & chronic.'),
            ('Redistribution', f'Freed capital flows to ADD names by score, capped at {self.position_cap:.2f}% per position.'),
            ('Advisory only', 'Ignores taxes, brokerage, lot sizes and liquidity — sanity-check before acting.'),
        ])
        action_color = {'EXIT': '#f85149', 'TRIM': '#d29922', 'ADD': '#3fb950', 'HOLD': '#8b949e'}
        prio_color = {'P1': '#f85149', 'P2': '#d29922', 'P3': '#8b949e'}
        by = {a: [i for i in items if i['action'] == a] for a in ('EXIT', 'TRIM', 'ADD', 'HOLD')}
        freed = sum(i['alloc'] - i['target'] for i in items if i['action'] in ('EXIT', 'TRIM'))

        def table_for(its, tid):
            if not its:
                return "<p style='color:#8b949e;padding:16px'>None.</p>"
            rows, attrs = [], []
            for it in its:
                ac = action_color[it['action']]
                dc = 'positive' if it['delta'] > 0 else 'negative' if it['delta'] < 0 else 'neutral'
                pr = tag_pill(it['priority'], prio_color[it['priority']]) if it['priority'] else '—'
                rows.append([
                    {'text': symbol_link(it['symbol']), 'html': True},
                    {'text': f"<span style='color:{ac};font-weight:bold'>{it['action']}</span>", 'html': True},
                    {'text': pr, 'html': True},
                    f"{it['alloc']:.2f}%", f"{it['rel_w']:.2f}×", f"{it['target']:.2f}%",
                    {'text': f"{it['delta']:+.2f}%", 'class': dc},
                    f"{it['score']:.0f}", str(it['stage'] or '—'), it['rrg'],
                    f"₹{it['stop']:,.0f}" if it['stop'] else '—', it['industry'] or '—',
                    {'text': it['reason'], 'class': 'reason-cell'},
                ])
                attrs.append({'data-tags': f"{(it['priority'] or 'none').lower()} stage{it['stage']} {it['action'].lower()}",
                              'data-sym': base_symbol(it['symbol'])})
            groups = [('Priority', [(p, p, sum(1 for i in its if i['priority'] == p), prio_color[p])
                                    for p in ('P1', 'P2', 'P3') if any(i['priority'] == p for i in its)]),
                      ('Stage', [(f'stage{k}', f'Stage {k}', sum(1 for i in its if i['stage'] == k))
                                 for k in (1, 2, 3, 4) if any(i['stage'] == k for i in its)])]
            groups = [g for g in groups if g[1]]
            return render_filter_bar(tid, groups) + render_table(
                ['Symbol', 'Action', 'Priority', 'Weight', 'vs EW', 'Target', 'Delta', 'Score', 'Stage', 'RRG',
                 'Stop', 'Industry', 'Rationale'], rows, table_id=tid, row_attrs=attrs, sort_hint=False)

        p1 = [i for i in items if i['priority'] == 'P1']
        kpis = render_kpis([
            ('Exit', len(by['EXIT']), f"{sum(i['alloc'] for i in by['EXIT']):.1f}% of capital", '#f85149', '?tab=rebal:exit'),
            ('Trim', len(by['TRIM']), f"{sum(i['alloc'] for i in by['TRIM']):.1f}% of capital", '#d29922', '?tab=rebal:trim'),
            ('P1 — do first', len(p1), f"{sum(i['alloc'] for i in p1):.1f}% of capital", '#f85149'),
            ('Add', len(by['ADD']), f"cap {self.position_cap:.2f}%/name", '#3fb950', '?tab=rebal:add'),
            ('Capital freed', f"{freed:.1f}%", 'from exits + trims', '#58a6ff'),
        ])
        tabs = render_tabs('rebal', [
            ('Exit', table_for(by['EXIT'], 'rb-exit'), len(by['EXIT']), '#f85149'),
            ('Trim', table_for(by['TRIM'], 'rb-trim'), len(by['TRIM']), '#d29922'),
            ('Add', table_for(by['ADD'], 'rb-add'), len(by['ADD']), '#3fb950'),
            ('Hold', table_for(by['HOLD'], 'rb-hold'), len(by['HOLD'])),
            ('Guide', how),
        ])
        return f"""<!DOCTYPE html>
<html lang="en">
<head>
<meta charset="UTF-8"><meta name="viewport" content="width=device-width, initial-scale=1.0">
<title>Rebalance Suggestions</title>
<style>{get_base_css()}
  .reason-cell {{ color:#8b949e; font-size:0.85em; white-space:normal; min-width:260px; }}
</style>
<script>{get_sortable_table_js()}</script>
</head>
<body>
{nav}
<div class="container">
<h1>⚖️ Rebalance Suggestions</h1>
<p class="subtitle">Generated {ts} &bull; {len(items)} holdings &bull; equal weight {self.ew:.2f}%</p>
{kpis}
{tabs}
</div>
</body></html>"""
