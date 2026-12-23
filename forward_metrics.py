#!/usr/bin/env python3
"""
Forward-Looking Metrics
=======================
Enriches the comprehensive dataset with *forward-looking*, actionable columns
that the scorer, signal engine, alert engine, rebalance advisor and Action
Center consume. Everything is computed from cached daily OHLCV (no network).

Columns added (per holding):
    Industry              sector/industry from the portfolio file (if present)
    Market_Value, Weight_%   current exposure (DP_Bal × CMP) and market-value weight
    Equal_Weight_%, Weight_vs_EW   100/N and Weight_% / Equal_Weight_%
    ATR_%                 ATR(14, Wilder) / close × 100
    Stop_Level            Chandelier Exit long = HighestHigh(22) − 3 × ATR(22)
    Risk_To_Stop_%        (close − stop) / close × 100  (≤ 0 ⇒ stop breached)
    Stop_Breached_Days    consecutive closes below the chandelier stop (0 = not breached)
    Pivot_High            highest high of the prior 30 sessions (base / breakout level)
    Dist_To_Pivot_%       (pivot / close − 1) × 100  (small positive ⇒ near breakout)
    Vol_Contraction       stdev(10d returns) / stdev(50d returns)  (<0.7 ⇒ tightening, VCP-like)
    Mom_12_1_%            12-month return excluding the most recent month (classic momentum factor)
    Days_Below_SMA50 / Days_Below_SMA200   consecutive closes below the MA (0 = above)
    Stage_5D, Stage_21D   Minervini stage 5 / 21 sessions ago (same classifier)
    Stage_Change          e.g. "2→3" when the stage changed within the last 21 sessions, else ""
    Stage_Change_Age      "5D" (fresh: differs from 5 sessions ago) or "21D" (recent), "" if unchanged
    RS_Ratio, RS_Momentum, RRG_Quadrant, RRG_Heading, RRG_Heading_Label, RRG_Quadrant_3W
                          weekly JdK RRG vs the configured benchmark (NIFTY 500)
"""

from typing import Optional

import numpy as np
import pandas as pd

from config_manager import get_config
from rrg_analyzer import compute_rrg, heading_deg, heading_label, quadrant_of, weekly_close


def _base(sym) -> str:
    s = str(sym).upper()
    for suf in ('.NS', '.BO'):
        if s.endswith(suf):
            return s[:-len(suf)]
    return s


def _wilder_atr(h: pd.Series, l: pd.Series, c: pd.Series, n: int) -> pd.Series:
    prev = c.shift(1)
    tr = pd.concat([h - l, (h - prev).abs(), (l - prev).abs()], axis=1).max(axis=1)
    return tr.ewm(alpha=1.0 / n, adjust=False).mean()


def _consecutive_true(mask: pd.Series) -> int:
    n = 0
    for v in reversed(mask.values):
        if not v:
            break
        n += 1
    return n


def _prep(df: pd.DataFrame) -> pd.DataFrame:
    d = df.set_index('date') if 'date' in df.columns else df
    d = d[['open', 'high', 'low', 'close']].apply(pd.to_numeric, errors='coerce')
    d.index = pd.to_datetime(d.index)
    d = d[~d.index.duplicated(keep='last')].sort_index()
    return d.dropna(subset=['close'])


