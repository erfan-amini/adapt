"""My home: residents correct their home's data and rerun the model for that home only.

Where the edits go
    The survey backend (the Google Apps Script over the "NSI Survey Data"
    sheet) keeps them in a separate tab per community, HomeEdits_<location>
    (docs/backend/home_edits.gs). Every save adds a row; no row is ever changed
    or removed, and the team's building rows (Surveys_<location>) and the app's
    inventory file are not touched. So the original is always there: going back
    to it adds one more row with status "original".

What the edits change
    Only the report of that home. The engine runs for the one building with the
    same settings, water levels and FEMA zone as the community run. Community
    totals and maps keep the project's data until the team approves the edit
    (Developer > Data and settings > Home edits). Approved edits go into the next
    community run: approved_table() turns them into the small table that
    adapt_core/inventory.py puts on top of the inventory.
"""
import datetime as _dt
import json
import re
import urllib.request

import numpy as np
import pandas as pd

from adapt_core import config as C
from adapt_core import engine as E
from adapt_core.bundle import PER_BLDG_PCT_KEEP

EDITED, ORIGINAL = "edited", "original"
APPROVED, REJECTED = "approved", "rejected"
FIELDS = ["occupancy_type", "number_of_stories", "foundation_type", "foundation_height", "ground_elevation",
          "structure_value", "content_value", "year_built", "area"]
NUMERIC = [f for f in FIELDS if f not in ("occupancy_type", "foundation_type")]
LABELS = {"occupancy_type": "Home type", "number_of_stories": "Stories", "foundation_type": "Foundation",
          "foundation_height": "First floor above the ground (ft)", "ground_elevation": "Ground elevation (ft)",
          "structure_value": "Building value", "content_value": "Contents", "year_built": "Year built",
          "area": "Floor area (sq ft)"}
HOME_TYPES = {"RES1": "One-family home", "RES3A": "Two-family home", "RES3B": "Home with 3 or 4 families",
              "RES2": "Manufactured (mobile) home"}
FOUNDATIONS = {"S": "Slab", "C": "Crawl space", "P": "Piers", "I": "Piles", "W": "Solid wall", "F": "Fill"}
LIMITS = {"number_of_stories": (1, 60), "foundation_height": (0, 25), "ground_elevation": (-5, 200),
          "structure_value": (1000, 100_000_000), "content_value": (0, 100_000_000), "year_built": (1600, 2100),
          "area": (50, 1_000_000)}


# ---------------------------------------------------------------------------
# the home's data
# ---------------------------------------------------------------------------
def _num(v):
    try:
        f = float(v.replace(",", "").replace("$", "") if isinstance(v, str) else v)
        return f if np.isfinite(f) else None
    except (TypeError, ValueError):
        return None


def current_values(row):
    """The editable fields of a building row, cleaned."""
    out = {}
    for f in FIELDS:
        v = row.get(f)
        if f in NUMERIC:
            out[f] = _num(v)
        else:
            out[f] = "" if v is None or (isinstance(v, float) and np.isnan(v)) else str(v).strip()
    return out


def type_code(occupancy):
    """'RES1-2SWB' -> 'RES1'; types not offered in the form keep their own code."""
    o = str(occupancy or "").strip().upper()
    return next((k for k in HOME_TYPES if o.startswith(k)), o)


def has_basement(values):
    return values.get("foundation_type", "").upper() == "B" or "WB" in str(values.get("occupancy_type", "")).upper()


def occupancy_code(code, stories, basement, split_level=False):
    """Occupancy code the engine reads, e.g. RES1-2SWB."""
    if code != "RES1":
        return code
    s = "SL" if split_level else f"{int(min(3, max(1, round(float(stories or 1)))))}S"
    return f"RES1-{s}{'WB' if basement else 'NB'}"


def check(values):
    """Problems that stop a rerun, as sentences for the resident."""
    bad = []
    for f, (lo, hi) in LIMITS.items():
        v = values.get(f)
        if v is None:
            if f in ("year_built", "area"):
                continue
            bad.append(f"{LABELS[f]} is missing.")
        elif not lo <= float(v) <= hi:
            bad.append(f"{LABELS[f]} should be between {lo:,} and {hi:,}.")
    return bad


def changes(before, after):
    """[(label, old text, new text)] of the fields that differ."""
    out = []
    for f in FIELDS:
        a, b = before.get(f), after.get(f)
        if not _differs(f, a, b):
            continue
        if show(f, a) == show(f, b):      # reads the same: cents, or a finer code (RES1 -> RES1-2SNB)
            continue
        out.append((LABELS[f], show(f, a), show(f, b)))
    return out


