"""
inventory_data_pipeline.py
==========================
Supply Chain Inventory Analytics Dashboard - Task 2: Data cleaning and transformation.

A single, self-contained script that:
    1. CLEANS the raw retail inventory CSV (missing values, data types, inconsistencies)
    2. TRANSFORMS it into KPI-ready, star-schema style tables for analysis and dashboarding
    3. VALIDATES the output and writes JSON reports of every change
    4. TESTS itself (16 unit tests on hand-built data with known answers)

Dataset: retail_store_inventory.csv - synthetic daily retail inventory data,
73,100 rows, 5 stores x 20 products, 2022-01-01 to 2024-01-01.

Requirements: Python 3.10+, pandas  (pytest optional - tests also run without it)

Usage
-----
    # Run the pipeline (outputs go to ./processed by default)
    python inventory_data_pipeline.py --input retail_store_inventory.csv --output processed

    # Run the built-in tests
    python inventory_data_pipeline.py --test
    # or, if pytest is installed
    python -m pytest inventory_data_pipeline.py -v

Outputs (in the --output folder)
--------------------------------
    inventory_clean.csv        cleaned source data (one row per store x product x day)
    fact_inventory_daily.csv   clean data + derived KPI columns, with category/region keys
    dim_date.csv               calendar attributes
    dim_store.csv              one row per store
    dim_product.csv            one row per product
    dim_category.csv           category_id -> category
    dim_region.csv             region_id -> region
    cleaning_report.json       what the cleaning step changed
    transform_report.json      row counts and KPI sanity figures

Expected result on the provided dataset: 73,100 rows in -> 73,000 rows out
(100 rows of the partial 2024-01-01 day dropped, 671 negative forecasts clipped to 0).
"""

from __future__ import annotations

import argparse
import json
import logging
import re
import sys
from pathlib import Path

import numpy as np
import pandas as pd

logger = logging.getLogger("inventory_pipeline")

# =========================================================================== #
# CONFIGURATION - change values here, not inside the functions
# =========================================================================== #
CONFIG = {
    "cleaning": {
        # Keep only full calendar years (drops the single trailing 2024-01-01 day).
        "date_start": "2022-01-01",
        "date_end": "2023-12-31",
        # Grain of the dataset: one row per store x product x day.
        "grain": ["date", "store_id", "product_id"],
        # Rows missing any of these cannot be used for KPIs and are dropped.
        "required_columns": ["date", "store_id", "product_id", "inventory_level", "units_sold", "price"],
        # A negative demand forecast is not meaningful; clip to 0.
        "clip_negative_forecast": True,
        # Valid discount range in percent; values outside are clipped.
        "discount_min": 0,
        "discount_max": 100,
    },
    "kpi": {
        # Thresholds from the Task 1 Inventory KPI Definitions document.
        "ads_window_days": 30,          # trailing window for average daily sales
        "ads_min_periods": 7,           # minimum days of history before ADS is calculated
        "overstock_dos_threshold": 4.0, # days of supply above this = overstock
        "low_stock_dos_threshold": 0.5, # days of supply below this = low-stock (stockout risk)
    },
}

# Expected columns after standardisation, grouped by target type.
INT_COLUMNS = ["inventory_level", "units_sold", "units_ordered", "discount", "holiday_promotion"]
FLOAT_COLUMNS = ["demand_forecast", "price", "competitor_pricing"]
TEXT_COLUMNS = ["store_id", "product_id", "category", "region", "weather_condition", "seasonality"]
EXPECTED_COLUMNS = ["date"] + TEXT_COLUMNS + INT_COLUMNS + FLOAT_COLUMNS
GRAIN = CONFIG["cleaning"]["grain"]


# =========================================================================== #
# PART 1 - CLEANING
# Each step takes a DataFrame and a report dict and returns a new DataFrame.
# =========================================================================== #
def to_snake_case(name: str) -> str:
    """'Holiday/Promotion' -> 'holiday_promotion', 'Store ID' -> 'store_id'."""
    name = re.sub(r"[^0-9a-zA-Z]+", "_", name.strip())
    return name.strip("_").lower()


