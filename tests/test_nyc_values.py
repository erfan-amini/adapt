"""Offline checks of the batch MOCEJ method 2 values (adapt_core/nyc_values.py).

NYC Open Data is replaced by small made-up footprints and lots, so the test
runs without a network. The rules checked are those of the survey tool's 🏙
button: point in a footprint (else within 15 m), the footprint's share of its
lot, the land share, NSI wear, and the reason for every building not valued.
"""
import numpy as np
import pandas as pd

from adapt_core import nyc_values as nv

LAT0, LON0 = 40.66, -73.84
KX = nv.KX * np.cos(np.radians(LAT0))


def _sq(cx_m, cy_m, half_m):
    """A square footprint (GeoJSON-like rings in lon/lat) centred cx, cy metres from the origin."""
    xs = np.array([-1, 1, 1, -1, -1]) * half_m + cx_m
    ys = np.array([-1, -1, 1, 1, -1]) * half_m + cy_m
    return [np.column_stack([LON0 + xs / KX, LAT0 + ys / nv.KY])]


def _pt(x_m, y_m):
    return LON0 + x_m / KX, LAT0 + y_m / nv.KY


def test_inside_and_distance():
    r = [np.array([[0, 0], [10, 0], [10, 10], [0, 10], [0, 0]], float)]
    assert nv._inside(5, 5, r) and not nv._inside(15, 5, r)
    assert abs(nv._dist(15, 5, r) - 5) < 1e-9
    hole = r + [np.array([[4, 4], [6, 4], [6, 6], [4, 6], [4, 4]], float)]
    assert not nv._inside(5, 5, hole)


def test_estimate(monkeypatch):
    fp = pd.DataFrame({
        "bin": ["1", "2", "3", "4"],
        "lot_bbl": ["4000010001", "4000010001", "4000020001", "4000030001"],
        "bbl": ["4000010001", "4000010001", "4000020001", "4000030001"],
        "shape_area": [300.0, 100.0, 500.0, 200.0],
        "rings": [_sq(0, 0, 5), _sq(30, 0, 5), _sq(100, 0, 5), _sq(200, 0, 5)],
    })
    lots = pd.DataFrame({
        "bbl": ["4000010001", "4000020001", "4000030001"],
        "bldgclass": ["A1", "K1", "B2"],
        "bldgarea": [2000.0, 9000.0, 0.0],
        "yearbuilt": [1950, 1990, 1960],
        "bsmtcode": [2, 0, 2],
        "bldg_share": [0.8, 0.7, np.nan],
        "value_year": [2027, 2027, np.nan],
    })
    monkeypatch.setattr(nv, "footprints", lambda *a: fp)
    monkeypatch.setattr(nv, "lot_records", lambda b: lots)
    kit = {"ppsf": 400.0, "land_median": 0.2,
           "wear": [[LAT0 + d / nv.KY, LON0, 1960, 0.5] for d in (0, 10, 20, 30)]}
    pts = [_pt(0, 0), _pt(30, 12), _pt(100, 0), _pt(200, 0), _pt(500, 500), (np.nan, np.nan)]
    points = pd.DataFrame({"ID": list("abcdef"), "longitude": [p[0] for p in pts],
                           "latitude": [p[1] for p in pts],
                           "occupancy_type": ["RES1", "COM1", "RES3", "RES1", "RES1", "RES1"]})
    out = nv.estimate(points, kit).set_index("ID")

    # a: inside footprint 1, 3/4 of the lot's footprint area, city land share, wear 0.5
    assert out.at["a", "status"] == nv.STATUS_OK
    assert out.at["a", "structure"] == np.floor(400 * 2000 * 0.75 * 0.8 * 0.5 + 0.5)
    assert out.at["a", "content"] == np.floor(out.at["a", "structure"] / 2 + 0.5)
    assert out.at["a", "land_source"] == "city 2027 values"
    # b: 7 m outside footprint 2 (snapped), 1/4 share; COM1 on a home lot is flagged
    assert out.at["b", "status"] == nv.STATUS_OK and 6 < out.at["b", "snap_m"] < 8
    assert out.at["b", "fp_share"] == 0.25 and "occupancy is COM1" in out.at["b", "note"]
    # c: not a home; d: no floor area; e: no footprint; f: no coordinates
    assert out.at["c", "reason"] == nv.R_NOT_HOME.format(cls="K1")
    assert out.at["d", "reason"] == nv.R_NO_AREA
    assert out.at["e", "reason"] == nv.R_NO_FP
    assert out.at["f", "reason"] == nv.R_NO_XY
    assert (out.loc[["c", "d", "e", "f"], "status"] == nv.STATUS_NO).all()


def test_no_wear_nearby(monkeypatch):
    fp = pd.DataFrame({"bin": ["1"], "lot_bbl": ["4000010001"], "bbl": ["4000010001"],
                       "shape_area": [100.0], "rings": [_sq(0, 0, 5)]})
    lots = pd.DataFrame({"bbl": ["4000010001"], "bldgclass": ["A1"], "bldgarea": [1500.0],
                         "yearbuilt": [1950], "bsmtcode": [2], "bldg_share": [np.nan], "value_year": [np.nan]})
    monkeypatch.setattr(nv, "footprints", lambda *a: fp)
    monkeypatch.setattr(nv, "lot_records", lambda b: lots)
    lon, lat = _pt(0, 0)
    out = nv.estimate(pd.DataFrame({"ID": ["a"], "longitude": [lon], "latitude": [lat]}),
                      {"ppsf": 400.0, "land_median": 0.2, "wear": [[0, 0, 1960, 0.5]] * 3})
    assert out.at[0, "reason"] == nv.R_NO_WEAR and out.at[0, "land_source"] == "area median"
