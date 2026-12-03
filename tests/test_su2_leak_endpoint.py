import json
import shutil
import struct
import subprocess
from types import SimpleNamespace

import numpy as np
import pytest

from opencad.sim import su2
from opencad.sim import su2_leak_endpoint as endpoint

NAMES = ("x", "y", "z", "Density", "Momentum_x", "Momentum_y", "Momentum_z",
         "Grid_Velocity_x", "Grid_Velocity_y", "Grid_Velocity_z")
ROWS = ((5, 2, 1, 2, 2, 3, 5, 0, 2, 0), (4, 2, 1, 1, 7, 0, -2, 1, 0, 0))
DECK = ("MULTIZONE= YES\nCONFIG_LIST= ( zone_1.cfg, zone_2.cfg )\nREF_DIMENSIONALIZATION= DIMENSIONAL\n"
        "TURBOMACHINERY_KIND= AXIAL AXIAL\nMARKER_TURBOMACHINERY= ( inlet, mixout1, mixin2, outlet )\n"
        "MARKER_INLET= ( hub_leak1, 1.02, 210, -1, 0, 0 )\nOUTER_ITER= 1\n")
KEY = "9" * 64


def binary(path, names=NAMES, rows=ROWS):
    data = struct.pack("<5i", 535532, len(names), len(rows), 0, 0)
    data += b"".join(n.encode().ljust(33, b"\0") for n in names)
    data += b"".join(struct.pack(f"<{len(names)}d", *r[:len(names)]) for r in rows)
    path.write_bytes(data)


@pytest.fixture
def case(tmp_path):
    d = tmp_path / "choke"
    d.mkdir()
    (d / "run.cfg").write_text(DECK)
    (d / "zone_1.cfg").write_text("GRID_MOVEMENT= ROTATING_FRAME\n")
    (d / "history.csv").write_text('"Time_Iter","Outer_Iter","MassFlowIn_1[1]","MassFlowOut_2[1]"\n0,0,10,20\n0,1,2,-1\n')
    binary(d / "restart_0.dat")
    strip = {"xyz": [list(row[:3]) for row in ROWS], "dual_normals_m2": [[0, 1, 0], [1, 0, 1]]}
    return d, endpoint.geometry(0, 4, [{"leak": strip, "blade_count": 4}, {"blade_count": 6}], {"hub_leak1": [0, 1]})


def test_signed_mesh_relative_flow_and_remote_cache(case):
    d, support = case
    record = endpoint.capture(d, support)
    # The first vertex contributes -1, the other (with its own mesh velocity) +4 per sector.
    assert record["mass_flow_kg_s"] == 12 and record["vertices"] == 2
    balance = record["stage_mass_balance"]
    assert balance == {"status": "measured", "time_iter": 0, "outer_iter": 1,
                       "station_markers": ["inlet", "mixout1", "mixin2", "outlet"], "row_blade_counts": [4, 6],
                       "inlet_kg_s": 8, "outlet_kg_s": -6, "out_minus_in_minus_hub_kg_s": -26, "percent_of_inlet": -325}
    done = {"code": 0, "hub_injection_endpoint": {**record, "solve_key": KEY}}
    assert endpoint.reported(d, done, KEY, support)["status"] == "measured"
    binary(d / "restart_0.dat", rows=ROWS[::-1])
    assert endpoint.reported(d, done, KEY, support)["status"] == "unavailable"
    (d / "restart_0.dat").unlink()  # normal remote return: only receipt and history come back
    assert endpoint.reported(d, done, KEY, support)["status"] == "measured"
    for field, wrong in (("time_iter", 1), ("outer_iter", 0), ("inlet_kg_s", -8), ("row_blade_counts", [6, 4])):
        stale = {**done["hub_injection_endpoint"], "stage_mass_balance": {**balance, field: wrong}}
        result = endpoint.reported(d, {**done, "hub_injection_endpoint": stale}, KEY, support)
        assert result["status"] == "measured" and result["stage_mass_balance"]["status"] == "unavailable"
    for field, wrong in (("zone", 1), ("blade_count", True), ("vertices", 1), ("mass_flow_kg_s", True),
                         ("mass_flow_kg_s", float("nan")), ("marker_sample_sha256", "f"), ("solve_key", "old")):
        invalid = {"code": 0, "hub_injection_endpoint": {**done["hub_injection_endpoint"], field: wrong}}
        assert endpoint.reported(d, invalid, KEY, support)["status"] == "unavailable"
    for key in ("marker_sample_sha256", "vertices", "zone"):
        incomplete = dict(done["hub_injection_endpoint"])
        del incomplete[key]
        assert endpoint.reported(d, {"code": 0, "hub_injection_endpoint": incomplete}, KEY, support)["status"] == "unavailable"
    assert endpoint.reported(d, {"code": 0}, KEY, support)["status"] == "unavailable"
    assert endpoint.reported(d, {**done, "code": 5}, KEY, support)["status"] == "unavailable"
    (d / "history.csv").write_text('"Outer_Iter","MassFlowIn_1[1]"\n0,9\n')
    assert endpoint.reported(d, done, KEY, support)["status"] == "unavailable"


