"""
clean.py - Data cleaning step for the Supply Chain Inventory Analytics Dashboard.

Reads the raw inventory CSV, standardises it, fixes known issues, and writes
a clean CSV plus a JSON report of every change made.

Steps (in order):
    1. Load raw CSV
    2. Standardise column names to snake_case
    3. Trim text values and normalise ID casing
    4. Cast data types (date, integers, floats, categories)
    5. Handle missing values
    6. Remove duplicate rows at the store x product x day grain
    7. Fix inconsistencies (date range, negative forecast, invalid ranges)
    8. Write clean CSV and cleaning report

Usage (from project root):
    python src/clean.py --config config/pipeline.yaml
"""

from __future__ import annotations

import argparse
import json
import logging
import re
from pathlib import Path

import pandas as pd
import yaml

logger = logging.getLogger(__name__)

# Expected columns after standardisation, with their target types.
INT_COLUMNS = ["inventory_level", "units_sold", "units_ordered", "discount", "holiday_promotion"]
FLOAT_COLUMNS = ["demand_forecast", "price", "competitor_pricing"]
TEXT_COLUMNS = ["store_id", "product_id", "category", "region", "weather_condition", "seasonality"]
EXPECTED_COLUMNS = ["date"] + TEXT_COLUMNS + INT_COLUMNS + FLOAT_COLUMNS


# --------------------------------------------------------------------------- #
# Helpers
# --------------------------------------------------------------------------- #
def load_config(path: str | Path) -> dict:
    """Load the YAML pipeline config."""
    with open(path, "r", encoding="utf-8") as f:
        return yaml.safe_load(f)


def to_snake_case(name: str) -> str:
    """'Holiday/Promotion' -> 'holiday_promotion', 'Store ID' -> 'store_id'."""
    name = re.sub(r"[^0-9a-zA-Z]+", "_", name.strip())
    return name.strip("_").lower()


# --------------------------------------------------------------------------- #
# Cleaning steps - each takes a DataFrame and a report dict, returns a DataFrame
# --------------------------------------------------------------------------- #
def standardise_columns(df: pd.DataFrame, report: dict) -> pd.DataFrame:
    """Rename columns to snake_case and check all expected columns exist."""
    df = df.rename(columns={c: to_snake_case(c) for c in df.columns})
    missing = sorted(set(EXPECTED_COLUMNS) - set(df.columns))
    if missing:
        raise ValueError(f"Raw file is missing expected columns: {missing}")
    extra = sorted(set(df.columns) - set(EXPECTED_COLUMNS))
    report["extra_columns_ignored"] = extra
    return df[EXPECTED_COLUMNS]


def normalise_text(df: pd.DataFrame, report: dict) -> pd.DataFrame:
    """Trim whitespace on text columns; upper-case IDs so 's001' == 'S001'."""
    df = df.copy()
    for col in TEXT_COLUMNS:
        df[col] = df[col].astype("string").str.strip()
        df.loc[df[col] == "", col] = pd.NA  # blank strings count as missing
    for col in ["store_id", "product_id"]:
        df[col] = df[col].str.upper()
    return df


def cast_types(df: pd.DataFrame, report: dict) -> pd.DataFrame:
    """Parse dates and numbers. Unparseable values become missing and are counted."""
    df = df.copy()
    before_na = df.isna().sum()

    df["date"] = pd.to_datetime(df["date"], errors="coerce")
    for col in INT_COLUMNS + FLOAT_COLUMNS:
        df[col] = pd.to_numeric(df[col], errors="coerce")

    # Nullable integer type keeps ints as ints even if some values are missing.
    for col in INT_COLUMNS:
        df[col] = df[col].round().astype("Int64")

    coerced = (df.isna().sum() - before_na)
    report["values_coerced_to_missing"] = {c: int(n) for c, n in coerced.items() if n > 0}
    return df


def handle_missing(df: pd.DataFrame, report: dict, required: list[str]) -> pd.DataFrame:
    """
    Missing-value rules:
      - Required columns (keys, inventory, sales, price): drop the row.
      - units_ordered, discount, holiday_promotion: fill with 0 (no order / no discount / no promo).
      - demand_forecast, competitor_pricing: leave missing (KPIs skip them).
      - Descriptive text (category, region, weather, seasonality): fill with 'Unknown'.
    """
    report["missing_values_by_column"] = {c: int(n) for c, n in df.isna().sum().items() if n > 0}

    n_before = len(df)
    df = df.dropna(subset=required)
    report["rows_dropped_missing_required"] = n_before - len(df)

    df = df.copy()
    for col in ["units_ordered", "discount", "holiday_promotion"]:
        df[col] = df[col].fillna(0)
    for col in ["category", "region", "weather_condition", "seasonality"]:
        df[col] = df[col].fillna("Unknown")
    return df


