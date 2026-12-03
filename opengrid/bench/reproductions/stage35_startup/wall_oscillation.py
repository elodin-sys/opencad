"""Replay or compare the five measured fine Stage 35 wall-temperature traces from U201 to U222."""

import argparse
import csv
import hashlib
import io
import json
import math
from pathlib import Path
import re
from statistics import mean
import sys
from zipfile import BadZipFile, ZipFile

HERE = Path(__file__).resolve().parent
REFERENCE_SHA = "cca63dd25a268424fb5e6fc9e511af412ca6f983632708eec266deb7b2dd5424"
PACKET_SHA = "faaf887ea2ad3f1975b27ead94d553bdac96012a19793e0f99a8264a49526da2"
MEMBERS = ("history_0.csv", "native.log", "observation.json")
COUNTERS = ["Time_Iter", "Outer_Iter", "Inner_Iter"]
RESIDUALS = [f"rms[{name}]" for name in ("Rho", "RhoU", "RhoV", "RhoW", "RhoE", "k", "w")]
PROBE = re.compile(r"^Probe (\w+) is using global point (\d+), distance from target location is (\S+)\s*$", re.M)
FLOOR_K = 100.0


def require(condition, message):
    if not condition:
        raise ValueError(message)


def signed_file(path, expected):
    raw = path.read_bytes()
    require(hashlib.sha256(raw).hexdigest() == expected, f"Changed baseline file {path.name}")
    return raw


def checked_mapping(pairs):
    data = dict(pairs)
    require(len(data) == len(pairs), "Duplicate observation key")
    return data


def thermal_zones(censuses, zones):
    require(len(censuses) == len(zones) == 2, "Expected both terminal zone populations")
    result = []
    for census, zone in zip(censuses, zones):
        count, invalid, below = (census[key] for key in ("points", "invalid_rows", "below_floor"))
        require(
            all(type(v) is int for v in (count, invalid, below))
            and count == zone["points"]
            and 0 <= invalid <= count
            and 0 <= below <= count - invalid,
            "Malformed terminal zone population",
        )
        minimum, gid = census["minimum_K"], census["minimum_native_id"]
        if invalid == count:
            require(minimum is None and gid is None, "All-invalid zone has a claimed minimum")
        else:
            require(
                type(minimum) in (int, float)
                and math.isfinite(minimum)
                and type(gid) is int
                and 0 <= gid < count
                and (minimum < FLOOR_K) == (below > 0),
                "Inconsistent whole-zone thermal minimum",
            )
        result.append(
            {"zone": zone["number"], "points": count, "below_100K": below, "invalid": invalid, "minimum_K": minimum}
        )
    return result


def phase(initial, values):
    # Odd updates U203..221 each have two even neighbours, cancelling a linear drift in the contrast.
    odd = values[1::2]
    even_neighbors = [(a + b) / 2 for a, b in zip(values[0:-1:2], values[2::2])]
    contrast = [a - b for a, b in zip(odd, even_neighbors)]
    midpoints = [(a + b) / 2 for a, b in zip(odd, even_neighbors)]
    changes = [b - a for a, b in zip(values, values[1:])]
    series = [initial, *values]
    return {
        "mean_odd_minus_even_K": mean(contrast),
        "mean_absolute_odd_even_gap_K": mean(abs(v) for v in contrast),
        "mean_signed_gap_pct_of_midpoint": mean(100 * d / m for d, m in zip(contrast, midpoints))
        if all(midpoints)
        else None,
        "native_reversals_out_of_19": sum((a > 0 > b) or (a < 0 < b) for a, b in zip(changes, changes[1:])),
        "odd_U201_to_U221_K": values[-2] - initial,
        "even_U202_to_U222_K": values[-1] - values[0],
        "opposite_phase_U201_to_U222_K": values[-1] - initial,
        "U201_K": initial,
        "U222_K": values[-1],
        "minimum_observed_K": min(series),
        "first_observed_below_100K": next((201 + i for i, v in enumerate(series) if v < FLOOR_K), None),
    }


