"""Read the native steady-state decision for a stationary SU2 cascade."""
import argparse
import csv
import hashlib
import json
import sys
from pathlib import Path

from opencad.sim import su2


def read_run(directory):
    cfg = (directory / "run.cfg").read_text()
    isothermal, start, window, epsilon = su2.cascade_surface_criteria(cfg)
    history_path = directory / "history.csv"
    with history_path.open() as stream:
        rows = csv.reader(stream, skipinitialspace=True)
        columns = [name.strip() for name in next(rows, [])]
        if not columns or len(set(columns)) != len(columns) or any(len(row) != len(columns) for row in rows):
            raise ValueError("ambiguous or incomplete native history")
    history = su2.read_history(history_path)
    log_path = directory / "log.su2"
    if not log_path.exists():
        log_path = directory / "native.log"
    return su2.cascade_surface_report(log_path.read_text(errors="replace"), history,
                                      isothermal=isothermal, criteria=(start, window, epsilon))


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    group = parser.add_mutually_exclusive_group(required=True)
    group.add_argument("--example", choices=("cold", "adiabatic", "heated"))
    group.add_argument("--run-directory", type=Path)
    parser.add_argument("--mur235-mean-heat", metavar="HISTORY_SHA256",
                        help="also assess public MUR235 blade-mean stability on a complete native return")
    args = parser.parse_args()
    if args.mur235_mean_heat and not args.run_directory:
        parser.error("--mur235-mean-heat requires --run-directory and its full native history")
    if args.example:
        evidence = Path(__file__).with_name("public-surface-stop.json").read_bytes()
        if hashlib.sha256(evidence).hexdigest() != "5d3cc7332d514a1be3cf11d2dbd4b30abc0a9b1207cb7fe08930e7bc5ca71576":
            raise ValueError("the registered public examples changed")
        fixture = json.loads(evidence)[args.example]
        policy = fixture["criteria"]
        report = su2.cascade_surface_report(fixture["native_log_excerpt"], fixture["terminal_native_history"],
                                            isothermal=fixture["isothermal"], terminal_only=True,
                                            criteria=(policy["start_iteration"], policy["window"], policy["epsilon"]))
    else:
        report = read_run(args.run_directory)
    if args.mur235_mean_heat:
        sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
        from ls89_mean_heat import check, stability

        check.physical((args.run_directory / "run.cfg").read_text())
        report["mur235_mean_heat"] = stability.load_history(args.run_directory / "history.csv", args.mur235_mean_heat)
    print(json.dumps(report, indent=2, allow_nan=False))
    return 0 if report["passed"] else 1


if __name__ == "__main__":
    raise SystemExit(main())
