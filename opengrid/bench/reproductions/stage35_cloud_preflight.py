"""Screen the actual first native inputs of a prepared ordinary Stage 35 job before fiscal admission.

Use --prepared INPUT_RECEIPT --prepared-sha256 COORDINATOR_PIN. A middle/fine near-stall
start needs its --predecessor descriptor from the accepted same-grid peak. Returns 0 when the
intake clears, 1 for a thermal failure, 2 for unidentified/inconsistent evidence.
"""

import argparse
import hashlib
import json
import runpy
import sys
from pathlib import Path

HERE = Path(__file__).resolve().parent
# The historical receiver temporarily scopes sys.modules. Initialize the native NumPy extension before it opens.
THERMAL = runpy.run_path(str(HERE / "stage35_thermal.py"))
ROOT = HERE.parents[2]
RECOVERY = ROOT / "results/_spikes/opengrid/_recovery-review"
TAKEOVER = RECOVERY / "m9-takeover"
B = TAKEOVER / "combined-budget-public-restarts-20261128"
OWNER = B / "stage35-d133-follow-on-owner"
NAMES = ("initial_0.dat", "initial_1.dat")
FINE_TERMINAL = RECOVERY / "hb368-rollout/operator/report-pair-final/independent-terminal-fine-choke.json"
FINE_PIN = "8c2ec4c83a35139b34abf63920708e7630d47c4ea9f5e15adf5d75b4f87ff918"
PUBLIC_PHASES = TAKEOVER / "operating-point-check/choke-pressure/stage35/thermal-phases.json"
PHASES_PIN = "9043306b76e03c55e86dec4be5ce3ebade7a829c44f7263b1fb9014563ebf07f"
ADMISSION = B / "stage35-followon-coordinator/admission.py"
ADMISSION_PIN = "2f0bdc05b4caa2c57755bcdd534f57537b9acf33e6b92ebf3900e6bc056051c5"
PUBLIC_CONTROLS = {"coarse-first-4000": "cold_first_order_peak_4000", "coarse-step-1500": "warm_second_order_peak_1500"}


def need(condition, message):
    if not condition:
        raise ValueError(message)


def digest(path):
    with path.open("rb") as stream:
        return hashlib.file_digest(stream, "sha256").hexdigest()


def checked(path, pin):
    raw = path.read_bytes()
    need(hashlib.sha256(raw).hexdigest() == pin, f"Source receipt changed: {path}")
    return json.loads(raw)


def scan_pair(paths, pair, source):
    need(len(paths) == 2 and set(pair) == set(NAMES), "Exactly one enrolled rotor/stator pair is required")
    zones = [
        THERMAL["scan"](p, pair[name], THERMAL["BASE_FIELDS"] + extra)
        for p, name, extra in zip(paths, NAMES, (THERMAL["GRID_VELOCITY"], ()), strict=True)
    ]
    passed = all(zone["invalid_rows"] == zone["below_floor"] == 0 for zone in zones)
    return {
        "status": "pass" if passed else "thermal_failure",
        "source": source,
        "floor_K": THERMAL["FLOOR_K"],
        "rotor": zones[0],
        "stator": zones[1],
    }


def public_control(name, paths=None):
    # The custody source, phase and both ordered hashes are independently pinned.
    zones = checked(PUBLIC_PHASES, PHASES_PIN)["states"][PUBLIC_CONTROLS[name]]
    need(len(zones) == 2, "Incomplete archived control")
    result = scan_pair(
        paths or [ROOT / z["file"] for z in zones],
        dict(zip(NAMES, (z["sha256"] for z in zones), strict=True)),
        PHASES_PIN,
    )
    return dict(scope="public engineering control", checkpoint=name, **result)


