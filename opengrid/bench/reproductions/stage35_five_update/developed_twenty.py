"""Replay the complete twenty-update Stage 35 developed-restart experiment, or its earlier partial return."""
import argparse
import csv
import io
import json
import math
from pathlib import Path
import struct
import sys
from zipfile import BadZipFile, ZipFile

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE.parent))
from stage35_five_update import developed_restart as eight
from stage35_five_update.fixed_site_thermal import temperatures, verify_log
from stage35_five_update.measure import need
from stage35_mature_interface import paired

PACKET = HERE / "developed-twenty.zip"
PACKET_SHA256 = "796a67784e26b3f4294959c20aa76ea6edebb58c3b4f387c9c666cf997779c36"
COMPLETE_PACKET = HERE / "developed-twenty-complete.zip"
COMPLETE_SHA256 = "f282149cf93deb2d232bf2b1710788a55d218570cede3abcc78dd34f058bf1d9"
HISTORIES = ("run.csv", "history_0.csv", "history_1.csv")


def rows(raw, count):
    reader = csv.reader(io.StringIO(raw.decode("ascii")), skipinitialspace=True)
    names = [k.strip() for k in next(reader, ())]
    need(len(set(names)) == len(names) and "Outer_Iter" in names, "Missing or duplicate native header")
    result = []
    for index, row in enumerate(reader):
        need(len(row) == len(names), "Ragged native history")
        values = dict(zip(names, row, strict=True))
        need(int(values["Outer_Iter"]) == index and all(math.isfinite(float(v)) for v in row),
             "Invalid native history row")
        result.append(values)
    need(len(result) == count, f"Expected {count} native updates")
    return result


def checked_history(raw, original_digest, current, count):
    need(eight.digest(raw) == current, "Changed native history")
    need(eight.digest(b"".join(raw.splitlines(keepends=True)[:9])) == original_digest,
         "Native header or an eight-update reference row differs")
    return rows(raw, count)


def match_returned_prefix(raw, previous, previous_sha, updates):
    need(eight.digest(previous) == previous_sha and
         b"".join(raw.splitlines(keepends=True)[:updates + 1]) == previous, "Previous native history prefix differs")
    return previous_sha


def starting_state(prior, actual, prior_deck, new_deck, prior_sampler, sampler, *, observer=None):
    expected = {**prior["inputs"], "run.cfg": eight.digest(new_deck)}
    need(prior_deck.count(b"\nOUTER_ITER= 8\n") == 1 and
         new_deck == prior_deck.replace(b"\nOUTER_ITER= 8\n", b"\nOUTER_ITER= 20\n") and
         eight.digest(prior_deck) == prior["inputs"]["run.cfg"], "Unexpected master solver change")
    need(actual["inputs"] == expected and sampler == {**prior_sampler, "expected_inputs": expected},
         "Mesh, donor, solver inputs or physical receivers differ")
    need(prior["role"] == actual["role"] == "relocated" and actual["anchor_elf"] == prior["anchor_elf"]
         and "opencad/su2:8.5.0" in actual["argv"] and actual["guest_source"] == (prior["guest_source"] if observer is None else observer),
         "Different native solver or case")


def station_gaps(row):
    buffer = io.StringIO()
    # The ordinary one-row station reducer expects native outer index zero.
    writer = csv.DictWriter(buffer, fieldnames=list(row))
    writer.writeheader()
    writer.writerow({**row, "Outer_Iter": "0"})
    values = paired.station(buffer.getvalue().encode("ascii"))
    return {"mass": values["mass_relative_gap"], "energy": values["energy_relative_gap"],
            **values["momentum_relative_gaps"]}


def control_values(row, gid):
    temperature, density = (float(row[f"W{gid}_{key}"]) for key in ("T", "R"))
    return {"T": temperature, "R": density, "P": density * temperature * 287.058}