def standardise_columns(df: pd.DataFrame, report: dict) -> pd.DataFrame:
    """Rename columns to snake_case and check that every expected column exists."""
    df = df.rename(columns={c: to_snake_case(c) for c in df.columns})
    missing = sorted(set(EXPECTED_COLUMNS) - set(df.columns))
    if missing:
        raise ValueError(f"Raw file is missing expected columns: {missing}")
    report["extra_columns_ignored"] = sorted(set(df.columns) - set(EXPECTED_COLUMNS))
    return df[EXPECTED_COLUMNS]


def normalise_text(df: pd.DataFrame, report: dict) -> pd.DataFrame:
    """Trim whitespace on text columns; upper-case IDs so ' s001 ' becomes 'S001'."""
    df = df.copy()
    for col in TEXT_COLUMNS:
        df[col] = df[col].astype("string").str.strip()
        df.loc[df[col] == "", col] = pd.NA  # blank strings count as missing
    for col in ["store_id", "product_id"]:
        df[col] = df[col].str.upper()
    return df


def cast_types(df: pd.DataFrame, report: dict) -> pd.DataFrame:
    """Parse dates and numbers. Values that cannot be parsed become missing and are counted."""
    df = df.copy()
    before_na = df.isna().sum()

    df["date"] = pd.to_datetime(df["date"], errors="coerce")
    for col in INT_COLUMNS + FLOAT_COLUMNS:
        df[col] = pd.to_numeric(df[col], errors="coerce")
    for col in INT_COLUMNS:  # nullable integer keeps ints as ints even with gaps
        df[col] = df[col].round().astype("Int64")

    coerced = df.isna().sum() - before_na
    report["values_coerced_to_missing"] = {c: int(n) for c, n in coerced.items() if n > 0}
    return df


def handle_missing(df: pd.DataFrame, report: dict, required: list[str]) -> pd.DataFrame:
    """
    Missing-value rules:
      - Required columns (keys, inventory, sales, price): drop the row.
      - units_ordered, discount, holiday_promotion: fill with 0 (no order / discount / promo).
      - demand_forecast, competitor_pricing: leave missing (KPIs skip them).
      - Descriptive text (category, region, weather, seasonality): fill with 'Unknown'.
    """
    report["missing_values_by_column"] = {c: int(n) for c, n in df.isna().sum().items() if n > 0}

    n_before = len(df)
    df = df.dropna(subset=required).copy()
    report["rows_dropped_missing_required"] = n_before - len(df)

    for col in ["units_ordered", "discount", "holiday_promotion"]:
        df[col] = df[col].fillna(0)
    for col in ["category", "region", "weather_condition", "seasonality"]:
        df[col] = df[col].fillna("Unknown")
    return df


def remove_duplicates(df: pd.DataFrame, report: dict, grain: list[str]) -> pd.DataFrame:
    """Keep one row per grain. Exact and key-level duplicates are counted separately."""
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
    invalid = ((df["inventory_level"] < 0) | (df["units_sold"] < 0)
               | (df["units_ordered"] < 0) | (df["price"] <= 0))
    fixes["rows_dropped_invalid_values"] = int(invalid.sum())
    df = df[~invalid].copy()

    # 3. Negative demand forecast -> clip to 0.
    if cfg.get("clip_negative_forecast", True):
        neg = df["demand_forecast"] < 0
        fixes["negative_forecast_clipped"] = int(neg.sum())
        df.loc[neg, "demand_forecast"] = 0.0

    # 4. Discount outside the valid percentage range -> clip.
    lo, hi = cfg["discount_min"], cfg["discount_max"]
    fixes["discount_clipped"] = int((~df["discount"].between(lo, hi)).sum())
    df["discount"] = df["discount"].clip(lo, hi)

    # 5. holiday_promotion must be 0/1 -> anything non-zero becomes 1.
    df["holiday_promotion"] = (df["holiday_promotion"] != 0).astype("Int64")

    # 6. Sales above on-hand stock is physically impossible: flag, don't alter.
    df["qa_sold_exceeds_inventory"] = df["units_sold"] > df["inventory_level"]
    fixes["rows_flagged_sold_exceeds_inventory"] = int(df["qa_sold_exceeds_inventory"].sum())

    report["inconsistency_fixes"] = fixes
    return df


