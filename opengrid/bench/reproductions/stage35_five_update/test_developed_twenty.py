import copy
import json
from pathlib import Path
import subprocess
import sys
from zipfile import ZipFile

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from stage35_five_update import developed_twenty as reader


def test_partial_readback_preserves_two_occurrences_and_all_observed_physics():
    got = reader.replay(partial=True)
    assert got["status"] == "incomplete" and got["native_updates"] == 17 and got["requested_updates"] == 20
    assert got["prior_occurrence"]["history_rows"] == 0 and got["prior_occurrence"]["native_exit"] == -15
    assert set(got["matched_eight_update_prefixes"]) == set(reader.HISTORIES)
    assert not any(got["station_failure_updates"].values()) and not got["thermal"]["first_crossings"]
    assert got["thermal"]["native_K"]["2406161"][-1] == pytest.approx(106.2861961)
    assert got["thermal"]["fixed_K"]["2406161"][-1] == pytest.approx(119.8384311)
    assert got["last_full_field_minimum_K"] is got["last_hub_relative_flow_kg_s"] is got["last_whole_stage_mass_fraction"] is None
    assert set(got["unretained_final_fields"]) == {"restart_0.dat", "restart_1.dat"}
    assert got["matched_stock_through_update"] == 8 and got["new_solver_steps"] == 0


def test_public_command_distinguishes_incomplete_handback():
    p = subprocess.run([sys.executable, "-IB", str(Path(reader.__file__)), "--partial"], capture_output=True, check=False)
    assert p.returncode == 2 and json.loads(p.stdout)["status"] == "incomplete"


@pytest.mark.parametrize("name", reader.HISTORIES)
def test_changed_prefix_row_changed_header_missing_and_reordered_rows(name):
    with ZipFile(reader.PACKET) as packet:
        raw = packet.read("retained/" + name)
        expected = json.loads(packet.read("preflight.json"))["native_csv_pins"][name]
        first = packet.read("first/retained/" + name)
    lines = raw.splitlines(keepends=True)
    assert len(reader.checked_history(raw, expected, reader.eight.digest(raw), 17)) == 17
    for altered in (first, b"".join([lines[0].replace(b"Outer_Iter", b"outer_Iter", 1), *lines[1:]]),
                    b"".join([*lines[:2], lines[1], *lines[3:]])):
        with pytest.raises(ValueError, match="reference row differs"):
            reader.checked_history(altered, expected, reader.eight.digest(altered), 17)
    with pytest.raises(ValueError, match="Changed native history"):
        reader.checked_history(raw[:-2] + b"9\n", expected, reader.eight.digest(raw), 17)
    with pytest.raises(ValueError, match="Expected 20 native updates"):
        reader.checked_history(raw, expected, reader.eight.digest(raw), 20)


def test_wrong_donor_is_rejected_even_when_both_claims_agree():
    with ZipFile(reader.PACKET) as new, ZipFile(reader.eight.PACKET) as old:
        prior = json.loads(old.read("relocated/issued.json"))
        issued = json.loads(new.read("issued.json"))
        sampler = json.loads(new.read("sampling.json"))
        changed = copy.deepcopy(issued)
        changed["inputs"]["initial_0.dat"] = json.loads(old.read("stock/issued.json"))["inputs"]["initial_0.dat"]
        sampler["expected_inputs"] = changed["inputs"]
        with pytest.raises(ValueError, match="donor"):
            reader.starting_state(
                prior,
                changed,
                old.read("relocated/case/run.cfg"),
                new.read("case/run.cfg"),
                json.loads(old.read("relocated/sampling.json")),
                sampler,
            )


def test_complete_command_checks_all_twenty_updates_and_both_fields():
    p = subprocess.run([sys.executable, "-IB", str(Path(reader.__file__))], capture_output=True, check=False)
    got = json.loads(p.stdout)
    assert p.returncode == 0 and got["status"] == "pass" and all(got["checks"].values())
    assert got["native_updates"] == 20 and got["matched_stock_through_update"] == 8
    assert len(got["thermal"]["native_K"]) == 18 and len(got["thermal"]["fixed_K"]) == 6
    assert not got["thermal"]["first_crossings"] and not any(got["station_failure_updates"].values())
    assert min(trace[-1] for trace in got["thermal"]["fixed_K"].values()) == pytest.approx(117.8713324)
    assert (
        set(got["matched_eight_update_prefixes"])
        == set(got["matched_seventeen_update_prefixes"])
        == set(reader.HISTORIES)
    )
    z0, z1 = got["zones"]
    assert (z0["points"], z1["points"]) == (2542538, 1952157)
    assert z0["minimum_K"] == pytest.approx(103.698306403) and z1["minimum_K"] == pytest.approx(244.775171009)
    assert z0["wall_speed_minimum_K"] == pytest.approx(101.573564170)
    assert len(got["last_five_ports"]) == 5 and got["last_hub_relative_flow_kg_s"] == pytest.approx(0.050663235791)
    assert got["last_whole_stage_mass_fraction"] == pytest.approx(-0.0008700588724)
    assert got["new_solver_steps"] == 0 and got["release_assessed"] is False


