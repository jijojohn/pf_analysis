# Handoff — System Review & Report Modernization (in progress)

Date: 2026-10-30. Read `.github/copilot-instructions.md` first. Run everything via `./run.sh` and the venv (`venv/bin/python -m pytest -q`).
Delete this file once all items below are DONE and the docs are updated.

## Goal (user request)
Modernize every report (less scrolling, tabs/chip filters), review and fix the calculation logic so it's forward-looking, add missing metrics, cross-link reports, remove false-positive alarms, reorganize the index for drill-down, and update the docs.

## DONE (uncommitted, in working tree)
| Area | Files | Summary |
|---|---|---|
| Shared UI kit | `report_style.py` | `render_tabs`, `render_filter_bar` (chips: OR within a group, AND across groups; search; `?s=SYM`, `?tab=group:tab` URL params), `render_table(table_id=, row_attrs=)`, `tag_pill`, `render_kpis`, `symbol_link` (→ Action Center), `base_symbol`, `_slug`. CSS/JS are added automatically through `get_base_css()` and `get_sortable_table_js()`. |
| Forward metrics (NEW) | `forward_metrics.py` + wired in `main_pf_app.py` STEP 4b (after Minervini, before the scorer) | Adds: Industry, Market_Value, Weight_% (market value), Equal_Weight_%, Weight_vs_EW, ATR_%, Stop_Level (Chandelier 22, 3×ATR), Risk_To_Stop_%, Stop_Breached_Days, Pivot_High, Dist_To_Pivot_%, Vol_Contraction, Mom_12_1_%, Days_Below_SMA50/200, Stage_5D/21D, Stage_Change, Stage_Change_Age (5D/21D), RS_Ratio, RS_Momentum, RRG_Quadrant, RRG_Heading(+Label), RRG_Quadrant_3W. |
| Scorer | `stock_scorer.py` | Momentum: removed the noisy 1-day `Daily_Change_%`; added weekly RRG quadrant/heading and VCP bonus. |
| Signals | `signal_engine.py` | Config keys `*_threshold` now honoured (they were silently ignored). Strong Buy requires Stage 2 and stop intact; Buy requires stop intact; RRG and stop factors added. |
| Alerts | `alert_engine.py` | De-noised: Critical only for fresh/material events. Chronic Stage 4 → Warning. Removed Sharpe "risk deterioration", MA-proximity and 52w-drawdown alarms. Stage-4 RS-recovery override. Profit-at-risk = stop breached. Relative underperformance only in Stage 2. New `consolidate()` (one row per stock); `get_summary()['stocks']`. Tabbed UI. Real data: 77 critical → 19 critical stocks. |
| Rebalance | `rebalance_advisor.py` | Thresholds relative to equal weight; P1/P2/P3 priority; Sell with intact stop → TRIM; Stage 4 + RS recovering → TRIM; tabs/chips. |
| Health | `portfolio_health.py` (rewritten) + `tests/test_portfolio_health.py` | Capital-weighted stage/RRG/traffic-light bars, below-stop capital, effective N, concentration relative to EW, issues list, tabs. |
| Sector | `sector_analyzer.py` | Uses the portfolio `Industry` column (the config `sector_map` was empty → everything was "Unclassified"); weight-weighted sector RRG chart; Stage-4 weight; tabs. |
| Action Center (NEW) | `action_center.py`, wired in `main_pf_app.py` (replaces Momentum Rotation) | One table, view tabs (Act now / Exit / Protect / Opportunities / All), chips, drill links. Writes `action_summary_YYYYMMDD.json` for the index. |
| Removed | `momentum_rotation.py`, `tests/test_momentum_rotation.py` | Redundant with the RRG (daily RS sign vs weekly JdK). |
| RRG | `rrg_analyzer.py` | `?s=` prefill and `symbol_link` in the table. |
| Filters (agent) | `interactive_filter.py`, `tests/test_interactive_filter.py` | 56→40 filters, unit bugs fixed (volatility annualized, allocation vs EW), largest report 2.17 MB→351 KB, tabs, `filter_manifest_YYYYMMDD.json`. |
| Drag/Optimizer (agent) | `pf_drag_analyzer.py`, `pf_optimizer.py` + tests | Market-value weights, weekly beta vs NIFTY 500, shrunk covariance, MCTR/risk contribution, historical stress replays, tabs. Exposes `get_risk_metrics(...)`. |
| Misc reports (agent) | `html_report_generator.py`, `performance_bar_report.py`, `minervini_analyzer.py`, `backtest_engine.py`, `performance_tracker.py` + tests | Trend Template fixed (≥30% above 52wL; missing MAs fail). New stage rules: S2 needs price > SMA200 and SMA200 not falling; S4 = price < *falling* SMA200 and < SMA50; S3 = break below a still-rising/flat SMA200; flat band ±0.5%/month. Distribution S1/S2/S3/S4 25/36/29/77 → 19/34/46/68. Backtest: confirmed no look-ahead, 10-day event cooldown, excess return vs NIFTY 500, n<20 flag. Tracker: stage counts, Stage-4 %, deltas. Period-return chart with buttons and a relative-to-NIFTY 500 toggle. Main report: volatility ×100 display bug fixed, tabs. |
| main_pf_app | `main_pf_app.py` | Forward metrics + Action Center wired; default filter list cleaned (removed Weekly EMA names). |
| Config | `config.json` | `filter_thresholds.risk`, `alert_settings.{fresh_event_days, material_weight_ew_multiple, material_weight_pct}`, `rebalance_settings.{overweight_ew_multiple, underweight_ew_multiple, max_position_ew_multiple}`, `rrg_settings`. |