def clean(raw: pd.DataFrame, cfg: dict = CONFIG) -> tuple[pd.DataFrame, dict]:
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


# =========================================================================== #
# PART 2 - TRANSFORMATION
# Builds a fact table with derived KPI columns plus small dimension tables.
#
# Why category and region are their own lookup tables (not on product/store):
#   in this dataset a product's category and a store's region change row by row,
#   so they are row-level attributes. The fact table carries category_id and
#   region_id keys pointing to these small lookups.
# =========================================================================== #
def build_lookup(df: pd.DataFrame, col: str, id_col: str) -> pd.DataFrame:
    """Small lookup table with a stable integer key (alphabetical order, starting at 1)."""
    values = sorted(df[col].dropna().unique())
    return pd.DataFrame({id_col: range(1, len(values) + 1), col: values})


def build_dim_date(df: pd.DataFrame) -> pd.DataFrame:
    """One row per calendar date in the data, with attributes for filtering and grouping."""
    dates = pd.DataFrame({"date": pd.date_range(df["date"].min(), df["date"].max(), freq="D")})
    d = dates["date"]
    dates["year"] = d.dt.year
    dates["quarter"] = d.dt.quarter
    dates["month"] = d.dt.month
    dates["month_name"] = d.dt.month_name()
    dates["year_month"] = d.dt.strftime("%Y-%m")
    dates["iso_week"] = d.dt.isocalendar().week.astype(int)
    dates["day_of_week"] = d.dt.day_of_week + 1  # 1 = Monday ... 7 = Sunday
    dates["day_name"] = d.dt.day_name()
    dates["is_weekend"] = dates["day_of_week"] >= 6
    return dates


def build_dim_store(df: pd.DataFrame) -> pd.DataFrame:
    """One row per store. Region is excluded because it varies by row."""
    g = df.groupby("store_id")
    return pd.DataFrame({
        "store_id": g.size().index,
        "products_stocked": g["product_id"].nunique().values,
        "first_date": g["date"].min().values,
        "last_date": g["date"].max().values,
    })


def build_dim_product(df: pd.DataFrame) -> pd.DataFrame:
    """One row per product. Category is excluded because it varies by row."""
    g = df.groupby("product_id")
    return pd.DataFrame({
        "product_id": g.size().index,
        "stores_stocking": g["store_id"].nunique().values,
        "avg_price": g["price"].mean().round(2).values,
    })


