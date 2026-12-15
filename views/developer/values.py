"""Developer → Data and settings → Building values: MOCEJ method 2 for every building.

One button values the whole inventory with MOCEJ's second method (the price of
similar homes nearby, from NYC Department of Finance sales records), using the
same rules as the 🏙 button in Building attribute data (adapt_core/nyc_values.py).
The results are shown with the reason for every building that could not be
valued; saving writes them into this location's inventory file (with a backup).
Nothing is written to the survey Google Sheet.
"""
import datetime as _dt
import os
import re

import numpy as np
import pandas as pd
import streamlit as st

from adapt_core import nyc_values as nv
from views.developer.nsi_survey import _value_kit

SOURCE = "MOCEJ method 2 (NYC public data)"


def _survey_key(slug, cfg):
    return cfg.get("survey_key") or re.sub(r"[^a-z0-9]", "", str(slug).lower())


def _reason_group(r):
    return re.sub(r" \(building class [^)]*\)", "", str(r))


def render_tab(slug, cfg, nsi_path, has_nsi, save_fn):
    """slug: location folder; cfg: its registry entry; save_fn(df) saves the inventory (with backup)."""
    st.caption(
        "Values every building in this inventory with MOCEJ's second method: the average sale price per sq ft "
        "of homes sold nearby, from NYC Department of Finance sales records, times the lot's floor area (PLUTO). "
        "The land is taken out (NYC Finance land and total market values) and the same wear NSI uses, so the "
        "value is the structure alone; content is half of it, the NSI rule for homes. Same rules as the 🏙 "
        "button in Building attribute data, looked up live on NYC Open Data. 1-3 family homes only "
        "(building classes A, B, C0); other buildings keep their current values.")

    kit = _value_kit(_survey_key(slug, cfg))
    if not kit:
        st.info("This method needs NYC public data, and this location has no value kit "
                f"(data/_survey/{_survey_key(slug, cfg)}_value_kit.json). Build one with "
                "tools/make_nyc_value_kit.py.")
        return
    if not has_nsi:
        st.info("No inventory file for this location yet. Upload one or pull it from the Google Sheet first.")
        return
    inv = pd.read_excel(nsi_path)
    if not {"ID", "longitude", "latitude"}.issubset(inv.columns):
        st.error("The inventory needs ID, longitude and latitude columns to place buildings on the city map.")
        return
    for c in ("structure_value", "content_value"):
        if c not in inv.columns:
            inv[c] = np.nan

    sales = kit.get("sales") or {}
    st.markdown(
        f"Price per sq ft: **${float(kit['ppsf']):,.0f}**, the average of {sales.get('n', '?')} home sales in "
        f"{sales.get('nta', 'the neighborhood')} from {sales.get('from', '?')} to {sales.get('to', '?')} "
        f"(NYC Department of Finance sales records). Lots without city market values use the area median land "
        f"share, {float(kit.get('land_median', 0)):.0%}. Value kit built {kit.get('built', '?')}.")

    rk = f"_mocej_values_{slug}"
    if st.button(f"▶ Run for all {len(inv):,} buildings", type="primary", key=f"mocej_run_{slug}",
                 help="Takes about a minute for a few thousand buildings. Nothing is saved until you press "
                      "Save below."):
        bar = st.progress(0.0, text="Starting")
        try:
            res = nv.estimate(inv, kit, progress=lambda f, m: bar.progress(float(min(max(f, 0), 1)), text=m))
            st.session_state[rk] = {"df": res, "mtime": os.path.getmtime(nsi_path),
                                    "when": _dt.datetime.now().strftime("%Y-%m-%d %H:%M")}
        except Exception as e:
            st.error(f"The run stopped and nothing was changed: {e}. NYC Open Data is sometimes slow; "
                     "try again in a minute.")
        finally:
            bar.empty()

    R = st.session_state.get(rk)
    if not R:
        return
    res = R["df"]
    try:
        stale = os.path.getmtime(nsi_path) != R["mtime"] or len(res) != len(inv)
    except OSError:
        stale = True
    if stale:
        st.warning("The inventory changed after this run. Run again before saving.")

    ok = (res["status"] == nv.STATUS_OK).to_numpy()
    flagged = (res["note"].fillna("") != "").to_numpy()
    st.markdown(f"**Run of {R['when']}**")
    m1, m2, m3, m4 = st.columns(4)
    m1.metric("Buildings", f"{len(res):,}")
    m2.metric("Valued", f"{int(ok.sum()):,}")
    m3.metric("Not valued", f"{int((~ok).sum()):,}")
    m4.metric("Flagged to check", f"{int(flagged.sum()):,}")

    if (~ok).any():
        st.markdown("**Why buildings were not valued**")
        why = res.loc[~ok, "reason"].map(_reason_group).value_counts().rename_axis("Reason").reset_index(name="Buildings")
        st.dataframe(why, hide_index=True, use_container_width=True)
        cls = res.loc[~ok & res["reason"].str.startswith("Not a 1-3 family").to_numpy(), "bldgclass"]
        if len(cls):
            st.caption("Building classes that are not 1-3 family homes: " +
                       ", ".join(f"{k} ({v})" for k, v in cls.value_counts().items()) +
                       ". Their current values stay.")
    if flagged.any():
        st.markdown("**Flagged to check** (valued, but worth a look)")
        notes = (res.loc[flagged, "note"].str.replace(r"Inventory occupancy is \S+, but its tax lot is a home "
                                                      r"\(class [^)]*\); check it\.",
                                                      "Non-residential occupancy on a home's tax lot.", regex=True)
                 .value_counts().rename_axis("Flag").reset_index(name="Buildings"))
        st.dataframe(notes, hide_index=True, use_container_width=True)

    # comparison with the values the inventory has now
    cur_s = pd.to_numeric(inv["structure_value"], errors="coerce").to_numpy(float)
    cur_c = pd.to_numeric(inv["content_value"], errors="coerce").to_numpy(float)
    has_val = (cur_s > 0) & (cur_c > 0)
    ratio = np.where(ok & has_val, res["structure"].to_numpy(float) / np.where(cur_s > 0, cur_s, np.nan), np.nan)
    if np.isfinite(ratio).any():
        occ = inv.get("occupancy_type", pd.Series([""] * len(inv))).astype(str).str.extract(r"^([A-Z]+\d?)")[0]
        cmp_ = (pd.DataFrame({"Occupancy": occ, "ratio": ratio}).dropna()
                .groupby("Occupancy")["ratio"].agg(Buildings="size", Median="median").reset_index()
                .sort_values("Buildings", ascending=False))
        cmp_["Median"] = cmp_["Median"].map(lambda v: f"{v:.2f}×")
        st.markdown("**MOCEJ structure value ÷ the inventory's current value** (median, buildings that have both)")
        st.dataframe(cmp_.rename(columns={"Median": "MOCEJ ÷ current"}), hide_index=True, use_container_width=True)

    # the table
    view = st.radio("Show", ["All", "Valued", "Not valued", "Flagged"], horizontal=True, key=f"mocej_view_{slug}")
    tab = pd.DataFrame({
        "ID": res["ID"].astype(str), "Status": res["status"],
        "Structure ($)": res["structure"], "Content ($)": res["content"],
        "Current structure ($)": cur_s, "MOCEJ ÷ current": np.round(ratio, 2),
        "Tax lot (BBL)": res["bbl"], "BIN": res["bin"], "Class": res["bldgclass"],
        "Lot floor area (sq ft)": res["bldgarea"], "Footprint share": np.round(res["fp_share"].astype(float), 3),
        "Building share of value": np.round(res["bldg_share"].astype(float), 3), "Land from": res["land_source"],
        "Kept after wear": np.round(res["keep"].astype(float), 3), "Year built": res["yearbuilt"],
        "Distance to footprint (m)": res["snap_m"], "Reason": res["reason"], "Flag": res["note"],
    })
    sel = {"All": np.ones(len(tab), bool), "Valued": ok, "Not valued": ~ok, "Flagged": flagged}[view]
    st.dataframe(tab[sel], hide_index=True, use_container_width=True, height=380,
                 column_config={c: st.column_config.NumberColumn(format="%.0f")
                                for c in ("Structure ($)", "Content ($)", "Current structure ($)",
                                          "Lot floor area (sq ft)")})
    st.download_button("Download the results (.csv)", data=tab.to_csv(index=False).encode("utf-8"),
                       file_name=f"{slug}_MOCEJ_method2_values_{R['when'][:10]}.csv", mime="text/csv",
                       key=f"mocej_dl_{slug}")

    # save into the inventory
    st.markdown("**Save to the inventory**")
    n_fill = int((ok & ~has_val).sum())
    n_all = int(ok.sum())
    modes = [f"Only buildings with no value yet ({n_fill:,})",
             f"Every valued building, replacing its current value ({n_all:,})"]
    mode = st.radio("Write the MOCEJ values into", modes, key=f"mocej_mode_{slug}")
    replace = mode == modes[1]
    st.caption("Buildings this method cannot value keep their current values. A value_source column records "
               "where each value came from. The previous inventory file is kept as a backup next to it. "
               "Nothing is written to the Google Sheet.")
    sure = True
    if replace:
        sure = st.checkbox(f"Replace {int((ok & has_val).sum()):,} current values with MOCEJ values",
                           key=f"mocej_sure_{slug}")
    target = ok & (np.ones(len(ok), bool) if replace else ~has_val)
    still = int((~has_val & ~ok).sum())
    if still:
        st.caption(f"{still:,} building{'s' if still != 1 else ''} with no value now cannot be valued by this "
                   "method (see the reasons above) and will still have none; the model skips them.")
    if st.button("Save values to the inventory", key=f"mocej_save_{slug}",
                 disabled=stale or not sure or not target.any()):
        new = inv.copy()
        if "value_source" not in new.columns:
            new["value_source"] = np.where(has_val, "NSI", "none")
        new["structure_value"] = pd.to_numeric(new["structure_value"], errors="coerce")
        new["content_value"] = pd.to_numeric(new["content_value"], errors="coerce")
        new.loc[target, "structure_value"] = res.loc[target, "structure"].to_numpy(float)
        new.loc[target, "content_value"] = res.loc[target, "content"].to_numpy(float)
        new.loc[target, "value_source"] = SOURCE
        p = save_fn(new)
        st.session_state.pop(rk, None)
        k = int(target.sum())
        st.success(f"Saved MOCEJ values for {k:,} building{'s' if k != 1 else ''} to {os.path.basename(p)}. "
                   "Re-run the model to update results, and publish to GitHub to keep the file.")
