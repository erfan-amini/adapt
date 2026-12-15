"""Building values for many buildings at once: MOCEJ method 2 from NYC public data.

MOCEJ's second way to value a home is the price of similar homes nearby: the
neighborhood's average sale price per sq ft, from NYC Department of Finance
sales records, times the home's floor area. The app takes the land out and
the same wear NSI uses, so the value is the structure alone:

    structure = price per sq ft x lot floor area x this building's share of the
                lot's footprint area x building share of the lot's market value
                x NSI's kept share after wear
    content   = structure / 2 (the NSI rule for homes)

1-3 family homes only (NYC building classes A, B, C0), as in MOCEJ method 2.

These are the rules of the survey tool's 🏙 button (assets/nsi_tool.html,
estimateNycValue), run for a whole inventory with a few bulk queries instead
of four queries per building. The neighborhood inputs (price per sq ft, area
median land share, NSI wear points) come from the location's value kit,
data/_survey/<survey key>_value_kit.json, built by tools/make_nyc_value_kit.py.

Public data, looked up live on NYC Open Data:
    building footprints   5zhs-2jue  (tax lot of each building, footprint areas)
    PLUTO                 64uk-42ks  (building class, floor area, year built)
    property valuation    8y4t-faws  (NYC Finance land and total market values)

No geopandas: the point-in-footprint test is plain numpy, so the module runs
on Streamlit Community Cloud with the app's requirements.
"""
import concurrent.futures as _cf
import re
import time

import numpy as np
import pandas as pd
import requests

SODA = "https://data.cityofnewyork.us/resource/"
HOME_CLASS = re.compile(r"^(A|B|C0)")
SNAP_M = 15.0            # same as the 🏙 button: a footprint within 15 m when the point is outside all
PAD_DEG = 0.003          # footprint query box around the buildings (about 300 m), so whole lots are in it
PAGE = 50000
CHUNK = 150              # tax lots per PLUTO / NYC Finance query
KX = 111320.0            # m per degree of longitude at the equator
KY = 110540.0            # m per degree of latitude

STATUS_OK = "valued"
STATUS_NO = "not valued"

# Reasons, worded like the 🏙 button's messages.
R_NO_XY = "No longitude and latitude, so the building cannot be placed on the city map."
R_NO_FP = "No NYC building footprint within 15 m of this point, so the tax lot is unknown."
R_NO_BBL = "The building footprint here has no tax lot number."
R_NO_PLUTO = "The tax lot is not in PLUTO."
R_NOT_HOME = "Not a 1-3 family home (building class {cls}). This method covers homes only."
R_NO_AREA = "PLUTO has no floor area for the tax lot."
R_NO_WEAR = "No NSI homes nearby to take the wear from."


# ---------------------------------------------------------------------------
# NYC Open Data
# ---------------------------------------------------------------------------
def _get(ds, params, timeout=180):
    last = None
    for i in range(4):
        try:
            r = requests.get(SODA + ds + ".json", params=params, timeout=timeout)
            if r.ok:
                return r.json()
            last = RuntimeError(f"NYC Open Data ({ds}) answered {r.status_code}: {r.text[:200]}")
        except requests.RequestException as e:
            last = e
        time.sleep(2 * (i + 1))
    raise RuntimeError(f"NYC Open Data ({ds}) did not answer: {last}")


def _get_all(ds, where, select):
    """Every row, page by page (a large area can hold more than one page)."""
    rows, off = [], 0
    while True:
        part = _get(ds, {"$where": where, "$select": select, "$limit": PAGE, "$offset": off, "$order": ":id"})
        rows += part
        if len(part) < PAGE:
            return rows
        off += PAGE


def _chunks(seq, n=CHUNK):
    seq = sorted(set(seq))
    return [seq[i:i + n] for i in range(0, len(seq), n)]


def _map_chunks(fn, chunks):
    with _cf.ThreadPoolExecutor(max_workers=4) as ex:
        out = list(ex.map(fn, chunks))
    return [r for part in out for r in part]


