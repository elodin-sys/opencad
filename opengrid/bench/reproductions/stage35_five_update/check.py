"""Replay the five-update Stage 35 temperature, signed-flow and healthy-control requirements together."""

import argparse
import csv
import hashlib
import io
import json
import math
import re
import struct
import sys
from decimal import Decimal
from fractions import Fraction
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))
from stage35_five_update import edition72
from stage35_five_update.measure import BLADES, PROBE_FIELDS, PROBES, ZONES, measure, need
from stage35_thermal import FLOOR_K

HERE = Path(__file__).resolve().parent
REFERENCE = "e0f532631534d71b33a22f6549d4b39cd1f74e196bd15af53093a3d9dc5e2023"
ORIGINAL_PROBE_WINDOW = "e3fb7f4d4cf846b21a90d232f923f71f186c65abfbfe9cc04b2e2896b0ec52f2"
PIN = re.compile(r"[0-9a-f]{64}")
HISTORIES = ("run.csv", "history_0.csv", "history_1.csv")
RETURNS = (*HISTORIES, "surface_flow_0.dat", "surface_flow_1.dat", "restart_0.dat", "restart_1.dat")
CUSTODY = (
    "entry.json",
    "exit.json",
    "receipt.json",
    "case/native.log",
    "case/binary.sha256",
    "case/observer.json",
    "case/wall-ranks.json",
)
STATIONS = {
    "inlet": ("MassFlowIn_1[1]", BLADES[0]),
    "mixout1": ("MassFlowOut_1[1]", BLADES[0]),
    "mixin2": ("MassFlowIn_2[1]", BLADES[1]),
    "outlet": ("MassFlowOut_2[1]", BLADES[1]),
}


def checked(path, pin):
    need(isinstance(pin, str) and PIN.fullmatch(pin), "missing independent SHA-256 for " + path.name)
    with path.open("rb") as f:
        digest = hashlib.file_digest(f, "sha256").hexdigest()
    need(digest == pin, "changed or misattributed file " + path.name)
    return path


def read_json(path):
    obj = json.loads(path.read_bytes())
    need(isinstance(obj, dict), "Expected an object in " + path.name)
    return obj


def histories(case):
    result = {}
    for name in HISTORIES:
        with (case / name).open(newline="") as f:
            stream = csv.reader(f, skipinitialspace=True)
            keys = [k.strip() for k in next(stream)]
            need(len(set(keys)) == len(keys), "duplicate native history column")
            rows = [dict(zip(keys, map(float, row), strict=True)) for row in stream if row]
        need(
            len(rows) == 5
            and all(row["Outer_Iter"] == i and all(map(math.isfinite, row.values())) for i, row in enumerate(rows)),
            "expected five complete native updates in " + name,
        )
        result[name] = rows
    return result


