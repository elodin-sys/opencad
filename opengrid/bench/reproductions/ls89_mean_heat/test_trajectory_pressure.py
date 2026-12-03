import gzip
import hashlib
import json
from pathlib import Path
import sys

import pytest

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE.parent))
from ls89_mean_heat import trajectory, trajectory_pressure as pressure


def packet():
    return json.loads(gzip.decompress(trajectory.FIXTURE.read_bytes()))


def test_portable_pressure_reads_every_update_and_keeps_terminal_distinct():
    source = packet()
    result = pressure.historical(source)
    assert result["passed"] and result["paired_node_readings"] == 47138 and result["nodes_exceeding"] == 0
    assert result["limit_fraction"] == .002 and (result["first_update"], result["last_update"]) == (2, 50)
    assert result["worst"] == {"grid": "coarse", "update": 38, "node": 11286, "stock_Pa": 110080.,
                               "candidate_Pa": 110239.2, "fraction": pytest.approx(.00144622093023)}
    expected = {"coarse": (252, 38, 11286, 11286, .00137899584),
                "middle": (316, 21, 17514, 17514, .00109569460),
                "fine": (394, 18, 27047, 27057, .00084314729)}
    for grid, (nodes, update, worst, terminal, fraction) in expected.items():
        row = result["grids"][grid]
        assert row["passed"] and row["paired_node_readings"] == 49 * nodes
        assert (row["worst"]["update"], row["worst"]["node"]) == (update, worst)
        assert row["at_update_50"]["node"] == terminal and row["at_update_50"]["fraction"] == pytest.approx(fraction)
        assert row["stock_return_sha256"] == source["levels"][grid]["arms"]["stock"]["return_sha256"]
        assert row["candidate_return_sha256"] == source["levels"][grid]["arms"]["guarded"]["return_sha256"]


def test_alternate_packet_or_damaged_summary_cannot_borrow_history(monkeypatch, tmp_path):
    source = packet()
    source["levels"]["fine"]["arms"]["guarded"]["return_sha256"] = "0" * 64
    with pytest.raises(ValueError, match="original matched"):
        pressure.historical(source)
    altered = tmp_path / "changed.json"
    altered.write_bytes(pressure.FIXTURE.read_bytes() + b" ")
    monkeypatch.setattr(pressure, "FIXTURE", altered)
    with pytest.raises(ValueError, match="Different bytes"):
        pressure.historical(packet())


def test_one_material_low_pressure_node_at_an_intermediate_update():
    # Both final nodes match stock. At U7 only node 29 exceeds its own pressure limit.
    # Node 19 changes by more Pa and would hide node 29 in an absolute-maximum shortcut.
    samples = [([100000., 1000.], [100010., 1003.] if u == 7 else [100000., 1000.]) for u in pressure.UPDATES]
    result = pressure.grid_changes("example", [19, 29], samples)
    assert not result["passed"] and result["nodes_exceeding"] == 1 and result["paired_node_readings"] == 98
    assert (result["worst"]["node"], result["worst"]["update"], result["worst"]["fraction"]) == (29, 7, .003)
    assert result["at_update_50"]["fraction"] == 0
    with pytest.raises(ValueError):
        pressure.grid_changes("example", [19, 29], samples[:-1])


def test_native_files_reproduce_historical_and_a_separate_candidate_cannot_borrow_it():
    source = packet()
    root = HERE.parents[3]
    relative = Path(trajectory.historical()["study_directory"]) / "through-fifty/issued-extension/runs"
    if not (root / relative / "coarse-off/return.json").exists():
        pytest.skip("Original six native returns required")
    assert pressure.native(root, source) == pressure.historical(source)
    roles = {grid: {**level["arms"]["stock"], "directory": str(relative / (grid + "-off"))}
             for grid, level in source["levels"].items()}
    # Each issued stock return is now compared to itself, using all native files.
    identity = pressure.native(root, source, {"native_roles": roles})
    assert identity["passed"] and identity["worst"]["fraction"] == 0 and identity["paired_node_readings"] == 47138
    assert all(v["candidate_return_sha256"] == v["stock_return_sha256"] for v in identity["grids"].values())
    roles["coarse"]["return_sha256"] = source["levels"]["coarse"]["arms"]["guarded"]["return_sha256"]
    with pytest.raises(ValueError, match="Different bytes"):
        pressure.native(root, source, {"native_roles": roles})


def test_numbered_surface_must_match_return_digest(tmp_path):
    def save(path, data):
        raw = json.dumps(data).encode()
        path.write_bytes(raw)
        return hashlib.sha256(raw).hexdigest()

    mesh_sha = "1" * 64
    issue = save(tmp_path / "issue.json", {"mesh": mesh_sha, "grid": "fine", "updates": 50, "count": 50})
    filename = "surface_flow_000001.dat"
    returned = save(tmp_path / "return.json", {"status": 0, "issue": issue, "files": {filename: "0" * 64}})
    (tmp_path / "run").mkdir()
    (tmp_path / "run" / filename).write_bytes(b"different surface")
    with pytest.raises(ValueError, match="Different bytes"):
        next(pressure.surfaces(tmp_path, {"return_sha256": returned, "issue_sha256": issue},
                               mesh_sha, "fine", None, []))
