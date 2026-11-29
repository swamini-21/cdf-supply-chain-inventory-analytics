"""
kpis.py - KPI calculation layer for the Supply Chain Inventory Analytics Dashboard.

Reads fact_inventory_daily.csv (built by transform.py) and calculates the KPIs
defined in "Inventory KPI Definitions - v2":

    Core (overview page)                 Supporting (drill-down pages)
    1. Inventory Turnover (annualized)   7. Forecast Bias
    2. Days of Supply (period view)      8. Net Revenue
    3. Stockout Rate                     9. Demand Variability (median CV)
    4. Overstock Rate                   10. Promotion Uplift
    5. Forecast Accuracy (WAPE)
    6. Inventory Value on Hand

It also scores Inventory Health Status (Green / Amber / Red) per store-product
over the selected period, plus one overall status on the totals, using the
cut-offs in config/pipeline.yaml -> health (confirmed by the supply chain SME).

Every KPI function takes a (filtered) fact DataFrame, so the same code gives the
numbers for any dashboard selection. Use filter_fact() to slice the data.

Outputs (paths in config/pipeline.yaml -> outputs):
    kpi_summary.csv            one row per KPI: tier, name, value, unit (all data)
    health_status_by_item.csv  one row per store-product with rates + status
    kpi_report.json            KPI values, overall status, status distribution, Red items

Usage (from project root):
    python src/kpis.py --config config/pipeline.yaml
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

SP = ["store_id", "product_id"]  # store-product key


def load_config(path: str | Path) -> dict:
    """Load the YAML pipeline config."""
    with open(path, "r", encoding="utf-8") as f:
        return yaml.safe_load(f)


def load_fact(path: str | Path) -> pd.DataFrame:
    """Read the fact table with correct types for dates and boolean flags."""
    fact = pd.read_csv(path, parse_dates=["date"])
    for col in ["is_stockout_day", "is_overstock", "is_low_stock", "is_no_demand"]:
        fact[col] = fact[col].astype(bool)
    return fact


# --------------------------------------------------------------------------- #
# Filtering - mirrors the dashboard filters
# --------------------------------------------------------------------------- #
def filter_fact(fact: pd.DataFrame, stores=None, products=None, category_ids=None,
                region_ids=None, start=None, end=None) -> pd.DataFrame:
    """Return the rows matching every filter given. None means 'no filter'."""
    mask = pd.Series(True, index=fact.index)
    if stores is not None:
        mask &= fact["store_id"].isin(stores)
    if products is not None:
        mask &= fact["product_id"].isin(products)
    if category_ids is not None:
        mask &= fact["category_id"].isin(category_ids)
    if region_ids is not None:
        mask &= fact["region_id"].isin(region_ids)
    if start is not None:
        mask &= fact["date"] >= pd.Timestamp(start)
    if end is not None:
        mask &= fact["date"] <= pd.Timestamp(end)
    return fact[mask]


def _safe_div(num: float, den: float) -> float:
    """Division that returns NaN instead of raising when the denominator is 0."""
    return float(num) / float(den) if den else float("nan")


# --------------------------------------------------------------------------- #
# Core KPIs
# --------------------------------------------------------------------------- #
def inventory_turnover(fact: pd.DataFrame) -> float:
    """Total units sold / average daily total inventory, annualized (x 365 / days)."""
    days = fact["date"].nunique()
    avg_daily_inventory = fact.groupby("date")["inventory_level"].sum().mean()
    return _safe_div(fact["units_sold"].sum(), avg_daily_inventory) * _safe_div(365, days)


def days_of_supply(fact: pd.DataFrame) -> float:
    """Period view: average inventory level / average daily units sold."""
    return _safe_div(fact["inventory_level"].mean(), fact["units_sold"].mean())


def stockout_rate(fact: pd.DataFrame) -> float:
    """Sold-out days / total store-product days, in %."""
    return _safe_div(fact["is_stockout_day"].sum(), len(fact)) * 100


def overstock_rate(fact: pd.DataFrame) -> float:
    """Overstock days / days with a valid daily days_of_supply, in %."""
    return _safe_div(fact["is_overstock"].sum(), fact["days_of_supply"].notna().sum()) * 100


def forecast_wape(fact: pd.DataFrame) -> float:
    """Sum |forecast - sold| / total sold, in %."""
    return _safe_div(fact["forecast_abs_error"].sum(), fact["units_sold"].sum()) * 100


def inventory_value_on_hand(fact: pd.DataFrame) -> float:
    """Average over days of the total (inventory_level x price)."""
    return float(fact.groupby("date")["inventory_value"].sum().mean())


# --------------------------------------------------------------------------- #
# Supporting KPIs
# --------------------------------------------------------------------------- #
def forecast_bias(fact: pd.DataFrame) -> float:
    """Sum (forecast - sold) / total sold, in %. Positive = forecasts run high."""
    return _safe_div(fact["forecast_error"].sum(), fact["units_sold"].sum()) * 100


def net_revenue(fact: pd.DataFrame) -> float:
    """Sum of units_sold x price x (1 - discount/100) - precomputed in the fact table."""
    return float(fact["net_revenue"].sum())


def demand_variability(fact: pd.DataFrame) -> float:
    """Median across store-products of CV = std / mean of daily units sold."""
    g = fact.groupby(SP)["units_sold"]
    cv = g.std() / g.mean()
    return float(cv.median())


def promotion_uplift(fact: pd.DataFrame) -> float:
    """Average units sold on promo days / on non-promo days - 1, in %."""
    means = fact.groupby("holiday_promotion")["units_sold"].mean()
    if 0 not in means or 1 not in means:
        return float("nan")  # selection has no promo days or no non-promo days
    return (means[1] / means[0] - 1) * 100


# (tier, KPI name, function, unit) - order matches the KPI doc
KPI_REGISTRY = [
    ("Core", "Inventory Turnover", inventory_turnover, "turns/year"),
    ("Core", "Days of Supply", days_of_supply, "days"),
    ("Core", "Stockout Rate", stockout_rate, "%"),
    ("Core", "Overstock Rate", overstock_rate, "%"),
    ("Core", "Forecast Accuracy (WAPE)", forecast_wape, "% error"),
    ("Core", "Inventory Value on Hand", inventory_value_on_hand, "$/day"),
    ("Supporting", "Forecast Bias", forecast_bias, "%"),
    ("Supporting", "Net Revenue", net_revenue, "$"),
    ("Supporting", "Demand Variability (CV)", demand_variability, "ratio"),
    ("Supporting", "Promotion Uplift", promotion_uplift, "%"),
]


def kpi_summary(fact: pd.DataFrame) -> pd.DataFrame:
    """All 10 KPIs for the given selection as a tidy table."""
    rows = [{"tier": tier, "kpi": name, "value": round(func(fact), 4), "unit": unit}
            for tier, name, func, unit in KPI_REGISTRY]
    return pd.DataFrame(rows)


# --------------------------------------------------------------------------- #
# Inventory Health Status (per store-product + overall)
# --------------------------------------------------------------------------- #
def classify_health(stockout_pct, overstock_pct, health: dict) -> np.ndarray:
    """
    Apply the Green / Amber / Red rule (confirmed by the supply chain SME).
      Red   : stockout > amber limit OR overstock > amber limit   (above 2x)
      Amber : stockout > green limit OR overstock > green limit
      Green : otherwise (both rates within their green limits)
    A missing overstock rate (no valid days_of_supply) is judged on stockout only.
    Accepts scalars or Series.
    """
    stockout = pd.Series(stockout_pct, dtype=float)
    over = pd.Series(overstock_pct, dtype=float).fillna(0)
    red = (stockout > health["amber_max_stockout_pct"]) | (over > health["amber_max_overstock_pct"])
    amber = (stockout > health["green_max_stockout_pct"]) | (over > health["green_max_overstock_pct"])
    return np.select([red, amber], ["Red", "Amber"], default="Green")


def health_status_by_item(fact: pd.DataFrame, health: dict) -> pd.DataFrame:
    """One row per store-product for the selected period: day counts, rates and status."""
    df = fact.assign(dos_valid=fact["days_of_supply"].notna())
    g = df.groupby(SP)
    out = pd.DataFrame({
        "days": g.size(),
        "stockout_days": g["is_stockout_day"].sum(),
        "overstock_days": g["is_overstock"].sum(),
        "low_stock_days": g["is_low_stock"].sum(),
        "valid_dos_days": g["dos_valid"].sum(),
    }).reset_index()
    out["stockout_rate_pct"] = (out["stockout_days"] / out["days"] * 100).round(3)
    out["overstock_rate_pct"] = (out["overstock_days"] / out["valid_dos_days"].replace(0, np.nan) * 100).round(3)
    out["health_status"] = classify_health(out["stockout_rate_pct"], out["overstock_rate_pct"], health)
    return out


def overall_health_status(fact: pd.DataFrame, health: dict) -> str:
    """Single status for the whole selection, from the total stockout and overstock rates."""
    return str(classify_health(stockout_rate(fact), overstock_rate(fact), health)[0])


def health_distribution(health_df: pd.DataFrame) -> dict:
    """Share of store-products in each status, in %."""
    shares = health_df["health_status"].value_counts(normalize=True) * 100
    return {s: round(float(shares.get(s, 0.0)), 2) for s in ["Green", "Amber", "Red"]}


# --------------------------------------------------------------------------- #
# Orchestration
# --------------------------------------------------------------------------- #
def run(config_path: str | Path) -> tuple[pd.DataFrame, pd.DataFrame]:
    """Calculate KPIs and health status on all data; write CSVs and a JSON report."""
    cfg = load_config(config_path)
    root = Path(config_path).resolve().parent.parent
    fact = load_fact(root / cfg["paths"]["fact_file"])

    summary = kpi_summary(fact)
    health_df = health_status_by_item(fact, cfg["health"])

    out = {k: root / v for k, v in cfg["outputs"].items()}
    summary.to_csv(out["kpi_summary_file"], index=False)
    health_df.to_csv(out["health_status_file"], index=False)
    report = {
        "rows": len(fact),
        "kpis": {r.kpi: r.value for r in summary.itertuples()},
        "overall_health_status": overall_health_status(fact, cfg["health"]),
        "health_status_pct_of_items": health_distribution(health_df),
        "red_items": health_df.loc[health_df["health_status"] == "Red", SP]
                              .apply(lambda r: f"{r.store_id}-{r.product_id}", axis=1).tolist(),
    }
    with open(out["kpi_report"], "w", encoding="utf-8") as f:
        json.dump(report, f, indent=2)

    for r in summary.itertuples():
        logger.info("%-11s %-26s %14s %s", r.tier, r.kpi, f"{r.value:,.2f}", r.unit)
    logger.info("Overall health status: %s", report["overall_health_status"])
    logger.info("Health status (%% of store-products): %s", report["health_status_pct_of_items"])
    logger.info("Red items: %s", report["red_items"])
    return summary, health_df


if __name__ == "__main__":
    logging.basicConfig(level=logging.INFO, format="%(asctime)s %(levelname)s %(message)s")
    parser = argparse.ArgumentParser(description="Calculate inventory KPIs and health status.")
    parser.add_argument("--config", default="config/pipeline.yaml", help="Path to pipeline config")
    run(parser.parse_args().config)
