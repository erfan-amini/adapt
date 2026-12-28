"""Paths, location defaults, module definitions and palette for ADAPT."""
import os

# ---------------------------------------------------------------------------
# Paths
# ---------------------------------------------------------------------------
APP_ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
DATA_DIR = os.path.join(APP_ROOT, "data")
CURVES_DIR = os.path.join(DATA_DIR, "_curves")
ASSETS_DIR = os.path.join(APP_ROOT, "assets")
LOGO_PATH = os.path.join(ASSETS_DIR, "logo.png")        # mark only (sidebar)
LOGO_FULL_CANDIDATES = [os.path.join(ASSETS_DIR, "logo_full.png"),
                        os.path.join(APP_ROOT, "logo.png")]   # mark + wordmark (home page)
NSI_TOOL_HTML = os.path.join(ASSETS_DIR, "nsi_tool.html")
# NSI survey backend (Google Apps Script web app over the "NSI Survey Data" sheet).
# Every request needs the project password; the survey tool uses the same URL.
SURVEY_API_URL = ("https://script.google.com/macros/s/"
                  "AKfycbxIiaRjGRV1_c-f1z1LgGPUHY_XFhdbUMv4bpC01Y5go9DtYm2G2AaROnlmzJuU9X1W/exec")
LOCATIONS_FILE = os.path.join(DATA_DIR, "locations.json")

# App variant. app_beta.py sets ADAPT_VARIANT=beta to run ADAPT Beta
# (adapt-beta.streamlit.app): the same code and data as ADAPT, so it updates
# with every push, showing New York locations only and with no app password.
# Locations in BETA_BUILDING_LOCK keep their building-level pages behind the
# project password; their community-level pages are open.
VARIANT = os.environ.get("ADAPT_VARIANT", "").strip().lower()
VARIANT_BETA = VARIANT == "beta"
BETA_STATES = ("NY",)
BETA_BUILDING_LOCK = ("Shinnecock",)
# Kept out of ADAPT Beta altogether (CIRF data, not cleared for a public copy).
BETA_EXCLUDE = ("HamiltonHowardBeach",)
APP_NAME = "ADAPT Beta" if VARIANT_BETA else "ADAPT"


def visible_slugs():
    """Location slugs ADAPT Beta shows: every location (built-in list and
    data/locations.json) whose state is in BETA_STATES. None in ADAPT."""
    if not VARIANT_BETA:
        return None
    import json
    reg = {k: dict(v) for k, v in LOCATION_DEFAULTS.items()}
    try:
        with open(LOCATIONS_FILE, "r", encoding="utf-8") as fh:
            for slug, cfg in json.load(fh).items():
                reg.setdefault(slug, {}).update(cfg)
    except Exception:
        pass
    return tuple(k for k, v in reg.items()
                 if str(v.get("state", "")).upper() in BETA_STATES and k not in BETA_EXCLUDE)

