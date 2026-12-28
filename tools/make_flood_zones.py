"""FEMA flood zone at every building -> data/<Slug>/<Slug>_flood_zones.csv

Run:  python tools/make_flood_zones.py [Slug ...]      (default: every location)
Needs: requests, shapely, pandas, openpyxl. Not needed by the app itself.

Source: FEMA National Flood Hazard Layer (NFHL) map service.
  - Flood hazard zones and the Limit of Moderate Wave Action (LiMWA).
  - The effective map, except New York City (Hamilton and Howard Beach), where
    the 2015 preliminary map is used: the NYC Building Code uses it because it
    is stricter than the 2007 effective map, and the BFE of that location
    already comes from it. The effective NYC map has no LiMWA.

One row per building:
  BuildingID, longitude, latitude
  flood_zone   "VE", "Coastal A", "AE", "A", "AO", "AH", "X 0.2%", "X"
  bfe_ft       FEMA base flood elevation at the building, blank when none
  map          "effective" or "preliminary"

"Coastal A" is the part of an AE zone on the water side of the LiMWA, where the
100-year flood carries waves of 1.5 to 3 ft. FEMA draws only the line, so the
AE polygons are cut along it here, and a piece is on the water side when it
shares a boundary with a VE zone (see `wave_pieces`).
"""
import datetime as dt
import json
import os
import sys
import time

import pandas as pd
import requests
from shapely.geometry import Point, box, shape
from shapely.ops import polygonize, unary_union
from shapely.strtree import STRtree

HERE = os.path.dirname(os.path.abspath(__file__))
ROOT = os.path.dirname(HERE)
DATA = os.path.join(ROOT, "data")
BASE = "https://hazards.fema.gov/arcgis/rest/services/"
MAPS = {"effective": (BASE + "public/NFHL/MapServer", 28, 19),
        "preliminary": (BASE + "PrelimPending/Prelim_NFHL/MapServer", 21, 19)}
USE_PRELIMINARY = ("HamiltonHowardBeach",)
CACHE = os.environ.get("NFHL_CACHE", "")
UA = {"User-Agent": "ADAPT flood risk tool (Columbia University; contact ea3246@columbia.edu)"}


def _get(url, params, tries=6):
    err = None
    for k in range(tries):
        try:
            r = requests.get(url, params=params, headers=UA, timeout=120)
            r.raise_for_status()
            j = r.json()
            if "error" in j:
                raise RuntimeError(str(j["error"]))
            return j
        except Exception as e:                       # the service returns 500 now and then
            err = e
            time.sleep(2 * (k + 1))
    raise RuntimeError(f"{url}: {err}")


def _features(base, layer, bounds, fields):
    """Every feature of a layer that touches the bounds, fetched one object at
    a time (large requests fail on this service)."""
    url = f"{base}/{layer}/query"
    ids = _get(url, {"geometry": ",".join(f"{v:.6f}" for v in bounds), "geometryType": "esriGeometryEnvelope",
                     "inSR": 4326, "spatialRel": "esriSpatialRelIntersects", "where": "1=1",
                     "returnIdsOnly": "true", "f": "json"}).get("objectIds") or []
    out = []
    for i in ids:
        cf = os.path.join(CACHE, f"{base.split('/')[-2]}_{layer}_{i}.json") if CACHE else ""
        if cf and os.path.exists(cf):
            with open(cf, encoding="utf-8") as fh:
                j = json.load(fh)
        else:
            j = _get(url, {"objectIds": i, "outFields": fields, "returnGeometry": "true", "outSR": 4326,
                           "geometryPrecision": 7, "f": "geojson"})
            if cf:
                with open(cf, "w", encoding="utf-8") as fh:
                    json.dump(j, fh)
        out += [f for f in j.get("features", []) if f.get("geometry")]
    return out


