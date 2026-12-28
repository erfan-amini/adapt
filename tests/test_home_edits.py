"""My home edits: rerun for one home, saved versions and the way back.

Run:  python tests/test_home_edits.py   (or pytest)

The sheet backend is replaced by a small local server that follows
docs/backend/home_edits.gs; nothing is sent to the real sheet.
"""
import http.server
import json
import os
import sys
import threading

import numpy as np

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, os.path.dirname(HERE))

from adapt_core import config as C  # noqa: E402
from adapt_core import engine as E  # noqa: E402
from adapt_core import home_edits as H  # noqa: E402
from adapt_core import home_report as R  # noqa: E402
from adapt_core import inventory as I  # noqa: E402
from adapt_core.bundle import load_bundle  # noqa: E402

KEY = "test-key"
SLUG = "Shinnecock"


class Sheet(http.server.BaseHTTPRequestHandler):
    rows, ready = [], True

    def do_POST(self):
        b = json.loads(self.rfile.read(int(self.headers["Content-Length"])))
        if b.get("key") != KEY:
            out = {"error": "Wrong or missing password"}
        elif not Sheet.ready:
            out = {"error": "Unknown action: " + b["action"]}
        elif b["action"] == "saveHomeEdit":
            d = {k: str(v) for k, v in b["data"].items()}
            d["version"] = str(1 + sum(r["ID"] == d["ID"] and r["loc"] == b["location"] for r in Sheet.rows))
            Sheet.rows.append({**d, "loc": b["location"], "review": "", "reviewed_at": "", "reviewer": ""})
            out = {"ok": True, "version": int(d["version"])}
        elif b["action"] == "listHomeEdits":
            out = {"rows": [r for r in Sheet.rows if r["loc"] == b["location"]]}
        elif b["action"] == "reviewHomeEdit":
            r = next(r for r in Sheet.rows if (r["loc"], r["ID"], r["version"]) ==
                     (b["location"], b["ID"], str(b["version"])))
            r.update({k: b[k] for k in ("review", "reviewed_at", "reviewer")})
            out = {"ok": True}
        else:
            out = {"rows": [r for r in Sheet.rows if r["ID"] == b["ID"] and r["loc"] == b["location"]]}
        self.send_response(200)
        self.end_headers()
        self.wfile.write(json.dumps(out).encode())

    def log_message(self, *a):
        pass


srv = http.server.HTTPServer(("127.0.0.1", 0), Sheet)
threading.Thread(target=srv.serve_forever, daemon=True).start()
C.SURVEY_API_URL = f"http://127.0.0.1:{srv.server_port}/exec"
ENTRY = load_bundle(os.path.join(C.DATA_DIR, SLUG), SLUG)
CFG = C.LOCATION_DEFAULTS[SLUG]
CUR = E.DamageCurves(C.CURVES_DIR)


def _home():
    """A one-family home with damage by 2055."""
    b, a = ENTRY["buildings"], ENTRY["bldg_attrs"]
    d = b[(b.TargetYear == 2055) & (b.Action == "No mitigation") & (b.SLR == "50th-percentile")
          & b.occupancy_type.str.startswith("RES1")].sort_values("CumEAD_P50", ascending=False)
    bid = int(d.id.iloc[0])
    return bid, a[a.id.astype(int) == bid].iloc[0]


def test_same_values_give_the_community_result():
    bid, row = _home()
    new = H.rerun(ENTRY, bid, H.current_values(row), CUR)
    for scn in ("50th-percentile", "90th-percentile"):
        a = R.build_report(ENTRY, CFG, bid, "x", scenario=scn)["damage"]
        b = R.build_report(new, CFG, bid, "x", scenario=scn)["damage"]
        for y in a:
            assert [i["action"] for i in a[y]] == [i["action"] for i in b[y]]
            for i, j in zip(a[y], b[y]):
                assert all(abs(i[k] - j[k]) < 0.02 for k in ("p05", "p50", "p95")), (scn, y, i, j)


