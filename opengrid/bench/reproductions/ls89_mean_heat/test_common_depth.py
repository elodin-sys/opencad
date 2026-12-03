"""Portable #107 rejection, positive controls and native custody."""

import json
import sys
from pathlib import Path

import pytest

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE.parent))
from ls89_mean_heat import common_depth, trajectory


def packet():
    return json.loads(common_depth.FIXTURE.read_bytes())


def test_recorded_rejection_and_preserved_controls(capsys):
    assert common_depth.main([]) == 1
    result = json.loads(capsys.readouterr().out)
    case = result["results"]["candidate"]
    assert case["field_health_passed"] == {"coarse": True, "middle": True, "fine": True}
    assert [w["relative_gci"] * 100 for w in case["windows"]] == pytest.approx(
        [22.509165, 21.405395, 20.608495, 19.939506, 19.380958, 19.010285], abs=1e-6)
    assert all(w["convergence"] == "divergent" and not w["passed"] for w in case["windows"])
    previous = trajectory.evaluate(common_depth.original())
    for actual, old in zip(case["windows"], previous["results"]["guarded"]["windows"], strict=True):
        assert actual["means_W_m2_K"][:2] == old["means_W_m2_K"][:2]
    assert result["results"]["stock"] == previous["results"]["stock"]
    assert result["matched_blade_pressure"]["paired_node_readings"] == 47138
    assert result["matched_blade_pressure"]["nodes_exceeding"] == 0
    assert not result["candidate_passed"]


def test_positive_heat_and_field_health_are_separately_evaluated():
    # An in-memory arithmetic control, separate from the sealed native example used by the CLI.
    data, old = packet(), common_depth.original()
    coarse, middle = [old["levels"][g]["arms"]["guarded"]["mean_heat_W_m2_K"] for g in ("coarse", "middle")]
    data["fine"]["branch"]["mean_heat_W_m2_K"] = [m-(c-m)/32 for c, m in zip(coarse, middle, strict=True)]
    assert common_depth.evaluate(data)["candidate_passed"]
    data["fine"]["branch"]["health"]["max_mass_fraction"] = 0.01
    result = common_depth.evaluate(data)
    assert all(w["passed"] for w in result["results"]["candidate"]["windows"])
    assert not result["candidate_passed"]


def test_wrong_missing_or_malformed_input(tmp_path):
    wrong = tmp_path / "other.json"
    assert common_depth.main(["--fixture", str(wrong)]) == 2
    wrong.write_bytes(common_depth.FIXTURE.read_bytes() + b" ")
    assert common_depth.main(["--fixture", str(wrong)]) == 2
    data = packet()
    data["fine"]["branch"]["mean_heat_W_m2_K"].pop()
    with pytest.raises(ValueError, match="Incomplete native heat"):
        common_depth.evaluate(data)
    data = packet()
    data["source"]["seed_sha256"] = "0"*64
    with pytest.raises(ValueError, match="Wrong original fine"):
        common_depth.evaluate(data)
    data = packet()
    data["fine_matched_pressure"]["worst"]["candidate_Pa"] += 1
    with pytest.raises(ValueError, match="Invalid worst matched pressure"):
        common_depth.evaluate(data)


def test_all_native_returns_and_independent_reductions_agree():
    root = HERE.parents[3]
    manifest = json.loads(common_depth.MANIFEST.read_bytes())
    if not (root / manifest["roles"]["fine"]["directory"] / "issue.json").is_file():
        pytest.skip("Original native #107 archive required")
    assert common_depth.native_packet(root) == packet()
