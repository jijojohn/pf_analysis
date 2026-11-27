#!/usr/bin/env python3
"""
Interactive Dataset Filter Module
Provides filtering capabilities and interactive visualizations for the comprehensive dataset.

Every filter carries a category and polarity (bullish/bearish/neutral) so that the
master index can group/colour them. Whenever a filtered report is saved, a manifest
``filter_manifest_YYYYMMDD.json`` is (re)written next to the reports.
"""

import json
import os
import threading
from collections import namedtuple
from datetime import datetime, date
from typing import Dict, List, Optional

import numpy as np
import pandas as pd
import plotly.graph_objects as go
from plotly.subplots import make_subplots

from config_manager import get_config
from report_style import (get_base_css, get_sortable_table_js, get_nav_bar, get_how_it_works,
                          html_escape, render_table, render_tabs, render_filter_bar, render_kpis,
                          tag_pill, symbol_link, base_symbol)


# Ordered categories (label, icon) — used for manifest, sub-page navigation and the index.
FILTER_CATEGORIES = [
    ('Trend & MAs', '📈'),
    ('Minervini Stage', '🏔️'),
    ('Relative Strength', '💪'),
    ('Swing Structure', '🔀'),
    ('52-Week Range', '📏'),
    ('Volume', '📊'),
    ('Risk', '⚠️'),
    ('P&L & Allocation', '💰'),
]
FILTER_CATEGORY_NAMES = [c for c, _ in FILTER_CATEGORIES]
FILTER_POLARITIES = ('bullish', 'bearish', 'neutral')
POLARITY_COLORS = {'bullish': '#3fb950', 'bearish': '#f85149', 'neutral': '#8b949e'}

# Standard_Deviation in the dataset is ANNUALIZED volatility in percent (median ~40%).
DEFAULT_HIGH_VOLATILITY_PCT = 55.0
DEFAULT_LOW_VOLATILITY_PCT = 25.0
# Allocation filters are relative to equal weight (100 / number of holdings).
UNDERWEIGHT_MULTIPLE = 0.5
OVERWEIGHT_MULTIPLE = 2.0

SIGNAL_COLORS = {'Strong Buy': '#3fb950', 'Buy': '#7ee787', 'Hold': '#d29922',
                 'Sell': '#ff7b72', 'Strong Sell': '#f85149'}
STAGE_COLORS = {1: '#d29922', 2: '#3fb950', 3: '#ff7b72', 4: '#f85149'}
SWING_COLORS = {'Bullish': '#3fb950', 'Weakening': '#d29922', 'Topping': '#ff7b72',
                'Bearish': '#f85149', 'Neutral': '#8b949e'}

FilterDef = namedtuple('FilterDef', 'name fn category polarity description')

_MANIFEST_LOCK = threading.Lock()

try:
    from plotly.offline import get_plotlyjs_version as _pjv
    PLOTLY_CDN = f"https://cdn.plot.ly/plotly-{_pjv()}.min.js"
except Exception:  # pragma: no cover
    PLOTLY_CDN = "https://cdn.plot.ly/plotly-3.1.0.min.js"


def _num(df: pd.DataFrame, col: str) -> pd.Series:
    """Numeric column or all-NaN series when missing (filters never raise on absent columns)."""
    if col in df.columns:
        return pd.to_numeric(df[col], errors='coerce')
    return pd.Series(np.nan, index=df.index, dtype=float)


def _flag(df: pd.DataFrame, col: str) -> pd.Series:
    if col in df.columns:
        return df[col].fillna(False).astype(str).str.lower().isin(('true', '1', '1.0'))
    return pd.Series(False, index=df.index)


def _tag_slug(prefix: str, value) -> str:
    import re
    return f"{prefix}-" + (re.sub(r'[^a-z0-9]+', '-', str(value).lower()).strip('-') or 'na')


def manifest_filename(day: Optional[str] = None) -> str:
    return f"filter_manifest_{day or date.today().strftime('%Y%m%d')}.json"


