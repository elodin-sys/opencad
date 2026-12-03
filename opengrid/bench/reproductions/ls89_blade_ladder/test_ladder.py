import gzip
import hashlib
import importlib.util
import json
from pathlib import Path

import pytest

HERE = Path(__file__).resolve().parent
spec = importlib.util.spec_from_file_location("ls89_native_ladder", HERE / "check.py")
reader = importlib.util.module_from_spec(spec)
spec.loader.exec_module(reader)


def test_enrolled_profiles_and_healthy_constant_on_identical_native_stations():
    fixture = reader.original()
    profiles = {lv["label"]: lv["profile"] for lv in fixture["levels"]}
    original = reader.assess(fixture, profiles)
    assert (original["status"], original["stations"], original["unresolved_stations"],
            original["three_level_gci_unresolved_stations"]) == ("passed", 951, 0, 86)
    assert original["interval_certificate"] == {
        "touching_failed_knot": 0,
        "certified": 675,
        "uncertified_between_passing_knots": 275,
    }
    manufactured = {label: {"x": p["x"], "y": [0.5] * len(p["x"])} for label, p in profiles.items()}
    healthy = reader.assess(fixture, manufactured)
    assert (healthy["status"], healthy["unresolved_stations"], healthy["interval_certificate"]["certified"]) == (
        "passed", 0, 950)


def test_corrupt_fixture_and_partial_candidate_are_unavailable(tmp_path):
    altered = tmp_path / "different.gz"
    altered.write_bytes(gzip.compress(gzip.decompress(reader.FIXTURE.read_bytes()) + b" "))
    with pytest.raises(ValueError, match="Different attempt-30"):
        reader.original(altered)
    plan = tmp_path / "candidate.json"
    plan.write_text(json.dumps({"case": "ls-89", "condition": "MUR43", "levels": [{"label": "1"}]}))
    pin = hashlib.sha256(plan.read_bytes()).hexdigest()
    with pytest.raises(ValueError, match="three native levels"):
        reader.candidate(plan, pin, reader.original())
    with pytest.raises(ValueError, match="Different bytes"):
        reader.candidate(plan, "0" * 64, reader.original())


def test_unknown_native_field_identity_is_refused(tmp_path):
    # A caller cannot substitute another field under the native receiver's digest.
    path = tmp_path / "surface_flow.dat"
    path.write_bytes(b"replacement")
    with pytest.raises(ValueError, match="Different bytes"):
        reader.verified(path, hashlib.sha256(b"returned field").hexdigest())


def test_candidate_uses_replacement_native_pressures_when_public_archive_is_available(tmp_path):
    """Change only the coarse surface in a temporary return. This is a reader control."""
    import re

    fixture = reader.original()
    public = HERE.parents[3] / "results/_archive/m9-reevaluated/20261128T005837Z/ls-89/sim/cascadeRans"
    if not (public / "level-1/MUR43/surface_flow.dat").is_file():
        pytest.skip("native surface archive is local to the evidence checkout")
    native = public / "level-1"
    coarse = tmp_path / "level-1"
    (coarse / "MUR43").mkdir(parents=True)
    for name in ("mesh.su2", "mesh.json", "manifest.json", "provenance.json", "markers.json", "points.npy", "blade_rows.json"):
        (coarse / name).symlink_to(native / name)
    for name in set(reader.RETURNED) - {"surface_flow.dat"}:
        (coarse / "MUR43" / name).symlink_to(native / "MUR43" / name)
    lines = (native / "MUR43/surface_flow.dat").read_text().splitlines()
    header = next(line for line in lines if line.startswith("VARIABLES"))
    names = re.findall(r'"([^"]+)"', header)
    pressure = names.index("Pressure")
    for i, line in enumerate(lines):
        fields = line.split()
        if len(fields) == len(names) and re.match(r'^[+-]?[0-9.]', fields[0]):
            fields[pressure] = str(float(fields[pressure]) * 1.005)
            lines[i] = " ".join(fields)
    surface = coarse / "MUR43/surface_flow.dat"
    surface.write_text("\n".join(lines) + "\n")
    levels = []
    for row in fixture["levels"]:
        files = {name: row["inputs"]["MUR43/" + name] for name in reader.RETURNED}
        directory = public / ("level-" + row["label"])
        if row["label"] == "1":
            files["surface_flow.dat"] = reader.file_hash(surface)
            directory = coarse
        levels.append({"label": row["label"], "files": files, "directory": str(directory)})
    index = tmp_path / "index.json"
    index.write_text(json.dumps({"case": "ls-89", "condition": "MUR43", "levels": levels}))
    profiles, receipts = reader.candidate(index, reader.file_hash(index), fixture)
    baseline = {lv["label"]: lv["profile"] for lv in fixture["levels"]}
    assert profiles["1"]["x"] == baseline["1"]["x"] and profiles["1"]["y"] != baseline["1"]["y"]
    assert all(profiles[key] == baseline[key] for key in ("0.8", "0.64"))
    assert receipts[0]["surface_sha256"] == reader.file_hash(surface)
