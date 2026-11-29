"""Unit tests for src/transform.py, checked against hand-calculated values."""

import pandas as pd
import pytest

from transform import add_kpi_columns, build_lookup, transform


def clean_rows(sold, inventory, start="2022-01-01", store="S001", product="P0001"):
    """Build clean-format rows for one store-product with given daily sales and inventory."""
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


@pytest.fixture
def kpi(cfg):
    return cfg["kpi"]


def test_ads_warmup_and_value(kpi):
    df = add_kpi_columns(clean_rows(sold=[10] * 10, inventory=[50] * 10), kpi)
    # First 6 days are warm-up (min 7 observations) -> null
    assert df["avg_daily_sales_30d"].iloc[:6].isna().all()
    assert df["avg_daily_sales_30d"].iloc[6] == 10
    assert df["days_of_supply"].iloc[6] == 5  # 50 / 10


def test_overstock_and_low_stock_flags(kpi):
    # ADS = 10 from day 7. Day 7 inventory 50 -> DoS 5 (> 4 overstock); day 8 inventory 4 -> DoS 0.4 (< 0.5 low)
    inv = [50] * 7 + [4] + [20] * 2
    df = add_kpi_columns(clean_rows(sold=[10] * 10, inventory=inv), kpi)
    assert df["is_overstock"].iloc[6]
    assert df["is_low_stock"].iloc[7]
    assert not df["is_overstock"].iloc[:6].any()  # null DoS never flagged


def test_stock_status(kpi):
    # ADS = 10 from day 7: DoS 5 -> Overstock, 0.4 -> Low, 2 -> Healthy; first 6 days -> Unknown
    inv = [50] * 7 + [4] + [20] * 2
    df = add_kpi_columns(clean_rows(sold=[10] * 10, inventory=inv), kpi)
    assert df["stock_status"].iloc[:6].eq("Unknown").all()
    assert df["stock_status"].iloc[6:9].tolist() == ["Overstock", "Low", "Healthy"]


def test_stockout_day(kpi):
    df = add_kpi_columns(clean_rows(sold=[10, 20, 5], inventory=[10, 15, 50]), kpi)
    assert df["is_stockout_day"].tolist() == [True, True, False]


def test_no_demand_guard(kpi):
    df = add_kpi_columns(clean_rows(sold=[0] * 8, inventory=[50] * 8), kpi)
    assert df["is_no_demand"].iloc[7]
    assert pd.isna(df["days_of_supply"].iloc[7])  # no divide-by-zero


def test_value_columns(kpi):
    df = add_kpi_columns(clean_rows(sold=[10], inventory=[50]), kpi)
    assert df["inventory_value"].iloc[0] == 500.0           # 50 x 10
    assert df["net_revenue"].iloc[0] == 80.0                # 10 x 10 x (1 - 0.20)
    assert df["forecast_error"].iloc[0] == 2                # 12 - 10 (over-forecast)


def test_lookup_ids():
    lk = build_lookup(pd.DataFrame({"region": ["West", "East", "West"]}), "region", "region_id")
    assert lk.to_dict("list") == {"region_id": [1, 2], "region": ["East", "West"]}


def test_transform_end_to_end(cfg):
    clean_df = pd.concat([
        clean_rows(sold=[10] * 10, inventory=[50] * 10),
        clean_rows(sold=[5] * 10, inventory=[30] * 10, store="S002"),
    ])
    fact, dims, report = transform(clean_df, cfg)
    assert len(fact) == 20
    assert fact["category_id"].notna().all() and fact["region_id"].notna().all()
    assert len(dims["dim_date"]) == 10
    assert len(dims["dim_store"]) == 2
    assert report["days_of_supply_null_rows"] == 12  # 6 warm-up rows x 2 store-products
