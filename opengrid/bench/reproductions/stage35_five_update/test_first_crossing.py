import io
import json
import subprocess
import sys
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))
from stage35_five_update import check, first_crossing


def test_native_crossing_and_wall_work_control():
    out = first_crossing.replay()
    assert (out["last_healthy_update"], out["first_failed_accepted_update"]) == (4, 5)
    assert out["first_failed_stock_mass_update"] == 2
    mass = out["stock_U0_to_U2"]
    assert [r["signed_stage_mass_pct"] for r in mass] == pytest.approx([0.15600035, 0.28091810, 0.57988481])
    assert [r["stage_mass_within_limit"] for r in mass] == [True, True, False]
    assert all(r["both_zones_at_least_floor"] for r in mass)
    assert mass[2]["rotor_stator_minimum_K"] == pytest.approx([128.2322722, 281.2909412])
    assert out["wall_work_37_terminal"]["U2_measured_hub_leak_kg_s"] is None
    for label, expected in {
        "AP1": (109.449150, 98.361661, 99.628096),
        "AP2": (129.971976, 120.497769, 122.382478),
        "AP3": (133.057654, 124.092440, 123.775040),
    }.items():
        row = out["stock_native_rows"][label]
        assert tuple(row[k] for k in ("entering_accepted_K", "wall_old_implied_K", "next_accepted_K")) == pytest.approx(
            expected, abs=1e-6, rel=0)
    stock, work = out["stock_terminal"], out["wall_work_37_terminal"]
    assert stock["archived_counts_below_floor"] == [1, 0] and not stock["both_zones_at_least_floor"]
    assert work["archived_counts_below_floor"] == [0, 0] and work["both_zones_at_least_floor"]
    assert work["archived_rotor_stator_minima_K"] == pytest.approx([113.161405, 278.292987])
    assert work["apex_accepted_K"] == pytest.approx(119.510267)
    assert work["largest_protected_blade_change_pct"] < 0.063
    assert (stock["signed_stage_mass_pct"], work["signed_stage_mass_pct"]) == pytest.approx((1.21370844, 1.21370934))
    assert not stock["stage_mass_within_limit"] and not work["stage_mass_within_limit"]


def test_changed_flow_and_temperature_floor(monkeypatch):
    packet = first_crossing.checked_json("early-mass.json", first_crossing.EARLY_MASS)
    donor = check.read_json(first_crossing.HERE / "reference.json")["input_sha256"]
    monkeypatch.setattr(first_crossing, "FLOOR_K", 140)
    assert [r["both_zones_at_least_floor"] for r in first_crossing.early_mass(packet, donor)] == [True, True, False]
    packet["states"][2]["outward_relative_kg_s"]["hub_leak1"] = -0.1
    with pytest.raises(ValueError, match="independently published"):
        first_crossing.early_mass(packet, donor)


def test_adjacent_original_state_cannot_impersonate_apex():
    ref = check.read_json(check.checked(first_crossing.HERE / "reference.json", check.REFERENCE))
    window = check.original_probe_window(ref)
    screen = check.probe_guard(io.StringIO(window["history_csv"]), incoming=window["incoming_probes"], verified_ids=True)
    adjacent = check.read_json(first_crossing.HERE / "first-crossing.json")["trace"]["rows"]["2406416"]
    with pytest.raises(ValueError, match="different native probe or update"):
        first_crossing.wall_row(adjacent, window["wall_velocity_m_s"]["2406416"],
                                screen["last_healthy"]["probes"]["AP1"], screen["first_failure"]["probes"]["AP1"])


def test_checkout_replay_without_site_packages():
    command = [sys.executable, "-ISB", str(Path(first_crossing.__file__))]
    result = subprocess.run(command, check=True, capture_output=True, text=True, timeout=10)
    assert json.loads(result.stdout) == first_crossing.replay()


def test_cap_sensor_at_the_original_crossing():
    report = first_crossing.replay(cap_sensor=True)
    assert report["evidence_verified"] and report["status"] == "fail"
    assert not report["stock_U5_temperature_passed"]
    assert [report[k] for k in ("stock_apex_U4_K","stock_apex_U5_K")] == pytest.approx([109.4491501,99.62809572])
    assert report["possibly_triggered_cap_edges"] == []
    assert (report["eligible_edges"],report["eligible_sides"]) == (10,20)
    assert all(f["raw_admissible"] and all(s["theta"] == 1 for s in f["sides"].values())
               for f in report["faces"].values())
    assert report["closest_margin"] == pytest.approx({"T_K":5.83004713,"p_Pa":169.38709241})
    assert report["native_probe_sites"]["2406161"]["T_K"] == pytest.approx(133.0576537)
    assert set(report["protected_blade_sites"]) == {"529012","1049721","1570430"}
    assert all(v["eligible_edges"] == 0 for v in report["protected_blade_sites"].values())
    assert report["manufactured_control"] == pytest.approx({"enabled_theta":0.077857142857,"first_order_theta":1})


def test_missing_cap_side_or_misidentified_native_row_is_rejected():
    from stage35_five_update import cap_sensor

    fixture = json.loads(cap_sensor.FIXTURE.read_bytes())
    gid = next(iter(cap_sensor.AP))
    ordinal = next(k for k,q in fixture["wall_quads_by_native_blade_ordinal"].items() if gid in q)
    del fixture["wall_quads_by_native_blade_ordinal"][ordinal]
    with pytest.raises(ValueError, match="Incomplete blade incidence"):
        cap_sensor.cap_edges(fixture)
    packet = fixture["native"]
    packet["rows_hex"][str(gid)] = packet["rows_hex"]["2406416"]
    with pytest.raises(ValueError, match="Wrong native row or mesh point"):
        cap_sensor.native_states(packet,{gid:fixture["mesh_coordinates_m"][str(gid)]})


def test_two_ring_native_seventh_wall_update(monkeypatch):
    from stage35_five_update import two_ring_wall_row

    result = two_ring_wall_row.replay()
    assert result["status"] == "fail"
    assert result["matched_untreated_histories"] == 3
    for label, expected in {"AP3": (109.160063, 99.331923, 99.556609),
                            "AP1": (165.320098, 160.636847, 160.795384),
                            "AP2": (154.883356, 151.686168, 152.268298)}.items():
        point = result["probes"][label]
        assert tuple(point[k] for k in ("entering_accepted_K", "wall_old_implied_K", "next_accepted_K")) == pytest.approx(expected, abs=1e-6)
    with pytest.raises(ValueError, match="history"):
        two_ring_wall_row.history_prefix(b"native\n" * 8, b"changed\n" * 8)
    monkeypatch.setattr(two_ring_wall_row, "TRACE", "0" * 64)
    with pytest.raises(ValueError, match="archived wall trace"):
        two_ring_wall_row.replay()
