"""Replay the eight-update Stage 35 coarse peak gas-cap trial from its native measurements."""
import argparse
import hashlib
import json
import math
from pathlib import Path
import sys
from zipfile import BadZipFile, ZipFile

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE.parent))
from stage35_five_update import mature_limiter, mature_peak

PACKET = HERE / "coarse-peak-half-cap.zip"
PACKET_SHA = "4ee80e9308aeb7eb58d00cf33c14f738efa75d80cf55a43e644814a5b4b28a35"
HISTORIES = ("run.csv", "history_0.csv", "history_1.csv")


def replay(packet=PACKET):
    if hashlib.sha256(packet.read_bytes()).hexdigest() != PACKET_SHA:
        raise ValueError("Changed coarse half-cap packet")
    stock = json.loads(mature_limiter.PEAK_FIXTURE.read_bytes())
    previous = mature_limiter.replay_peak()  # Verifies the original fixture and its two whole-zone minima.
    with ZipFile(packet) as z:
        if sorted(z.namelist()) != sorted(("evidence.json", *HISTORIES)):
            raise ValueError("Missing or unexpected packet member")
        source = json.loads(z.read("evidence.json"))
        histories = {}
        for name in HISTORIES:
            raw = z.read(name)
            if hashlib.sha256(raw).hexdigest() != source["candidate_output_sha256"][name]:
                raise ValueError("Different native history: " + name)
            _, histories[name] = mature_peak.native_history(raw, 8)
    original = stock["arms"]["stock"]
    if (source["stock_output_sha256"] != original["source_sha256"] or
            source["initial_zone_sha256"] != original["initial_zone_sha256"] or
            source["donor_minima_K"] != previous["donor_minima_K"] or
            source["native_elf_sha256"] != stock["native_binary_sha256"] or
            (source["exit_code"], source["ranks"], source["updates"], source["cap"]) != (0, 8, 8, 0.1)):
        raise ValueError("Candidate differs from the matched coarse eight-update case")
    zones = source["zones"]
    if any(z["points"] != b["points"] or z["invalid"] != 0 or
           any(i < 0 or i >= z["points"] for i in [z["minimum_native_id"], *z["below_100K_native_ids"]])
           for z, b in zip(zones, original["zones"], strict=True)):
        raise ValueError("Incomplete or invalid whole-zone endpoint")
    native = []
    for master, rotor in zip(histories["run.csv"], histories["history_0.csv"], strict=True):
        row = {**master, "AP1_T": rotor["AP1_T"], "AP2_T": rotor["AP2_T"]}
        native.append([row[k] for k in stock["columns"]])
    candidate = mature_limiter.peak_arm(
        {"native_rows": native, "zones": zones, "limiter": original["limiter"],
         "signed_annulus_station_kg_s": source["signed_annulus_station_kg_s"]}, stock["columns"])
    terminal = candidate["U8"]
    if (terminal["rotor_and_stator_minimum_native_ids"][0] == previous["rotor_native_probe_ids"]["AP1_T"] and
            not math.isclose(terminal["rotor_minimum_K"], float(native[-1][stock["columns"].index("AP1_T")]),
                             rel_tol=0, abs_tol=1e-6)):
        raise ValueError("The final rotor probe and its conservative minimum row disagree")
    protected = source["protected"]
    largest = max(abs(100*(v["candidate"][k]/v["stock"][k]-1)) for v in protected.values()
                  for k in ("K", "Pa", "kg_m3"))
    result = {}
    for name, arm in [("stock", previous["arms"]["stock"]), ("half_cap", candidate)]:
        end = arm["U8"]
        result[name] = {
            "first_probe_below_100K": arm["first_probe_below_floor"], "probe_updates": arm["updates"],
            "U8_AP3_K": source["AP3_terminal_K"]["stock" if name == "stock" else "candidate"],
            "U8_whole_zones": [{"points": row["points"], "minimum_K": value,
                                "minimum_gid": row["minimum_native_id"], "below_100K": len(row["below_100K_native_ids"])}
                               for row, value in zip(original["zones"] if name == "stock" else zones,
                                                     (end["rotor_minimum_K"], end["stator_minimum_K"]), strict=True)],
            "U8_interface_mass_signed_pct": math.copysign(end["interface_mass_gap_pct"], end["stator_minus_rotor_kg_s"]),
            "U8_interface_enthalpy_signed_pct": math.copysign(end["interface_energy_gap_pct"], end["stator_minus_rotor_W"]),
            "U8_leak_corrected_mass_signed_pct": end["signed_mass_balances"]["stage"]["signed_pct_of_inlet"],
        }
    success = (candidate["first_probe_below_floor"] is None and terminal["thermal_pass"] and
               terminal["interface_mass_pass"] and terminal["interface_energy_pass"] and
               terminal["signed_mass_balances"]["stage"]["within_limit"] and largest <= 0.20)
    return {"passed": success, "limits": previous["limits"], "probe_gids": previous["rotor_native_probe_ids"],
            "donor_minima_K": previous["donor_minima_K"], "arms": result,
            "U8_protected": protected, "U8_protected_maximum_change_pct": largest,
            "U8_protected_limit_pct": 0.20, "native_readback_sha256": source["source_sha256"]["returned/read-01.json"]}