def native_evidence(run, packet, reference):
    hashes = packet["evidence_sha256"]
    need(isinstance(hashes, dict) and hashes.keys() == set(CUSTODY), "incomplete evidence roster")
    for name, pin in hashes.items():
        checked(run / name, pin)
    reg, role, elf = (packet[k] for k in ("registration", "role", "elf_sha256"))
    need(
        PIN.fullmatch(reg) and PIN.fullmatch(elf) and isinstance(role, str) and role,
        "invalid native comparison identity",
    )
    need(packet["input_sha256"] == reference["input_sha256"], "different incoming two-zone edition or physical deck")
    case = run / "case"
    entry = read_json(run / "entry.json")
    receipt = read_json(run / "receipt.json")
    if reg == edition72.REGISTRATION:
        anchor = read_json(checked(HERE / "attempt72-on-packet.json", edition72.PACKET))
        expected_marker = edition72.verify(run, packet, entry, receipt, anchor, checked, read_json, need)
    else:
        need(
            all(d["role"] == role and d["registration"] == reg for d in (entry, receipt)),
            "entry and return describe different native occurrences",
        )
        if reg == reference["registration"]:
            edition = reference["historical_37"].get(role, {})
            need(
                hashes == edition.get("sha256") and elf == edition["elf_sha256"],
                "changed registered attempt 37 evidence",
            )
        else:
            need(
                entry.get("input_sha256") == packet["input_sha256"] and entry.get("elf_sha256") == elf,
                "new issue does not bind this executable and incoming two-zone edition",
            )
            need(receipt.get("entry_sha256") == hashes["entry.json"], "new native return does not bind the issued arm")
            witnesses = {k: v for k, v in hashes.items() if k not in {"entry.json", "receipt.json"}}
            need(
                receipt.get("run_evidence_sha256") == witnesses,
                "native return does not bind this log, exit and rank evidence",
            )
        expected_marker = edition["wall_marker"] if reg == reference["registration"] else entry.get("wall_marker", "")
    for name, pin in packet["input_sha256"].items():
        checked(case / name, pin)
    observer = read_json(case / "observer.json")
    ranks = read_json(case / "wall-ranks.json")
    need(
        read_json(run / "exit.json")["code"] == observer["code"] == ranks["native_exit"] == 0
        and observer["memory_watchdog"]["triggered"] is None
        and observer["cpu_quota"] == observer["max_active_ranks"] == 8,
        "unqualified native rank count, watchdog or exit",
    )
    processes = ranks["rank_processes"]
    need(
        ranks["role"] == role
        and isinstance(processes, dict)
        and processes.keys() == set(map(str, range(8)))
        and len({v["pid"] for v in processes.values()}) == 8
        and all(v["executable_sha256"] == elf for v in processes.values())
        and (case / "binary.sha256").read_text().split()[0] == elf,
        "incomplete native executable or rank identity",
    )
    need(all(v["wall_marker"] == expected_marker for v in processes.values()), "issued and observed rank modes differ")
    log = (case / "native.log").read_text()
    need(
        log.count("Exit Success (SU2_CFD)") == 1 and log.count("Read flow solution from: initial.dat.") == 2,
        "missing completed paired native warm start",
    )
    for z in (0, 1):
        key = f"Space Numerical Integration ( Zone {z} )"
        need(log.count(key) == 1, "wrong zone log")
        section = log.split(key)[1].split("Scalar upwind solver for the turbulence model.")[0]
        need(
            "Roe (with entropy fix = 0.2) solver for the flow inviscid terms." in section
            and section.count("Second order integration in space, with slope limiter.") == 1,
            "different original spatial order",
        )
    for j, node in enumerate(PROBES, 1):
        for label in PROBE_FIELDS:
            matches = re.findall(
                rf"Probe AP{j}_{label} is using global point (\d+), distance from target location is ([+\-.\deE]+)", log
            )
            need(
                len(matches) == 1 and int(matches[0][0]) == node and 0 <= float(matches[0][1]) < 1e-11,
                "unbound native probe AP" + str(j) + "_" + label,
            )
    outputs = receipt["returned"]
    need(isinstance(outputs, dict) and outputs.keys() == set(RETURNS), "incomplete seven-file return")
    if reg == reference["registration"] and role in ("stock", "off"):
        need(outputs == reference["stock"]["seven_returns"], "archived disabled and stock returns differ")
    for name in ("surface_flow_0.dat", "surface_flow_1.dat"):
        surface = case / name
        with surface.open("rb") as stream:
            need(
                name in log
                and surface.stat().st_size > 1_000_000
                and stream.readline() == b'TITLE = "Visualization of the solution"\n',
                "missing original native surface return " + name,
            )
    for name in RETURNS:
        if not name.startswith("restart_"):  # The volume reader authenticates each restart during its full scan.
            checked(case / name, outputs[name])
    result = histories(case)
    need(result == receipt["histories"], "native histories and return refer to different states")
    return result, outputs


def physical_probe(q):
    return (
        all(map(math.isfinite, q.values()))
        and min(q["T"], q["RHO"], q["P"], q["OMEGA"]) > 0
        and q["K"] >= 0
        and math.isclose(q["P"], q["RHO"] * 287.058 * q["T"], rel_tol=2e-5)
    )


def printed_bounds(value):
    if isinstance(value, str):
        decimal = Decimal(value.strip())
        center = Fraction(decimal)
        radius = Fraction(10) ** decimal.as_tuple().exponent / 2
        return center - radius, center + radius
    return (Fraction.from_float(float(value)),) * 2


