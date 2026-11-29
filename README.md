# Supply Chain Inventory Analytics Dashboard — Data Preparation

Python pipeline that cleans the raw retail inventory dataset and transforms it into KPI-ready,
star-schema style tables for analysis and the dashboard. Part of the Community Dreams Foundation
Supply Chain Inventory Analytics Dashboard project (Task 2: data cleaning and transformation).

## Dataset

`retail_store_inventory.csv` — synthetic daily retail inventory data: 73,100 rows, 5 stores × 20 products,
2022-01-01 to 2024-01-01. Fields: date, store, product, category, region, inventory level, units sold,
units ordered, demand forecast, price, discount, weather, holiday/promotion flag, competitor pricing, seasonality.

## Project structure

```
inventory-analytics/
├── config/
│   └── pipeline.yaml          # file paths, cleaning rules, KPI thresholds
├── data/
│   ├── raw/                   # source CSV (not modified)
│   └── processed/             # pipeline outputs
├── docs/
│   └── tableau_setup.md       # Tableau install, data connection, conventions
├── src/
│   ├── clean.py               # step 1: cleaning
│   ├── transform.py           # step 2: transformation
│   ├── kpis.py                # step 3: KPIs + health status
│   └── run_pipeline.py        # runs all three steps
├── tests/
│   ├── conftest.py            # shared fixtures (sample raw data with known issues)
│   ├── test_clean.py
│   ├── test_kpis.py
│   └── test_transform.py
├── tableau/
│   ├── workbooks/             # .twbx workbooks
│   └── assets/                # images, screenshots
└── requirements.txt
```

## Tableau

Dashboards are built in Tableau Desktop Public Edition and published to Tableau Public.
See [docs/tableau_setup.md](docs/tableau_setup.md) for installation, data connection and workbook conventions.

## Setup

Requires Python 3.10+ (developed on 3.12).

```powershell
# Windows (PowerShell)
python -m venv .venv
.venv\Scripts\Activate.ps1
pip install -r requirements.txt
```

```bash
# macOS / Linux
python3 -m venv .venv
source .venv/bin/activate
pip install -r requirements.txt
```

Place `retail_store_inventory.csv` in `data/raw/`.

## Running

```bash
# Full pipeline (clean -> transform -> KPIs)
python src/run_pipeline.py --config config/pipeline.yaml

# Or one step at a time
python src/clean.py --config config/pipeline.yaml
python src/transform.py --config config/pipeline.yaml
python src/kpis.py --config config/pipeline.yaml

# Tests
python -m pytest -v
```

Expected result on the provided dataset: 73,100 rows in, 73,000 rows out; 31 tests pass.

## Step 1 — Cleaning (`clean.py`)

| Issue | Rule | Result on dataset |
| --- | --- | --- |
| Inconsistent column names | Converted to snake_case (`Holiday/Promotion` → `holiday_promotion`) | All 15 columns |
| Messy text / IDs | Whitespace trimmed; store and product IDs upper-cased | No changes needed |
| Data types | Date parsed; quantities as integers; prices and forecast as floats; unparseable values set to missing | No values coerced |
| Missing required values (IDs, date, inventory, units sold, price) | Row dropped | 0 rows |
| Missing optional values | `units_ordered`, `discount`, `holiday_promotion` → 0; text attributes → `Unknown` | 0 values |
| Duplicates | Removed at the store × product × day grain | 0 rows |
| Partial trailing year | Restricted to 2022-01-01 – 2023-12-31 | 100 rows dropped (2024-01-01) |
| Negative or invalid values | Negative quantities or price ≤ 0 → row dropped | 0 rows |
| Negative demand forecast | Clipped to 0 | 671 values |
| Discount outside 0–100 | Clipped | 0 values |
| Units sold > inventory | Flagged in `qa_sold_exceeds_inventory`, not altered | 0 rows |

Every change is logged in `data/processed/cleaning_report.json`.

## Step 2 — Transformation (`transform.py`)

### Output tables (`data/processed/`)

