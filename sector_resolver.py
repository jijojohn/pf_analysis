#!/usr/bin/env python3
"""Resolve and persist portfolio sector/industry metadata without yfinance."""

from __future__ import annotations

import json
import os
from datetime import datetime, timezone
from typing import Dict, Optional

import pandas as pd

from config_manager import get_config
from portfolio_importer import read_portfolio_excel


def base_symbol(symbol) -> str:
    text = str(symbol).upper()
    for suffix in (".NS", ".BO"):
        if text.endswith(suffix):
            return text[:-len(suffix)]
    return text


class SectorResolver:
    """Resolve Industry with config → row → local catalog → optional Yahoo metadata."""

    def __init__(self, catalog_file: Optional[str] = None):
        cfg = get_config()
        sector_cfg = cfg.get_setting("sector_settings", {}) or {}
        self.overrides = {
            base_symbol(k): str(v).strip()
            for k, v in (sector_cfg.get("sector_map", {}) or {}).items()
            if str(v).strip()
        }
        self.default = str(sector_cfg.get("default_sector", "Unclassified"))
        self.catalog_file = catalog_file or sector_cfg.get(
            "catalog_file", "sector_catalog.json"
        )
        self.seed_files = sector_cfg.get(
            "catalog_seed_files", ["dpsr_report.xls.xlsx"]
        ) or []
        self.auto_online = bool(sector_cfg.get("auto_lookup_online", False))
        self.catalog = self._load_catalog()
        self._seed_catalog()

    def _load_catalog(self) -> Dict[str, Dict[str, str]]:
        if not os.path.exists(self.catalog_file):
            return {}
        try:
            with open(self.catalog_file, encoding="utf-8") as handle:
                data = json.load(handle)
            if not isinstance(data, dict):
                raise ValueError("catalog root must be an object")
            return {base_symbol(k): dict(v) if isinstance(v, dict) else {"sector": str(v)}
                    for k, v in data.items()}
        except (OSError, ValueError, json.JSONDecodeError) as exc:
            print(f"⚠️  Ignoring unreadable sector catalog {self.catalog_file}: {exc}")
            return {}

    def _remember(self, symbol, sector, source):
        sector = str(sector or "").strip()
        if not sector or sector.lower() in {"unclassified", "nan", "none"}:
            return
        base = base_symbol(symbol)
        # Explicit config beats everything; otherwise retain the first local source
        # until an online/updated source is intentionally requested.
        self.catalog[base] = {
            "sector": sector,
            "source": source,
            "updated_at": datetime.now(timezone.utc).isoformat(timespec="seconds"),
        }

    def _seed_catalog(self):
        changed = False
        before = len(self.catalog)
        for path in self.seed_files:
            if not os.path.exists(path):
                continue
            try:
                seed, _ = read_portfolio_excel(path)
            except (OSError, ValueError) as exc:
                print(f"⚠️  Could not seed sector catalog from {path}: {exc}")
                continue
            if "Industry" not in seed:
                continue
            for _, row in seed.iterrows():
                sector = str(row.get("Industry", "")).strip()
                if sector and base_symbol(row["Symbol"]) not in self.catalog:
                    self._remember(row["Symbol"], sector, os.path.basename(path))
                    changed = True
        if changed or (self.catalog and before == 0):
            self.save()

    def save(self):
        tmp = self.catalog_file + ".tmp"
        with open(tmp, "w", encoding="utf-8") as handle:
            json.dump(dict(sorted(self.catalog.items())), handle, indent=2, ensure_ascii=False)
        os.replace(tmp, self.catalog_file)

    def resolve(self, symbol, row_sector="", allow_online: Optional[bool] = None) -> str:
        base = base_symbol(symbol)
        if base in self.overrides:
            return self.overrides[base]
        row_sector = str(row_sector or "").strip()
        if row_sector and row_sector.lower() not in {"nan", "none", "unclassified"}:
            self._remember(base, row_sector, "portfolio")
            return row_sector
        if base in self.catalog:
            value = str(self.catalog[base].get("sector", "")).strip()
            if value:
                return value
        use_online = self.auto_online if allow_online is None else allow_online
        if use_online:
            from data_fetcher import get_yahoo_company_profile
            profile = get_yahoo_company_profile(str(symbol))
            sector = str(profile.get("sector", "") or "").strip()
            if sector:
                self._remember(base, sector, "yahoo_quote_summary")
                self.save()
                return sector
            if profile.get("error"):
                print(f"⚠️  Sector lookup for {symbol}: {profile['error']}")
        return self.default

    def enrich(self, portfolio: pd.DataFrame, allow_online: Optional[bool] = None) -> pd.DataFrame:
        if portfolio is None or portfolio.empty:
            return portfolio
        out = portfolio.copy()
        if "Industry" not in out:
            out["Industry"] = ""
        out["Industry"] = [
            self.resolve(symbol, sector, allow_online=allow_online)
            for symbol, sector in zip(out["Symbol"], out["Industry"])
        ]
        self.save()
        missing = int((out["Industry"] == self.default).sum())
        print(f"🏷️  Sectors resolved: {len(out) - missing}/{len(out)} "
              f"({missing} {self.default})")
        return out
