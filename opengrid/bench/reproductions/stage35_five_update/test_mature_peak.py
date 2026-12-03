import json
import subprocess
import sys
import zipfile
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))
from stage35_five_update import mature_limiter, mature_peak


def replay(**kwargs):
    return mature_peak.replay(mature_limiter.FLOOR_K, mature_limiter.PEAK_BALANCE_LIMIT, **kwargs)


def test_mature_peak_recovers_thermal_state_and_keeps_pressure_excursion():
    report = replay()
    stock, candidate = (report["arms"][name] for name in ("stock", "candidate"))
    assert report["donor_tips_K"]["2406162"] == pytest.approx(37.29605646584423)
    assert [v["cold_count"] for v in stock["terminal_zones"]] == [2, 0]
    assert [v["cold_count"] for v in candidate["terminal_zones"]] == [0, 0]
    assert sum(v["points"] for v in candidate["terminal_zones"]) == 4_493_957
    assert not stock["terminal_whole_zone_thermal_pass"] and candidate["terminal_whole_zone_thermal_pass"]
    assert candidate["terminal_zones"][0]["minimum_K"] == pytest.approx(104.79210006908811)
    assert candidate["original_tips"]["2406416"]["terminal_K"] == pytest.approx(156.85468841860876)
    assert stock["first_joint_tip_update_at_or_above_floor"] is None
    assert candidate["original_tips"]["2406416"]["first_update_at_or_above_floor"] == 2
    assert candidate["original_tips"]["2406162"]["first_update_at_or_above_floor"] == 7
    assert candidate["first_joint_tip_update_at_or_above_floor"] == 7
    assert candidate["original_tips"]["2406162"]["eight_readings_K"][4] > candidate["original_tips"]["2406162"]["eight_readings_K"][5]
    assert candidate["original_tips"]["2406162"]["eight_readings_K"][4] < mature_limiter.FLOOR_K
    assert all(arm["active_ranks"] == arm["unique_sampled_cpus"] == 368 for arm in (stock, candidate))
    for arm in (stock, candidate):
        assert arm["terminal_interface"]["mass_pass"] and arm["terminal_interface"]["energy_pass"]
        assert arm["terminal_whole_stage"]["within_limit"]
        assert not arm["early_outlet_pressure"]["pressure_window_passed"]
        assert [r["outer"] for r in arm["early_outlet_pressure"]["out_of_band"]] == [0]
    assert not stock["historical_station_review"]["mass"]["archived_pass"]
    assert not candidate["historical_station_review"]["enthalpy"]["archived_pass"]
    assert candidate["terminal_interface"]["mass_gap_pct"] == pytest.approx(0.09609852072160999)
    assert candidate["terminal_interface"]["energy_gap_pct"] == pytest.approx(0.12753899366125582)
    assert candidate["early_outlet_pressure"]["measured_range_Pa"] == pytest.approx([99859.17534, 100324.687])
    assert not report["steady_stage_assessed"]


def test_mature_peak_rejects_swapped_history_or_modified_census(tmp_path):
    damaged = tmp_path / "histories.zip"
    with zipfile.ZipFile(mature_peak.HISTORIES) as src, zipfile.ZipFile(damaged, "w") as dst:
        for name in src.namelist():
            dst.writestr(name, src.read("stock/run.csv" if name == "candidate/run.csv" else name))
    with pytest.raises(ValueError, match="history pack has changed"):
        replay(histories=damaged)
    changed = tmp_path / "evidence.json"
    changed.write_bytes(mature_peak.EVIDENCE.read_bytes().replace(b'"cold_count": 2', b'"cold_count": 1', 1))
    with pytest.raises(ValueError, match="mature peak evidence has changed"):
        replay(evidence=changed)

@pytest.mark.parametrize("role,exit_code,counts", [("stock", 1, [2, 0]), ("candidate", 0, [0, 0])])
def test_temperature_command_returns_only_the_selected_thermal_verdict(role, exit_code, counts):
    result = subprocess.run([sys.executable, "-IB", mature_limiter.__file__, "--mature-peak-temperature", role],
                            text=True, capture_output=True, check=False)
    reading = json.loads(result.stdout)
    assert result.returncode == exit_code
    assert reading["arm"] == role and reading["temperature_pass"] is (exit_code == 0)
    assert [zone["cold_count"] for zone in reading["zones"]] == counts
    assert reading["receipt_sha256"] == replay()["arms"][role]["receipt_sha256"]


