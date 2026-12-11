"""
Automated configuration tests for the Tableau dashboard (tableau/workbooks/*.twbx).

A .twbx is a zip holding the workbook XML (.twb) and the data extract. These tests read the XML and
check the dashboard is configured as specified in docs/dashboard_layout.md and config/pipeline.yaml:
calculated-field formulas, parameter defaults, relationships, filters, interactivity, layout and colours.

Run from the project root:   python -m pytest tests/test_dashboard_config.py -v
"""

import re
import xml.etree.ElementTree as ET
import zipfile
from pathlib import Path

import pytest
import yaml

ROOT = Path(__file__).resolve().parent.parent
TWBX = ROOT / "tableau" / "workbooks" / "supply_chain_inventory_dashboard.twbx"
CONFIG = ROOT / "config" / "pipeline.yaml"

pytestmark = pytest.mark.skipif(not TWBX.exists(), reason=f"Workbook not found: {TWBX}")

# ---------------------------------------------------------------- expected configuration (layout spec)
DASHBOARDS = ["Overview", "Item Health", "Forecast & Demand"]
WORKSHEETS = {
    "Overview - KPI cards", "Overview - Health badge", "Overview - Items by health status",
    "Overview - Stock status by month", "Overview - Turnover by month", "Overview - Inventory value by category",
    "Item Health - Stockout vs overstock", "Item Health - Status grid", "Item Health - Item table",
    "Forecast - WAPE and bias by month", "Forecast - Bias by product", "Demand - Variability by product",
    "Demand - Promotion effect", "Revenue - Net revenue by month",
}
DIMENSION_TABLES = {"dim_date.csv": "date", "dim_store.csv": "store_id", "dim_product.csv": "product_id",
                    "dim_category.csv": "category_id", "dim_region.csv": "region_id"}
FILTER_FIELDS = ["store_id", "product_id", "category", "region", "date"]
HEALTH_COLOURS = {"Green": "#2e7d32", "Amber": "#f9a825", "Red": "#c62828"}

# Calculated fields: accepted captions -> expected formula (field and parameter names as captions).
FORMULAS = {
    ("Overstock Day",): "[days_of_supply] > [Overstock Threshold]",
    ("Low Stock Day",): "[days_of_supply] < [Low-stock Threshold]",
    ("Stock Status (Dynamic)",): ('IF ISNULL([days_of_supply]) THEN "Unknown" ELSEIF [days_of_supply] < '
                                  '[Low-stock Threshold] THEN "Low" ELSEIF [days_of_supply] > [Overstock Threshold] '
                                  'THEN "Overstock" ELSE "Healthy" END'),
    ("Inventory Turnover",): "SUM([units_sold]) * 365 / SUM([inventory_level])",
    ("Days of Supply",): "SUM([inventory_level]) / SUM([units_sold])",
    ("Stockout Rate",): "SUM(IIF([is_stockout_day], 1, 0)) / COUNT([units_sold])",
    ("Overstock Rate",): "SUM(IIF([Overstock Day], 1, 0)) / COUNT([days_of_supply])",
    ("Forecast WAPE",): "SUM([forecast_abs_error]) / SUM([units_sold])",
    ("Inventory Value on Hand", "Inventory Value/Hand"): "SUM([inventory_value]) / COUNTD([date])",
    ("Forecast Bias",): "SUM([forecast_error]) / SUM([units_sold])",
    ("Net Revenue", "Net Revenue (Dynamic)"): "SUM([net_revenue])",
    ("Promotion Uplift",): ("AVG(IF [holiday_promotion] = 1 THEN [units_sold] END) / "
                            "AVG(IF [holiday_promotion] = 0 THEN [units_sold] END) - 1"),
    ("Health Status",): ('IF [Stockout Rate] > 2 * [Green Stockout Limit] OR [Overstock Rate] > 2 * '
                         '[Green Overstock Limit] THEN "Red" ELSEIF [Stockout Rate] > [Green Stockout Limit] OR '
                         '[Overstock Rate] > [Green Overstock Limit] THEN "Amber" ELSE "Green" END'),
    ("Item Stockout Rate",): "{ FIXED [store_id], [product_id] : SUM(IIF([is_stockout_day], 1, 0)) / COUNT([units_sold]) }",
    ("Item Overstock Rate",): "{ FIXED [store_id], [product_id] : SUM(IIF([Overstock Day], 1, 0)) / COUNT([days_of_supply]) }",
    ("Item Health Status",): ('IF [Item Stockout Rate] > 2 * [Green Stockout Limit] OR [Item Overstock Rate] > 2 * '
                              '[Green Overstock Limit] THEN "Red" ELSEIF [Item Stockout Rate] > [Green Stockout Limit] '
                              'OR [Item Overstock Rate] > [Green Overstock Limit] THEN "Amber" ELSE "Green" END'),
    ("Red Stockout Limit",): "2 * [Green Stockout Limit]",
    ("Red Overstock Limit",): "2 * [Green Overstock Limit]",
    ("Low Stock Days",): "SUM(IIF([Low Stock Day], 1, 0))",
    ("Item",): '[store_id] + " - " + [product_id]',
}
# Demand CV: either the STDEV form or the equivalent sum-of-squares form is accepted.
DEMAND_CV = [
    "STDEV([units_sold]) / AVG([units_sold])",
    ("SQRT((SUM([units_sold] * [units_sold]) - SUM([units_sold]) * SUM([units_sold]) / COUNT([units_sold])) / "
     "(COUNT([units_sold]) - 1)) / AVG([units_sold])"),
]