# ---------------------------------------------------------------------------
# Model constants (mirror AAA___Main_v14.m)
# ---------------------------------------------------------------------------
ACTION_NAMES = ["No mitigation", "Raise Utilities", "WFP B", "Elevate", "WFP 1st"]
ACTION_CODES = [0, 1, 2, 4, 3]
ACTION_LABELS = {
    "No mitigation": "No mitigation",
    "Raise Utilities": "Elevate utilities",
    "WFP B": "Wet-floodproof basement",
    "Elevate": "Elevate the building",
    "WFP 1st": "Wet-floodproof first floor",
}
SCENARIOS = ["P50", "P90"]
SCENARIO_LABELS = ["50th-percentile", "90th-percentile"]
SCENARIO_PRETTY = {"50th-percentile": "Median SLR (50th pct)", "90th-percentile": "High-End SLR (90th pct)"}
SCENARIO_SHORT = {"50th-percentile": "Median SLR", "90th-percentile": "High-End SLR"}   # sidebar grid
TARGET_YEARS_DEFAULT = [2025, 2040, 2055, 2060, 2100]
PERCENTILES = [*range(1, 11), 25, 50, 75, *range(90, 100)]
# Flood zone and damage curves. "FEMA map": every building is scored in its own
# FEMA zone (data/<Slug>/<Slug>_flood_zones.csv). "Army Corps": the USACE
# generic curves of 2000 and 2003 for one-family homes, as in FEMA's
# benefit-cost analysis; "FAST": the Hazus defaults for every building.
ZONE_FROM_MAP = "FEMA map"
FLOOD_ZONE_DEFAULT = ZONE_FROM_MAP
CURVE_SET_ARMY_CORPS = "Army Corps"
CURVE_SET_FAST = "FAST"
CURVE_SET_DEFAULT = CURVE_SET_ARMY_CORPS
# Building value: NSI's cost to rebuild (before wear, as in FEMA's benefit-cost
# analysis) or NSI's depreciated value (after wear, runs before 28 Dec 2026).
VALUE_BEFORE_WEAR = "before wear"
VALUE_AFTER_WEAR = "after wear"
VALUE_BASIS_DEFAULT = VALUE_BEFORE_WEAR
UTIL_REPL_USD_DEFAULT = 20000.0
STORY_H_FT_DEFAULT = 10.0
# Freeboard above the BFE: DFE = BFE + freeboard. Elevation raises the first
# floor to the DFE. A location can set its own "freeboard_ft" (Gloucester
# County requires 3 ft).
FREEBOARD_FT_DEFAULT = 2.0
# Elevation shortfall: Elevate is offered only when the first floor is more
# than this far below the DFE (FFE < DFE - shortfall). 2 ft at every location
# (Erfan, 21 Dec 2026): a smaller lift is not worth the largely fixed cost of
# raising a house (cf. FEMA P-312).
ELEV_MIN_SHORTFALL_FT_DEFAULT = 2.0


def freeboard_ft(entry):
    """Freeboard (ft) for a location: from a bundle entry ('freeboard_ft', read
    from the run's metadata) or a registry entry, else the default."""
    try:
        v = (entry or {}).get("freeboard_ft")
        return float(v) if v is not None and str(v) != "nan" else FREEBOARD_FT_DEFAULT
    except (TypeError, ValueError):
        return FREEBOARD_FT_DEFAULT


# Sea-level rise from the official (state) table of a location, when its
# settings carry one under "slr". Rule: use the state values unless told
# otherwise. Table: {"units": "in" | "ft", "anchor_years": [...],
# "P50": [...], "P90": [...], "base_year": 2025}; values are linear between
# anchor years and the result is the rise since base_year.
_SLR_KEY = {"50th-percentile": "P50", "90th-percentile": "P90", "P50": "P50", "P90": "P90"}


def slr_table_ft(cfg, scenario, year):
    """Rise (ft) since the table's base year, or None without a table."""
    t = (cfg or {}).get("slr") or {}
    yrs, vals = t.get("anchor_years"), t.get(_SLR_KEY.get(scenario, ""))
    if not yrs or not vals or len(yrs) != len(vals):
        return None
    scale = 1.0 / 12.0 if str(t.get("units", "in")).lower().startswith("in") else 1.0

    def at(y):
        y = float(y)
        if y <= yrs[0]:
            return float(vals[0])
        for (y0, v0), (y1, v1) in zip(zip(yrs, vals), zip(yrs[1:], vals[1:])):
            if y <= y1:
                return float(v0) + (float(v1) - float(v0)) * (y - float(y0)) / (float(y1) - float(y0))
        return float(vals[-1])
    return (at(year) - at(t.get("base_year", Y_NOW))) * scale


Y_NOW = 2025

