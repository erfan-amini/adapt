"""Developer: the depth-damage curves in use, by building type and FEMA zone, and the Hazus library."""
import os

import numpy as np
import pandas as pd
import streamlit as st

from adapt_core import config as C
from adapt_core import ui
from adapt_core.engine import DamageCurves, ENGINE_VERSION, nsi_to_soid


@st.cache_resource(show_spinner=False)
def _curves(version):              # version: a new engine must not get the old tables back
    return DamageCurves(C.CURVES_DIR)


def render(ctx):
    ui.page_header(
        "Fragility curves",
        "The depth-damage curves behind the damage model: which curve every building type in the selected "
        "location is scored with, by its FEMA flood zone, and a browser of the full FEMA/Hazus library.",
        module_key="developer", location=ctx.location_name,
    )
    st.markdown(
        "- **One-family homes, no waves (zones A, AE, X):** US Army Corps of Engineers generic curves, 2000 (no "
        "basement) and 2003 (with basement), the curves of FEMA's benefit-cost analysis. Contents damage is a "
        "percent of the structure value; the model applies it to the contents value (half the structure value).\n"
        "- **One-family homes with waves (Coastal A, V):** FEMA's 2011 expert-panel curves, by foundation.\n"
        "- **Other buildings:** the Hazus default of their zone.")
    _assigned(ctx)
    st.markdown("---")
    st.subheader("FEMA/Hazus curve library")
    ctx.render_fragility_curves(building_row=None, ctx="frag_main")


def _assigned(ctx):
    st.subheader(f"Curves assigned to the buildings in {ctx.location_name}")
    attrs = (ctx.loc_entry or {}).get("bldg_attrs")
    if attrs is None or attrs.empty:
        st.info("No building inventory loaded for this location.")
        return
    if not all(os.path.exists(os.path.join(C.CURVES_DIR, f)) for f in
               ("army_corps_generic.csv", "flBldgStructDmgFinal.csv", "flBldgStructDmgFn.csv", "flBldgContDmgFinal.csv", "flBldgContDmgFn.csv")):
        st.warning(f"Curve tables not found in `{os.path.relpath(C.CURVES_DIR, C.APP_ROOT)}`.")
        return
    cur = _curves(ENGINE_VERSION)
    rows = []
    g = attrs.copy()
    g["occupancy_type"] = g["occupancy_type"].astype(str)
    if "SOID" not in g.columns:
        g["SOID"] = [nsi_to_soid(o, f, n)[0] for o, f, n in
                     zip(g["occupancy_type"], g.get("foundation_type", ""), g.get("number_of_stories", 1))]
    if "FloodZone" not in g.columns:
        st.info("The saved results of this location carry no flood zone per building. Run the model again.")
        g["FloodZone"] = ""
    g["FloodZone"] = g["FloodZone"].fillna("").astype(str)
    cset = ((ctx.loc_entry or {}).get("metadata") or {}).get("CURVE_SET", C.CURVE_SET_DEFAULT)
    picked = [cur.select(s, z, f, h, cset)[2:] for s, z, f, h in
              zip(g["SOID"], g["FloodZone"], g.get("foundation_type", ""), g.get("foundation_height", 0))]
    g["_s"], g["_c"] = [p[0] for p in picked], [p[1] for p in picked]
    waves = g["FloodZone"].str.startswith("V") | g["FloodZone"].eq("Coastal A")
    g["_w"] = np.where(waves, "waves (Coastal A, V)", "no waves (A, AE, X)")
    for (occ, w, sid, cid), sub in g.groupby(["occupancy_type", "_w", "_s", "_c"], dropna=False):
        rows.append({"Occupancy": occ, "Zone": w, "Buildings": int(len(sub)),
                     "Structure curve": cur.describe(sid) if pd.notna(sid) else "none",
                     "Content curve": cur.describe(cid, "contents") if pd.notna(cid) else "none (zeroed)"})
    tbl = pd.DataFrame(rows).sort_values("Buildings", ascending=False)
    st.dataframe(tbl, use_container_width=True, hide_index=True)
    n_none = int((tbl["Structure curve"] == "none").sum())
    if n_none:
        st.warning(f"{n_none} building type(s) have no structure curve and are skipped by the model.")
    z = g["FloodZone"].replace("", "not mapped").value_counts()
    st.caption("FEMA zones: " + ", ".join(f"{k} {v:,}" for k, v in z.items()) +
               f". Curve tables: `{os.path.relpath(C.CURVES_DIR, C.APP_ROOT)}/`.")
