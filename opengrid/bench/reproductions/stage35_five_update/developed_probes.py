"""Stop on the first measured cold blade point in a developed Stage 35 rotor history."""
import argparse
import csv
import io
import json
import re
import sys
from pathlib import Path
from zipfile import BadZipFile, ZipFile

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE.parent))
from stage35_five_update import developed_restart
from stage35_five_update import fixed_site_thermal
from stage35_five_update.fixed_site_thermal import VARIABLES, temperatures
from stage35_five_update.measure import need

PROBE = re.compile(r"(W\d+_[RUVWTKO])\s*:\s*Probe\{([^}]+)\}\[([^\]]+)\]")


def verify_deck(deck, monitors):
    lines = [line for line in deck.splitlines()
             if line.partition("%")[0].partition("=")[0].strip() == "CUSTOM_OUTPUTS"]
    need(len(lines) == 1, "Missing or duplicate CUSTOM_OUTPUTS setting")
    definitions = {}
    for name, quantity, xyz in PROBE.findall(lines[0].partition("%")[0]):
        need(name not in definitions, "Repeated developed blade probe")
        definitions[name] = (quantity, tuple(float(v) for v in xyz.split(",")))
    expected = {f"{point['prefix']}_{suffix}": (quantity, tuple(point["xyz_m"]))
                for point in monitors.values() for suffix, quantity in VARIABLES.items()}
    need(all(definitions.get(name) == definition for name, definition in expected.items()), "Probe quantity or physical location differs from the selected mesh")


def screen(stream, deck, native_log, sampler, *, minimum_updates=1):
    need(minimum_updates >= 1, "Expected at least one requested update")
    monitors = sampler["native_vertex_outputs"]
    verify_deck(deck, monitors)
    expected = {f"{point['prefix']}_{key}" for point in monitors.values() for key in VARIABLES}
    assignments = [m.group(0) for m in fixed_site_thermal.PROBE.finditer(native_log) if m.group(1) in expected]
    fixed_site_thermal.verify_log("\n".join(assignments), monitors)
    reader = csv.reader(stream, skipinitialspace=True)
    header = [name.strip() for name in next(reader, ())]
    need(len(set(header)) == len(header) and expected | {"Outer_Iter"} <= set(header), "Missing or duplicate column")
    count = 0
    minimum = None
    for count, values in enumerate(reader, 1):
        need(len(values) == len(header), "Incomplete native history row")
        row = dict(zip(header, values, strict=True))
        need(int(row["Outer_Iter"]) == count - 1, "Reordered native update")
        fixed, direct = temperatures(row, monitors, sampler["receivers"])
        for point in monitors.values():
            prefix = point["prefix"]
            need(float(row[prefix + "_K"]) >= 0 and float(row[prefix + "_O"]) > 0, "Invalid measured turbulent state")
        readings = ([("native_vertex", str(gid), value) for gid, value in direct.items()] +
                    [("original_physical_location", site, pair[0]) for site, pair in fixed.items()])
        least = min(value for _, _, value in readings)
        minimum = least if minimum is None else min(minimum, least)
        cold = [{"kind": kind, "id": gid, "temperature_K": value} for kind, gid, value in readings
                if value < developed_restart.FLOOR_K]
        if cold:
            return {"status": "cold", "updates_checked": count, "first_cold_update": count,
                    "minimum_observed_K": minimum, "cold_sites_on_this_update": cold}
    need(count > 0, "No native history rows")
    status = "warm_at_observed_sites" if count >= minimum_updates else "incomplete"
    return {"status": status, "updates_checked": count, "first_cold_update": None,
            "minimum_observed_K": minimum, "cold_sites_on_this_update": []}


def read(history, deck, log, arm, *, minimum_updates=1):
    packet = developed_restart.PACKET.read_bytes()
    need(developed_restart.digest(packet) == developed_restart.PACKET_SHA256, "Changed reference geometry packet")
    with ZipFile(io.BytesIO(packet)) as archive:
        sampler = json.loads(archive.read(f"{arm}/sampling.json"))
    with history.open(newline="") as stream:
        result = screen(stream, deck.read_text(), log.read_text(), sampler, minimum_updates=minimum_updates)
    return {"mesh": arm, "scope": "Temperature at the measured blade vertices and six original physical locations only.",
            "whole_field_assessed": False, "release_assessed": False, "minimum_updates": minimum_updates, **result}


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--arm", choices=("stock", "relocated"), required=True)
    parser.add_argument("--history", type=Path, required=True, help="Native rotor history or its prefix starting at update one.")
    parser.add_argument("--rotor-deck", type=Path, required=True, help="Issued rotor configuration with probe definitions.")
    parser.add_argument("--native-log", type=Path, required=True, help="SU2 log containing the native probe assignments.")
    parser.add_argument("--minimum-updates", type=int, default=1,
                        help="Require this many warm updates for a successful probe screen. A cold point fails immediately.")
    args = parser.parse_args()
    try:
        result = read(args.history, args.rotor_deck, args.native_log, args.arm, minimum_updates=args.minimum_updates)
    except (OSError, ValueError, TypeError, KeyError, OverflowError, BadZipFile, csv.Error) as exc:
        print(json.dumps({"status": "unavailable", "reason": str(exc)}))
        sys.exit(2)
    print(json.dumps(result, indent=2, allow_nan=False))
    sys.exit({"warm_at_observed_sites": 0, "cold": 1, "incomplete": 2}[result["status"]])
