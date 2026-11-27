#!/usr/bin/env python3
"""
Alert Engine Module
Scans the comprehensive dataset for critical threshold breaches and generates
an HTML alert report organized by severity (Critical / Warning / Info).

In addition to snapshot (single-day) threshold alerts, the engine can detect
*crossover* events (price reclaiming the 200-day MA, RSI rolling over from
overbought, Golden/Death cross) and *benchmark-relative* underperformance when
historical price series and benchmark data are supplied. These event-based
alerts are far less noisy than static thresholds because they fire on the
transition, not the state.
"""

import pandas as pd
import numpy as np
import os
from datetime import datetime, date
from typing import Dict, List, Optional
from config_manager import get_config
from data_utils import clean_close_nan
from report_style import (
    get_base_css, get_sortable_table_js, get_nav_bar, get_how_it_works, render_table,
    render_tabs, render_filter_bar, render_kpis, tag_pill, symbol_link, base_symbol, html_escape, _slug,
)


class AlertEngine:
    """Detect actionable alert conditions across the portfolio."""

    SEVERITY_CRITICAL = "Critical"
    SEVERITY_WARNING = "Warning"
    SEVERITY_INFO = "Info"

    def __init__(self, comprehensive_dataset: pd.DataFrame,
                 historical_data: Optional[pd.DataFrame] = None,
                 benchmark_data: Optional[pd.DataFrame] = None):
        self.dataset = comprehensive_dataset.copy()
        self.config = get_config()
        self.reports_dir = self.config.get_setting("system_settings.reports_directory", "reports")
        alert_cfg = self.config.get_setting("alert_settings", {})
        # Configurable thresholds with sensible defaults
        self.rsi_severe_ob = alert_cfg.get("rsi_severe_overbought", 80)
        self.rsi_severe_os = alert_cfg.get("rsi_severe_oversold", 25)
        self.rsi_overbought = alert_cfg.get("rsi_overbought", 70)
        self.rsi_oversold = alert_cfg.get("rsi_oversold", 30)
        self.drawdown_threshold = alert_cfg.get("drawdown_threshold", -30)
        self.volume_spike = alert_cfg.get("volume_spike_threshold", 3.0)
        self.ma_proximity_pct = alert_cfg.get("ma_proximity_pct", 2.0)
        self.profit_protect_pct = alert_cfg.get("profit_protect_pct", 20)
        # Stock must underperform the benchmark drawdown by at least this many
        # percentage points (over the trailing window) to flag underperformance.
        self.rel_underperf_pct = alert_cfg.get("relative_underperformance_pct", 10)
        # De-noising: what counts as "fresh" and as a "material" position
        self.fresh_days = int(alert_cfg.get("fresh_event_days", 3))
        self.material_ew_mult = float(alert_cfg.get("material_weight_ew_multiple", 1.5))
        self.material_weight_pct = float(alert_cfg.get("material_weight_pct", 2.0))

        # Optional time-series inputs for event-based (crossover) alerts
        self.history = self._index_history(historical_data)
        self.benchmark = self._prepare_series(benchmark_data)

    # ------------------------------------------------------------------
    # Time-series preparation
    # ------------------------------------------------------------------
    def _prepare_series(self, df: Optional[pd.DataFrame]) -> Optional[pd.DataFrame]:
        """Return a cleaned, date-sorted copy of a single price series."""
        if df is None or df.empty or 'close' not in df.columns:
            return None
        out = df.copy()
        if 'Date' in out.columns and 'date' not in out.columns:
            out = out.rename(columns={'Date': 'date'})
        if 'date' in out.columns:
            out['date'] = pd.to_datetime(out['date'])
            out = out.set_index('date')
        if not isinstance(out.index, pd.DatetimeIndex):
            try:
                out.index = pd.to_datetime(out.index)
            except Exception:
                return None
        out = clean_close_nan(out).sort_index()
        return out if not out.empty else None

    def _index_history(self, historical_data: Optional[pd.DataFrame]) -> Dict[str, pd.DataFrame]:
        """Split combined historical data into per-symbol cleaned series."""
        if historical_data is None or historical_data.empty or 'Symbol' not in historical_data.columns:
            return {}
        result: Dict[str, pd.DataFrame] = {}
        for sym, grp in historical_data.groupby('Symbol'):
            series = self._prepare_series(grp)
            if series is not None and len(series) >= 2:
                result[sym] = series
        return result

    # ------------------------------------------------------------------
    # Public API
    # ------------------------------------------------------------------
    def scan_alerts(self) -> List[Dict]:
        """Return a list of alert dicts sorted by severity."""
        alerts: List[Dict] = []
        if self.dataset.empty:
            return alerts

        for _, row in self.dataset.iterrows():
            alerts.extend(self._check_stock(row))
            sym = row.get('Symbol', '?')
            if sym in self.history:
                alerts.extend(self._check_crossovers(sym, self.history[sym]))
                st = row.get('Stage')
                # Only meaningful as hidden weakness inside an uptrend; Stage 3/4 have their own alerts
                # and forward relative weakness is covered by the weekly RRG.
                if not pd.isna(st) and int(st) == 2:
                    alerts.extend(self._check_relative_drawdown(sym, self.history[sym]))

        # Sort: Critical first, then Warning, then Info
        severity_order = {self.SEVERITY_CRITICAL: 0, self.SEVERITY_WARNING: 1, self.SEVERITY_INFO: 2}
        alerts.sort(key=lambda a: (severity_order.get(a['severity'], 3), a['symbol']))
        return alerts

    def generate_report(self) -> str:
        """Generate alert_conditions_YYYYMMDD.html and return its path."""
        alerts = self.scan_alerts()
        html = self._build_html(alerts)

        os.makedirs(self.reports_dir, exist_ok=True)
        ts = date.today().strftime('%Y%m%d')
        filepath = os.path.join(self.reports_dir, f"alert_conditions_{ts}.html")
        with open(filepath, 'w', encoding='utf-8') as f:
            f.write(html)

        c_count = len([a for a in alerts if a['severity'] == self.SEVERITY_CRITICAL])
        w_count = len([a for a in alerts if a['severity'] == self.SEVERITY_WARNING])
        i_count = len([a for a in alerts if a['severity'] == self.SEVERITY_INFO])
        print(f"✅ Alert report saved: {filepath} ({c_count} critical, {w_count} warnings, {i_count} info)")
        return filepath

    SEVERITY_RANK = {"Critical": 0, "Warning": 1, "Info": 2}

    def consolidate(self, alerts: Optional[List[Dict]] = None) -> List[Dict]:
        """One row per stock: highest severity, all alert types, joined descriptions."""
        alerts = self.scan_alerts() if alerts is None else alerts
        by_sym: Dict[str, Dict] = {}
        for a in alerts:
            e = by_sym.setdefault(a['symbol'], {'symbol': a['symbol'], 'severity': a['severity'],
                                                'types': [], 'details': []})
            if self.SEVERITY_RANK[a['severity']] < self.SEVERITY_RANK[e['severity']]:
                e['severity'] = a['severity']
            if a['type'] not in e['types']:
                e['types'].append(a['type'])
                e['details'].append((a['severity'], a['type'], a['description']))
        out = list(by_sym.values())
        for e in out:
            e['details'].sort(key=lambda d: self.SEVERITY_RANK[d[0]])
        out.sort(key=lambda e: (self.SEVERITY_RANK[e['severity']], e['symbol']))
        return out

    def get_summary(self) -> Dict:
        """Return a brief summary for embedding in master report."""
        alerts = self.scan_alerts()
        return {
            'total': len(alerts),
            'critical': len([a for a in alerts if a['severity'] == self.SEVERITY_CRITICAL]),
            'warning': len([a for a in alerts if a['severity'] == self.SEVERITY_WARNING]),
            'info': len([a for a in alerts if a['severity'] == self.SEVERITY_INFO]),
            'top_alerts': alerts[:5],  # first 5 for quick display
            'stocks': {sev: len([e for e in self.consolidate(alerts) if e['severity'] == sev])
                       for sev in ('Critical', 'Warning', 'Info')},
        }

    # ------------------------------------------------------------------
    # Alert detection per stock
    # ------------------------------------------------------------------
    def _check_stock(self, row) -> List[Dict]:
        """Snapshot + forward-looking alerts for one holding.

        Severity policy (de-noised): CRITICAL only for *fresh* breakdowns or a
        *material* position in Stage 4; persistent states are WARNING (exit
        backlog) and setups/opportunities are INFO. Backward-looking metrics
        (Sharpe/Sortino, distance from 52w high) are context, not alarms.
        """
        alerts = []
        sym = row.get('Symbol', '?')

        def num(col, default=0.0):
            v = row.get(col, default)
            try:
                return default if v is None or pd.isna(v) else float(v)
            except (TypeError, ValueError):
                return default

        cmp = num('CMP')
        wema21 = num('WEMA21', cmp)
        h52_chg = num('52wHCh%')
        rel_vol = num('Relative_Volume')
        pl_pct = num('Profit_Loss_Pct')
        stage = int(num('Stage', 0))
        tt_score = int(num('TT_Score'))
        weight = num('Weight_%', num('Percentage_Allocation'))
        ew = 100.0 / max(len(self.dataset), 1)
        material = weight >= min(self.material_ew_mult * ew, self.material_weight_pct)
        stage_change = str(row.get('Stage_Change', '') or '')
        recent_stage = bool(stage_change) and not stage_change.startswith(str(stage))
        fresh_stage = recent_stage and str(row.get('Stage_Change_Age', '5D') or '5D') == '5D'
        stop_days = int(num('Stop_Breached_Days'))
        risk_to_stop = num('Risk_To_Stop_%', 1.0)
        days_below_200 = int(num('Days_Below_SMA200'))
        quad = str(row.get('RRG_Quadrant', '') or '')
        quad_3w = str(row.get('RRG_Quadrant_3W', '') or '')
        heading = num('RRG_Heading', -1)
        dist_pivot = row.get('Dist_To_Pivot_%')
        vc = num('Vol_Contraction', 1.0)
        dd_txt = f" Down {h52_chg:.0f}% from 52w high." if h52_chg < self.drawdown_threshold else ""

        rs_recovering = quad in ('Leading', 'Improving') and (0 <= heading <= 120 or heading >= 330) and risk_to_stop > 0

        # ---- Stage 4 ----
        if stage == 4 and rs_recovering:
            alerts.append(self._alert(sym, self.SEVERITY_WARNING, "Stage 4 — RS Recovering",
                f"Price still in Stage 4 but weekly RRG is {quad} heading {row.get('RRG_Heading_Label', '')} and the stop holds. "
                f"Trim, keep a hard stop at ₹{num('Stop_Level'):.0f}; watch for Stage 1 base.",
                "Stage 4 + RRG Leading/Improving with N/NE/E heading + price above chandelier stop (avoids false exit)."))
        elif stage == 4:
            if fresh_stage and stage_change.endswith('4'):
                alerts.append(self._alert(sym, self.SEVERITY_CRITICAL, "New Stage 4",
                    f"Entered Stage 4 ({stage_change}) within the last week — downtrend just confirmed.{dd_txt} Exit / do not average down.",
                    "Minervini stage today vs 5 sessions ago (same classifier on historical data)."))
            elif material:
                alerts.append(self._alert(sym, self.SEVERITY_CRITICAL, "Large Position in Stage 4",
                    f"{weight:.2f}% of portfolio ({weight/ew:.1f}× equal weight) is in a Stage 4 downtrend.{dd_txt} Reduce first.",
                    f"Stage 4 and weight ≥ {self.material_ew_mult}× equal weight or ≥ {self.material_weight_pct}%."))
            elif recent_stage and stage_change.endswith('4'):
                alerts.append(self._alert(sym, self.SEVERITY_WARNING, "Recent Stage 4",
                    f"Entered Stage 4 ({stage_change}) within the last month.{dd_txt} Exit on the next rally.",
                    "Minervini stage today vs 21 sessions ago."))
            else:
                alerts.append(self._alert(sym, self.SEVERITY_WARNING, "Stage 4 (ongoing)",
                    f"Persistent Stage 4 downtrend (TT {tt_score}/8).{dd_txt} Exit backlog — sell into rallies.",
                    "Stage 4 for > 1 month — chronic state, not a new event."))
        elif stage == 3 and recent_stage and stage_change.endswith('3'):
            alerts.append(self._alert(sym, self.SEVERITY_WARNING, "New Stage 3 — Topping",
                f"Moved {stage_change}: distribution starting. Tighten stop to ₹{num('Stop_Level'):.0f} / book partial profit.",
                "Fresh transition into Stage 3 within the last month."))
        elif stage == 2 and tt_score >= 7 and quad in ('Leading', 'Improving') and risk_to_stop > 0:
            alerts.append(self._alert(sym, self.SEVERITY_INFO, "Prime Uptrend",
                f"Stage 2, TT {tt_score}/8, RRG {quad}. Add on pullbacks; stop ₹{num('Stop_Level'):.0f} ({risk_to_stop:.1f}% risk).",
                "Full Trend Template + improving/leading relative rotation."))

        # ---- Fresh stop breach (chandelier exit) ----
        if 1 <= stop_days <= self.fresh_days and stage != 4:  # Stage 4 already carries the exit alert
            sev = self.SEVERITY_CRITICAL if stage == 3 else self.SEVERITY_WARNING
            alerts.append(self._alert(sym, sev, "Stop Breached",
                f"Closed below chandelier stop ₹{num('Stop_Level'):.0f} for {stop_days} session(s). Exit or justify the hold.",
                "Chandelier Exit = HighestHigh(22) − 3×ATR(22); fresh = breached within the last "
                f"{self.fresh_days} sessions."))

        # ---- Fresh SMA200 loss (multi-day window catches what a 1-day check misses) ----
        if 2 <= days_below_200 <= self.fresh_days and stage != 4:
            alerts.append(self._alert(sym, self.SEVERITY_WARNING, "Below SMA 200 (fresh)",
                f"{days_below_200} sessions below the 200-day MA — confirm or reclaim quickly.",
                f"Consecutive closes below SMA200 between 2 and {self.fresh_days}."))

        # ---- Relative rotation: leadership fading ----
        if quad_3w == 'Leading' and quad == 'Weakening' and 180 <= heading <= 300:
            alerts.append(self._alert(sym, self.SEVERITY_WARNING, "Leadership Fading",
                f"RRG Leading → Weakening in 3 weeks, heading {row.get('RRG_Heading_Label', '')}. Trim / tighten stops.",
                "Weekly JdK RRG vs NIFTY 500: quadrant 3 weeks ago vs now + heading."))

        # ---- Profit protection (forward: profit at risk if the stop is near/breached) ----
        if pl_pct > self.profit_protect_pct and stop_days >= 1 and stage != 4:
            alerts.append(self._alert(sym, self.SEVERITY_WARNING, "Profit at Risk",
                f"+{pl_pct:.0f}% open profit but price is below its chandelier stop ₹{num('Stop_Level'):.0f}"
                f"{' and Weekly EMA 21' if cmp < wema21 else ''}. Lock gains.",
                f"Profit > {self.profit_protect_pct}% and close below the trailing (chandelier) stop."))

        # ---- Opportunities ----
        try:
            dp = float(dist_pivot)
        except (TypeError, ValueError):
            dp = None
        if stage in (1, 2) and dp is not None and 0 <= dp <= 5 and vc < 0.8 and risk_to_stop > 0:
            alerts.append(self._alert(sym, self.SEVERITY_INFO, "Breakout Setup",
                f"{dp:.1f}% below pivot ₹{num('Pivot_High'):.0f} with volatility contracting ({vc:.2f}). Buy-stop above pivot.",
                "Stage 1/2, within 5% of 30-session high, 10d/50d volatility ratio < 0.8."))
        if quad == 'Improving' and 0 <= heading <= 90 and stage in (1, 2):
            alerts.append(self._alert(sym, self.SEVERITY_INFO, "Rotating Into Leadership",
                f"RRG Improving heading NE ({heading:.0f}°) in Stage {stage}. Watchlist for entry.",
                "Weekly RRG Improving quadrant with north-east heading."))
        if rel_vol >= self.volume_spike and num('Daily_Change_%') > 0 and stage in (1, 2):
            alerts.append(self._alert(sym, self.SEVERITY_INFO, "Volume Thrust",
                f"Relative volume {rel_vol:.1f}x on an up day in Stage {stage} — institutional demand.",
                f"Volume ≥ {self.volume_spike}x 20-day average with positive close."))

        return alerts

    # ------------------------------------------------------------------
    # Event-based (crossover) detection using historical series
    # ------------------------------------------------------------------
    @staticmethod
    def _wilder_rsi(close: pd.Series, period: int = 14) -> pd.Series:
        delta = close.diff()
        gain = delta.clip(lower=0)
        loss = -delta.clip(upper=0)
        avg_gain = gain.ewm(alpha=1 / period, adjust=False).mean()
        avg_loss = loss.ewm(alpha=1 / period, adjust=False).mean()
        rs = avg_gain / avg_loss
        return 100 - (100 / (1 + rs))

    def _check_crossovers(self, sym: str, series: pd.DataFrame) -> List[Dict]:
        """Detect transition events between yesterday and today."""
        alerts: List[Dict] = []
        close = series['close']
        if len(close) < 51:
            return alerts

        sma50 = close.rolling(50).mean()
        sma200 = close.rolling(200).mean()
        c_now, c_prev = close.iloc[-1], close.iloc[-2]

        # Price vs SMA200 reclaim / loss
        if len(close) >= 201 and not pd.isna(sma200.iloc[-2]):
            s_now, s_prev = sma200.iloc[-1], sma200.iloc[-2]
            if c_prev < s_prev and c_now >= s_now:
                alerts.append(self._alert(sym, self.SEVERITY_INFO, "Reclaimed SMA 200",
                    f"Price crossed back ABOVE the 200-day MA (₹{c_now:.0f} vs ₹{s_now:.0f}).",
                    "Yesterday's close was below SMA200, today's is above — bullish trend reclaim."))
            elif c_prev > s_prev and c_now <= s_now:
                alerts.append(self._alert(sym, self.SEVERITY_WARNING, "Lost SMA 200",
                    f"Price broke BELOW the 200-day MA (₹{c_now:.0f} vs ₹{s_now:.0f}).",
                    "Yesterday's close was above SMA200, today's is below — major trend breakdown."))

        # Price vs SMA50 crossover
        if not pd.isna(sma50.iloc[-2]):
            s_now, s_prev = sma50.iloc[-1], sma50.iloc[-2]
            if c_prev < s_prev and c_now >= s_now:
                alerts.append(self._alert(sym, self.SEVERITY_INFO, "Crossed Above SMA 50",
                    f"Price crossed ABOVE the 50-day MA (₹{c_now:.0f} vs ₹{s_now:.0f}).",
                    "Short-term momentum turned positive — price reclaimed SMA50."))
            elif c_prev > s_prev and c_now <= s_now:
                alerts.append(self._alert(sym, self.SEVERITY_INFO, "Crossed Below SMA 50",
                    f"Price crossed BELOW the 50-day MA (₹{c_now:.0f} vs ₹{s_now:.0f}).",
                    "Short-term momentum turned negative — price lost SMA50."))

        # Golden / Death cross (SMA50 vs SMA200)
        if len(close) >= 201 and not pd.isna(sma50.iloc[-2]) and not pd.isna(sma200.iloc[-2]):
            f_now, f_prev = sma50.iloc[-1], sma50.iloc[-2]
            sl_now, sl_prev = sma200.iloc[-1], sma200.iloc[-2]
            if f_prev <= sl_prev and f_now > sl_now:
                alerts.append(self._alert(sym, self.SEVERITY_INFO, "Golden Cross",
                    "SMA 50 crossed ABOVE SMA 200 — classic long-term bullish signal.",
                    "50-day MA rose above 200-day MA between the last two sessions."))
            elif f_prev >= sl_prev and f_now < sl_now:
                alerts.append(self._alert(sym, self.SEVERITY_WARNING, "Death Cross",
                    "SMA 50 crossed BELOW SMA 200 — classic long-term bearish signal.",
                    "50-day MA fell below 200-day MA between the last two sessions."))

        # RSI threshold crossings
        rsi = self._wilder_rsi(close)
        if len(rsi) >= 2 and not pd.isna(rsi.iloc[-2]):
            r_now, r_prev = rsi.iloc[-1], rsi.iloc[-2]
            if r_prev >= self.rsi_overbought and r_now < self.rsi_overbought:
                alerts.append(self._alert(sym, self.SEVERITY_INFO, "RSI Rolled Over",
                    f"RSI dropped back below {self.rsi_overbought} (now {r_now:.0f}) — overbought unwinding.",
                    f"RSI crossed down through {self.rsi_overbought}, a momentum-exhaustion trigger."))
            elif r_prev <= self.rsi_oversold and r_now > self.rsi_oversold:
                alerts.append(self._alert(sym, self.SEVERITY_INFO, "RSI Bounce",
                    f"RSI rose back above {self.rsi_oversold} (now {r_now:.0f}) — oversold bounce.",
                    f"RSI crossed up through {self.rsi_oversold}, a potential reversal trigger."))

        return alerts

    def _check_relative_drawdown(self, sym: str, series: pd.DataFrame) -> List[Dict]:
        """Compare the stock's trailing drawdown to the benchmark's."""
        if self.benchmark is None:
            return []
        close = series['close']
        bench = self.benchmark['close']
        if len(close) < 30 or len(bench) < 30:
            return []

        window = 252
        stock_dd = (close.iloc[-1] / close.tail(window).max() - 1) * 100
        bench_dd = (bench.iloc[-1] / bench.tail(window).max() - 1) * 100
        gap = stock_dd - bench_dd  # negative means stock is deeper in drawdown
        if gap <= -self.rel_underperf_pct:
            return [self._alert(sym, self.SEVERITY_WARNING, "Relative Underperformance",
                f"Down {stock_dd:.0f}% from its high while benchmark is only {bench_dd:.0f}% — lagging by {abs(gap):.0f}pp.",
                f"Stock drawdown exceeds benchmark drawdown by more than {self.rel_underperf_pct} percentage points.")]
        return []

    def _alert(self, symbol, severity, alert_type, description, methodology) -> Dict:
        return {
            'symbol': symbol,
            'severity': severity,
            'type': alert_type,
            'description': description,
            'methodology': methodology,
        }

    # ------------------------------------------------------------------
    # HTML builder
    # ------------------------------------------------------------------
    def _build_html(self, alerts: List[Dict]) -> str:
        ts = datetime.now().strftime('%Y-%m-%d %H:%M')
        rows_c = self.consolidate(alerts)
        sev_color = {'Critical': '#f85149', 'Warning': '#d29922', 'Info': '#58a6ff'}
        meta = {}
        if not self.dataset.empty and 'Symbol' in self.dataset.columns:
            for _, r in self.dataset.iterrows():
                meta[r['Symbol']] = r

        def table_for(entries, tid):
            rows, attrs = [], []
            for e in entries:
                r = meta.get(e['symbol'], {})
                g = lambda c, d=None: (r.get(c, d) if hasattr(r, 'get') else d)
                wt = g('Weight_%', g('Percentage_Allocation', 0)) or 0
                stage = g('Stage')
                st = '—' if stage is None or pd.isna(stage) else str(int(stage))
                det = '<br>'.join(f"<span style='color:{sev_color[s_]}'>●</span> <b>{html_escape(t)}</b>: {html_escape(d)}"
                                  for s_, t, d in e['details'])
                tags = ''.join(tag_pill(t, sev_color[s_]) for s_, t, _ in e['details'])
                rows.append([
                    {'text': symbol_link(e['symbol']), 'html': True},
                    {'text': f"<span style='color:{sev_color[e['severity']]};font-weight:700'>{e['severity']}</span>", 'html': True},
                    {'text': tags, 'html': True},
                    f"{float(wt):.2f}%", st, str(g('RRG_Quadrant', '—') or '—'), str(g('Signal', '—') or '—'),
                    {'text': det, 'html': True, 'class': 'det'},
                ])
                attrs.append({'data-tags': ' '.join(_slug(t) for t in e['types']) + f" sev-{e['severity'].lower()}",
                              'data-sym': base_symbol(e['symbol'])})
            if not rows:
                return "<p style='color:#3fb950;padding:20px'>✅ Nothing here.</p>"
            types = {}
            for e in entries:
                for s_, t, _ in e['details']:
                    types.setdefault(t, [0, sev_color[s_]])[0] += 1
            chips = [(_slug(t), t, n, c) for t, (n, c) in sorted(types.items(), key=lambda kv: -kv[1][0])]
            bar = render_filter_bar(tid, [('Alert type', chips)])
            return bar + render_table(['Symbol', 'Severity', 'Alerts', 'Weight', 'Stage', 'RRG', 'Signal', 'Details'],
                                      rows, table_id=tid, row_attrs=attrs, sort_hint=False)

        by = {k: [e for e in rows_c if e['severity'] == k] for k in ('Critical', 'Warning', 'Info')}
        n_stocks = max(len(self.dataset), 1)
        def _wt(sym):
            r = meta.get(sym)
            if r is None:
                return 0.0
            v = r.get('Weight_%', r.get('Percentage_Allocation', 0))
            return 0.0 if v is None or pd.isna(v) else float(v)
        w = lambda es: sum(_wt(e['symbol']) for e in es)
        kpis = render_kpis([
            ('Act now', len(by['Critical']), f"{w(by['Critical']):.1f}% of capital", '#f85149', '?tab=alerts:critical-act-now'),
            ('Review', len(by['Warning']), f"{w(by['Warning']):.1f}% of capital", '#d29922', '?tab=alerts:warning-review'),
            ('Opportunities', len(by['Info']), 'setups & rotation', '#58a6ff', '?tab=alerts:info-opportunities'),
            ('Clean', n_stocks - len(rows_c), 'no alerts', '#3fb950'),
        ])
        guide = get_how_it_works('How Alerts Are Generated (de-noised, forward-looking)', [
            ('Critical — act now', f'Only fresh breakdowns: new Stage 4 (transition within 5 sessions), stop breached within {self.fresh_days} sessions in Stage 3, or a material position (≥ {self.material_ew_mult}× equal weight or ≥ {self.material_weight_pct}%) in Stage 4.'),
            ('Warning — review', 'Chronic or recent (≤1 month) Stage 4 (exit backlog), new Stage 3, fresh stop breach in Stage 1/2, fresh SMA 200 loss, RRG Leading→Weakening, SMA 200 lost today, profit at risk (stop breached with >20% gain), relative underperformance (Stage 2 only), death cross.'),
            ('Info — opportunities', 'Prime uptrend (Stage 2 TT 7+ with Leading/Improving RRG), breakout setup (≤5% below pivot with volatility contraction), rotating into leadership (Improving + NE), volume thrust, reclaims/golden cross.'),
            ('Removed as alarms', 'Sharpe/Sortino "risk deterioration", ±2% MA proximity and stand-alone 52-week drawdown — backward-looking or state-based, they created duplicate/false alarms. They remain visible as context in other reports.'),
            ('One row per stock', 'Alerts are consolidated per holding (highest severity wins); chips filter by alert type; click a symbol to open it in the Action Center.'),
        ])
        tabs = render_tabs('alerts', [
            ('🔴 Critical — act now', table_for(by['Critical'], 'al-crit'), len(by['Critical']), '#f85149'),
            ('🟡 Warning — review', table_for(by['Warning'], 'al-warn'), len(by['Warning']), '#d29922'),
            ('🔵 Info — opportunities', table_for(by['Info'], 'al-info'), len(by['Info']), '#58a6ff'),
            ('📋 All', table_for(rows_c, 'al-all'), len(rows_c)),
            ('🧭 Guide', guide),
        ])
        nav = get_nav_bar('Alert Conditions')
        return f"""<!DOCTYPE html>
<html lang="en">
<head>
<meta charset="UTF-8"><meta name="viewport" content="width=device-width, initial-scale=1.0">
<title>Alert Conditions</title>
<style>{get_base_css()}
  td.det {{ white-space:normal; min-width:380px; font-size:0.9em; color:#c9d1d9; }}
</style>
<script>{get_sortable_table_js()}</script>
</head>
<body>
{nav}
<div class="container">
<h1>🚨 Alert Conditions</h1>
<p class="subtitle">Generated {ts} &bull; {len(rows_c)} of {n_stocks} holdings flagged &bull; {len(alerts)} signals consolidated per stock</p>
{kpis}
{tabs}
</div>
</body></html>"""
