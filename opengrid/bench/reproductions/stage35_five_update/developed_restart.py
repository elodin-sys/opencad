"""Replay the eight ordinary solver updates from the developed Stage 35 coarse restart."""
import argparse
import csv
import hashlib
import io
import json
import math
from pathlib import Path
import re
import struct
import sys
from zipfile import ZipFile

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE.parent))
from stage35_five_update.fixed_site_thermal import temperatures, verify_log
from stage35_five_update.measure import need
from stage35_thermal import FLOOR_K

PACKET = HERE / "developed-restart.zip"
PACKET_SHA256 = "0ecb64f3fa854ccb56823cde8332c8873ab676aa2ab16b0d0cd0e061ff52f43d"


def digest(data):
    return hashlib.sha256(data).hexdigest()


def endpoint(sample, zone, field_sha, receipt):
    """Reconstruct the temperature from the binary64 native row at the measured minimum."""
    columns = 13 if zone == 0 else 10
    state = struct.unpack(f"<{columns}d", bytes.fromhex(sample["native_row_le_hex"]))
    rho, mx, my, mz, energy, k = state[3:9]
    need(rho > 0 and all(map(math.isfinite, state)), "Invalid endpoint sample")
    kinetic = 0.5 * sum((momentum / rho) ** 2 for momentum in (mx, my, mz))
    minimum = (energy / rho - kinetic - k) * (0.4 / 287.058)
    need(sample["field_sha256"] == field_sha and sample["points"] == receipt["points"]
         and sample["gid"] == receipt["minimum_native_id"]
         and math.isclose(minimum, receipt["minimum_K"], abs_tol=2e-9, rel_tol=0),
         "Minimum row disagrees with its original whole-field scan")
    return {"points": sample["points"], "minimum_K": minimum, "cold_points": receipt["cold_count"],
            "invalid_states": receipt["invalid_gas"] + receipt["invalid_sst"]}


def read_arm(packet, arm):
    def raw(name):
        return packet.read(arm + "/" + name)

    issue = json.loads(raw("issued.json"))
    guest = json.loads(raw("guest.json"))
    result = json.loads(raw("verified.json"))
    samplers = json.loads(raw("sampling.json"))
    need(arm == issue["role"] == guest["arm"] == result["arm"] == samplers["arm"]
         and issue["epoch"] == guest["epoch"] and guest["exit"] == 0 and guest["stop"] is None
         and digest(raw("issued.json")) == result["issued_sha256"]
         and digest(raw("sampling.json")) == issue["sampling"]
         and samplers["expected_inputs"] == issue["inputs"]
         and all(issue["inputs"][name] == pin for name, pin in guest["inputs"].items()),
         "Mismatched native occurrence or starting field")
    deck = raw("case/run.cfg")
    need(digest(deck) == issue["inputs"]["run.cfg"] and re.search(rb"^SLOPE_LIMITER_FLOW=\s*VAN_ALBADA_EDGE\s*$", deck, re.M),
         "Unexpected solver settings")
    updates = int(re.search(rb"^OUTER_ITER=\s*(\d+)\s*$", deck, re.M).group(1))

    def native_file(name):
        data = raw("retained/" + name)
        need(digest(data) == guest["files"][name]["sha256"] == result["native_sha256"][name],
             "Changed native output: " + name)
        return data.decode("utf-8")

    monitors, sites = samplers["native_vertex_outputs"], samplers["receivers"]
    verify_log(native_file("native.log"), monitors)
    reader = csv.DictReader(io.StringIO(native_file("history_0.csv")), skipinitialspace=True)
    reader.fieldnames = [name.strip() for name in reader.fieldnames]
    need(len(set(reader.fieldnames)) == len(reader.fieldnames), "Duplicate history column")
    histories = {site: [] for site in sites}
    first_native = {}
    for update, row in enumerate(reader, 1):
        need(int(row["Outer_Iter"]) == update - 1, "Nonconsecutive native update")
        fixed, direct = temperatures(row, monitors, sites)
        for site, (value, _) in fixed.items():
            histories[site].append(value)
        for gid, value in direct.items():
            if value < FLOOR_K:
                first_native.setdefault(str(gid), update)

    fixed_cold = {}
    for site, values in histories.items():
        recorded = result["fixed"][site]["U1_U8_fixed_K"]
        need(len(values) == len(recorded) == updates == 8 and
             all(abs(a - b) < 2e-6 for a, b in zip(values, recorded)), "Incomplete or inconsistent thermal history")
        if min(values) < FLOOR_K:
            fixed_cold[site] = next(i for i, value in enumerate(values, 1) if value < FLOOR_K)
    zones = [endpoint(row, z, guest["files"][f"restart_{z}.dat"]["sha256"], result["U8_zones"][z])
             for z, row in enumerate(json.loads(raw("minimum-rows.json")))]
    need(len(zones) == 2, "Both surveyed zones are required")
    flows = {name: values["relative_mass_kg_s"] for name, values in result["five_ports"].items()}
    imbalance = (flows["outlet"] - flows["inlet"] - flows["hub_leak1"]) / flows["inlet"]
    need(math.isclose(imbalance, result["whole_stage_mass_fraction"], abs_tol=1e-14),
         "Terminal mass result disagrees with measured port flows")
    return {"fixed_K_by_update": histories, "starting_K": samplers["U0_fixed_K"], "updates": updates,
            "first_cold_fixed": fixed_cold, "first_cold_monitored_vertex": first_native, "zones": zones,
            "whole_stage_mass_fraction": imbalance,
            "operating_point_passed": abs(imbalance) <= 0.004 and abs(flows["inlet"] / 20.82 - 1) <= 0.004
                                      and all(result["between_row_U8_pass"].values()),
            "thermal_passed": not (fixed_cold or first_native)
                              and all(z["cold_points"] == z["invalid_states"] == 0 for z in zones)}


def replay():
    data = PACKET.read_bytes()
    need(digest(data) == PACKET_SHA256, "Changed developed-restart comparison")
    with ZipFile(io.BytesIO(data)) as packet:
        arms = {arm: read_arm(packet, arm) for arm in ("stock", "relocated")}
    original, changed = arms["stock"], arms["relocated"]
    effect = {}
    for site, values in changed["fixed_K_by_update"].items():
        offset = changed["starting_K"][site] - original["starting_K"][site]
        effect[site] = {"starting_offset_K": offset,
                        "terminal_change_after_starting_offset_K": values[-1] - original["fixed_K_by_update"][site][-1] - offset}
    return {"arms": arms, "fixed_location_comparison": effect, "new_solver_steps": 0, "release_assessed": False}


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--arm", choices=("stock", "relocated"), default="stock")
    args = parser.parse_args()
    try:
        result = replay()
    except (OSError, ValueError, KeyError, struct.error) as error:
        print(json.dumps({"status": "input_error", "reason": str(error)}))
        sys.exit(2)
    selected = result["arms"][args.arm]
    passed = selected["thermal_passed"] and selected["operating_point_passed"]
    print(json.dumps({"status": "pass" if passed else "fail", "selected_arm": args.arm, **result}, indent=2, allow_nan=False))
    sys.exit(0 if passed else 1)