def monitor(rotor, stock, sampler, stock_sampler):
    monitors, sites = sampler["native_vertex_outputs"], sampler["receivers"]
    first, remote = {}, {}
    fixed_history = {gid: [] for gid in sites}
    native_history = {gid: [] for gid in monitors}
    for update, row in enumerate(rotor, 1):
        fixed, native = temperatures(row, monitors, sites)
        for kind, history, values in (("native", native_history, {str(i): t for i, t in native.items()}),
                                      ("fixed", fixed_history, {k: v[0] for k, v in fixed.items()})):
            for key, value in values.items():
                trace = history[key]
                trace.append(value)
                if value < eight.FLOOR_K and (kind, key) not in first:
                    metadata = (monitors if kind == "native" else stock_sampler["native_vertex_outputs"])[key]
                    initial = monitors[key]["U0"]["T"] if kind == "native" else sampler["U0_fixed_K"][key]
                    first[(kind, key)] = {"kind": kind, "id": int(key), "update": update, "temperature_K": value,
                                          "previous_K": trace[-2] if update > 1 else initial, "xyz_m": metadata["xyz_m"]}
        for key in sampler["remote_control_ids"]:
            label = str(key)
            current = remote.setdefault(label, {"max_relative_difference_U1_U8": 0.0, "later_absolute": []})
            sample = control_values(row, key)
            if update <= 8:
                original = control_values(stock[update - 1], key)
                distance = max(abs(sample[k] / original[k] - 1) for k in sample)
                current["max_relative_difference_U1_U8"] = max(current["max_relative_difference_U1_U8"], distance)
            else:
                current["later_absolute"].append(sample)
    return {"first_crossings": sorted(first.values(), key=lambda v: (v["update"], v["kind"], v["id"])),
            "native_K": native_history, "fixed_K": fixed_history, "remote": remote}


def interrupted_occurrence(packet, retry_issue):
    previous = json.loads(packet.read("previous.json"))
    raw = packet.read("first/guest.json")
    issue_raw = packet.read("first/issued.json")
    guest, issue = json.loads(raw), json.loads(issue_raw)
    need(previous["first_guest"] == eight.digest(raw) and previous["first_issue"] == eight.digest(issue_raw)
         and guest["epoch"] == issue["epoch"] and issue["inputs"] == retry_issue["inputs"]
         and issue["anchor_elf"] == retry_issue["anchor_elf"] and guest["exit"] != 0 and guest["stop"]["host_stop"],
         "Mismatched interrupted occurrence")
    for name in HISTORIES:
        raw = packet.read("first/retained/" + name)
        need(eight.digest(raw) == guest["files"][name]["sha256"] and not rows(raw, 0), "Expected header-only return")
    need(not any(f"restart_{i}.dat" in guest["files"] for i in (0, 1)), "Unexpected earlier terminal fields")
    return {"native_exit": guest["exit"], "history_rows": 0, "terminal_volumes": 0, "host_stop": True}


