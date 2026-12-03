import hashlib
import json
from pathlib import Path
import runpy
import subprocess
import sys
from zipfile import ZipFile

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))
from stage35_five_update import nominal_pair, two_ring_twelve


def test_short_command_reproduces_the_observed_crossings_and_mass():
    process = subprocess.run([sys.executable, "-IB", nominal_pair.__file__, "--through-twelve"], capture_output=True)
    assert process.returncode == 1, process.stderr
    result = json.loads(process.stdout)
    assert not result["candidate_twelve_update_pass"] and not result["thermal_pass"]
    assert result["first_monitored_crossing"] == {"update": 7, "sites_K": {"2406161": 99.55660879}}
    assert result["first_possible_whole_field_crossing_after_U5"] == [6, 7]
    assert result["rotor_probe_K_per_update"]["2406162"][-1] == 149.6075632
    assert result["rotor_probe_K_per_update"]["2406416"][-1] == 143.7760944
    assert result["U12_cold_rotor_sites_K"] == pytest.approx(
        {"2406161": 79.230292, "2406415": 85.162042, "2406669": 86.135513}
    )
    assert [z["below_floor"] for z in result["U12_terminal_scans"]] == [3, 0]
    assert result["U12_signed_ports_kg_s"]["hub_leak1"] == pytest.approx(0.05098930447)
    assert result["U12_signed_mass_imbalance_pct"]["stage"] == pytest.approx(2.48339044)
    assert result["U12_mass_checks"] == {"rotor": False, "mixing": True, "stator": False, "stage": False}
    assert set(result["U12_protected_sites"]) == {"529012", "1049721", "1570430"}
    assert result["U12_matched_stock_protection"] is None
    assert result["U5_same_two_ring_mesh"]["thermal_pass"] and result["U5_same_two_ring_mesh"]["protected_pass"]
    assert result["original_mesh_U8_control"]["first_monitored_crossing"]["update"] == 5
    assert result["native_seconds"] == pytest.approx(102.522842834)


@pytest.mark.parametrize(
    "fault,reason",
    [
        ("source", "Different #271 input initial_0.dat"),
        ("prefix", "Different five-update native prefix in history_0.csv"),
        ("minimum", "Inconsistent full-field minimum"),
    ],
)
def test_crossed_records_are_unavailable_after_container_and_inner_rehash(tmp_path, monkeypatch, fault, reason):
    with ZipFile(two_ring_twelve.PACKET) as original:
        files = {name: original.read(name) for name in original.namelist()}
    audit = json.loads(files["observations.json"])

    def update(name, values):
        files[name] = json.dumps(values).encode()
        return hashlib.sha256(files[name]).hexdigest()

    if fault == "source":
        staged = json.loads(files["staged.json"])
        issued = json.loads(files["issue.json"])
        for record in (issued, staged):
            record["inputs"]["initial_0.dat"] = "0" * 64
        issued["sha256_staged"] = update("staged.json", staged)
        audit["staged_sha256"] = issued["sha256_staged"]
        audit["issue_sha256"] = update("issue.json", issued)
    elif fault == "prefix":
        name = "history_0.csv"
        assert files[name].count(b"181.3538814") == 1
        files[name] = files[name].replace(b"181.3538814", b"181.3538815", 1)
        audit["output_sha256"][name] = hashlib.sha256(files[name]).hexdigest()
    else:
        audit["terminal_zones"][0]["minimum_K"] += 1
    update("observations.json", audit)
    packet = tmp_path / "crossed.zip"
    with ZipFile(packet, "w") as z:
        for name, value in files.items():
            z.writestr(name, value)
    monkeypatch.setattr(two_ring_twelve, "PACKET_SHA256", hashlib.sha256(packet.read_bytes()).hexdigest())
    with pytest.raises(ValueError, match=reason):
        two_ring_twelve.replay(packet)


def test_changed_packet_exits_unavailable(monkeypatch, capsys):
    monkeypatch.setattr(two_ring_twelve, "PACKET_SHA256", "0" * 64)
    monkeypatch.setattr(sys, "argv", [nominal_pair.__file__, "--through-twelve"])
    with pytest.raises(SystemExit) as stopped:
        runpy.run_path(nominal_pair.__file__, run_name="__main__")
    assert stopped.value.code == 2
    assert json.loads(capsys.readouterr().out)["status"] == "unavailable"
