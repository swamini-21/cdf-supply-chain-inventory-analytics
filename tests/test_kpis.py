"""Unit tests for src/kpis.py: hand-calculated cases + baselines from KPI doc v2."""

from pathlib import Path

import numpy as np
import pandas as pd
import pytest

import kpis

ROOT = Path(__file__).resolve().parent.parent


def fact_rows(**cols):
    """Minimal fact table: 2 days x 1 store-product unless columns say otherwise."""
    base = {
        "date": pd.to_datetime(["2022-01-01", "2022-01-02"]),
        "store_id": "S001", "product_id": "P0001", "category_id": 1, "region_id": 1,
        "inventory_level": [100, 300], "units_sold": [10, 30],
        "is_stockout_day": [False, False], "is_overstock": [False, False],
        "is_low_stock": [False, False], "is_no_demand": [False, False],
        "days_of_supply": [2.0, 3.0], "forecast_error": [2.0, -1.0],
        "forecast_abs_error": [2.0, 1.0], "inventory_value": [1000.0, 3000.0],
        "net_revenue": [80.0, 240.0], "holiday_promotion": [0, 1],
    }
    base.update(cols)
    return pd.DataFrame(base)


# ---- core KPIs ------------------------------------------------------------ #
def test_turnover():
    # 40 sold / avg daily inventory 200 = 0.2 over 2 days -> x 365/2 = 36.5
    assert kpis.inventory_turnover(fact_rows()) == pytest.approx(36.5)


def test_days_of_supply_period_view():
    assert kpis.days_of_supply(fact_rows()) == pytest.approx(200 / 20)


def test_stockout_and_overstock_rates():
    f = fact_rows(is_stockout_day=[True, False], is_overstock=[True, False],
                  days_of_supply=[5.0, np.nan])
    assert kpis.stockout_rate(f) == pytest.approx(50.0)    # 1 of 2 days
    assert kpis.overstock_rate(f) == pytest.approx(100.0)  # 1 of 1 valid DoS day


def test_forecast_kpis():
    f = fact_rows()
    assert kpis.forecast_wape(f) == pytest.approx(3 / 40 * 100)  # (2 + 1) / 40
    assert kpis.forecast_bias(f) == pytest.approx(1 / 40 * 100)  # (2 - 1) / 40


def test_inventory_value_and_revenue():
    f = fact_rows()
    assert kpis.inventory_value_on_hand(f) == pytest.approx(2000.0)  # mean of 1000, 3000
    assert kpis.net_revenue(f) == pytest.approx(320.0)


# ---- supporting KPIs ------------------------------------------------------ #
def test_demand_variability():
    f = fact_rows(units_sold=[10, 30])
    assert kpis.demand_variability(f) == pytest.approx(pd.Series([10, 30]).std() / 20)


def test_promotion_uplift():
    f = fact_rows(units_sold=[10, 30], holiday_promotion=[0, 1])
    assert kpis.promotion_uplift(f) == pytest.approx(200.0)  # 30 / 10 - 1
    assert np.isnan(kpis.promotion_uplift(fact_rows(holiday_promotion=[0, 0])))


def test_zero_denominator_returns_nan():
    f = fact_rows(units_sold=[0, 0])
    assert np.isnan(kpis.days_of_supply(f))


# ---- filters -------------------------------------------------------------- #
def test_filter_fact():
    f = pd.concat([fact_rows(), fact_rows(store_id="S002")], ignore_index=True)
    assert len(kpis.filter_fact(f, stores=["S002"])) == 2
    assert len(kpis.filter_fact(f, start="2022-01-02")) == 2
    assert len(kpis.filter_fact(f, stores=["S001"], end="2022-01-01")) == 1


# ---- health status (SME-confirmed rule) ---------------------------------- #
HEALTH = {"green_max_stockout_pct": 1.0, "amber_max_stockout_pct": 2.0,
          "green_max_overstock_pct": 3.0, "amber_max_overstock_pct": 6.0}


