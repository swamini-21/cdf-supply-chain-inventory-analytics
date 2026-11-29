"""Unit tests for src/clean.py."""

import pandas as pd
import pytest

from clean import clean, standardise_columns, to_snake_case


def test_snake_case():
    assert to_snake_case("Holiday/Promotion") == "holiday_promotion"
    assert to_snake_case("Store ID") == "store_id"


def test_missing_column_raises(raw_df):
    with pytest.raises(ValueError, match="missing expected columns"):
        standardise_columns(raw_df.drop(columns=["Price"]), {})


def test_row_counts(raw_df, cfg):
    df, report = clean(raw_df, cfg)
    # 11 in: -1 duplicate, -1 missing units_sold, -1 bad date, -1 bad price, -1 out of range = 6 out
    assert report["rows_in"] == 11
    assert len(df) == report["rows_out"] == 6


def test_types(raw_df, cfg):
    df, _ = clean(raw_df, cfg)
    assert pd.api.types.is_datetime64_any_dtype(df["date"])
    assert pd.api.types.is_integer_dtype(df["units_sold"])
    assert pd.api.types.is_float_dtype(df["price"])


def test_no_missing_in_required(raw_df, cfg):
    df, _ = clean(raw_df, cfg)
    assert df[cfg["cleaning"]["required_columns"]].notna().all().all()
    assert df["units_ordered"].notna().all()  # optional column filled with 0


def test_ids_normalised(raw_df, cfg):
    df, _ = clean(raw_df, cfg)
    assert set(df["store_id"]) == {"S001"}


def test_no_duplicates_at_grain(raw_df, cfg):
    df, _ = clean(raw_df, cfg)
    assert not df.duplicated(subset=cfg["cleaning"]["grain"]).any()


def test_inconsistencies_fixed(raw_df, cfg):
    df, report = clean(raw_df, cfg)
    assert (df["demand_forecast"] >= 0).all()
    assert df["discount"].between(0, 100).all()
    assert (df["price"] > 0).all()
    assert df["date"].max() <= pd.Timestamp(cfg["cleaning"]["date_end"])
    assert df["qa_sold_exceeds_inventory"].sum() == 1
    assert report["inconsistency_fixes"]["negative_forecast_clipped"] == 1
