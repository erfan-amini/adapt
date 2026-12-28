"""FEMA zone per building and the Army Corps curves (engine 1.2).

Run:  python tests/test_zones_and_curves.py   (or pytest)
"""
import os
import sys

import numpy as np
import pandas as pd

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, os.path.dirname(HERE))

from adapt_core import engine as E  # noqa: E402
from adapt_core import config as C  # noqa: E402

CUR = E.DamageCurves(C.CURVES_DIR)


def dmg(occ, fnd, stories, depth, zone="AE", fh=2.0, value=400000.0, **kw):
    """No-mitigation damage with the first floor at 20 ft and `depth` ft of water above it."""
    return E.single_event_damage(occ, fnd, stories, 20.0 - fh, fh, 20.0 + depth, "No mitigation", value, value / 2,
                                 CUR, 10.0, flood_zone=zone, ground_check=False, **kw)["total_usd"]


def test_army_corps_values():
    """Structure % + contents % (both of the structure value) printed in EGM 01-03 and EGM 04-01."""
    for occ, fnd, st, depth, pct in [
            ("RES1-1SNB", "C", 1, 3, 40.1 + 22.0), ("RES1-1SNB", "C", 1, -1, 2.5 + 2.4),
            ("RES1-2SNB", "S", 2, 3, 26.3 + 15.5), ("RES1-3SNB", "S", 3, 5, 36.2 + 21.3),
            ("RES1-1SWB", "B", 1, 3, 45.5 + 24.7), ("RES1-1SWB", "B", 1, -6, 0.8 + 2.1),
            ("RES1-2SWB", "B", 2, 3, 31.9 + 17.7), ("RES1-2SWB", "B", 2, 0, 17.9 + 11.9),
            ("RES1-SLNB", "C", 2, 2, 12.9 + 7.5), ("RES1-SLWB", "B", 2, 2, 28.2 + 16.1)]:
        for zone in ("AE", "A", "X", "X 0.2%", ""):
            assert abs(dmg(occ, fnd, st, depth, zone) - 4000.0 * pct) < 0.01, (occ, depth, zone)


def test_table_starts_and_ends():
    assert dmg("RES1-1SNB", "C", 1, -2) == 0 and dmg("RES1-2SWB", "B", 2, -8) == 0
    assert abs(dmg("RES1-1SNB", "C", 1, 23) - dmg("RES1-1SNB", "C", 1, 16)) < 1e-6
    for c in ("R11N", "R12N", "R13N", "R1SN", "R11B", "R12B", "R13B", "R1SB"):
        s, k, _, _ = CUR.select(c, "AE")
        assert len(s) == len(k) == 33 and s.max() <= 100 and k.max() <= 100
        assert np.all(np.diff(s) >= -1e-9) and np.all(np.diff(k) >= -1e-9)


def test_wave_zones_use_fema_table_2():
    name = E.DamageCurves.wave_curve_name
    assert [name("S", 1), name("B", 2), name("C", 2.5), name("W", 1), name("P", 3), name("I", 9)] == \
        ["slab", "Wall 2ft", "Wall 3ft", "Wall 2ft", "Elevated (Open)+2ft", "Elevated (Open)+8ft"]
    assert CUR.select("R11N", "Coastal A", "S", 1)[2:] == (658, 488)
    assert CUR.select("R12B", "VE", "B", 1.5)[2:] == CUR.select("R12B", "Coastal A", "B", 1.5)[2:] != (658, 488)
    # with waves the damage is never below the still-water damage once the water is above the floor
    for occ, fnd, st in (("RES1-1SNB", "S", 1), ("RES1-1SWB", "B", 1), ("RES1-2SWB", "B", 2), ("RES1-2SNB", "C", 2)):
        for d in (1, 2, 3, 5, 8):
            assert dmg(occ, fnd, st, d, "VE") >= dmg(occ, fnd, st, d, "AE") * 0.99, (occ, d)


def test_other_buildings_keep_hazus_defaults_of_their_zone():
    for soid in ("R3A1N", "R3A1B", "R21N", "C1LN", "R4LN"):
        for zone, col in (("AE", "HazardR"), ("X", "HazardR"), ("Coastal A", "HazardCA"), ("VE", "HazardCV")):
            want = CUR.smap[(CUR.smap.SOccupId == soid) & (CUR.smap[col] == 1)].BldgDmgFnId.iloc[0]
            assert CUR.select(soid, zone)[2] == want, (soid, zone)


def test_each_building_uses_its_own_zone():
    years = np.arange(2025, 2031)
    wl = pd.DataFrame({"Year": years, "MC_0001": 11.0, "MC_0002": 12.0})
    row = dict(occupancy_type="RES1-1SNB", number_of_stories=1, foundation_type="S", foundation_height=1.0,
               ground_elevation=8.0, structure_value=400000.0, content_value=200000.0)
    nsi = pd.DataFrame([{"ID": 1, **row}, {"ID": 2, **row}, {"ID": 3, **row}])
    zones = pd.DataFrame({"BuildingID": [1, 2], "flood_zone": ["AE", "VE"]})
    r = E.run_location(nsi, wl, wl, CUR, E.RunSettings(location="T", bfe_ft=10, target_years=[2030]), zones=zones)
    lk = r.bldg_lookup.set_index("BuildingID")
    assert list(lk.FloodZone) == ["AE", "VE", ""] and list(lk.StructureCurve) == ["COE-1N", 658, "COE-1N"]
    b = r.bldg_cumdmg.query("Action == 'No mitigation' and SLR == '50th-percentile'").set_index("BuildingID").P50
    assert b[2] > b[1] == b[3] and any("no FEMA zone" in w for w in r.warnings)


if __name__ == "__main__":
    for k, f in list(globals().items()):
        if k.startswith("test_"):
            f()
            print("ok", k)
    print("PASS")