def conservative_temperature_upper(previous, current, wall_velocity):
    """Bound the stock post-setter direction using the printed precision or original binary samples."""
    cv = Fraction(287058, 1000) / Fraction(2, 5)
    wall = [Fraction.from_float(float(component)) for component in wall_velocity]
    old_speed_sq = sum(max(abs(a), abs(b)) ** 2 for a, b in (printed_bounds(previous[k]) for k in "UVW"))
    wall_speed_sq = sum(w * w for w in wall)
    setter = printed_bounds(previous["T"])[1] + (old_speed_sq - wall_speed_sq) / (2 * cv)
    slip_sq = sum(
        max(abs(a - w), abs(b - w)) ** 2
        for (a, b), w in zip((printed_bounds(current[k]) for k in "UVW"), wall, strict=True)
    )
    # The native gas solve holds the previous specific k. The returned field uses the updated SST state.
    k_allowance = max(0, printed_bounds(current["K"])[1] - printed_bounds(previous["K"])[0]) / cv
    terminal = printed_bounds(current["T"])[1] + k_allowance
    # The conservative mixture can add at most one quarter of the endpoint velocity-variance term.
    upper = math.nextafter(float(max(setter, terminal) + slip_sq / (8 * cv)), math.inf)
    return {
        "status": "cannot_reach_floor" if upper < FLOOR_K else "not_excluded_by_bound",
        "upper_K": upper,
        "post_setter_upper_K": math.nextafter(float(setter), math.inf),
        "terminal_fixed_k_upper_K": math.nextafter(float(terminal), math.inf),
        "phase": "reconstructed stock old momentum through the accepted gas increment",
    }


def probe_guard(stream, *, incoming=None, stock_wall_velocity=None, verified_ids=False):
    """Stop at the first failing accepted probe reading. A probe prefix covers only those observations."""
    reader = csv.reader(stream, skipinitialspace=True)
    header = [v.strip() for v in next(reader, ())]
    labels = {f"AP{j}_{k}" for j in range(1, len(PROBES) + 1) for k in PROBE_FIELDS}
    need(
        len(set(header)) == len(header) and {"Outer_Iter", *labels} <= set(header), "missing or duplicate probe column"
    )
    previous = None
    last_healthy = None
    first_failure = None
    unresolved = None

    def record(phase, outer, samples):
        values = {key: {k: float(val) for k, val in q.items()} for key, q in samples.items()}
        failures = {}
        unresolved_floor = []
        for key, q in values.items():
            causes = []
            if not physical_probe(q):
                causes.append("invalid_physical_state")
            if math.isfinite(q["T"]):
                lo, hi = printed_bounds(samples[key]["T"])
                if lo < FLOOR_K <= hi:
                    unresolved_floor.append(key)
                elif hi < FLOOR_K:
                    causes.append("below_temperature_floor")
            if causes:
                failures[key] = causes
        return {
            "phase": phase,
            "outer_iteration": outer,
            "completed_updates": 0 if outer is None else outer + 1,
            "probes": values,
            "failed_checks": failures,
            "floor_uncertain_at_printed_precision": unresolved_floor,
        }

    if incoming is not None:
        previous = {f"AP{j}": incoming[str(node)] for j, node in enumerate(PROBES, 1)}
        initial = record("incoming_restart", None, previous)
        if initial["failed_checks"]:
            first_failure = initial
        elif initial["floor_uncertain_at_printed_precision"]:
            unresolved = initial
        else:
            last_healthy = initial
    seen = 0
    direction = {}
    for values in reader:
        if first_failure is not None or unresolved is not None:
            break
        row = dict(zip(header, values, strict=True))
        need(float(row["Outer_Iter"]) == seen, "expected consecutive accepted probe rows starting at zero")
        samples = {f"AP{j}": {k: row[f"AP{j}_{k}"] for k in PROBE_FIELDS} for j in range(1, len(PROBES) + 1)}
        step = record("accepted_native_history", seen, samples)
        seen += 1
        if step["failed_checks"]:
            first_failure = step
            for j, node in enumerate(PROBES, 1):
                name = f"AP{j}"
                if step["failed_checks"].get(name) != ["below_temperature_floor"]:
                    continue
                if stock_wall_velocity is None or previous is None or last_healthy is None:
                    direction[name] = {
                        "status": "unavailable",
                        "reason": "verified stock wall law or predecessor missing",
                    }
                else:
                    direction[name] = conservative_temperature_upper(
                        previous[name], samples[name], stock_wall_velocity[str(node)]
                    )
            break
        if step["floor_uncertain_at_printed_precision"]:
            unresolved = step
            break
        previous = samples
        last_healthy = step
    need(seen > 0 or first_failure is not None or unresolved is not None, "empty accepted probe history")
    return {
        "status": "fail" if first_failure else ("unavailable" if unresolved else "pass"),
        "first_unresolved_reading": unresolved,
        "floor_K": FLOOR_K,
        "accepted_rows_checked": seen,
        "last_healthy": last_healthy,
        "first_failure": first_failure,
        "post_setter_direction": direction,
        "native_point_ids": {f"AP{j}": node for j, node in enumerate(PROBES, 1)} if verified_ids else None,
        "unassessed_by_probes": [
            "unsampled rotor cells",
            "stator cells",
            "off-tip healthy controls",
            "signed station mass and energy balances",
            "shaft work",
            "future convergence",
        ],
        "release_assessed": False,
    }