# ---------------------------------------------------------------------------
# geometry (local metres around the area's centre; fine at neighborhood scale)
# ---------------------------------------------------------------------------
def _rings(geom):
    """GeoJSON (Multi)Polygon -> list of (n, 2) lon/lat arrays, outer rings and holes."""
    if not geom:
        return []
    t, c = geom.get("type"), geom.get("coordinates") or []
    polys = [c] if t == "Polygon" else (c if t == "MultiPolygon" else [])
    return [np.asarray(r, dtype=float)[:, :2] for p in polys for r in p if len(r) >= 3]


def _inside(px, py, rings):
    """Even-odd rule over all rings (holes count as outside)."""
    inside = False
    for r in rings:
        x, y = r[:, 0], r[:, 1]
        x2, y2 = np.roll(x, -1), np.roll(y, -1)
        cross = (y > py) != (y2 > py)
        with np.errstate(divide="ignore", invalid="ignore"):
            xi = x + (py - y) * (x2 - x) / (y2 - y)
        inside ^= bool(np.count_nonzero(cross & (px < xi)) % 2)
    return inside


def _dist(px, py, rings):
    """Distance from a point to the nearest ring edge."""
    best = np.inf
    for r in rings:
        a, b = r, np.roll(r, -1, axis=0)
        ab = b - a
        L2 = (ab ** 2).sum(axis=1)
        t = np.clip(((px - a[:, 0]) * ab[:, 0] + (py - a[:, 1]) * ab[:, 1]) / np.where(L2 > 0, L2, 1), 0, 1)
        d = np.hypot(a[:, 0] + t * ab[:, 0] - px, a[:, 1] + t * ab[:, 1] - py)
        best = min(best, float(d.min()))
    return best


def footprints(west, south, east, north):
    """NYC building footprints (feature code 2100, buildings) in a box, with their tax lot."""
    rows = _get_all("5zhs-2jue",
                    f"within_box(the_geom,{north},{west},{south},{east}) AND feature_code='2100'",
                    "the_geom,bin,mappluto_bbl,base_bbl,shape_area")
    fp = pd.DataFrame(rows)
    if fp.empty:
        return pd.DataFrame(columns=["bin", "bbl", "lot_bbl", "shape_area", "rings"])
    for c in ("the_geom", "bin", "mappluto_bbl", "base_bbl", "shape_area"):
        if c not in fp:
            fp[c] = None
    # Lot number: mappluto_bbl, else base_bbl (as the 🏙 button does). The lot's
    # total footprint area counts footprints whose mappluto_bbl is that lot.
    clean = lambda s: s.astype(str).str.replace(r"\.0$", "", regex=True).str[:10].where(s.notna())
    fp["lot_bbl"] = clean(fp["mappluto_bbl"])
    fp["bbl"] = fp["lot_bbl"].fillna(clean(fp["base_bbl"]))
    fp["shape_area"] = pd.to_numeric(fp["shape_area"], errors="coerce")
    fp["rings"] = [_rings(g) for g in fp["the_geom"]]
    return fp.drop(columns=["the_geom", "mappluto_bbl", "base_bbl"])


