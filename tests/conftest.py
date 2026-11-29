"""Shared pytest fixtures: config and a small hand-built raw dataset with known problems."""

import sys
from pathlib import Path

import pandas as pd
import pytest

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT / "src"))  # make clean.py / transform.py importable

from clean import load_config  # noqa: E402


@pytest.fixture
def cfg():
    return load_config(ROOT / "config" / "pipeline.yaml")


def raw_row(**overrides):
    """One raw row with the original CSV column names; override any field."""
    row = {
        "Date": "2022-01-01", "Store ID": "S001", "Product ID": "P0001",
        "Category": "Groceries", "Region": "North", "Inventory Level": 200,
        "Units Sold": 100, "Units Ordered": 50, "Demand Forecast": 110.0,
        "Price": 20.0, "Discount": 10, "Weather Condition": "Sunny",
        "Holiday/Promotion": 0, "Competitor Pricing": 21.0, "Seasonality": "Winter",
    }
    row.update(overrides)
    return row


@pytest.fixture
def raw_df():
    """Raw data containing one example of each issue clean.py must handle."""
    return pd.DataFrame([
        raw_row(),                                                     # valid
        raw_row(),                                                     # exact duplicate -> removed
        raw_row(**{"Date": "2022-01-02", "Store ID": " s001 "}),       # messy ID -> 'S001'
        raw_row(**{"Date": "2022-01-03", "Demand Forecast": -5.0}),    # negative forecast -> 0
        raw_row(**{"Date": "2022-01-04", "Units Sold": None}),         # missing required -> dropped
        raw_row(**{"Date": "2022-01-05", "Units Ordered": None}),      # missing optional -> 0
        raw_row(**{"Date": "2022-01-06", "Price": -1.0}),              # invalid price -> dropped
        raw_row(**{"Date": "2022-01-07", "Discount": 150}),            # discount -> clipped to 100
        raw_row(**{"Date": "2022-01-08", "Units Sold": 250}),          # sold > inventory -> flagged
        raw_row(**{"Date": "2024-01-01"}),                             # outside date range -> dropped
        raw_row(**{"Date": "not a date"}),                             # unparseable date -> dropped
    ])
