# Dashboard Layout Specification

Initial layout and structure of the Supply Chain Inventory Analytics Dashboard in Tableau.
KPI definitions follow *Inventory KPI Definitions — v2*; Tableau setup follows
[tableau_setup.md](tableau_setup.md).

**Workbook:** `tableau/workbooks/supply_chain_inventory_dashboard.twbx`
**Data source for all pages:** `Inventory (star)`
**Dashboard size:** fixed 1366 × 768 px (fits laptop screens and Tableau Public)

---

## 1. Page structure

Three pages, each answering one question. Navigation uses Tableau's sheet tabs: all worksheets are
hidden (*Hide All Sheets*), so only the three dashboards appear as tabs. Publish to Tableau Public with
**Show Sheets as Tabs** ticked.

| Page | Question it answers | Audience (PRD persona) |
| --- | --- | --- |
| **1. Overview** | What is happening with inventory? | Supply Chain Manager |
| **2. Item Health** | Which store-products have a problem? | Inventory Analyst |
| **3. Forecast & Demand** | Why is it happening? | Inventory Analyst |

Every page shares the same frame:

```
┌─────────────────────────────────────────────────────────────────────────┐
│ Header (50 px): page title · subtitle (question the page answers)       │
├─────────────────────────────────────────────────────────────────────────┤
│ Filter bar (60 px): Date range · Store · Product · Category · Region ·  │
│                     4 threshold parameters · Supplier: n/a note         │
├─────────────────────────────────────────────────────────────────────────┤
│ Content area (658 px) - page-specific, see below                        │
└─────────────────────────────────────────────────────────────────────────┘
```

## 2. Page layouts

### Page 1 — Overview

```
┌──────────┬──────────┬──────────┬──────────┬──────────┬──────────┬──────────┐
│ Turnover │ Days of  │ Stockout │ Overstock│ Forecast │ Inventory│ Overall  │  KPI band
│ 181.5/yr │ Supply   │ Rate     │ Rate     │ WAPE     │ Value    │ Health   │  (130 px)
│          │ 2.01 d   │ 0.51%    │ 2.53%    │ 6.09%    │ $1.52M/d │ ● GREEN  │
├──────────┴──────────┴────────┬─┴──────────┴──────────┴──────────┴──────────┤
│ Items by health status       │ Daily stock status by month                 │  (260 px)
│ (100% bar: Green/Amber/Red)  │ (stacked bar: Low / Healthy / Overstock)    │
├──────────────────────────────┼─────────────────────────────────────────────┤
│ Inventory turnover by month  │ Inventory value on hand by category         │  (268 px)
│ (line)                       │ (horizontal bar)                            │
└──────────────────────────────┴─────────────────────────────────────────────┘
```

### Page 2 — Item Health

```
┌─────────────────────────────────────┬─────────────────────────────────────┐
│ Stockout rate vs overstock rate     │ Health status grid                  │
│ (scatter, one dot per store-product,│ (heatmap: stores × products,        │  (380 px)
│  dashed lines at the Green and Red  │  coloured Green / Amber / Red)      │
│  limits, dots coloured by status)   │                                     │
├─────────────────────────────────────┴─────────────────────────────────────┤
│ Item detail table: store · product · status · stockout rate · overstock   │  (278 px)
│ rate · low-stock days · days of supply · inventory value (sorted Red first)│
└───────────────────────────────────────────────────────────────────────────┘
```

Clicking a dot or a grid cell filters the item table (dashboard filter action).

### Page 3 — Forecast & Demand

```
┌─────────────────────────────────────┬─────────────────────────────────────┐
│ Forecast WAPE and bias by month     │ Forecast bias by product            │  (329 px)
│ (dual-axis line, synchronized)      │ (sorted bar + average line)         │
├─────────────────────┬───────────────┴──────────┬──────────────────────────┤
│ Demand variability  │ Net revenue by month     │ Promotion vs non-promo   │  (329 px)
│ by product (dot     │ (line)                   │ avg units sold (bar +    │
│ plot, 5 stores each)│                          │ uplift caption)          │
└─────────────────────┴──────────────────────────┴──────────────────────────┘
```

## 3. Chart choices

