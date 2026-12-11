"""
Data reconciliation tests: the data the dashboard reads vs the source CSV.

Every expected value is recalculated here directly from data/raw/retail_store_inventory.csv,
independently of the pipeline code (src/), applying only the documented cleaning rules:
  - keep dates 2022-01-01 to 2023-12-31 (drops the partial 2024-01-01 day)
  - negative Demand Forecast counts as 0
It is then compared with the files Tableau connects to (data/processed/).

Run from the project root (after running the pipeline):
    python -m pytest tests/test_data_reconciliation.py -v
"""

from pathlib import Path

import numpy as np
import pandas as pd
import pytest

ROOT = Path(__file__).resolve().parent.parent
RAW = ROOT / "data" / "raw" / "retail_store_inventory.csv"
PROC = ROOT / "data" / "processed"
FACT = PROC / "fact_inventory_daily.csv"

pytestmark = pytest.mark.skipif(not (RAW.exists() and FACT.exists()),
                                reason="Needs data/raw CSV and pipeline outputs in data/processed")

KEY = ["date", "store_id", "product_id"]
OVERSTOCK, LOW = 4.0, 0.5           # default thresholds (dashboard parameters / config)
GREEN_SO, GREEN_OV = 0.01, 0.03     # SME health limits; Red = 2x


# ---------------------------------------------------------------- independent reference
@pytest.fixture(scope="module")
def ref():
    """Source rows with every derived value recalculated from scratch."""
    raw = pd.read_csv(RAW, parse_dates=["Date"])
    raw = raw.rename(columns={"Date": "date", "Store ID": "store_id", "Product ID": "product_id",
                              "Category": "category", "Region": "region", "Inventory Level": "inv",
                              "Units Sold": "sold", "Units Ordered": "ordered", "Demand Forecast": "fcst",
                              "Price": "price", "Discount": "disc", "Holiday/Promotion": "promo"})
    raw = raw.sort_values(["store_id", "product_id", "date"])
    ads = raw.groupby(["store_id", "product_id"])["sold"].transform(
        lambda s: s.rolling(30, min_periods=7).mean())
    raw["dos"] = raw["inv"] / ads.where(ads > 0)
    df = raw[(raw["date"] >= "2022-01-01") & (raw["date"] <= "2023-12-31")].copy()
    df["fcst"] = df["fcst"].clip(lower=0)
    df["stockout"] = df["sold"] >= df["inv"]
    df["overstock"] = df["dos"] > OVERSTOCK
    df["low"] = df["dos"] < LOW
    df["inv_value"] = df["inv"] * df["price"]
    df["net_rev"] = df["sold"] * df["price"] * (1 - df["disc"] / 100)
    df["err"] = df["fcst"] - df["sold"]
    return df.reset_index(drop=True)


@pytest.fixture(scope="module")
def fact():
    f = pd.read_csv(FACT, parse_dates=["date"])
    cat = pd.read_csv(PROC / "dim_category.csv")
    reg = pd.read_csv(PROC / "dim_region.csv")
    return f.merge(cat, on="category_id", how="left").merge(reg, on="region_id", how="left")


@pytest.fixture(scope="module")
def joined(ref, fact):
    return ref.merge(fact, on=KEY, how="outer", suffixes=("_ref", ""), indicator=True)


def kpis(d):
    days = d["date"].nunique()
    promo = d.groupby("promo")["sold"].mean()
    return {
        "Inventory Turnover": d["sold"].sum() * 365 / d["inv"].sum(),
        "Days of Supply": d["inv"].sum() / d["sold"].sum(),
        "Stockout Rate": d["stockout"].mean() * 100,
        "Overstock Rate": d["overstock"].sum() / d["dos"].notna().sum() * 100,
        "Forecast Accuracy (WAPE)": d["err"].abs().sum() / d["sold"].sum() * 100,
        "Inventory Value on Hand": d["inv_value"].sum() / days,
        "Forecast Bias": d["err"].sum() / d["sold"].sum() * 100,
        "Net Revenue": d["net_rev"].sum(),
        "Promotion Uplift": (promo[1] / promo[0] - 1) * 100,
    }