def test_warm_monitors_cannot_override_a_cold_unmonitored_field_or_wall():
    got = reader.replay()
    with ZipFile(reader.eight.PACKET) as packet:
        original = json.loads(packet.read("stock/verified.json"))["U8_zones"][0]
    zones = copy.deepcopy(got["zones"])
    # A genuine single-cold-point scan as a negative control with the warm probe history held fixed.
    zones[0].update(
        minimum_K=original["minimum_K"],
        cold_points=original["cold_count"],
        wall_speed_minimum_K=original["wall_speed"]["at_grid_velocity_min_K"],
        wall_speed_cold_points=original["wall_speed"]["count_below_100"],
    )

    def checks():
        return reader.complete_checks(
            got["thermal"],
            zones,
            got["station_failure_updates"],
            {name: p["relative_mass_kg_s"] for name, p in got["last_five_ports"].items()},
            got["last_whole_stage_mass_fraction"],
        )

    a = checks()
    assert a["monitored_thermal"] and not a["whole_terminal_thermal"] and not a["terminal_wall_speed"]
    zones[0].update(minimum_K=got["zones"][0]["minimum_K"], cold_points=0)
    assert checks()["whole_terminal_thermal"] and not checks()["terminal_wall_speed"]
    zones[0] = {**got["zones"][0], "invalid_states": 1}
    assert not checks()["valid_gas_sst"]


def test_disagrees_with_any_native_prefix_between_updates_nine_and_seventeen():
    with ZipFile(reader.COMPLETE_PACKET) as current, ZipFile(reader.PACKET) as old:
        for name in reader.HISTORIES:
            raw = current.read("retained/" + name)
            partial = old.read("retained/" + name)
            stored = json.loads(old.read("guest.json"))["files"][name]["sha256"]
            assert reader.match_returned_prefix(raw, partial, stored, 17) == stored
            lines = partial.splitlines(keepends=True)
            lines[11] = lines[11].rstrip() + b" \n"
            with pytest.raises(ValueError, match="prefix"):
                reader.match_returned_prefix(raw, b"".join(lines), reader.eight.digest(b"".join(lines)), 17)


def test_full_ports_require_the_true_signed_relative_hub_and_all_five_faces():
    with ZipFile(reader.COMPLETE_PACKET) as packet:
        zones = json.loads(packet.read("request/measured-endpoint.json"))["fields"]["zones"]
        result = json.loads(packet.read("verified.json"))
        last = reader.rows(packet.read("retained/run.csv"), 20)[-1]
    ports = result["five_ports"]
    correct = result["signed_whole_stage_mass_fraction"]
    wrong_hub = (
        correct
        + (ports["hub_leak1"]["relative_mass_kg_s"] - ports["hub_leak1"]["absolute_mass_kg_s"])
        / ports["inlet"]["relative_mass_kg_s"]
    )
    with pytest.raises(ValueError, match="Signed whole-stage"):
        reader.endpoint_ports(zones, ports, last, [wrong_hub])
    with pytest.raises(ValueError, match="five measured"):
        reader.endpoint_ports(zones, {k: v for k, v in ports.items() if k != "hub_leak1"}, last, [correct])
    with pytest.raises(ValueError, match="port integration"):
        altered = copy.deepcopy(zones)
        altered[1]["ports"]["outlet"]["enthalpy_flux_W"] += 1.0
        reader.endpoint_ports(altered, ports, last, [correct])


def test_endpoint_requires_both_coincident_scans_and_the_correct_native_minimum():
    with ZipFile(reader.COMPLETE_PACKET) as packet:

        def data(name):
            return json.loads(packet.read(name))

        samples = data("minimum-rows.json")
        quick = data("request/measured-endpoint.json")["fields"]["zones"]
        host = data("returned-field-census.json")["zones"]
        full = data("verified.json")["terminal_zones"]
        guest, custody = data("guest.json"), data("custody.json")
    with pytest.raises(ValueError, match="Both full"):
        reader.complete_zones(samples[:1], quick, host, full, guest, custody)
    host["restart_0.dat"]["cold_count"] += 1
    with pytest.raises(ValueError, match="whole-zone"):
        reader.complete_zones(samples, quick, host, full, guest, custody)
    host["restart_0.dat"]["cold_count"] -= 1
    samples[0]["gas"]["field_sha256"] = samples[1]["gas"]["field_sha256"]
    with pytest.raises(ValueError, match="Minimum row"):
        reader.complete_zones(samples, quick, host, full, guest, custody)
