"""Check a coarse Stage 35 pressure correction against the matched native 100 kPa stock run."""

import argparse
import csv
import hashlib
import io
import json
import math
from pathlib import Path
import sys
from zipfile import BadZipFile, ZipFile

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE))
from stage35_pressure_window import check

FIXTURE = HERE / "public-stage35-coarse-pressure-pair.zip"
FIXTURE_SHA = "e5431c1714ecbfe349ab1be8ecda071dcd237d634978b501b77b6e3ce5b55433"
ROWS = 201
FLOWS = ("MassFlowIn_1[1]", "MassFlowOut_2[1]")
PRESSURE = "PressureOut_2[1]"


def need(condition, message):
    if not condition:
        raise ValueError(message)


def digest(raw):
    return hashlib.sha256(raw).hexdigest()


def receipt(read, verified_sha):
    """Read one closed occurrence in the paired-201 collector's native return layout."""

    def bound(name, pin, *, data=False):
        raw = read(name)
        need(digest(raw) == pin, f"{name} differs from the supplied receipt")
        return raw if data else json.loads(raw)

    verified = bound("verified.json", verified_sha)
    issue_sha = verified["issue_sha256"]
    issue = bound("issue.json", issue_sha)
    dispatched = bound("dispatch.json", verified["dispatch_sha256"])
    host = bound("host-exit.json", verified["host_exit_sha256"])
    guest_sha = verified["guest_return_sha256"]
    guest = bound("capture/guest-return.json", guest_sha)
    ranks = bound("capture/rank-census.json", guest["rank_census_sha256"])
    raw = bound("capture/run.csv", guest["small"]["run.csv"], data=True)
    elf = issue["guest"]["binary_sha256"]
    need(
        host["guest_return_sha256"] == guest_sha
        and host["code"] == guest["native_code"] == ranks["observer_exit"] == 0
        and host["stop"] is None,
        "An arm did not complete its native run",
    )
    need(
        elf == guest["solver_sha256"] == ranks["elf_sha256"]
        and issue_sha == guest["issue_sha256"] == ranks["issue_sha256"] == dispatched["args"][-1]
        and issue["name"] in dispatched["args"]
        and issue["rows"] == ROWS,
        "Mismatched issue, solver, or run length",
    )
    census = ranks["sample"]
    processes = census["current"]
    deltas = census["delta_ticks"]
    need(
        set(processes) == set(census["previous"]) == set(deltas) == {str(i) for i in range(8)}
        and len({p["pid"] for p in processes.values()}) == 8,
        "Expected eight distinct ranks",
    )
    for rank, now in processes.items():
        prior = census["previous"][rank]
        need(
            prior["pid"] == now["pid"] and now["ticks"] - prior["ticks"] == deltas[rank] > 0, "Incomplete rank activity"
        )
    need(issue["role"] == "original" and issue["campaign"] in ("base", "area"), "Unexpected collection mode")
    mode = [v for v in dispatched["args"] if v.startswith("OPENGRID_STAGE35_RING_MODE=")]
    need(
        mode == (["OPENGRID_STAGE35_RING_MODE=area"] if issue["campaign"] == "area" else []),
        "Dispatched mode differs from the native collection mode",
    )
    return {
        "scope": {
            "inputs": issue["guest"]["inputs"],
            "runtime_image": dispatched["image"],
            "collector_sha256": issue["guest"]["program_sha256"],
            "original_shell": issue["guest"]["original_shell"],
            "restart_sizes": issue["guest"]["volume_bytes"],
        },
        "issue_sha256": issue_sha,
        "occurrence": issue["name"],
        "boot_id": ranks["boot_id"],
        "solver_sha256": elf,
        "engineering_mode": issue["campaign"],
        "native_history_sha256": digest(raw),
        "host_wall_seconds": host["wall_s"],
    }, raw


