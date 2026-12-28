"""Share of the rebuild cost that NSI kept after wear, for every building.

Writes data/<Slug>/<Slug>_nsi_wear.csv (BuildingID, kept, source). The app
divides NSI's structure value by `kept` to get the full cost to rebuild, the
building value of FEMA's benefit-cost analysis (adapt_core/inventory.py).

NSI 2022 and 2019 (Pamunkey, Shinnecock, Mastic Beach, Gloucester)
    "Each structure is depreciated by 1% per year for the first 20 years", then
    routine maintenance keeps it at 80% (NSI technical documentation 2022 and
    2019). The latest year built NSI has for these buildings is 1999, so every
    one is past 20 years: kept = 0.80.
    The year is NSI's own. Gloucester's inventory carries newer years for some
    homes (elevation certificates), but the value was depreciated with NSI's
    year (source/NSI_EleCert_Gloucester_attributes.csv, latest 1999).

NSI 2026 (Hamilton and Howard Beach)
    Wear depends on age and on the census tract. The release has the full value
    next to the value after wear; their ratio for every home is in the value kit
    (data/_survey/hamiltonhowardbeach_value_kit.json, made on 26 Nov 2026). A
    building at the same point takes its own ratio. Other buildings (apartments,
    businesses, homes with no year built) take the median of the nine nearby NSI
    homes closest in age, the rule of adapt_core/nyc_values.py.

Run:  python tools/make_nsi_wear.py [Slug ...]
"""
import json
import os
import sys

import numpy as np
import pandas as pd

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, ROOT)

from adapt_core.nyc_values import nsi_keep  # noqa: E402

OLD_NSI = ("Pamunkey", "Shinnecock", "MasticBeach", "Gloucester")
SAME_POINT_DEG = 2e-5        # about 2 m; the kit rounds coordinates to 1e-5


def old_nsi(slug, inv):
    year = pd.to_numeric(inv["year_built"], errors="coerce")
    if slug == "Gloucester":
        src = pd.read_csv(os.path.join(ROOT, "data", slug, "source", "NSI_EleCert_Gloucester_attributes.csv"),
                          usecols=["fd_id", "med_yr_blt"])
        year = inv["ID"].map(src.drop_duplicates("fd_id").set_index("fd_id")["med_yr_blt"])
        assert year.notna().all()
    assert year.max() <= 1999, f"{slug}: a building newer than 1999 needs its own share"
    return pd.DataFrame({"kept": 0.80, "source": "NSI 1% a year, 20% at most"}, index=inv.index)


def nsi_2026(inv):
    with open(os.path.join(ROOT, "data", "_survey", "hamiltonhowardbeach_value_kit.json"), encoding="utf-8") as fh:
        kit = json.load(fh)
    w = np.asarray(kit["wear"], dtype=float)
    year = pd.to_numeric(inv["year_built"], errors="coerce")
    kept, source = [], []
    for lat, lon, y in zip(inv["latitude"], inv["longitude"], year):
        d = np.hypot(w[:, 0] - lat, w[:, 1] - lon)
        j = int(np.argmin(d))
        if d[j] < SAME_POINT_DEG:
            kept.append(w[j, 3])
            source.append("NSI 2026, this building")
        else:
            kept.append(nsi_keep(kit, lat, lon, int(y) if y == y else 0))
            source.append("NSI 2026, similar homes nearby")
    return pd.DataFrame({"kept": kept, "source": source}, index=inv.index)


def main(slugs):
    for slug in slugs:
        inv = pd.read_excel(os.path.join(ROOT, "data", slug, f"DDD___{slug}___NSI.xlsx"))
        t = nsi_2026(inv) if slug == "HamiltonHowardBeach" else old_nsi(slug, inv)
        assert t["kept"].between(0.4, 1.0).all(), slug
        out = pd.DataFrame({"BuildingID": inv["ID"].astype(int), "kept": t["kept"].round(4), "source": t["source"]})
        out.to_csv(os.path.join(ROOT, "data", slug, f"{slug}_nsi_wear.csv"), index=False)
        one = inv["occupancy_type"].astype(str).str.startswith("RES1")
        full = inv["structure_value"] / t["kept"]
        print(f"{slug}: {len(out)} buildings, kept median {t['kept'].median():.3f}; one-family homes, median value "
              f"${inv.structure_value[one].median():,.0f} after wear, ${full[one].median():,.0f} before | "
              + ", ".join(f"{k}: {v:,}" for k, v in t["source"].value_counts().items()))


if __name__ == "__main__":
    main(sys.argv[1:] or list(OLD_NSI) + ["HamiltonHowardBeach"])