def add_kpi_columns(df: pd.DataFrame, kpi: dict) -> pd.DataFrame:
    """
    Add per-row KPI building blocks (definitions from the Task 1 KPI document):
        avg_daily_sales_30d  trailing 30-day mean of units_sold (incl. today, min 7 days)
        days_of_supply       inventory_level / avg_daily_sales_30d (null if ADS is 0 or warm-up)
        is_stockout_day      units_sold >= inventory_level (sold-out day)
        is_overstock         days_of_supply > overstock threshold
        is_low_stock         days_of_supply < low-stock threshold
        is_no_demand         avg_daily_sales_30d == 0
        stock_status         Low / Healthy / Overstock from days_of_supply; Unknown if null
        inventory_value      inventory_level * price (retail-value proxy; no unit cost in data)
        net_revenue          units_sold * price * (1 - discount/100)
        forecast_error       demand_forecast - units_sold (positive = over-forecast)
        forecast_abs_error   |forecast_error|
    """
    df = df.sort_values(["store_id", "product_id", "date"]).copy()

    df["avg_daily_sales_30d"] = (
        df.groupby(["store_id", "product_id"])["units_sold"]
        .transform(lambda s: s.astype(float).rolling(kpi["ads_window_days"],
                                                     min_periods=kpi["ads_min_periods"]).mean())
        .round(4)
    )

    ads = df["avg_daily_sales_30d"]
    df["is_no_demand"] = ads.eq(0)
    df["days_of_supply"] = (df["inventory_level"].astype(float) / ads.where(ads > 0)).round(4)

    dos = df["days_of_supply"]  # flags below are False where days_of_supply is null
    df["is_stockout_day"] = df["units_sold"] >= df["inventory_level"]
    df["is_overstock"] = dos.gt(kpi["overstock_dos_threshold"])
    df["is_low_stock"] = dos.lt(kpi["low_stock_dos_threshold"])

    # Daily stock status label for the dashboard (Task 1 v2 KPI doc, Health Status section).
    # 'Unknown' where days_of_supply is null (30-day warm-up or no demand).
    df["stock_status"] = np.select(
        [dos.isna(), df["is_low_stock"], df["is_overstock"]],
        ["Unknown", "Low", "Overstock"],
        default="Healthy",
    )

    df["inventory_value"] = (df["inventory_level"] * df["price"]).round(2)
    df["net_revenue"] = (df["units_sold"] * df["price"] * (1 - df["discount"] / 100)).round(2)

    df["forecast_error"] = (df["demand_forecast"] - df["units_sold"]).round(4)
    df["forecast_abs_error"] = df["forecast_error"].abs()
    return df


FACT_COLUMNS = [
    # keys
    "date", "store_id", "product_id", "category_id", "region_id",
    # source measures
    "inventory_level", "units_sold", "units_ordered", "demand_forecast",
    "price", "discount", "competitor_pricing", "holiday_promotion",
    # context attributes
    "weather_condition", "seasonality",
    # derived KPI columns
    "avg_daily_sales_30d", "days_of_supply", "is_stockout_day", "is_overstock",
    "is_low_stock", "is_no_demand", "stock_status", "inventory_value", "net_revenue",
    "forecast_error", "forecast_abs_error",
    # QA flag carried from cleaning
    "qa_sold_exceeds_inventory",
]


def validate_transform(fact: pd.DataFrame, dims: dict, rows_in: int) -> dict:
    """Post-transform checks. Raises on hard failures; returns a summary for the report."""
    errors = []
    if len(fact) != rows_in:
        errors.append(f"Row count changed: {rows_in} in, {len(fact)} out")
    if fact.duplicated(subset=GRAIN).any():
        errors.append("Duplicate rows at store x product x day grain")
    for key in ["category_id", "region_id"]:
        if fact[key].isna().any():
            errors.append(f"{key} has unmatched values")
    checks = [("date", "dim_date"), ("store_id", "dim_store"), ("product_id", "dim_product")]
    for col, dim in checks:
        if not set(fact[col]).issubset(set(dims[dim][col])):
            errors.append(f"Fact {col} values missing from {dim}")
    if errors:
        raise ValueError("Transform validation failed: " + "; ".join(errors))

    n_dos = int(fact["days_of_supply"].notna().sum())
    return {
        "rows_in": rows_in,
        "fact_rows": len(fact),
        "dimension_rows": {name: len(d) for name, d in dims.items()},
        "days_of_supply_null_rows": int(fact["days_of_supply"].isna().sum()),
        "stockout_day_pct": round(fact["is_stockout_day"].mean() * 100, 3),
        "overstock_pct_of_valid_dos": round(fact["is_overstock"].sum() / n_dos * 100, 3) if n_dos else None,
        "low_stock_pct_of_valid_dos": round(fact["is_low_stock"].sum() / n_dos * 100, 3) if n_dos else None,
        "stock_status_counts": {k: int(v) for k, v in fact["stock_status"].value_counts().items()},
        "days_of_supply_median": round(float(fact["days_of_supply"].median()), 3) if n_dos else None,
    }


