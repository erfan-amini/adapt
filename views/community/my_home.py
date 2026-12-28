"""Households and Businesses > My home.

Type an address, confirm the building on an aerial map, and get the home
report: house information, expected flood depths, and the damage each
adaptation action avoids, on screen and as a PDF.
"""
import html as _html

import numpy as np
import pandas as pd
import plotly.graph_objects as go
import streamlit as st

from adapt_core import config as C
from adapt_core import geocode as G
from adapt_core import home_edits as H
from adapt_core import home_report as R
from adapt_core import ui
from adapt_core.engine import DamageCurves, ENGINE_VERSION
from adapt_core.mapexport import _basemap_config

_SCN = {"Median SLR": "50th-percentile", "High SLR (90th pct)": "90th-percentile"}
_CARD = ("<div class='adapt-report-card'>{body}</div>")


def _with_place_text(addr, place_hint):
    """'1 Elfin Pl' -> '1 Elfin Pl, Mastic Beach, NY' unless the town is already there."""
    first = (place_hint or "").split(",")[0].strip().lower()
    if first and first in addr.lower():
        return addr
    return f"{addr}, {place_hint}" if place_hint else addr


def _reset():
    for k in ("home_geo", "home_candidates", "home_confirmed_id", "home_address", "home_no_match", "home_edit"):
        st.session_state.pop(k, None)


@st.cache_resource(show_spinner=False)
def _curves(version):              # version: a new engine must not get the old tables back
    return DamageCurves(C.CURVES_DIR)


# ---------------------------------------------------------------------------
# Correct my home's information (saved versions, rerun for this home only)
# ---------------------------------------------------------------------------
def _edit_state(ctx, cfg, bid, row):
    """The home's versions and the one in use, loaded once per confirmed home."""
    ss = st.session_state
    e = ss.get("home_edit")
    if e and e["id"] == bid and e["slug"] == (ctx.loc_entry or {}).get("location_slug"):
        return e
    slug = (ctx.loc_entry or {}).get("location_slug", "")
    e = {"id": bid, "slug": slug, "location": H.survey_location(slug, cfg), "original": H.current_values(row),
         "versions": [], "use": None, "msg": None, "sheet": None}
    if ss.get("survey_key"):
        try:
            with st.spinner("Checking for saved corrections to this home..."):
                e["versions"] = H.read_versions(e["location"], bid, ss["survey_key"])
            last = e["versions"][-1] if e["versions"] else None
            # Approved corrections are already part of the community data.
            e["use"] = last if last and last["status"] == H.EDITED and H.changes(e["original"], last["values"]) else None
        except H.BackendError as err:
            e["sheet"] = str(err)
    ss["home_edit"] = e
    return e


def _store(e, values, status, note, address):
    """Save one version to the sheet; keep it for this session either way."""
    ss = st.session_state
    try:
        v = H.save_version(e["location"], e["id"], values, e["original"], status, note, address, ss.get("survey_key"))
        saved = True
    except H.BackendError as err:
        v = {"version": len(e["versions"]) + 1, "saved_at": pd.Timestamp.now("UTC").strftime("%Y-%m-%dT%H:%M:%SZ"),
             "status": status, "note": note, "values": dict(values), "review": ""}
        saved, e["sheet"] = False, str(err)
    e["versions"].append(v)
    e["use"] = v if status == H.EDITED else None
    what = "Your changes are used in this report" if status == H.EDITED else "The original information is used again"
    e["msg"] = (("ok", f"{what} and saved.") if saved else
                ("warn", f"{what}, but only until you close this page. They were not saved: {e['sheet']}"))