def match_points(points, fp):
    """For each point: the footprint it falls in, else the nearest one within 15 m.
    Returns (index into fp or -1, distance in m)."""
    n = len(points)
    idx, dist = np.full(n, -1), np.full(n, np.nan)
    if fp.empty or n == 0:
        return idx, dist
    lat0, lon0 = float(points.latitude.mean()), float(points.longitude.mean())
    kx = KX * np.cos(np.radians(lat0))
    to_xy = lambda lon, lat: ((lon - lon0) * kx, (lat - lat0) * KY)
    rings = [[np.column_stack(to_xy(r[:, 0], r[:, 1])) for r in rr] for rr in fp["rings"]]
    bx0 = np.array([min(r[:, 0].min() for r in rr) if rr else np.inf for rr in rings])
    bx1 = np.array([max(r[:, 0].max() for r in rr) if rr else -np.inf for rr in rings])
    by0 = np.array([min(r[:, 1].min() for r in rr) if rr else np.inf for rr in rings])
    by1 = np.array([max(r[:, 1].max() for r in rr) if rr else -np.inf for rr in rings])
    area = fp["shape_area"].fillna(np.inf).to_numpy()
    px_all, py_all = to_xy(points.longitude.to_numpy(float), points.latitude.to_numpy(float))
    for i, (px, py) in enumerate(zip(px_all, py_all)):
        if not (np.isfinite(px) and np.isfinite(py)):
            continue
        near = np.flatnonzero((bx0 - SNAP_M <= px) & (px <= bx1 + SNAP_M) &
                              (by0 - SNAP_M <= py) & (py <= by1 + SNAP_M))
        if not len(near):
            continue
        hit = [j for j in near if bx0[j] <= px <= bx1[j] and by0[j] <= py <= by1[j] and _inside(px, py, rings[j])]
        if hit:                                   # inside: the smallest footprint that holds the point
            j = min(hit, key=lambda k: area[k])
            idx[i], dist[i] = j, 0.0
            continue
        d = np.array([_dist(px, py, rings[j]) for j in near])
        k = int(np.argmin(d))
        if d[k] <= SNAP_M:
            idx[i], dist[i] = near[k], float(d[k])
    return idx, dist


def lot_records(bbls):
    """PLUTO building class, floor area, year built, basement code, and the
    building share of the lot's market value (NYC Finance, latest year on file)."""
    bbls = [b for b in set(bbls) if isinstance(b, str) and re.fullmatch(r"\d{10}", b)]
    cols = ["bbl", "bldgclass", "bldgarea", "yearbuilt", "bsmtcode", "bldg_share", "value_year"]
    if not bbls:
        return pd.DataFrame(columns=cols)
    pl = pd.DataFrame(_map_chunks(
        lambda c: _get("64uk-42ks", {"$where": f"bbl in({','.join(c)})", "$limit": PAGE,
                                     "$select": "bbl,bldgclass,bldgarea,yearbuilt,bsmtcode"}),
        _chunks(bbls)))
    if pl.empty:
        return pd.DataFrame(columns=cols)
    for c in ("bldgclass", "bldgarea", "yearbuilt", "bsmtcode"):
        if c not in pl:
            pl[c] = np.nan
    pl["bbl"] = pd.to_numeric(pl["bbl"], errors="coerce").astype("Int64").astype(str)
    for c in ("bldgarea", "yearbuilt", "bsmtcode"):
        pl[c] = pd.to_numeric(pl[c], errors="coerce")
    pl = pl.drop_duplicates("bbl")

    # NYC Finance: the lot's latest record (year, then period), as the 🏙 button does.
    # Recent years only, so the query stays small.
    sample = ",".join(repr(b) for b in sorted(bbls)[:25])
    latest = _get("8y4t-faws", {"$select": "max(year) AS y", "$where": f"parid in({sample})"})
    y = int(latest[0]["y"]) if latest and latest[0].get("y") else None
    if y:
        yrs = ",".join(f"'{v}'" for v in range(y - 3, y + 1))
        dv = pd.DataFrame(_map_chunks(
            lambda c: _get("8y4t-faws", {"$where": f"year in({yrs}) AND parid in({','.join(repr(b) for b in c)})",
                                         "$select": "parid,year,period,curmktland,curmkttot", "$limit": PAGE}),
            _chunks(bbls)))
    else:
        dv = pd.DataFrame()
    if not dv.empty:
        for c in ("year", "period", "curmktland", "curmkttot"):
            dv[c] = pd.to_numeric(dv[c], errors="coerce") if c in dv else np.nan
        dv = dv.sort_values(["year", "period"]).drop_duplicates("parid", keep="last")
        ok = dv["curmkttot"] > 0
        dv["bldg_share"] = np.where(ok, 1 - dv["curmktland"] / dv["curmkttot"].where(ok), np.nan)
        dv["value_year"] = dv["year"].where(ok)
        pl = pl.merge(dv[["parid", "bldg_share", "value_year"]], left_on="bbl", right_on="parid",
                      how="left").drop(columns="parid")
    else:
        pl["bldg_share"], pl["value_year"] = np.nan, np.nan
    return pl[cols]


