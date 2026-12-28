# ADAPT

Assessment of Damage and Adaptation Planning Tool. Center for Climate Systems Research,
The Climate School, Columbia University.

ADAPT estimates flood damage to every building in a coastal community under
sea-level rise, and compares what each adaptation measure would save. The app
has three modules behind a landing page:

| Module | For | Pages |
|---|---|---|
| Households and Businesses | residents, businesses, property owners | My home (address lookup and home report with PDF), Neighborhood maps (hexagon summaries, no single home shown) |
| Community Planning | planners, agencies, community leaders | Community overview (summary, trends, damage distributions), Dynamic maps (damage bins, adaptation effectiveness, flood occurrences, flood map, road map), Building-specific reports |
| Developer | the project team | Data and settings, Building attribute data, Fragility curves, Run the model |

The sidebar also holds **Ask ADAPT AI**, a chat assistant that answers questions about the
tool, the methods and the selected community. It needs a free API key in the secrets
(`[assistant]`, Google AI Studio recommended); without one the panel is hidden. What it
knows is `docs/assistant_knowledge.md`, this README, and the settings and summary
numbers of the selected community.

Address lookup (My home) geocodes the typed address with OpenStreetMap Nominatim, then
the US Census Bureau geocoder, and snaps it to the nearest inventory building within
40 m; the person confirms the building on an aerial photo. No key is needed. The home
report uses the median (P50) as the expected damage and P05 to P95 as the range, and
adds the modeled sea-level rise to present-day flood levels set per community in
Data and settings (`flood_levels`).

Access: when any location is flagged `protected` in `data/locations.json` (all four by
default), the landing page stays open and every section asks for the access password; one
entry opens all sections and locations for the session. The password is checked against `[access] password` in Streamlit secrets when it is set,
and otherwise by the NSI survey backend (Apps Script), which keeps it in its script
properties (`SURVEY_PASSWORD`). The password is never written in the code. A correct entry
is passed to the survey tool (Building attribute data), which sends it with every request to the backend; the
backend refuses requests without it. The Developer module also asks for
`[developer] password` when one is set.

The damage and adaptation model runs inside the app (`adapt_core/engine.py`),
a validated port of the MATLAB pipeline `AAA___Main_v14.m`. MATLAB is no
longer needed. Since December 2026 the engine adds a ground check: a year
adds damage only when that year's maximum water level is above the ground
elevation at the building (Run the model can switch it off to reproduce the
MATLAB results).

Since 28 December 2026 (engine 1.2) each building is scored in its own FEMA
flood zone, and one-family homes use the US Army Corps of Engineers generic
curves of 2000 and 2003, the curves of FEMA's benefit-cost analysis. Zones A,
AE and X have no waves and use the same curves, so a home in zone X that floods
in the model is scored like zone A. Homes in wave zones (Coastal A, V) use
FEMA's 2011 expert-panel curves by foundation; every other building uses the
Hazus default of its zone. `RunSettings(flood_zone="Coastal A",
curve_set="FAST")` reproduces the earlier runs. Zones come from
`tools/make_flood_zones.py`.

Since engine 1.3 (28 December 2026) the building value is the cost to rebuild, NSI's
value before wear, as in FEMA's benefit-cost analysis. The inventory files still hold NSI's value
after wear; `adapt_core/inventory.py` divides it by the share NSI kept
(`<Slug>_nsi_wear.csv`, from `tools/make_nsi_wear.py`) when the model runs and
when the pages load. Run the model can switch back to the value after wear.

My home lets residents correct their home's data (cost to rebuild, stories,
basement, elevations...) and reruns the model for that home only
(`adapt_core/home_edits.py`). Corrections are saved as new rows in a separate
`HomeEdits_<location>` tab of the survey sheet (`docs/backend/home_edits.gs`
must be added to the Apps Script once); the team's building rows and the
inventory files are never changed, and the original can always be used again.
The project team approves corrections on Data and settings > Home edits. The next
run of that community uses the approved ones and saves them, without address or
note, as `<Slug>_approved_home_edits.csv`.

Tests: `python tests/test_ground_check.py` and
`python tests/test_zones_and_curves.py`, `python tests/test_home_edits.py` and
`python tests/test_engine_vs_matlab.py` (MATLAB results kept in
`tests/matlab_ref/`).

## Layout