| Element | Chart type | Why this chart |
| --- | --- | --- |
| Core KPI cards (×6) | Big number + label (one sheet: Measure Names × Measure Values) | Fast read of current state; one sheet keeps formatting and filters consistent. Sparklines deferred to polish |
| Overall health badge | Coloured circle + status word | One glance answer to "are we OK?" |
| Items by health status | 100% stacked bar | Parts of a whole across only 3 categories; easier to compare than a pie |
| Daily stock status by month | Stacked bar by month | Shows how the mix of Low / Healthy / Overstock days shifts over time |
| Turnover by month | Line | Trend over time |
| Inventory value by category | Horizontal bar, sorted | Ranks where money is tied up; labels stay readable |
| Stockout vs overstock rate | Scatter with reference lines | Both health inputs at once; the limit lines turn it into Green / Amber / Red zones, so problem items stand out |
| Health status grid | Heatmap (stores × products) | 5 × 20 items fit on one screen; colour shows status by location |
| Item detail table | Text table, sorted Red first | Exact numbers for the items an analyst acts on |
| WAPE and bias by month | Dual-axis line, synchronized axes; caption explains the two colours | Size and direction of forecast error over time |
| Bias by product | Sorted bar + average line (≈ +3.7%) | Bias is positive for every product (+3.46% to +3.95%) and every category (+3.6% to +3.8%), so a diverging bar would have nothing on the negative side. Product level shows the spread; category level was almost flat |
| Demand variability | Dot plot: one row per product, one dot per store, median with quartiles band | CV is defined per store-product (median 0.80); dots show both the spread across stores and which products are unpredictable |
| Promotion effect | Side-by-side bar + uplift caption | Direct comparison of the two averages (136.5 vs 136.4). A pie was considered and rejected: the two averages are not parts of a whole |
| Net revenue by month | Line | Trend in money terms |

## 4. Filters and interactive elements

| Element | Type | Applies to | Notes |
| --- | --- | --- | --- |
| Date range | Range filter on `date` | All pages | **Add to context** so the item-level health calculations respect it |
| Store | Multi-select dropdown | All pages | Add to context |
| Product | Multi-select dropdown | All pages | Add to context |
| Category | Multi-select dropdown (`dim_category.category`) | All pages | |
| Region | Multi-select dropdown (`dim_region.region`) | All pages | |
| Supplier | Placeholder text | — | Not in the dataset; open item with the team |
| Overstock threshold | Parameter slider, default 4 days | All pages | Drives overstock flag, stock status, health |
| Low-stock threshold | Parameter slider, default 0.5 days | All pages | Drives low-stock flag and stock status |
| Green stockout limit | Parameter, default 1% | Health status | Red limit = 2× |
| Green overstock limit | Parameter, default 3% | Health status | Red limit = 2× |
| Item selection | Filter action (scatter / grid → table) | Page 2 | |
| Page navigation | Sheet tabs (worksheets hidden) | Workbook | Navigation buttons were considered; tabs are enough for 3 pages |
| Tooltips | On every chart | All pages | Show the KPI value plus the counts behind it |

Filters are applied to all worksheets using this data source (*Apply to Worksheets → All Using This Data Source*).
The four threshold parameters are shown in the filter bar on the Overview page with short titles; parameter
values apply to the whole workbook, so the other pages follow the same settings. A collapsible
show/hide container was tried and dropped: the controls fit in the bar and are a feature the SME asked for.

## 5. Parameters

| Name | Data type | Default | Range / step | Display format |
| --- | --- | --- | --- | --- |
| `Overstock Threshold` | Float | 4 | 1 – 10, step 0.5 | `0.0 "days"` |
| `Low-stock Threshold` | Float | 0.5 | 0.1 – 2, step 0.1 | `0.0 "days"` |
| `Green Stockout Limit` | Float | 0.01 | 0 – 0.05, step 0.005 | Percentage, 1 decimal |
| `Green Overstock Limit` | Float | 0.03 | 0 – 0.10, step 0.005 | Percentage, 1 decimal |

Defaults match `config/pipeline.yaml`, so the dashboard opens on the agreed values.

## 6. Calculated fields

All in the `Inventory (star)` data source. Rates are fractions formatted as %.

### Flags (row level, respond to parameters)

The pipeline also writes `is_overstock`, `is_low_stock` and `stock_status` using the fixed default
thresholds. The calculated fields below recalculate from the parameters; with defaults they must match
the pipeline columns (Healthy 67,949 · Low 2,618 · Overstock 1,833 · Unknown 600).

| Field | Formula |
| --- | --- |
| `Overstock Day` | `[days_of_supply] > [Overstock Threshold]` |
| `Low Stock Day` | `[days_of_supply] < [Low-stock Threshold]` |
| `Stock Status (Dynamic)` | `IF ISNULL([days_of_supply]) THEN "Unknown" ELSEIF [days_of_supply] < [Low-stock Threshold] THEN "Low" ELSEIF [days_of_supply] > [Overstock Threshold] THEN "Overstock" ELSE "Healthy" END` |

### Core KPIs (aggregate)

| Field | Formula | Check value |
| --- | --- | --- |
| `Inventory Turnover` | `SUM([units_sold]) * 365 / SUM([inventory_level])` | 181.5 |
| `Days of Supply` | `SUM([inventory_level]) / SUM([units_sold])` | 2.01 |
| `Stockout Rate` | `SUM(IIF([is_stockout_day], 1, 0)) / COUNT([units_sold])` | 0.51% |
| `Overstock Rate` | `SUM(IIF([Overstock Day], 1, 0)) / COUNT([days_of_supply])` | 2.53% |
| `Forecast WAPE` | `SUM([forecast_abs_error]) / SUM([units_sold])` | 6.09% |
| `Inventory Value on Hand` | `SUM([inventory_value]) / COUNTD([date])` | $1.52M |