class InteractiveFilter:
    """Interactive filtering and visualization for comprehensive dataset"""

    def __init__(self, comprehensive_dataset: pd.DataFrame):
        self.dataset = comprehensive_dataset.copy()
        self.filtered_dataset = self.dataset  # view, not copy — apply_filter replaces this
        self.config = get_config()
        self.filter_config = self.config.get_filter_config()
        self.tech_config = self.config.get_technical_config()

        definitions = self._create_filter_definitions()
        self.filter_criteria = {d.name: d.fn for d in definitions}
        self.filter_metadata = {d.name: {'category': d.category, 'polarity': d.polarity,
                                         'description': d.description} for d in definitions}

        # Pre-compute match counts (drives nav links, manifest and KPI context)
        self._filter_counts: Dict[str, int] = {}
        for name, fn in self.filter_criteria.items():
            try:
                self._filter_counts[name] = int(len(fn(self.dataset)))
            except Exception:
                self._filter_counts[name] = 0
        self._nonempty_filters = {n for n, c in self._filter_counts.items() if c > 0}

    def _get_volume_config(self, key: str, default: float) -> float:
        """Get volume filter configuration value"""
        volume_config = self.config.get_setting("filter_thresholds.volume_filters", {}) or {}
        return volume_config.get(key, default)

    def _get_extension_config(self, key: str, default: float) -> float:
        """Get price extension configuration value"""
        extension_config = self.config.get_setting("filter_thresholds.price_extension", {}) or {}
        return extension_config.get(key, default)

    def _get_risk_config(self, key: str, default: float) -> float:
        """Get risk filter configuration value (filter_thresholds.risk.*)"""
        risk_config = self.config.get_setting("filter_thresholds.risk", {}) or {}
        try:
            return float(risk_config.get(key, default))
        except (TypeError, ValueError):
            return default

    @staticmethod
    def _equal_weight_pct(df: pd.DataFrame) -> float:
        return 100.0 / len(df) if len(df) else 0.0

    def _create_filter_definitions(self) -> List[FilterDef]:
        """Single source of truth for filters: name, predicate, category, polarity, description."""
        fc, tc = self.filter_config, self.tech_config
        rel_vol = self._get_volume_config('relative_volume_threshold', 3.0)
        ext = self._get_extension_config('dma_200_extension_threshold', 70.0)
        hv = self._get_risk_config('high_volatility_pct', DEFAULT_HIGH_VOLATILITY_PCT)
        lv = self._get_risk_config('low_volatility_pct', DEFAULT_LOW_VOLATILITY_PCT)
        under, over = UNDERWEIGHT_MULTIPLE, OVERWEIGHT_MULTIPLE
        ew = self._equal_weight_pct

        def above(col):
            return lambda df: df[_num(df, 'CMP') > _num(df, col)]

        def below(col):
            return lambda df: df[_num(df, 'CMP') < _num(df, col)]

        def all_mas(op):
            def f(df):
                c = _num(df, 'CMP')
                m = pd.Series(True, index=df.index)
                for col in ('WEMA21', 'WEMA30', 'SMA50', 'SMA200'):
                    m &= op(c, _num(df, col))
                return df[m]
            return f

        def both_wemas(op):
            return lambda df: df[op(_num(df, 'CMP'), _num(df, 'WEMA21')) & op(_num(df, 'CMP'), _num(df, 'WEMA30'))]

        gt = lambda a, b: a > b
        lt = lambda a, b: a < b

        T, M, R, S, W, V, K, P = FILTER_CATEGORY_NAMES
        return [
            # ── Trend & MAs ──
            FilterDef("Stocks Above SMA 50", above('SMA50'), T, 'bullish',
                      "Price above the 50-day SMA — intermediate uptrend intact."),
            FilterDef("Stocks Below SMA 50", below('SMA50'), T, 'bearish',
                      "Price below the 50-day SMA — intermediate trend has weakened."),
            FilterDef("Stocks Above SMA 200", above('SMA200'), T, 'bullish',
                      "Price above the 200-day SMA — long-term uptrend."),
            FilterDef("Stocks Below SMA 200", below('SMA200'), T, 'bearish',
                      "Price below the 200-day SMA — long-term downtrend; avoid adding."),
            FilterDef("Bullish Trend (Above Weekly EMA 21 & Weekly EMA 30)", both_wemas(gt), T, 'bullish',
                      "Price above both weekly EMAs (21 & 30) — swing uptrend."),
            FilterDef("Bearish Trend (Below Weekly EMA 21 & Weekly EMA 30)", both_wemas(lt), T, 'bearish',
                      "Price below both weekly EMAs (21 & 30) — swing downtrend."),
            FilterDef("Above All Moving Averages", all_mas(gt), T, 'bullish',
                      "Price above Weekly EMA 21/30, SMA 50 and SMA 200 — full bullish alignment."),
            FilterDef("Below All Moving Averages", all_mas(lt), T, 'bearish',
                      "Price below Weekly EMA 21/30, SMA 50 and SMA 200 — full bearish alignment."),
            FilterDef(f"Price Extended from 200 DMA (> {ext}%)",
                      lambda df: df[_num(df, 'DMA200_Extension_Pct') > ext], T, 'neutral',
                      f"Price more than {ext}% above the 200-day SMA — strong but mean-reversion risk."),
            # ── Minervini Stage ──
            FilterDef("Stage 2 — Advancing (Buy Zone)", lambda df: df[_num(df, 'Stage') == 2], M, 'bullish',
                      "Minervini Stage 2 — advancing phase; the only stage to buy."),
            FilterDef("Stage 1 — Basing (Watchlist)", lambda df: df[_num(df, 'Stage') == 1], M, 'neutral',
                      "Minervini Stage 1 — basing; watch for a Stage 2 breakout."),
            FilterDef("Stage 3 — Topping (Take Profits)", lambda df: df[_num(df, 'Stage') == 3], M, 'bearish',
                      "Minervini Stage 3 — topping/distribution; tighten stops, trim."),
            FilterDef("Stage 4 — Declining (Exit)", lambda df: df[_num(df, 'Stage') == 4], M, 'bearish',
                      "Minervini Stage 4 — declining; exit or avoid."),
            FilterDef("Trend Template 7+/8 (Strongest Setups)", lambda df: df[_num(df, 'TT_Score') >= 7], M, 'bullish',
                      "Passes at least 7 of 8 Minervini Trend Template criteria."),
            FilterDef("Trend Template 6+/8 (Strong Setups)", lambda df: df[_num(df, 'TT_Score') >= 6], M, 'bullish',
                      "Passes at least 6 of 8 Minervini Trend Template criteria."),
            # ── Relative Strength ──
            FilterDef(f"Very Strong RS (RS > {fc.rs_very_strong})", lambda df: df[_num(df, 'RS') > fc.rs_very_strong], R, 'bullish',
                      f"Outperforming the benchmark by more than {fc.rs_very_strong} pts — market leaders."),
            FilterDef(f"Strong RS (RS > {fc.rs_strong})", lambda df: df[_num(df, 'RS') > fc.rs_strong], R, 'bullish',
                      f"Outperforming the benchmark by more than {fc.rs_strong} pts."),
            FilterDef(f"Weak RS (RS < {fc.rs_weak})", lambda df: df[_num(df, 'RS') < fc.rs_weak], R, 'bearish',
                      f"Underperforming the benchmark by more than {abs(fc.rs_weak)} pts."),
            FilterDef(f"Very Weak RS (RS < {fc.rs_very_weak})", lambda df: df[_num(df, 'RS') < fc.rs_very_weak], R, 'bearish',
                      f"Underperforming the benchmark by more than {abs(fc.rs_very_weak)} pts — exit candidates."),
            # ── Swing Structure ──
            FilterDef("Higher High & Higher Low (Bullish Swing)",
                      lambda df: df[_flag(df, 'HH') & _flag(df, 'HL')] if 'HH' in df.columns else df.iloc[0:0], S, 'bullish',
                      "Latest swing pivots made a higher high and a higher low — healthy uptrend structure."),
            FilterDef("Higher Low Only (Accumulation)",
                      lambda df: df[_flag(df, 'HL') & ~_flag(df, 'HH')] if 'HL' in df.columns else df.iloc[0:0], S, 'bullish',
                      "Higher low without a higher high — buyers defending dips (accumulation)."),
            FilterDef("Lower Low (Bearish — Exit Signal)",
                      lambda df: df[~_flag(df, 'HL') & ~_flag(df, 'HH')] if 'HL' in df.columns else df.iloc[0:0], S, 'bearish',
                      "Neither a higher high nor a higher low — downtrend swing structure."),
            FilterDef("Higher High Only (Topping Risk)",
                      lambda df: df[_flag(df, 'HH') & ~_flag(df, 'HL')] if 'HH' in df.columns else df.iloc[0:0], S, 'bearish',
                      "Higher high but lower low — widening swings, potential topping."),
            # ── 52-Week Range ──
            FilterDef("Near 52-Week High (within 5%)", lambda df: df[_num(df, '52wHCh%') >= -5], W, 'bullish',
                      "Within 5% of the 52-week high — breakout candidates."),
            FilterDef("Near 52-Week High (within 10%)", lambda df: df[_num(df, '52wHCh%') >= -10], W, 'bullish',
                      "Within 10% of the 52-week high — relative strength leaders."),
            FilterDef("Near 52-Week Low (within 5%)", lambda df: df[_num(df, '52wLCh%') <= 5], W, 'bearish',
                      "Within 5% of the 52-week low — under heavy pressure."),
            FilterDef("Near 52-Week Low (within 10%)", lambda df: df[_num(df, '52wLCh%') <= 10], W, 'bearish',
                      "Within 10% of the 52-week low — weak; review thesis."),
            # ── Volume ──
            FilterDef(f"High Relative Volume (>= {rel_vol}x)", lambda df: df[_num(df, 'Relative_Volume') >= rel_vol], V, 'neutral',
                      f"Today's volume at least {rel_vol}x the 20-day average — check direction of the move."),
            FilterDef("Week Volume > 2x Month Average", lambda df: df[_num(df, 'Week_Threshold_Ratio') > 1.0], V, 'neutral',
                      "5-day average volume above 2x the 21-day average — building interest."),
            # ── Risk ──
            FilterDef(f"High Volatility (>{hv:g}% annualized)", lambda df: df[_num(df, 'Standard_Deviation') > hv], K, 'bearish',
                      f"Annualized volatility above {hv:g}% — size positions smaller, use wider stops."),
            FilterDef(f"Low Volatility (<{lv:g}% annualized)", lambda df: df[_num(df, 'Standard_Deviation') < lv], K, 'neutral',
                      f"Annualized volatility below {lv:g}% — defensive / low-risk holdings."),
            FilterDef("Negative Sharpe Ratio", lambda df: df[_num(df, 'Sharpe_Ratio') < 0], K, 'bearish',
                      "Return below the risk-free rate — risk not being rewarded."),
            FilterDef("Sortino Ratio > 1", lambda df: df[_num(df, 'Sortino_Ratio') > 1], K, 'bullish',
                      "Strong downside-risk-adjusted returns (Sortino > 1)."),
            FilterDef(f"Oversold (RSI < {tc.rsi_oversold})", lambda df: df[_num(df, 'RSI') < tc.rsi_oversold], K, 'neutral',
                      f"RSI below {tc.rsi_oversold} (reference only) — stretched to the downside."),
            FilterDef(f"Overbought (RSI > {tc.rsi_overbought})", lambda df: df[_num(df, 'RSI') > tc.rsi_overbought], K, 'bearish',
                      f"RSI above {tc.rsi_overbought} (reference only) — short-term pullback risk."),
            # ── P&L & Allocation ──
            FilterDef("In Profit", lambda df: df[_num(df, 'Profit/Loss') > 0], P, 'bullish',
                      "Positions currently showing an unrealized gain."),
            FilterDef("In Loss", lambda df: df[_num(df, 'Profit/Loss') < 0], P, 'bearish',
                      "Positions currently showing an unrealized loss."),
            FilterDef(f"Overweight (>{over:g}× equal weight)",
                      lambda df: df[_num(df, 'Percentage_Allocation') > over * ew(df)], P, 'neutral',
                      f"Allocation above {over:g}× equal weight (100 / holdings) — concentration risk."),
            FilterDef(f"Underweight (<{under:g}× equal weight)",
                      lambda df: df[_num(df, 'Percentage_Allocation') < under * ew(df)], P, 'neutral',
                      f"Allocation below {under:g}× equal weight — too small to matter; add or exit."),
            FilterDef("All Stocks", lambda df: df, P, 'neutral', "Every holding in the portfolio."),
        ]

    @staticmethod
    def _safe_filename(name: str) -> str:
        """Convert a filter name to a browser-safe filename component."""
        return (name
                .replace(" ", "_")
                .replace("(", "")
                .replace(")", "")
                .replace("%", "pct")
                .replace(">", "_greater_than_")
                .replace("<", "_less_than_")
                .replace("=", "_equals_")
                .replace("&", "_and_")
                .replace("/", "_or_")
                .replace(":", "_")
                .replace("-", "_")
                .replace(".", "_")
                .replace(",", "_")
                .replace("×", "x")
                .replace("'", "")
                .replace('"', ""))

    def report_filename(self, filter_name: str, day: Optional[str] = None) -> str:
        """Filename of the filtered report for ``filter_name`` (dated today by default)."""
        day = day or date.today().strftime('%Y%m%d')
        return f"filtered_report_{self._safe_filename(filter_name)}_{day}.html"

    def apply_filter(self, filter_name: str) -> pd.DataFrame:
        """Apply selected filter to dataset"""
        if filter_name in self.filter_criteria:
            self.filtered_dataset = self.filter_criteria[filter_name](self.dataset)
            print(f"🔍 Applied filter: '{filter_name}'")
            print(f"📊 Filtered dataset: {len(self.filtered_dataset)} stocks from {len(self.dataset)} total")
            return self.filtered_dataset
        else:
            print(f"❌ Unknown filter: {filter_name}")
            return self.dataset

    def get_available_filters(self) -> List[str]:
        """Get list of available filter criteria"""
        return list(self.filter_criteria.keys())

    def get_filter_metadata(self, filter_name: str) -> dict:
        """Category / polarity / description for a filter (neutral defaults if unknown)."""
        return self.filter_metadata.get(filter_name, {'category': 'P&L & Allocation', 'polarity': 'neutral',
                                                      'description': ''})

    # ------------------------------------------------------------------
    # Manifest
    # ------------------------------------------------------------------
    def get_manifest_entries(self, day: Optional[str] = None) -> List[dict]:
        """One entry per filter: {name, file, count, category, polarity, description}.

        ``file`` is None for filters with zero matches (no report is generated for them).
        """
        entries = []
        for name in self.filter_criteria:
            meta = self.filter_metadata[name]
            count = self._filter_counts.get(name, 0)
            entries.append({
                'name': name,
                'file': self.report_filename(name, day) if count > 0 else None,
                'count': count,
                'category': meta['category'],
                'polarity': meta['polarity'],
                'description': meta['description'],
            })
        return entries

    def write_manifest(self, entries: Optional[List[dict]] = None, output_dir: str = "reports") -> str:
        """Write ``filter_manifest_YYYYMMDD.json`` atomically (thread-safe); returns its path."""
        day = date.today().strftime('%Y%m%d')
        if entries is None:
            entries = self.get_manifest_entries(day)
        payload = {
            'generated': datetime.now().isoformat(timespec='seconds'),
            'total_holdings': int(len(self.dataset)),
            'categories': FILTER_CATEGORY_NAMES,
            'filters': entries,
        }
        os.makedirs(output_dir, exist_ok=True)
        path = os.path.join(output_dir, manifest_filename(day))
        tmp = f"{path}.{os.getpid()}.{threading.get_ident()}.tmp"
        with _MANIFEST_LOCK:
            with open(tmp, 'w', encoding='utf-8') as f:
                json.dump(payload, f, indent=2, ensure_ascii=False)
            os.replace(tmp, path)
        return path

    def _get_filter_specific_guidance(self, filter_name: str) -> dict:
        """Get filter-specific guidance for report headers"""
        guidance = {
            "Week Volume > 2x Month Average": {
                "what": "Stocks where the last 5-day average volume exceeds 2x the monthly (21-day) average volume. This identifies gradual volume increases during the current week, suggesting building accumulation or emerging market interest.",
                "how": "• <strong>Check volume columns:</strong> Compare Week_Avg_Volume vs Volume_Threshold_2x (2x monthly average)<br>• <strong>Volume ratio:</strong> Week_Threshold_Ratio >1.0 means current week exceeds the 2x monthly threshold<br>• <strong>Gradual buildup:</strong> This filter is more sensitive than yearly comparisons, catching early trends<br>• <strong>Confirm with price:</strong> Look for steady price advance or base-building patterns<br>• <strong>Monitor trend:</strong> Use Weekly EMA 21/30 to confirm if volume increase accompanies uptrend",
                "action": "• <strong>Ratio 1.0-1.2:</strong> Moderate buildup - early accumulation signal, monitor closely<br>• <strong>Ratio 1.2-1.5:</strong> Strong buildup - increasing interest, consider gradual entry<br>• <strong>Ratio >1.5:</strong> Significant surge - investigate catalyst, potential breakout imminent<br>• <strong>With uptrend (above Weekly EMAs):</strong> Bullish accumulation - favorable entry on pullbacks<br>• <strong>With basing pattern:</strong> Potential breakout setup - prepare for position entry<br>• <strong>With downtrend:</strong> Distribution or capitulation - exercise caution, wait for reversal"
            },
            f"High Relative Volume (>= {self._get_volume_config('relative_volume_threshold', 3.0)}x)": {
                "what": f"Stocks with current day volume at least {self._get_volume_config('relative_volume_threshold', 3.0)}x their 20-day average. Identifies single-day volume spikes often caused by news, earnings, or institutional activity.",
                "how": "• <strong>Relative_Volume column:</strong> Shows current volume vs 20-day average<br>• <strong>Check Daily_Change_%:</strong> Understand if volume spike is on up or down move<br>• <strong>Review recent news:</strong> Identify catalyst for unusual volume<br>• <strong>Compare with Week_Year ratio:</strong> Distinguish single-day spike from sustained increase",
                "action": "• <strong>With positive price:</strong> Potential breakout - wait for confirmation or enter with tight stop<br>• <strong>With negative price:</strong> Panic selling or distribution - avoid or short with caution<br>• <strong>Research catalyst:</strong> News-driven spikes often reverse, structural changes persist<br>• <strong>Set alerts:</strong> Monitor if elevated volume continues over multiple days"
            },
            f"Price Extended from 200 DMA (> {self._get_extension_config('dma_200_extension_threshold', 70.0)}%)": {
                "what": f"Stocks trading more than {self._get_extension_config('dma_200_extension_threshold', 70.0)}% above their 200-day moving average. Indicates strong momentum but also potential overextension and mean reversion risk.",
                "how": "• <strong>DMA200_Extension_Pct:</strong> Shows percentage above/below 200 DMA<br>• <strong>Check RSI:</strong> RSI >70 confirms overbought conditions<br>• <strong>Review allocation:</strong> High allocations in extended stocks increase portfolio risk<br>• <strong>Compare with SMA 200:</strong> Moving average provides dynamic support level",
                "action": "• <strong>Profitable positions:</strong> Consider partial profit-taking to lock in gains<br>• <strong>RSI >70:</strong> High probability of pullback - raise stops or reduce position<br>• <strong>New entries:</strong> Wait for pullback to 50% retracement or key support<br>• <strong>Trend followers:</strong> Trail stop below recent swing lows to protect gains"
            },
            "In Profit": {
                "what": "All stocks currently showing positive returns (Profit/Loss > 0). Helps identify winners in your portfolio for profit-taking or position management decisions.",
                "how": "• <strong>Sort by Profit/Loss:</strong> Identify biggest winners<br>• <strong>Check Allocation %:</strong> Ensure winners haven't become oversized<br>• <strong>Review Sharpe Ratio:</strong> Verify risk-adjusted performance<br>• <strong>Monitor RSI & extension:</strong> Assess if stocks are overextended",
                "action": "• <strong>Large gains (>30%):</strong> Take partial profits, let remainder run<br>• <strong>Oversized positions (>15%):</strong> Trim to maintain diversification<br>• <strong>High RSI (>70):</strong> Set trailing stops to protect gains<br>• <strong>Strong fundamentals:</strong> Hold winners, don't sell too early"
            },
            "In Loss": {
                "what": "All stocks currently showing negative returns (Profit/Loss < 0). Critical for loss management, stop-loss decisions, and portfolio cleanup.",
                "how": "• <strong>Sort by Profit/Loss:</strong> Identify biggest losers<br>• <strong>Check thesis:</strong> Determine if loss is temporary or fundamental change<br>• <strong>Review RSI:</strong> RSI <30 may indicate oversold bounce opportunity<br>• <strong>Analyze Standard_Deviation:</strong> High volatility increases risk",
                "action": "• <strong>Small losses (<-10%):</strong> Re-evaluate thesis, hold if intact<br>• <strong>Medium losses (-10% to -20%):</strong> Strict review - exit if thesis broken<br>• <strong>Large losses (>-20%):</strong> Strong sell candidate unless high conviction<br>• <strong>Averaging down:</strong> Only if fundamentals strong and RSI <30"
            },
            "All Stocks": {
                "what": "Complete unfiltered portfolio view showing all stocks with comprehensive technical indicators, risk metrics, and performance data.",
                "how": "• <strong>Sort by any metric:</strong> Click column headers for multi-dimensional analysis<br>• <strong>Compare across indicators:</strong> RSI, RS, Sharpe Ratio, Allocation<br>• <strong>Use as baseline:</strong> Compare against specific filter results<br>• <strong>Export data:</strong> Download comprehensive dataset for custom analysis",
                "action": "• <strong>Scan RSI extremes:</strong> Identify overbought (>70) and oversold (<30) stocks<br>• <strong>Review allocations:</strong> Ensure no single stock exceeds 20% of portfolio<br>• <strong>Check losers:</strong> Stocks with negative Sharpe Ratio need attention<br>• <strong>Apply filters:</strong> Use specific filters to drill into subsets of interest"
            },
            "Bullish Trend (Above Weekly EMA 21 & Weekly EMA 30)": {
                "what": "Stocks trading above both Weekly EMA 21 and Weekly EMA 30 moving averages, indicating short to intermediate-term bullish momentum and uptrend confirmation.",
                "how": "• <strong>Verify trend:</strong> Both moving averages should be sloping upward<br>• <strong>Check Daily_Change_%:</strong> Positive daily changes confirm momentum<br>• <strong>Review allocation:</strong> Consider overweighting strong trending stocks<br>• <strong>Monitor RSI:</strong> Avoid entries when RSI >70 (overheated)",
                "action": "• <strong>Existing positions:</strong> Hold and let trends run, trail stops below Weekly EMAs<br>• <strong>New entries:</strong> Buy on pullbacks to Weekly EMA 21 support<br>• <strong>Exit signal:</strong> Close below Weekly EMA 21 warrants profit-taking<br>• <strong>Portfolio allocation:</strong> Can maintain higher weights in strong uptrends"
            },
            "Bearish Trend (Below Weekly EMA 21 & Weekly EMA 30)": {
                "what": "Stocks trading below both Weekly EMA 21 and Weekly EMA 30, signaling downtrends and potential continued weakness until trend reversal confirmed.",
                "how": "• <strong>Identify weakness:</strong> Both Weekly EMAs acting as resistance<br>• <strong>Check RSI:</strong> RSI <30 may signal oversold bounce opportunity<br>• <strong>Review P/L:</strong> Determine if stop-loss levels breached<br>• <strong>Monitor volume:</strong> High volume selloff more concerning than low volume drift",
                "action": "• <strong>Cut losses:</strong> Exit or reduce positions if fundamental thesis broken<br>• <strong>Oversold bounce:</strong> Only trade if RSI <20 and quality stock<br>• <strong>Wait for confirmation:</strong> Require close above Weekly EMA 21 before re-entering<br>• <strong>Reduce allocation:</strong> Minimize exposure to downtrending stocks"
            },
            "Above All Moving Averages": {
                "what": "Stocks trading above Weekly EMA 21, Weekly EMA 30, SMA 50, and SMA 200 - the strongest trend confirmation indicating all timeframes are bullish.",
                "how": "• <strong>Confirm multi-timeframe trend:</strong> All MAs sloping upward is ideal<br>• <strong>Check extension:</strong> Review DMA200_Extension_Pct for overextension risk<br>• <strong>Monitor momentum:</strong> RSI and Daily_Change_% show trend strength<br>• <strong>Assess allocations:</strong> These leaders may deserve higher weights",
                "action": "• <strong>Core holdings:</strong> Can hold larger positions in these strongest stocks<br>• <strong>Pullback entries:</strong> Buy dips to SMA 50 or Weekly EMA 30 support<br>• <strong>Trail stops:</strong> Use SMA 50 or Weekly EMA 30 as dynamic stop levels<br>• <strong>Rebalancing:</strong> Take partial profits if allocation exceeds 20%"
            },
            "Below All Moving Averages": {
                "what": "Stocks below all key moving averages (Weekly EMA 21, Weekly EMA 30, SMA 50, SMA 200) - strongest bearish signal requiring caution or exit.",
                "how": "• <strong>Assess damage:</strong> Check Profit/Loss and drawdown severity<br>• <strong>Review fundamentals:</strong> Determine if decline is technical or fundamental<br>• <strong>Check RSI:</strong> Extreme oversold (RSI <20) may indicate capitulation<br>• <strong>Monitor for reversal:</strong> Need closes above at least Weekly EMA 21 to rebuild trust",
                "action": "• <strong>High priority review:</strong> These are your weakest positions<br>• <strong>Consider exits:</strong> Unless strong fundamental conviction, exit or reduce size<br>• <strong>Strict stops:</strong> Any further decline below recent lows is final exit signal<br>• <strong>Reallocation:</strong> Move capital to Above All Moving Averages stocks"
            },
            "Near 52-Week High (within 5%)": {
                "what": "Stocks within 5% of their 52-week highs, showing extreme relative strength and potential breakout candidates or overextension risk.",
                "how": "• <strong>Check 52wHCh%:</strong> Values between -5% to 0% indicate proximity to highs<br>• <strong>Review volume:</strong> High volume near highs suggests accumulation<br>• <strong>Monitor RSI:</strong> RSI >70 increases pullback risk<br>• <strong>Assess profit level:</strong> Significant gains may warrant profit-taking",
                "action": "• <strong>Breakout watch:</strong> New highs with volume may signal continuation<br>• <strong>Profit-taking:</strong> Take partial profits if RSI >75 or allocation >15%<br>• <strong>Tight stops:</strong> Trail stops to lock in gains if stock breaks to new high<br>• <strong>New entries:</strong> Wait for breakout and retest before adding positions"
            },
            "Near 52-Week Low (within 5%)": {
                "what": "Stocks within 5% of 52-week lows, indicating significant weakness. Can be value opportunities or continued deterioration depending on context.",
                "how": "• <strong>Check 52wLCh%:</strong> Values between 0% to 5% show proximity to lows<br>• <strong>Review RSI:</strong> RSI <30 may indicate oversold capitulation<br>• <strong>Analyze fundamentals:</strong> Determine if decline is justified<br>• <strong>Check volume:</strong> Climax selling on high volume can mark bottoms",
                "action": "• <strong>Quality stocks:</strong> RSI <20 with good fundamentals = potential value<br>• <strong>Falling knives:</strong> Avoid stocks with deteriorating fundamentals<br>• <strong>Staged entry:</strong> If accumulating, do so in small increments<br>• <strong>Strict stops:</strong> Exit immediately if stock breaks to new 52-week low"
            },
            "Negative Sharpe Ratio": {
                "what": "Stocks with Sharpe Ratio <0, meaning losses or returns below risk-free rate. These positions destroy risk-adjusted returns and require action.",
                "how": "• <strong>Sharpe_Ratio column:</strong> Negative values indicate underperformance<br>• <strong>Check Profit/Loss:</strong> Quantify actual losses<br>• <strong>Review thesis:</strong> Determine if problem is temporary or structural<br>• <strong>Compare alternatives:</strong> Identify better risk-adjusted opportunities",
                "action": "• <strong>Immediate review:</strong> All negative Sharpe positions need evaluation<br>• <strong>Exit priority:</strong> Close positions with Sharpe <-0.5 unless strong conviction<br>• <strong>Opportunity cost:</strong> Capital better deployed in positive Sharpe stocks<br>• <strong>Portfolio drag:</strong> Negative Sharpe stocks hurt overall portfolio performance"
            },
            "Sortino Ratio > 1": {
                "what": "Stocks with Sortino Ratio above 1, indicating strong risk-adjusted returns relative to downside risk. These stocks provide good returns without excessive downside volatility.",
                "how": "• <strong>Sortino > 1:</strong> Returns significantly exceed downside risk<br>• <strong>Compare to Sharpe:</strong> If Sortino much higher, stock has favorable upside asymmetry<br>• <strong>Check trend:</strong> Verify with moving average alignment<br>• <strong>Review allocation:</strong> Can justify larger position sizes",
                "action": "• <strong>Sortino 1.0-1.5:</strong> Good risk-adjusted performance - maintain positions<br>• <strong>Sortino 1.5-2.0:</strong> Very good - consider increasing allocation<br>• <strong>Sortino >2.0:</strong> Excellent - core holdings, can be 10-15% positions<br>• <strong>Portfolio building:</strong> Build portfolio around Sortino >1 stocks"
            },
            f"Strong RS (RS > {self.filter_config.rs_strong})": {
                "what": f"Stocks with Relative Strength above {self.filter_config.rs_strong}, outperforming the market average. Strong momentum candidates for continued outperformance.",
                "how": "• <strong>RS column:</strong> Compares stock performance vs market average<br>• <strong>Check trend:</strong> Verify with moving averages alignment<br>• <strong>Monitor RSI:</strong> Strong RS with low RSI = best opportunities<br>• <strong>Review allocation:</strong> Market leaders can justify higher weights",
                "action": f"• <strong>RS >{self.filter_config.rs_very_strong}:</strong> Very strong - core holdings, maintain or increase allocation<br>• <strong>RS {self.filter_config.rs_strong}-{self.filter_config.rs_very_strong}:</strong> Strong - good holds, trail stops to protect gains<br>• <strong>Rotation strategy:</strong> Rotate from weak RS to strong RS stocks<br>• <strong>New capital:</strong> Prioritize deployment into strongest RS stocks"
            },
            f"Weak RS (RS < {self.filter_config.rs_weak})": {
                "what": f"Stocks with Relative Strength below {self.filter_config.rs_weak}, underperforming the market. Warning signal requiring defensive action or exit.",
                "how": "• <strong>RS column:</strong> Values below market average indicate underperformance<br>• <strong>Check trend:</strong> Confirm if in confirmed downtrend<br>• <strong>Review fundamentals:</strong> Determine cause of weakness<br>• <strong>Assess alternatives:</strong> Compare to Strong RS opportunities",
                "action": f"• <strong>RS <{self.filter_config.rs_very_weak}:</strong> Very weak - strong exit candidates<br>• <strong>RS {self.filter_config.rs_very_weak}-{self.filter_config.rs_weak}:</strong> Weak - reduce allocation, tight stops<br>• <strong>Reallocate capital:</strong> Move funds to Strong RS stocks<br>• <strong>Hold only if:</strong> Clear fundamental catalyst expected soon"
            }
        }
        
        # Add Moving Average filters
        guidance.update({
            "Stocks Below SMA 50": {
                "what": "Stocks below 50-day Simple Moving Average, signaling intermediate-term trend weakness and potential transition to downtrend.",
                "how": "• <strong>CMP < SMA 50:</strong> Losing key support level<br>• <strong>Check SMA 200:</strong> If both broken, significant weakness<br>• <strong>Volume analysis:</strong> High volume break = serious, low volume = possible retest<br>• <strong>RSI context:</strong> Deep oversold may create bounce opportunity",
                "action": "• <strong>Reduce exposure:</strong> Lighten positions or exit if below multiple MAs<br>• <strong>Wait for recovery:</strong> Need sustained move back above SMA 50<br>• <strong>Reassess trend:</strong> May be transitioning from uptrend to downtrend<br>• <strong>Capital preservation:</strong> Better opportunities likely exist elsewhere"
            },
            "Stocks Above SMA 50": {
                "what": "Stocks above 50-day Simple Moving Average, maintaining intermediate-term uptrend and showing price strength relative to recent history.",
                "how": "• <strong>CMP > SMA 50:</strong> Healthy intermediate trend<br>• <strong>Pullback zones:</strong> SMA 50 often provides support on corrections<br>• <strong>Trend confirmation:</strong> Ideally also above SMA 200 for full trend alignment<br>• <strong>Monitor RSI:</strong> Can hold positions even if RSI dips to 40-50 range",
                "action": "• <strong>Position management:</strong> Hold and add on pullbacks to SMA 50<br>• <strong>Stop placement:</strong> Use SMA 50 as trailing stop reference<br>• <strong>Swing trades:</strong> Good for multi-week holding periods<br>• <strong>Exit criteria:</strong> Decisive close below SMA 50 warrants re-evaluation"
            },
            "Stocks Below SMA 200": {
                "what": "Stocks below 200-day Simple Moving Average, in long-term downtrend or correction phase. Major warning signal requiring defensive action.",
                "how": "• <strong>CMP < SMA 200:</strong> Long-term trend is bearish<br>• <strong>Check extension:</strong> How far below? Deep oversold may be extreme<br>• <strong>Fundamental review:</strong> Determine if secular decline or cyclical<br>• <strong>Monitor for base:</strong> Bottoming patterns take time to form",
                "action": "• <strong>High priority exits:</strong> Strong sell signal unless deep value or turnaround story<br>• <strong>Avoid new purchases:</strong> Catching falling knife is dangerous<br>• <strong>Require proof:</strong> Need sustained move above SMA 200 for re-entry<br>• <strong>Capital allocation:</strong> Focus on Above SMA 200 stocks instead"
            },
            "Stocks Above SMA 200": {
                "what": "Stocks above 200-day Simple Moving Average, in confirmed long-term uptrend. Core holding candidates with established bullish bias.",
                "how": "• <strong>CMP > SMA 200:</strong> Long-term trend is bullish<br>• <strong>Major support:</strong> SMA 200 provides key support on corrections<br>• <strong>Check all MAs:</strong> Best when above all moving averages<br>• <strong>Extension risk:</strong> Monitor DMA200_Extension_Pct for overextension",
                "action": "• <strong>Core holdings:</strong> Can maintain larger position sizes<br>• <strong>Buy dips:</strong> Pullbacks to SMA 200 are high-probability entries<br>• <strong>Long-term holds:</strong> Suitable for buy-and-hold strategy<br>• <strong>Trend following:</strong> Stay invested as long as above SMA 200"
            },
            f"Oversold (RSI < {self.tech_config.rsi_oversold})": {
                "what": f"Stocks with RSI below {self.tech_config.rsi_oversold}, indicating oversold conditions. Potential bounce candidates but confirm quality before buying weakness.",
                "how": f"• <strong>RSI < {self.tech_config.rsi_oversold}:</strong> Oversold momentum reading<br>• <strong>Quality check:</strong> Good fundamentals increase bounce probability<br>• <strong>Trend context:</strong> Uptrend oversold = opportunity, downtrend oversold = caution<br>• <strong>Volume analysis:</strong> Climax volume on selloff can mark turning point",
                "action": "• <strong>Quality stocks:</strong> Consider scaling into positions<br>• <strong>Wait for turn:</strong> Look for RSI to start rising before entry<br>• <strong>Small positions:</strong> Start with 50% normal size, add if confirms<br>• <strong>Stop loss:</strong> Exit if makes new low after oversold reading"
            },
            f"Overbought (RSI > {self.tech_config.rsi_overbought})": {
                "what": f"Stocks with RSI above {self.tech_config.rsi_overbought}, indicating overbought conditions. Pullback risk elevated, consider profit-taking or tightening stops.",
                "how": f"• <strong>RSI > {self.tech_config.rsi_overbought}:</strong> Overbought momentum<br>• <strong>Check trend:</strong> Strong uptrends can stay overbought for extended periods<br>• <strong>Extension metrics:</strong> Review DMA200_Extension_Pct for additional context<br>• <strong>Volume confirmation:</strong> Rising volume with RSI >70 = caution",
                "action": "• <strong>Take profits:</strong> Partial profit-taking prudent especially if RSI >75<br>• <strong>Trail stops:</strong> Move stops to recent swing lows to protect gains<br>• <strong>Avoid new entries:</strong> Wait for RSI to cool below 60<br>• <strong>Strong trends:</strong> Can hold but be prepared for 5-10% pullback"
            }
        })
        
        # Add remaining specific filters
        guidance.update({
            "Near 52-Week High (within 10%)": {
                "what": "Stocks within 10% of 52-week highs, demonstrating relative strength. Can be breakout candidates or due for pullback depending on context.",
                "how": "• <strong>52wHCh% >= -10%:</strong> Strong relative strength position<br>• <strong>Check momentum:</strong> Rising or falling into the highs?<br>• <strong>Volume analysis:</strong> High volume = accumulation, low volume = weak<br>• <strong>Compare RSI:</strong> RSI >70 near highs = caution, RSI 50-70 = healthy",
                "action": "• <strong>Breakout watch:</strong> Monitor for new high on expanding volume<br>• <strong>Existing positions:</strong> Trail stops to lock in gains<br>• <strong>Partial profits:</strong> Consider trimming 25-30% near highs<br>• <strong>New entries:</strong> Wait for breakout and retest or pullback to support"
            },
            "Near 52-Week Low (within 10%)": {
                "what": "Stocks within 10% of 52-week lows, under significant pressure. Potential value plays for contrarians if fundamentals intact, otherwise avoid.",
                "how": "• <strong>52wLCh% <= 10%:</strong> Near recent lows, under pressure<br>• <strong>Fundamental check:</strong> Bad news or just technical weakness?<br>• <strong>RSI levels:</strong> RSI <30 improves odds of bounce<br>• <strong>Support zones:</strong> Look for signs of basing or reversal patterns",
                "action": "• <strong>Contrarian opportunity:</strong> If quality stock with RSI <20, consider small position<br>• <strong>Wait for confirmation:</strong> Need to see higher low or RSI upturn<br>• <strong>Avoid weak fundamentals:</strong> Don't try to catch falling knives<br>• <strong>Set tight stops:</strong> Exit on any new 52-week low"
            },
            f"Very Strong RS (RS > {self.filter_config.rs_very_strong})": {
                "what": f"Stocks with Relative Strength above {self.filter_config.rs_very_strong}, in the top tier of market performers. True market leaders deserving core allocation.",
                "how": f"• <strong>RS > {self.filter_config.rs_very_strong}:</strong> Elite market performance<br>• <strong>Compare across sectors:</strong> Identify leading sectors<br>• <strong>Trend confirmation:</strong> Verify with moving average alignment<br>• <strong>Monitor for exhaustion:</strong> Even leaders need rest - check RSI",
                "action": f"• <strong>Core holdings:</strong> Can allocate 10-15% per position<br>• <strong>Buy dips:</strong> Pullbacks to moving averages are high-probability entries<br>• <strong>Stay invested:</strong> Don't sell leaders prematurely - let winners run<br>• <strong>Rotation risk:</strong> Monitor for RS deterioration as early exit signal"
            },
            f"Very Weak RS (RS < {self.filter_config.rs_very_weak})": {
                "what": f"Stocks with Relative Strength below {self.filter_config.rs_very_weak}, among the weakest market performers. High priority for exits and capital redeployment.",
                "how": f"• <strong>RS < {self.filter_config.rs_very_weak}:</strong> Significant underperformance<br>• <strong>Check sector:</strong> Entire sector weak or just this stock?<br>• <strong>Fundamental review:</strong> Is there path to improvement?<br>• <strong>Opportunity cost:</strong> Compare to Very Strong RS alternatives",
                "action": f"• <strong>Exit priority:</strong> Top candidates for portfolio cleanup<br>• <strong>Reallocate capital:</strong> Move to Very Strong RS stocks<br>• <strong>Hold only if:</strong> Clear near-term catalyst with defined risk<br>• <strong>Stop losses:</strong> Use tight stops - don't let losses expand further"
            }
        })
        
        # Generic guidance for filters not in the dictionary
        default_guidance = {
            "what": html_escape(self.filter_metadata.get(filter_name, {}).get('description')
                                or f"Stocks that meet the filter criteria: {filter_name}."),
            "how": "• <strong>Review the table:</strong> Click column headers to sort by any metric<br>• <strong>Compare stocks:</strong> Identify best performers within this filtered set<br>• <strong>Cross-reference:</strong> Check other filters to validate signals<br>• <strong>Monitor changes:</strong> Track how stocks move in/out of this filter over time",
            "action": "• <strong>Verify with multiple indicators:</strong> Don't rely on single filter<br>• <strong>Check allocations:</strong> Ensure diversification across positions<br>• <strong>Set price alerts:</strong> Monitor key stocks for entry/exit signals<br>• <strong>Review regularly:</strong> Market conditions change, reassess filter relevance"
        }
        
        return guidance.get(filter_name, default_guidance)

    # ------------------------------------------------------------------
    # Table
    # ------------------------------------------------------------------
    TABLE_COLUMNS = [
        'Symbol', 'CMP', 'Daily_Change_%', 'Stage', 'TT_Score', 'Signal', 'Signal_Confidence',
        'Composite_Score', 'Score_Rank', 'Swing_Trend', 'RS', 'RS_Trend',
        'WEMA21', 'WEMA30', 'SMA50', 'SMA200', '52wHCh%', '52wLCh%', 'RSI',
        'Standard_Deviation', 'Sharpe_Ratio', 'Sortino_Ratio', 'Profit/Loss', 'Profit_Loss_Pct',
        'Percentage_Allocation', 'Relative_Volume', 'Week_Threshold_Ratio', 'DMA200_Extension_Pct',
        '1W%', '1M%', '3M%', '6M%', '1Y%', 'Stage_Action', 'Signal_Reason',
    ]
    COL_LABELS = {
        'WEMA21': 'Weekly EMA 21', 'WEMA30': 'Weekly EMA 30', 'SMA50': 'SMA 50', 'SMA150': 'SMA 150',
        'SMA200': 'SMA 200', 'Daily_Change_%': 'Day %', 'TT_Score': 'TT', 'Signal_Confidence': 'Conf',
        'Composite_Score': 'Score', 'Score_Rank': 'Rank', 'Swing_Trend': 'Swing', 'RS_Trend': 'RS Trend',
        'Standard_Deviation': 'Ann. Vol %', 'Sharpe_Ratio': 'Sharpe', 'Sortino_Ratio': 'Sortino',
        'Profit_Loss_Pct': 'P&L %', 'Percentage_Allocation': 'Alloc %', 'Relative_Volume': 'Rel Vol',
        'Week_Avg_Volume': 'Week Avg Vol', 'Month_Avg_Volume': 'Month Avg Vol',
        'Week_Threshold_Ratio': 'Week/2xMonth', 'DMA200_Extension_Pct': 'Ext vs 200DMA %',
        'Stage_Action': 'Stage Action', 'Signal_Reason': 'Signal Reason',
    }
    _PCT_COLS = {'Daily_Change_%', '52wHCh%', '52wLCh%', 'Standard_Deviation', 'Percentage_Allocation',
                 'DMA200_Extension_Pct', 'Profit_Loss_Pct', '1W%', '1M%', '3M%', '6M%', '1Y%'}
    _RUPEE_COLS = {'CMP', 'WEMA21', 'WEMA30', 'SMA50', 'SMA150', 'SMA200', '52wH', '52wL', 'Profit/Loss'}
    _SIGNED_COLS = {'Daily_Change_%', '52wHCh%', 'DMA200_Extension_Pct', 'Profit/Loss', 'Profit_Loss_Pct',
                    'RS', '1W%', '1M%', '3M%', '6M%', '1Y%', 'Sharpe_Ratio', 'Sortino_Ratio'}

    def _format_cell(self, col: str, value):
        """Return a render_table cell dict for a dataset value."""
        if col == 'Symbol':
            return {'text': symbol_link(value), 'html': True}
        if col == 'Signal':
            return {'text': tag_pill(value, SIGNAL_COLORS.get(str(value), '#8b949e')), 'html': True}
        if col == 'Stage':
            try:
                st = int(float(value))
                return {'text': tag_pill(f"S{st}", STAGE_COLORS.get(st, '#8b949e')), 'html': True}
            except (TypeError, ValueError):
                return '—'
        if col == 'Swing_Trend':
            return {'text': tag_pill(value, SWING_COLORS.get(str(value), '#8b949e')), 'html': True}
        if col in ('HH', 'HL'):
            return '✔' if str(value).lower() in ('true', '1', '1.0') else '·'
        if isinstance(value, (bool, np.bool_)) or not isinstance(value, (int, float, np.number)):
            if value is None or (isinstance(value, float) and np.isnan(value)):
                return '—'
            if col in ('Signal_Verdict', 'Signal_Reason'):
                vd = str(value).lower()
                css = 'positive' if ('buy' in vd or 'accumulate' in vd) else 'negative' if ('sell' in vd or 'exit' in vd) else ''
                return {'text': value, 'class': css}
            return value
        if pd.isna(value):
            return '—'
        v = float(value)
        css = ''
        if col in self._SIGNED_COLS:
            css = 'positive' if v > 0 else 'negative' if v < 0 else ''
        elif col == 'Composite_Score':
            css = 'positive' if v >= 65 else 'negative' if v <= 35 else ''
        elif col == 'RSI':
            css = 'overbought' if v > 70 else 'oversold' if v < 30 else ''
        elif col in ('Relative_Volume', 'Week_Threshold_Ratio'):
            css = 'overbought' if v >= 3.0 else 'positive' if v >= 1.2 else ''
        if col in self._RUPEE_COLS:
            text = f"₹{v:,.0f}" if col == 'Profit/Loss' else f"₹{v:,.2f}"
        elif col in self._PCT_COLS:
            text = f"{v:.2f}%"
        elif col in ('Week_Avg_Volume', 'Month_Avg_Volume'):
            text = f"{int(v):,}"
        elif col in ('Score_Rank', 'TT_Score', 'Signal_Confidence'):
            text = f"{int(v)}"
        elif col == 'Composite_Score':
            text = f"{v:.1f}"
        else:
            text = f"{v:.2f}"
        return {'text': text, 'class': css} if css else text

    @staticmethod
    def _row_tags(row) -> str:
        tags = []
        if pd.notna(row.get('Signal')):
            tags.append(_tag_slug('sig', row.get('Signal')))
        try:
            tags.append(f"stage-{int(float(row.get('Stage')))}")
        except (TypeError, ValueError):
            pass
        if pd.notna(row.get('Swing_Trend')):
            tags.append(_tag_slug('swing', row.get('Swing_Trend')))
        return ' '.join(tags)

    def _chip_groups(self, df: pd.DataFrame) -> list:
        groups = []
        if 'Signal' in df.columns:
            order = ['Strong Buy', 'Buy', 'Hold', 'Sell', 'Strong Sell']
            vc = df['Signal'].value_counts()
            chips = [(_tag_slug('sig', s), s, int(vc[s]), SIGNAL_COLORS.get(s, '#8b949e'))
                     for s in order + [x for x in vc.index if x not in order] if s in vc.index]
            if chips:
                groups.append(('Signal', chips))
        if 'Stage' in df.columns:
            vc = _num(df, 'Stage').dropna().astype(int).value_counts()
            chips = [(f"stage-{s}", f"Stage {s}", int(vc[s]), STAGE_COLORS.get(s, '#8b949e')) for s in sorted(vc.index)]
            if chips:
                groups.append(('Stage', chips))
        if 'Swing_Trend' in df.columns:
            vc = df['Swing_Trend'].value_counts()
            order = ['Bullish', 'Weakening', 'Topping', 'Bearish', 'Neutral']
            chips = [(_tag_slug('swing', s), s, int(vc[s]), SWING_COLORS.get(s, '#8b949e'))
                     for s in order + [x for x in vc.index if x not in order] if s in vc.index]
            if chips:
                groups.append(('Swing', chips))
        return groups

    def generate_filtered_table_html(self, filter_name: str = "All Stocks") -> str:
        """Sortable, chip-filterable HTML table for the filtered dataset."""
        filtered_data = self.apply_filter(filter_name)
        if filtered_data.empty:
            return f"<div class='section'><p>No stocks match <strong>{html_escape(filter_name)}</strong>.</p></div>"

        cols = [c for c in self.TABLE_COLUMNS if c in filtered_data.columns]
        df = filtered_data
        if 'Composite_Score' in df.columns:
            df = df.sort_values('Composite_Score', ascending=False)
        rows, attrs = [], []
        for _, r in df.iterrows():
            rows.append([self._format_cell(c, r[c]) for c in cols])
            attrs.append({'data-tags': self._row_tags(r), 'data-sym': base_symbol(r.get('Symbol', ''))})
        table_id = 'flt-table'
        bar = render_filter_bar(table_id, self._chip_groups(df))
        table = render_table([self.COL_LABELS.get(c, c) for c in cols], rows, table_id=table_id, row_attrs=attrs)
        return f"<div class='section'>{bar}{table}</div>"

    # ------------------------------------------------------------------
    # Charts
    # ------------------------------------------------------------------
    @staticmethod
    def _dark_layout(fig, height: int, title: str = None):
        spikes = dict(showspikes=True, spikemode='across', spikesnap='cursor', spikethickness=1,
                      spikedash='dot', spikecolor='#8b949e', gridcolor='#21262d', color='#8b949e')
        fig.update_layout(
            title=title, template='plotly_dark', paper_bgcolor='#161b22', plot_bgcolor='#0d1117',
            font=dict(color='#c9d1d9'), hovermode='closest', height=height, autosize=True,
            margin=dict(l=50, r=20, t=60 if title else 30, b=40),
            legend=dict(bgcolor='rgba(22,27,34,0.9)', bordercolor='#30363d', borderwidth=1, font=dict(size=10)),
        )
        fig.update_xaxes(**spikes)
        fig.update_yaxes(**spikes)
        return fig

    @staticmethod
    def _fig_div(fig, div_id: str) -> str:
        # plotly.js is loaded ONCE from the CDN in <head>; figures are emitted as bare divs.
        return fig.to_html(include_plotlyjs=False, full_html=False, div_id=div_id,
                           config={'displaylogo': False, 'responsive': True})

    @staticmethod
    def _prepare_close_matrix(historical_data: pd.DataFrame, symbols: List[str], days: int = 365) -> pd.DataFrame:
        """Wide close-price matrix (dates × base symbols) for the last ``days`` calendar days."""
        hist = historical_data
        if 'Date' in hist.columns and 'date' not in hist.columns:
            hist = hist.rename(columns={'Date': 'date'})
        if 'date' in hist.columns:
            hist = hist.assign(date=pd.to_datetime(hist['date'], errors='coerce')).dropna(subset=['date']).set_index('date')
        elif not isinstance(hist.index, pd.DatetimeIndex):
            hist = hist.set_axis(pd.to_datetime(hist.index, errors='coerce'), axis=0)
            hist = hist[hist.index.notna()]
        if hist.empty or 'Symbol' not in hist.columns or 'close' not in hist.columns:
            return pd.DataFrame()
        wanted = {base_symbol(s) for s in symbols}
        hist = hist.assign(_b=hist['Symbol'].map(base_symbol))
        hist = hist[hist['_b'].isin(wanted)]
        if hist.empty:
            return pd.DataFrame()
        start = hist.index.max() - pd.Timedelta(days=days)
        hist = hist[hist.index >= start]
        wide = hist.reset_index().pivot_table(index=hist.index.name or 'index', columns='_b',
                                              values='close', aggfunc='last')
        return wide.sort_index()

    def generate_filtered_cumulative_returns_chart(self, filter_name: str = "All Stocks",
                                                  historical_data: pd.DataFrame = None) -> str:
        """Equal-weighted cumulative return of the filtered basket (weekly points, last 12 months).

        Individual stocks are included as hidden (legend-toggleable) lines; only the top
        holdings by allocation are shown by default to keep the chart readable and small.
        """
        filtered_data = self.apply_filter(filter_name)
        if filtered_data.empty or historical_data is None or len(historical_data) == 0:
            return "<p class='sort-hint'>No historical price data available for this filter.</p>"
        try:
            symbols = filtered_data['Symbol'].tolist()
            wide = self._prepare_close_matrix(historical_data, symbols)
            if wide.empty:
                return "<p class='sort-hint'>No historical price data available for this filter.</p>"

            daily_ret = wide.pct_change(fill_method=None)
            basket = daily_ret.mean(axis=1, skipna=True).dropna()
            basket_cum = ((1 + basket).cumprod() - 1) * 100
            # Weekly sampling (Friday close) keeps swing-relevant shape at ~1/5 the payload.
            weekly_basket = basket_cum.resample('W-FRI').last().dropna()
            if len(basket_cum):
                weekly_basket.loc[basket_cum.index[-1]] = basket_cum.iloc[-1]
                weekly_basket = weekly_basket[~weekly_basket.index.duplicated(keep='last')].sort_index()

            # Regular W-FRI grid (the current, partial week is labelled with its Friday).
            weekly_close = wide.resample('W-FRI').last()
            first = wide.apply(lambda s: s.dropna().iloc[0] if s.notna().any() else np.nan)
            stock_cum = (weekly_close.divide(first) - 1) * 100

            fig = go.Figure()
            alloc = (filtered_data.assign(_b=filtered_data['Symbol'].map(base_symbol))
                     .set_index('_b')['Percentage_Allocation']
                     if 'Percentage_Allocation' in filtered_data.columns else pd.Series(dtype=float))
            order = sorted(stock_cum.columns, key=lambda b: -float(alloc.get(b, 0) or 0))
            palette = ['#ff7f0e', '#2ca02c', '#d62728', '#9467bd', '#8c564b', '#e377c2',
                       '#bcbd22', '#17becf', '#f2cc60', '#79c0ff']
            # Individual lines use a fixed weekly grid (x0 + dx) instead of per-point date strings.
            x0 = weekly_close.index[0].strftime('%Y-%m-%d') if len(weekly_close) else None
            week_ms = 7 * 24 * 3600 * 1000
            for i, b in enumerate(order):
                s = stock_cum[b]
                if s.dropna().empty or x0 is None:
                    continue
                fig.add_trace(go.Scatter(
                    x0=x0, dx=week_ms, y=[None if pd.isna(v) else round(float(v), 1) for v in s],
                    mode='lines', name=b, connectgaps=True,
                    line=dict(color=palette[i % len(palette)], width=1.2, dash='dot'),
                    hovertemplate=f'<b>{b}</b> %{{x}}<br>%{{y:.1f}}%<extra></extra>',
                    visible='legendonly'))
            fig.add_trace(go.Scatter(
                x=weekly_basket.index.strftime('%Y-%m-%d').tolist(), y=weekly_basket.round(2).tolist(),
                mode='lines', name='Equal-weight basket', line=dict(color='#58a6ff', width=4),
                hovertemplate='<b>Basket</b> %{x}<br>%{y:.1f}%<extra></extra>'))
            fig.add_hline(y=0, line_dash='dash', line_color='#8b949e', opacity=0.5)
            self._dark_layout(fig, 520, f"Equal-weight cumulative return — {len(symbols)} stocks (weekly, 12M)")
            fig.update_layout(legend=dict(orientation='v', x=1.01, y=1, bgcolor='rgba(22,27,34,0.9)',
                                          font=dict(size=10)), margin=dict(r=140))
            fig.update_yaxes(title='Cumulative return (%)')

            kpis = ''
            if len(basket_cum):
                cur, mx, mn = basket_cum.iloc[-1], basket_cum.max(), basket_cum.min()
                vol = basket.std() * np.sqrt(252) * 100
                kpis = render_kpis([
                    ('12M basket return', f"{cur:+.1f}%", 'equal-weight', '#3fb950' if cur >= 0 else '#f85149'),
                    ('Peak', f"{mx:+.1f}%", 'best point in 12M', '#3fb950'),
                    ('Trough', f"{mn:+.1f}%", 'worst point in 12M', '#f85149'),
                    ('Annualized vol', f"{vol:.1f}%", 'basket daily returns', '#8b949e'),
                ])
            return (f"{kpis}<p class='sort-hint'>Thick blue line = equal-weight basket. Individual stocks "
                    f"are hidden (legend sorted by allocation) — click a name to show it, double-click to isolate.</p>"
                    f"{self._fig_div(fig, 'cum-chart')}")
        except Exception as e:
            return f"<p class='sort-hint'>Error generating cumulative returns chart: {html_escape(e)}</p>"

    def generate_comparison_charts(self, filter_name: str = "All Stocks") -> str:
        """2×2 dashboard: trend distance, composite score, 52-week position, risk vs return."""
        filtered_data = self.apply_filter(filter_name)
        if filtered_data.empty:
            return "<p>No data available for comparison charts.</p>"
        df = filtered_data.assign(_b=filtered_data['Symbol'].map(base_symbol))
        fig = make_subplots(rows=2, cols=2, vertical_spacing=0.16, horizontal_spacing=0.08, subplot_titles=(
            '% vs Weekly EMA 30', 'Composite Score (colour = signal)',
            'Distance from 52-Week High (%)', 'Risk vs Return (Ann. Vol % vs Sharpe)'))

        def bar(col_vals, row, col, colors=None, name=''):
            s = col_vals.dropna().sort_values(ascending=False)
            c = colors.reindex(s.index).tolist() if colors is not None else \
                ['#3fb950' if v >= 0 else '#f85149' for v in s]
            fig.add_trace(go.Bar(x=df.loc[s.index, '_b'].tolist(), y=s.round(2).tolist(), marker_color=c,
                                 name=name, showlegend=False,
                                 hovertemplate='%{x}: %{y:.1f}<extra></extra>'), row=row, col=col)

        if 'WEMA30' in df.columns:
            bar((_num(df, 'CMP') / _num(df, 'WEMA30') - 1) * 100, 1, 1, name='vs WEMA30')
        if 'Composite_Score' in df.columns:
            sig_colors = df['Signal'].map(SIGNAL_COLORS).fillna('#8b949e') if 'Signal' in df.columns else None
            bar(_num(df, 'Composite_Score'), 1, 2, colors=sig_colors, name='Score')
        if '52wHCh%' in df.columns:
            bar(_num(df, '52wHCh%'), 2, 1, name='52wHCh%')
        if {'Standard_Deviation', 'Sharpe_Ratio'}.issubset(df.columns):
            sig_colors = df['Signal'].map(SIGNAL_COLORS).fillna('#8b949e') if 'Signal' in df.columns else '#a371f7'
            fig.add_trace(go.Scatter(
                x=_num(df, 'Standard_Deviation').round(2).tolist(), y=_num(df, 'Sharpe_Ratio').round(2).tolist(),
                mode='markers+text' if len(df) <= 25 else 'markers', text=df['_b'].tolist(),
                textposition='top center', textfont=dict(size=9),
                marker=dict(size=9, color=sig_colors.tolist() if hasattr(sig_colors, 'tolist') else sig_colors,
                            line=dict(width=0.5, color='#0d1117')),
                showlegend=False, hovertemplate='<b>%{text}</b><br>Vol %{x:.1f}%<br>Sharpe %{y:.2f}<extra></extra>'),
                row=2, col=2)
        self._dark_layout(fig, 680)
        fig.update_xaxes(tickfont=dict(size=8))
        return self._fig_div(fig, 'comparison-charts')

    # ------------------------------------------------------------------
    # Insights: KPIs + "What's Working" / "Needs Attention"
    # ------------------------------------------------------------------
    def _kpi_html(self, df: pd.DataFrame) -> str:
        n, total = len(df), max(len(self.dataset), 1)
        alloc = _num(df, 'Percentage_Allocation').sum()
        total_alloc = _num(self.dataset, 'Percentage_Allocation').sum() or 100.0
        cap_share = alloc / total_alloc * 100 if total_alloc else 0.0
        score = _num(df, 'Composite_Score').mean()
        sig = df['Signal'].value_counts() if 'Signal' in df.columns else pd.Series(dtype=int)
        buys = int(sig.get('Strong Buy', 0) + sig.get('Buy', 0))
        holds = int(sig.get('Hold', 0))
        sells = int(sig.get('Sell', 0) + sig.get('Strong Sell', 0))
        pnl = _num(df, 'Profit/Loss')
        winners = int((pnl > 0).sum())
        pnl_pct = _num(df, 'Profit_Loss_Pct').mean()
        items = [
            ('Matches', f"{n}", f"{n / total * 100:.0f}% of {total} holdings", '#58a6ff'),
            ('Capital share', f"{cap_share:.1f}%", f"vs {n / total * 100:.0f}% if equal-weight", '#a371f7'),
            ('Avg score', '—' if pd.isna(score) else f"{score:.0f}", 'composite 0–100',
             '#8b949e' if pd.isna(score) else '#3fb950' if score >= 65 else '#d29922' if score >= 40 else '#f85149'),
            ('Signal mix', f"<span style='color:#3fb950'>{buys}</span> · <span style='color:#d29922'>{holds}</span> · "
                           f"<span style='color:#f85149'>{sells}</span>", 'Buy · Hold · Sell', '#c9d1d9'),
            ('In profit', f"{winners}/{n}", '' if pd.isna(pnl_pct) else f"avg P&L {pnl_pct:+.1f}%",
             '#3fb950' if winners * 2 >= n else '#f85149'),
        ]
        return render_kpis(items)

    def _generate_working_vs_attention(self, df: pd.DataFrame) -> str:
        """Two-column 'What's Working / Needs Attention' cards."""
        if df.empty:
            return ""
        working, attention = [], []

        def names(sub, col, n=5, largest=True):
            if col not in sub.columns or sub.empty:
                return ''
            s = sub.nlargest(n, col) if largest else sub.nsmallest(n, col)
            return ', '.join(symbol_link(x) for x in s['Symbol'])

        pnl = _num(df, 'Profit/Loss')
        if (pnl > 0).sum() > (pnl < 0).sum():
            working.append(f"{int((pnl > 0).sum())} of {len(df)} in profit")
        if (pnl < 0).any():
            attention.append(f"{int((pnl < 0).sum())} in loss — biggest drags: {names(df[pnl < 0], 'Profit/Loss', 3, False)}")

        stage = _num(df, 'Stage')
        if (stage == 2).any():
            working.append(f"{int((stage == 2).sum())} in Stage 2 (advancing): {names(df[stage == 2], 'Composite_Score')}")
        if (stage == 4).any():
            attention.append(f"{int((stage == 4).sum())} in Stage 4 (declining) — exit candidates: "
                             f"{names(df[stage == 4], 'Composite_Score', 5, False)}")

        rs = _num(df, 'RS')
        if (rs > 0).sum() > (rs < 0).sum():
            working.append(f"{int((rs > 0).sum())} outperforming the benchmark (RS > 0)")
        if (rs < 0).sum() > len(df) * 0.4:
            attention.append(f"{int((rs < 0).sum())} underperforming the benchmark — review allocation")

        if 'Swing_Trend' in df.columns:
            sw = df['Swing_Trend']
            if (sw == 'Bullish').any():
                working.append(f"{int((sw == 'Bullish').sum())} with bullish swing structure (HH+HL)")
            if (sw == 'Bearish').sum() > 0:
                attention.append(f"{int((sw == 'Bearish').sum())} with bearish swing structure (lower lows)")

        cmp_, w21, w30 = _num(df, 'CMP'), _num(df, 'WEMA21'), _num(df, 'WEMA30')
        bull = (cmp_ > w21) & (cmp_ > w30)
        bear = (cmp_ < w21) & (cmp_ < w30)
        if bull.sum() > bear.sum():
            working.append(f"{int(bull.sum())} above both Weekly EMA 21 & 30")
        if bear.any():
            attention.append(f"{int(bear.sum())} below both Weekly EMAs")

        sharpe = _num(df, 'Sharpe_Ratio')
        if (sharpe > 1).any():
            working.append(f"{int((sharpe > 1).sum())} with Sharpe > 1: {names(df[sharpe > 1], 'Sharpe_Ratio')}")
        if (sharpe < 0).any():
            attention.append(f"{int((sharpe < 0).sum())} with negative Sharpe — risk not rewarded")

        hv = self._get_risk_config('high_volatility_pct', DEFAULT_HIGH_VOLATILITY_PCT)
        vol = _num(df, 'Standard_Deviation')
        if (vol > hv).any():
            attention.append(f"{int((vol > hv).sum())} with annualized volatility > {hv:g}% — size down")

        def _li(items, fallback):
            return ''.join(f'<li>{i}</li>' for i in items) if items else f"<li>{fallback}</li>"

        return f"""
        <div style="display:grid; grid-template-columns:repeat(auto-fit,minmax(320px,1fr)); gap:12px;">
          <div style="background:#0f2417; border:1px solid #238636; padding:14px 18px; border-radius:10px;">
            <h4 style="margin:0 0 8px 0; color:#3fb950;">✅ What's Working</h4>
            <ul style="margin:0; padding-left:18px; line-height:1.7;">{_li(working, "No strong positives in this view")}</ul>
          </div>
          <div style="background:#2a1215; border:1px solid #da3633; padding:14px 18px; border-radius:10px;">
            <h4 style="margin:0 0 8px 0; color:#f85149;">⚠️ Needs Attention</h4>
            <ul style="margin:0; padding-left:18px; line-height:1.7;">{_li(attention, "No critical concerns in this view")}</ul>
          </div>
        </div>
        """

    # ------------------------------------------------------------------
    # Navigation between filters (grouped dropdown + same-category chips)
    # ------------------------------------------------------------------
    def _filter_nav_html(self, current: str, day: str) -> str:
        cur_cat = self.get_filter_metadata(current)['category']
        optgroups, chips = [], []
        for cat, icon in FILTER_CATEGORIES:
            names = [n for n in self.filter_criteria
                     if self.filter_metadata[n]['category'] == cat and n in self._nonempty_filters]
            if not names:
                continue
            opts = ''.join(
                f"<option value='{html_escape(self.report_filename(n, day))}'{' selected' if n == current else ''}>"
                f"{html_escape(n)} ({self._filter_counts[n]})</option>" for n in names)
            optgroups.append(f"<optgroup label='{icon} {html_escape(cat)}'>{opts}</optgroup>")
            if cat == cur_cat:
                for n in names:
                    pol = self.filter_metadata[n]['polarity']
                    active = ' active' if n == current else ''
                    chips.append(f"<a class='ui-chip{active}' style='--c:{POLARITY_COLORS[pol]}' "
                                 f"href='{html_escape(self.report_filename(n, day))}'>{html_escape(n)}"
                                 f"<span class='cnt'>{self._filter_counts[n]}</span></a>")
        select = (f"<select class='flt-select' onchange='if(this.value)location.href=this.value'>"
                  f"{''.join(optgroups)}</select>")
        return (f"<div class='flt-nav'><span class='lbl'>Jump to filter</span>{select}"
                f"<span class='lbl'>{html_escape(cur_cat)}:</span>{''.join(chips)}</div>")

    # ------------------------------------------------------------------
    # Save
    # ------------------------------------------------------------------
    _EXTRA_CSS = """
    .flt-nav { display:flex; flex-wrap:wrap; align-items:center; gap:6px; margin:8px 0 4px; }
    .flt-nav .lbl { color:#8b949e; font-size:0.8em; text-transform:uppercase; letter-spacing:.05em; margin-right:2px; }
    .flt-nav a.ui-chip { text-decoration:none; }
    .flt-select { background:#161b22; color:#c9d1d9; border:1px solid #30363d; border-radius:8px; padding:5px 8px;
                  max-width:100%; font-size:0.9em; margin-right:10px; }
    .flt-head { display:flex; flex-wrap:wrap; align-items:center; gap:8px; margin:4px 0; }
    .flt-head h1 { margin:0; font-size:1.5em; }
    .flt-desc { color:#8b949e; margin:2px 0 6px; font-size:0.92em; }
    """

    def save_filtered_report(self, filter_name: str = "All Stocks",
                             historical_data: pd.DataFrame = None,
                             output_dir: str = "reports") -> str:
        """Generate and save complete filtered report.

        Returns the file path, or None for unknown filters / filters with 0 matches.
        Also (re)writes ``filter_manifest_YYYYMMDD.json`` in ``output_dir``.
        """
        if filter_name not in self.filter_criteria:
            print(f"⏭️  Skipping unknown filter '{filter_name}'")
            return None
        filtered_data = self.apply_filter(filter_name)
        if filtered_data.empty:
            print(f"⏭️  Skipping report for '{filter_name}' — 0 stocks match this filter")
            return None

        os.makedirs(output_dir, exist_ok=True)
        day = date.today().strftime('%Y%m%d')
        filepath = os.path.join(output_dir, self.report_filename(filter_name, day))
        meta = self.get_filter_metadata(filter_name)
        guidance = self._get_filter_specific_guidance(filter_name)
        pol_color = POLARITY_COLORS[meta['polarity']]

        table_html = self.generate_filtered_table_html(filter_name)
        charts_html = (self.generate_filtered_cumulative_returns_chart(filter_name, historical_data)
                       + self.generate_comparison_charts(filter_name))
        insights_html = self._generate_working_vs_attention(filtered_data)
        guide_html = get_how_it_works("How This Report Works", [
            ("Filter definition", html_escape(meta['description'])),
            ("What This Shows", guidance['what']),
            ("How to Use It", guidance['how']),
            ("Recommended Actions", guidance['action']),
            ("Notes", "Ann. Vol % = annualized volatility. Allocation filters are relative to equal weight "
                      "(100 / number of holdings). RSI is reference-only (not used in scoring/signals). "
                      "Click a symbol to open it in the Action Center; use the chips to narrow the table."),
        ])
        n = len(filtered_data)
        tabs = render_tabs('flt', [
            ('📋 Table', table_html, n),
            ('📈 Charts', charts_html),
            ('✅/⚠ Working vs Attention', insights_html),
            ('🧭 Guide', guide_html),
        ])

        html_content = f"""<!DOCTYPE html>
<html lang="en">
<head>
<meta charset="UTF-8">
<meta name="viewport" content="width=device-width, initial-scale=1.0">
<title>Filter: {html_escape(filter_name)}</title>
<style>{get_base_css()}{self._EXTRA_CSS}</style>
<script>{get_sortable_table_js()}</script>
<script src="{PLOTLY_CDN}" charset="utf-8"></script>
</head>
<body>
{get_nav_bar(f"Filter: {html_escape(filter_name)}")}
<div class="container">
  <div class="flt-head"><h1>🎯 {html_escape(filter_name)}</h1>
    {tag_pill(meta['category'], '#58a6ff')}{tag_pill(meta['polarity'], pol_color)}</div>
  <p class="flt-desc">{html_escape(meta['description'])} &bull; Generated {datetime.now().strftime('%d %b %Y %I:%M %p')}</p>
  {self._filter_nav_html(filter_name, day)}
  {self._kpi_html(filtered_data)}
  {tabs}
  <div class="footer">Portfolio Analysis System - Interactive Filtering &bull; Generated: {datetime.now().strftime('%Y-%m-%d %H:%M:%S')}</div>
</div>
</body>
</html>
"""
        with open(filepath, 'w', encoding='utf-8') as f:
            f.write(html_content)
        try:
            self.write_manifest(output_dir=output_dir)
        except Exception as e:
            print(f"⚠️  Could not write filter manifest: {e}")

        print(f"💾 Filtered report saved: {filepath}")
        return filepath
