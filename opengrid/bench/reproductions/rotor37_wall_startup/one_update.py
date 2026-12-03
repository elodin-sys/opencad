"""Check both native Rotor 37 fields after one update on the stock and clearance grids."""
import argparse
import csv
import hashlib
import json
import math
import re
import struct
import sys
from pathlib import Path

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE.parent))
from rotor37_wall_startup import check as wall
from rotor37_wall_startup import periodic_receivers

STOCK_LAYOUT = {
    "mesh.su2": "50a26d7ef2db19f38a04e72e482bda72711ac616d7b16bcefe513336f80872f8",
    "points.npy": "d82571a4fab6f77b27514e8a34fedb728543034f67b012d65ae4aa73a52a0945",
    "markers.json": "35b4a883ed1219b10ffdef99fa6da603a828b83ff92b556e716b982c4cf9f628",
}
WALL_COUNTS = {"stock": 51204, "variant": 51218}
VOLUME_COUNTS = {"stock": 1848447, "variant": 1865388}
HUB_PROFILES = {
    "stock": "dc7c7f2854d6e3d2eb9430f52c790ea33763ca0fe46dac3935fb56b0f4640c65",
    "variant": "97335d4fa27e3b07f18e27597aa61975ef1753967307f619b60114516081430c",
}
ORIGINAL_REGISTRATION = "2649f71a74bf7407e9939fbbf9e972ed84e22ebbb08a8ae3495e8bd6ff5d4fd3"
ORIGINAL_ELF = "4d3dbc4a78e780eb3896a7060417b637d8555d3286b1382f2f5fd0777f87d367"
DECKS = {
    "stock": "f4201d5efa15d8afc4bd79ca8e1db4a5f56a733692214bf5f7a7d46ba33cf7a0",
    "variant": "8394e4008a3305425f44142816b74121160bc13048f0e83e5bd957c3aea1dad9",
}
PINS = re.compile(r"[0-9a-f]{64}")


def issue_inputs(directory, record, role):
    """Bind the single native update and its returned field to the independent receipt."""
    g = record["native_guest"]
    wall.need(record["admissible"] is True and ("arm" not in record or record["arm"] == role),
              "wrong arm or incomplete solver return")
    if periodic_receivers.witnessed(record):
        periodic_receivers.read_packets(directory, record, role)
    wall.need(g["ret"] == 0 and g["fault"] is None and g["all_eight_active"] is True
              and set(g["ranks"]) == set(map(str, range(8))) and PINS.fullmatch(g["elf_sha256"]),
              "missing native executable, rank or exit evidence")
    ranks = list(g["ranks"].values())
    wall.need(all(rank["ticks"] > rank["first_ticks"] for rank in ranks)
              and len({rank["pid"] for rank in ranks}) == 8, "incomplete native rank activity")
    wall.need(PINS.fullmatch(record["registration"]), "missing registered occurrence")
    out = record["outputs"]
    if record["registration"] == ORIGINAL_REGISTRATION:
        wall.need(g["elf_sha256"] == ORIGINAL_ELF, "different executable for enrolled original")
    if record["registration"] in (ORIGINAL_REGISTRATION, periodic_receivers.WITNESSED_REGISTRATION):
        wall.need(out["step.cfg"] == DECKS[role], "different deck for enrolled arm")
    deck = wall.checked(directory / "step.cfg", out["step.cfg"]).read_text()
    settings = {}
    for line in deck.splitlines():
        if "=" in line and not line.lstrip().startswith("%"):
            key, value = line.split("=", 1)
            wall.need(key.strip() not in settings, "duplicate deck setting " + key)
            settings[key.strip()] = value.strip()
    wall.need(settings.get("ITER") == "1" and settings.get("RESTART_SOL") == "YES"
              and settings.get("KIND_TURB_MODEL") == "SA" and settings.get("INLET_FILENAME") == "inlet_leak.dat"
              and re.search(r"\boutlet,\s*STATIC_PRESSURE_1D,\s*138805\.228\s*,", settings["MARKER_GILES"]),
              "expected the registered one-update warm operating condition")
    with wall.checked(directory / "history.csv", out["history.csv"]).open(newline="") as stream:
        reader = csv.reader(stream, skipinitialspace=True)
        header = [v.strip() for v in next(reader)]
        rows = list(reader)
    wall.need(len(rows) == 1 and len(rows[0]) == len(header) == len(set(header)), "expected one native history row")
    row = {k: float(v) for k, v in zip(header, rows[0], strict=True)}
    wall.need(row["Inner_Iter"] == 0 and all(map(math.isfinite, row.values()))
              and row == record["history_first_and_only"], "unmatched one-update native history")
    log = wall.checked(directory / "log.su2", out["log.su2"]).read_text()
    wall.need("Read flow solution from: initial.dat." in log and "Exit Success (SU2_CFD)" in log,
              "native solver did not complete this warm update")
    # Each grid's wall area changes the hub boundary's fallback vector; its real profile is checked by geometry.
    shared_settings = {k: v for k, v in settings.items() if k != "MARKER_INLET"}
    settings_sha256 = hashlib.sha256(json.dumps(shared_settings, sort_keys=True).encode()).hexdigest()
    return wall.checked(directory / "restart.dat", out["restart.dat"]), settings_sha256, settings.get("MARKER_PERIODIC")