def assess(current, baseline):
    def prior(name):
        return baseline.read("relocated/" + name)

    actual = json.loads(current.read("issued.json"))
    first_attempt = interrupted_occurrence(current, actual)
    guest = json.loads(current.read("guest.json"))
    custody = json.loads(current.read("custody.json"))
    observation = json.loads(current.read("partial.json"))
    need(observation["occurrence"] == eight.digest(current.read("issued.json"))
         and observation["native_return"] == eight.digest(current.read("guest.json"))
         and observation["custody"] == eight.digest(current.read("custody.json")), "Unrelated measured observation")
    sampler = json.loads(current.read("sampling.json"))
    preflight = json.loads(current.read("preflight.json"))
    previous_guest = json.loads(prior("guest.json"))
    for name in ("issued.json", "guest.json", "verified.json", "sampling.json"):
        need(eight.digest(prior(name)) == preflight["baseline"][name], "Reference source differs")
    starting_state(json.loads(prior("issued.json")), actual, prior("case/run.cfg"), current.read("case/run.cfg"),
                   json.loads(prior("sampling.json")), sampler)
    need(actual["sampling"] == eight.digest(current.read("sampling.json"))
         and actual["preflight"] == eight.digest(current.read("preflight.json"))
         and guest["arm"] == "relocated" and guest["epoch"] == actual["epoch"]
         and guest["inputs"] == {k: actual["inputs"][k] for k in ("initial_0.dat", "initial_1.dat")},
         "Unrelated solver occurrence, sampling or donor")
    need(guest["exit"] == 0 and guest["stop"] and guest["stop"]["host_stop"]
         and custody["guest"] == eight.digest(current.read("guest.json")) and custody["retained_all"] is False,
         "Different exit, host stop or final field custody")

    def native(name):
        raw = current.read("retained/" + name)
        need(len(raw) == guest["files"][name]["size"]
             and eight.digest(raw) == guest["files"][name]["sha256"] == custody["files"][name]["sha256"],
             "Changed native output: " + name)
        return raw

    resources = json.loads(native("resource.json"))
    need(resources["epoch"] == guest["epoch"] and resources["native_exit"] == 0 and not resources["watchdog"]
         and resources["quota"] == resources["peak_common_window_up_to_5s"] == len(resources["ranks"]) == 8
         and all(r["sha256"] == actual["anchor_elf"] for r in resources["ranks"].values())
         and native("driver.log").decode().split()[0] == actual["anchor_elf"], "Unverified solver ranks")
    log = native("native.log").decode()
    verify_log(log, sampler["native_vertex_outputs"])
    need("Interrupt signal (15) received" in log and "Exit Success (SU2_CFD)" in log,
         "Interrupted native completion was not reported")
    histories = {}
    for name in HISTORIES:
        pin = previous_guest["files"][name]["sha256"]
        need(pin == preflight["native_csv_pins"][name], "Wrong prefix source")
        histories[name] = checked_history(native(name), pin, guest["files"][name]["sha256"], 17)
    stock = rows(baseline.read("stock/retained/history_0.csv"), 8)
    thermal = monitor(histories["history_0.csv"], stock, sampler, json.loads(baseline.read("stock/sampling.json")))
    gaps = [station_gaps(row) for row in histories["run.csv"]]
    limits = {**paired.RELATIVE_LIMITS, **paired.SINGLE["MOMENTUM_LIMITS"]}
    misses = {k: [i for i, row in enumerate(gaps, 1) if row[k] > limit] for k, limit in limits.items()}
    count = len(gaps)
    need(count == observation["row_count"] and not observation["whole_field_measurement_available"]
         and not observation["U20_measured"] and gaps == observation["four_station_samples"]
         and thermal["native_K"] == observation["direct_K"], "Incomplete or inconsistent measured history")
    need(thermal["fixed_K"].keys() == observation["fixed_U1_U17_K"].keys() and
         all(abs(a - b) <= 2e-6 for key, trace in thermal["fixed_K"].items()
             for a, b in zip(trace, observation["fixed_U1_U17_K"][key], strict=True)),
         "Fixed temperatures disagree with the independent sampling method")
    last = histories["run.csv"][-1]
    ref = json.loads(prior("verified.json"))
    for gid, physical in thermal["fixed_K"].items():
        need(all(abs(a - b) <= 2e-6 for a, b in zip(physical[:8], ref["fixed"][gid]["U1_U8_fixed_K"], strict=True)),
             "Physical receiver disagrees with its earlier observations")
    missing = {}
    for zone in (0, 1):
        name = f"restart_{zone}.dat"
        file = custody["files"][name]
        need(file["storage"] == "reversible" and file["zone_seed"] == zone
             and file["size"] == guest["files"][name]["size"] and file["sha256"] == guest["files"][name]["sha256"],
             "Inconsistent terminal field identity")
        missing[name] = {"native_bytes": file["size"], "native_sha256": file["sha256"]}
    return {"status": "incomplete", "native_updates": count, "requested_updates": 20, "new_solver_steps": 0,
            "native_elapsed_s": guest["native_s"], "host_stop_s": guest["stop"]["seconds"],
            "prior_occurrence": first_attempt, "native_exit": guest["exit"],
            "matched_eight_update_prefixes": preflight["native_csv_pins"], "matched_stock_through_update": 8,
            "thermal": thermal, "station_failure_updates": misses, "last_station_fractions": gaps[-1],
            "last_native_inlet_kg_s": 36 * float(last["MassFlowIn_1[1]"]),
            "last_native_outlet_kg_s": 46 * float(last["MassFlowOut_2[1]"]),
            "last_full_field_minimum_K": None, "last_hub_relative_flow_kg_s": None, "last_whole_stage_mass_fraction": None,
            "unretained_final_fields": missing, "release_assessed": False}


