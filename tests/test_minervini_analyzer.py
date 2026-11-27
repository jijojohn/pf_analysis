"""Tests for Minervini Trend Template + stage classification and report layout."""

import pandas as pd
import pytest

from minervini_analyzer import MinerviniAnalyzer


def _row(**kw):
    base = {"Symbol": "XYZ.NS", "CMP": 100.0, "SMA50": 95.0, "SMA150": 90.0, "SMA200": 85.0,
            "SMA200_Slope": 2.0, "52wHCh%": -5.0, "52wLCh%": 60.0, "RS": 5.0}
    base.update(kw)
    return pd.Series(base)


@pytest.fixture
def mv():
    return MinerviniAnalyzer()


def test_perfect_trend_template_scores_8(mv):
    tt = mv.evaluate_trend_template(_row())
    assert tt["tt_score"] == 8 and tt["passed"]


def test_low_distance_threshold_is_30_pct(mv):
    crit = lambda r: mv.evaluate_trend_template(r)["criteria"][5]["passed"]
    assert crit(_row(**{"52wLCh%": 30.0}))
    assert not crit(_row(**{"52wLCh%": 29.9}))


def test_within_25_pct_of_high(mv):
    crit = lambda r: mv.evaluate_trend_template(r)["criteria"][6]["passed"]
    assert crit(_row(**{"52wHCh%": -25.0}))
    assert not crit(_row(**{"52wHCh%": -25.1}))


def test_missing_moving_averages_never_pass(mv):
    tt = mv.evaluate_trend_template(_row(SMA50=float("nan"), SMA150=None, SMA200=0))
    names = [c["passed"] for c in tt["criteria"][:5]]
    assert not any(names)
    assert mv.classify_stage(_row(SMA200=0))["stage"] == 1


def test_stage2_requires_non_falling_sma200(mv):
    assert mv.classify_stage(_row())["stage"] == 2
    # Bullish stack but SMA200 still clearly falling -> not Stage 2 (transition/basing)
    assert mv.classify_stage(_row(SMA200_Slope=-1.5))["stage"] == 1


def test_stage4_requires_price_below_falling_sma200(mv):
    bearish = dict(CMP=70.0, SMA50=80.0, SMA150=90.0, SMA200=100.0, RS=-10, **{"52wHCh%": -45, "52wLCh%": 3})
    assert mv.classify_stage(_row(SMA200_Slope=-2.0, **bearish))["stage"] == 4
    # Same picture but SMA200 flat -> basing, NOT a Stage 4 call
    assert mv.classify_stage(_row(SMA200_Slope=-0.2, **bearish))["stage"] == 1
    # Below falling SMA200 but reclaimed SMA50 -> early basing (Stage 1)
    assert mv.classify_stage(_row(SMA200_Slope=-2.0, **{**bearish, "CMP": 85.0}))["stage"] == 1


def test_stage3_topping_after_advance(mv):
    # Prior advance (SMA50 > SMA200), SMA200 still rising, price lost SMA50
    r = _row(CMP=92.0, SMA50=96.0, SMA150=94.0, SMA200=90.0, SMA200_Slope=0.8, RS=-2, **{"52wHCh%": -20})
    res = mv.classify_stage(r)
    assert res["stage"] == 3 and "SMA50" in res["reason"]
    # Breakdown below a still-rising SMA200 is Stage 3, not Stage 4
    assert mv.classify_stage(_row(CMP=85.0, SMA50=96.0, SMA150=94.0, SMA200=90.0, SMA200_Slope=0.8))["stage"] == 3
    # Price above SMA50 but SMA200 flat and TT weak -> chopping, Stage 3
    flat = _row(CMP=97.0, SMA50=96.0, SMA150=94.0, SMA200=95.0, SMA200_Slope=0.1, RS=-3, **{"52wLCh%": 10, "52wHCh%": -30})
    assert mv.classify_stage(flat)["stage"] == 3


def test_stage1_basing_without_prior_advance(mv):
    r = _row(CMP=99.0, SMA50=97.0, SMA150=98.0, SMA200=100.0, SMA200_Slope=0.1, RS=-1)
    assert mv.classify_stage(r)["stage"] == 1


def test_classify_stage_keeps_public_keys(mv):
    res = mv.classify_stage(_row())
    for k in ("stage", "stage_name", "description", "action", "tt_result"):
        assert k in res


def test_analyze_dataset_adds_columns(mv, comprehensive_dataset):
    df = comprehensive_dataset.drop(columns=["Stage", "TT_Score"]).assign(SMA200_Slope=[1.0, -2.0, 0.6])
    out = mv.analyze_dataset(df)
    assert {"Stage", "Stage_Name", "TT_Score", "Stage_Action"} <= set(out.columns)
    assert list(out["Stage"]) == [2, 4, 2]  # CCC: bullish stack, TT 7/8


def test_generate_report_has_tabs(mv, comprehensive_dataset, tmp_path, monkeypatch):
    monkeypatch.chdir(tmp_path)
    df = comprehensive_dataset.assign(SMA200_Slope=[1.0, -2.0, 0.6])
    path = mv.generate_report(df, "20990101")
    assert path.endswith("minervini_stage_analysis_20990101.html")
    html = (tmp_path / path).read_text(encoding="utf-8")
    assert "class='ui-tabs'" in html and "data-tab-panel='mv:" in html
    assert "kpi-row" in html and "mv-tt" in html
    assert "action_center_" in html  # symbol cross-links