| File | Rows | Grain / contents |
| --- | --- | --- |
| `fact_inventory_daily.csv` | 73,000 | One row per store × product × day: source measures + derived KPI columns |
| `dim_date.csv` | 730 | Calendar attributes: year, quarter, month, ISO week, weekday, weekend flag |
| `dim_store.csv` | 5 | One row per store |
| `dim_product.csv` | 20 | One row per product (average price, stores stocking) |
| `dim_category.csv` | 5 | `category_id` → category name |
| `dim_region.csv` | 4 | `region_id` → region name |
| `transform_report.json` | — | Row counts and KPI sanity figures |

**Why category and region are separate lookups:** in this dataset a product's category and a store's
region change from row to row, so they are row-level attributes. The fact table holds `category_id`
and `region_id` keys instead of attaching them to the product or store tables.

### Derived columns on the fact table

Definitions follow the Task 1 Inventory KPI Definitions document.

| Column | Definition |
| --- | --- |
| `avg_daily_sales_30d` | Trailing 30-day mean of units sold per store-product, including the current day; needs ≥ 7 days (first 6 days per store-product are null) |
| `days_of_supply` | `inventory_level ÷ avg_daily_sales_30d`; null during warm-up or when average sales are 0 |
| `is_stockout_day` | `units_sold ≥ inventory_level` (sold-out day) |
| `is_overstock` | `days_of_supply > 4` (configurable) |
| `is_low_stock` | `days_of_supply < 0.5` (configurable; stockout-risk signal) |
| `is_no_demand` | Average daily sales are 0 |
| `stock_status` | `Low` (DoS < 0.5), `Overstock` (DoS > 4), `Healthy` (in between), `Unknown` (DoS blank) |
| `inventory_value` | `inventory_level × price` (retail-value proxy; no unit cost in data) |
| `net_revenue` | `units_sold × price × (1 − discount ÷ 100)` |
| `forecast_error` | `demand_forecast − units_sold` (positive = over-forecast) |
| `forecast_abs_error` | Absolute forecast error (for WAPE) |

The transform step fails with an error if the row count changes, duplicates appear at the grain, or any
fact key has no match in its dimension table.

## Step 3 — KPIs and health status (`kpis.py`)

Calculates the 10 KPIs from *Inventory KPI Definitions — v2* for any selection
(`filter_fact()` filters by store, product, category, region and date range).

| Tier | KPI | Baseline (2022–2023) |
| --- | --- | --- |
| Core | Inventory Turnover | 181.5 turns/year |
| Core | Days of Supply | 2.01 days |
| Core | Stockout Rate | 0.51% |
| Core | Overstock Rate | 2.53% |
| Core | Forecast Accuracy (WAPE) | 6.09% error |
| Core | Inventory Value on Hand | $1.52M/day |
| Supporting | Forecast Bias | +3.71% |
| Supporting | Net Revenue | $494.3M |
| Supporting | Demand Variability (CV) | 0.80 |
| Supporting | Promotion Uplift | −0.04% |

**Health status** scores each store-product over the selected period (rule confirmed by the supply chain SME):
Green if stockout rate ≤ 1% and overstock rate ≤ 3%; Amber if either rate is above its Green limit, up to 2×;
Red if stockout rate > 2% or overstock rate > 6%. One overall status is also calculated on the totals.
Result: 65 Green, 33 Amber, 2 Red (S001-P0002, S003-P0003); overall Green.

Outputs: `kpi_summary.csv`, `health_status_by_item.csv`, `kpi_report.json`.
`tests/test_kpis.py` includes baseline tests that fail if any KPI or the health status split drifts from the documented values.

## Configuration

All thresholds and paths live in `config/pipeline.yaml` — change them there, not in code:

- `cleaning.date_start` / `date_end` — date range kept
- `kpi.ads_window_days` / `ads_min_periods` — average daily sales window (30 / 7)
- `kpi.overstock_dos_threshold` — overstock flag (default 4 days)
- `kpi.low_stock_dos_threshold` — low-stock flag (default 0.5 days)
- `health.*` — Green/Amber/Red cut-offs for stockout and overstock rates

## Known data limitations

- No supplier field: the PRD's supplier filter can't be supported yet (open item for team decision).
- No unit cost: inventory value uses selling price as a proxy.
- Daily rows are independent snapshots: inventory does not reconcile day to day with sales and orders,
  so KPIs are computed from snapshots, not flows.