def original_probe_window(reference):
    window = read_json(checked(HERE / "original-probe-window.json", ORIGINAL_PROBE_WINDOW))
    need(window["original_input_sha256"] == reference["input_sha256"]["initial_0.dat"], "unmatched input rotor")
    need(
        hashlib.sha256(window["history_csv"].encode("ascii")).hexdigest()
        == reference["stock"]["seven_returns"]["history_0.csv"],
        "unmatched original rotor history",
    )
    return window


def compare(reference, histories_, zones, planes, samples, healthy):
    failures = []

    def gate(ok, label):
        if not ok:
            failures.append(label)

    temps = []
    for row in histories_["history_0.csv"]:
        current = []
        for j in range(1, 4):
            q = {f: row[f"AP{j}_{f}"] for f in PROBE_FIELDS}
            gate(
                physical_probe(q),
                f"probe_AP{j}_physical_update_{int(row['Outer_Iter'])}",
            )
            gate(q["T"] >= FLOOR_K, f"probe_AP{j}_temperature_update_{int(row['Outer_Iter'])}")
            current.append(q["T"])
        temps.append(current)
    for j, node in enumerate(PROBES, 1):
        sample = samples[str(node)]
        if not all(math.isfinite(v) for v in sample.values()):
            gate(False, f"probe_AP{j}_terminal_state")
            continue
        need(
            all(
                abs(histories_["history_0.csv"][-1][f"AP{j}_{k}"] - sample[k]) <= max(1.0, abs(sample[k])) * 2e-5
                for k in PROBE_FIELDS
            ),
            f"terminal field and history disagree at AP{j}",
        )
    for label, z in zip(("rotor", "stator"), zones, strict=True):
        gate(z["below_floor"] == 0, label + "_terminal_temperature")
        gate(
            z["invalid_rows"] == z["invalid_sst_rows"] == 0 and (z["minimum_K"] or 0.0) > 0.0,
            label + "_positive_finite_state",
        )
    gain = temps[1][0] - reference["probes"][1][0]
    gate(gain > 0.0, "row_one_apex_warming")
    changes = {}
    need(healthy.keys() == reference["healthy"].keys(), "missing original healthy blade location")
    for node, q in healthy.items():
        changes[node] = {}
        for k, initial in reference["healthy"][node].items():
            deviation = abs(q[k] - initial) / max(abs(initial), 1e-30)
            changes[node][k] = deviation
            gate(deviation <= 0.002, "healthy_" + node + "_" + k)

    need(planes.keys() == set(ZONES[0] + ZONES[1]), "incomplete native station coverage")
    f = {k: v["relative"] for k, v in planes.items()}
    for k, v in f.items():
        gate(math.isfinite(v) and v > 0.0, "positive_plane_" + k)
    inlet = f["inlet"]
    valid_inlet = math.isfinite(inlet) and inlet > 0.0
    b = {
        "rotor": f["mixout1"] - f["inlet"] - f["hub_leak1"],
        "mixing": f["mixin2"] - f["mixout1"],
        "stator": f["outlet"] - f["mixin2"],
        "stage": f["outlet"] - f["inlet"] - f["hub_leak1"],
    }
    balances = {k: v / inlet if valid_inlet else None for k, v in b.items()}
    for k, value in balances.items():
        gate(value is not None and abs(value) <= 0.004, "absolute_balance_" + k)
    row = histories_["run.csv"][-1]
    station_errors = {
        k: (planes[k]["absolute"] - factor * row[variable]) / inlet if valid_inlet else None
        for k, (variable, factor) in STATIONS.items()
    }
    for k, value in station_errors.items():
        gate(value is not None and abs(value) <= 0.002, "station_history_agreement_" + k)
    station_changes = {k: v - reference["signed_stations"][k] for k, v in f.items()}
    balance_changes = {k: v - reference["signed_balances_kg_s"][k] for k, v in b.items()}
    history_changes = {
        k: [
            current[var] * factor - old
            for current, old in zip(histories_["run.csv"], reference["station_native_history_kg_s"][k], strict=True)
        ]
        for k, (var, factor) in STATIONS.items()
    }
    return {
        "passed": not failures,
        "failed_checks": sorted(failures),
        "probe_temperatures_K_by_update": temps,
        "row_one_AP1_gain_K": gain,
        "reference_row_one_AP1_K": reference["probes"][1][0],
        "terminal_zones": zones,
        "healthy_relative_differences": changes,
        "signed_planes_kg_s": planes,
        "fixed_increment_AP1_diagnostic_K": reference["fixed_increment_AP1_diagnostic_K"],
        "signed_plane_changes_from_stock_kg_s": station_changes,
        "signed_balance_changes_from_stock_kg_s": balance_changes,
        "whole_annulus_history_changes_from_stock_kg_s": history_changes,
        "signed_balance_fractions": balances,
        "signed_plane_minus_native_history_fractions": station_errors,
        "scope": "five updates on the registered coarse peak warm start",
        "full_release_assessed": False,
    }


