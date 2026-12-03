"""Apply the Stage 35 checkpoint temperature screen to two losslessly retained native fields."""

import argparse
import json
import struct
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))
from stage35_five_update import check, fixed_site_custody, measure
from stage35_thermal import BASE_FIELDS, FLOOR_K, GRID_VELOCITY


def assess(exit_file, exit_pin, output_pins):
    check.need(exit_file.name == "exit.json", "Expected the native exit.json receipt")
    run = exit_file.parent
    end = check.read_json(check.checked(exit_file, exit_pin))
    issue = check.read_json(check.checked(run / "issue.json", end["issue_sha256"]))
    custody = check.read_json(check.checked(run / "custody.json", end["custody_sha256"]))
    guest = check.read_json(check.checked(run / "guest-receipt.json", custody["original_guest_receipt_sha256"]))
    check.need(guest["exit"] == 0 and guest["stop"] is None, "The guest did not complete the native return")
    zones = {}
    for i, (zone, fields, pin) in enumerate(zip(
            ("rotor", "stator"), (BASE_FIELDS + GRID_VELOCITY, BASE_FIELDS), output_pins, strict=True)):
        name = f"initial_{i}.dat"
        donor = check.checked(run / "case" / name, issue["inputs"][name])
        with donor.open("rb") as stream:
            _, _, points, _, _ = struct.unpack("<5i", stream.read(20))
        check.need(points > 0, "Empty native restart reference")
        initial = measure.native(donor, fields, points)
        census = {}
        fixed_site_custody.read_rows(run, pin, donor, initial, [], zone=i, thermal=census)
        zones[zone] = census

    passed = all(z["invalid_rows"] == z["below_floor"] == 0 for z in zones.values())
    return {"status": "pass" if passed else "fail", "screen": "Stage 35 SST checkpoint temperature",
            "floor_K": FLOOR_K, "release_assessed": False, "new_solver_steps": 0,
            "native_return_sha256": exit_pin, "issue_sha256": end["issue_sha256"], **zones}


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--native-return", required=True, type=Path, help="Completed two-zone exit.json")
    parser.add_argument("--return-sha256", required=True)
    parser.add_argument("--sha256", nargs=2, required=True, metavar=("ROTOR_SHA", "STATOR_SHA"))
    args = parser.parse_args()
    try:
        result = assess(args.native_return, args.return_sha256, args.sha256)
    except (OSError, ValueError, KeyError, TypeError, struct.error) as exc:
        print(json.dumps({"status": "input_error", "detail": str(exc), "release_assessed": False}))
        return 2
    print(json.dumps(result, indent=2, allow_nan=False))
    return 0 if result["status"] == "pass" else 1


if __name__ == "__main__":
    sys.exit(main())