def test_classify_health_boundaries():
    # Limits are inclusive: exactly 1% / 3% is Green, exactly 2% / 6% is Amber
    stockout = pd.Series([1.0, 1.1, 2.0, 2.1, 0.0, 0.0, 0.0, 0.0])
    over = pd.Series([3.0, 0.0, 0.0, 0.0, 3.1, 6.0, 6.1, 0.0])
    assert list(kpis.classify_health(stockout, over, HEALTH)) == \
        ["Green", "Amber", "Amber", "Red", "Amber", "Amber", "Red", "Green"]


def test_classify_health_missing_overstock():
    # No valid DoS days -> judged on stockout only
    assert list(kpis.classify_health(pd.Series([0.5]), pd.Series([np.nan]), HEALTH)) == ["Green"]


def _item_rows(store, product, stockout_days, overstock_days, n=100):
    return pd.DataFrame({
        "date": pd.date_range("2022-01-01", periods=n, freq="D"),
        "store_id": store, "product_id": product,
        "is_stockout_day": [True] * stockout_days + [False] * (n - stockout_days),
        "is_overstock": [True] * overstock_days + [False] * (n - overstock_days),
        "is_low_stock": False, "days_of_supply": 2.0,
    })


def test_health_status_by_item():
    f = pd.concat([
        _item_rows("S001", "P0001", stockout_days=1, overstock_days=3),  # 1% / 3%  -> Green
        _item_rows("S001", "P0002", stockout_days=0, overstock_days=5),  # 0% / 5%  -> Amber
        _item_rows("S002", "P0001", stockout_days=3, overstock_days=0),  # 3% / 0%  -> Red
    ], ignore_index=True)
    out = kpis.health_status_by_item(f, HEALTH).set_index(["store_id", "product_id"])
    assert out.loc[("S001", "P0001"), "health_status"] == "Green"
    assert out.loc[("S001", "P0002"), "health_status"] == "Amber"
    assert out.loc[("S002", "P0001"), "health_status"] == "Red"
    assert out.loc[("S002", "P0001"), "stockout_rate_pct"] == pytest.approx(3.0)


def test_overall_health_status():
    # Totals: 4 stockout days / 300 = 1.33% -> Amber
    f = pd.concat([_item_rows("S001", "P0001", 1, 0), _item_rows("S001", "P0002", 3, 0),
                   _item_rows("S002", "P0001", 0, 0)], ignore_index=True)
    assert kpis.overall_health_status(f, HEALTH) == "Amber"


# ---- baselines on the real data (KPI doc v2) ------------------------------ #
FACT_FILE = ROOT / "data" / "processed" / "fact_inventory_daily.csv"


@pytest.mark.skipif(not FACT_FILE.exists(), reason="Run the pipeline first to create the fact table")
def test_baselines_match_kpi_doc():
    s = kpis.kpi_summary(kpis.load_fact(FACT_FILE)).set_index("kpi")["value"]
    expected = {
        "Inventory Turnover": (181.5, 0.05),
        "Days of Supply": (2.01, 0.005),
        "Stockout Rate": (0.51, 0.005),
        "Overstock Rate": (2.53, 0.005),
        "Forecast Accuracy (WAPE)": (6.09, 0.005),
        "Inventory Value on Hand": (1.52e6, 5e3),
        "Forecast Bias": (3.71, 0.005),
        "Net Revenue": (494.3e6, 0.05e6),
        "Demand Variability (CV)": (0.80, 0.005),
        "Promotion Uplift": (-0.04, 0.005),
    }
    for kpi, (value, tol) in expected.items():
        assert s[kpi] == pytest.approx(value, abs=tol), kpi


@pytest.mark.skipif(not FACT_FILE.exists(), reason="Run the pipeline first to create the fact table")
def test_health_baseline_matches_sme():
    fact = kpis.load_fact(FACT_FILE)
    items = kpis.health_status_by_item(fact, HEALTH)
    assert items["health_status"].value_counts().to_dict() == {"Green": 65, "Amber": 33, "Red": 2}
    red = set(items.loc[items["health_status"] == "Red", ["store_id", "product_id"]].itertuples(index=False))
    assert red == {("S001", "P0002"), ("S003", "P0003")}
    assert kpis.overall_health_status(fact, HEALTH) == "Green"