def wave_pieces(ae, ve, limwa, frame):
    """Cut the AE area along the LiMWA. Returns [(polygon, is_water_side,
    length on the LiMWA, length on a VE zone)] for the pieces that touch the line."""
    if limwa is None or limwa.is_empty or ae.is_empty:
        return []
    near_l, near_v = limwa.buffer(2e-6), ve.buffer(2e-6)
    out = []
    for p in polygonize(unary_union([ae.boundary, limwa.intersection(frame), frame.boundary])):
        if not ae.contains(p.representative_point()):
            continue
        tl = p.boundary.intersection(near_l).length
        if tl <= 1e-5:
            continue
        tv = p.boundary.intersection(near_v).length
        out.append((p, tv > 0.3 * tl, tl, tv))
    return out


def run(slug, verbose=True):
    folder = os.path.join(DATA, slug)
    inv = pd.read_excel(os.path.join(folder, f"DDD___{slug}___NSI.xlsx"))
    inv.columns = [str(c).strip().lower() for c in inv.columns]
    lon, lat = pd.to_numeric(inv["longitude"], errors="coerce"), pd.to_numeric(inv["latitude"], errors="coerce")
    ok = lon.notna() & lat.notna()
    b = (lon.min() - .004, lat.min() - .004, lon.max() + .004, lat.max() + .004)
    which = "preliminary" if slug in USE_PRELIMINARY else "effective"
    base, lz, ll = MAPS[which]
    Z = _features(base, lz, b, "OBJECTID,FLD_ZONE,ZONE_SUBTY,STATIC_BFE,V_DATUM,DFIRM_ID")
    L = _features(base, ll, b, "OBJECTID")
    polys = [(shape(f["geometry"]).buffer(0), f["properties"]) for f in Z]
    frame = box(*b)
    ae = unary_union([g for g, p in polys if p["FLD_ZONE"] == "AE"]).intersection(frame)
    ve = unary_union([g for g, p in polys if str(p["FLD_ZONE"]).startswith("V")])
    limwa = unary_union([shape(f["geometry"]) for f in L]) if L else None
    pieces = wave_pieces(ae, ve, limwa, frame)
    water = [p for p, w, _, _ in pieces if w]
    tree, wtree = STRtree([g for g, _ in polys]), STRtree(water) if water else None

    rows = []
    for bid, x, y, good in zip(inv["id"], lon, lat, ok):
        z, bfe = "", None
        if good:
            pt = Point(x, y)
            hit = [polys[i][1] for i in tree.query(pt) if polys[i][0].covers(pt)]
            if hit:
                h = hit[0]
                z = str(h["FLD_ZONE"]).strip()
                if z == "X" and "0.2" in (h.get("ZONE_SUBTY") or ""):
                    z = "X 0.2%"
                if z == "AE" and wtree is not None and any(water[i].covers(pt) for i in wtree.query(pt)):
                    z = "Coastal A"
                v = h.get("STATIC_BFE")
                if v is not None and float(v) > -9000 and str(h.get("V_DATUM") or "").upper() in ("NAVD88", ""):
                    bfe = float(v)
        rows.append((bid, x, y, z, bfe, which))
    out = pd.DataFrame(rows, columns=["BuildingID", "longitude", "latitude", "flood_zone", "bfe_ft", "map"])
    out.to_csv(os.path.join(folder, f"{slug}_flood_zones.csv"), index=False)
    if verbose:
        print(f"{slug}: {len(out)} buildings, {which} map, {len(Z)} zone polygons, {len(L)} LiMWA lines, "
              f"retrieved {dt.date.today()}")
        print("  ", out.flood_zone.replace("", "(not mapped)").value_counts().to_dict(),
              "| datum", sorted({str(p.get("V_DATUM")) for _, p in polys}), "| BFE", out.bfe_ft.value_counts().to_dict())
    return out, polys, pieces, limwa


if __name__ == "__main__":
    for s in sys.argv[1:] or sorted(d for d in os.listdir(DATA) if not d.startswith(("_", ".")) and
                                    os.path.isdir(os.path.join(DATA, d))):
        run(s)