def _edit_panel(e, address):
    """The form, the versions and the way back to the original data."""
    use, orig = e["use"], e["original"]
    cur = use["values"] if use else orig
    if e["msg"]:
        (st.success if e["msg"][0] == "ok" else st.warning)(e["msg"][1])
    with st.expander("✏️ Is something wrong? Correct your home's information", expanded=False):
        st.caption("Change what is wrong and press the button. The report is calculated again for your home only. "
                   "The original information is always kept, so you can go back to it. Saving keeps your address and "
                   "these numbers in the project's data sheet. If the project team approves them, the community "
                   "results use them too.")
        rk = f"{e['id']}_{len(e['versions'])}"
        code = H.type_code(cur["occupancy_type"])
        types = list(H.HOME_TYPES) + ([] if code in H.HOME_TYPES else [code])
        split = "-SL" in str(cur["occupancy_type"]).upper()
        with st.form(f"home_edit_form_{rk}"):
            st.markdown("**What it would cost to rebuild**")
            a, b = st.columns(2)
            val = a.number_input("Cost to rebuild the house today ($)", min_value=0.0, step=5000.0, format="%.0f",
                                 value=float(cur["structure_value"] or 0.0),
                                 help="What it would cost to build the same house again with today's labor and "
                                      "materials. A contractor's estimate or the dwelling coverage on your insurance "
                                      "policy is a good source. Do not use the sale price or the tax value: they "
                                      "include the land. The number shown is the estimate of the National Structure "
                                      "Inventory: construction cost per sq ft times the floor area.")
            is_half = abs((cur["content_value"] or 0.0) - (cur["structure_value"] or 0.0) / 2) < 1.0
            half = b.checkbox("Set the contents to half of the rebuild cost (standard)", value=is_half)
            cont = b.number_input("Contents ($), used when the box is not ticked", min_value=0.0, step=1000.0,
                                  format="%.0f", value=float(cur["content_value"] or 0.0))
            st.markdown("**The house**")
            c1, c2, c3 = st.columns(3)
            typ = c1.selectbox("Home type", types, index=types.index(code),
                               format_func=lambda k: H.HOME_TYPES.get(k, k))
            nst = c2.number_input("Stories above the ground", min_value=1, max_value=60, step=1,
                                  value=int(cur["number_of_stories"] or 1))
            bsm = c3.selectbox("Basement", ["Yes", "No"], index=0 if H.has_basement(cur) else 1)
            d1, d2, d3 = st.columns(3)
            fopts = list(H.FOUNDATIONS)
            fcur = str(cur["foundation_type"] or "").upper()
            fnd = d1.selectbox("Foundation, if no basement", fopts, format_func=lambda k: H.FOUNDATIONS[k],
                               index=fopts.index(fcur) if fcur in fopts else 0)
            fh = d2.number_input("First floor above the ground (ft)", min_value=0.0, max_value=25.0, step=0.5,
                                 value=float(cur["foundation_height"] or 0.0), format="%.1f",
                                 help="Height of the first (not basement) floor above the yard. Count the steps to "
                                      "the front door: one step is about 7 inches.")
            ge = d3.number_input("Ground elevation (ft, NAVD88)", step=0.1, format="%.1f",
                                 value=float(cur["ground_elevation"] or 0.0),
                                 help="Height of the ground at your house above the NAVD88 datum. An elevation "
                                      "certificate lists it. Leave it if you do not know it.")
            e1, e2 = st.columns(2)
            yb = e1.number_input("Year built", min_value=0, max_value=2100, step=1, value=int(cur["year_built"] or 0))
            ar = e2.number_input("Floor area (sq ft)", min_value=0.0, step=50.0, format="%.0f",
                                 value=float(cur["area"] or 0.0))
            note = st.text_input("Where do your numbers come from? (optional)", max_chars=300,
                                 placeholder="e.g. contractor's estimate, elevation certificate")
            go_ = st.form_submit_button("Save and update my report", type="primary", use_container_width=True)
        if go_:
            # Untouched type, stories and basement keep the inventory's own code, unless
            # it does not say whether there is a basement (plain RES1).
            had = H.has_basement(cur)
            same = typ == code and nst == int(cur["number_of_stories"] or 1) and (bsm == "Yes") == had
            new = {"occupancy_type": (cur["occupancy_type"] if typ not in H.HOME_TYPES or
                                      (same and cur["occupancy_type"].upper() != "RES1") else
                                      H.occupancy_code(typ, nst, bsm == "Yes", split and typ == "RES1")),
                   "number_of_stories": float(nst),
                   "foundation_type": (cur["foundation_type"] if had else "B") if bsm == "Yes" else fnd,
                   "foundation_height": float(fh), "ground_elevation": float(ge), "structure_value": float(val),
                   "content_value": float(round(val / 2)) if half else float(cont),
                   "year_built": float(yb) if yb else None, "area": float(ar) if ar else None}
            bad = H.check(new)
            if bad:
                st.error(" ".join(bad))
            elif not H.changes(cur, new):
                st.info("Nothing was changed.")
            else:
                _store(e, new, H.EDITED, note, address)
                st.rerun()

        # versions
        if e["versions"]:
            st.markdown("**Saved versions**")
            rows = [{"Version": "Original", "Date": "", "What changed": "The project's data", "Project team": "",
                     "In use": "" if use else "✔"}]
            team = {H.APPROVED: "approved", H.REJECTED: "not used"}
            for v in e["versions"]:
                ch = "; ".join(f"{a} {c}" for a, _, c in H.changes(orig, v["values"])) if v["status"] == H.EDITED \
                    else "Went back to the original"
                rows.append({"Version": str(v["version"]), "Date": H.when(v["saved_at"]), "What changed": ch,
                             "Project team": team.get(v.get("review"), "not checked yet"),
                             "In use": "✔" if use and v["version"] == use["version"] else ""})
            st.dataframe(pd.DataFrame(rows), hide_index=True, use_container_width=True)
            past = [v for v in e["versions"] if v["status"] == H.EDITED and not (use and v["version"] == use["version"])]
            r1, r2, r3 = st.columns([1, 1, 1], vertical_alignment="bottom")
            if use and r1.button("↩ Use the original information", use_container_width=True, key=f"home_orig_{rk}"):
                _store(e, orig, H.ORIGINAL, "", address)
                st.rerun()
            if past:
                pick = r2.selectbox("Earlier version", [v["version"] for v in past][::-1], key=f"home_past_{rk}",
                                    format_func=lambda n: f"Version {n}")
                if r3.button("Use this version", use_container_width=True, key=f"home_use_{rk}"):
                    old = next(v for v in past if v["version"] == pick)
                    _store(e, old["values"], H.EDITED, f"Back to version {pick}", address)
                    st.rerun()


