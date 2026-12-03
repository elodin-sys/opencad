"""Machines through the Python API (M7, D69): Stage 35's two rows composed into one SU2 multizone
file at the diagnostic factor 0.5, its record against the generated schema, the interface pair on
the exact station plane, the mixing-plane dry-run configuration, and the refusal of a
pitch-changing machine under `openfoam`."""

from __future__ import annotations

import json
from pathlib import Path

import opengrid
import pytest
from jsonschema import Draft202012Validator

ROOT = Path(__file__).resolve().parents[1]
MACHINE = json.loads((ROOT / "tests/fixtures/machine-stage35-su2.json").read_text())


def schema(name: str) -> Draft202012Validator:
    return Draft202012Validator(json.loads((ROOT / f"schemas/{name}.json").read_text()))


def test_the_machine_specification_matches_its_schema() -> None:
    errors = list(schema("MachineSpec").iter_errors(MACHINE))
    assert not errors, errors[:3]
    assert len(MACHINE["stations_m"]) == len(MACHINE["rows"]) + 1


@pytest.fixture(scope="module")
def stage35(tmp_path_factory) -> tuple[dict, Path]:
    output = tmp_path_factory.mktemp("stage35")
    record = json.loads(
        opengrid.mesh_machine(json.dumps(MACHINE), str(ROOT), output=str(output), factor=0.5)
    )
    return record, output


def test_stage35_composes_two_zones_joined_on_the_station_plane(stage35) -> None:
    record, _ = stage35
    assert not list(schema("MachineRecord").iter_errors(record))
    assert record["kind"] == {"kind": "pitch_changing"}
    assert record["writer"] == "su2_multizone"
    assert [row["id"] for row in record["rows"]] == ["rotor", "stator"]
    for row in record["rows"]:
        assert row["failed_gates"] in ([], ["moving_wall_corner_angle"]), row["id"]
    assert record["composed"] == []  # a one-passage zone is its row: the row's audit stands
    assert record["cells"] == sum(row["replicate"]["cells"] for row in record["rows"])
    (interface,) = record["interfaces"]
    assert interface["z_m"] == 0.04375
    assert interface["upstream"]["side"]["max_abs_dz_m"] == 0.0
    assert interface["downstream"]["side"]["max_abs_dz_m"] == 0.0
    assert max(interface["radial_extent_difference_m"]) < 1e-15
    up, down = interface["area_per_radian_m2"]
    assert abs(up - down) < 1e-6 * up
    assert "weights" not in interface  # a mixing plane is not a coverage pair
    assert any(stage["name"] == "replicate" for stage in record["perf"]["stages"])
    assert any(stage["name"] == "interface" for stage in record["perf"]["stages"])


def test_the_multizone_file_and_its_dry_run_name_every_marker(stage35) -> None:
    record, output = stage35
    assert set(record["writes"]["files"]) == {"mesh.su2", "config.cfg", "zone_1.cfg", "zone_2.cfg"}
    head = (output / "mesh.su2").open().readline()
    assert head.strip() == "NZONE= 2"
    config = (output / "config.cfg").read_text()
    assert "MARKER_MIXINGPLANE_INTERFACE= ( mixout1, mixin2 )" in config
    assert "MARKER_TURBOMACHINERY= ( inlet, mixout1, mixin2, outlet )" in config
    assert config.index("periodic1_1") < config.index("periodic1_2")
    rotor = (output / "zone_1.cfg").read_text()
    assert "GRID_MOVEMENT= ROTATING_FRAME" in rotor and "MARKER_SHROUD= ( shroud1 )" in rotor
    assert (output / "zone_2.cfg").read_text() == "GRID_MOVEMENT= NONE\n"


def test_a_pitch_changing_machine_is_refused_under_openfoam() -> None:
    machine = json.loads(json.dumps(MACHINE))
    for row in machine["rows"]:
        row["spec"]["profile"] = "openfoam"
    with pytest.raises(ValueError, match="mixing plane"):
        opengrid.mesh_machine(json.dumps(machine), str(ROOT), factor=0.5)