# ---------------------------------------------------------------- helpers
@pytest.fixture(scope="module")
def wb():
    with zipfile.ZipFile(TWBX) as z:
        twb = [n for n in z.namelist() if n.endswith(".twb")][0]
        root = ET.fromstring(z.read(twb))
        names = z.namelist()
    return {"root": root, "files": names}


@pytest.fixture(scope="module")
def star(wb):
    """The 'inventory (star)' data source definition (the one holding the connection)."""
    for ds in wb["root"].iter("datasource"):
        if ds.attrib.get("caption", "").lower() == "inventory (star)" and ds.find("connection") is not None:
            return ds
    pytest.fail("Data source 'inventory (star)' not found")


@pytest.fixture(scope="module")
def params(wb):
    for ds in wb["root"].iter("datasource"):
        if ds.attrib.get("name") == "Parameters" and ds.findall("column"):
            return {c.attrib["caption"]: c for c in ds.findall("column")}
    pytest.fail("No parameters found")


@pytest.fixture(scope="module")
def calcs(star, params):
    """Caption -> formula with internal ids replaced by captions and whitespace normalised."""
    names = {}
    for c in star.findall("column"):
        # only calculated fields get internal ids (Calculation_...); source fields keep their own names
        if c.attrib.get("caption") and c.attrib["name"].startswith("[Calculation_"):
            names[c.attrib["name"]] = f"[{c.attrib['caption']}]"
    for cap, c in params.items():
        names[f"[Parameters].{c.attrib['name']}"] = f"[{cap}]"
    out = {}
    for c in star.findall("column"):
        calc = c.find("calculation")
        if calc is None or "formula" not in calc.attrib:
            continue
        f = calc.attrib["formula"]
        for internal, cap in sorted(names.items(), key=lambda kv: -len(kv[0])):
            f = f.replace(internal, cap)
        out[c.attrib.get("caption", c.attrib["name"])] = norm(f)
    return out


def norm(s):
    return re.sub(r"\s+", "", s).upper()


def by_name(root, tag):
    return {e.attrib["name"]: e for e in root.iter(tag) if "name" in e.attrib}


def config():
    return yaml.safe_load(CONFIG.read_text(encoding="utf-8"))


# ---------------------------------------------------------------- 1. Workbook and pages
def test_tableau_version_at_least_2026_3_2(wb):
    build = wb["root"].attrib.get("source-build", "")
    major = tuple(int(x) for x in re.match(r"(\d+)\.(\d+)\.(\d+)", build).groups())
    assert major >= (2026, 3, 2), f"Saved with {build}; setup guide requires 2026.3.2+"


def test_dashboards_present(wb):
    assert sorted(by_name(wb["root"], "dashboard")) == sorted(DASHBOARDS)


def test_worksheets_present(wb):
    names = set(by_name(wb["root"], "worksheet"))
    missing = WORKSHEETS - names
    assert not missing, f"Missing worksheets: {missing}"
    default = [n for n in names if re.fullmatch(r"Sheet \d+", n)]
    assert not default, f"Default sheet names left: {default}"


def test_dashboards_fixed_1366x768(wb):
    for name, d in by_name(wb["root"], "dashboard").items():
        size = d.find("size").attrib
        assert size.get("sizing-mode") == "fixed", name
        assert (size.get("minwidth"), size.get("minheight")) == ("1366", "768"), name


