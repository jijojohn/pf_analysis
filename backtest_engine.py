#!/usr/bin/env python3
"""
Signal Backtest Engine
======================
Validates the *approach* behind the system's signals by replaying transparent,
reconstructable entry setups across each stock's price history and measuring
forward returns. Instead of asking "is this stock a Buy today?", it answers
"historically, when this setup fired, how often did it work and by how much?".

Setups are event-based (they fire on a transition, e.g. price reclaiming the
200-day MA), so they map directly to the crossover alerts in alert_engine.py.

Output: signal_backtest_YYYYMMDD.html — win rate, average/median forward return
and expectancy per setup and per holding horizon.
"""

import os
from datetime import date, datetime
from typing import Dict, List, Optional

import numpy as np
import pandas as pd

from config_manager import get_config
from data_utils import clean_close_nan
from report_style import (
    get_base_css, get_sortable_table_js, get_nav_bar, get_how_it_works, render_table,
    render_tabs, render_kpis,
)


class SignalBacktester:
    """Replay entry setups historically and measure forward returns."""

    SMALL_SAMPLE = 20  # results with fewer triggers are flagged as statistically weak

    def __init__(self, historical_data: pd.DataFrame, benchmark_data: Optional[pd.DataFrame] = None):
        """
        Args:
            historical_data: combined OHLCV frame for all holdings (``Symbol`` column).
            benchmark_data: optional benchmark OHLCV frame/Series (NIFTY 500). When
                omitted, the cached ``price_cache/{benchmark}_data.pkl`` is used
                (cache-only, no network). Pass ``False`` to disable excess returns.
        """
        self.config = get_config()
        self.reports_dir = self.config.get_setting("system_settings.reports_directory", "reports")
        bt_cfg = self.config.get_setting("backtest_settings", {}) or {}
        self.horizons: List[int] = bt_cfg.get("horizons", [5, 21, 63])
        self.rsi_period: int = bt_cfg.get("rsi_period", 14)
        self.rsi_oversold: int = bt_cfg.get("rsi_oversold", 30)
        # Overlap control: ignore re-triggers of the same setup on the same stock
        # within this many bars (whipsaw reclaims would otherwise inflate n).
        self.cooldown: int = int(bt_cfg.get("event_cooldown", 10))
        self.benchmark_symbol = self.config.get_setting("benchmark_settings.rs_benchmark_index", "^CRSLDX")
        self.benchmark_name = self.config.get_setting("benchmark_settings.rs_benchmark_name", "NIFTY 500")
        self.history = self._index_history(historical_data)
        if benchmark_data is False:
            self.benchmark: Optional[pd.Series] = None
        else:
            self.benchmark = self._prepare_benchmark(
                benchmark_data if benchmark_data is not None else self._load_cached_benchmark())

    # ------------------------------------------------------------------
    # Data preparation
    # ------------------------------------------------------------------
    def _index_history(self, historical_data: Optional[pd.DataFrame]) -> Dict[str, pd.Series]:
        """Return {symbol: close-series} indexed by date, cleaned & sorted."""
        result: Dict[str, pd.Series] = {}
        if historical_data is None or historical_data.empty or 'Symbol' not in historical_data.columns:
            return result
        for sym, grp in historical_data.groupby('Symbol'):
            df = grp.copy()
            if 'Date' in df.columns and 'date' not in df.columns:
                df = df.rename(columns={'Date': 'date'})
            if 'date' in df.columns:
                df['date'] = pd.to_datetime(df['date'])
                df = df.set_index('date')
            if not isinstance(df.index, pd.DatetimeIndex):
                try:
                    df.index = pd.to_datetime(df.index)
                except Exception:
                    continue
            df = clean_close_nan(df).sort_index()
            if 'close' in df.columns and len(df) >= 60:
                result[sym] = df['close']
        return result

    def _load_cached_benchmark(self) -> Optional[pd.DataFrame]:
        cache_dir = self.config.get_setting("system_settings.cache_directory", "price_cache")
        path = os.path.join(cache_dir, f"{self.benchmark_symbol}_data.pkl")
        try:
            return pd.read_pickle(path) if os.path.exists(path) else None
        except Exception:
            return None

    @staticmethod
    def _prepare_benchmark(data) -> Optional[pd.Series]:
        """Return a clean, date-indexed benchmark close Series (or None)."""
        if data is None:
            return None
        if isinstance(data, pd.Series):
            ser = data.copy()
        else:
            if data.empty or 'close' not in data.columns:
                return None
            df = data
            if 'date' in df.columns:
                df = df.set_index('date')
            ser = df['close']
        try:
            ser.index = pd.to_datetime(ser.index)
        except Exception:
            return None
        ser = pd.to_numeric(ser, errors='coerce').dropna()
        ser = ser[~ser.index.duplicated(keep='last')].sort_index()
        return ser if len(ser) else None

    @staticmethod
    def _wilder_rsi(close: pd.Series, period: int) -> pd.Series:
        delta = close.diff()
        gain = delta.clip(lower=0)
        loss = -delta.clip(upper=0)
        avg_gain = gain.ewm(alpha=1 / period, adjust=False).mean()
        avg_loss = loss.ewm(alpha=1 / period, adjust=False).mean()
        rs = avg_gain / avg_loss
        return 100 - (100 / (1 + rs))

    # ------------------------------------------------------------------
    # Event detection
    # ------------------------------------------------------------------
    def _detect_events(self, close: pd.Series) -> Dict[str, List[int]]:
        """Return {setup_name: [positional indices where setup fired]}."""
        events: Dict[str, List[int]] = {
            "SMA50 Reclaim": [],
            "SMA200 Reclaim": [],
            "Golden Cross": [],
            "RSI Oversold Bounce": [],
        }
        n = len(close)
        sma50 = close.rolling(50).mean()
        sma200 = close.rolling(200).mean()
        rsi = self._wilder_rsi(close, self.rsi_period)
        c = close.values
        s50 = sma50.values
        s200 = sma200.values
        r = rsi.values

        # Every indicator at bar i uses closes[0..i] only (no look-ahead); the
        # trade is assumed to be taken at close[i], when the setup is known.
        rsi_warmup = 3 * self.rsi_period  # Wilder RMA needs a few periods to stabilise
        last: Dict[str, int] = {}

        def add(setup: str, i: int) -> None:
            if i - last.get(setup, -10 ** 9) > self.cooldown:
                events[setup].append(i)
                last[setup] = i

        for i in range(1, n):
            # SMA50 reclaim
            if not np.isnan(s50[i - 1]) and c[i - 1] < s50[i - 1] and c[i] >= s50[i]:
                add("SMA50 Reclaim", i)
            # SMA200 reclaim
            if not np.isnan(s200[i - 1]) and c[i - 1] < s200[i - 1] and c[i] >= s200[i]:
                add("SMA200 Reclaim", i)
            # Golden cross
            if (not np.isnan(s50[i - 1]) and not np.isnan(s200[i - 1])
                    and s50[i - 1] <= s200[i - 1] and s50[i] > s200[i]):
                add("Golden Cross", i)
            # RSI oversold bounce
            if (i >= rsi_warmup and not np.isnan(r[i - 1])
                    and r[i - 1] <= self.rsi_oversold and r[i] > self.rsi_oversold):
                add("RSI Oversold Bounce", i)
        return events

    # ------------------------------------------------------------------
    # Backtest
    # ------------------------------------------------------------------
    def run(self) -> Dict[str, Dict[int, Dict]]:
        """Return {setup: {horizon: stats}}.

        stats = {count, win_rate, avg, median, expectancy} (absolute forward
        returns, entry close[t] -> exit close[t+h]) plus benchmark-relative
        fields {excess_count, excess_avg, excess_median, beat_rate} and a
        ``small_sample`` flag (count < SMALL_SAMPLE).
        """
        fwd: Dict[str, Dict[int, List[float]]] = {}
        exc: Dict[str, Dict[int, List[float]]] = {}
        for close in self.history.values():
            c = close.values
            n = len(c)
            bench = None
            if self.benchmark is not None:
                # As-of alignment: benchmark close on/just before each stock bar
                bench = self.benchmark.reindex(close.index, method='ffill').values
            events = self._detect_events(close)
            for setup, idxs in events.items():
                fwd.setdefault(setup, {h: [] for h in self.horizons})
                exc.setdefault(setup, {h: [] for h in self.horizons})
                for i in idxs:
                    for h in self.horizons:
                        j = i + h
                        if j < n and c[i] > 0:
                            ret = (c[j] / c[i] - 1) * 100
                            fwd[setup][h].append(ret)
                            if bench is not None and bench[i] > 0 and not np.isnan(bench[j]):
                                exc[setup][h].append(ret - (bench[j] / bench[i] - 1) * 100)

        results: Dict[str, Dict[int, Dict]] = {}
        for setup, by_h in fwd.items():
            results[setup] = {}
            for h, rets in by_h.items():
                stats = self._summarize(rets)
                ex = np.array(exc[setup][h], dtype=float)
                stats.update({
                    "excess_count": int(len(ex)),
                    "excess_avg": round(float(ex.mean()), 2) if len(ex) else None,
                    "excess_median": round(float(np.median(ex)), 2) if len(ex) else None,
                    "beat_rate": round(float((ex > 0).mean() * 100), 1) if len(ex) else None,
                    "small_sample": stats["count"] < self.SMALL_SAMPLE,
                })
                results[setup][h] = stats
        return results

    @staticmethod
    def _summarize(rets: List[float]) -> Dict:
        if not rets:
            return {"count": 0, "win_rate": 0.0, "avg": 0.0, "median": 0.0, "expectancy": 0.0}
        arr = np.array(rets, dtype=float)
        wins = arr[arr > 0]
        losses = arr[arr <= 0]
        win_rate = len(wins) / len(arr) * 100
        avg_win = wins.mean() if len(wins) else 0.0
        avg_loss = losses.mean() if len(losses) else 0.0
        # Expectancy per trade = P(win)*avgWin + P(loss)*avgLoss
        p_win = len(wins) / len(arr)
        expectancy = p_win * avg_win + (1 - p_win) * avg_loss
        return {
            "count": int(len(arr)),
            "win_rate": round(win_rate, 1),
            "avg": round(float(arr.mean()), 2),
            "median": round(float(np.median(arr)), 2),
            "expectancy": round(float(expectancy), 2),
        }

    # ------------------------------------------------------------------
    # Reporting
    # ------------------------------------------------------------------
    def generate_report(self) -> str:
        results = self.run()
        os.makedirs(self.reports_dir, exist_ok=True)
        ts = date.today().strftime('%Y%m%d')
        filepath = os.path.join(self.reports_dir, f"signal_backtest_{ts}.html")
        html = self._build_html(results)
        with open(filepath, 'w', encoding='utf-8') as f:
            f.write(html)
        total_events = sum(r[self.horizons[0]]["count"] for r in results.values()) if results else 0
        print(f"✅ Signal backtest report saved: {filepath} ({total_events} events across {len(self.history)} stocks)")
        return filepath

    def _build_html(self, results: Dict[str, Dict[int, Dict]]) -> str:
        ts = datetime.now().strftime('%Y-%m-%d %H:%M')
        nav = get_nav_bar('Signal Backtest')
        hz = ", ".join(str(h) for h in self.horizons)
        bench_note = (f"Excess = stock forward return − {self.benchmark_name} forward return over the same bars"
                      if self.benchmark is not None else "Benchmark series unavailable — excess returns not computed")
        how = get_how_it_works('How This Backtest Works', [
            ('Purpose', 'Measures how the system\'s entry setups performed historically — validating the approach, not predicting the future.'),
            ('Setups', 'Event-based triggers: SMA50/SMA200 reclaim, Golden Cross, RSI oversold bounce (same logic as crossover alerts).'),
            ('No look-ahead', 'Indicators at bar t use closes up to t only. Entry = close of the signal bar t; exit = close at t+h. Events whose t+h is in the future are excluded.'),
            ('Overlap control', f'Re-triggers of the same setup on the same stock within {self.cooldown} bars are ignored (whipsaw de-duplication). RSI events need {3 * self.rsi_period} bars of warm-up.'),
            ('Forward Return', f'% change after {hz} trading days. {bench_note}.'),
            ('Win / Beat rate', 'Win = positive absolute return. Beat = outperformed the benchmark (positive excess).'),
            ('Expectancy', 'Average return per trade = P(win)×avgWin + P(loss)×avgLoss. Positive = edge.'),
            ('Small samples', f'Rows with fewer than {self.SMALL_SAMPLE} triggers are flagged ⚠ — treat as anecdotal.'),
            ('Caveat', 'Ignores slippage, costs and survivorship (only current holdings are replayed); directional evidence, not a guarantee.'),
        ])

        has_data = results and any(results[s][h]["count"] > 0 for s in results for h in self.horizons)
        if not has_data:
            body = "<div class='section'><p style='color:#8b949e'>Not enough historical data to backtest setups.</p></div>"
            kpis = ''
        else:
            mid = self.horizons[len(self.horizons) // 2]
            total = sum(results[s][self.horizons[0]]["count"] for s in results)
            best = max(results, key=lambda s: results[s][mid]["expectancy"] if results[s][mid]["count"] else -1e9)
            bm = results[best][mid]
            kpis = render_kpis([
                ('Stocks replayed', len(self.history), f'horizons {hz} days', '#58a6ff'),
                ('Triggers', total, f'cooldown {self.cooldown} bars', '#a371f7'),
                (f'Best setup @ {mid}d', best, f"expectancy {bm['expectancy']:+.2f}% · win {bm['win_rate']:.0f}%", '#3fb950'),
                (f'Excess vs {self.benchmark_name} @ {mid}d',
                 f"{bm['excess_avg']:+.2f}%" if bm.get('excess_avg') is not None else 'n/a',
                 f"beat rate {bm['beat_rate']:.0f}%" if bm.get('beat_rate') is not None else 'benchmark unavailable',
                 '#3fb950' if (bm.get('excess_avg') or 0) > 0 else '#f85149'),
            ])
            tabs = [('📊 Summary', self._summary_matrix(results), None)]
            for setup, by_h in results.items():
                n0 = by_h[self.horizons[0]]["count"]
                tabs.append((setup, self._setup_table(by_h), n0))
            tabs.append(('📖 Guide', how, None))
            body = render_tabs('bt', tabs)

        return f"""<!DOCTYPE html>
<html lang="en">
<head>
<meta charset="UTF-8"><meta name="viewport" content="width=device-width, initial-scale=1.0">
<title>Signal Backtest</title>
<style>{get_base_css()}</style>
<script>{get_sortable_table_js()}</script>
</head>
<body>
{nav}
<div class="container">
<h1>🧪 Signal Backtest &amp; Hit-Rate</h1>
<p class="subtitle">Generated {ts} | {len(self.history)} stocks | horizons {hz} days | benchmark {self.benchmark_name}</p>
{kpis}
{body if has_data else how + body}
<div class="footer">Signal Backtest &bull; Generated by Portfolio Analysis System</div>
</div>
</body></html>"""

    @staticmethod
    def _pct_cell(v, good: float = 0.0) -> Dict:
        if v is None:
            return {'text': '—'}
        return {'text': f'{v:+.2f}%', 'class': 'positive' if v > good else 'negative'}

    @staticmethod
    def _rate_cell(v) -> Dict:
        if v is None:
            return {'text': '—'}
        return {'text': f'{v:.1f}%', 'class': 'positive' if v >= 55 else 'negative' if v < 45 else 'neutral'}

    def _setup_table(self, by_h: Dict[int, Dict]) -> str:
        rows = []
        for h in self.horizons:
            m = by_h[h]
            if m["count"] == 0:
                continue
            flag = ' ⚠' if m.get("small_sample") else ''
            rows.append([
                f'{h} days',
                {'text': f'{m["count"]}{flag}', 'class': 'neutral' if flag else ''},
                self._rate_cell(m["win_rate"]),
                self._pct_cell(m["avg"]),
                self._pct_cell(m["median"]),
                self._pct_cell(m["expectancy"]),
                self._pct_cell(m.get("excess_avg")),
                self._pct_cell(m.get("excess_median")),
                self._rate_cell(m.get("beat_rate")),
            ])
        if not rows:
            return "<p style='color:#8b949e'>No completed triggers for this setup.</p>"
        return render_table(
            ['Horizon', 'Triggers', 'Win Rate', 'Avg Return', 'Median', 'Expectancy',
             f'Avg Excess vs {self.benchmark_name}', 'Median Excess', 'Beat Rate'],
            rows, sort_hint=False,
        )

    def _summary_matrix(self, results: Dict[str, Dict[int, Dict]]) -> str:
        """Setups × horizons: expectancy (excess) and win rate in one compact grid."""
        cols = ['Setup'] + [f'{h}d Exp. (Excess) · Win' for h in self.horizons]
        rows = []
        for setup, by_h in results.items():
            row = [setup]
            for h in self.horizons:
                m = by_h[h]
                if not m["count"]:
                    row.append('—')
                    continue
                ex = f" ({m['excess_avg']:+.2f})" if m.get('excess_avg') is not None else ''
                flag = ' ⚠' if m.get('small_sample') else ''
                row.append({'text': f"{m['expectancy']:+.2f}%{ex} · {m['win_rate']:.0f}% · n={m['count']}{flag}",
                            'class': 'positive' if m['expectancy'] > 0 else 'negative'})
            rows.append(row)
        return ("<p class='methodology'>Expectancy per trade, average excess vs "
                f"{self.benchmark_name} in brackets, win rate and sample size. ⚠ = fewer than "
                f"{self.SMALL_SAMPLE} triggers.</p>" + render_table(cols, rows, sort_hint=False))
