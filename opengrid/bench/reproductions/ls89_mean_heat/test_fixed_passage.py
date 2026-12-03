"""A passing blade mean must not hide the measured local MUR235 error."""
import gzip
import hashlib
import sys
from pathlib import Path

import numpy as np
import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from ls89_mean_heat import fixed_passage, matched_spacing


def test_original_three_meshes_pass_the_mean_and_fail_the_profile():
    heat = fixed_passage.replay()["heat"]
    assert heat["mean_numerically_resolved"] and heat["mean_gci"] == pytest.approx(0.0042714870894)
    assert not heat["resolved"]
    assert (heat["knots"], heat["unresolved_knots"], heat["above_tolerance_knots"]) == (1754, 863, 791)


def test_shared_linear_profile_resolves_on_the_same_three_grids():
    coarse, pair = fixed_passage.fixtures()
    geo = {**pair["geometry"], "coarse": coarse["geometry"]}
    profiles = {k: 600 + 0.5 * np.asarray(v["arc_mm"]) for k, v in geo.items()}
    result = fixed_passage.local_result(geo, profiles, coarse["cells"])
    assert result["resolved"] and result["mean_numerically_resolved"]
    assert result["unresolved_knots"] == 0


def test_mixed_surface_updates_are_rejected(monkeypatch):
    def measure(path, geometry):
        return int(path.name), [], ""
    monkeypatch.setattr(fixed_passage, "native_profile", measure)
    with pytest.raises(ValueError, match="Different native updates"):
        fixed_passage.replay([Path("101"), Path("101"), Path("102")])


def test_substituted_surface_is_detected_by_the_native_signed_heat(tmp_path, monkeypatch):
    path = tmp_path / "surface_flow_000000.dat.gz"
    mesh = b"mesh"
    (tmp_path / "input").mkdir()
    (tmp_path / "input/mesh.su2").write_bytes(mesh)
    (tmp_path / "run.cfg").write_bytes(b"deck")
    (tmp_path / "history.csv").write_text("header\nrow\n")
    raw = b'VARIABLES = "x", "y", "Heat_Flux"\nZONE NODES= 2, ELEMENTS= 1\n0 0 -200\n1 0 -200\n1 2\n'
    path.write_bytes(gzip.compress(raw))
    xy = np.array([[0, 0], [1, 0]], dtype="<f8")
    edges = np.array([[0, 1]], dtype="<i8")
    geometry = {"run.cfg": hashlib.sha256(b"deck").hexdigest(), "input/mesh.su2": hashlib.sha256(mesh).hexdigest(),
                "surface_geometry_sha256": hashlib.sha256(xy.tobytes() + edges.tobytes()).hexdigest(),
                "chart_rows": [0, 1], "dual_length_m": [1]}
    columns = {"Time_Iter": [0], "Outer_Iter": [0], "Inner_Iter": [0], "HF": [200]}
    monkeypatch.setattr(matched_spacing, "read_columns", lambda raw, count: columns)
    with pytest.raises(ValueError, match="signed heat in its history row"):
        fixed_passage.native_profile(path, geometry)
    columns["HF"] = [-200]
    u, h, digest = fixed_passage.native_profile(path, geometry)
    assert u == 1 and np.allclose(h, 200 / 112.15) and hashlib.sha256(raw).hexdigest() == digest