## IN PROGRESS / TODO (in order)
1. **Index rewrite** — `master_report_generator.py`: the new `generate_master_report()` imports OK; it has NOT been rendered yet. Run the pipeline and check it in a browser (Today's focus from `action_summary_*.json`, screens from `filter_manifest_*.json`).
2. All three agents finished. Re-run `venv/bin/python -m pytest -q`: the misc agent's last rerun (after rewriting a backtest test) was not confirmed. Re-check the 1↔4 stage whipsaw count after the new stage rules (it was ~10 each way before).
3. **Optional wiring** in `main_pf_app.py`: pass `benchmark_data=benchmark_series` to the drag/optimizer constructors, `SignalBacktester(...)` and `PerformanceBarReport(...)` (avoids network fetches); tag "top risk contributor" in the Action Center via `pf_drag_analyzer.get_risk_metrics(comprehensive_dataset, historical_data, benchmark_data)`. Optionally add `backtest_settings.event_cooldown` and `sma200_flat_band` to config. Some reports still load the old `plotly-latest` (v1) from the CDN, while the main report uses 3.1.0 — unify.
4. `config.json`: add a risk-free rate setting (`pf_optimizer.RISK_FREE_RATE` hard-codes 6.5%; config says 0.06). Note: during its preview the drag agent fetched EMBASSY/PGINVIT from the network into `price_cache` (harmless).
5. **Full run**: `./run.sh --reports-only`, then `venv/bin/python -m pytest -q`. Browser-check the index, Action Center, Alerts, Rebalance, Health, Sector, a filtered report, Drag, and Optimizer (serve with `./run.sh --serve`).
6. **Docs**: update `README.md`, `.github/copilot-instructions.md` (pipeline STEP 8 list: remove momentum_rotation, add action_center + forward_metrics; module table; new columns; alert severity policy; UI kit; filter catalog) and `report_documentation.py` (new reports/metrics/policies; remove Momentum Rotation card).
7. Delete this handoff file, then commit.

## Preview harness (not committed)
`/tmp/acprev/run.py` rebuilds the dataset from the CSV, runs forward metrics, scorer and signals, then writes my reports into `/tmp/acprev/out` (served on port 8767).