def test_value_scales_the_damage_and_the_entry_is_not_changed():
    bid, row = _home()
    v = H.current_values(row)
    before = ENTRY["bldg_attrs"].copy()
    twice = {**v, "structure_value": 2 * v["structure_value"], "content_value": 2 * v["content_value"]}
    a = R.expected_damage(R.build_report(ENTRY, CFG, bid, "x"))
    rep = R.build_report(H.rerun(ENTRY, bid, twice, CUR), CFG, bid, "x")
    b = R.expected_damage(rep)
    assert all(abs(b[y] - 2 * a[y]) < 0.05 for y in a) and rep["structure_value"] == twice["structure_value"]
    assert ENTRY["bldg_attrs"].equals(before)
    dry = H.rerun(ENTRY, bid, {**v, "ground_elevation": 60.0}, CUR)
    assert all(x == 0 for x in R.expected_damage(R.build_report(dry, CFG, bid, "x")).values())


def test_versions_are_only_added():
    bid, row = _home()
    v0 = H.current_values(row)
    loc = H.survey_location(SLUG, CFG)
    assert loc == "shinnecock" and H.read_versions(loc, bid, KEY) == []
    v1 = {**v0, "structure_value": 500000.0, "content_value": 250000.0}
    assert H.save_version(loc, bid, v1, v0, H.EDITED, "contractor", "1 Test Rd", KEY)["version"] == 1
    assert H.save_version(loc, bid, v0, v0, H.ORIGINAL, "", "1 Test Rd", KEY)["version"] == 2
    got = H.read_versions(loc, bid, KEY)
    assert [g["status"] for g in got] == ["edited", "original"] and got[0]["values"]["structure_value"] == 500000.0
    assert json.loads(Sheet.rows[0]["original"])["structure_value"] == v0["structure_value"]
    assert H.changes(v0, got[0]["values"])[0][0] == "Building value" and H.changes(v0, got[1]["values"]) == []


def test_backend_problems_are_reported():
    for key, ready, word in (("wrong", True, "password"), (KEY, False, "not set up"), ("", True, "no project password")):
        Sheet.ready = ready
        try:
            H.read_versions("shinnecock", 1, key)
            raise AssertionError("no error")
        except H.BackendError as e:
            assert word in str(e), e
        finally:
            Sheet.ready = True


def test_changes_that_read_the_same_are_left_out():
    v = {f: None for f in H.FIELDS} | {"occupancy_type": "RES1", "content_value": 101568.8, "foundation_height": 10.0}
    w = {**v, "occupancy_type": "RES1-1SNB", "content_value": 101569.0, "foundation_height": 2.0}
    assert H.changes(v, w) == [("First floor above the ground (ft)", "10.0", "2.0")]