def item_health(d):
    g = d.groupby(["store_id", "product_id"])
    so = g["stockout"].mean()
    ov = g["overstock"].sum() / g["dos"].count()
    red = (so > 2 * GREEN_SO) | (ov > 2 * GREEN_OV)
    amber = ((so > GREEN_SO) | (ov > GREEN_OV)) & ~red
    status = np.select([red, amber], ["Red", "Amber"], "Green")
    return pd.DataFrame({"so": so, "ov": ov, "status": status})


# ---------------------------------------------------------------- 1. Row-level completeness
def test_row_counts(ref, fact):
    assert len(ref) == 73_000, "Source after cleaning should have 73,000 rows"
    assert len(fact) == len(ref)


def test_every_source_row_present_once(joined):
    assert (joined["_merge"] == "both").all(), joined["_merge"].value_counts().to_dict()
    assert not joined.duplicated(KEY).any()


def test_dropped_rows_are_only_2024_01_01():
    raw = pd.read_csv(RAW, parse_dates=["Date"])
    dropped = raw[raw["Date"] > "2023-12-31"]
    assert len(raw) - len(dropped) == 73_000 and set(dropped["Date"].dt.date.astype(str)) == {"2024-01-01"}


# ---------------------------------------------------------------- 2. Row-level values
@pytest.mark.parametrize("ref_col,fact_col", [("inv", "inventory_level"), ("sold", "units_sold"),
                                              ("ordered", "units_ordered"), ("price", "price"),
                                              ("disc", "discount"), ("promo", "holiday_promotion")])
def test_source_values_unchanged(joined, ref_col, fact_col):
    assert np.allclose(joined[ref_col], joined[fact_col]), f"{fact_col} differs from source"


def test_category_and_region_match_source(joined):
    assert (joined["category_ref"] == joined["category"]).all()
    assert (joined["region_ref"] == joined["region"]).all()


def test_forecast_cleaned(joined):
    assert np.allclose(joined["fcst"], joined["demand_forecast"])
    assert (joined["demand_forecast"] >= 0).all()


def test_days_of_supply(joined):
    assert (joined["dos"].isna() == joined["days_of_supply"].isna()).all(), "Blank days-of-supply rows differ"
    m = joined["dos"].notna()
    assert np.allclose(joined.loc[m, "dos"], joined.loc[m, "days_of_supply"], atol=1e-3)


@pytest.mark.parametrize("ref_col,fact_col", [("stockout", "is_stockout_day"), ("overstock", "is_overstock"),
                                              ("low", "is_low_stock")])
def test_flags(joined, ref_col, fact_col):
    assert (joined[ref_col].astype(bool) == joined[fact_col].astype(bool)).all(), f"{fact_col} differs"


def test_stock_status(joined):
    expected = np.select([joined["dos"].isna(), joined["low"], joined["overstock"]],
                         ["Unknown", "Low", "Overstock"], "Healthy")
    assert (expected == joined["stock_status"]).all()


@pytest.mark.parametrize("ref_col,fact_col", [("inv_value", "inventory_value"), ("net_rev", "net_revenue"),
                                              ("err", "forecast_error")])
def test_derived_values(joined, ref_col, fact_col):
    assert np.allclose(joined[ref_col], joined[fact_col], atol=0.01), f"{fact_col} differs"


# ---------------------------------------------------------------- 3. KPI totals (dashboard cards)
SCENARIOS = {
    "all": lambda d: d,
    "store S001": lambda d: d[d["store_id"] == "S001"],
    "category Toys": lambda d: d[d["category"] == "Toys"],
    "Q1 2023": lambda d: d[(d["date"] >= "2023-01-01") & (d["date"] <= "2023-03-31")],
    "S003 + Electronics + 2023": lambda d: d[(d["store_id"] == "S003") & (d["category"] == "Electronics")
                                             & (d["date"] >= "2023-01-01")],
}


