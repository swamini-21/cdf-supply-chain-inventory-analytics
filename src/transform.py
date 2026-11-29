"""
transform.py - Transformation step for the Supply Chain Inventory Analytics Dashboard.

Takes the clean CSV produced by clean.py and builds KPI-ready, star-schema style
tables for analysis and dashboarding.

Outputs (paths set in config/pipeline.yaml):
    fact_inventory_daily.csv  one row per store x product x day, with derived KPI columns
    dim_date.csv              calendar attributes for every date
    dim_store.csv             one row per store
    dim_product.csv           one row per product
    dim_category.csv          category_id -> category name
    dim_region.csv            region_id -> region name

Why category and region are their own lookup tables (not on product/store):
    In this dataset a product's category and a store's region change row by row,
    so they are row-level attributes. The fact table carries category_id and
    region_id keys that point to these small lookups.

Derived columns follow the Task 1 KPI definitions document:
    avg_daily_sales_30d   trailing 30-day mean of units_sold (incl. today, min 7 days)
    days_of_supply        inventory_level / avg_daily_sales_30d (null if ADS is 0 or warm-up)
    is_stockout_day       units_sold >= inventory_level (sold-out day)
    is_overstock          days_of_supply > overstock threshold
    is_low_stock          days_of_supply < low-stock threshold (stockout-risk signal)
    is_no_demand          avg_daily_sales_30d == 0
    stock_status          Low / Healthy / Overstock from days_of_supply; Unknown if null
    inventory_value       inventory_level * price (retail-value proxy, no unit cost)
    net_revenue           units_sold * price * (1 - discount/100)
    forecast_error        demand_forecast - units_sold (positive = over-forecast)
    forecast_abs_error    |forecast_error|

Usage (from project root):
    python src/transform.py --config config/pipeline.yaml
"""

from __future__ import annotations

import argparse
import json
import logging
from pathlib import Path

import numpy as np
import pandas as pd
import yaml

logger = logging.getLogger(__name__)

GRAIN = ["date", "store_id", "product_id"]


def load_config(path: str | Path) -> dict:
    """Load the YAML pipeline config."""
    with open(path, "r", encoding="utf-8") as f:
        return yaml.safe_load(f)


# --------------------------------------------------------------------------- #
# Dimension builders
# --------------------------------------------------------------------------- #
def build_lookup(df: pd.DataFrame, col: str, id_col: str) -> pd.DataFrame:
    """Build a small lookup table with a stable integer key (alphabetical order, starting at 1)."""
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
    """One row per store. Region is not included: it varies by row (see module docstring)."""
    g = df.groupby("store_id")
    return pd.DataFrame({
        "store_id": g.size().index,
        "products_stocked": g["product_id"].nunique().values,
        "first_date": g["date"].min().values,
        "last_date": g["date"].max().values,
    })


def build_dim_product(df: pd.DataFrame) -> pd.DataFrame:
    """One row per product. Category is not included: it varies by row (see module docstring)."""
    g = df.groupby("product_id")
    return pd.DataFrame({
        "product_id": g.size().index,
        "stores_stocking": g["store_id"].nunique().values,
        "avg_price": g["price"].mean().round(2).values,
    })


# --------------------------------------------------------------------------- #
# Fact builder
# --------------------------------------------------------------------------- #
def add_kpi_columns(df: pd.DataFrame, kpi: dict) -> pd.DataFrame:
    """Add per-row KPI building blocks. Expects one row per store x product x day."""
    df = df.sort_values(GRAIN[1:] + ["date"]).copy()

    # Trailing average daily sales per store-product (includes the current day).
    df["avg_daily_sales_30d"] = (
        df.groupby(["store_id", "product_id"])["units_sold"]
        .transform(lambda s: s.astype(float).rolling(kpi["ads_window_days"],
                                                     min_periods=kpi["ads_min_periods"]).mean())
        .round(4)
    )

    # Days of supply: null during warm-up or when there is no demand (avoid divide-by-zero).
    ads = df["avg_daily_sales_30d"]
    df["is_no_demand"] = ads.eq(0)
    df["days_of_supply"] = (df["inventory_level"].astype(float) / ads.where(ads > 0)).round(4)

    # Flags. Overstock / low-stock are False where days_of_supply is null.
    dos = df["days_of_supply"]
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

    # Value measures.
    df["inventory_value"] = (df["inventory_level"] * df["price"]).round(2)
    df["net_revenue"] = (df["units_sold"] * df["price"] * (1 - df["discount"] / 100)).round(2)

    # Forecast error building blocks for WAPE and bias.
    df["forecast_error"] = (df["demand_forecast"] - df["units_sold"]).round(4)
    df["forecast_abs_error"] = df["forecast_error"].abs()
    return df


