"""Keep invalid native values and incomplete handoffs from passing the Stage 35 check."""

import hashlib
import importlib.util
import json
import struct
import subprocess
import sys
from pathlib import Path

import numpy as np
import pytest

spec = importlib.util.spec_from_file_location("stage35_thermal", Path(__file__).with_name("stage35_thermal.py"))
thermal = importlib.util.module_from_spec(spec)
spec.loader.exec_module(thermal)


def write_zone(path, temperatures, rotor=True):
    fields = thermal.BASE_FIELDS + (thermal.GRID_VELOCITY if rotor else ())
    rows = np.zeros((len(temperatures), len(fields)), dtype="<f8")
    rows[:, 3] = 2.0
    rows[:, 4] = 2.0 * 400
    rows[:, 8] = 500.0
    rows[:, 7] = 2.0 * (np.asarray(temperatures) * 287.058 / 0.4 + 400**2 / 2 + 500.0)
    header = struct.pack("<5i", 535532, len(fields), len(rows), 0, 0)
    data = header + b"".join(name.encode().ljust(33, b"\0") for name in fields) + rows.tobytes()
    path.write_bytes(data)
    return hashlib.sha256(data).hexdigest(), fields


def test_temperature_across_blocks(tmp_path, monkeypatch):
    field = tmp_path / "rotor.dat"
    digest, fields = write_zone(field, [290, 120, 40, 140, 60])
    monkeypatch.setattr(thermal, "BLOCK_ROWS", 2)
    result = thermal.scan(field, digest, fields)
    assert result["below_floor"] == 2
    assert result["invalid_rows"] == 0
    assert result["minimum_native_id"] == 2
    assert result["minimum_K"] == pytest.approx(40)


def test_invalid_cell_cannot_pass(tmp_path):
    field = tmp_path / "rotor.dat"
    digest, fields = write_zone(field, [float("nan"), 290])
    result = thermal.scan(field, digest, fields)
    assert result["invalid_rows"] == 1
    assert result["below_floor"] == 0


def test_incomplete_or_wrong_source(tmp_path):
    field = tmp_path / "rotor.dat"
    digest, fields = write_zone(field, [290, 300])
    with pytest.raises(ValueError, match="receipt"):
        thermal.scan(field, "0" * 64, fields)
    with pytest.raises(ValueError, match="zone"):
        thermal.scan(field, digest, thermal.BASE_FIELDS)
    short = field.read_bytes()[:-1]
    field.write_bytes(short)
    with pytest.raises(ValueError, match="incomplete"):
        thermal.scan(field, hashlib.sha256(short).hexdigest(), fields)


@pytest.mark.parametrize("zone", ["rotor", "stator"])
@pytest.mark.parametrize(("temp", "expected_exit"), [(80.0, 1), (99.75, 1), (200.0, 2)])
def test_one_verified_zone_can_reject_but_cannot_pass_a_pair(tmp_path, zone, temp, expected_exit):
    path = tmp_path / "field.dat"
    digest, _ = write_zone(path, [290, temp], rotor=zone == "rotor")
    inputs = {zone: path.name, zone + "_sha256": digest}
    manifest = tmp_path / "candidate.json"
    manifest.write_text(json.dumps({"controls": {"stage-35": {"checkpoint-temperature": inputs}}}))
    result = subprocess.run([sys.executable, "-IB", str(Path(__file__).with_name("run.py")),
                             "--candidate", str(manifest), "--case", "stage-35", "--control", "checkpoint-temperature"],
                            capture_output=True, text=True)
    assert result.returncode == expected_exit
    report = json.loads(result.stdout)
    evidence = report["cases"]["stage-35"]["controls"]["checkpoint-temperature"]["evidence"]
    assert evidence["missing_zones"] == (["stator"] if zone == "rotor" else ["rotor"])
    assert evidence[zone]["below_floor"] == int(temp < 100)
    assert evidence[zone]["below_floor_even_at_zero_turbulent_energy"] == int(temp == 80)
    assert evidence[zone]["minimum_at_zero_turbulent_energy_K"] == pytest.approx(temp + 500 * .4 / 287.058)
    assert not report["selected_checks_passed"] and not report["spending_authorized"]


def test_single_zone_wrong_pin_is_unavailable(tmp_path):
    path = tmp_path / "field.dat"
    write_zone(path, [80])
    proc = subprocess.run([sys.executable, "-IB", str(Path(__file__).with_name("stage35_one_zone_thermal.py")),
                           "--zone", "rotor", str(path), "--sha256", "0" * 64], capture_output=True, text=True)
    assert proc.returncode == 2 and json.loads(proc.stdout)["status"] == "input_error"