def test_approved_edits_go_on_top_of_the_inventory():
    import tempfile
    import pandas as pd
    Sheet.rows.clear()
    nsi = pd.DataFrame({"ID": [1, 2, 3], "occupancy_type": ["RES1"] * 3, "foundation_type": ["C", "S", "B"],
                        "number_of_stories": [1.0, 2.0, 1.0], "foundation_height": [2.0, 1.0, 3.0],
                        "ground_elevation": [5.0] * 3, "structure_value": [80000.0, 160000.0, 240000.0],
                        "content_value": [40000.0, 80000.0, 120000.0], "year_built": [1980.0] * 3, "area": [1000.0] * 3})
    with tempfile.TemporaryDirectory() as d:
        # no wear file: the value stays after wear
        t, basis, n = I.prepare(nsi, d, "X")
        assert basis == C.VALUE_AFTER_WEAR and n == 0 and t.structure_value.tolist() == nsi.structure_value.tolist()
        pd.DataFrame({"BuildingID": [1, 2, 3], "kept": [0.8, 0.8, 0.6]}).to_csv(I.wear_path(d, "X"), index=False)
        t, basis, n = I.prepare(nsi, d, "X")
        assert basis == C.VALUE_BEFORE_WEAR and np.allclose(t.structure_value, [100000, 200000, 400000])
        assert np.allclose(t.content_value, [50000, 100000, 200000])
        base = {int(r["ID"]): H.current_values(r) for r in t.to_dict("records")}
        H.save_version("x", 1, {**base[1], "structure_value": 150000.0}, base[1], H.EDITED, "", "", KEY)
        H.save_version("x", 1, {**base[1], "structure_value": 180000.0, "foundation_height": 4.0}, base[1], H.EDITED,
                       "", "", KEY)
        H.save_version("x", 2, {**base[2], "number_of_stories": 1.0}, base[2], H.EDITED, "", "", KEY)
        v = H.list_versions("x", KEY)
        assert [(w["id"], w["version"]) for w in H.waiting(v)] == [(1, 2), (2, 1)] and not len(H.approved_table(v))
        H.review_version("x", 1, 2, H.APPROVED, "Erfan", KEY)
        H.review_version("x", 2, 1, H.REJECTED, "Erfan", KEY)
        v = H.list_versions("x", KEY)
        ap = H.approved_table(v)
        assert not H.waiting(v) and ap.ID.tolist() == [1] and ap.version.tolist() == [2]
        assert ap.structure_value.tolist() == [180000.0] and ap.foundation_height.tolist() == [4.0]
        assert ap.number_of_stories.isna().all() and "address" not in ap and "note" not in ap      # only what changed
        I.write_approved(ap, d, "X")
        t, _, n = I.prepare(nsi, d, "X")
        assert n == 1 and np.allclose(t.structure_value, [180000, 200000, 400000]) and t.foundation_height[0] == 4.0
        assert t.home_edit_version.notna().tolist() == [True, False, False]
        # a later approved version that starts from the approved data keeps the earlier changes
        now = H.current_values(t.iloc[0])
        H.save_version("x", 1, {**now, "area": 1200.0}, now, H.EDITED, "", "", KEY)
        H.review_version("x", 1, 3, H.APPROVED, "Erfan", KEY)
        ap = H.approved_table(H.list_versions("x", KEY))
        assert ap.structure_value.tolist() == [180000.0] and ap.area.tolist() == [1200.0] and ap.version.tolist() == [3]
        # value-after-wear runs: the owner's rebuild cost gets NSI's wear
        t, _, _ = I.prepare(nsi, d, "X", C.VALUE_AFTER_WEAR)
        assert np.allclose(t.structure_value, [144000, 160000, 240000])
        # taking the approval back
        for k in (2, 3):
            H.review_version("x", 1, k, "", "", KEY)
        assert I.write_approved(H.approved_table(H.list_versions("x", KEY)), d, "X") is None
        assert I.prepare(nsi, d, "X")[2] == 0


def test_height_above_the_ground():
    rep = {"dfe_ft": 11.0, "shortfall_ft": 3.9, "ground_ft": 5.6}         # lowest floor 7.1 ft
    assert R.elevate_sentence(rep).endswith("11.0 ft above sea level, or 5.4 ft above the ground.")
    assert R.elevate_sentence({**rep, "ground_ft": 12.0}).endswith("11.0 ft above sea level.")
    assert R.elevate_sentence({**rep, "ground_ft": None}).endswith("11.0 ft above sea level.")
    assert R.elevate_sentence({**rep, "shortfall_ft": -1.0}) == ""


def test_checks_and_codes():
    bid, row = _home()
    v = H.current_values(row)
    assert H.check(v) == [] and H.check({**v, "structure_value": 0.0}) and H.check({**v, "foundation_height": None})
    assert H.occupancy_code("RES1", 2, True) == "RES1-2SWB" and H.occupancy_code("RES1", 5, False) == "RES1-3SNB"
    assert H.occupancy_code("RES1", 2, True, True) == "RES1-SLWB" and H.occupancy_code("RES3A", 2, True) == "RES3A"
    assert E.nsi_to_soid(H.occupancy_code("RES1", 1, False), "S", 1)[0] == "R11N"
    assert np.isclose(H._num("1,250.5"), 1250.5) and H._num("") is None


if __name__ == "__main__":
    for k, f in list(globals().items()):
        if k.startswith("test_"):
            f()
            print("ok", k)
    print("PASS")