def _stage_row_at(d: pd.DataFrame, bench: Optional[pd.Series], k: int) -> Optional[dict]:
    """Synthetic comprehensive-dataset row as of k sessions ago (k=0 → today)."""
    sub = d.iloc[: len(d) - k] if k > 0 else d
    if len(sub) < 222:
        return None
    c = sub['close']
    sma200 = c.rolling(200).mean()
    cmp_ = float(c.iloc[-1])
    h52, l52 = float(sub['high'].tail(252).max()), float(sub['low'].tail(252).min())
    rs = 0.0
    if bench is not None and len(c) > 90:
        b = bench.reindex(c.index).ffill()
        if not pd.isna(b.iloc[-1]) and not pd.isna(b.iloc[-91]):
            rs = ((cmp_ / c.iloc[-91] - 1) - (b.iloc[-1] / b.iloc[-91] - 1)) * 100
    return {
        'CMP': cmp_, 'SMA50': float(c.tail(50).mean()), 'SMA150': float(c.tail(150).mean()),
        'SMA200': float(sma200.iloc[-1]),
        'SMA200_Slope': float((sma200.iloc[-1] / sma200.iloc[-22] - 1) * 100) if sma200.iloc[-22] > 0 else 0.0,
        '52wH': h52, '52wL': l52,
        '52wHCh%': (cmp_ / h52 - 1) * 100 if h52 else 0.0,
        '52wLCh%': (cmp_ / l52 - 1) * 100 if l52 else 0.0,
        'RS': rs,
    }


def compute_symbol_metrics(df: pd.DataFrame, bench_df: Optional[pd.DataFrame] = None,
                           stage_fn=None, rrg_window: int = 14) -> dict:
    """All forward metrics for one symbol's daily OHLCV frame."""
    d = _prep(df)
    out: dict = {}
    if len(d) < 30:
        return out
    c, h, l = d['close'], d['high'], d['low']
    last = float(c.iloc[-1])

    atr14 = _wilder_atr(h, l, c, 14)
    out['ATR_%'] = round(float(atr14.iloc[-1] / last * 100), 2)

    atr22 = _wilder_atr(h, l, c, 22)
    chand = h.rolling(22).max() - 3.0 * atr22
    stop = float(chand.iloc[-1])
    out['Stop_Level'] = round(stop, 2)
    out['Risk_To_Stop_%'] = round((last - stop) / last * 100, 2)
    out['Stop_Breached_Days'] = _consecutive_true((c < chand).dropna())

    if len(d) > 31:
        pivot = float(h.iloc[-31:-1].max())
        out['Pivot_High'] = round(pivot, 2)
        out['Dist_To_Pivot_%'] = round((pivot / last - 1) * 100, 2)

    r = c.pct_change()
    if len(r.dropna()) >= 50:
        s10, s50 = r.tail(10).std(), r.tail(50).std()
        out['Vol_Contraction'] = round(float(s10 / s50), 2) if s50 and s50 > 0 else np.nan
    if len(c) > 252:
        out['Mom_12_1_%'] = round(float((c.iloc[-22] / c.iloc[-253] - 1) * 100), 2)

    for n in (50, 200):
        if len(c) >= n:
            sma = c.rolling(n).mean()
            out[f'Days_Below_SMA{n}'] = _consecutive_true((c < sma).dropna())

    bench_close = None
    if bench_df is not None and not bench_df.empty:
        bench_close = _prep(bench_df)['close']

    if stage_fn is not None:
        stages = {}
        for k in (5, 21):
            row = _stage_row_at(d, bench_close, k)
            if row is not None:
                try:
                    stages[k] = int(stage_fn(pd.Series(row))['stage'])
                except Exception:
                    pass
        out['Stage_5D'] = stages.get(5, np.nan)
        out['Stage_21D'] = stages.get(21, np.nan)

    if bench_close is not None:
        rrg = compute_rrg(weekly_close(d), weekly_close(bench_df), rrg_window)
        if len(rrg) >= 4:
            ratio, mom = rrg['rs_ratio'].values, rrg['rs_momentum'].values
            hd = heading_deg(ratio[-1] - ratio[-2], mom[-1] - mom[-2])
            out.update({
                'RS_Ratio': round(float(ratio[-1]), 2), 'RS_Momentum': round(float(mom[-1]), 2),
                'RRG_Quadrant': quadrant_of(ratio[-1], mom[-1]),
                'RRG_Heading': round(hd, 0), 'RRG_Heading_Label': heading_label(hd),
                'RRG_Quadrant_3W': quadrant_of(ratio[-4], mom[-4]),
            })
    return out