def _candidate_map(geo, cands, chosen_id, attrs_all):
    """Aerial map centered on the geocoded point with the candidate buildings."""
    style, layers = _basemap_config("Aerial")
    fig = go.Figure()
    # Other inventory buildings nearby, faint, for orientation
    near = G.nearest_buildings(attrs_all, geo["lat"], geo["lon"], 140.0, limit=60)
    if len(near):
        fig.add_trace(go.Scattermapbox(
            lat=near["latitude"], lon=near["longitude"], mode="markers",
            marker=dict(size=9, color="rgba(255,255,255,0.55)"), hoverinfo="skip", name="Other buildings"))
    if len(cands):
        colors = ["#f97316" if int(i) == int(chosen_id) else "#38bdf8" for i in cands["id"]]
        fig.add_trace(go.Scattermapbox(
            lat=cands["latitude"], lon=cands["longitude"], mode="markers+text",
            marker=dict(size=18, color=colors, opacity=0.95),
            text=[str(k + 1) for k in range(len(cands))], textfont=dict(color="white", size=12),
            textposition="middle center", hoverinfo="text",
            hovertext=[f"Candidate {k + 1}: NSI {int(r.id)} · {r.occupancy_type} · {r.distance_m:.0f} m from the address"
                       for k, r in enumerate(cands.itertuples())], name="Candidates"))
    fig.add_trace(go.Scattermapbox(
        lat=[geo["lat"]], lon=[geo["lon"]], mode="markers",
        marker=dict(size=12, color="#dc2626"), hoverinfo="text", hovertext=["Geocoded address"], name="Address"))
    fig.update_layout(
        mapbox=dict(style=style, layers=layers, center=dict(lat=geo["lat"], lon=geo["lon"]), zoom=18.2),
        margin=dict(l=0, r=0, t=0, b=0), height=330, showlegend=False,
    )
    return fig


