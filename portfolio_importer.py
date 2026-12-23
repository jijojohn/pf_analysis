#!/usr/bin/env python3
"""Robust Excel portfolio import with canonical column names."""

from __future__ import annotations

import math
import re
from dataclasses import dataclass
from typing import Dict, Iterable, Optional, Tuple

import numpy as np
import pandas as pd

from config_manager import get_config


class PortfolioFormatError(ValueError):
    """Raised when a workbook cannot be mapped to a safe portfolio schema."""


def normalize_header(value) -> str:
    """Case/space/punctuation-insensitive header key."""
    return re.sub(r"[^a-z0-9]+", "", str(value).strip().lower())


# Ordered aliases: first match wins when a workbook contains several candidates.
ALIASES = {
    "Symbol": (
        "scripcode", "scripcodestockcode", "symbol", "tradingsymbol", "stock", "ticker",
        "stockcode", "nsecode",
    ),
    "Exchange": ("exchange", "exch", "market"),
    "Industry": ("industry", "sector", "industryname", "sectorname"),
    "DP_Bal": (
        "netbal", "netbalance", "netquantity", "netqty", "quantity", "qty", "shares",
        "dpbal", "dpbalance", "dematbalance",
    ),
    "Hold_Price": (
        "holdprice", "holdingprice", "averagebuyprice", "avgbuyprice", "avgprice",
        "averagecost", "avgcost", "buyaverage", "costbasis", "buyprice", "purchaseprice",
    ),
    "Buy_Price": ("buyprice", "averagebuyprice", "avgbuyprice", "avgcost", "averagecost"),
    "LTP": ("ltp", "lasttradedprice", "lastprice", "currentprice", "cmp", "marketprice"),
    "Hold_Value": ("holdvalue", "holdingvalue", "investedvalue", "costvalue"),
    "Mkt_Value": ("mktvalue", "marketvalue", "currentvalue"),
    "Profit_Loss": ("profitloss", "unrealisedpnl", "unrealizedpnl", "pnl"),
}

REQUIRED = ("Symbol", "DP_Bal")


def _numeric(value):
    if value is None or (isinstance(value, float) and math.isnan(value)):
        return np.nan
    text = str(value).strip()
    if not text or text.lower() in {"nan", "none", "-", "n/a"}:
        return np.nan
    negative = text.startswith("(") and text.endswith(")")
    text = re.sub(r"[^0-9eE+.\-]", "", text.replace(",", ""))
    try:
        result = float(text)
        return -result if negative else result
    except ValueError:
        return np.nan


def _canonical_map(columns: Iterable) -> Dict[str, str]:
    lookup = {normalize_header(c): c for c in columns}
    mapped: Dict[str, str] = {}
    for canonical, aliases in ALIASES.items():
        for alias in aliases:
            raw = lookup.get(alias)
            if raw is not None:
                mapped[canonical] = raw
                break
    return mapped


def _header_score(row: pd.Series) -> Tuple[int, int]:
    mapped = _canonical_map(row.tolist())
    score = len(mapped)
    required = sum(c in mapped for c in REQUIRED)
    return required, score


def _detect_table(workbook: str) -> Tuple[str, int, pd.DataFrame, Dict[str, str]]:
    """Return (sheet, header row, raw frame, canonical→source map)."""
    excel = pd.ExcelFile(workbook, engine="openpyxl")
    candidates = []
    for sheet in excel.sheet_names:
        preview = pd.read_excel(workbook, sheet_name=sheet, header=None, nrows=20,
                                engine="openpyxl")
        for row_no in range(min(15, len(preview))):
            req, score = _header_score(preview.iloc[row_no])
            if score:
                candidates.append((req, score, sheet == "dpsr_report", -row_no, sheet, row_no))
    if not candidates:
        raise PortfolioFormatError(
            f"No recognizable header row in {workbook}. Expected a Symbol/ScripCode "
            "column and a quantity column (DP Bal/Qty/Net Bal)."
        )
    _, _, _, _, sheet, header_row = max(candidates)
    raw = pd.read_excel(workbook, sheet_name=sheet, header=header_row, engine="openpyxl")
    mapping = _canonical_map(raw.columns)
    missing = [c for c in REQUIRED if c not in mapping]
    if missing:
        raise PortfolioFormatError(
            f"Workbook {workbook}, sheet {sheet}, header row {header_row + 1} is missing "
            f"required fields: {', '.join(missing)}. Detected columns: {list(raw.columns)}."
        )
    return sheet, header_row, raw, mapping