def nsi_keep(kit, lat, lng, year):
    """NSI kept share after wear: median of the 9 nearby NSI homes (within 800 m)
    closest in age; homes built before 1975 count as 1975. Same rule as the 🏙 button."""
    w = np.asarray(kit.get("wear") or [], dtype=float)
    if w.ndim != 2 or len(w) < 3:
        return np.nan
    kx = KX * np.cos(np.radians(lat))
    d = np.hypot((w[:, 1] - lng) * kx, (w[:, 0] - lat) * KY)
    ok = d <= 800
    if ok.sum() < 3:
        return np.nan
    dy = np.abs(np.maximum(w[ok, 2], 1975) - max(year, 1975)) if year and year > 1800 else 0
    score = dy + d[ok] / 150
    top = np.sort(w[ok, 3][np.argsort(score, kind="stable")[:9]])
    return float(top[len(top) // 2])


# ---------------------------------------------------------------------------
# the run
# ---------------------------------------------------------------------------
def _add_note(out, i, text):
    n = out.at[i, "note"]
    out.at[i, "note"] = f"{n} {text}".strip() if n else text


def estimate(points, kit, progress=None):
    """MOCEJ method 2 structure and content values for every point.

    points: DataFrame with ID, longitude, latitude (and occupancy_type, if known,
    to flag non-residential buildings that sit on a home's tax lot).
    kit: the location's value kit.
    progress: optional callable(fraction 0-1, message).
    Returns one row per point: the inputs used, the value, and a status with
    the reason when a building is not valued. Raises RuntimeError when NYC
    Open Data cannot be reached."""
    say = progress or (lambda f, m: None)
    pts = points[["ID", "longitude", "latitude"]].copy().reset_index(drop=True)
    occ_of = (points["occupancy_type"].reset_index(drop=True).to_dict()
              if "occupancy_type" in points.columns else {})
    pts["longitude"] = pd.to_numeric(pts["longitude"], errors="coerce")
    pts["latitude"] = pd.to_numeric(pts["latitude"], errors="coerce")
    has_xy = pts.longitude.between(-180, 180) & pts.latitude.between(-90, 90) & \
        ~((pts.longitude == 0) & (pts.latitude == 0))

    out = pts.copy()
    for c in ("bin", "bbl", "bldgclass"):
        out[c] = None
    for c in ("snap_m", "bldgarea", "yearbuilt", "fp_share", "bldg_share", "value_year", "keep",
              "structure", "content"):
        out[c] = np.nan
    out["land_source"] = ""
    out["status"], out["reason"], out["note"] = STATUS_NO, "", ""
    out.loc[~has_xy, "reason"] = R_NO_XY
    if not has_xy.any():
        return out

    xy = pts[has_xy]
    say(0.05, "Building footprints and their tax lots (NYC Open Data)")
    fp = footprints(xy.longitude.min() - PAD_DEG, xy.latitude.min() - PAD_DEG,
                    xy.longitude.max() + PAD_DEG, xy.latitude.max() + PAD_DEG)
    say(0.35, f"Placing {len(xy):,} buildings on {len(fp):,} footprints")
    idx, dist = match_points(xy, fp)
    rows = xy.index.to_numpy()
    got = idx >= 0
    out.loc[rows[~got], "reason"] = R_NO_FP
    m = fp.iloc[idx[got]].reset_index(drop=True)
    r_got = rows[got]
    out.loc[r_got, "bin"] = m["bin"].to_numpy()
    out.loc[r_got, "bbl"] = m["bbl"].to_numpy()
    out.loc[r_got, "snap_m"] = np.round(dist[got], 1)
    # this footprint's share of all footprints on its lot (as the 🏙 button)
    tot = fp.groupby("lot_bbl")["shape_area"].sum()
    my_a = m["shape_area"].to_numpy(float)
    tot_a = m["bbl"].map(tot).to_numpy(float)
    share = np.where((my_a > 0) & (tot_a > 0), np.minimum(1.0, my_a / np.where(tot_a > 0, tot_a, 1)), 1.0)
    out.loc[r_got, "fp_share"] = share
    bad_bbl = ~m["bbl"].fillna("").str.fullmatch(r"\d{10}").to_numpy()
    out.loc[r_got[bad_bbl], "reason"] = R_NO_BBL

    # two inventory points on one footprint each get the whole footprint's value
    fp_key = pd.Series(idx[got], index=r_got)
    dup = fp_key.map(fp_key.value_counts()) > 1
    for i in dup[dup].index:
        _add_note(out, i, "Shares its footprint with another inventory point; each gets the full value.")

    say(0.45, "PLUTO and NYC Finance market values for each tax lot")
    lots = lot_records(out.loc[r_got[~bad_bbl], "bbl"].tolist())
    lk = lots.set_index("bbl")
    ok_rows = r_got[~bad_bbl]
    b = out.loc[ok_rows, "bbl"]
    in_pl = b.isin(lk.index)
    out.loc[ok_rows[~in_pl.to_numpy()], "reason"] = R_NO_PLUTO
    pr = ok_rows[in_pl.to_numpy()]
    for c in ("bldgclass", "bldgarea", "yearbuilt", "bldg_share", "value_year"):
        out.loc[pr, c] = out.loc[pr, "bbl"].map(lk[c]).to_numpy()

    say(0.85, "NSI wear and values")
    land_med = float(kit.get("land_median", 0.2))
    ppsf = float(kit["ppsf"])
    for i in pr:
        cls = out.at[i, "bldgclass"]
        cls = "" if cls is None or (isinstance(cls, float) and np.isnan(cls)) else str(cls).strip()
        area = out.at[i, "bldgarea"]
        if not HOME_CLASS.match(cls):
            out.at[i, "reason"] = R_NOT_HOME.format(cls=cls or "unknown")
            continue
        if not (area > 0):
            out.at[i, "reason"] = R_NO_AREA
            continue
        bs = out.at[i, "bldg_share"]
        if pd.notna(bs):
            vy = out.at[i, "value_year"]
            out.at[i, "land_source"] = f"city {int(vy)} values" if pd.notna(vy) else "city values"
        else:
            bs = 1 - land_med
            out.at[i, "bldg_share"] = bs
            out.at[i, "land_source"] = "area median"
        yb = out.at[i, "yearbuilt"]
        keep = nsi_keep(kit, out.at[i, "latitude"], out.at[i, "longitude"], int(yb) if pd.notna(yb) else 0)
        if not np.isfinite(keep):
            out.at[i, "reason"] = R_NO_WEAR
            continue
        s = float(np.floor(ppsf * area * out.at[i, "fp_share"] * bs * keep + 0.5))   # Math.round, as the button
        out.at[i, "keep"] = keep
        out.at[i, "structure"] = s
        out.at[i, "content"] = float(np.floor(s / 2 + 0.5))
        out.at[i, "status"], out.at[i, "reason"] = STATUS_OK, ""
        occ = occ_of.get(i)
        occ = "" if occ is None or (isinstance(occ, float) and np.isnan(occ)) else str(occ).strip().upper()
        if occ and occ != "NAN" and not occ.startswith("RES"):
            _add_note(out, i, f"Inventory occupancy is {occ}, but its tax lot is a home (class {cls}); check it.")
    say(1.0, "Done")
    return out
