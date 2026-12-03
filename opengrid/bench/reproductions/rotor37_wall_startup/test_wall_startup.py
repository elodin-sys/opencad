import gzip
import hashlib
import json
import runpy
import struct
from pathlib import Path

import numpy as np
import pytest

HERE = Path(__file__).resolve().parent
CHECK = runpy.run_path(str(HERE / "check.py"))
REF = json.loads((HERE / "reference.json").read_bytes())


def fixture():
    with gzip.open(HERE / "sample.json.gz") as stream:
        data = json.load(stream)
    raw = bytes.fromhex("".join(data["restarts"]["repaired"]["rows"]))
    rows = np.frombuffer(raw, dtype="<f8").reshape(-1, 12).copy()
    markers = {}
    for i, tags in enumerate(data["markers"]):
        for tag in tags:
            markers.setdefault(tag, []).append(i)
    return rows, np.array(data["xyz"]), markers


def test_authentic_subsets_preserve_every_class_and_their_scope():
    old = CHECK["sample"]("original", REF)
    new = CHECK["sample"]("repaired", REF)
    assert old["scope"] == new["scope"] == "portable selected rows only"
    assert old["field_health"]["invalid_points"] == new["field_health"]["invalid_points"] == 0
    assert old["failed_wall_points"] == old["wall_points"] == new["wall_points"] == 50
    assert new["field_health"]["points"] == 51 and len(new["wall_groups"]) == 29
    assert old["failed_stationary_open_points"] == 22 and new["failed_stationary_open_points"] == 0
    assert new["passed"] and not old["passed"] and not new["matched_throughflow_or_temperature_assessed"]


@pytest.mark.parametrize("marker,component", [
    (("shroud", "outlet"), 4), (("hub_static", "hub_leak"), 8), (("shroud", "inlet"), 9),
    (("blade",), 4), (("hub", "periodic1"), 9),
])
def test_single_stationary_or_rotating_damage(marker, component):
    rows, xyz, markers = fixture()
    ids = set.intersection(*(set(markers[k]) for k in marker))
    rows[min(ids), component] += 5.0
    result = CHECK["assess"](rows, xyz, markers, REF, full=False)
    assert not result["passed"] and result["failed_wall_points"] == 1
    assert result["field_health"]["invalid_points"] == 0
    if "shroud" in marker or "hub_static" in marker:
        assert result["failed_stationary_open_points"] == 1


@pytest.mark.parametrize("component,value", [(3, 0.0), (8, float("nan")), (7, 0.0)])
def test_interior_field_health_and_global_coordinates(component, value):
    rows, xyz, markers = fixture()
    interior = (set(range(len(rows))) - set.union(*(set(v) for v in markers.values()))).pop()
    rows[interior, component] = value
    result = CHECK["assess"](rows, xyz, markers, REF, full=False)
    assert result["failed_wall_points"] == 0 and result["field_health"]["invalid_points"] == 1
    assert not result["passed"]
    rows[[0, 1], :3] = rows[[1, 0], :3]
    with pytest.raises(ValueError, match="global point IDs"):
        CHECK["assess"](rows, xyz, markers, REF, full=False)


def test_native_sample_truncation_wrong_target_or_pin_cannot_pass(tmp_path):
    # A full-sized native header cannot certify missing content or the wrong mesh.
    pin = hashlib.sha256(b"x").hexdigest()
    path = tmp_path / "initial.dat"
    path.write_bytes(b"x")
    with pytest.raises(ValueError, match="initial.dat"):
        CHECK["native"](tmp_path, path, "0" * 64, REF)
    (tmp_path / "mesh.su2").write_text("NDIME= 3\n")
    with pytest.raises(ValueError, match="mesh.su2"):
        CHECK["native"](tmp_path, path, pin, REF)
    from rotor37_matched_thermal.extract import FIELDS, volume
    header = struct.pack("<5i", 535532, len(FIELDS), REF["target_points"], 0, 0)
    path.write_bytes(header + b"".join(k.encode().ljust(33, b"\0") for k in FIELDS))
    with pytest.raises(ValueError, match="truncated"):
        volume(path, points=REF["target_points"])
    rows, xyz, markers = fixture()
    with pytest.raises(ValueError, match="point count"):
        CHECK["assess"](rows, xyz, markers, REF, full=True)