```
app.py                     entry point: navigation, sidebar, page runner
adapt_core/
  config.py                paths, constants, location defaults, modules, palette
  engine.py                damage and adaptation engine (port of AAA___Main_v14.m)
  bundle.py                result-bundle discovery and loading
  analysis.py              map data preparation and aggregation
  terrain.py               USGS 3DEP terrain, bathtub flooding, basemaps, OSM roads
  mapexport.py             publication-quality map export
  charts.py                shared Plotly builders
  fragility.py             FEMA/Hazus curve explorer
  home_edits.py            My home: corrected home data, saved versions, rerun of one home, team approval
  inventory.py             the inventory as the model reads it: value before wear, approved corrections
  ui.py                    theme, page header, cards, developer gate, location registry
  github_sync.py           publish files to the GitHub repo
  geocode.py               address geocoding (Nominatim, US Census), FEMA flood zone lookup
  home_report.py           the home report numbers and PDF
  assistant.py             the Ask ADAPT chat panel (Gemini, Groq, OpenRouter, OpenAI-compatible)
views/
  home.py                  landing page
  community/               my_home.py, neighborhood.py
  planners/                overview.py, dynamic_maps.py (+ _terrain_views.py for the flood and
                           road views), my_building.py, building_depth.py, distributions.py
  developer/               data.py, nsi_survey.py, curves.py, run_model.py
docs/assistant_knowledge.md  what the assistant knows; edit when methods or pages change
data/
  _curves/                 Army Corps generic curves and FEMA/Hazus FAST tables (shared)
  _survey/                 survey tool support data, e.g. <slug>_ground_3dep.csv (USGS 3DEP ground
                           per building for the ground-elevation flags; tools/make_ground_3dep.py)
  <Location>/              one folder per location (inputs + results, see below)
  locations.json           per-location settings edited in the Developer module
assets/                    logo.png, nsi_tool.html (field survey tool)
tests/                     test_engine_vs_matlab.py
```

### Per-location folder `data/<Slug>/`

Inputs

- `DDD___<Slug>___NSI.xlsx` building inventory (id, occupancy_type, number_of_stories,
  foundation_type, foundation_height, ground_elevation, structure_value, content_value,
  longitude, latitude, ...)
- `DDD___<Slug>_MC_annual_max_waterlevels_P50.csv` and `_P90.csv`: `Year`, `MC_0001` ... `MC_1000`
- `<Slug>_flood_zones.csv`: FEMA flood zone of every building (tools/make_flood_zones.py)
- `<Slug>_nsi_wear.csv`: share of the rebuild cost NSI kept after wear (tools/make_nsi_wear.py)
- `<Slug>_approved_home_edits.csv` (optional): owner corrections used in the last run
- `<Slug>_osm_roads.json` (optional) saved OpenStreetMap roads for the Road map view

Results (written by the engine)

- `<Slug>_metadata.csv`, `<Slug>_bldg_lookup.csv`, `<Slug>_bldg_CumulativeDamage.csv`,
  `<Slug>_CumulativeDamage_categories.csv`, `<Slug>_skipped_buildings.csv`,
  `<Slug>_occupancy_fallback.csv`, `<Slug>_missing_values.csv`

The legacy flat layout (all files next to `app.py`) is still read.

## Run locally

```
pip install -r requirements.txt
streamlit run app.py
```

Copy `.streamlit/secrets.toml.example` to `.streamlit/secrets.toml` to change the
access password, gate the Developer module, or add a GitHub token so the Developer
module can publish results. On Streamlit Community Cloud paste the same contents into the
app's Secrets box.

## Running the model

Developer → Run the model. Inputs are read from `data/<Slug>/`, settings from
`data/locations.json`, curves from `data/_curves/`. The run writes the result
bundle, offers it as a zip, and can commit it to GitHub; Streamlit Cloud then
redeploys with the new numbers. Mastic Beach (6,362 buildings) takes about
80 s on a laptop and uses about 300 MB of memory.

Buildings without a structure or content value are kept in the inventory with
no damage estimate (as MATLAB did) but are excluded from community totals, so
the category totals no longer carry NaN.

## Validation

`python tests/test_engine_vs_matlab.py Pamunkey Shinnecock` compares the engine
with the MATLAB bundles: for every building with identical inputs, all 23
percentiles of every action match to machine precision. The test runs with the
ground check off, one Coastal A zone and the FAST curves, which are the MATLAB
v14 rules. The Pamunkey and Shinnecock
MATLAB results are kept in `tests/matlab_ref/`. The Mastic Beach MATLAB results
(60 MB) are not copied there; they are in git history, in the commit before the
21 December 2026 rerun.
