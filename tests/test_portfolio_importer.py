"""Workbook schema and sector-resolution tests."""

from pathlib import Path

import pandas as pd
from config_manager import get_portfolio_file

from portfolio_importer import PortfolioFormatError, read_portfolio_excel
from sector_resolver import SectorResolver


def _write_book(path, rows, header_row=0, columns=None):
    columns = columns or ["Symbol", "Qty", "Avg Cost", "Current Price", "Sector"]
    with pd.ExcelWriter(path, engine="openpyxl") as writer:
        pd.DataFrame(rows, columns=columns).to_excel(
            writer, index=False, header=True, startrow=header_row, sheet_name="Holdings"
        )


def test_detects_header_after_blank_title_row(tmp_path):
    path = tmp_path / "holding.xlsx"
    _write_book(path, [["RELIANCE", 12, 2400, 3000, "Energy"],
                       ["TCS.NS", 5, 3000, 4000, "IT"]], header_row=2)
    df, meta = read_portfolio_excel(str(path))
    assert meta["header_row_excel"] == 3
    assert list(df["Symbol"]) == ["RELIANCE.NS", "TCS.NS"]
    assert list(df["DP_Bal"]) == [12, 5]
    assert list(df["Industry"]) == ["Energy", "IT"]
    assert abs(df["Percentage_Allocation"].sum() - 100) < 1e-9


def test_cost_basis_is_not_fabricated(tmp_path):
    path = tmp_path / "costless.xlsx"
    with pd.ExcelWriter(path, engine="openpyxl") as writer:
        pd.DataFrame({"ScripCode": ["GIFTED", "BOUGHT"], "DP Bal": [5, 2]}).to_excel(
            writer, index=False
        )
    df, meta = read_portfolio_excel(str(path))
    assert (df["Hold_Price"] == 0).all()
    assert not df["Cost_Basis_Available"].any()
    assert meta["cost_basis_rows"] == 0


def test_duplicate_symbol_weighted_cost_is_aggregated(tmp_path):
    path = tmp_path / "duplicates.xlsx"
    with pd.ExcelWriter(path, engine="openpyxl") as writer:
        pd.DataFrame({
            "Symbol": ["ABC", "ABC.NS"],
            "Quantity": [10, 30],
            "Average Buy Price": [100, 200],
        }).to_excel(writer, index=False)
    df, _ = read_portfolio_excel(str(path))
    assert len(df) == 1
    assert df.loc["ABC.NS", "DP_Bal"] == 40
    assert df.loc["ABC.NS", "Hold_Price"] == 175


def test_duplicate_unknown_cost_is_not_fabricated(tmp_path):
    path = tmp_path / "duplicates_unknown_cost.xlsx"
    with pd.ExcelWriter(path, engine="openpyxl") as writer:
        pd.DataFrame({
            "Symbol": ["ABC", "ABC.NS"],
            "Quantity": [100, 10],
            "Average Buy Price": [None, 100],
        }).to_excel(writer, index=False)
    df, _ = read_portfolio_excel(str(path))
    assert df.loc["ABC.NS", "Hold_Price"] == 0
    assert not bool(df.loc["ABC.NS", "Cost_Basis_Available"])


def test_rejects_missing_quantity_instead_of_defaulting(tmp_path):
    path = tmp_path / "bad.xlsx"
    with pd.ExcelWriter(path, engine="openpyxl") as writer:
        pd.DataFrame({"Symbol": ["ABC"], "Sector": ["IT"]}).to_excel(writer, index=False)
    try:
        read_portfolio_excel(str(path))
    except PortfolioFormatError as exc:
        assert "quantity" in str(exc).lower()
    else:
        raise AssertionError("missing quantity should be rejected")


def test_real_supported_workbooks():
    root = Path(__file__).resolve().parents[1]
    old, old_meta = read_portfolio_excel(str(root / "dpsr_report.xls.xlsx"))
    new, new_meta = read_portfolio_excel(str(root / "Holding_Report.xlsx"))
    assert old_meta["header_row_excel"] == 1
    assert new_meta["header_row_excel"] == 2
    assert {"DP_Bal", "Hold_Price", "Buy_Price", "Symbol"} <= set(old)
    assert {"DP_Bal", "Hold_Price", "Buy_Price", "Symbol"} <= set(new)
    assert old.loc["ACE.NS", "DP_Bal"] == 310
    assert new.loc["ACE.NS", "DP_Bal"] == 310
    # "Net Bal" is the actual total holding; a demat-only balance can be incomplete.
    assert old.loc["JPL.NS", "DP_Bal"] == 37
    assert new.loc["JPL.NS", "DP_Bal"] == 22


def test_sector_resolver_prefers_row_then_catalog(tmp_path, monkeypatch):
    monkeypatch.setattr("sector_resolver.get_config", lambda: type("Cfg", (), {
        "get_setting": lambda self, key, default=None: {
            "sector_settings": {
                "default_sector": "Unclassified",
                "sector_map": {"OVERRIDE": "Custom"},
                "catalog_file": str(tmp_path / "catalog.json"),
                "catalog_seed_files": [],
                "auto_lookup_online": False,
            }
        }.get(key, default)
    })())
    resolver = SectorResolver()
    assert resolver.resolve("OVERRIDE.NS", "Ignored") == "Custom"
    assert resolver.resolve("ROW.NS", "IT", allow_online=False) == "IT"
    assert resolver.resolve("ROW.NS", "", allow_online=False) == "IT"
    resolver.save()
    assert (tmp_path / "catalog.json").exists()


def test_run_override_wins_over_config(monkeypatch):
    monkeypatch.setenv("PORTFOLIO_FILE_OVERRIDE", "Holding_Report.xlsx")
    assert get_portfolio_file() == "Holding_Report.xlsx"