def complete_zones(samples, endpoint_zones, independent_zones, native_zones, guest, custody):
    """Connect the native minima to two independent, complete scans of each original volume."""
    need(
        len(samples) == len(endpoint_zones) == len(native_zones) == len(independent_zones) == 2,
        "Both full terminal zones are required",
    )
    zones = []
    for zone, (sample, quick, full) in enumerate(zip(samples, endpoint_zones, native_zones, strict=True)):
        name = f"restart_{zone}.dat"
        second = independent_zones[name]
        field = guest["files"][name]
        retained = custody["files"][name]
        pin = field["sha256"]
        need(
            quick["sha256"] == second["sha256"] == retained["sha256"] == pin
            and retained["size"] == field["size"] == 20 + 33 * (13, 10)[zone] + 8 * (13, 10)[zone] * full["points"]
            and retained["storage"] == "reversible"
            and retained["zone_seed"] == zone,
            "Missing or different returned volume",
        )
        gas = eight.endpoint(sample["gas"], zone, pin, full)
        gid = sample["gas"]["gid"]
        need(
            0 <= gid < gas["points"]
            and gid == quick["minimum_id"] == second["minimum_native_id"]
            and all(abs(gas["minimum_K"] - other["minimum_K"]) < 2e-7 for other in (quick, second))
            and all(quick[k] == second[k] == full[k] for k in ("points", "cold_count", "invalid_gas", "invalid_sst"))
            and all(0 <= full[k] <= gas["points"] for k in ("cold_count", "invalid_gas", "invalid_sst"))
            and (gas["minimum_K"] < eight.FLOOR_K) == bool(gas["cold_points"]),
            "Inconsistent whole-zone scan",
        )
        wall = full["wall_speed"]
        w = sample["wall"]
        values = struct.unpack(f"<{(13, 10)[zone]}d", bytes.fromhex(w["native_row_le_hex"]))
        need(
            w["field_sha256"] == pin
            and w["points"] == gas["points"]
            and 0 <= w["gid"] == wall["at_grid_velocity_min_node"] < gas["points"]
            and 0 < wall["nodes"] <= gas["points"]
            and 0 <= wall["count_below_100"] <= wall["nodes"]
            and all(math.isfinite(x) for x in values)
            and values[3] > 0,
            "Invalid wall-minimum witness",
        )
        wall_T = (values[7] / values[3] - 0.5 * sum(speed**2 for speed in values[10:13]) - values[8]) * (0.4 / 287.058)
        need(
            abs(wall_T - wall["at_grid_velocity_min_K"]) < 2e-7
            and (wall_T < eight.FLOOR_K) == bool(wall["count_below_100"]),
            "Wall minimum disagrees with volume",
        )
        zones.append(
            {
                **gas,
                "minimum_id": gid,
                "field_sha256": pin,
                "wall_speed_minimum_K": wall_T,
                "wall_speed_minimum_id": w["gid"],
                "wall_speed_cold_points": wall["count_below_100"],
            }
        )
    return zones