`Inventory Turnover` simplifies the KPI doc formula (units sold ÷ average daily inventory × 365 ÷ days):
the day counts cancel. `COUNT([days_of_supply])` skips blanks, matching the doc's "valid Days of Supply" rule.

### Supporting KPIs (aggregate)

| Field | Formula | Check value |
| --- | --- | --- |
| `Forecast Bias` | `SUM([forecast_error]) / SUM([units_sold])` | +3.71% |
| `Net Revenue` | `SUM([net_revenue])` | $494.3M |
| `Demand CV` | `SQRT((SUM([units_sold] * [units_sold]) - SUM([units_sold]) ^ 2 / COUNT([units_sold])) / (COUNT([units_sold]) - 1)) / AVG([units_sold])` — used with store and product in the view | median 0.80; S001-P0001 = 0.79 |
| `Promotion Uplift` | `AVG(IF [holiday_promotion] = 1 THEN [units_sold] END) / AVG(IF [holiday_promotion] = 0 THEN [units_sold] END) - 1` | −0.04% |

`Demand CV` writes the sample standard deviation out in sums; the result is identical to
`STDEV([units_sold]) / AVG([units_sold])`, and either formula works. If it shows blanks, the cause is a
reversed relationship cardinality, not the formula: set `fact_inventory_daily.csv` to **Many** and each
lookup table to **One** (see the setup guide's Troubleshooting).

### Health status

| Field | Formula |
| --- | --- |
| `Health Status` (aggregate — overall badge, grid, scatter) | `IF [Stockout Rate] > 2 * [Green Stockout Limit] OR [Overstock Rate] > 2 * [Green Overstock Limit] THEN "Red" ELSEIF [Stockout Rate] > [Green Stockout Limit] OR [Overstock Rate] > [Green Overstock Limit] THEN "Amber" ELSE "Green" END` |
| `Item Stockout Rate` (LOD) | `{ FIXED [store_id], [product_id] : SUM(IIF([is_stockout_day], 1, 0)) / COUNT([units_sold]) }` |
| `Item Overstock Rate` (LOD) | `{ FIXED [store_id], [product_id] : SUM(IIF([Overstock Day], 1, 0)) / COUNT([days_of_supply]) }` |
| `Item Health Status` (dimension — counts of items by status) | `IF [Item Stockout Rate] > 2 * [Green Stockout Limit] OR [Item Overstock Rate] > 2 * [Green Overstock Limit] THEN "Red" ELSEIF [Item Stockout Rate] > [Green Stockout Limit] OR [Item Overstock Rate] > [Green Overstock Limit] THEN "Amber" ELSE "Green" END` |

`Health Status` works at whatever level the view is at: with no dimensions it gives the overall status
(Green); with store and product in the view it gives each item's status. `Item Health Status` is needed
where status must act as a dimension (the 100% bar). FIXED calculations ignore normal filters, which is
why the date, store and product filters are added to context.

**Check:** with defaults and no filters, `Item Health Status` counts are Green 65, Amber 33, Red 2,
matching `Health by item (reference)`.

### Helper fields

| Field | Formula | Used in |
| --- | --- | --- |
| `Red Stockout Limit` | `2 * [Green Stockout Limit]` | Scatter reference line |
| `Red Overstock Limit` | `2 * [Green Overstock Limit]` | Scatter reference line |
| `Item` | `[store_id] + " - " + [product_id]` | Item table rows; lets items sort across stores |
| `Item Count` | `COUNTD(STR([store_id]) + "-" + STR([product_id]))` | 100% health bar (Percent of Total) |
| `Low Stock Days` | `SUM(IIF([Low Stock Day], 1, 0))` | Item table |

Display aliases: `Inventory Value on Hand` shows as **Inventory Value / day** (the fact table already
has an `inventory_value` column, so the field itself is not renamed); `holiday_promotion` 0 / 1 shows as
**No promotion** / **Promotion**.

## 7. Visual conventions

| Element | Value |
| --- | --- |
| Health Green / Amber / Red | `#2E7D32` / `#F9A825` / `#C62828` |
| Stock status Low / Healthy / Overstock / Unknown | `#E8710A` / `#9DB4C0` / `#5B5EA6` / `#D9D9D9` |
| Main series colour | `#1F5F8B` |
| Font | Tableau Book; KPI values 24 pt bold, labels 9 pt |
| Number formats | Rates `0.00%`; days `0.00`; money `$#,##0.0,,"M"`; turnover `0.0` |
| Sheet names | `<Page> - <Chart>`, e.g. `Overview - Turnover by month` |

Stock status uses different colours from health status, so "Low" days are never confused with a Red item.

## 8. Known gaps

- **Supplier filter:** required by the PRD; no supplier field in the data (team decision pending).
- **Tool deviation:** Tableau Public instead of Dash/Streamlit, pending PM confirmation.
- **Polish:** sparklines on the KPI cards, tooltip wording, final formatting and a mobile layout come after
  this initial layout.