# Per-location defaults shipped with the app. The Developer module can edit
# these and add new locations; edits are stored in data/locations.json.
# "protected": the location's results are shown only after the access password
# (every project location). The password is checked against Streamlit secrets
# ([access] password) when set, otherwise by the NSI survey backend
# (SURVEY_API_URL), which keeps it in its script properties. It is never in the code.
LOCATION_DEFAULTS = {
    "Shinnecock":  {"name": "Shinnecock", "bfe_ft": 9.0, "elev_min_shortfall_ft": 2.0,
                    "restrict_manuf": False, "mobile_homes_dominated": False, "protected": True,
                    "state": "NY", "blurb": (
                        "The Shinnecock Nation's territory sits on a low peninsula on the south shore of "
                        "Long Island, New York, bounded by Shinnecock Bay. Rising seas, storm surge and "
                        "shoreline erosion expose homes, roads and cultural sites to more frequent flooding.")},
    "MasticBeach": {"name": "Mastic Beach", "bfe_ft": 8.0, "elev_min_shortfall_ft": 2.0,
                    "restrict_manuf": False, "mobile_homes_dominated": False, "protected": True,
                    "state": "NY",
                    # Present-day flood levels (ft NAVD88) used by the home report.
                    "flood_levels": {"monthly_ft": 3.7, "pct10_ft": 5.7, "pct1_ft": 8.5},
                    "blurb": (
                        "Mastic Beach is a low-lying bayfront community on the south shore of Long Island, "
                        "New York, facing Moriches Bay. Thousands of homes sit within a few feet of the "
                        "tide line, so tidal flooding and storm surge already reach streets and yards.")},
    "Pamunkey":    {"name": "Pamunkey", "bfe_ft": 7.0, "elev_min_shortfall_ft": 2.0,
                    "restrict_manuf": True, "mobile_homes_dominated": True, "protected": True,
                    "state": "VA",
                    "flood_levels": {"mhhw_ft": 2.37, "pct10_ft": 5.78, "pct1_ft": 7.38},
                    "blurb": (
                        "The Pamunkey Indian Reservation sits on a low-lying 1,600-acre peninsula on a bend "
                        "of the Pamunkey River near West Point, Virginia, ringed by river and tidal marsh on "
                        "three sides. It faces tidal and storm flooding, stormwater and land subsidence, with "
                        "roughly 3 to 6 ft of sea-level rise projected by 2100.")},
    # Gloucester County, VA. BFE 8 ft = the median BFE on the county's elevation
    # certificates (7 to 10 ft). Password protected, like every location.
    # Present-day (2025) levels, ft NAVD88: MHHW from NOAA station 8637689
    # (Yorktown USCG, 1983-2001 epoch); 10% and 1% from the NACCS save point
    # 17719 curve plus Int-High sea-level rise 2020 to 2025 (see
    # tools/make_gloucester_inputs.py). No monthly level yet.
    # Freeboard 3 ft: the county's floodplain ordinance requires the lowest
    # floor 3 ft above the BFE, so DFE = 11 ft NAVD88.
    "Gloucester":  {"name": "Gloucester County", "bfe_ft": 8.0, "freeboard_ft": 3.0,
                    "elev_min_shortfall_ft": 2.0,
                    "restrict_manuf": False, "mobile_homes_dominated": False, "protected": True,
                    "state": "VA",
                    "flood_levels": {"mhhw_ft": 1.1, "pct10_ft": 5.1, "pct1_ft": 8.8},
                    "blurb": (
                        "Gloucester County lies on Virginia's Middle Peninsula between the York River, Mobjack "
                        "Bay and the Chesapeake Bay. Its low-lying necks, from Guinea to Ware Neck, face tidal "
                        "flooding, storm surge and some of the fastest relative sea-level rise on the US East "
                        "Coast.")},
    # Hamilton Beach and Howard Beach, Queens (CIRF). Inputs from
    # tools/make_hhb_inputs.py. BFE 10 ft NAVD88: FEMA 2015 preliminary FIRM
    # (10 ft at most buildings, 11 ft at a few); the NYC Building Code uses it
    # because it is stricter than the 2007 effective map (BFE 8-9 ft NGVD29,
    # about 6.9-7.9 ft NAVD88). Freeboard 2 ft: NYC requires BFE + 2 ft for one-
    # and two-family homes in the A zone (1 ft for multi-family and commercial).
    # Present-day (2025) levels, ft NAVD88: MHHW from NOAA 8517201 on the 2025
    # mean sea level; monthly from Orton et al. 2019 (Inwood); 10% and 1% from
    # NACCS save point 12011 shifted to 2025.
    # "survey_key" is the place name the survey backend (Apps Script) knows.
    "HamiltonHowardBeach": {"name": "Hamilton and Howard Beach", "bfe_ft": 10.0, "freeboard_ft": 2.0,
                    "elev_min_shortfall_ft": 2.0,
                    "restrict_manuf": False, "mobile_homes_dominated": False,
                    "survey_key": "hamiltonhowardbeach", "protected": True, "state": "NY",
                    "target_years": [2025, 2040, 2055, 2075, 2100],
                    # NYS Part 490 (2024), New York City region, inches above
                    # 1995-2014 (centre 2004.5); decade values at mid-decade.
                    # P50 = Medium, P90 = High. tools/make_hhb_inputs.py reads it.
                    "slr": {"source": "NYS Part 490 (2024), New York City region", "units": "in",
                            "anchor_years": [2004.5, 2034.5, 2054.5, 2084.5, 2100.0],
                            "P50": [0, 9, 16, 30, 36], "P90": [0, 13, 23, 45, 65], "base_year": 2025},
                    "flood_levels": {"mhhw_ft": 3.2, "monthly_ft": 4.0, "pct10_ft": 7.7, "pct1_ft": 10.8},
                    "blurb": (
                        "Hamilton Beach and Howard Beach sit on the north shore of Jamaica Bay in Queens, "
                        "New York. Most homes stand a few feet above the daily high tide, so storm surge "
                        "reaches nearly every street and rising seas bring tidal flooding to the lowest blocks.")},
}

