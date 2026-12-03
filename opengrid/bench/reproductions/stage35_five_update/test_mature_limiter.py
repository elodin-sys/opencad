import sys
import zipfile
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))
from stage35_five_update import mature_limiter


def test_settled_choke_clears_the_temperature_and_interface_limits():
    result = mature_limiter.replay()
    eight, final = (result["saved_endpoints"][key] for key in ("8", "51"))
    assert not eight["stock"]["thermal_pass"] and not final["stock"]["thermal_pass"]
    assert result["candidate_at_2_rotor_minimum_K"] < 100
    assert eight["candidate"]["thermal_pass"] and final["candidate"]["thermal_pass"]
    assert eight["candidate"]["rotor_minimum_K"] == pytest.approx(103.113417188)
    assert final["candidate"]["rotor_minimum_K"] == pytest.approx(116.441623391)
    assert final["candidate"]["interface_mass_pass"] and final["candidate"]["interface_energy_pass"]
    assert final["candidate"]["stator_minus_rotor_kg_s"] == pytest.approx(-0.01797240860)
    assert final["candidate"]["interface_energy_gap_pct"] == pytest.approx(0.11860232888)
    assert final["candidate"]["stator_minus_rotor_W"] == pytest.approx(-8423.00994)
    assert not result["exploratory_at_51"]["temperature_and_station_within_preservation_screen"]


def test_substituted_source_is_unavailable(tmp_path):
    altered = tmp_path / "mature-limiter.json"
    altered.write_bytes(mature_limiter.FIXTURE.read_bytes().replace(b"103.1134171883376", b"101.0"))
    with pytest.raises(ValueError, match="fixture has changed"):
        mature_limiter.replay(altered)


def test_peak_onset_and_eight_update_repair_from_identical_donor():
    result = mature_limiter.replay_peak()
    stock, candidate = (result["arms"][role] for role in ("stock", "candidate"))
    assert result["donor_minima_K"] == pytest.approx([148.5600255, 282.1938705])
    for arm in (stock, candidate):
        assert [r["update"] for r in arm["updates"]] == list(range(1, 9))
    assert stock["first_probe_below_floor"] == {"update": 5, "probe": "AP1_T", "temperature_K": 99.62809572}
    assert candidate["first_probe_below_floor"] is None
    assert min(min(row["tip_K"].values()) for row in candidate["updates"]) == pytest.approx(132.3006427)
    assert not stock["U8"]["thermal_pass"]
    assert stock["U8"]["rotor_minimum_K"] == pytest.approx(85.34440524)
    end = candidate["U8"]
    assert end["thermal_pass"]
    assert end["rotor_minimum_K"] == pytest.approx(106.29554910)
    assert end["stator_minimum_K"] == pytest.approx(269.25758807)
    assert end["rotor_and_stator_minimum_native_ids"][0] not in result["rotor_native_probe_ids"].values()
    assert not end["inlet_target_pass"] and not end["interface_mass_pass"] and not end["interface_energy_pass"]
    assert end["interface_mass_gap_pct"] == pytest.approx(0.43058607)
    assert end["interface_energy_gap_pct"] == pytest.approx(0.3509189)
    gaps = end["signed_mass_balances"]
    assert [gaps[key]["signed_pct_of_inlet"] for key in ("rotor", "mixing", "stator", "stage")] == pytest.approx(
        [1.47842471, -0.43802275, 0.69624485, 1.73664680])
    assert all(not gap["within_limit"] for gap in gaps.values())
    host = result["candidate_host"]
    assert host["native_observations_complete"] and host["native_solver_succeeded"]
    assert host["container_exit_code"] == host["observer_exit_code"] == 0
    assert not host["original_host_resource_eligible"] and host["host_stop_reason"] == "storage cap"


def test_peak_rejects_a_substituted_probe_history(tmp_path):
    altered = tmp_path / "peak.json"
    altered.write_bytes(mature_limiter.PEAK_FIXTURE.read_bytes().replace(b"99.62809572", b"100.0"))
    with pytest.raises(ValueError, match="peak fixture has changed"):
        mature_limiter.replay_peak(altered)


def test_settled_pressure_spike_after_thermal_recovery():
    result = mature_limiter.replay_settled_pressure()
    stock, candidate = (result["arms"][name] for name in ("stock", "candidate"))
    assert stock["first_excursion"]["update"] == 9
    assert stock["first_excursion"]["pressure_Pa"] == pytest.approx(100266.8187)
    assert candidate["first_excursion"]["outer"] == 11
    assert candidate["first_excursion"]["update"] == 12
    assert candidate["first_excursion"]["pressure_Pa"] == pytest.approx(100838.0535)
    assert candidate["first_excursion"]["beyond_band_Pa"] == pytest.approx(588.0535)
    assert all(arm["engineering_window"]["native_rows"] == 12 for arm in (stock,candidate))
    assert not candidate["engineering_window"]["scientific_score_assessed"]
    original, changed = (arm["complete_history"] for arm in (stock, candidate))
    assert len(original["out_of_band"]) == 9
    assert [failure["outer"] + 1 for failure in changed["out_of_band"]] == [12]
    assert [original["native_rows"], changed["native_rows"]] == [51, 51]
    assert [original["final_pressure_Pa"], changed["final_pressure_Pa"]] == pytest.approx([99905.98724, 99925.21056])
    assert [original["mean_absolute_error_Pa"], changed["mean_absolute_error_Pa"]] == pytest.approx([173.397019, 107.885957])
    assert not result["steady_terminal_window_assessed"]


def test_pressure_history_authentication_includes_rows_after_the_window(tmp_path):
    altered = tmp_path / "histories.zip"
    with zipfile.ZipFile(mature_limiter.SETTLED_HISTORIES) as source, zipfile.ZipFile(altered,"w") as archive:
        for name in source.namelist():
            data = source.read(name)
            archive.writestr(name, data + (b" " if name == "candidate.csv" else b""))
    with pytest.raises(ValueError, match="original 51-update receipt"):
        mature_limiter.replay_settled_pressure(altered)
