# Tableau Setup Guide

How to set up Tableau for the Supply Chain Inventory Analytics Dashboard and connect it to the
project data. Follow the steps in order; each ends with a check so you know it worked.

**Time needed:** about 30 minutes.
**Last verified:** 2026-11-29 with Tableau Desktop Public Edition 2026.3.2.

---

## 1. Install Tableau Desktop Public Edition

We use **Tableau Desktop Public Edition** (free). It publishes to Tableau Public, which hosts the
dashboard and gives us a public link. Do not use Tableau Desktop *Free Edition*: it cannot publish
to Tableau Public.

1. Go to [public.tableau.com](https://public.tableau.com) and sign in (create a free account if needed).
2. Open the **Create** menu (top left) → **Download Tableau Desktop Public Edition**.
3. Run the installer (admin rights required).
4. Open Tableau → **Help → About Tableau** and confirm the version is **2026.3.2 or newer**.
   Older versions can't open workbooks saved in a newer version.

**Check:** Tableau opens and shows *Public Edition* in the About window.

## 2. Sign in and set Tableau Public permissions

1. In Tableau Desktop: **Server → Tableau Public → Sign In**.
2. In your browser: **public.tableau.com → profile picture → Settings → Visualization Permissions**. Turn on:
   - **Allow Downloads and Copies** — teammates can download your workbook and build on it
   - **Show Published Visualizations on Profile**

**Check:** your name appears under **Server → Tableau Public** in Tableau Desktop.

> Tableau Public is for public, non-commercial data. This project uses a public synthetic dataset,
> so that's fine — but never connect it to real company data.

## 3. Get the code and build the data

Tableau reads the CSV files produced by the Python pipeline. These files are not stored in the repo,
so every teammate generates them locally. Requires Python 3.10+ and Git.

```bash
git clone https://github.com/swamini-21/cdf-supply-chain-inventory-analytics.git
cd cdf-supply-chain-inventory-analytics
python -m venv .venv
```

Activate the environment:
- Windows (PowerShell): `.venv\Scripts\Activate.ps1`
- Windows (Git Bash): `source .venv/Scripts/activate`
- macOS / Linux: `source .venv/bin/activate`

Then:

```bash
pip install -r requirements.txt
python src/run_pipeline.py --config config/pipeline.yaml
python -m pytest -q
```

**Check:** the pipeline ends with `Pipeline finished successfully` and the tests show `31 passed`.
The tests compare your numbers with the agreed KPI baselines, so a pass means your data matches
everyone else's.

## 4. Workspace layout

```
tableau/
├── workbooks/   # .twbx workbooks (committed to Git)
└── assets/      # logos, backgrounds, dashboard screenshots
docs/            # setup guide and project documentation
data/processed/  # pipeline outputs Tableau reads (not committed - regenerate with the pipeline)
```

**Naming rules**

| Item | Rule | Example |
|---|---|---|
| Workbook file | lowercase, underscores, no version suffix (Git keeps history) | `supply_chain_inventory_dashboard.twbx` |
| Data sources | plain-English name | `Inventory (star)`, `Health by item (reference)` |
| Worksheets | `<Page> - <Chart>` | `Overview - Turnover trend` |
| Dashboards | page name | `Overview`, `Forecast`, `Item Health` |
| Calculated fields | KPI name as in the KPI doc | `Stockout Rate`, `Overstock Rate` |

## 5. Connect the main data source (star schema)

1. **Connect → To a File → Text file** → open `data/processed/fact_inventory_daily.csv`.
2. Drag each table below onto the canvas and link it **to `fact_inventory_daily`** (not to each other):

| Table | Match on | Performance options |
|---|---|---|
| `dim_date.csv` | `date` = `date` | fact: Many, dim: One |
| `dim_store.csv` | `store_id` = `store_id` | fact: Many, dim: One |
| `dim_product.csv` | `product_id` = `product_id` | fact: Many, dim: One |
| `dim_category.csv` | `category_id` = `category_id` | fact: Many, dim: One |
| `dim_region.csv` | `region_id` = `region_id` | fact: Many, dim: One |

   The result is a star: the fact table in the middle, five lookup tables around it.

3. Rename the data source (double-click its name at the top) to **Inventory (star)**.
4. Switch the connection from **Live** to **Extract** (top right). Tableau Public stores the data
   inside the workbook, and extracts are faster.

**Why category and region are separate tables:** in this dataset a product's category and a store's
region change from row to row, so they belong to each daily row, not to the product or store.

## 6. Fix field types

Open a sheet and check the Data pane:

| Field(s) | Should show | Fix if not |
|---|---|---|
| `date` | Calendar icon (Date) | Right-click → Change Data Type → Date |
| `store_id`, `product_id`, `category`, `region`, `stock_status` | Abc (String) | Change Data Type → String |
| `category_id`, `region_id` | Abc (String), Dimension | Change Data Type → String, then Convert to Dimension (they're IDs, not numbers to sum) |
| `is_stockout_day`, `is_overstock`, `is_low_stock`, `is_no_demand` | T\|F (Boolean) | Change Data Type → Boolean |

**Check:** drag **fact_inventory_daily.csv (Count)** onto Text → it shows **73,000**.

## 7. Add the health reference source

`health_status_by_item.csv` holds each store-product's health status over the full period. It's a
**reference for checking** the live health calculation built during dashboard development.

1. **Data → New Data Source → Text file** → open `data/processed/health_status_by_item.csv`.
2. Rename it **Health by item (reference)** and switch it to **Extract**.
3. Check `store_id`, `product_id` and `health_status` show **Abc**.

**Check:** `health_status` on Rows, Count on Text → **Green 65, Amber 33, Red 2**.

## 8. Save and commit the workbook

1. **File → Save As** → `tableau/workbooks/` → type **Tableau Packaged Workbook (*.twbx)**.
2. Commit it:

```bash
git add tableau/workbooks/<workbook>.twbx
git commit -m "Short description of the change"
git push
```

The `.twbx` bundles the workbook and its data extract, so it opens anywhere without fixing file paths.

## 9. When the data changes

If the pipeline is rerun (new data or changed thresholds in `config/pipeline.yaml`):

1. `python src/run_pipeline.py --config config/pipeline.yaml`
2. In Tableau: **Data → Inventory (star) → Extract → Refresh**, and the same for
   **Health by item (reference)**.
3. Re-run the checks in steps 6 and 7.

## Reference values

Use these to confirm a workbook is showing the right numbers with no filters applied
(full definitions in *Inventory KPI Definitions — v2*):

| KPI | Value |
|---|---|
| Inventory Turnover | 181.5 turns/year |
| Days of Supply | 2.01 days |
| Stockout Rate | 0.51% |
| Overstock Rate | 2.53% |
| Forecast Accuracy (WAPE) | 6.09% error |
| Inventory Value on Hand | $1.52M/day |
| Forecast Bias | +3.71% |
| Net Revenue | $494.3M |
| Demand Variability (CV) | 0.80 |
| Promotion Uplift | −0.04% |
| Overall health status | Green (65 Green / 33 Amber / 2 Red store-products) |

## Troubleshooting

| Problem | Fix |
|---|---|
| "Update" in Tableau opens a page with no Public Edition download | Download from public.tableau.com → **Create** menu instead |
| A command fails with `New-Item: command not found` | You're in Git Bash; use the bash version of the command |
| A pasted command runs as two separate commands | Paste it as one line |
| Count shows more than 73,000 rows | A table is linked to another lookup table instead of the fact table, or a link matches the wrong field — recheck step 5 |
| Workbook shows old numbers | Refresh the extracts (step 9) |
| Teammate can't open your workbook | They need Tableau 2026.3.2 or newer |