def test_only_dashboards_visible_as_tabs(wb):
    visible = [w.attrib["name"] for w in wb["root"].iter("window")
               if w.attrib.get("class") == "worksheet" and w.attrib.get("hidden") != "true"]
    assert not visible, f"Worksheets still visible as tabs: {visible}"


def test_extract_packaged(wb):
    hyper = [n for n in wb["files"] if n.endswith(".hyper")]
    assert hyper, "No data extract (.hyper) inside the .twbx - the workbook would not open elsewhere"


# ---------------------------------------------------------------- 2. Data model
def test_star_relationships(star):
    objects = {o.attrib["id"]: o.attrib["caption"] for o in star.iter() if o.tag.endswith("object")
               and "caption" in o.attrib}
    rels = [r for r in star.iter() if r.tag.endswith("relationship")]
    found = {}
    for r in rels:
        first = r.find("first-end-point").attrib
        second = r.find("second-end-point").attrib
        assert objects[first["object-id"]] == "fact_inventory_daily.csv", "Every link must start at the fact table"
        dim = objects[second["object-id"]]
        keys = [e.attrib["op"] for e in r.find("expression").findall("expression")]
        found[dim] = (keys, first.get("unique-key"), second.get("unique-key"))
    assert set(found) == set(DIMENSION_TABLES)
    for dim, key in DIMENSION_TABLES.items():
        keys, fact_unique, dim_unique = found[dim]
        assert keys[0] == f"[{key}]" and keys[1].startswith(f"[{key}"), f"{dim} joined on {keys}"
        assert dim_unique == "true", f"{dim} must be the 'One' side (cardinality reversed?)"
        assert fact_unique != "true", f"fact side of {dim} must be 'Many'"


# ---------------------------------------------------------------- 3. Parameters vs config
def test_parameter_defaults_match_config(params):
    cfg = config()
    expected = {
        "Overstock Threshold": cfg["kpi"]["overstock_dos_threshold"],
        "Low-stock Threshold": cfg["kpi"]["low_stock_dos_threshold"],
        "Green Stockout Limit": cfg["health"]["green_max_stockout_pct"] / 100,
        "Green Overstock Limit": cfg["health"]["green_max_overstock_pct"] / 100,
    }
    for cap, value in expected.items():
        assert cap in params, f"Parameter '{cap}' missing"
        assert float(params[cap].attrib["value"]) == pytest.approx(value), cap


def test_red_limit_is_twice_green_in_config():
    h = config()["health"]
    assert h["amber_max_stockout_pct"] == pytest.approx(2 * h["green_max_stockout_pct"])
    assert h["amber_max_overstock_pct"] == pytest.approx(2 * h["green_max_overstock_pct"])


def test_parameters_are_ranges(params):
    for cap, c in params.items():
        assert c.attrib.get("param-domain-type") == "range", f"{cap} should be a slider range"


# ---------------------------------------------------------------- 4. Calculated fields
@pytest.mark.parametrize("captions,formula", list(FORMULAS.items()), ids=[k[0] for k in FORMULAS])
def test_calculated_field_formula(calcs, captions, formula):
    present = [c for c in captions if c in calcs]
    assert present, f"Calculated field missing: {captions[0]}"
    assert calcs[present[0]] == norm(formula), f"{present[0]} formula differs from the layout spec"


def test_demand_cv_formula(calcs):
    assert "Demand CV" in calcs
    assert calcs["Demand CV"] in [norm(f) for f in DEMAND_CV]


# ---------------------------------------------------------------- 5. Filters and interactivity
def shared_filters(wb):
    for sv in wb["root"].iter("shared-view"):
        return {re.sub(r"^\[\w+:|:\w+\]$", "", f.attrib["column"].split(".")[-1]): f for f in sv.iter("filter")}
    return {}


def test_filters_apply_to_all_sheets(wb):
    shared = shared_filters(wb)
    missing = [f for f in FILTER_FIELDS if f not in shared]
    assert not missing, f"Filters not applied to all sheets using the data source: {missing}"


@pytest.mark.parametrize("field", FILTER_FIELDS)
def test_filter_in_context(wb, field):
    """Item-level health uses FIXED calculations, which ignore filters unless they are in context."""
    f = shared_filters(wb).get(field)
    assert f is not None, f"No shared filter on {field}"
    assert f.attrib.get("context") == "true", f"{field} filter is not in context - item health ignores it"


def test_every_dashboard_shows_all_filters(wb):
    for name, d in by_name(wb["root"], "dashboard").items():
        shown = {z.attrib["param"].split(":")[1] for z in d.iter("zone") if z.attrib.get("type-v2") == "filter"}
        missing = set(FILTER_FIELDS) - shown
        assert not missing, f"{name} is missing filter controls: {missing}"