def endpoint_ports(zones, full_ports, last_row, recorded_balance):
    port_names = ({"inlet", "mixout1", "hub_leak1"}, {"mixin2", "outlet"})
    need(len(zones) == 2 and set(full_ports) == set.union(*port_names), "Require all five measured ports")
    for zone, expected in zip(zones, port_names, strict=True):
        need(set(zone["ports"]) == expected, "Wrong port or rotor/stator assignment")
        for name in expected:
            for quantity in ("absolute_mass_kg_s", "relative_mass_kg_s", "enthalpy_flux_W"):
                a, b = zone["ports"][name][quantity], full_ports[name][quantity]
                need(
                    math.isfinite(a) and math.isclose(a, b, rel_tol=1e-9, abs_tol=1e-6),
                    "Independent port integration differs: " + name,
                )
    flow = {name: v["relative_mass_kg_s"] for name, v in full_ports.items()}
    for name, blade_count, history_name in (
        ("inlet", 36, "MassFlowIn_1[1]"),
        ("mixout1", 36, "MassFlowOut_1[1]"),
        ("mixin2", 46, "MassFlowIn_2[1]"),
        ("outlet", 46, "MassFlowOut_2[1]"),
    ):
        need(
            abs(flow[name] - blade_count * float(last_row[history_name])) < 1e-6,
            "Final fields disagree with station history",
        )
    need(flow["inlet"] > 0, "Nonpositive terminal inlet flow")
    balance = (flow["outlet"] - flow["inlet"] - flow["hub_leak1"]) / flow["inlet"]
    need(all(abs(balance - v) < 1e-9 for v in recorded_balance), "Signed whole-stage balance differs")
    return flow, balance


def complete_checks(thermal, zones, failures, flow, balance):
    return {
        "all_20_native_records_and_exact_eight_prefix": True,
        "monitored_thermal": not thermal["first_crossings"],
        "whole_terminal_thermal": all(z["minimum_K"] >= eight.FLOOR_K and not z["cold_points"] for z in zones),
        "terminal_wall_speed": all(
            z["wall_speed_minimum_K"] >= eight.FLOOR_K and not z["wall_speed_cold_points"] for z in zones
        ),
        "valid_gas_sst": all(not z["invalid_states"] for z in zones),
        "whole_stage_mass": abs(balance) <= 0.004,
        "peak_inlet": abs(flow["inlet"] / 20.82 - 1) <= 0.004,
        "all_station_samples": not any(failures.values()),
        "matched_remote_through_eight": all(
            v["max_relative_difference_U1_U8"] <= 0.002 for v in thermal["remote"].values()
        ),
    }