def read_portfolio_excel(filepath: str) -> Tuple[pd.DataFrame, Dict]:
    """Read an arbitrary holdings XLSX/XLS table and return a canonical row frame + metadata."""
    sheet, header_row, raw, mapping = _detect_table(filepath)
    df = pd.DataFrame()
    for canonical, source in mapping.items():
        df[canonical] = raw[source]

    # A blank/symbol-free line or "Total" row is not a holding.
    df["Symbol"] = df["Symbol"].astype(str).str.strip()
    summary = df["Symbol"].str.lower().isin({"", "nan", "none", "total", "total:", "grand total"})
    df = df.loc[~summary].copy().reset_index(drop=True)
    if df.empty:
        raise PortfolioFormatError(f"No holdings found below the detected header in {filepath}.")

    for col in ("DP_Bal", "Hold_Price", "Buy_Price", "LTP", "Hold_Value", "Mkt_Value", "Profit_Loss"):
        if col in df:
            df[col] = pd.to_numeric(df[col].map(_numeric), errors="coerce")

    bad_qty = df["DP_Bal"].isna()
    if bad_qty.any():
        examples = df.loc[bad_qty, "Symbol"].head(5).tolist()
        raise PortfolioFormatError(
            f"Invalid/missing quantity for {len(examples)} holding(s), e.g. {examples}. "
            "No quantity was fabricated."
        )

    if "Exchange" not in df:
        df["Exchange"] = ""
    default_exchange = get_config().get_setting(
        "system_settings.default_exchange", "NS"
    )

    def _symbol(row):
        sym = re.sub(r"\s+", "", str(row["Symbol"])).upper()
        if sym.endswith(".NS") or sym.endswith(".BO"):
            return sym
        exch = str(row.get("Exchange", "")).upper()
        suffix = ".BO" if ("BSE" in exch or "BO" == exch) else f".{default_exchange.lstrip('.')}"
        return sym + suffix

    df["Symbol"] = df.apply(_symbol, axis=1)

    if "Hold_Price" not in df:
        df["Hold_Price"] = 0.0
        df["Cost_Basis_Available"] = False
    else:
        df["Cost_Basis_Available"] = df["Hold_Price"].notna() & df["Hold_Price"].gt(0)
        df["Hold_Price"] = df["Hold_Price"].fillna(0.0)
    if "Buy_Price" not in df:
        df["Buy_Price"] = df["Hold_Price"]
    else:
        df["Buy_Price"] = df["Buy_Price"].fillna(df["Hold_Price"])
    if "Industry" not in df:
        df["Industry"] = ""
    df["Industry"] = df["Industry"].fillna("").astype(str).str.strip()

    # Duplicate holdings are consolidated with quantity-weighted cost bases.
    def aggregate(group: pd.DataFrame):
        qty = group["DP_Bal"].sum()
        first = group.iloc[0].copy()
        for cost_col in ("Hold_Price", "Buy_Price"):
            valid = group[cost_col] > 0
            denom = group.loc[valid, "DP_Bal"].sum()
            all_positive_qty_has_cost = bool(
                (group.loc[group["DP_Bal"] > 0, cost_col] > 0).all()
            )
            first[cost_col] = (
                (group.loc[valid, cost_col] * group.loc[valid, "DP_Bal"]).sum() / denom
                if denom > 0 and all_positive_qty_has_cost else 0.0
            )
        for value_col in ("Hold_Value", "Mkt_Value", "Profit_Loss"):
            if value_col in group:
                first[value_col] = group[value_col].sum(min_count=1)
        first["DP_Bal"] = qty
        first["Cost_Basis_Available"] = bool(
            first["Hold_Price"] > 0 and
            (group.loc[group["DP_Bal"] > 0, "Hold_Price"] > 0).all()
        )
        return first

    duplicates = int(df["Symbol"].duplicated(keep=False).sum())
    if duplicates:
        df = df.groupby("Symbol", as_index=False, group_keys=False).apply(
            aggregate, include_groups=False
        )

    invested = df["DP_Bal"].clip(lower=0) * df["Hold_Price"].clip(lower=0)
    if "Mkt_Value" in df:
        market = df["Mkt_Value"].fillna(df["DP_Bal"].clip(lower=0) * df.get("LTP", 0)).clip(lower=0)
    elif "LTP" in df:
        market = (df["DP_Bal"].clip(lower=0) * df["LTP"].fillna(0)).clip(lower=0)
    else:
        market = pd.Series(0.0, index=df.index)
    allocation_base = market if market.sum() > 0 else invested
    if allocation_base.sum() > 0:
        df["Percentage_Allocation"] = allocation_base / allocation_base.sum() * 100
    else:
        df["Percentage_Allocation"] = 100.0 / len(df)
    df["Investment_Value"] = invested
    df["Source_File"] = filepath
    df = df.reset_index(drop=True)
    df.index = df["Symbol"]
    df["Symbol"] = df.index

    metadata = {
        "sheet": sheet,
        "header_row_excel": header_row + 1,
        "source_columns": mapping,
        "duplicates_aggregated": duplicates,
        "rows": len(df),
        "cost_basis_rows": int(df["Cost_Basis_Available"].sum()),
    }
    return df, metadata
