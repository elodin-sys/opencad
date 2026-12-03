import sys
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))
from stage35_five_update import coarse_half_cap


def test_first_probe_failure_and_separate_whole_zone_return():
    result = coarse_half_cap.replay()
    baseline, candidate = (result["arms"][key] for key in ("stock", "half_cap"))
    assert not result["passed"]
    assert all(t > 100 for t in result["donor_minima_K"])
    for arm, u5, rotor_min in [(baseline, 99.62809572, 85.34440524), (candidate, 99.57754681, 85.27469602)]:
        assert [r["update"] for r in arm["probe_updates"]] == list(range(1,9))
        assert min(arm["probe_updates"][3]["tip_K"].values()) > 100
        assert arm["first_probe_below_100K"] == {"update":5, "probe":"AP1_T", "temperature_K":u5}
        rotor, stator = arm["U8_whole_zones"]
        assert [rotor["points"], stator["points"]] == [2541800, 1952157]
        assert [rotor["below_100K"], stator["below_100K"]] == [1, 0]
        assert rotor["minimum_gid"] == 2406162
        assert rotor["minimum_K"] == pytest.approx(rotor_min)
        assert stator["minimum_K"] > 260
    assert candidate["U8_interface_mass_signed_pct"] == pytest.approx(-0.4531037454)
    assert candidate["U8_interface_enthalpy_signed_pct"] == pytest.approx(-0.3693117641)
    assert candidate["U8_leak_corrected_mass_signed_pct"] == pytest.approx(1.85083, abs=1e-5)
    assert len(result["U8_protected"]) == 3
    assert result["U8_protected_maximum_change_pct"] < result["U8_protected_limit_pct"]


def test_incomplete_archived_packet_is_not_a_physical_failure(tmp_path):
    bad = tmp_path / "bad.zip"
    bad.write_bytes(coarse_half_cap.PACKET.read_bytes()[:-1])
    with pytest.raises(ValueError, match="Changed coarse half-cap packet"):
        coarse_half_cap.replay(bad)



def test_healthy_wall_work_thermal_return_and_separate_flow_failure():
    from stage35_five_update import wall_work

    result = wall_work.replay()
    assert result["checks"] == {
        "thermal": True, "protected": True, "terminal_planes_agree": True, "actual_hub_injection": True,
        "four_mass_balances": False, "native_mass": False, "native_enthalpy": False}
    assert not result["passed"] and result["formal_score"] is None
    stock, treated = result["stock"], result["candidate"]
    assert stock["zones"][0]["minimum_K"] == pytest.approx(85.34440524)
    assert stock["zones"][0]["below_floor"] == 1
    assert set(stock["probes_K"]) == {"2406162", "2406416"}  # Stock has a third reading only at U8.
    assert sum(zone["points"] for zone in treated["zones"]) == 4_493_957
    assert all(zone["below_floor"] == 0 for zone in treated["zones"])
    assert treated["zones"][0]["minimum_K"] == pytest.approx(101.006165483)
    assert treated["zones"][0]["minimum_native_id"] == 2406669
    assert str(treated["zones"][0]["minimum_native_id"]) not in treated["probes_K"]
    assert treated["probes_K"]["2406161"][-1] == pytest.approx(119.1861009)
    assert treated["largest_protected_abs_pct"] == pytest.approx(0.04226851)
    assert treated["native_interface_signed_pct"][-1] == pytest.approx(
        {"mass": -0.452597236, "enthalpy": -0.368614932})
    assert treated["U8_signed_mass_balances"]["stage"]["signed_pct_of_inlet"] == pytest.approx(1.850483517)
    assert all(not row["within_limit"] for row in treated["U8_signed_mass_balances"].values())

    # Crossing on the third probe before the final update still fails the thermal-only check.
    probes = {gid: list(rows) for gid, rows in treated["probes_K"].items()}
    probes["2406161"][3] = 100.0
    assert wall_work.thermal_pass(probes, treated["zones"])
    probes["2406161"][3] = 99.99
    assert not wall_work.thermal_pass(probes, treated["zones"])
    assert not wall_work.thermal_pass(treated["probes_K"], stock["zones"])
    with pytest.raises(ValueError, match="three wall probes"):
        wall_work.thermal_pass(stock["probes_K"], treated["zones"])