def complete(current, older, base):
    def obj(name):
        return json.loads(current.read(name))

    def pin(name):
        return eight.digest(current.read(name))

    issue, guest, custody = (obj(name) for name in ("issued.json", "guest.json", "custody.json"))
    earlier = obj("previous.json")
    sampler, preflight = obj("sampling.json"), obj("preflight.json")
    full, host, endpoint = (
        obj(name) for name in ("verified.json", "returned-field-census.json", "request/measured-endpoint.json")
    )
    audit = obj("replay.json")
    need(
        audit["full_replay_possible"]
        and audit["files_verified"] == len(guest["files"]) == len(custody["files"])
        and audit["scientific_and_prefix_replay"] == pin("verified.json")
        and audit["guest_early_sha256"] == pin("request/measured-endpoint.json")
        and audit["host_early_sha256"] == pin("returned-field-census.json")
        and audit["full_fields_custody"] == pin("custody.json")
        and custody["guest"] == pin("guest.json")
        and custody["retained_all"]
        and all(custody["files"][k]["sha256"] == full["evidence"][k] == v["sha256"] for k, v in guest["files"].items()),
        "Native return and independent reread do not match",
    )
    need(
        earlier["through_U17"] == eight.digest(older.read("guest.json"))
        and earlier["before_first_row"] == eight.digest(older.read("first/guest.json"))
        and earlier["method"] == obj("registered.json")["method_sha256"] == pin("METHOD.md")
        and issue["registered"] == pin("registered.json")
        and earlier["U0_source_unchanged"] == issue["sampling"] == pin("sampling.json")
        and issue["preflight"] == pin("preflight.json")
        and earlier["native_science_deck"] == pin("case/run.cfg")
        and host["issue_sha256"] == pin("issued.json")
        and host["sampling_sha256"] == issue["sampling"]
        and host["guest_sha256"] == custody["guest"],
        "Occurrence, donor or receipt mismatch",
    )
    prior = json.loads(base.read("relocated/issued.json"))
    starting_state(
        prior,
        issue,
        base.read("relocated/case/run.cfg"),
        current.read("case/run.cfg"),
        json.loads(base.read("relocated/sampling.json")),
        sampler,
        observer=earlier["guest_observer"],
    )
    need(
        guest["measured_endpoint"] == endpoint
        and issue["epoch"] == guest["epoch"] == endpoint["epoch"] == host["epoch"]
        and guest["arm"] == host["arm"] == "relocated"
        and guest["exit"] == endpoint["native_exit"] == host["native_exit"] == 0
        and guest["stop"] is endpoint["guest_stop"] is host["stop"] is None
        and host["mesh_sha256"] == endpoint["mesh"] == issue["inputs"]["../mesh.su2"]
        and host["reader_sha256"] == issue["terminal_census_source_sha256"]
        and endpoint["reader_sha256"] == earlier["guest_sidecar"]["scan.py"]
        and endpoint["weights"] == earlier["guest_sidecar"]["port-weights.json.gz"]
        and guest["inputs"] == {k: issue["inputs"][k] for k in ("initial_0.dat", "initial_1.dat")}
        and endpoint["complete_field_phase_verified"]
        and endpoint["matched_history_update"] == 20
        and host["both_full_fields_measured"]
        and host["histories_aligned"],
        "Unverified native terminal phase",
    )

    def native(name):
        raw = current.read("retained/" + name)
        file = guest["files"][name]
        need(eight.digest(raw) == file["sha256"] and len(raw) == file["size"], "Changed native output: " + name)
        return raw

    resources = json.loads(native("resource.json"))
    need(
        resources["epoch"] == issue["epoch"]
        and resources["native_exit"] == 0
        and not resources["watchdog"]
        and resources["quota"] == resources["peak_common_window_up_to_5s"] == len(resources["ranks"]) == 8
        and min(resources["positive_ticks_at_best_window"].values()) > 0
        and all(v["sha256"] == issue["anchor_elf"] for v in resources["ranks"].values())
        and native("driver.log").decode().split()[0] == issue["anchor_elf"],
        "Different solver or inactive ranks",
    )
    log = native("native.log").decode()
    verify_log(log, sampler["native_vertex_outputs"])
    need(log.count("Exit Success (SU2_CFD)") == 1 and "Interrupt signal" not in log, "Interrupted native completion")
    pins = full["exact_native_prefix"]
    need(set(pins) == set(HISTORIES) and pins == preflight["native_csv_pins"], "Missing eight-update prefix")
    prior_fields = json.loads(base.read("relocated/guest.json"))["files"]
    histories, partial_pins = {}, {}
    earlier_fields = json.loads(older.read("guest.json"))["files"]
    for name in HISTORIES:
        raw = native(name)
        need(pins[name] == prior_fields[name]["sha256"], "Wrong eight-update prefix")
        received = guest["files"][name]["sha256"]
        histories[name] = checked_history(raw, pins[name], received, 20)
        partial_raw = older.read("retained/" + name)
        partial_pins[name] = match_returned_prefix(raw, partial_raw, earlier_fields[name]["sha256"], 17)
        need(host["history_rows"][name] == {"rows": 20, "sha256": received}, "Host history identity differs")
    stock = rows(base.read("stock/retained/history_0.csv"), 8)
    thermal = monitor(histories["history_0.csv"], stock, sampler, json.loads(base.read("stock/sampling.json")))
    need(
        thermal["native_K"] == full["direct_native_temperatures_K"]
        and thermal["fixed_K"].keys() == full["fixed_physical_temperatures_K"].keys()
        and all(
            abs(a - b) < 2e-6
            for key, vals in thermal["fixed_K"].items()
            for a, b in zip(vals, full["fixed_physical_temperatures_K"][key], strict=True)
        ),
        "Native or physical temperatures disagree",
    )
    gaps = [station_gaps(row) for row in histories["run.csv"]]
    limits = {**paired.RELATIVE_LIMITS, **paired.SINGLE["MOMENTUM_LIMITS"]}
    failures = {k: [i for i, v in enumerate(gaps, 1) if v[k] > lim] for k, lim in limits.items()}
    need(gaps == full["between_row_U1_U20"], "Independent station comparison disagrees")
    zs = endpoint["fields"]["zones"]
    zones = complete_zones(obj("minimum-rows.json"), zs, host["zones"], full["terminal_zones"], guest, custody)
    flow, balance = endpoint_ports(
        zs,
        full["five_ports"],
        histories["run.csv"][-1],
        (full["signed_whole_stage_mass_fraction"], endpoint["fields"]["signed_whole_stage_mass_fraction"]),
    )
    checks = complete_checks(thermal, zones, failures, flow, balance)
    need(
        all(checks[k] == v for k, v in full["checks"].items())
        and all(full["checks"].values()) == full["all_checks_pass"],
        "Independent final verdicts disagree",
    )
    return {
        "status": "pass" if all(checks.values()) else "fail",
        "native_updates": 20,
        "requested_updates": 20,
        "matched_eight_update_prefixes": pins,
        "matched_seventeen_update_prefixes": partial_pins,
        "matched_stock_through_update": 8,
        "thermal": thermal,
        "checks": checks,
        "zones": zones,
        "last_full_field_minimum_K": min(z["minimum_K"] for z in zones),
        "last_five_ports": full["five_ports"],
        "last_hub_relative_flow_kg_s": flow["hub_leak1"],
        "last_whole_stage_mass_fraction": balance,
        "station_failure_updates": failures,
        "last_station_fractions": gaps[-1],
        "native_elapsed_s": guest["native_s"],
        "new_solver_steps": 0,
        "release_assessed": False,
    }


def replay(*, partial=False):
    data, reference = PACKET.read_bytes(), eight.PACKET.read_bytes()
    need(
        eight.digest(data) == PACKET_SHA256 and eight.digest(reference) == eight.PACKET_SHA256,
        "Portable evidence digest differs",
    )
    with ZipFile(io.BytesIO(data)) as current, ZipFile(io.BytesIO(reference)) as base:
        if partial:
            return assess(current, base)
        full = COMPLETE_PACKET.read_bytes()
        need(eight.digest(full) == COMPLETE_SHA256, "Complete evidence digest differs")
        with ZipFile(io.BytesIO(full)) as final:
            return complete(final, current, base)


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--partial", action="store_true", help="Read the earlier 17-update resource-stopped return")
    args = parser.parse_args()
    try:
        result = replay(partial=args.partial)
    except (OSError, BadZipFile, ValueError, KeyError, TypeError, ArithmeticError, csv.Error, struct.error) as error:
        print(json.dumps({"status": "input_error", "reason": str(error)}))
        sys.exit(2)
    print(json.dumps(result, indent=2, allow_nan=False))
    sys.exit(2 if result["status"] == "incomplete" else int(result["status"] != "pass"))