def transform(clean_df: pd.DataFrame, cfg: dict = CONFIG) -> tuple[pd.DataFrame, dict, dict]:
    """Build fact and dimension tables from clean data. Returns (fact, dims, report)."""
    df = clean_df.copy()
    df["date"] = pd.to_datetime(df["date"])

    dims = {
        "dim_category": build_lookup(df, "category", "category_id"),
        "dim_region": build_lookup(df, "region", "region_id"),
        "dim_date": build_dim_date(df),
        "dim_store": build_dim_store(df),
        "dim_product": build_dim_product(df),
    }
    fact = (df.merge(dims["dim_category"], on="category", how="left")
              .merge(dims["dim_region"], on="region", how="left"))
    fact = add_kpi_columns(fact, cfg["kpi"])
    fact = fact[FACT_COLUMNS].sort_values(GRAIN).reset_index(drop=True)

    report = validate_transform(fact, dims, rows_in=len(df))
    return fact, dims, report


# =========================================================================== #
# PART 3 - PIPELINE RUNNER
# =========================================================================== #
def run_pipeline(input_path: str | Path, output_dir: str | Path, cfg: dict = CONFIG) -> dict:
    """Read raw CSV -> clean -> transform -> write all outputs. Returns both reports."""
    input_path, output_dir = Path(input_path), Path(output_dir)
    output_dir.mkdir(parents=True, exist_ok=True)

    logger.info("Step 1/2: cleaning %s", input_path)
    raw = pd.read_csv(input_path)
    clean_df, clean_report = clean(raw, cfg)
    clean_df.to_csv(output_dir / "inventory_clean.csv", index=False, date_format="%Y-%m-%d")
    (output_dir / "cleaning_report.json").write_text(json.dumps(clean_report, indent=2))
    logger.info("Rows in: %s | rows out: %s", clean_report["rows_in"], clean_report["rows_out"])

    logger.info("Step 2/2: transforming")
    fact, dims, transform_report = transform(clean_df, cfg)
    fact.to_csv(output_dir / "fact_inventory_daily.csv", index=False, date_format="%Y-%m-%d")
    for name, d in dims.items():
        d.to_csv(output_dir / f"{name}.csv", index=False, date_format="%Y-%m-%d")
    (output_dir / "transform_report.json").write_text(json.dumps(transform_report, indent=2))
    logger.info("Fact rows: %s | dimensions: %s",
                transform_report["fact_rows"], transform_report["dimension_rows"])
    logger.info("Outputs written to %s", output_dir.resolve())
    logger.info("Pipeline finished successfully")
    return {"cleaning": clean_report, "transform": transform_report}


# =========================================================================== #
# PART 4 - TESTS
# Run with:  python inventory_data_pipeline.py --test
#      or:   python -m pytest inventory_data_pipeline.py -v
# =========================================================================== #
def _raw_row(**overrides) -> dict:
    """One raw row using the original CSV column names; override any field."""
    row = {
        "Date": "2022-01-01", "Store ID": "S001", "Product ID": "P0001",
        "Category": "Groceries", "Region": "North", "Inventory Level": 200,
        "Units Sold": 100, "Units Ordered": 50, "Demand Forecast": 110.0,
        "Price": 20.0, "Discount": 10, "Weather Condition": "Sunny",
        "Holiday/Promotion": 0, "Competitor Pricing": 21.0, "Seasonality": "Winter",
    }
    row.update(overrides)
    return row


def _raw_sample() -> pd.DataFrame:
    """Raw data containing one example of each issue the cleaning step must handle."""
    return pd.DataFrame([
        _raw_row(),                                                   # valid
        _raw_row(),                                                   # exact duplicate -> removed
        _raw_row(**{"Date": "2022-01-02", "Store ID": " s001 "}),     # messy ID -> 'S001'
        _raw_row(**{"Date": "2022-01-03", "Demand Forecast": -5.0}),  # negative forecast -> 0
        _raw_row(**{"Date": "2022-01-04", "Units Sold": None}),       # missing required -> dropped
        _raw_row(**{"Date": "2022-01-05", "Units Ordered": None}),    # missing optional -> 0
        _raw_row(**{"Date": "2022-01-06", "Price": -1.0}),            # invalid price -> dropped
        _raw_row(**{"Date": "2022-01-07", "Discount": 150}),          # discount -> clipped to 100
        _raw_row(**{"Date": "2022-01-08", "Units Sold": 250}),        # sold > inventory -> flagged
        _raw_row(**{"Date": "2024-01-01"}),                           # outside date range -> dropped
        _raw_row(**{"Date": "not a date"}),                           # unparseable date -> dropped
    ])