def remove_duplicates(df: pd.DataFrame, report: dict, grain: list[str]) -> pd.DataFrame:
    """Keep one row per grain. Exact duplicates and key-level duplicates are both counted."""
    exact = int(df.duplicated().sum())
    df = df.drop_duplicates()
    key_dupes = int(df.duplicated(subset=grain).sum())
    df = df.drop_duplicates(subset=grain, keep="last")
    report["exact_duplicates_removed"] = exact
    report["grain_duplicates_removed"] = key_dupes
    return df


def fix_inconsistencies(df: pd.DataFrame, report: dict, cfg: dict) -> pd.DataFrame:
    """Apply the data-quality fixes identified during Task 1 profiling."""
    df = df.copy()
    fixes = {}

    # 1. Restrict to full calendar years.
    start, end = pd.Timestamp(cfg["date_start"]), pd.Timestamp(cfg["date_end"])
    out_of_range = ~df["date"].between(start, end)
    fixes["rows_dropped_outside_date_range"] = int(out_of_range.sum())
    df = df[~out_of_range]

    # 2. Negative quantities or non-positive prices are invalid -> drop.
    invalid = (
        (df["inventory_level"] < 0)
        | (df["units_sold"] < 0)
        | (df["units_ordered"] < 0)
        | (df["price"] <= 0)
    )
    fixes["rows_dropped_invalid_values"] = int(invalid.sum())
    df = df[~invalid]

    # 3. Negative demand forecast -> clip to 0.
    if cfg.get("clip_negative_forecast", True):
        neg = df["demand_forecast"] < 0
        fixes["negative_forecast_clipped"] = int(neg.sum())
        df.loc[neg, "demand_forecast"] = 0.0

    # 4. Discount outside the valid percentage range -> clip.
    lo, hi = cfg["discount_min"], cfg["discount_max"]
    bad_disc = ~df["discount"].between(lo, hi)
    fixes["discount_clipped"] = int(bad_disc.sum())
    df["discount"] = df["discount"].clip(lo, hi)

    # 5. holiday_promotion must be 0/1 -> anything non-zero becomes 1.
    df["holiday_promotion"] = (df["holiday_promotion"] != 0).astype("Int64")

    # 6. Sales above on-hand stock is physically impossible: flag, don't alter.
    df["qa_sold_exceeds_inventory"] = df["units_sold"] > df["inventory_level"]
    fixes["rows_flagged_sold_exceeds_inventory"] = int(df["qa_sold_exceeds_inventory"].sum())

    report["inconsistency_fixes"] = fixes
    return df


# --------------------------------------------------------------------------- #
# Orchestration
# --------------------------------------------------------------------------- #
def clean(raw: pd.DataFrame, cfg: dict) -> tuple[pd.DataFrame, dict]:
    """Run all cleaning steps on a raw DataFrame. Returns (clean_df, report)."""
    c = cfg["cleaning"]
    report: dict = {"rows_in": len(raw)}

    df = standardise_columns(raw, report)
    df = normalise_text(df, report)
    df = cast_types(df, report)
    df = handle_missing(df, report, c["required_columns"])
    df = remove_duplicates(df, report, c["grain"])
    df = fix_inconsistencies(df, report, c)

    df = df.sort_values(c["grain"]).reset_index(drop=True)
    report["rows_out"] = len(df)
    report["date_min"] = str(df["date"].min().date())
    report["date_max"] = str(df["date"].max().date())
    report["stores"] = int(df["store_id"].nunique())
    report["products"] = int(df["product_id"].nunique())
    return df, report


def run(config_path: str | Path) -> pd.DataFrame:
    """Load config, clean the raw file, write outputs."""
    cfg = load_config(config_path)
    root = Path(config_path).resolve().parent.parent  # project root (config/ sits under it)
    paths = {k: root / v for k, v in cfg["paths"].items()}
    paths["processed_dir"].mkdir(parents=True, exist_ok=True)

    logger.info("Reading %s", paths["raw_file"])
    raw = pd.read_csv(paths["raw_file"])

    df, report = clean(raw, cfg)

    df.to_csv(paths["clean_file"], index=False, date_format="%Y-%m-%d")
    with open(paths["cleaning_report"], "w", encoding="utf-8") as f:
        json.dump(report, f, indent=2)

    logger.info("Rows in: %s | rows out: %s", report["rows_in"], report["rows_out"])
    logger.info("Clean file: %s", paths["clean_file"])
    logger.info("Report: %s", paths["cleaning_report"])
    return df


if __name__ == "__main__":
    logging.basicConfig(level=logging.INFO, format="%(asctime)s %(levelname)s %(message)s")
    parser = argparse.ArgumentParser(description="Clean the raw inventory dataset.")
    parser.add_argument("--config", default="config/pipeline.yaml", help="Path to pipeline config")
    run(parser.parse_args().config)