def enrich_dataset(dataset: pd.DataFrame, historical_data: pd.DataFrame,
                   benchmark_df: Optional[pd.DataFrame] = None,
                   portfolio_data: Optional[pd.DataFrame] = None) -> pd.DataFrame:
    """Return a copy of ``dataset`` with forward-looking columns appended."""
    if dataset is None or dataset.empty:
        return dataset
    from minervini_analyzer import MinerviniAnalyzer
    stage_fn = MinerviniAnalyzer().classify_stage
    window = int(get_config().get_setting("rrg_settings.window_weeks", 14))

    hist_by_sym = {}
    if historical_data is not None and not historical_data.empty and 'Symbol' in historical_data.columns:
        for sym, grp in historical_data.groupby('Symbol', sort=False):
            hist_by_sym[_base(sym)] = grp

    rows = []
    for sym in dataset['Symbol']:
        g = hist_by_sym.get(_base(sym))
        m = compute_symbol_metrics(g, benchmark_df, stage_fn, window) if g is not None else {}
        rows.append(m)
    extra = pd.DataFrame(rows, index=dataset.index)
    out = dataset.drop(columns=[c for c in extra.columns if c in dataset.columns]).join(extra)

    if 'Stage' in out.columns and 'Stage_21D' in out.columns:
        def _chg(r):
            now, s5, s21 = r.get('Stage'), r.get('Stage_5D'), r.get('Stage_21D')
            prev = s5 if not pd.isna(s5) and s5 != now else s21
            if pd.isna(now) or pd.isna(prev) or int(prev) == int(now):
                return ''
            return f"{int(prev)}→{int(now)}"
        out['Stage_Change'] = out.apply(_chg, axis=1)
        s5 = pd.to_numeric(out['Stage_5D'], errors='coerce')
        out['Stage_Change_Age'] = [
            ('' if not c else '5D' if (not pd.isna(p5) and int(p5) != int(now)) else '21D')
            for c, p5, now in zip(out['Stage_Change'], s5, pd.to_numeric(out['Stage'], errors='coerce').fillna(0))]

    # Current exposure (market value) — forward-looking risk uses what is at stake now, not cost.
    if 'DP_Bal' in out.columns and 'CMP' in out.columns:
        mv = pd.to_numeric(out['DP_Bal'], errors='coerce').fillna(0) * pd.to_numeric(out['CMP'], errors='coerce').fillna(0)
        out['Market_Value'] = mv.round(0)
        tot = mv.sum()
        out['Weight_%'] = (mv / tot * 100).round(3) if tot > 0 else out.get('Percentage_Allocation', 0)
    else:
        out['Weight_%'] = out.get('Percentage_Allocation', 0)
    n = max(len(out), 1)
    out['Equal_Weight_%'] = round(100.0 / n, 3)
    out['Weight_vs_EW'] = (pd.to_numeric(out['Weight_%'], errors='coerce') / (100.0 / n)).round(2)

    if portfolio_data is not None and not portfolio_data.empty and 'Industry' in portfolio_data.columns:
        imap = {_base(s): str(i).strip() for s, i in zip(portfolio_data['Symbol'], portfolio_data['Industry'])
                if not pd.isna(i) and str(i).strip()}
        out['Industry'] = [imap.get(_base(s), 'Unclassified') for s in out['Symbol']]
    elif 'Industry' not in out.columns:
        out['Industry'] = 'Unclassified'
    if portfolio_data is not None and not portfolio_data.empty and 'Cost_Basis_Available' in portfolio_data.columns:
        cmap = {
            _base(s): bool(v)
            for s, v in zip(portfolio_data['Symbol'], portfolio_data['Cost_Basis_Available'])
        }
        def _has_cost(i):
            v = out.loc[i, 'Buy_Price'] if 'Buy_Price' in out.columns else np.nan
            return bool(pd.notna(v) and v > 0)
        out['Cost_Basis_Available'] = [cmap.get(_base(s), _has_cost(i))
                                       for i, s in zip(out.index, out['Symbol'])]
    return out