def test_overview_shows_parameter_controls(wb, params):
    overview = [d for n, d in by_name(wb["root"], "dashboard").items() if n not in ("Item Health", "Forecast & Demand")]
    shown = {z.attrib["param"].split(".")[-1] for d in overview for z in d.iter("zone")
             if z.attrib.get("type-v2") == "paramctrl"}
    expected = {c.attrib["name"] for c in params.values()}
    assert expected <= shown, "Not all four threshold parameters are shown on the Overview page"


def test_item_health_filter_action(wb):
    actions = [a for a in wb["root"].iter("action")
               if a.find("source") is not None and a.find("source").attrib.get("dashboard") == "Item Health"]
    assert actions, "No filter action on the Item Health dashboard"
    a = actions[0]
    assert a.find("activation").attrib.get("type") == "on-select"
    assert a.find("activation").attrib.get("auto-clear") == "true", "Clearing the selection should show all values"
    cmd = a.find("command")
    assert "filter" in cmd.attrib["command"]
    # Sources = every sheet on the dashboard except the excluded ones; the table must not be a source.
    excluded_sources = {e.attrib["name"] for e in a.find("source").findall("exclude-sheet")}
    assert "Item Health - Item table" in excluded_sources, "The item table should not drive the filter"
    # Targets = the Item Health dashboard minus the excluded sheets; only the item table should remain.
    p = {x.attrib["name"]: x.attrib["value"] for x in cmd.findall("param")}
    assert p.get("target") == "Item Health"
    excluded_targets = set(p.get("exclude", "").split(","))
    assert {"Item Health - Stockout vs overstock", "Item Health - Status grid"} <= excluded_targets, \
        "Only the item table should be filtered"


def test_aggregate_measures_on_everywhere(wb):
    off = [w.attrib["name"] for w in wb["root"].iter("worksheet")
           if (a := w.find(".//view/aggregation")) is not None and a.attrib.get("value") != "true"]
    assert not off, f"Aggregate Measures turned off on: {off}"


# ---------------------------------------------------------------- 6. Labels and colours
def colour_maps(wb):
    maps = []
    for enc in wb["root"].iter("encoding"):
        if enc.attrib.get("attr") == "color":
            m = {mp.find("bucket").text.strip('"'): mp.attrib["to"].lower()
                 for mp in enc.findall("map") if mp.find("bucket") is not None}
            if m:
                maps.append(m)
    return maps


def test_health_colours_match_spec(wb):
    """Both 'Health Status' and 'Item Health Status' carry their own colour mapping; both must match."""
    health = [m for m in colour_maps(wb) if set(m) == set(HEALTH_COLOURS)]
    assert len(health) >= 2, "Expected colour mappings for both Health Status and Item Health Status"
    wrong = [m for m in health if m != HEALTH_COLOURS]
    assert not wrong, f"Health colours {wrong} differ from spec {HEALTH_COLOURS}"


def test_stock_status_colours_distinct_from_health(wb):
    stock = [m for m in colour_maps(wb) if "Low" in m and "Healthy" in m]
    assert stock, "No stock status colour mapping found"
    health_hex = set(HEALTH_COLOURS.values())
    for m in colour_maps(wb):
        if set(m) == set(HEALTH_COLOURS):
            health_hex |= set(m.values())
    for m in stock:
        clash = {k: v for k, v in m.items() if v in health_hex}
        assert not clash, f"Stock status colours reuse health colours: {clash}"


def test_promotion_aliases(wb):
    for c in wb["root"].iter("column"):
        if c.attrib.get("name") == "[holiday_promotion]" and c.find("aliases") is not None:
            al = {a.attrib["key"]: a.attrib["value"] for a in c.find("aliases")}
            assert al.get("0", "").lower() == "no promotion" and al.get("1", "").lower() == "promotion"
            return
    pytest.fail("holiday_promotion has no aliases (axis would show 0 / 1)")


# ---------------------------------------------------------------- 7. Reproducibility
def test_requirements_file_is_utf8():
    raw = (ROOT / "requirements.txt").read_bytes()
    assert not raw.startswith((b"\xff\xfe", b"\xfe\xff")), \
        ("requirements.txt is UTF-16 (PowerShell 'pip freeze >'). pip usually still reads it, but GitHub shows it "
         "as binary and some tools expect UTF-8. Low severity: re-save as UTF-8 (pip freeze in Git Bash).")
    raw.decode("utf-8")