def _damage_chart(rep):
    """Grouped bars: expected damage by action for each horizon, with the P05 to P95 range."""
    fig = go.Figure()
    pal = {"No mitigation": "#94a3b8", "Raise Utilities": "#a3e635", "WFP B": "#facc15",
           "Elevate": "#f97316", "WFP 1st": "#38bdf8"}
    short = {"No mitigation": "Do nothing", "Raise Utilities": "Elevate utilities", "WFP B": "Wet-floodproof basement",
             "Elevate": "Elevate home", "WFP 1st": "Wet-floodproof 1st floor"}
    for y in rep["horizons"]:
        items = rep["damage"].get(y, [])
        if not items:
            continue
        fig.add_trace(go.Bar(
            name=f"By {y}", x=[short.get(i["action"], i["action"]) if i["action"] != "WFP 1st" or
                                "story" not in i["label"] else "Add a story" for i in items],
            y=[i["p50"] for i in items],
            error_y=dict(type="data", symmetric=False,
                         array=[max(0.0, (i["p95"] or 0) - i["p50"]) for i in items],
                         arrayminus=[max(0.0, i["p50"] - (i["p05"] or 0)) for i in items],
                         color="#475569", thickness=1.2, width=4),
            marker_color=[pal.get(i["action"], "#64748b") for i in items],
            marker_opacity=0.95 if y == rep["horizons"][0] else 0.6,
            text=[R.money(i["p50"]) for i in items], textposition="outside", cliponaxis=False,
            hovertemplate="%{x}<br>Expected %{text}<extra>By " + str(y) + "</extra>",
        ))
    fig.update_layout(
        barmode="group", height=360, margin=dict(l=10, r=10, t=30, b=10), plot_bgcolor="white",
        legend=dict(orientation="h", y=1.12, x=0), yaxis=dict(title="Cumulative damage ($)", gridcolor="#e5e7eb",
                                                              tickprefix="$", separatethousands=True),
        xaxis=dict(title=None), font=dict(family="Source Sans Pro, sans-serif"),
    )
    return fig