def read_arm(base, input_, role, reference):
    from opencad.sim.su2_carry_walls import native_layout

    wall.need(set(input_) == {"level", "initial", "receipt", "receipt_sha256"}, "incomplete wall-step inputs")
    receipt = wall.checked(base / input_["receipt"], input_["receipt_sha256"])
    record = json.loads(receipt.read_bytes())
    terminal, settings_sha256, periodic = issue_inputs(receipt.parent / "peak", record, role)
    wall.need(record["source"] == periodic_receivers.STARTING_FIELDS[role], "wrong native initial field for arm")
    initial = wall.checked(base / input_["initial"], record["source"])
    level = base / input_["level"]
    layout_pins = STOCK_LAYOUT if role == "stock" else reference["target_sha256"]
    for name, pin in layout_pins.items():
        wall.checked(level / name, pin)
    wall.checked(level / "peak/inlet_leak.dat", HUB_PROFILES[role])
    markers = json.loads((level / "markers.json").read_bytes())
    xyz = native_layout(level, markers)
    receivers = None
    if periodic_receivers.witnessed(record):
        wall.need(periodic is not None, "missing periodic rotation from issued deck")
        receivers = periodic_receivers.verify_geometry(record["matrix_per_rank"], xyz, markers, periodic,
                                                      record["independently_verified_seams"])
    states = {}
    for name, path in (("initial", initial), ("after_one_update", terminal)):
        values = wall.volume(path, points=VOLUME_COUNTS[role])
        result = wall.assess(values, xyz, markers, reference, full=(role == "variant"))
        wall.need(result["wall_points"] == WALL_COUNTS[role], "incomplete native wall coverage")
        moving = [g for g in result["wall_groups"] if wall.STATIONARY.isdisjoint(g["markers"])]
        valid_errors = [v["max_fluid_error_m_s"] for v in moving if v["max_fluid_error_m_s"] is not None]
        states[name] = {"passed": result["passed"], "wall_points": result["wall_points"],
                        "failed_points": result["failed_wall_points"],
                        "stationary_open_failures": result["failed_stationary_open_points"],
                        "max_moving_error_m_s": max(valid_errors, default=None),
                        "field_health": result["field_health"], "wall_groups": result["wall_groups"]}
    return {"registration": record["registration"], "elf_sha256": record["native_guest"]["elf_sha256"],
            "shared_settings_sha256": settings_sha256, "verified_coupled_receivers": receivers,
            "seed_sha256": record["source"], "terminal_sha256": record["outputs"]["restart.dat"], "states": states}


def compare(path, pin):
    plan = json.loads(wall.checked(path, pin).read_bytes())
    wall.need(isinstance(plan, dict) and plan.keys() == {"stock", "variant"}, "both one-update arms are required")
    ref = json.loads(wall.checked(HERE / "reference.json", wall.REFERENCE).read_bytes())
    arms = {role: read_arm(path.parent, plan[role], role, ref) for role in ("stock", "variant")}
    for key in ("registration", "elf_sha256", "shared_settings_sha256"):
        wall.need(arms["stock"][key] == arms["variant"][key], "different one-update comparison " + key)
    return {"passed": all(s["passed"] for a in arms.values() for s in a["states"].values()),
            "scope": "stock and clearance wall velocities before and after one warm update", "arms": arms}


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--pair", required=True, type=Path)
    parser.add_argument("--pair-sha256", required=True)
    args = parser.parse_args()
    try:
        report = compare(args.pair, args.pair_sha256)
    except (OSError, ValueError, TypeError, KeyError, ImportError, IndexError, StopIteration, struct.error) as exc:
        print(json.dumps({"status": "unavailable", "reason": str(exc)}))
        raise SystemExit(2)
    print(json.dumps(report, indent=2, allow_nan=False))
    raise SystemExit(0 if report["passed"] else 1)