def json_numbers(value):
    # A verified nonfinite station or healthy state is a physical failure. Keep
    # the other evidence reportable in strict JSON.
    if isinstance(value, dict):
        return {k: json_numbers(v) for k, v in value.items()}
    if isinstance(value, list):
        return [json_numbers(v) for v in value]
    if isinstance(value, float) and not math.isfinite(value):
        return None
    return value


def verify(path, pin):
    packet = read_json(checked(path, pin))
    need(
        packet.keys() == {"directory", "role", "registration", "elf_sha256", "input_sha256", "evidence_sha256"},
        "incomplete five-update candidate packet",
    )
    reference = read_json(checked(HERE / "reference.json", REFERENCE))
    run = path.parent / packet["directory"]
    native, outputs = native_evidence(run, packet, reference)
    result = compare(reference["stock"], native, *measure(run / "case", outputs))
    window = original_probe_window(reference)
    stock_law = packet["registration"] == reference["registration"] and packet["role"] in ("stock", "off")
    with (run / "case/history_0.csv").open(newline="") as stream:
        result["accepted_probe_guard"] = probe_guard(
            stream,
            incoming=window["incoming_probes"],
            verified_ids=True,
            stock_wall_velocity=window["wall_velocity_m_s"] if stock_law else None,
        )
    result.update(registration=packet["registration"], role=packet["role"], elf_sha256=packet["elf_sha256"],
                  native_output_sha256=outputs)
    return json_numbers(result)


if __name__ == "__main__":
    ap = argparse.ArgumentParser(description=__doc__)
    source = ap.add_mutually_exclusive_group(required=True)
    source.add_argument("--packet", type=Path, help="Verify the full paired native return.")
    source.add_argument(
        "--original-probes", action="store_true", help="Replay the bundled original stock probe window."
    )
    source.add_argument("--probe-history", type=Path, help="Screen the accepted rows in a rotor history prefix.")
    ap.add_argument("--packet-sha256")
    args = ap.parse_args()
    if (args.packet is not None) != (args.packet_sha256 is not None):
        ap.error("--packet and --packet-sha256 are required together")
    try:
        if args.packet is not None:
            report = verify(args.packet, args.packet_sha256)
        elif args.original_probes:
            window = original_probe_window(read_json(checked(HERE / "reference.json", REFERENCE)))
            report = probe_guard(
                io.StringIO(window["history_csv"]),
                incoming=window["incoming_probes"],
                stock_wall_velocity=window["wall_velocity_m_s"],
                verified_ids=True,
            )
        else:
            with args.probe_history.open(newline="") as stream:
                report = probe_guard(stream)
    except (
        OSError,
        ValueError,
        IndexError,
        KeyError,
        TypeError,
        StopIteration,
        csv.Error,
        struct.error,
        OverflowError,
    ) as e:
        print(json.dumps({"status": "unavailable", "reason": str(e)}, sort_keys=True))
        raise SystemExit(2)
    print(json.dumps(json_numbers(report), indent=2, sort_keys=True, allow_nan=False))
    if report.get("status") == "unavailable":
        raise SystemExit(2)
    raise SystemExit(0 if (report["passed"] if args.packet else report["status"] == "pass") else 1)