def _clean_rows(sold, inventory, start="2022-01-01", store="S001", product="P0001") -> pd.DataFrame:
    """Clean-format rows for one store-product with given daily sales and inventory."""
    n = len(sold)
    return pd.DataFrame({
        "date": pd.date_range(start, periods=n, freq="D"),
        "store_id": store, "product_id": product,
        "category": ["Toys", "Groceries"] * (n // 2) + ["Toys"] * (n % 2),
        "region": "North",
        "inventory_level": inventory, "units_sold": sold, "units_ordered": 10,
        "demand_forecast": [s + 2 for s in sold], "price": 10.0, "discount": 20,
        "competitor_pricing": 10.0, "holiday_promotion": 0,
        "weather_condition": "Sunny", "seasonality": "Winter",
        "qa_sold_exceeds_inventory": False,
    })


# ---- cleaning tests ------------------------------------------------------- #
def test_snake_case():
    assert to_snake_case("Holiday/Promotion") == "holiday_promotion"
    assert to_snake_case("Store ID") == "store_id"


def test_missing_column_raises():
    try:
        standardise_columns(_raw_sample().drop(columns=["Price"]), {})
    except ValueError as e:
        assert "missing expected columns" in str(e)
    else:
        raise AssertionError("Expected ValueError for missing column")


def test_row_counts():
    df, report = clean(_raw_sample())
    # 11 in: -1 duplicate, -1 missing units_sold, -1 bad date, -1 bad price, -1 out of range = 6 out
    assert report["rows_in"] == 11
    assert len(df) == report["rows_out"] == 6


def test_types():
    df, _ = clean(_raw_sample())
    assert pd.api.types.is_datetime64_any_dtype(df["date"])
    assert pd.api.types.is_integer_dtype(df["units_sold"])
    assert pd.api.types.is_float_dtype(df["price"])


def test_no_missing_in_required():
    df, _ = clean(_raw_sample())
    assert df[CONFIG["cleaning"]["required_columns"]].notna().all().all()
    assert df["units_ordered"].notna().all()  # optional column filled with 0


def test_ids_normalised():
    df, _ = clean(_raw_sample())
    assert set(df["store_id"]) == {"S001"}


def test_no_duplicates_at_grain():
    df, _ = clean(_raw_sample())
    assert not df.duplicated(subset=GRAIN).any()


def test_inconsistencies_fixed():
    df, report = clean(_raw_sample())
    assert (df["demand_forecast"] >= 0).all()
    assert df["discount"].between(0, 100).all()
    assert (df["price"] > 0).all()
    assert df["date"].max() <= pd.Timestamp(CONFIG["cleaning"]["date_end"])
    assert df["qa_sold_exceeds_inventory"].sum() == 1
    assert report["inconsistency_fixes"]["negative_forecast_clipped"] == 1


# ---- transformation tests ------------------------------------------------- #
def test_ads_warmup_and_value():
    df = add_kpi_columns(_clean_rows(sold=[10] * 10, inventory=[50] * 10), CONFIG["kpi"])
    assert df["avg_daily_sales_30d"].iloc[:6].isna().all()  # warm-up: fewer than 7 days
    assert df["avg_daily_sales_30d"].iloc[6] == 10
    assert df["days_of_supply"].iloc[6] == 5                # 50 / 10


def test_overstock_and_low_stock_flags():
    # ADS = 10 from day 7. Day 7 inventory 50 -> DoS 5 (> 4); day 8 inventory 4 -> DoS 0.4 (< 0.5)
    inv = [50] * 7 + [4] + [20] * 2
    df = add_kpi_columns(_clean_rows(sold=[10] * 10, inventory=inv), CONFIG["kpi"])
    assert df["is_overstock"].iloc[6]
    assert df["is_low_stock"].iloc[7]
    assert not df["is_overstock"].iloc[:6].any()  # null DoS is never flagged


def test_stock_status():
    # ADS = 10 from day 7: DoS 5 -> Overstock, 0.4 -> Low, 2 -> Healthy; first 6 days -> Unknown
    inv = [50] * 7 + [4] + [20] * 2
    df = add_kpi_columns(_clean_rows(sold=[10] * 10, inventory=inv), CONFIG["kpi"])
    assert df["stock_status"].iloc[:6].eq("Unknown").all()
    assert df["stock_status"].iloc[6:9].tolist() == ["Overstock", "Low", "Healthy"]


def test_stockout_day():
    df = add_kpi_columns(_clean_rows(sold=[10, 20, 5], inventory=[10, 15, 50]), CONFIG["kpi"])
    assert df["is_stockout_day"].tolist() == [True, True, False]


def test_no_demand_guard():
    df = add_kpi_columns(_clean_rows(sold=[0] * 8, inventory=[50] * 8), CONFIG["kpi"])
    assert df["is_no_demand"].iloc[7]
    assert pd.isna(df["days_of_supply"].iloc[7])  # no divide-by-zero


def test_value_columns():
    df = add_kpi_columns(_clean_rows(sold=[10], inventory=[50]), CONFIG["kpi"])
    assert df["inventory_value"].iloc[0] == 500.0  # 50 x 10
    assert df["net_revenue"].iloc[0] == 80.0       # 10 x 10 x (1 - 0.20)
    assert df["forecast_error"].iloc[0] == 2       # 12 - 10 (over-forecast)


def test_lookup_ids():
    lk = build_lookup(pd.DataFrame({"region": ["West", "East", "West"]}), "region", "region_id")
    assert lk.to_dict("list") == {"region_id": [1, 2], "region": ["East", "West"]}


def test_transform_end_to_end():
    clean_df = pd.concat([
        _clean_rows(sold=[10] * 10, inventory=[50] * 10),
        _clean_rows(sold=[5] * 10, inventory=[30] * 10, store="S002"),
    ])
    fact, dims, report = transform(clean_df)
    assert len(fact) == 20
    assert fact["category_id"].notna().all() and fact["region_id"].notna().all()
    assert len(dims["dim_date"]) == 10
    assert len(dims["dim_store"]) == 2
    assert report["days_of_supply_null_rows"] == 12  # 6 warm-up rows x 2 store-products


def run_tests() -> bool:
    """Run every test_* function in this file without needing pytest. Returns True if all pass."""
    tests = [(n, f) for n, f in globals().items() if n.startswith("test_") and callable(f)]
    failed = 0
    for name, func in tests:
        try:
            func()
            print(f"PASSED  {name}")
        except Exception as e:  # noqa: BLE001 - report any failure
            failed += 1
            print(f"FAILED  {name}: {type(e).__name__}: {e}")
    print(f"\n{len(tests) - failed} passed, {failed} failed")
    return failed == 0


# =========================================================================== #
# ENTRY POINT
# =========================================================================== #
if __name__ == "__main__":
    logging.basicConfig(level=logging.INFO, format="%(asctime)s %(levelname)s %(message)s")
    parser = argparse.ArgumentParser(description="Clean and transform the retail inventory dataset.")
    parser.add_argument("--input", default="retail_store_inventory.csv", help="Path to raw CSV")
    parser.add_argument("--output", default="processed", help="Folder for output files")
    parser.add_argument("--test", action="store_true", help="Run built-in tests instead of the pipeline")
    args = parser.parse_args()

    if args.test:
        sys.exit(0 if run_tests() else 1)
    run_pipeline(args.input, args.output)