def display(result):
    print("Coarse Stage 35 peak, eight updates from the same healthy donor: stock 20% cap versus 10% cap.")
    print("Donor rotor and stator minima (K):", *(f"{v:.3f}" for v in result["donor_minima_K"]))
    for name, arm in result["arms"].items():
        cold = arm["first_probe_below_100K"]
        print(f"{name} — first recorded cold probe: {cold['probe']} at U{cold['update']}, {cold['temperature_K']:.5f} K"
              if cold else f"{name} — both probes stayed above the floor.")
        print("  U8 full-field rotor and stator minima:",
              ", ".join(f"{z['minimum_K']:.5f} K ({z['below_100K']} of {z['points']:,} below 100 K)"
                        for z in arm["U8_whole_zones"]))
        print(f"  U8 interface mass {arm['U8_interface_mass_signed_pct']:+.5f}%, "
              f"interface enthalpy {arm['U8_interface_enthalpy_signed_pct']:+.5f}% (limits ±0.20%), "
              f"whole-stage mass {arm['U8_leak_corrected_mass_signed_pct']:+.5f}% (±0.40%).")
    print(f"Three protected wall points, largest change in temperature, pressure or density: "
          f"{result['U8_protected_maximum_change_pct']:.5f}% (0.20% limit).")
    print("PASS" if result["passed"] else "FAIL — the half cap did not prevent the cold crossing.")


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--wall-work", nargs="?", type=Path, const=HERE / "coarse-wall-work-eight.zip", metavar="ZIP",
                        help="Replay the registered eight-update moving-wall work trial from the same healthy donor.")
    parser.add_argument("--through-twelve", nargs="?", type=Path, const=HERE / "coarse-wall-work-twelve.zip", metavar="ZIP",
                        help="With --wall-work, extend the treatment observation through twelve native updates.")
    parser.add_argument("--candidate", type=Path, metavar="PACKET",
                        help="Measure a new native twelve-update return, including both complete volumes (requires NumPy).")
    parser.add_argument("--candidate-sha256", metavar="SHA256", help="Independently recorded digest of --candidate.")
    parser.add_argument("--thermal-only", action="store_true", help="Return the --wall-work thermal verdict alone.")
    parser.add_argument("--json", action="store_true", help="Include native probe and interface measurements.")
    args = parser.parse_args()
    if bool(args.candidate) != bool(args.candidate_sha256) or (args.candidate and not args.through_twelve):
        parser.error("--candidate and --candidate-sha256 must be used together with --wall-work --through-twelve")
    if args.through_twelve and not args.wall_work:
        parser.error("--through-twelve requires --wall-work")
    if args.thermal_only and not args.wall_work:
        parser.error("--thermal-only requires --wall-work")
    if args.wall_work:
        from stage35_five_update import wall_work
    try:
        if args.through_twelve:
            from stage35_five_update import wall_work_twelve
            if args.candidate:
                from stage35_five_update import wall_work_candidate
                report = wall_work_candidate.verify(args.candidate, args.candidate_sha256)
            else:
                report = wall_work_twelve.replay(args.through_twelve, args.wall_work)
        else:
            report = wall_work.replay(args.wall_work) if args.wall_work else replay()
    except (ImportError, OSError, ValueError, KeyError, BadZipFile) as error:
        print(f"Invalid archived input: {error}", file=sys.stderr)
        sys.exit(2)
    if args.json:
        print(json.dumps(report, indent=2, allow_nan=False))
    elif args.through_twelve:
        wall_work_twelve.display(report, args.thermal_only)
    elif args.wall_work:
        wall_work.display(report, args.thermal_only)
    else:
        display(report)
    passed = report["checks"]["thermal"] if args.thermal_only else report["passed"]
    sys.exit(0 if passed else 1)

