import importlib.util
import json
from pathlib import Path

import pytest


HERE = Path(__file__).resolve().parent
spec = importlib.util.spec_from_file_location("stage35_gas_stencil", HERE / "gas_stencil.py")
stencil = importlib.util.module_from_spec(spec)
spec.loader.exec_module(stencil)


def test_native_and_two_independently_checked_settings():
    result = stencil.replay()
    assert result["original_points"] == 20
    assert result["instrumented_exit"] == 137
    assert result["new_solver_updates"] == 0
    cases = result["cases"]
    assert cases["U201"]["AP1"]["signed_inflow_kg_s"] < 0 < cases["0.2"]["AP1"]["signed_inflow_kg_s"]
    assert cases["0.1"]["AP1"]["signed_inflow_kg_s"] / cases["0.2"]["AP1"]["signed_inflow_kg_s"] == pytest.approx(0.397, abs=0.001)
    for label in ("0.1", "0.2"):
        assert cases[label]["AP2"]["signed_inflow_kg_s"] < 3 * cases["U201"]["AP2"]["signed_inflow_kg_s"]
        assert max(r["archived_sst_error_bound_kg_s"] for r in cases[label].values()) < 8.4e-18


def test_roe_face_changes_sign_when_both_cells_and_orientation_reverse():
    data = json.loads((HERE / "gas-stencil.json").read_bytes())
    center = data["probes"]["AP1"]
    neighbor, normal = next(iter(center["outward_normals_m2"].items()))
    cells = [data["sites"][n] for n in (center["point"], neighbor)]
    grid = [(a + b) / 2 for a, b in zip(*(c["grid_velocity"] for c in cells), strict=True)]
    states = []
    for cell in cells:
        u = cell["working"]
        vel, h, _ = stencil.gas(u, cell["entering_sst_k"])
        states.append((u, vel, h))
    outward = stencil.outward_mass(*states, normal, grid)
    opposite = stencil.outward_mass(*states[::-1], [-n for n in normal], grid)
    assert outward == pytest.approx(-opposite, rel=1e-12, abs=1e-24)


def test_changed_neighbor_direction_is_detected_on_measured_case():
    fixture = json.loads((HERE / "gas-stencil.json").read_bytes())
    point = next(iter(fixture["probes"]["AP1"]["outward_normals_m2"]))
    fixture["sites"][point]["direction"][4] = 0.0
    with pytest.raises(ValueError, match="differs from the archived residual"):
        stencil.measure(fixture, 0.2, "0.2")


def test_arbitrary_cap_estimate_stays_separate_from_registered_bounds():
    replay = stencil.replay(0.15)
    assert set(replay["cases"]) == {"U201", "0.2", "0.1"}
    estimate = replay["frozen_estimate"]
    assert estimate["cap"] == 0.15
    row = estimate["sites"]["AP2"]
    assert row["signed_inflow_kg_s"] == pytest.approx(-4.9000e-12, abs=1e-15)
    assert "archived_sst_error_bound_kg_s" not in row


@pytest.mark.parametrize("broken_archive", ["truncated", "missing-member"])
def test_damaged_temperature_reference_exits_cleanly(tmp_path, monkeypatch, capsys, broken_archive):
    import sys
    from zipfile import ZipFile

    (tmp_path / "first-gas-update.json").write_bytes((HERE / "first-gas-update.json").read_bytes())
    archive = tmp_path / "warm21-native.zip"
    if broken_archive == "truncated":
        archive.write_bytes(b"PK")
    else:
        with ZipFile(archive, "w"):
            pass
    monkeypatch.setattr(sys.modules[stencil.measured_updates.__module__], "HERE", tmp_path)
    monkeypatch.setattr(sys, "argv", ["gas_stencil.py"])
    assert stencil.main() == 2
    assert capsys.readouterr().err.strip()