def test_wall_work_cli_separates_thermal_flow_and_missing_evidence(tmp_path):
    import json
    import subprocess
    from stage35_five_update import wall_work

    cli = [sys.executable, "-ISB", str(Path(coarse_half_cap.__file__)), "--wall-work"]
    physical = subprocess.run(cli + ["--json"], capture_output=True, text=True)
    assert physical.returncode == 1 and json.loads(physical.stdout)["checks"]["thermal"]
    thermal = subprocess.run(cli + ["--thermal-only"], capture_output=True, text=True)
    assert thermal.returncode == 0 and "Combined short diagnostic FAIL" in thermal.stdout
    bad = tmp_path / "incomplete.zip"
    bad.write_bytes(wall_work.PACKET.read_bytes()[:-1])
    for path in (bad, tmp_path / "absent.zip"):
        invalid = subprocess.run(cli + [str(path)], capture_output=True, text=True)
        assert invalid.returncode == 2 and "Invalid archived input" in invalid.stderr


def test_twelve_update_treatment_has_matching_prefix_and_two_first_cold_sites():
    from stage35_five_update import wall_work_twelve

    r = wall_work_twelve.replay()
    assert r["matched_native_prefix_updates"] == 8 and r["U8"]["candidate_thermal_pass"]
    assert r["U8"]["stock_rotor_minimum_K"] == pytest.approx(85.34440524)
    assert r["U8"]["candidate_zones"][0]["minimum_K"] == pytest.approx(101.006165483)
    assert r["paired_stock_U12"] is r["U12_protected_stock_comparison"] is r["formal_score"] is None
    arm = r["candidate"]
    assert {len(x) for x in arm["probes_K"].values()} == {12}
    assert arm["first_observed_below_100K"] == {"update": 9, "sites_K": {"2406669": 98.71437368, "2406412": 99.27830303}}
    assert arm["probes_K"]["2406162"][8] > 100 > arm["probes_K"]["2406162"][9]
    rotor, stator = arm["U12_full_volume_summaries"]
    assert rotor["minimum_K"] == pytest.approx(89.792501636) and rotor["minimum_native_id"] == 2406412
    assert stator["minimum_K"] == pytest.approx(262.8038729)
    assert rotor["points"] + stator["points"] == 4_493_957 and (rotor["below_floor"], stator["below_floor"]) == (12, 0)
    assert arm["native_interface_signed_pct"][-1] == pytest.approx({"mass": -0.1781551066, "enthalpy": -0.1532386646})
    assert arm["U12_signed_mass_balance_pct_inlet"]["stage"] == pytest.approx(2.484117754)
    assert set(arm["U12_protected_observations"]) == {"529012", "1049721", "1570430"}
    assert r["checks"] == {"thermal": False, "native_mass": True, "native_enthalpy": True, "four_mass_balances": False}


def test_twelve_rejects_modified_prefix_and_qualifies_missing_or_damaged_packet(tmp_path):
    import subprocess
    from zipfile import ZipFile
    from stage35_five_update import wall_work, wall_work_twelve

    with ZipFile(wall_work.PACKET) as older, ZipFile(wall_work_twelve.PACKET) as newer:
        name = "history_0.csv"
        prefix = older.read(name)
        changed = newer.read(name).replace(b"158.0016921", b"158.0016922", 1)
        assert changed != newer.read(name)
        with pytest.raises(ValueError, match="Different eight-update prefix"):
            wall_work_twelve.matched_history(prefix, changed, name)
    cli = [sys.executable, "-ISB", str(Path(coarse_half_cap.__file__)), "--wall-work", "--through-twelve"]
    for args in ([], ["--thermal-only"]):
        physical = subprocess.run(cli + args, capture_output=True, text=True)
        assert physical.returncode == 1 and "2406669 at 98.71437 K" in physical.stdout
    bad = tmp_path / "truncated.zip"
    bad.write_bytes(wall_work_twelve.PACKET.read_bytes()[:-1])
    for path in (tmp_path / "missing.zip", bad):
        invalid = subprocess.run(cli + [str(path)], capture_output=True, text=True)
        assert invalid.returncode == 2 and "Invalid archived input" in invalid.stderr
