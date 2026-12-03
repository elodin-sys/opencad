import json
import shutil
import subprocess
import sys
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))
from stage35_five_update import nominal_pair


def test_nominal_temperatures_and_all_four_mass_failures():
    result = nominal_pair.replay()
    assert result["original_first_failed_update"] == 5
    assert result["original_tip_K"] == 99.62809572
    assert result["candidate_final_tip_K"] == [162.5218211, 112.9229925, 111.6854439]
    assert result["candidate_thermal_pass"] and not result["candidate_five_update_pass"]
    assert result["candidate_signed_mass_imbalance_pct"]["stage"] == pytest.approx(1.2139564158)
    assert set(result["failed_checks"]) == {
        "absolute_balance_rotor",
        "absolute_balance_mixing",
        "absolute_balance_stator",
        "absolute_balance_stage",
    }


def test_changed_or_crossed_native_history_is_unavailable(tmp_path):
    path = tmp_path / "nominal"
    shutil.copytree(nominal_pair.FIXTURE, path)
    (path / "history_0.csv").write_bytes((path / "history_1.csv").read_bytes())
    with pytest.raises(ValueError, match="changed or misattributed"):
        nominal_pair.replay(path)


def test_closed_strip_reproduces_cold_point_with_its_own_records():
    result = nominal_pair.replay(nominal_pair.STRIP_FIXTURE, measurements_sha256=nominal_pair.STRIP_SHA256)
    assert not result["candidate_thermal_pass"] and not result["candidate_five_update_pass"]
    assert result["original_tip_K"] == 99.62809572
    assert result["candidate_final_tip_K"] == [91.18271114, 123.8222695, 128.5069103]
    assert result["candidate_signed_mass_imbalance_pct"]["stage"] == pytest.approx(1.21382128)
    with pytest.raises(ValueError, match="changed or misattributed"):
        nominal_pair.replay(nominal_pair.STRIP_FIXTURE)


def test_candidate_cli_keeps_thermal_progress_separate_from_flow():
    cmd = [sys.executable, "-IB", nominal_pair.__file__, "--candidate", nominal_pair.FIXTURE]
    missing = subprocess.run(cmd, capture_output=True)
    assert missing.returncode == 2
    recorded = subprocess.run(cmd + ["--measurements-sha256", nominal_pair.MEASUREMENTS_SHA256], capture_output=True)
    assert recorded.returncode == 1
    result = json.loads(recorded.stdout)
    assert result["candidate_thermal_pass"] and not result["candidate_five_update_pass"]
    wrong = subprocess.run(cmd + ["--measurements-sha256", nominal_pair.STRIP_SHA256], capture_output=True)
    assert wrong.returncode == 2 and json.loads(wrong.stdout)["status"] == "unavailable"


def test_startup_comparison_replays_native_thermal_and_mass_controls():
    command = [sys.executable, "-IB", nominal_pair.__file__, "--startup-comparison"]
    completed = subprocess.run(command, capture_output=True, text=True)
    assert completed.returncode == 1
    report = json.loads(completed.stdout)
    assert report["mass_limit_pct"] == 0.4
    assert not report["candidate_five_update_pass"]
    stock, stator = (report["arms"][name] for name in ("ordinary", "stator"))
    assert stator["native_printed_ramp_factors"] == [0, 0.5, 1]
    assert stock["off_tip_controls_pass"] and stator["off_tip_controls_pass"]
    assert stock["thermal_pass"] and stator["thermal_pass"]
    assert len(stock["failed_checks"]) == 4 and len(stator["failed_checks"]) == 3
    assert "absolute_balance_stator" not in stator["failed_checks"]
    assert stator["terminal_minimum_native_ids"][0] == stock["terminal_minimum_native_ids"][0] == 2406669
    assert stator["terminal_zone_minima_K"][0] == pytest.approx(109.3725231)
    assert report["mass_change_percentage_points"]["stator_minus_ordinary"]["stage"] == pytest.approx(-0.252477983)
    both = report["arms"]["both"]
    assert both["thermal_pass"] and not both["off_tip_controls_pass"]
    assert both["terminal_zone_minima_K"][0] == pytest.approx(118.17698)
    assert both["mass_imbalance_pct"]["stage"] == pytest.approx(0.925674863)
    assert set(both["failed_checks"]) == set(stock["failed_checks"]) | {
        "healthy_1049721_T", "healthy_1049721_p", "healthy_529012_T", "healthy_529012_p",
    }


def test_startup_comparison_rejects_a_different_donor(tmp_path, monkeypatch):
    import hashlib
    from zipfile import ZipFile

    from stage35_five_update import startup_schedules

    with ZipFile(startup_schedules.PACKET) as original:
        files = {name: original.read(name) for name in original.namelist()}
    issue = json.loads(files["stator/issue.json"])
    issue["inputs"]["initial_1.dat"] = "0" * 64
    files["stator/issue.json"] = json.dumps(issue).encode()
    sources = json.loads(files["sources.json"])
    sources["stator"]["issue_sha256"] = hashlib.sha256(files["stator/issue.json"]).hexdigest()
    files["sources.json"] = json.dumps(sources).encode()
    packet = tmp_path / "unmatched.zip"
    with ZipFile(packet, "w") as z:
        for name, data in files.items():
            z.writestr(name, data)
    monkeypatch.setattr(startup_schedules, "PACKET_SHA256", hashlib.sha256(packet.read_bytes()).hexdigest())
    with pytest.raises(ValueError, match="Different startup input initial_1.dat"):
        startup_schedules.compare(packet)