def build_fact(df: pd.DataFrame, dim_category: pd.DataFrame, dim_region: pd.DataFrame,
               kpi: dict) -> pd.DataFrame:
    """Replace category/region text with lookup keys, add KPI columns, order columns."""
    fact = (df.merge(dim_category, on="category", how="left")
              .merge(dim_region, on="region", how="left"))
    fact = add_kpi_columns(fact, kpi)

    columns = [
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
        # QA flag carried from clean.py
        "qa_sold_exceeds_inventory",
    ]
    return fact[columns].sort_values(GRAIN).reset_index(drop=True)


# --------------------------------------------------------------------------- #
# Validation
# --------------------------------------------------------------------------- #
def validate(fact: pd.DataFrame, dims: dict[str, pd.DataFrame], rows_in: int) -> dict:
    """Post-transform checks. Raises on hard failures, returns a summary for the report."""
    errors = []
    if len(fact) != rows_in:
        errors.append(f"Row count changed: {rows_in} in, {len(fact)} out")
    if fact.duplicated(subset=GRAIN).any():
        errors.append("Duplicate rows at store x product x day grain")
    for key in ["category_id", "region_id"]:
        if fact[key].isna().any():
            errors.append(f"{key} has unmatched values")
    if not set(fact["date"]).issubset(set(dims["dim_date"]["date"])):
        errors.append("Fact dates missing from dim_date")
    if not set(fact["store_id"]).issubset(set(dims["dim_store"]["store_id"])):
        errors.append("Fact store_id missing from dim_store")
    if not set(fact["product_id"]).issubset(set(dims["dim_product"]["product_id"])):
        errors.append("Fact product_id missing from dim_product")
    if errors:
        raise ValueError("Transform validation failed: " + "; ".join(errors))

    n_dos = fact["days_of_supply"].notna().sum()
    return {
        "rows_in": rows_in,
        "fact_rows": len(fact),
        "dimension_rows": {name: len(d) for name, d in dims.items()},
        "days_of_supply_null_rows": int(fact["days_of_supply"].isna().sum()),
        "stockout_day_pct": round(fact["is_stockout_day"].mean() * 100, 3),
        "overstock_pct_of_valid_dos": round(fact["is_overstock"].sum() / n_dos * 100, 3),
        "low_stock_pct_of_valid_dos": round(fact["is_low_stock"].sum() / n_dos * 100, 3),
        "stock_status_counts": {k: int(v) for k, v in fact["stock_status"].value_counts().items()},
        "days_of_supply_median": round(float(fact["days_of_supply"].median()), 3),
    }


# --------------------------------------------------------------------------- #
# Orchestration
# --------------------------------------------------------------------------- #
def transform(clean_df: pd.DataFrame, cfg: dict) -> tuple[pd.DataFrame, dict, dict]:
    """Build fact and dimension tables from the clean DataFrame. Returns (fact, dims, report)."""
    df = clean_df.copy()
    df["date"] = pd.to_datetime(df["date"])

    dims = {
        "dim_category": build_lookup(df, "category", "category_id"),
        "dim_region": build_lookup(df, "region", "region_id"),
        "dim_date": build_dim_date(df),
        "dim_store": build_dim_store(df),
        "dim_product": build_dim_product(df),
    }
    fact = build_fact(df, dims["dim_category"], dims["dim_region"], cfg["kpi"])
    report = validate(fact, dims, rows_in=len(df))
    return fact, dims, report


def run(config_path: str | Path) -> pd.DataFrame:
    """Load config, read the clean CSV, write fact + dimension CSVs and a report."""
    cfg = load_config(config_path)
    root = Path(config_path).resolve().parent.parent
    paths = {k: root / v for k, v in cfg["paths"].items()}

    logger.info("Reading %s", paths["clean_file"])
    clean_df = pd.read_csv(paths["clean_file"])

    fact, dims, report = transform(clean_df, cfg)

    fact.to_csv(paths["fact_file"], index=False, date_format="%Y-%m-%d")
    for name, d in dims.items():
        d.to_csv(paths[f"{name}_file"], index=False, date_format="%Y-%m-%d")
    with open(paths["transform_report"], "w", encoding="utf-8") as f:
        json.dump(report, f, indent=2)

    logger.info("Fact rows: %s | dimensions: %s", report["fact_rows"], report["dimension_rows"])
    logger.info("Report: %s", paths["transform_report"])
    return fact


if __name__ == "__main__":
    logging.basicConfig(level=logging.INFO, format="%(asctime)s %(levelname)s %(message)s")
    parser = argparse.ArgumentParser(description="Transform clean inventory data into KPI-ready tables.")
    parser.add_argument("--config", default="config/pipeline.yaml", help="Path to pipeline config")
    run(parser.parse_args().config)