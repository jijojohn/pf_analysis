#!/usr/bin/env python3
"""
Master Report Generator
Creates a comprehensive master report page with links to all sub-reports
"""

import os
import re
import html
import pandas as pd
from datetime import datetime, date
from typing import List, Dict, Optional
import glob
from config_manager import get_config
from report_style import get_base_css, get_how_it_works

class MasterReportGenerator:
    """Generate master report page with all sub-reports"""
    
    def __init__(self):
        self.config = get_config()
        self.reports_dir = self.config.get_setting("system_settings.reports_directory", "reports")
        self.today = datetime.now().strftime("%Y%m%d")
        
    def get_report_files(self) -> Dict[str, List[str]]:
        """Get all report files organized by type"""
        report_files = {
            "comprehensive_datasets": [],
            "filtered_reports": [],
            "portfolio_reports": [],
            "analytics_reports": [],
            "other_reports": []
        }
        
        if not os.path.exists(self.reports_dir):
            return report_files
            
        # Get all HTML, CSV, and Excel files from reports directory (not just today's)
        html_files = glob.glob(f"{self.reports_dir}/*.html")
        csv_files = glob.glob(f"{self.reports_dir}/*.csv")
        xlsx_files = glob.glob(f"{self.reports_dir}/*.xlsx")
        
        for file_path in html_files:
            filename = os.path.basename(file_path)
            # Skip zero-size files
            if os.path.getsize(file_path) == 0:
                continue
            
            # New analytics reports
            if any(tag in filename for tag in ("portfolio_health", "alert_conditions", "performance_trend", "minervini_stage_analysis", "performance_bar_chart", "signal_backtest", "sector_rotation", "rebalance_suggestions", "rrg_analysis", "action_center")):
                report_files["analytics_reports"].append(filename)
            elif "filtered_report" in filename:
                report_files["filtered_reports"].append(filename)
            elif ("portfolio_report" in filename or "portfolio_drag_analysis" in filename or 
                  "portfolio_optimization" in filename or "reports_documentation" in filename):
                report_files["portfolio_reports"].append(filename)
            else:
                report_files["other_reports"].append(filename)
                
        for file_path in csv_files + xlsx_files:
            filename = os.path.basename(file_path)
            # Skip zero-size files
            if os.path.getsize(file_path) == 0:
                continue
                
            if "comprehensive_dataset" in filename:
                report_files["comprehensive_datasets"].append(filename)
            else:
                report_files["other_reports"].append(filename)
                
        # Sort all lists (most recent first)
        for key in report_files:
            report_files[key].sort(reverse=True)
            
        return report_files
    
    def get_portfolio_summary(self) -> Dict:
        """Get portfolio summary from comprehensive dataset"""
        try:
            # Look for the most recent comprehensive dataset CSV file
            csv_files = glob.glob(f"{self.reports_dir}/comprehensive_dataset_*.csv")
            if csv_files:
                # Sort by date (most recent first)
                csv_files.sort(reverse=True)
                csv_file = csv_files[0]  # Use the most recent file
                
                df = pd.read_csv(csv_file)
                
                total_stocks = len(df)
                strong_rs_count = len(df[df['RS'] > 0]) if 'RS' in df.columns else 0
                weak_rs_count = len(df[df['RS'] < 0]) if 'RS' in df.columns else 0
                
                # Check for RSI column - could be 'RSI' or 'RSI_14'
                rsi_col = 'RSI' if 'RSI' in df.columns else 'RSI_14' if 'RSI_14' in df.columns else None
                high_rsi_count = len(df[df[rsi_col] > 70]) if rsi_col else 0
                low_rsi_count = len(df[df[rsi_col] < 30]) if rsi_col else 0
                
                # Check for Profit/Loss column
                pl_col = 'Profit/Loss' if 'Profit/Loss' in df.columns else 'P&L' if 'P&L' in df.columns else None
                profitable_count = len(df[df[pl_col] > 0]) if pl_col else 0
                
                avg_rs = df['RS'].mean() if 'RS' in df.columns else 0
                avg_rsi = df[rsi_col].mean() if rsi_col else 0
                total_profit_loss = df[pl_col].sum() if pl_col else 0
                
                return {
                    "total_stocks": total_stocks,
                    "strong_rs_count": strong_rs_count,
                    "weak_rs_count": weak_rs_count,
                    "high_rsi_count": high_rsi_count,
                    "low_rsi_count": low_rsi_count,
                    "profitable_count": profitable_count,
                    "avg_rs": avg_rs,
                    "avg_rsi": avg_rsi,
                    "total_profit_loss": total_profit_loss
                }
        except Exception as e:
            print(f"Error getting portfolio summary: {e}")
            import traceback
            traceback.print_exc()
            
        return {}
    
    def _read_report_head(self, filename: str) -> str:
        """Read first 20KB of a report HTML file (cached)."""
        if not hasattr(self, '_head_cache'):
            self._head_cache = {}
        if filename not in self._head_cache:
            try:
                filepath = os.path.join(self.reports_dir, filename)
                with open(filepath, 'r', encoding='utf-8', errors='ignore') as f:
                    self._head_cache[filename] = f.read(20480)
            except Exception:
                self._head_cache[filename] = ""
        return self._head_cache[filename]

    def _get_filtered_count(self, filename: str) -> Optional[int]:
        """Extract stock count from a filtered report HTML file."""
        head = self._read_report_head(filename)
        m = re.search(r'Showing (\d+) stocks?\b', head)
        if m:
            return int(m.group(1))
        return None

    def format_filter_name(self, filename: str) -> str:
        """Extract readable filter name from HTML <title> tag, with filename fallback."""
        head = self._read_report_head(filename)
        m = re.search(r'<title>Filtered Portfolio Report - (.+?)</title>', head)
        if m:
            return m.group(1)
        # Fallback: reverse the _safe_filename() transformation
        name = filename.replace("filtered_report_", "").replace(f"_{self.today}.html", "")
        name = (name
                .replace("__greater_than__", " > ")
                .replace("__less_than__", " < ")
                .replace("__equals__", " = ")
                .replace("__and__", " & ")
                .replace("__or__", "/")
                .replace("pct", "%")
                .replace("_", " "))
        # Restore decimals: "3 0" → "3.0"
        name = re.sub(r'(\d+) (\d+)', r'\1.\2', name)
        return name.strip()
    
    # Catalog of analytics reports: prefix -> (perspective tab, icon, name, purpose)
    REPORT_CATALOG = [
        ("action_center", "act", "🎯", "Action Center", "One prioritized row per holding: act now, exit backlog, protect, opportunities"),
        ("alert_conditions", "act", "🚨", "Alerts", "De-noised, consolidated per stock — fresh breakdowns vs chronic states vs setups"),
        ("rebalance_suggestions", "act", "⚖️", "Rebalance", "EXIT / TRIM / ADD with P1–P3 priority, relative to equal weight"),
        ("rrg_analysis", "trend", "🔄", "Relative Rotation Graph", "Weekly RS-Ratio / RS-Momentum vs NIFTY 500, 3/6-week tails"),
        ("minervini_stage_analysis", "trend", "📐", "Minervini Stages", "Stage 1–4 classification and 8-point Trend Template"),
        ("sector_rotation", "trend", "🏭", "Sector Rotation", "Industry RRG, Stage-4 capital per sector, leaderboard"),
        ("performance_bar_chart", "trend", "📊", "Period Returns", "1W / 1M / 3M / 6M / 1Y returns, absolute and vs benchmark"),
        ("portfolio_health", "risk", "🏥", "Portfolio Health", "Capital by stage / RRG / traffic light, below-stop capital, concentration"),
        ("portfolio_drag_analysis", "risk", "🧲", "Drag & Risk Contribution", "Leave-one-out drag, drawdowns, marginal risk contribution"),
        ("portfolio_optimization_report", "risk", "🧮", "Optimization & Stress", "Correlation, beta, stress tests, optimal weights"),
        ("portfolio_report", "perf", "📋", "Portfolio Report", "Full holdings table with charts, signals and stages"),
        ("performance_trend", "perf", "📈", "Performance Trend", "Run-to-run evolution of P&L, score, Stage-4 capital"),
        ("signal_backtest", "perf", "🧪", "Signal Backtest", "Forward-return hit rate / expectancy of entry setups"),
        ("reports_documentation", "docs", "📚", "Documentation", "Every report, indicator and calculation explained"),
    ]
    POLARITY_COLOR = {"bullish": "#3fb950", "bearish": "#f85149", "neutral": "#58a6ff"}

    def _latest(self, prefix: str) -> Optional[str]:
        files = sorted(glob.glob(f"{self.reports_dir}/{prefix}_*.html"), reverse=True)
        files = [f for f in files if os.path.getsize(f) > 0 and re.search(rf"{prefix}_\d{{8}}\.html$", f)]
        return os.path.basename(files[0]) if files else None

    def _json(self, prefix: str) -> Dict:
        import json
        files = sorted(glob.glob(f"{self.reports_dir}/{prefix}_*.json"), reverse=True)
        if not files:
            return {}
        try:
            with open(files[0], encoding='utf-8') as f:
                return json.load(f)
        except Exception:
            return {}

    def _pulse(self) -> Dict:
        csv_files = sorted(glob.glob(f"{self.reports_dir}/comprehensive_dataset_*.csv"), reverse=True)
        if not csv_files:
            return {}
        try:
            df = pd.read_csv(csv_files[0])
        except Exception:
            return {}
        w = pd.to_numeric(df.get('Weight_%', df.get('Percentage_Allocation', pd.Series(dtype=float))), errors='coerce').fillna(0)
        tw = w.sum() or 1
        out = {'n': len(df), 'csv': os.path.basename(csv_files[0])}
        if 'Composite_Score' in df.columns:
            out['score'] = float((pd.to_numeric(df['Composite_Score'], errors='coerce').fillna(50) * w).sum() / tw)
        if 'Profit/Loss' in df.columns:
            pl = pd.to_numeric(df['Profit/Loss'], errors='coerce')
            out['pl'] = float(pl.sum(skipna=True))
            out['pl_missing'] = int(pl.isna().sum())
        if 'Market_Value' in df.columns:
            out['mv'] = float(pd.to_numeric(df['Market_Value'], errors='coerce').sum())
        if 'Signal' in df.columns:
            out['signals'] = df['Signal'].value_counts().to_dict()
        if 'Stage' in df.columns:
            st = pd.to_numeric(df['Stage'], errors='coerce')
            out['stage_w'] = {k: float(w[st == k].sum() / tw * 100) for k in (1, 2, 3, 4)}
        return out

    def generate_master_report(self) -> str:
        from report_style import render_tabs, render_kpis, html_escape, get_sortable_table_js
        ts = datetime.now().strftime('%B %d, %Y %H:%M')
        cur = self.config.get_setting("report_settings.currency_symbol", "₹")
        bench_cfg = self.config.get_benchmark_config()
        acs = self._json("action_summary")
        manifest = self._json("filter_manifest")
        pulse = self._pulse()
        ac_file = self._latest("action_center")

        def ac_link(tab):
            return f"{ac_file}?tab=ac:{tab}" if ac_file else None

        # ---- Today's focus (Action Center summary) ----
        focus_html = ""
        if acs:
            reg = acs.get('regime') or {}
            rc = {'Bullish': '#3fb950', 'Bearish': '#f85149'}.get(reg.get('regime'), '#d29922')
            focus_html = render_kpis([
                ('🔥 Act now', acs['act_now']['count'], f"{acs['act_now']['weight']:.1f}% of capital", '#f85149', ac_link('act-now')),
                ('🛑 Exit backlog', acs['exit']['count'], f"{acs['exit']['weight']:.1f}% of capital", '#f0883e', ac_link('exit')),
                ('🛡 Protect', acs['protect']['count'], f"{acs['protect']['weight']:.1f}% of capital", '#d29922', ac_link('protect')),
                ('🎯 Opportunities', acs['opportunity']['count'], f"{acs['opportunity']['weight']:.1f}% of capital", '#3fb950', ac_link('opportunity')),
                (f"{bench_cfg.rs_benchmark_name} regime", reg.get('regime', '—'),
                 (f"{'above' if reg.get('above30') else 'below'} 30W SMA • 13W {reg.get('r13', 0):+.1f}%") if reg else '', rc),
            ])
            top = acs['act_now'].get('top', [])
            if top and ac_file:
                chips = ' '.join(f"<a class='ui-chip' style='--c:#f85149;text-decoration:none' href='{ac_file}?s={html_escape(t)}'>{html_escape(t)}</a>" for t in top)
                focus_html += f"<div class='topnames'><span class='lbl'>Act-now names</span> {chips}</div>"

        pulse_html = ""
        if pulse:
            sw = pulse.get('stage_w', {})
            sig = pulse.get('signals', {})
            pl = pulse.get('pl')
            pulse_html = render_kpis([
                ('Holdings', pulse['n'], f"{cur}{pulse['mv']/1e5:,.1f} L market value" if pulse.get('mv') else '', '#58a6ff'),
                ('Unrealized P&L', f"{cur}{pl/1e5:,.1f} L" if pl is not None else '—',
                 f"known holdings only • {pulse.get('pl_missing', 0)} N/A cost basis",
                 '#3fb950' if (pl or 0) >= 0 else '#f85149'),
                ('Health score', f"{pulse.get('score', 0):.0f}", 'capital-weighted composite', '#a371f7'),
                ('Capital Stage 2 / 4', f"{sw.get(2, 0):.0f}% / {sw.get(4, 0):.0f}%", 'uptrend vs downtrend', '#d29922'),
                ('Signals', f"{sig.get('Strong Buy', 0) + sig.get('Buy', 0)} / {sig.get('Sell', 0) + sig.get('Strong Sell', 0)}", 'buy / sell', '#8b949e'),
            ])

        # ---- Perspective tabs ----
        def cards(tab):
            items = []
            for prefix, t, icon, name, desc in self.REPORT_CATALOG:
                if t != tab:
                    continue
                f = self._latest(prefix)
                if not f:
                    continue
                items.append(f"<a class='rcard' href='{f}'><div class='rt'>{icon} {html_escape(name)}</div>"
                             f"<div class='rd'>{html_escape(desc)}</div></a>")
            return f"<div class='rgrid'>{''.join(items)}</div>" if items else "<p style='color:#8b949e'>No reports.</p>"

        # Screens grouped by category from the filter manifest (fallback: file listing)
        screens = ""
        filters = [f for f in manifest.get('filters', []) if f.get('file') and os.path.exists(os.path.join(self.reports_dir, f['file']))]
        if filters:
            cats = manifest.get('categories') or sorted({f['category'] for f in filters})
            blocks = []
            for cat in cats:
                fs = sorted([f for f in filters if f['category'] == cat], key=lambda f: (f['polarity'] != 'bearish', -f['count']))
                if not fs:
                    continue
                links = ''.join(
                    f"<a class='ui-chip' style='--c:{self.POLARITY_COLOR.get(f['polarity'], '#58a6ff')};text-decoration:none' "
                    f"href='{f['file']}' title='{html_escape(f.get('description', ''))}'>{html_escape(f['name'])}"
                    f"<span class='cnt'>{f['count']}</span></a>" for f in fs)
                blocks.append(f"<div class='scat'><div class='sh'>{html_escape(cat)}</div><div class='sl'>{links}</div></div>")
            screens = ("<p class='legend'><span style='color:#f85149'>●</span> bearish / risk &nbsp; "
                       "<span style='color:#3fb950'>●</span> bullish / opportunity &nbsp; <span style='color:#58a6ff'>●</span> neutral "
                       "&nbsp;— count = holdings matching</p>" + ''.join(blocks))
        else:
            files = self.get_report_files().get('filtered_reports', [])
            screens = ''.join(f"<a class='ui-chip' style='text-decoration:none' href='{f}'>{html_escape(self.format_filter_name(f))}</a> " for f in files)

        data_items = []
        for f in self.get_report_files().get('comprehensive_datasets', [])[:2]:
            data_items.append(f"<a class='rcard' href='{f}'><div class='rt'>{'📈' if f.endswith('xlsx') else '📄'} {html_escape(f)}</div>"
                              f"<div class='rd'>Full comprehensive dataset (all metrics per holding)</div></a>")
        docs = cards('docs') + (f"<div class='rgrid' style='margin-top:10px'>{''.join(data_items)}</div>" if data_items else "")
        cfg_html = (f"<div class='cfg'>Benchmark <b>{html_escape(bench_cfg.rs_benchmark_name)}</b> ({html_escape(bench_cfg.rs_benchmark_index)}) &bull; "
                    f"RS period {bench_cfg.rs_calculation_period}d &bull; RRG window "
                    f"{self.config.get_setting('rrg_settings.window_weeks', 14)}W &bull; config.json</div>")

        tabs = render_tabs('home', [
            ('🎯 Act', cards('act'), None, '#f85149'),
            ('🧭 Trend & Rotation', cards('trend'), None, '#58a6ff'),
            ('🛡 Risk', cards('risk'), None, '#d29922'),
            ('📈 Performance', cards('perf'), None, '#3fb950'),
            ('🔍 Screens', screens, len(filters) if filters else None, '#a371f7'),
            ('📚 Data & Docs', docs + cfg_html, None, '#8b949e'),
        ])

        return f"""<!DOCTYPE html>
<html lang="en">
<head>
<meta charset="UTF-8"><meta name="viewport" content="width=device-width, initial-scale=1.0">
<title>Portfolio Dashboard - {ts}</title>
<style>{get_base_css()}
  h1 {{ margin-top:10px; }}
  .rgrid {{ display:grid; grid-template-columns:repeat(auto-fill,minmax(260px,1fr)); gap:10px; }}
  .rcard {{ display:block; background:#161b22; border:1px solid #30363d; border-radius:10px; padding:12px 14px; text-decoration:none; transition:all .15s; }}
  .rcard:hover {{ border-color:#58a6ff; transform:translateY(-1px); }}
  .rcard .rt {{ color:#e6edf3; font-weight:700; }}
  .rcard .rd {{ color:#8b949e; font-size:0.85em; margin-top:2px; }}
  .scat {{ display:flex; gap:12px; padding:8px 0; border-bottom:1px solid #21262d; align-items:flex-start; }}
  .scat .sh {{ color:#8b949e; font-size:0.78em; text-transform:uppercase; letter-spacing:.05em; min-width:150px; padding-top:5px; }}
  .scat .sl {{ display:flex; flex-wrap:wrap; gap:6px; }}
  .legend {{ color:#8b949e; font-size:0.85em; }}
  .topnames {{ margin:-4px 0 12px; display:flex; flex-wrap:wrap; gap:6px; align-items:center; }}
  .topnames .lbl {{ color:#8b949e; font-size:0.75em; text-transform:uppercase; letter-spacing:.05em; margin-right:4px; }}
  .cfg {{ color:#8b949e; font-size:0.85em; margin-top:12px; }}
  .sec-title {{ color:#8b949e; font-size:0.8em; text-transform:uppercase; letter-spacing:.06em; margin:14px 0 0; }}
</style>
<script>{get_sortable_table_js()}</script>
</head>
<body>
<div class="container">
<h1>📊 Portfolio Dashboard</h1>
<p class="subtitle">{ts} &bull; benchmark {html_escape(bench_cfg.rs_benchmark_name)}</p>
<div class="sec-title">Today's focus</div>
{focus_html or "<p style='color:#8b949e'>Action Center not generated yet.</p>"}
<div class="sec-title">Portfolio pulse</div>
{pulse_html}
{tabs}
<div class="footer">Generated {ts} &bull; click any symbol anywhere to open it in the Action Center</div>
</div>
</body>
</html>"""

    def save_master_report(self) -> str:
        """Save master report to file"""
        html_content = self.generate_master_report()
        master_report_path = f"{self.reports_dir}/index.html"
        
        with open(master_report_path, 'w', encoding='utf-8') as f:
            f.write(html_content)
            
        return master_report_path

if __name__ == "__main__":
    generator = MasterReportGenerator()
    report_path = generator.save_master_report()
    print(f"✅ Master report generated: {report_path}")