def test_fine_donor_temperature_is_the_original_whole_zone_failure(tmp_path):
    result = subprocess.run([sys.executable, "-IB", mature_limiter.__file__, "--grid", "fine",
                             "--mature-peak-temperature", "donor"], text=True, capture_output=True)
    assert result.returncode == 1
    data = json.loads(result.stdout)
    assert data["original_updates"] == 12500 and data["additional_updates"] == 0
    assert [z["cold_count"] for z in data["zones"]] == [3, 0]
    assert [z["points"] for z in data["zones"]] == [9397683, 7645869]
    assert [z["minimum_K"] for z in data["zones"]] == pytest.approx([1.17614597840, 243.581430143])
    expected = {"8898380": 1.8960604836, "8898784": 1.1761459784, "8899188": 44.3188657544}
    assert {gid: v["terminal_K"] for gid, v in data["original_tips"].items()} == pytest.approx(expected)
    assert all("eight_readings_K" not in v for v in data["original_tips"].values())
    assert len(data["healthy_endpoint_K"]) == 8 and min(data["healthy_endpoint_K"].values()) > 100
    changed = tmp_path / "donor.json"
    changed.write_bytes(mature_peak.FINE_DONOR.read_bytes().replace(b'"cold_count": 3', b'"cold_count": 2', 1))
    with pytest.raises(ValueError, match="donor has changed"):
        mature_peak.fine_temperature("donor", 100.0, donor=changed)


def test_fine_volume_census_requires_both_complete_zones_and_consistent_cold_count():
    donor = json.loads(mature_peak.FINE_DONOR.read_bytes())
    records = donor["original_zones"]
    with pytest.raises(ValueError, match="both complete original zones"):
        mature_peak.fine_census(records[:1], donor["points"], 100.0)
    records[0]["cold_count"] += 1
    with pytest.raises(ValueError, match="Invalid archived native census"):
        mature_peak.fine_census(records, donor["points"], 100.0)


def test_fine_stock_has_three_cold_points_and_three_native_eight_update_traces():
    result = subprocess.run([sys.executable, "-IB", mature_limiter.__file__, "--grid", "fine",
                             "--mature-peak-temperature", "stock"], text=True, capture_output=True)
    assert result.returncode == 1
    data = json.loads(result.stdout)
    assert data["additional_updates"] == 8 and not data["temperature_pass"]
    assert [zone["cold_count"] for zone in data["zones"]] == [3, 0]
    assert [zone["minimum_K"] for zone in data["zones"]] == pytest.approx([0.83587464616, 243.58047995])
    assert min(data["healthy_endpoint_K"].values()) == pytest.approx(140.3145214)
    start_end = {"8898380": [1.86613062, 1.86739418], "8898784": [0.8218385573, 0.8358746462],
                 "8899188": [38.69473786, 44.40657619]}
    for gid, endpoints in start_end.items():
        series = data["original_tips"][gid]["eight_readings_K"]
        assert len(series) == 8 and max(series) < 100.0
        assert [series[0], series[-1]] == pytest.approx(endpoints)
        assert data["original_tips"][gid]["terminal_K"] == pytest.approx(series[-1], abs=1e-6)


def test_fine_candidate_is_unavailable_and_altered_packet_is_refused(tmp_path):
    result = subprocess.run([sys.executable, "-IB", mature_limiter.__file__, "--grid", "fine",
                             "--mature-peak-temperature", "candidate"], text=True, capture_output=True)
    assert result.returncode == 2
    data = json.loads(result.stdout)
    assert data["status"] == "unavailable" and "4 visible rows" in data["reason"]
    assert "temperature_pass" not in data
    changed = tmp_path / "corrupt.zip"
    changed.write_bytes(mature_peak.FINE_HISTORIES.read_bytes() + b"x")
    with pytest.raises(ValueError, match="temperature packet has changed"):
        mature_peak.fine_temperature("stock", 100.0, histories=changed)

