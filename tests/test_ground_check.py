"""Ground check: no damage in a year unless the water is above the ground.

Run:  python tests/test_ground_check.py   (or pytest)

The FAST curves for homes with a basement start 4 ft below the first floor,
so without the check a basement home takes damage from water that stays below
its ground. With the check (engine 1.1, on by default) every action has zero
damage in a year whose water level is at or below the ground elevation, and
the same damage as before once the water is above the ground.
"""
import os
import sys

import numpy as np

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, os.path.dirname(HERE))

from adapt_core import engine as E  # noqa: E402
from adapt_core import config as C  # noqa: E402


def _curves():
    return E.DamageCurves(C.CURVES_DIR)


def test_basement_home_below_ground():
    cur = _curves()
    g, fh = 5.0, 2.5                                    # ground 5 ft, first floor 7.5 ft NAVD88
    for wl, expect_zero in [(4.0, True), (5.0, True), (5.5, False), (8.0, False)]:
        on = E.single_event_damage("RES1", "B", 1, g, fh, wl, "No mitigation", 300000, 150000, cur, 8.0)
        off = E.single_event_damage("RES1", "B", 1, g, fh, wl, "No mitigation", 300000, 150000, cur, 8.0,
                                    ground_check=False)
        if expect_zero:
            assert on["total_usd"] == 0.0, (wl, on)
            assert off["total_usd"] > 0.0, (wl, off)      # the curve alone gives basement damage here
        else:
            assert on["total_usd"] == off["total_usd"] > 0.0, (wl, on, off)


def test_every_action_and_year():
    cur = _curves()
    sc, cc, _, _ = cur.get(E.nsi_to_soid("RES1", "B", 2)[0], "A")
    WL = np.array([[3.0, 6.0], [4.9, 9.0], [5.0, 12.0]])          # (years, runs)
    g = 5.0
    kw = dict(WL=WL, FFE=7.0, BFE=8.0, H=10.0, util_cost=20000, struct_val=300000, cont_val=150000,
              struct_curve=sc, cont_curve=cc, apply_manuf_restriction=False, has_basement=True,
              is_manuf_home_flag=False, elev_min_shortfall_ft=0.0, one_story=False, add_story_ok=False)
    on = E.building_damages(**kw, ground_ft=g)
    off = E.building_damages(**kw)
    below = WL <= g
    assert np.all(on[:, below] == 0.0)
    assert np.array_equal(on[:, ~below], off[:, ~below])
    assert off[E.IX_BASE][below].max() > 0.0


if __name__ == "__main__":
    test_basement_home_below_ground()
    test_every_action_and_year()
    print("PASS")
