"""Building inventory as the model reads it: value before wear, approved home edits.

The inventory file (DDD___<Slug>___NSI.xlsx) is never changed here. Two small
files next to it say what to do with it:

<Slug>_nsi_wear.csv            BuildingID, kept, source (tools/make_nsi_wear.py)
    NSI's structure value is what is left after wear (depreciated replacement
    value). `kept` is the share NSI kept, so value / kept is the full cost to
    rebuild today's house with the prices of the NSI release. FEMA's benefit-cost
    analysis uses that cost (building replacement value). NSI takes the contents
    as a share of the structure value, so the contents go up by the same factor.

<Slug>_approved_home_edits.csv  ID, version, approved_at and the changed fields
    Corrections that owners made in My home and the project team approved
    (adapt_core/home_edits.py). Blank = not changed. Values in it are costs to
    rebuild. No address, note or name is kept in this file.
"""
import os

import numpy as np
import pandas as pd

from adapt_core.config import VALUE_AFTER_WEAR, VALUE_BEFORE_WEAR

TEXT_FIELDS = ("occupancy_type", "foundation_type")
VALUE_FIELDS = ("structure_value", "content_value")
EDIT_COL = "home_edit_version"


def wear_path(folder, slug):
    return os.path.join(folder, f"{slug}_nsi_wear.csv")


def edits_path(folder, slug):
    return os.path.join(folder, f"{slug}_approved_home_edits.csv")


def read_wear(folder, slug):
    """Share of the rebuild cost NSI kept after wear, by building ID; None without the file."""
    p = wear_path(folder, slug)
    if not os.path.exists(p):
        return None
    d = pd.read_csv(p)
    return d.set_index(d["BuildingID"].astype(int))["kept"].astype(float)


def read_approved(folder, slug):
    """The approved owner corrections; None without the file or when it is empty."""
    p = edits_path(folder, slug)
    if not os.path.exists(p):
        return None
    d = pd.read_csv(p, dtype={f: str for f in TEXT_FIELDS})
    return d if len(d) else None


def write_approved(table, folder, slug):
    """Save the approved corrections used by a run (or remove the file when there are none)."""
    p = edits_path(folder, slug)
    if table is None or not len(table):
        if os.path.exists(p):
            os.remove(p)
        return None
    table.to_csv(p, index=False)
    return p


def prepare(nsi, folder, slug, basis=VALUE_BEFORE_WEAR, use_edits=True, edits=None):
    """The inventory with the chosen value basis and the approved corrections.

    edits: corrections to use instead of the saved file. Returns (table, basis
    used, number of corrected homes). A location without a wear file stays on the
    value after wear."""
    out = nsi.copy()
    ids = pd.to_numeric(out["ID"], errors="coerce")
    wear = read_wear(folder, slug)
    kept = ids.map(wear) if wear is not None else pd.Series(np.nan, index=out.index)
    if wear is None:
        basis = VALUE_AFTER_WEAR
    if basis == VALUE_BEFORE_WEAR:
        for f in VALUE_FIELDS:
            out[f] = pd.to_numeric(out[f], errors="coerce") / kept.fillna(1.0)
    ed = (edits if edits is not None else read_approved(folder, slug)) if use_edits else None
    n = 0
    if ed is not None and len(ed):
        pos = {int(i): k for k, i in zip(out.index, ids) if pd.notna(i)}
        out[EDIT_COL] = np.nan
        for r in ed.to_dict("records"):
            k = pos.get(int(r["ID"]))
            if k is None:
                continue
            n += 1
            out.at[k, EDIT_COL] = r.get("version")
            for f, v in r.items():
                if f not in out.columns or f in ("ID", EDIT_COL) or v is None or (isinstance(v, float) and np.isnan(v)):
                    continue
                if f in TEXT_FIELDS:
                    out[f] = out[f].astype(object)
                    out.at[k, f] = str(v)
                else:
                    if f in VALUE_FIELDS and basis == VALUE_AFTER_WEAR and np.isfinite(kept.get(k, np.nan)):
                        v = float(v) * float(kept[k])      # owners enter the cost to rebuild
                    out[f] = pd.to_numeric(out[f], errors="coerce").astype(float)
                    out.at[k, f] = float(v)
    return out, basis, n