def render(ctx):
    ss = st.session_state
    loc_entry = ctx.loc_entry or {}
    location_name = ctx.location_name
    cfg = ui.location_cfg(ctx.registry, ctx.selected_location) or {}
    attrs = loc_entry.get("bldg_attrs")

    ui.page_header("My home", None, module_key="community", location=location_name)
    st.markdown(
        "<style>"
        ".adapt-report-card { background:#ffffff; border:1px solid #e2e8f0; border-radius:16px; padding:1.1rem 1.3rem; "
        "  box-shadow:0 1px 2px rgba(15,23,42,0.04); margin-bottom:0.6rem; }"
        ".adapt-report-card h3 { margin:0 0 0.5rem 0; font-size:1.05rem; color:#0f172a; }"
        ".adapt-kv { display:grid; grid-template-columns: 1fr 1fr; gap:0.35rem 1.2rem; font-size:0.93rem; }"
        ".adapt-kv div { display:flex; justify-content:space-between; gap:0.8rem; border-bottom:1px dashed #e2e8f0; padding:0.25rem 0; }"
        ".adapt-kv span:first-child { color:#64748b; } .adapt-kv span:last-child { font-weight:600; color:#0f172a; text-align:right; }"
        ".adapt-callout { background:#eff6ff; border-left:4px solid #0ea5e9; border-radius:10px; padding:0.6rem 0.9rem; margin:0.4rem 0 0.2rem 0; font-size:0.93rem; }"
        ".adapt-step { font-size:0.74rem; font-weight:700; letter-spacing:0.08em; text-transform:uppercase; color:#0369a1; margin:0.2rem 0 0.2rem 0; }"
        ".adapt-dmg-line { font-size:0.95rem; margin:0.15rem 0; } .adapt-dmg-line b { color:#0f172a; }"
        ".adapt-dmg-sub { font-size:0.86rem; color:#15803d; margin:0 0 0.35rem 1.1rem; }"
        # Step 1: the search panel
        ".st-key-home_search { background:linear-gradient(180deg,#f0f9ff 0%,#ffffff 100%); border:1px solid #bae6fd; border-radius:18px; "
        "  padding:1.2rem 1.3rem 1.1rem 1.3rem; box-shadow:0 8px 24px rgba(14,165,233,0.10); gap:0.6rem; }"
        ".adapt-search-title { font-size:1.35rem; font-weight:800; color:#0f172a; letter-spacing:-0.01em; margin:0; }"
        ".adapt-steps { display:flex; flex-direction:column; gap:0.4rem; margin:0.6rem 0 0.5rem 0; }"
        ".adapt-steps div { display:flex; align-items:center; gap:0.6rem; font-size:0.88rem; color:#334155; }"
        ".adapt-steps span { flex:0 0 1.5rem; width:1.5rem; height:1.5rem; border-radius:999px; background:#0ea5e9; color:#fff; "
        "  font-weight:700; font-size:0.78rem; display:inline-flex; align-items:center; justify-content:center; }"
        ".st-key-home_search [data-testid='stTextInput'] input { font-size:1rem; height:2.7rem; }"
        # Streamlit sizes elements to the column, not to the padded card: keep them inside it.
        ".st-key-home_search > div, .st-key-home_search [data-testid='stElementContainer'], "
        ".st-key-home_search [data-testid='stTextInput'], .st-key-home_search [data-testid='stHorizontalBlock'] "
        "  { width:100% !important; max-width:100% !important; }"
        ".st-key-home_search [data-testid='stMarkdownContainer'] { margin-bottom:0 !important; }"
        "</style>", unsafe_allow_html=True,
    )

    if attrs is None or len(attrs) == 0:
        st.info("No building inventory is loaded for this community yet.")
        return

    place_hint = f"{cfg.get('name', location_name)}, {cfg.get('state', '')}".strip(", ")

    def _search(addr_in):
        """Geocode the typed address and stash the candidates in session state."""
        _reset()
        addr = G.clean_address(addr_in)
        if not addr:
            ss["home_no_match"] = "Type a street address first."
            return
        # 1. Addresses the project team recorded in the inventory
        inv_hits = G.match_inventory_address(attrs, addr)
        geo = None
        if len(inv_hits):
            r0 = inv_hits.iloc[0]
            geo = {"lat": float(r0["latitude"]), "lon": float(r0["longitude"]),
                   "label": str(r0["address"]), "source": "project inventory",
                   "query": addr}
        else:
            # 2. Public geocoders
            with st.spinner("Looking up the address..."):
                geo = G.geocode(addr, place_hint)
        if geo and geo.get("error"):
            ss["home_no_match"] = geo["error"]
        elif not geo:
            ss["home_no_match"] = ("We could not find that address. Check the house number and street name, "
                                   "or add the town and state.")
        else:
            if len(inv_hits):
                cands = inv_hits.head(3)
            else:
                cands = G.nearest_buildings(attrs, geo["lat"], geo["lon"], C.ADDRESS_CANDIDATES_M, limit=3)
            if len(cands) == 0 or float(cands["distance_m"].iloc[0]) > C.ADDRESS_SNAP_M:
                wider = G.nearest_buildings(attrs, geo["lat"], geo["lon"], 150.0, limit=3)
                if len(wider) == 0:
                    ss["home_no_match"] = (f"The address was found ({geo['label']}), but no building in our "
                                           f"{location_name} inventory is within 150 m of it. The inventory may "
                                           "not cover that street yet.")
                else:
                    ss["home_geo"] = geo
                    ss["home_candidates"] = wider
                    ss["home_far"] = True
            else:
                ss["home_geo"] = geo
                ss["home_candidates"] = cands
                ss["home_far"] = False
            ss["home_address"] = G.clean_address(_with_place_text(addr, place_hint))

    # ---- Step 1: address ----------------------------------------------------
    # Before a home is found: the search panel. Afterwards: a compact
    # address bar at the top.
    if not ss.get("home_geo"):
        _pad, mid, _pad2 = st.columns([0.6, 1.6, 0.6])
        with mid:
            with ctx._keyed_container("home_search"):
                st.markdown("<p class='adapt-search-title'>Get the report for your home</p>"
                            "<div class='adapt-steps'><div><span>1</span>Type your street address</div>"
                            "<div><span>2</span>Confirm your home on the aerial photo</div>"
                            "<div><span>3</span>Read or download your report</div></div>", unsafe_allow_html=True)
                addr_in = st.text_input("Street address", key="home_addr_input",
                                        placeholder=f"e.g. 1 Elfin Pl, {place_hint}", label_visibility="collapsed")
                b1, b2 = st.columns(2)
                with b1:
                    find = st.button("🔎 Find my home", type="primary", use_container_width=True)
                with b2:
                    if st.button("Start over", use_container_width=True):
                        _reset()
                        st.rerun()
                if find:
                    _search(addr_in)
                    if ss.get("home_geo"):
                        st.rerun()
                if ss.get("home_no_match"):
                    st.warning(ss["home_no_match"])
        return

    st.markdown("<div class='adapt-step'>Step 1 · Your address</div>", unsafe_allow_html=True)
    c1, c2, c3 = st.columns([2.2, 0.6, 0.5], vertical_alignment="bottom")
    with c1:
        addr_in = st.text_input("Street address", key="home_addr_input", placeholder=f"e.g. 1 Elfin Pl, {place_hint}",
                                label_visibility="collapsed")
    with c2:
        find = st.button("🔎 Find my home", type="primary", use_container_width=True)
    with c3:
        if st.button("Start over", use_container_width=True):
            _reset()
            st.rerun()
    if find:
        _search(addr_in)
        st.rerun()

    if ss.get("home_no_match"):
        st.warning(ss["home_no_match"])
        return
    geo = ss.get("home_geo")

    cands = ss.get("home_candidates")
    # ---- Step 2: confirm ----------------------------------------------------
    if not ss.get("home_confirmed_id"):
        st.markdown("<div class='adapt-step'>Step 2 · Confirm your home</div>", unsafe_allow_html=True)
        if ss.get("home_far"):
            st.warning("No building sits within 40 m of the geocoded address. The nearest buildings in the inventory "
                       "are shown; pick one only if it is your home.")
        st.caption(f"Matched address: **{_html.escape(geo['label'])}** ({geo['source']}).")
        if len(cands) > 1:
            opts = [f"{k + 1}" for k in range(len(cands))]
            labels = {f"{k + 1}": f"Building {k + 1} · {int(r.distance_m)} m away" for k, r in enumerate(cands.itertuples())}
            pick = st.segmented_control("Which marker is your home?", opts, format_func=lambda o: labels[o],
                                        default="1", selection_mode="single", key="home_pick") or "1"
            chosen = int(cands.iloc[int(pick) - 1]["id"])
        else:
            chosen = int(cands.iloc[0]["id"])
        st.plotly_chart(_candidate_map(geo, cands, chosen, attrs), use_container_width=True,
                        config={"displayModeBar": False})
        row = cands[cands["id"].astype(int) == chosen].iloc[0]
        bits = [f"NSI {chosen}"]
        if pd.notna(row.get("number_of_stories")):
            bits.append(f"{int(row['number_of_stories'])}-story")
        if isinstance(row.get("occupancy_type"), str):
            bits.append(row["occupancy_type"])
        if pd.notna(row.get("year_built")):
            bits.append(f"built {int(row['year_built'])}")
        st.markdown(f"The orange marker is **{' · '.join(bits)}**, {row['distance_m']:.0f} m from the address point. "
                    "The red dot is where the address was geocoded.")
        b1, b2 = st.columns([0.5, 0.5])
        with b1:
            if st.button("✅ Yes, this is my home", type="primary", use_container_width=True):
                ss["home_confirmed_id"] = chosen
                st.rerun()
        with b2:
            if st.button("No, try another address", use_container_width=True):
                _reset()
                st.rerun()
        return

    # ---- Step 3: the report -------------------------------------------------
    bid = int(ss["home_confirmed_id"])
    addr_text = ss.get("home_address") or geo.get("label", "")
    st.markdown("<div class='adapt-step'>Step 3 · Your report</div>", unsafe_allow_html=True)
    t1, t2, t3 = st.columns([1.35, 1.05, 0.8], vertical_alignment="center")
    with t1:
        st.markdown(f"**{_html.escape(addr_text)}** &nbsp;·&nbsp; NSI {bid}", unsafe_allow_html=True)
    with t2:
        scn_label = st.segmented_control("Sea-level rise", list(_SCN), default=list(_SCN)[0],
                                         selection_mode="single", key="home_scn", label_visibility="collapsed") \
            or list(_SCN)[0]
    scenario = _SCN[scn_label]

    home_row = attrs[attrs["id"].astype(int) == bid].iloc[0]
    fema = G.stored_flood_zone(home_row.get("FloodZone"))
    if fema is None:
        fema = G.fema_flood_zone(float(home_row["latitude"]), float(home_row["longitude"]))
    edit = _edit_state(ctx, cfg, bid, home_row)
    original_entry = loc_entry
    if edit["use"]:
        try:
            loc_entry = H.rerun(loc_entry, bid, edit["use"]["values"], _curves(ENGINE_VERSION))
        except Exception as err:
            st.error(f"The report could not be calculated with the corrected information, so it shows the original "
                     f"data: {err}")
            edit["use"] = None
    rep = R.build_report(loc_entry, cfg, bid, addr_text, scenario=scenario,
                         mobile_raise_only=bool(ctx.mobile_raise_only), fema=fema)
    if rep is None:
        st.error("No results for this building.")
        return
    if edit["use"]:
        rep["edited"] = {"when": H.when(edit["use"]["saved_at"]),
                         "changes": H.changes(edit["original"], edit["use"]["values"])}
        before = R.build_report(original_entry, cfg, bid, addr_text, scenario=scenario,
                                mobile_raise_only=bool(ctx.mobile_raise_only), fema=fema)
        rep["edited"]["damage_before"] = R.expected_damage(before)
    with t3:
        st.download_button("⬇️ Download PDF", data=R.render_pdf(rep),
                           file_name=f"ADAPT_report_{bid}.pdf", mime="application/pdf",
                           use_container_width=True, type="primary")

    # Intro (short on screen; the PDF carries the full text)
    med, high = rep["slr_in"]["50th-percentile"], rep["slr_in"]["90th-percentile"]
    hz = rep["horizons"]
    slr_txt = " · ".join(f"{y}: {R.inches_phrase(med.get(y))} (median), {R.inches_phrase(high.get(y))} (high)" for y in hz)
    st.markdown(
        f"<div class='adapt-callout'>Sea-level rise used here, relative to 2025: {slr_txt}. "
        f"Expected damage is the median of 1,000 simulated futures; the range runs from the 5th to the 95th "
        f"percentile. A year counts only when the water rises above the ground at the home. "
        f"Results use {rep['scenario_word']} sea-level rise.</div>", unsafe_allow_html=True)

    # 1. House information
    kv = "".join(f"<div><span>{_html.escape(k)}</span><span>{_html.escape(v)}</span></div>" for k, v in R.house_lines(rep))
    body = f"<h3>1. House information</h3><div class='adapt-kv'>{kv}</div>"
    if R.shortfall_sentence(rep):
        body += f"<div class='adapt-callout'>{_html.escape(R.shortfall_sentence(rep))}</div>"
    if R.edited_sentence(rep):
        body += f"<div class='adapt-callout'>{_html.escape(R.edited_sentence(rep))}</div>"
    st.markdown(_CARD.format(body=body), unsafe_allow_html=True)
    if pd.notna(home_row.get("home_edit_version")) and not edit["use"]:
        st.caption("This home uses information corrected by its owner and approved by the project team.")
    _edit_panel(edit, addr_text)

    # 2. Flood depths
    body = "<h3>2. Expected future flood depth above ground</h3>"
    if rep["depth_rows"]:
        body += ("<p style='color:#475569;font-size:0.9rem;margin:0 0 0.5rem 0'>How high the water is expected to "
                 "rise during different flood conditions relative to the ground at your house.</p>")
        table = pd.DataFrame(
            {f"By {y}": [R.depth_phrase(r["by_year"][y]["above_ground_ft"]) for r in rep["depth_rows"]] for y in hz},
            index=[r["label"] for r in rep["depth_rows"]])
        st.markdown(_CARD.format(body=body), unsafe_allow_html=True)
        st.dataframe(table, use_container_width=True)
    else:
        body += ("<p style='color:#475569'>Present-day flood levels for this community have not been entered yet "
                 "(Developer > Data and settings).</p>")
        st.markdown(_CARD.format(body=body), unsafe_allow_html=True)

    # 3+. Damage by action
    n = 3
    st.markdown(_CARD.format(body=f"<h3>{n}. Cumulative damage depending on action</h3>"
                             "<p style='color:#475569;font-size:0.9rem;margin:0'>Expected flood damage from now "
                             "through each horizon, depending on the action you take. Bars show the expected value; "
                             "the thin lines show the range."
                             + (" " + _html.escape(R.elevate_sentence(rep)) if R.elevate_sentence(rep) else "")
                             + "</p>"), unsafe_allow_html=True)
    st.plotly_chart(_damage_chart(rep), use_container_width=True, config={"displayModeBar": False})
    cols = st.columns(len(hz))
    for col, y in zip(cols, hz):
        with col:
            lines = [f"<div style='font-weight:700;color:#0f172a;margin-bottom:0.3rem'>By {y}</div>"]
            for it in rep["damage"].get(y, []):
                lines.append(f"<div class='adapt-dmg-line'>{_html.escape(it['label'])}: <b>{R.money(it['p50'])}</b>, "
                             f"range {R.money(it['p05'])} – {R.money(it['p95'])}</div>")
                if it["avoided"] is not None:
                    lines.append(f"<div class='adapt-dmg-sub'>Avoids {it['avoided'] * 100:.0f}% of the expected damage</div>")
            st.markdown(_CARD.format(body="".join(lines)), unsafe_allow_html=True)

    st.caption(f"Let us know if any information about your house is wrong, or if you want other horizons. "
               f"Contact {rep['contact']}. Damage estimates are planning estimates, not appraisals.")