def test_invalid_or_missing_native_operands(case):
    d, support = case
    for key, value in (("node_ids", [1, 0]), ("node_ids", [0, 2]), ("xyz", [[9, 9, 9], [4, 2, 1]]),
                       ("dual_normals_m2", None), ("dual_normals_m2", [[0, 0, 1], [0, float("inf"), 1]])):
        assert endpoint.capture(d, {**support, key: value})["status"] == "unavailable"
    path = d / "restart_0.dat"
    for names in (NAMES[:-1], NAMES[:-1] + ("y",)):
        binary(path, names)
        assert endpoint.capture(d, support)["status"] == "unavailable"
    for rho in (0, -1, float("nan")):
        binary(path, rows=[(*ROWS[0][:3], rho, *ROWS[0][4:]), ROWS[1]])
        assert endpoint.capture(d, support)["status"] == "unavailable"
    binary(path)
    (d / "zone_1.cfg").write_text("GRID_MOVEMENT= ROTATING_FRAME\nSYSTEM_MEASUREMENTS= US\n")
    assert endpoint.capture(d, support)["status"] == "unavailable"
    (d / "zone_1.cfg").write_text("GRID_MOVEMENT= ROTATING_FRAME\n")
    path.write_bytes(path.read_bytes()[:-1])
    assert endpoint.capture(d, support)["status"] == "unavailable"
    path.unlink()
    assert endpoint.capture(d, support)["status"] == "unavailable"


def test_station_control_does_not_replace_a_missing_operand(case):
    d, support = case
    for before, after in (("AXIAL AXIAL", "AXIAL RADIAL"), ("mixin2, outlet", "outlet, mixin2")):
        (d / "run.cfg").write_text(DECK.replace(before, after))
        rec = endpoint.capture(d, support)
        assert rec["status"] == "measured" and rec["stage_mass_balance"]["status"] == "unavailable"
    (d / "run.cfg").write_text(DECK)
    p = d / "history.csv"
    baseline = p.read_text()
    for before, after in (("Time_Iter", "Other"), ("MassFlowOut_2[1]", "MassFlowOut_1[1]"),
                          ("0,1,2,-1", "0,1,0,-1"), ("0,1,2,-1", "0,1,2,nan")):
        p.write_text(baseline.replace(before, after))
        rec = endpoint.capture(d, support)
        assert rec["status"] == "measured" and rec["stage_mass_balance"]["status"] == "unavailable"


def test_legacy_geometry_recovers_only_the_native_named_zone_and_roster(tmp_path):
    xyz = np.array([[1, 0, 0], [1, 1, 0], [1, 1, 1], [1, 0, 1]], float)
    strip = {"faces": 1, "xyz": xyz.tolist()}
    (tmp_path / "markers.json").write_text('{"hub_leak1":[0,1,2,3]}')
    np.save(tmp_path / "points_0.npy", xyz)
    mesh = tmp_path / "mesh.su2"
    original = "NZONE= 2\nIZONE= 1\nNDIME= 3\nNMARK= 1\nMARKER_TAG= hub_leak1\nMARKER_ELEMS= 1\n9 0 1 2 3\n"
    mesh.write_text(original)
    kernel = getattr(su2, "leak_dual_normals", None) or su2._endpoint_leak_normals
    origin, axis = np.array([0, 0, 0]), np.array([0, 1, 0])
    endpoint.recover_normals(tmp_path, 0, strip, origin, axis, kernel)
    assert np.array_equal(strip.pop("dual_normals_m2"), [[0.25, 0, 0]] * 4)
    for before, after in (("IZONE= 1", "IZONE= 2"), ("9 0 1 2 3", "9 0 1 2 4"), ("9 0 1 2 3", "5 0 1 2")):
        mesh.write_text(original.replace(before, after))
        endpoint.recover_normals(tmp_path, 0, strip, origin, axis, kernel)
        assert "dual_normals_m2" not in strip and strip["hub_area_unavailable"]


@pytest.mark.parametrize("code", [0, 1])
def test_ordinary_guest_writes_endpoint_without_volume_return(case, monkeypatch, code):
    d, support = case
    level = d.parent
    shutil.copy(d / "run.cfg", d / "case.cfg")
    shutil.copy(d / "history.csv", d / "run.csv")
    (level / "markers.json").write_text(json.dumps({"hub_leak1": [0, 1]}))
    zones = [{"blade_count": 4, "leak": support}, {"blade_count": 6}]
    staged = endpoint.stage(level, 0, 4, zones)
    assert staged == support
    (level / "cases.json").write_text(json.dumps({"hub_injection": staged, "cases": [
        {"dir": d.name, "run": True, "fields": False, "hub_injection_key": KEY},
    ]}))
    monkeypatch.chdir(level)
    monkeypatch.syspath_prepend(str(level))
    monkeypatch.setenv("OPENCAD_RANKS", "1")
    monkeypatch.setattr(subprocess, "Popen", lambda *args, **kwargs: SimpleNamespace(wait=lambda: code))
    monkeypatch.setattr(subprocess, "call", lambda *args, **kwargs: code)
    exec(compile(su2.DRIVER, "drive.py", "exec"), {})  # noqa: S102 -- execute the embedded driver's own source under test
    done = json.loads((d / "done.json").read_bytes())
    assert done["code"] == code
    measurement = done["hub_injection_endpoint"]
    assert measurement["status"] == ("unavailable" if code else "measured")
    if not code:
        assert measurement["mass_flow_kg_s"] == 12
        assert measurement["stage_mass_balance"]["out_minus_in_minus_hub_kg_s"] == -26
    assert not list(d.glob("fields*.f32"))