def analyze(files, spec):
    report = json.loads(files["observation.json"], object_pairs_hook=checked_mapping)
    sites = spec["sites"]
    expected = {k: v for k, v in spec["input_sha256"].items() if not k.endswith(".cfg")}
    for zone in spec["zones"]:
        expected[f"window/initial_{zone['number']}.dat"] = zone["U201_sha256"]
    require(report["verified_entering_inputs"] == expected, "Different U201 mesh, native donors or boundary profiles")
    require(
        report["observation"] == "complete"
        and report["native_exit_code"] == 0
        and report["native_success_marker"] is True
        and report["completed_rows"] == dict.fromkeys(("run.csv", "history_0.csv", "history_1.csv"), 21)
        and report["issues"] == [],
        "Incomplete native observation",
    )
    require(
        report["scheduled_U201_grid_speed_rad_s"] == 200 * 1803.29513 / 3000
        and report["scheduled_U222_grid_speed_rad_s"] == 220 * 1803.29513 / 3000,
        "Different restart phase",
    )
    require(
        set(report["sites"]) == set(sites) and report["sites_at_zero_distance"] == dict.fromkeys(sites, True),
        "Different temperature sites",
    )
    log = files["native.log"].decode("utf-8")
    hits = PROBE.findall(log)
    require(
        "Exit Success (SU2_CFD)" in log
        and len(hits) == len(sites)
        and {k for k, _, _ in hits} == set(sites)
        and all(int(gid) == sites[k]["gid"] and float(d) == 0 for k, gid, d in hits),
        "Unverified native probe IDs or exit",
    )
    raw = files["history_0.csv"]
    require(raw.endswith((b"\r", b"\n")), "Incomplete trailing native CSV row")
    reader = csv.reader(io.StringIO(raw.decode("ascii")), skipinitialspace=True)
    header = COUNTERS + RESIDUALS + list(sites)
    require([k.strip() for k in next(reader, [])] == header, "Missing or reordered native columns")
    traces = {k: [] for k in sites}
    for i, row in enumerate(reader):
        require(i < 21 and len(row) == len(header), "Extra or malformed history row")
        data = list(map(float, row))
        require(all(map(math.isfinite, data)) and data[:3] == [0, i, 0], "Nonfinite or misordered native update")
        for name, v in zip(sites, data[len(COUNTERS) + len(RESIDUALS) :]):
            traces[name].append(v)
    zones = thermal_zones(report["terminal_whole_zones"], spec["zones"])
    selected_endpoint = []
    result = {}
    for name, site in sites.items():
        record = report["sites"][name]
        trace = traces[name]
        require(
            len(trace) == 21 and record["history_K"] == trace and record["U201_K"] == site["U201_K"],
            "Different history or warm starting row at " + name,
        )
        require(
            math.isclose(
                record["terminal_grid_speed_rad_s"],
                report["scheduled_U222_grid_speed_rad_s"],
                rel_tol=1e-12,
                abs_tol=1e-9,
            ),
            "Terminal field has a different rotor phase at " + name,
        )
        endpoint = record["terminal_conserved_K"]
        require(
            type(endpoint) in (int, float) and math.isfinite(endpoint),
            "Invalid terminal conserved temperature at " + name,
        )
        selected_endpoint.append(endpoint)
        result[name] = phase(site["U201_K"], trace)
    rotor = zones[0]
    require(
        rotor["minimum_K"] is not None
        and rotor["minimum_K"] <= min(selected_endpoint) + 1e-8
        and rotor["below_100K"] >= sum(v < FLOOR_K for v in selected_endpoint),
        "Rotor population contradicts the five terminal conserved wall rows",
    )
    return {"sites": result, "terminal_whole_zones": zones}


def run(candidate=None):
    spec = json.loads(signed_file(HERE / "reference.json", REFERENCE_SHA))
    with ZipFile(io.BytesIO(signed_file(HERE / "warm21-native.zip", PACKET_SHA))) as z:
        require(sorted(z.namelist()) == sorted(MEMBERS), "Wrong native packet roster")
        baseline = analyze({n: z.read(n) for n in MEMBERS}, spec)
    out = {"baseline": baseline}
    if candidate:
        cand = analyze({n: (candidate / n).read_bytes() for n in MEMBERS}, spec)
        out["candidate"] = cand
        keys = ("mean_absolute_odd_even_gap_K", "mean_odd_minus_even_K", "odd_U201_to_U221_K", "even_U202_to_U222_K")
        out["candidate_minus_baseline_K"] = {
            n: {k: cand["sites"][n][k] - baseline["sites"][n][k] for k in keys} for n in spec["sites"]
        }
    return out


def display(out):
    for name in ("baseline", "candidate"):
        if name not in out:
            continue
        print(
            f"{name}    mean odd−even (K)    odd drift (K)    even drift (K)    reversals/19    minimum (K)    first <100 K"
        )
        for site, s in out[name]["sites"].items():
            first = s["first_observed_below_100K"]
            print(
                f"{site:10} {s['mean_odd_minus_even_K']:15.2f} {s['odd_U201_to_U221_K']:16.2f} {s['even_U202_to_U222_K']:17.2f} "
                f"{s['native_reversals_out_of_19']:15d} {s['minimum_observed_K']:14.2f}    {first if first is not None else 'none'}"
            )
        for z in out[name]["terminal_whole_zones"]:
            print(
                f"  U222 zone {z['zone']}    minimum {z['minimum_K']} K    {z['below_100K']} of {z['points']} below 100 K    {z['invalid']} invalid"
            )
    if "candidate_minus_baseline_K" in out:
        print("Change in mean absolute odd/even gap, candidate minus baseline (K)")
        print(
            "    ".join(
                f"{name} {v['mean_absolute_odd_even_gap_K']:+.2f}"
                for name, v in out["candidate_minus_baseline_K"].items()
            )
        )


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument(
        "--candidate",
        type=Path,
        help="Directory with native.log, history_0.csv and the startup collector's observation.json",
    )
    parser.add_argument("--json", action="store_true")
    args = parser.parse_args()
    try:
        result = run(args.candidate)
        if args.json:
            print(json.dumps(result, indent=2, allow_nan=False))
        else:
            display(result)
    except (OSError, ValueError, TypeError, KeyError, IndexError, OverflowError, csv.Error, BadZipFile) as error:
        print(f"Invalid wall-temperature data: {error}", file=sys.stderr)
        sys.exit(2)
