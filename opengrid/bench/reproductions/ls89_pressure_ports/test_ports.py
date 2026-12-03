import copy
import hashlib
import importlib.util
import json
from pathlib import Path

import numpy as np
import pytest

HERE = Path(__file__).resolve().parent
spec = importlib.util.spec_from_file_location("m49_public_ports", HERE / "check.py")
check = importlib.util.module_from_spec(spec)
spec.loader.exec_module(check)


def curve(fixture, name):
    rec = fixture["arms"][name]
    return {"x": fixture["signed_arc_mm"][rec["mesh_key"]], "y": rec["wall_mach"]}


@pytest.mark.parametrize("arm,complete", [(arm, arm not in {"plain2d300", "ew300p"}) for arm in check.ARMS])
def test_actual_original_port_coverage(arm, complete):
    fixture = check.original()
    result = check.observe(fixture, arm, curve(fixture, arm))
    assert result["counts"] == {"signed_arc": 26, "physical_landmark": int(complete), "unsupported": int(not complete)}
    tail = result["ports"][fixture["trailing_port"]]
    assert tail["requested_s_mm"] == pytest.approx(86.463)
    assert all(p["pressure_status"] == "available" for p in result["ports"] if p != tail)
    if complete:
        assert result["status"] == "complete"
        assert tail["sampled_s_mm"] == pytest.approx(-65.26409167564732, abs=2e-11)
        assert tail["landmark"]["chart"] == "top"
        assert tail["landmark"]["wall_distance_mm"] == pytest.approx(0.0012023719869119452)
        assert tail["static_pressure_pa"] != pytest.approx(check.P01 * (1 + 0.2 * curve(fixture, arm)["y"][-1]**2)**-3.5)
    else:
        assert result["status"] == "incomplete" and tail["static_pressure_pa"] is None
        assert "sampled_s_mm" not in tail and result["geometry_evidence"] is None


def test_never_clamp_and_do_not_decode_clipped_mach_as_measured_pressure():
    x = np.array([0., 1.])
    y = np.array([.0, .5])
    with pytest.raises(ValueError, match="outside"):
        check.pressure_at(x, y, 1.1)
    assert check.pressure_at(x, y, 0.35)["pressure_status"] == "lower_bound_only"
    assert check.pressure_at(x, y, 1.)["pressure_status"] == "available"


def test_geometry_or_field_identity_cannot_be_claimed_by_the_return():
    fixture = check.original()
    bad = copy.deepcopy(curve(fixture, "ew0p"))
    bad["x"][-1] += .9
    with pytest.raises(ValueError, match="original finite"):
        check.observe(fixture, "ew0p", bad)
    swapped = copy.deepcopy(fixture)
    swapped["nominal_geometry"]["sides_xy_mm"]["top"] = swapped["nominal_geometry"]["sides_xy_mm"]["bottom"]
    with pytest.raises(ValueError, match="reconstruct"):
        check.observe(swapped, "ew0p", curve(fixture, "ew0p"))


def test_missing_port_on_another_side_is_not_replaced_by_a_known_trailing_port():
    fixture = check.original()
    fixture["ports_xy_s_mm"][1][2] = 250.
    row = check.observe(fixture, "ew0p", curve(fixture, "ew0p"))["ports"][1]
    assert row["coverage"] == "unsupported" and row["static_pressure_pa"] is None


def test_original_load_uses_every_physical_port():
    fixture = check.original()
    measured = check.pressure_load(check.observe(fixture, "ew0p", curve(fixture, "ew0p"))["ports"])
    assert measured["status"] == "failed"
    assert measured["components"]["axial"]["force_N_m"] == pytest.approx(2770.92, abs=.01)
    assert measured["components"]["pitchwise"]["force_N_m"] == pytest.approx(1237.91, abs=.01)
    extended = check.observe(fixture, "ew300p", curve(fixture, "ew300p"))
    assert check.pressure_load(extended["ports"])["status"] == "unavailable"


def test_pressure_force_on_an_analytic_polygon_in_both_directions():
    angle = np.arange(27) * (2 * np.pi / 27)
    xy = np.column_stack((np.cos(angle), np.sin(angle)))
    area = 27 * np.sin(2 * np.pi / 27) / 2
    force = np.array([2900., 1300.])
    pressure = 12000 - xy @ force / area
    ports = [{"xy_mm": point * 1000, "static_pressure_pa": p, "pressure_status": "available"}
             for point, p in zip(xy, pressure, strict=True)]
    for loop in (ports, ports[::-1]):
        result = check.pressure_load(loop)
        assert result["status"] == "passed"
        assert [c["force_N_m"] for c in result["components"].values()] == pytest.approx(force)


def test_native_index_rejects_wrong_digest_and_mixed_arm(tmp_path):
    fixture = check.original()
    packet = {"arm": "ew0p", "case": "ls-89", "condition": "MUR43", "directory": "missing", "files": {}}
    index = tmp_path / "index.json"
    index.write_text(json.dumps(packet))
    with pytest.raises(ValueError, match="changed"):
        check.candidate(index, "0" * 64, fixture)
    sha = hashlib.sha256(index.read_bytes()).hexdigest()
    with pytest.raises(ValueError, match="Incomplete return"):
        check.candidate(index, sha, fixture)
    root = HERE.parents[3] / "results/_spikes/su2-dev/ls89-3d"
    if not (root / "ew0p").exists():
        return
    files = fixture["arms"]["ew0p"]["archive_sha256"]
    names = ("micro3d.json", "level-1/mesh.json", "level-1/blade_rows.json", "level-1/MUR43/case.cfg", "level-1/MUR43/done.json")
    packet.update(directory=str(root / "ew0p"), files={n: files[n] for n in names})
    index.write_text(json.dumps(packet))
    arm, series, _ = check.candidate(index, hashlib.sha256(index.read_bytes()).hexdigest(), fixture)
    assert check.observe(fixture, arm, series)["counts"]["physical_landmark"] == 1
    packet["arm"] = "ew300p"
    index.write_text(json.dumps(packet))
    with pytest.raises(ValueError, match="differs"):
        check.candidate(index, hashlib.sha256(index.read_bytes()).hexdigest(), fixture)