def show(field, v):
    if v is None or v == "":
        return "blank"
    if field in ("structure_value", "content_value"):
        return f"${float(v):,.0f}"
    if field == "occupancy_type":
        c = type_code(v)
        base = HOME_TYPES.get(c, str(v))
        return base + (", with basement" if "WB" in str(v).upper() else "")
    if field == "foundation_type":
        return "Basement" if str(v).upper() == "B" else FOUNDATIONS.get(str(v).upper(), str(v))
    if field in ("number_of_stories", "year_built"):
        return f"{float(v):.0f}"
    return f"{float(v):,.0f}" if field == "area" else f"{float(v):.1f}"


# ---------------------------------------------------------------------------
# rerun for one home
# ---------------------------------------------------------------------------
def _settings(loc_entry, slug):
    m = (loc_entry or {}).get("metadata") or {}

    def num(k, d):
        v = _num(m.get(k))
        return d if v is None else v
    years = m.get("TARGET_YEARS") or C.TARGET_YEARS_DEFAULT
    zone = m.get("FLOOD_ZONE") or C.FLOOD_ZONE_DEFAULT
    return E.RunSettings(
        location=slug, bfe_ft=float(loc_entry["bfe_ft"]), freeboard_ft=float(loc_entry["freeboard_ft"]),
        elev_min_shortfall_ft=num("ELEV_MIN_SHORTFALL_FT", C.ELEV_MIN_SHORTFALL_FT_DEFAULT),
        one_story_add_story=str(m.get("ONE_STORY_ADD_STORY", "1")) == "1",
        util_repl_usd=num("UTIL_REPL_USD", C.UTIL_REPL_USD_DEFAULT), story_h_ft=num("STORY_H_FT", C.STORY_H_FT_DEFAULT),
        target_years=[int(y) for y in years], ground_check=str(m.get("GROUND_CHECK", "1")) == "1",
        flood_zone=zone, curve_set=m.get("CURVE_SET") or C.CURVE_SET_DEFAULT,
        value_basis=m.get("VALUE_BASIS") or C.VALUE_AFTER_WEAR)


def rerun(loc_entry, building_id, values, curves):
    """Run the model for one building with `values`. Returns a copy of the
    community entry whose rows for that building are the new ones."""
    attrs, bl, wl = loc_entry["bldg_attrs"], loc_entry["buildings"], loc_entry["water_levels"]
    is_me = attrs["id"].astype(int) == int(building_id)
    row = attrs[is_me].iloc[0].copy()
    for f in FIELDS:
        row[f] = values.get(f)
    nsi = pd.DataFrame([{"ID": int(building_id), **{f: row.get(f) for f in FIELDS},
                         "longitude": row.get("longitude"), "latitude": row.get("latitude")}])
    zone = row.get("FloodZone")
    zone = "" if zone is None or (isinstance(zone, float) and np.isnan(zone)) else str(zone)
    res = E.run_location(nsi, wl["50th-percentile_mc"], wl["90th-percentile_mc"], curves,
                         _settings(loc_entry, loc_entry.get("location_slug", "")),
                         zones=pd.DataFrame({"BuildingID": [int(building_id)], "flood_zone": [zone]}))
    if res.n_processed != 1 or len(res.missing_values):
        raise ValueError("The model could not score this home with these values.")
    lk = res.bldg_lookup.iloc[0]
    for k in ("SOID", "FFE_ft", "DFE_Status", "ManufRestriction", "ElevationEligible", "OneStoryAddStory", "FloodZone",
              "StructureCurve", "ContentCurve"):
        row[k] = lk[k]
    new_attrs = pd.concat([attrs[~is_me], row.to_frame().T], ignore_index=True)
    d = res.bldg_cumdmg.rename(columns={"BuildingID": "id", **{p: f"CumEAD_{p}" for p in PER_BLDG_PCT_KEEP}})
    d["TargetYear"] = d["TargetYear"].astype(int)
    d = d[["id", "TargetYear", "Action", "SLR"] + [f"CumEAD_{p}" for p in PER_BLDG_PCT_KEEP]]
    out = dict(loc_entry)
    out["bldg_attrs"] = new_attrs
    out["buildings"] = d              # the report reads only this home's rows (and the list of years)
    return out


# ---------------------------------------------------------------------------
# saved versions (survey backend)
# ---------------------------------------------------------------------------
class BackendError(RuntimeError):
    """The sheet did not take or return the edits; the message is for the page."""


def survey_location(slug, cfg):
    return (cfg or {}).get("survey_key") or re.sub(r"[^a-z0-9]", "", str(slug).lower())


def _post(payload, key, timeout=25):
    if not key:
        raise BackendError("This session has no project password, so edits cannot be saved to the sheet.")
    req = urllib.request.Request(C.SURVEY_API_URL, method="POST", data=json.dumps({**payload, "key": key}).encode(),
                                 headers={"Content-Type": "text/plain;charset=utf-8"})
    try:
        with urllib.request.urlopen(req, timeout=timeout) as r:
            out = json.loads(r.read().decode("utf-8") or "{}")
    except Exception as e:
        raise BackendError("The data sheet did not answer. Try again in a minute.") from e
    err = str(out.get("error") or "") if isinstance(out, dict) else "unexpected answer"
    if err.startswith("Unknown action"):          # the script in the sheet is older than this app
        raise BackendError("The data sheet is not set up for home edits yet (docs/backend/home_edits.gs).")
    if err:
        raise BackendError(f"The data sheet refused the request: {err}")
    return out


