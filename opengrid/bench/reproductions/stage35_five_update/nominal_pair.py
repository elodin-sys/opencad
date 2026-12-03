"""Replay the nominal-inlet five-update Stage 35 repair and its flow controls."""

import argparse
import io
import json
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))
from stage35_five_update import check

FIXTURE = Path(__file__).resolve().parent / "nominal-fan"
MEASUREMENTS_SHA256 = "611fde344e1a6262efc77e09e3d6f950a26ac882f149c0fb5be9ac604fde1bbe"
STRIP_FIXTURE = FIXTURE.with_name("nominal-strip")
STRIP_SHA256 = "8b6d11b735039d05920bba9215a0c37b1c6d2cd04d23389ba2c8cb3593890202"


def replay(directory=FIXTURE, *, measurements_sha256=MEASUREMENTS_SHA256):
    measured = check.read_json(check.checked(directory / "measurements.json", measurements_sha256))
    reference = check.read_json(check.checked(check.HERE / "reference.json", check.REFERENCE))
    window = check.original_probe_window(reference)
    check.need(
        measured["original_history_sha256"] == reference["stock"]["seven_returns"]["history_0.csv"],
        "different original five-update nominal control",
    )
    original = check.probe_guard(io.StringIO(window["history_csv"]), verified_ids=True)
    check.need(set(measured["histories"]) == set(check.HISTORIES), "incomplete nominal return")
    for name in check.HISTORIES:
        check.checked(directory / name, measured["histories"][name])
    with (directory / "history_0.csv").open(newline="") as stream:
        candidate = check.probe_guard(stream, verified_ids=True)
    check.need(
        original["native_point_ids"] == candidate["native_point_ids"] == measured["native_point_ids"],
        "unmatched nominal rotor probes",
    )
    zones = measured["terminal_zones"]
    for number, zone in enumerate(zones):
        check.need(
            zone["sha256"] == measured["terminal_field_sha256"][f"restart_{number}.dat"],
            "unmatched terminal field reduction",
        )
    comparison = check.compare(
        reference["stock"],
        check.histories(directory),
        zones,
        measured["signed_planes"],
        measured["probe_samples"],
        measured["healthy"],
    )
    thermal = candidate["status"] == "pass" and all(
        zone["below_floor"] == zone["invalid_rows"] == zone["invalid_sst_rows"] == 0 for zone in zones
    )
    failed = original["first_failure"]
    check.need(failed is not None and failed["completed_updates"] == 5, "missing original thermal failure")
    return {
        "original_first_failed_update": failed["completed_updates"],
        "original_tip_K": failed["probes"]["AP1"]["T"],
        "candidate_final_tip_K": comparison["probe_temperatures_K_by_update"][-1],
        "candidate_full_zone_minima_K": [z["minimum_K"] for z in zones],
        "candidate_thermal_pass": thermal,
        "candidate_signed_mass_imbalance_pct": {
            station: 100 * value for station, value in comparison["signed_balance_fractions"].items()
        },
        "mass_limit_pct": 0.4,
        "candidate_five_update_pass": comparison["passed"],
        "failed_checks": comparison["failed_checks"],
        "native_wall_seconds": {
            "original": measured["original_elapsed_s"],
            "candidate": measured["candidate_elapsed_s"],
        },
        "scope": "Five accepted coarse-grid updates at the original inlet. Full-field minima and station integrals are archived reductions.",
    }


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    inputs = parser.add_mutually_exclusive_group()
    inputs.add_argument("--mesh", choices=("exterior-fan", "closed-strip"))
    inputs.add_argument("--startup-comparison", action="store_true", help="compare matched five-update startup schedules on the same two-ring mesh")
    inputs.add_argument("--through-twelve", action="store_true", help="replay the twelve-update two-ring mesh and the original eight-update control")
    parser.add_argument("--candidate", type=Path, help="five-update measurements directory, or a native candidate manifest with --through-twelve")
    parser.add_argument("--measurements-sha256", help="independently recorded digest of the candidate measurements or manifest")
    args = parser.parse_args()
    if args.candidate and (args.mesh or args.startup_comparison):
        parser.error("--candidate is incompatible with --mesh or --startup-comparison")
    if bool(args.candidate) != bool(args.measurements_sha256):
        parser.error("--candidate and --measurements-sha256 must be supplied together")
    try:
        if args.through_twelve and args.candidate:
            from stage35_five_update import two_ring_candidate
            result = two_ring_candidate.verify(args.candidate, args.measurements_sha256)
        elif args.through_twelve:
            from stage35_five_update import two_ring_twelve
            result = two_ring_twelve.replay()
        elif args.startup_comparison:
            from stage35_five_update import startup_schedules
            result = startup_schedules.compare()
        elif args.candidate:
            result = replay(args.candidate, measurements_sha256=args.measurements_sha256)
        elif args.mesh == "closed-strip":
            result = replay(STRIP_FIXTURE, measurements_sha256=STRIP_SHA256)
        else:
            result = replay()
    except (ValueError, OSError, KeyError, TypeError, IndexError) as error:
        print(json.dumps({"status": "unavailable", "reason": str(error)}))
        raise SystemExit(2)
    print(json.dumps(result, allow_nan=False, indent=2))
    passed = result["candidate_twelve_update_pass" if args.through_twelve else "candidate_five_update_pass"]
    raise SystemExit(2 if passed is None else (0 if passed else 1))
