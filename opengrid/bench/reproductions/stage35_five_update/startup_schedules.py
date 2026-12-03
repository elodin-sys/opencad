"""Compare five native updates from one coarse Stage 35 mesh and donor field."""
import hashlib
import re
from pathlib import Path
from zipfile import Path as ZipPath, ZipFile

from stage35_five_update import check

HERE = Path(__file__).resolve().parent
PACKET = HERE / "two-ring-startup.zip"
PACKET_SHA256 = "c3801edbdfbb0349e506ef7ce56be3599ddd4d44988ee286a83c9b6dda6b005e"
# In order of the two successive one-setting comparisons.
SCHEDULES = (("ordinary", ()), ("stator", (2,)), ("both", (1, 2)))
DECKS = ("zone_1_warm.cfg", "zone_2_warm.cfg")
RAMP = b"RAMP_MUSCL= YES\nRAMP_MUSCL_COEFF= (0,1,2)\nRAMP_MUSCL_POWER= 1\n"


def compare(packet=PACKET):
    from stage35_five_update.nominal_pair import replay

    arms = {}
    with ZipFile(check.checked(packet, PACKET_SHA256)) as archive:
        root = ZipPath(archive)
        sources = check.read_json(root / "sources.json")
        for name, ramped_zones in SCHEDULES:
            arm = root / name
            source = sources[name]
            issue = check.read_json(check.checked(arm / "issue.json", source["issue_sha256"]))
            inputs = issue["inputs"]
            decks = [(arm / filename).read_bytes() for filename in DECKS]
            for filename, data in zip(DECKS, decks, strict=True):
                check.need(hashlib.sha256(data).hexdigest() == inputs[filename], "Different native zone configuration")

            if name == "ordinary":
                base_inputs = inputs
                base_decks = decks
                base_elf = source["elf_sha256"]
            check.need(inputs.keys() == base_inputs.keys(), "Different Stage 35 input roster")
            for filename in inputs.keys() - set(DECKS):
                check.need(inputs[filename] == base_inputs[filename], "Different startup input " + filename)
            for zone, (current, original) in enumerate(zip(decks, base_decks, strict=True), 1):
                expected = original + RAMP if zone in ramped_zones else original
                check.need(current == expected and b"RAMP_MUSCL" not in original, "Different startup schedule")

            resource = check.read_json(arm / "resource.json")
            check.need(resource["epoch"] == issue["epoch"] and resource["native_exit"] == 0
                       and resource["watchdog"] is None and resource["peak_common_window_sched_runtime_ns"] == 8
                       and len(resource["ranks"]) == 8 and all(r["sha256"] == base_elf for r in resource["ranks"].values()),
                       "Missing matched eight-rank native return")
            log = (arm / "native.log").read_text()
            printed = [float(x) for x in re.findall(r"MUSCL Ramp value updated\. New Value: ([\d.eE+-]+)", log)]
            check.need(printed == [k for k in (0, 0.5, 1) for _ in ramped_zones] and "Exit Success (SU2_CFD)" in log,
                       "The native ramp record does not match the issued zone decks")

            measured = check.read_json(check.checked(arm / "measurements.json", source["measurements_sha256"]))
            check.need(measured["source"]["native_receipt_sha"] == source["native_receipt_sha256"]
                       and measured["mesh_sha256"] == inputs["../mesh.su2"]
                       and all(value == inputs[key] for key, value in measured["inlet_files_sha256"].items()),
                       "Measurements do not belong to the matched run")
            outcome = replay(arm, measurements_sha256=source["measurements_sha256"])
            arms[name] = {
                "ramped_zones": list(ramped_zones),
                "native_printed_ramp_factors": printed,
                "relative_port_flows_kg_s": {k: v["relative"] for k, v in measured["signed_planes"].items()},
                "mass_imbalance_pct": outcome["candidate_signed_mass_imbalance_pct"],
                "terminal_zone_minima_K": outcome["candidate_full_zone_minima_K"],
                "terminal_minimum_native_ids": [zone["minimum_native_id"] for zone in measured["terminal_zones"]],
                "three_tip_temperatures_K": outcome["candidate_final_tip_K"],
                "thermal_pass": outcome["candidate_thermal_pass"],
                "off_tip_controls_pass": not any(f.startswith("healthy_") for f in outcome["failed_checks"]),
                "failed_checks": outcome["failed_checks"],
                "passed": outcome["candidate_five_update_pass"],
                "native_wall_seconds": outcome["native_wall_seconds"]["candidate"],
            }
    differences = {}
    for (previous, _), (current, _) in zip(SCHEDULES, SCHEDULES[1:]):
        before = arms[previous]["mass_imbalance_pct"]
        differences[current + "_minus_" + previous] = {
            port: after - before[port] for port, after in arms[current]["mass_imbalance_pct"].items()
        }
    return {
        "arms": arms,
        "mass_change_percentage_points": differences,
        "mass_limit_pct": outcome["mass_limit_pct"],
        "off_tip_control_reference": "Original five-update nominal mesh and inlet",
        "candidate_five_update_pass": arms[SCHEDULES[-1][0]]["passed"],
        "scope": "Five updates of the same coarse two-row machine from the same restart. Each ramp reached full reconstruction for the final two updates.",
    }