def read_versions(location, building_id, key):
    """Saved versions of one home, oldest first."""
    rows = _post({"action": "readHomeEdits", "location": location, "ID": str(int(building_id))}, key).get("rows") or []
    return sorted((_version(r) for r in rows), key=lambda x: x["version"])


def _version(r):
    """One row of the sheet as a version."""
    v = {f: (_num(r.get(f)) if f in NUMERIC else str(r.get(f) or "")) for f in FIELDS}
    try:
        before = json.loads(r.get("original") or "{}") or {}
    except ValueError:
        before = {}
    return {"id": int(_num(r.get("ID")) or 0), "version": int(_num(r.get("version")) or 0),
            "saved_at": str(r.get("saved_at") or ""), "status": str(r.get("status") or EDITED),
            "note": str(r.get("note") or ""), "address": str(r.get("address") or ""), "values": v,
            "before": {f: before.get(f) for f in FIELDS}, "review": str(r.get("review") or ""),
            "reviewed_at": str(r.get("reviewed_at") or ""), "reviewer": str(r.get("reviewer") or "")}


# ---------------------------------------------------------------------------
# approval by the project team
# ---------------------------------------------------------------------------
def list_versions(location, key):
    """Every saved version of every home of a community, by home and version."""
    rows = _post({"action": "listHomeEdits", "location": location}, key).get("rows") or []
    return sorted((_version(r) for r in rows), key=lambda x: (x["id"], x["version"]))


def review_version(location, building_id, version, decision, reviewer, key):
    """Record the team's decision (APPROVED, REJECTED, or "" to take it back)."""
    _post({"action": "reviewHomeEdit", "location": location, "ID": str(int(building_id)), "version": int(version),
           "review": decision, "reviewer": str(reviewer or "")[:80],
           "reviewed_at": _dt.datetime.now(_dt.timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")}, key)


def approved_table(versions):
    """The approved corrections: one row per home, only the fields that change.

    A later approved version replaces an earlier one of the same home. A field
    counts as changed when it differs from the data the owner started from."""
    acc = {}
    for v in sorted(versions, key=lambda x: (x["id"], x["version"])):
        if v["review"] != APPROVED:
            continue
        old = acc.get(v["id"], {"fields": {}})
        fields = set(old["fields"]) | {f for f in FIELDS if _differs(f, v["before"].get(f), v["values"].get(f))}
        acc[v["id"]] = {"version": v["version"], "approved_at": v["reviewed_at"][:10],
                        "fields": {f: v["values"].get(f) for f in fields}}
    rows = [{"ID": i, "version": a["version"], "approved_at": a["approved_at"],
             **{f: a["fields"].get(f) for f in FIELDS}} for i, a in sorted(acc.items()) if a["fields"]]
    return pd.DataFrame(rows, columns=["ID", "version", "approved_at"] + FIELDS)


def waiting(versions):
    """The last version of every home that the team has not looked at yet."""
    last, had = {}, set()
    for v in sorted(versions, key=lambda x: (x["id"], x["version"])):
        last[v["id"]] = v
        if v["review"] == APPROVED:
            had.add(v["id"])
    # Going back to the original matters only when an earlier version was approved.
    return [v for v in last.values() if not v["review"] and (v["status"] == EDITED or v["id"] in had)]


def _differs(f, a, b):
    if f in NUMERIC:
        a, b = _num(a), _num(b)
        return not (a is None and b is None or (a is not None and b is not None and abs(a - b) < 0.005))
    return str(a or "").upper() != str(b or "").upper()


def save_version(location, building_id, values, before, status, note, address, key):
    """Add one row to the home's history. Returns the saved version."""
    now = _dt.datetime.now(_dt.timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")
    data = {"ID": str(int(building_id)), "saved_at": now, "status": status, "note": str(note or "")[:300],
            "address": str(address or "")[:200], "original": json.dumps(before, sort_keys=True),
            **{f: ("" if values.get(f) is None else values.get(f)) for f in FIELDS}}
    out = _post({"action": "saveHomeEdit", "location": location, "data": data}, key)
    return {"version": int(out.get("version") or 0), "saved_at": now, "status": status, "note": data["note"],
            "values": dict(values), "review": ""}


def when(iso):
    """'2026-12-28T06:40:00Z' -> 'Dec 28, 2026'."""
    try:
        return _dt.datetime.strptime(iso[:10], "%Y-%m-%d").strftime("%b %d, %Y").replace(" 0", " ")
    except ValueError:
        return iso