def measurements(raw):
    need(raw.endswith(b"\n"), "Truncated native history")
    text = raw.decode("ascii")
    reader = csv.reader(io.StringIO(text), skipinitialspace=True)
    header = [s.strip() for s in next(reader, [])]
    need(
        len(set(header)) == len(header) and all(n in header for n in (*FLOWS, PRESSURE, "Outer_Iter")),
        "Missing or duplicate native columns",
    )
    columns = [header.index(n) for n in (*FLOWS, PRESSURE)]
    selected = []
    for row in reader:
        need(len(row) == len(header), "Incomplete native row")
        values = [float(row[i]) for i in columns]
        need(all(math.isfinite(v) for v in values) and values[-1] > 0, "Nonfinite flows or invalid pressure")
        selected.append(values)
    need(len(selected) == ROWS, "Expected all 201 native rows")
    pressure = check(io.StringIO(text), first=0, count=ROWS)
    p = [v[-1] for v in selected]
    pressure.update(
        misses=len(pressure["out_of_band"]),
        worst_outer=max(range(ROWS), key=lambda i: abs(p[i] - pressure["target_Pa"])),
        mean_absolute_error_Pa=math.fsum(abs(v - pressure["target_Pa"]) for v in p) / ROWS,
        final_pressure_Pa=p[-1],
        positive_inlet_and_outlet=all(min(v[:2]) > 0 for v in selected),
    )
    return pressure, selected


def compare(stock, candidate, show_readings=False):
    (s, sraw), (c, craw) = stock, candidate
    need(
        s["scope"] == c["scope"], "Restart volumes, centered 100 kPa decks, mesh, runtime or collection settings differ"
    )
    need(
        s["issue_sha256"] != c["issue_sha256"] and s["occurrence"] != c["occurrence"],
        "The stock and candidate must be independent occurrences",
    )
    baseline, srows = measurements(sraw)
    measured, crows = measurements(craw)
    need(
        baseline["positive_inlet_and_outlet"] and baseline["misses"] > 0,
        "Stock did not reproduce the pressure excursion with forward flow",
    )
    changes = {
        tag: max(abs(b[i] / a[i] - 1.0) for a, b in zip(srows, crows, strict=True)) for i, tag in enumerate(FLOWS)
    }
    arms = {}
    for name, source, result, rows in (("stock", s, baseline, srows), ("candidate", c, measured, crows)):
        arms[name] = {k: v for k, v in source.items() if k != "scope"} | result
        if show_readings:
            arms[name]["PressureOut_2[1]_Pa_outer_0_through_200"] = [v[-1] for v in rows]
    passed = (
        measured["pressure_window_passed"] and measured["positive_inlet_and_outlet"] and max(changes.values()) <= 0.01
    )
    return {
        "case": "Stage 35 coarse choke at 1803.29513 rad/s and 100000 Pa, eight local ARM64 ranks",
        "scope": "supplemental coarse pressure and paired flow check",
        "arms": arms,
        "matched_inputs": s["scope"],
        "maximum_paired_flow_change_fraction": changes,
        "paired_flow_limit_fraction": 0.01,
        "supplemental_passed": passed,
        "fine_late_window_assessed": False,
    }


def replay(candidate_dir=None, verified_sha=None, show_readings=False):
    raw = FIXTURE.read_bytes()
    need(digest(raw) == FIXTURE_SHA, "Different archived coarse pair")
    with ZipFile(io.BytesIO(raw)) as packet:

        def archived(role):
            def read(name):
                return packet.read(role + "/" + name)

            return receipt(read, digest(read("verified.json")))

        stock = archived("base")
        if candidate_dir is None:
            candidate = archived("area")
        else:
            need(verified_sha is not None, "Supply the independent SHA-256 of the new verified.json")
            candidate = receipt(lambda name: (candidate_dir / name).read_bytes(), verified_sha)
        return compare(stock, candidate, show_readings)


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument(
        "--candidate", type=Path, help="New closed paired-201 return directory, compared with the original stock."
    )
    parser.add_argument("--verified-sha256", help="Independent digest of the new return's verified.json.")
    parser.add_argument(
        "--readings", action="store_true", help="Include each arm's 201 native stator outlet pressures by outer index."
    )
    args = parser.parse_args(argv)
    if (args.candidate is None) != (args.verified_sha256 is None):
        parser.error("--candidate and --verified-sha256 must be supplied together")
    try:
        result = replay(args.candidate, args.verified_sha256, args.readings)
    except (OSError, ValueError, TypeError, KeyError, IndexError, csv.Error, BadZipFile) as exc:
        print(json.dumps({"status": "unavailable", "reason": str(exc)}))
        return 2
    print(json.dumps(result, indent=2, allow_nan=False))
    return int(not result["supplemental_passed"])


if __name__ == "__main__":
    raise SystemExit(main())