@pytest.mark.parametrize("scenario", SCENARIOS)
def test_kpis_from_dashboard_data_match_source(ref, fact, scenario):
    """KPIs computed on the dashboard's data (fact table) equal KPIs computed on the source."""
    pick = SCENARIOS[scenario]
    f = pick(fact).rename(columns={"inventory_level": "inv", "units_sold": "sold", "holiday_promotion": "promo",
                                   "is_stockout_day": "stockout", "is_overstock": "overstock",
                                   "days_of_supply": "dos", "inventory_value": "inv_value",
                                   "net_revenue": "net_rev", "forecast_error": "err"})
    expected, actual = kpis(pick(ref)), kpis(f)
    for k in expected:
        assert actual[k] == pytest.approx(expected[k], rel=1e-6, abs=1e-9), f"{scenario}: {k}"


def test_kpi_summary_file(ref):
    """kpi_summary.csv (pipeline output) agrees with the source."""
    s = pd.read_csv(PROC / "kpi_summary.csv").set_index("kpi")["value"]
    exp = kpis(ref)
    for k, v in exp.items():
        assert s[k] == pytest.approx(v, rel=1e-4, abs=1e-4), k  # file stores 4 decimals
    cv = ref.groupby(["store_id", "product_id"])["sold"].agg(lambda x: x.std() / x.mean()).median()
    assert s["Demand Variability (CV)"] == pytest.approx(cv, rel=1e-4, abs=1e-4)


def test_headline_values(ref):
    """The agreed baselines (KPI doc v2) at dashboard display precision."""
    k = kpis(ref)
    assert round(k["Inventory Turnover"], 1) == 181.5
    assert round(k["Days of Supply"], 2) == 2.01
    assert round(k["Stockout Rate"], 2) == 0.51
    assert round(k["Overstock Rate"], 2) == 2.53
    assert round(k["Forecast Accuracy (WAPE)"], 2) == 6.09
    assert round(k["Inventory Value on Hand"] / 1e6, 2) == 1.52
    assert round(k["Forecast Bias"], 2) == 3.71
    assert round(k["Net Revenue"] / 1e6, 1) == 494.3
    assert round(k["Promotion Uplift"], 2) == -0.04


# ---------------------------------------------------------------- 4. Item health
def test_health_file_matches_source(ref):
    exp = item_health(ref)
    got = pd.read_csv(PROC / "health_status_by_item.csv").set_index(["store_id", "product_id"])
    assert len(got) == 100
    assert (got["health_status"] == exp.loc[got.index, "status"]).all()
    assert np.allclose(got["stockout_rate_pct"], exp.loc[got.index, "so"] * 100, atol=1e-3)
    assert np.allclose(got["overstock_rate_pct"], exp.loc[got.index, "ov"] * 100, atol=1e-3)


@pytest.mark.parametrize("scenario,expected", [
    ("all", {"Green": 65, "Amber": 33, "Red": 2}),
    ("store S001", {"Green": 12, "Amber": 7, "Red": 1}),
    ("category Toys", {"Green": 53, "Amber": 43, "Red": 4}),
    ("Q1 2023", {"Green": 53, "Amber": 30, "Red": 17}),
])
def test_health_counts_by_scenario(ref, scenario, expected):
    """Counts the dashboard's health bar must show for each filter scenario."""
    counts = pd.Series(item_health(SCENARIOS[scenario](ref))["status"]).value_counts().to_dict()
    assert {k: counts.get(k, 0) for k in expected} == expected


def test_red_items(ref):
    h = item_health(ref)
    assert set(h[h["status"] == "Red"].index) == {("S001", "P0002"), ("S003", "P0003")}