# ---------------------------------------------------------------------------
# Home report (Households and Businesses > My home)
# ---------------------------------------------------------------------------
REPORT_CONTACT = "Erfan Amini (ea3246@columbia.edu)"
REPORT_HORIZON_YEARS = (2040, 2055)        # used when the results include them
ADDRESS_SNAP_M = 40.0                       # max distance from the geocoded point to a building
ADDRESS_CANDIDATES_M = 60.0                 # other buildings offered when the nearest is not certain
HEX_MIN_BUILDINGS = 2                       # neighborhood maps: hexagons with fewer buildings are hidden
HEX_DEFAULT_SIZE_M = 160                    # hexagon width (flat to flat), metres

# ---------------------------------------------------------------------------
# Modules (audience-facing sections of the app)
# ---------------------------------------------------------------------------
MODULES = {
    "community": {
        "title": "Households and Businesses",
        "subtitle": "A report for your home, and neighborhood flood-risk maps",
        "icon": "🏠",
        "accent": "#0ea5e9",
        "blurb": ("Enter your address for a flood damage and adaptation report for your home, "
                  "and see how risk varies across neighborhoods."),
    },
    "planners": {
        "title": "Community Planning",
        "subtitle": "Building-level maps, damage, flood and road analysis",
        "icon": "🏛️",
        "accent": "#14b8a6",
        "blurb": ("Community-wide damage, flood and road maps under sea-level rise, and how "
                  "damage is distributed across the building stock."),
    },
    "developer": {
        "title": "Developer",
        "subtitle": "Data, curves and model runs",
        "icon": "🛠️",
        "accent": "#f59e0b",
        "blurb": ("Manage building inventories and settings, review the depth-damage curves, "
                  "and run the damage and adaptation model."),
    },
}

# ---------------------------------------------------------------------------
# Palette
# ---------------------------------------------------------------------------
NAVY = "#0f172a"
NAVY_2 = "#1e293b"
SKY = "#0ea5e9"
SKY_DARK = "#0284c7"
SLATE = "#64748b"
INK = "#0f172a"
PAPER = "#f8fafc"
LINE = "#e2e8f0"
