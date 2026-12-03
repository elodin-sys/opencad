"""Replay the three rotor temperature probes in the two archived masked-hub runs."""

import argparse
import json
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))
from stage35_five_update import check


FIXTURE = Path(__file__).resolve().parent / "masked-hub-probes"
PROVENANCE = "0230bf5d23d1c99c7abf9d8cc5c5e12441960fae0ac9af3b00bcd7a48a4ef7df"
SIXTH_PROVENANCE = "843d609ffe925e76d13986d5af3003403277009bcc991531c1d3cde0ed93385e"


def observation(history, arm, native_ids):
    with check.checked(history, arm["csv_sha256"]).open(newline="") as stream:
        guard = check.probe_guard(stream, verified_ids=True)
    check.need(guard["native_point_ids"] == native_ids, "different rotor sensor identities")
    endpoint = guard["first_failure"] or guard["first_unresolved_reading"] or guard["last_healthy"]
    return {
        "status": guard["status"],
        "accepted_updates_checked": guard["accepted_rows_checked"],
        "terminal_probe_K": {site: q["T"] for site, q in endpoint["probes"].items()},
        "first_failed_update": guard["first_failure"] and guard["first_failure"]["completed_updates"],
        "failed_checks": endpoint["failed_checks"],
        "original_native_elapsed_s": arm["native_elapsed_s"],
    }


def replay(directory=FIXTURE, *, sixth=False):
    record = check.read_json(check.checked(directory / "provenance.json", PROVENANCE))
    result = {
        role: observation(directory / f"{role}.csv", arm, record["native_point_ids"])
        for role, arm in record["arms"].items()
    }
    old, new = result["original"], result["corrected"]
    reproduced = (
        old["status"] == "fail"
        and old["first_failed_update"] == 5
        and old["failed_checks"] == {"AP1": ["below_temperature_floor"]}
        and new["status"] == "pass"
        and old["accepted_updates_checked"] == new["accepted_updates_checked"] == 5
    )
    report = {"reproduced_expected_probe_pair": reproduced, "probe_history": result}
    if sixth:
        source = check.read_json(check.checked(directory / "sixth-provenance.json", SIXTH_PROVENANCE))
        check.need(source["predecessor_verified_sha256"] == record["arms"]["corrected"]["verified_return_sha256"],
                   "different five-update predecessor")
        history = directory / "corrected-sixth.csv"
        corrected = observation(history, source, record["native_point_ids"])
        lines = history.read_bytes().splitlines(keepends=True)
        check.need(len(lines) == 7 and b"".join(lines[:-1]) == (directory / "corrected.csv").read_bytes(),
                   "different five-update rotor history prefix")
        report["corrected_sixth_update"] = corrected
        report["matched_original_sixth_available"] = False
    return report


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--sixth", action="store_true", help="Also replay the separate corrected six-update run.")
    args = parser.parse_args()
    try:
        result = replay(sixth=args.sixth)
    except (OSError, ValueError) as error:
        print(json.dumps({"status": "unavailable", "reason": str(error)}))
        raise SystemExit(2)
    print(json.dumps(result, indent=2, allow_nan=False))
    matched = result["reproduced_expected_probe_pair"]
    if args.sixth:
        sixth = result["corrected_sixth_update"]
        matched = matched and sixth["status"] == "pass" and sixth["accepted_updates_checked"] == 6
    raise SystemExit(0 if matched else 1)