def prepared(path, pin, predecessor=None):
    need(digest(ADMISSION) == ADMISSION_PIN, "Ordinary intake implementation changed")
    admission = runpy.run_path(str(ADMISSION))
    packet = admission["prepared"](path, pin)  # released read-only intake; never calls enrollment or the provider
    slot, case = packet["slot"], packet["slot_authority"]["case"]
    rule = checked(
        B / "stage35-homogeneous-recovery/criteria.json",
        "0eef1852efedebf8a6c66e694dd2f81aed7e6b8e88065d6a28b21ca36f48a754",
    )["starting_policy"][slot]
    level = Path(packet["case_root"])
    first, init, files = packet["first"], packet["initialization"], packet["regular_input_files"]
    heads = level.parent / "first-native"
    prefix = case + "/"
    pair = {
        k.removeprefix(prefix): v for k, v in files.items() if k.startswith(prefix + "initial") and k.endswith(".dat")
    }
    need(
        packet["schema"] == "stage35.d133.prepared-slot/1"
        and level.name == "level-" + slot.split("/")[0]
        and init["mode"] == rule["mode"]
        and first["consumed"] == init["inputs"] == pair
        and first["decks"] == init["first_native_decks"]
        and all(digest(heads / (k + ".cfg")) == h for k, h in first["decks"].items())
        and first["native_ranks_launched"] == 0,
        "Inconsistent first native config or checkpoint custody",
    )
    command = first["command"]
    need(command == ["mpirun", "-np", "368", "SU2_CFD", first["config"]], "Unexpected first native command")
    controls = checked(level / "cases.json", files["cases.json"])["cases"]
    need(
        len(controls) == 1
        and controls[0]["dir"] == case
        and controls[0]["run"] is True
        and not controls[0].get("resume"),
        "Unknown native starting mode",
    )
    need(
        digest(level / "mesh.su2") == files["mesh.su2"] == packet["slot_authority"]["mesh_sha256"],
        "Staged mesh differs from the enrolled grid",
    )
    settings = dict(line.split("=", 1) for line in (heads / "master.cfg").read_text().splitlines() if "=" in line)
    existing = {p.name for p in (level / case).glob("initial*.dat")}
    need(
        existing == set(pair) and settings["SOLUTION_FILENAME"].strip() == "initial.dat",
        "Missing, extra or unexpected initial fields",
    )
    context = {
        "scope": "ordinary D133 first native input",
        "slot": slot,
        "case_issue_id": packet["case_issue_id"],
        "prepared_sha256": pin,
        "mesh_sha256": files["mesh.su2"],
    }
    if rule["mode"] == "cold":
        need(
            not pair
            and not controls[0].get("same_mesh")
            and not init["driver_extension"]
            and packet["external_predecessor"] is None
            and predecessor is None
            and settings["RESTART_SOL"].strip() == "NO"
            and first["config"] == "start.cfg",
            "Unknown or mixed cold start",
        )
        return dict(**context, status="fresh_start", checkpoint_scanned=False)
    need(
        controls[0].get("same_mesh") is True
        and init["driver_extension"].get("same_mesh") is True
        and settings["RESTART_SOL"].strip() == "YES"
        and first["config"] == "step.cfg",
        "Prepared job does not consume a matched same-grid start",
    )
    if "predecessor" in rule:
        if slot == "1/nearstall":
            # prepared() already authenticated the third, accepted coarse occurrence by its dedicated reader.
            need(predecessor is None, "Coarse predecessor is fixed by the ordinary intake")
            source = packet["external_predecessor"]
        else:
            need(predecessor is not None, "Missing accepted peak descriptor")
            route = B / "stage35-d133-two-cap-handoff/two_cap_route.py"
            need(
                digest(route) == "85354bcf926b38a1c00486c68fbd756802fa3062d12b64f014dc9bf44818a7c8",
                "Changed ordinary peak return router",
            )
            with runpy.run_path(str(route))["selected"]():
                source = runpy.run_path(str(OWNER / "predecessor.py"))["authenticated"](
                    predecessor, rule["predecessor"]
                )
        need(packet["external_predecessor"] == source, "Peak occurrence differs from the prepared predecessor")
        hashes = source["achieved"]["winning_volumes"]
        source_id = source["source_sha256"]
    else:
        need(slot == "0.64/peak" and predecessor is None, "Unknown public source")
        terminal = checked(FINE_TERMINAL, FINE_PIN)
        hashes = {k: v["sha256"] for k, v in terminal["native_restart_headers"].items()}
        need(
            terminal["candidate_input"]["mesh_sha256"] == files["mesh.su2"]
            and rule["inputs"] == pair
            and packet["external_predecessor"] == {"policy": "published-fine-pair", "files": pair},
            "Fine choke occurrence differs from the independently enrolled grid or pair",
        )
        source_id = FINE_PIN
    need({key.replace("restart_", "initial_"): v for key, v in hashes.items()} == pair, "Mixed predecessor occurrences")
    return dict(**context, checkpoint_scanned=True, **scan_pair([level / case / n for n in NAMES], pair, source_id))


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    group = parser.add_mutually_exclusive_group(required=True)
    group.add_argument("--prepared", type=Path, help="Ordinary case_inputs.py output input-receipt.json")
    group.add_argument("--public-control", choices=PUBLIC_CONTROLS, help="Archived engineering check, outside funding")
    parser.add_argument("--prepared-sha256", help="Independent coordinator pin for this prepared packet")
    parser.add_argument("--predecessor", type=Path, help="Original accepted peak descriptor for a same-grid successor")
    parser.add_argument(
        "--pair",
        nargs=2,
        type=Path,
        metavar=("ROTOR", "STATOR"),
        help="For a public control, scan these actual files against that occurrence",
    )
    args = parser.parse_args()
    try:
        if args.prepared:
            need(args.prepared_sha256 and not args.pair, "Use a coordinator pin and the job's actual files")
            result = prepared(args.prepared, args.prepared_sha256, args.predecessor)
        else:
            need(not args.prepared_sha256 and not args.predecessor, "Public controls accept only an optional file pair")
            result = public_control(args.public_control, args.pair)
    except (OSError, ValueError, KeyError, TypeError) as exc:
        result = {"status": "input_error", "detail": str(exc)}
    print(
        json.dumps(
            dict(**result, provider_calls=0, new_solver_steps=0, release_assessed=False), indent=2, allow_nan=False
        )
    )
    return {"pass": 0, "fresh_start": 0, "thermal_failure": 1, "input_error": 2}[result["status"]]


if __name__ == "__main__":
    sys.exit(main())
