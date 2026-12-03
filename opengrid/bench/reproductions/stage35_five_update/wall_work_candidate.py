"""Measure a new native twelve-update Stage 35 coarse peak return. No solver is launched."""
import json
import math
from pathlib import Path
import re

import numpy as np

from stage35_five_update import check, mature_limiter, mature_peak, measure, wall_work, wall_work_twelve
from stage35_five_update.measure import need
from stage35_mature_interface.check import RELATIVE_LIMITS

HERE = Path(__file__).resolve().parent
HISTORICAL_PACKET = "fa63cc4c4c7b915d0297572cf42ee4326815720fcbdef064dd3dbbd0d96892e0"
DECKS = ("run.cfg", "zone_1_warm.cfg", "zone_2_warm.cfg")
WITNESSES = {"native.log", "binary.sha256", "observer.json", "wall-ranks.json"}
GIDS = tuple(int(gid) for gid in wall_work_twelve.PROBES.values())


def input_path(case, name, source_mount):
    path = case / name
    if source_mount and path.is_symlink():
        link = path.readlink()
        if link.is_relative_to("/source"):
            return source_mount / link.relative_to("/source")
    return path


def settings(path):
    result = {}
    for line in path.read_text().splitlines():
        key, sep, value = line.partition("%")[0].partition("=")
        if sep:
            key = key.strip()
            need(key not in result, "Duplicate native deck key " + key)
            result[key] = value.strip()
    return result


def tokens(text):
    return text.strip(" ()").replace(",", " ").split()


def constant_schedule(cfg, option, target):
    # Stock SU2 installs the initial coefficient before the first outer update.
    mode = cfg.get(option, "NO")
    need(mode in ("YES", "NO"), f"Unknown {option} mode")
    if mode == "YES":
        initial, frequency, end = map(float, tokens(cfg[option + "_COEFF"]))
        need(initial == target and frequency.is_integer() and frequency >= 1 and end.is_integer() and end >= 1,
             f"{option} changes the applied coarse peak schedule or has invalid timing")


def verify_decks(inputs):
    master, *zones = [settings(inputs[name]) for name in DECKS]
    need(int(master["OUTER_ITER"]) == 12 and tokens(master["CONFIG_LIST"]) == list(DECKS[1:]),
         "Expected the twelve-update rotor/stator master")
    adiabatic = {"blade1", "hub1", "hub_static1", "shroud1", "blade2", "hub_static2", "shroud2"}
    for idx, row in enumerate(zones):
        cfg = master | row
        need(cfg["SOLVER"] == "RANS" and cfg["KIND_TURB_MODEL"] == "SST" and cfg["RESTART_SOL"] == "YES"
             and cfg["REF_DIMENSIONALIZATION"] == "DIMENSIONAL" and cfg["FLUID_MODEL"] == "IDEAL_GAS"
             and float(cfg["GAS_CONSTANT"]) == 287.058 and float(cfg["GAMMA_VALUE"]) == 1.4
             and int(cfg["OUTER_ITER"]) == 12 and cfg["MULTIZONE"] == "YES"
             and cfg["MESH_FILENAME"] == "../mesh.su2" and cfg["SOLUTION_FILENAME"] == "initial.dat"
             and cfg["RESTART_FILENAME"] == "restart.dat", "Different restart, physical model or mesh path")
        wall = tokens(cfg["MARKER_HEATFLUX"])
        need(set(wall[::2]) == adiabatic and len(wall) == 2 * len(adiabatic)
             and all(float(v) == 0 for v in wall[1::2]) and not tokens(cfg.get("MARKER_ISOTHERMAL", "")),
             "Different adiabatic blade or casing boundary")
        need(tokens(cfg["TURBOMACHINERY_KIND"]) == ["AXIAL", "AXIAL"]
             and tokens(cfg["MARKER_TURBOMACHINERY"]) == ["inlet", "mixout1", "mixin2", "outlet"],
             "Different physical station or machine axis convention")
        giles = tokens(cfg["MARKER_GILES"])
        inlet, outlet = giles.index("inlet"), giles.index("outlet")
        need(giles.count("inlet") == giles.count("outlet") == 1 and giles[inlet + 1] == "TOTAL_CONDITIONS_PT"
             and list(map(float, giles[inlet + 2:inlet + 7])) == [101300, 288.2, 1, 0, 0]
             and giles[outlet + 1] == "STATIC_PRESSURE_1D" and float(giles[outlet + 2]) == 100000,
             "Different coarse peak inlet or outlet condition")
        # SST uses the specified free-stream turbulence at the physical turbo inlet.
        if idx == 0:
            constant_schedule(cfg, "RAMP_MOTION_FRAME", 1792.70796)
            need(list(map(float, tokens(cfg.get("MOTION_ORIGIN", "0 0 0")))) == [0, 0, 0]
                 and list(map(float, tokens(cfg.get("TRANSLATION_RATE", "0 0 0")))) == [0, 0, 0]
                 and float(cfg["MACH_MOTION"]) == 0.35 and set(tokens(cfg["MARKER_SHROUD"])) == {"shroud1", "hub_static1"},
                 "Different rotating-frame origin, translation, reference Mach or stationary walls")
            need(float(cfg["FREESTREAM_TURBULENCEINTENSITY"]) == 0.03
                 and float(cfg["FREESTREAM_TURB2LAMVISCRATIO"]) == 10
                 and cfg.get("INLET_INTERPOLATION_FUNCTION", "NONE") == "NONE"
                 and float(cfg.get("INLET_MATCHING_TOLERANCE", "1e-6")) == 1e-6,
                 "Different inlet turbulence or hub-profile mapping")
            leak = tokens(cfg["MARKER_INLET"])
            need(cfg["GRID_MOVEMENT"] == "ROTATING_FRAME" and list(map(float, tokens(cfg["ROTATION_RATE"]))) == [0, 0, 1792.70796]
                 and cfg["SPECIFIED_INLET_PROFILE"] == "YES" and cfg["INLET_FILENAME"] == "inlet_leak.dat"
                 and cfg["INLET_TYPE"] == "MASS_FLOW" and leak[0] == "hub_leak1"
                 and list(map(float, leak[1:])) == [1.02, 323.587881, -0.997622523, 0.0689151797, 0],
                 "Different shaft speed, geometry motion or injected hub flow")
        else:
            need(cfg["GRID_MOVEMENT"] == "NONE", "Stator must be stationary")
            constant_schedule(cfg, "RAMP_OUTLET", 100000.)


def rank_witness(case, elf, count, role, marker):
    observer = check.read_json(case / "observer.json")
    native = check.read_json(case / "wall-ranks.json")
    ranks = native["rank_processes"]
    need(type(count) is int and count > 0 and len(ranks) == count
         and observer["max_active_ranks"] == observer["cpu_quota"] == count
         and observer["code"] == native["native_exit"] == 0 and not observer["memory_watchdog"]["triggered"]
         and native["role"] == role and ranks.keys() == {str(i) for i in range(count)},
         "Native rank, role, watchdog or exit disagrees with the issue")
    need(check.PIN.fullmatch(elf) and (case / "binary.sha256").read_text().split()[0] == elf
         and len({proc["pid"] for proc in ranks.values()}) == count
         and all(proc["executable_sha256"] == elf and proc["wall_marker"] == marker for proc in ranks.values()),
         "Native rank executable or wall mode differs from the issue")


def native_log(case):
    log = (case / "native.log").read_text()
    need(log.count("Exit Success (SU2_CFD)") == 1 and log.count("Read flow solution from: initial.dat.") == 2,
         "Missing two native warm starts or successful native exit")
    for name in ("restart_0.dat", "restart_1.dat", "surface_flow_0.dat", "surface_flow_1.dat"):
        need(name in log, "Native solver log does not record " + name)
    for i, gid in enumerate(GIDS, 1):
        for key in measure.PROBE_FIELDS:
            hits = re.findall(rf"Probe AP{i}_{key} is using global point (\d+), distance from target location is ([-+.\deE]+)", log)
            need(len(hits) == 1 and int(hits[0][0]) == gid and 0 <= float(hits[0][1]) < 1e-11,
                 f"Wrong native point for AP{i}_{key}")


def endpoint(case, inputs, outputs):
    faces = measure.marker_faces(inputs["../mesh.su2"])
    zones, planes, spots = [], {}, {}
    for z, names in enumerate(measure.ZONES):
        fields = measure.stage35_thermal.BASE_FIELDS + (measure.stage35_thermal.GRID_VELOCITY if z == 0 else ())
        filename = f"restart_{z}.dat"
        census = measure.stage35_thermal.scan(case / filename, outputs[filename], fields)
        rows = measure.native(case / filename, fields, measure.COUNTS[z])
        entering = measure.native(inputs[f"initial_{z}.dat"], fields, measure.COUNTS[z])
        sst_bad = 0
        for start in range(0, len(rows), 32768):
            block = rows[start:start + 32768]
            need(np.array_equal(block[:, :3], entering[start:start + len(block), :3]),
                 "Terminal coordinates differ from the original U0 mesh")
            sst_bad += int(np.count_nonzero((block[:, 8] < 0) | (block[:, 9] <= 0)))
        zones.append({**census, "invalid_sst_rows": sst_bad})
        for name in names:
            planes[name] = measure.signed_flow(name, z, faces[name], rows)["relative"]
        if z == 0:
            spots = measure.states(rows, (*GIDS, *measure.HEALTHY))
    return zones, planes, spots


def science(histories, zones, planes, spots):
    probes = {}
    valid_histories = True
    for index, gid in enumerate(GIDS, 1):
        readings = [{k: float(r[f"AP{index}_{k}"]) for k in measure.PROBE_FIELDS} for r in histories["history_0.csv"]]
        valid_histories = valid_histories and all(check.physical_probe(row) for row in readings)
        for key, expected in spots[str(gid)].items():
            need(math.isclose(expected, readings[-1][key], rel_tol=2e-7, abs_tol=2e-7),
                 f"Final history/volume mismatch for {gid} {key}")
        probes[str(gid)] = [row["T"] for row in readings]
    first = wall_work_twelve.first_cold(probes)
    thermal = valid_histories and first is None and all(
        z["invalid_rows"] == z["invalid_sst_rows"] == z["below_floor"] == 0
        and z["minimum_K"] is not None and z["minimum_K"] >= mature_limiter.FLOOR_K for z in zones)
    station = [wall_work.signed_station_errors(row) for row in histories["run.csv"]]
    inlet, hub = planes["inlet"], planes["hub_leak1"]
    need(inlet > 0 and all(math.isfinite(v) for v in planes.values()), "Invalid terminal flow measurements")
    gaps = {"rotor": planes["mixout1"] - inlet - hub, "mixing": planes["mixin2"] - planes["mixout1"],
            "stator": planes["outlet"] - planes["mixin2"], "stage": planes["outlet"] - inlet - hub}
    balance = {key: 100 * gap / inlet for key, gap in gaps.items()}
    checks = {"thermal": thermal, "native_mass": abs(station[-1]["mass"]) <= 100 * RELATIVE_LIMITS["mass"],
              "native_enthalpy": abs(station[-1]["enthalpy"]) <= 100 * RELATIVE_LIMITS["energy"],
              "four_mass_balances": all(abs(v) <= 100 * mature_limiter.PEAK_BALANCE_LIMIT for v in balance.values())}
    terminal = histories["run.csv"][-1]
    plane_errors_pct = {name: 100 * (planes[name] - count * float(terminal[column])) / inlet
                        for name, (column, count) in check.STATIONS.items()}
    return {"passed": all(checks.values()), "checks": checks, "paired_stock_U12": None, "formal_score": None,
            "candidate": {"probes_K": probes, "first_observed_below_100K": first, "U12_full_volume_summaries": zones,
                          "native_interface_signed_pct": station, "U12_signed_mass_balance_pct_inlet": balance,
                          "U12_relative_plane_flows_kg_s": planes, "U12_plane_vs_history_pct_inlet": plane_errors_pct,
                          "U12_protected_observations": {str(g): spots[str(g)] for g in measure.HEALTHY}}}


def _verify(path, expected):
    packet = check.read_json(check.checked(path, expected))
    run = path.parent / packet["directory"]
    case = run / packet["case"]
    def record(key):
        item = packet[key]
        return check.read_json(check.checked(run / item["path"], item["sha256"]))
    issue, receipt, end = (record(k) for k in ("issue", "receipt", "exit"))
    iid = packet["issue"]["sha256"]
    need(end["code"] == 0 and end.get("reason") is None, "No completed native occurrence")
    witness = packet["witness_sha256"]
    need(witness.keys() == WITNESSES, "Incomplete native witnesses")
    for name, pin in witness.items():
        check.checked(case / name, pin)
    if expected == HISTORICAL_PACKET:
        # This input predates prospective entry/return receipts. Only the complete signed #242 edition uses this bridge.
        need(issue["identity"] == receipt["registration"] and issue["identity"]["attempt"] == 242, "Wrong archived issue")
        ranks = int(issue["argv"][issue["argv"].index("--cpus") + 1])
        role, marker = "on", "blade1"
        elf = (case / "binary.sha256").read_text().split()[0]
        outputs = receipt["owner"]["terminal_seven_sha256"]
    else:
        role, marker, ranks, elf = issue["role"], issue["wall_marker"], issue["ranks"], issue["elf_sha256"]
        need(bool(issue["registration"]) and receipt["registration"] == issue["registration"]
             and receipt["role"] == role and receipt["entry_sha256"] == iid
             and issue["input_sha256"] == packet["input_sha256"]
             and receipt["run_evidence_sha256"] == {"exit.json": packet["exit"]["sha256"],
                                                     **{"case/" + k: v for k, v in witness.items()}},
             "Native return does not bind the issue, inputs, exit and witnesses")
        outputs = receipt["returned"]
    rank_witness(case, elf, ranks, role, marker)
    native_log(case)
    reference = check.read_json(check.checked(check.HERE / "reference.json", check.REFERENCE))["input_sha256"]
    pins = packet["input_sha256"]
    need(pins.keys() == reference.keys() and all(pins[k] == v for k, v in reference.items() if k not in DECKS),
         "Wrong original mesh, U0 rotor/stator or hub inlet profile")
    mount = run / packet["container_source"] if packet.get("container_source") else None
    inputs = {name: check.checked(input_path(case, name, mount), digest) for name, digest in pins.items()}
    verify_decks(inputs)
    need(outputs.keys() == set(check.RETURNS), "Missing native return files")
    for name, digest in outputs.items():
        if not name.startswith("restart_"):
            check.checked(case / name, digest)
    for name in ("surface_flow_0.dat", "surface_flow_1.dat"):
        with (case / name).open("rb") as stream:
            need((case / name).stat().st_size > 1_000_000 and stream.readline() == b'TITLE = "Visualization of the solution"\n',
                 "Missing or invalid native surface file " + name)
    history = {name: mature_peak.native_history((case / name).read_bytes(), 12)[1] for name in check.HISTORIES}
    for rows in history.values():
        need(all(math.isfinite(float(v)) for row in rows for v in row.values()), "Incomplete/nonfinite native history")
    zones, planes, spots = endpoint(case, inputs, outputs)
    result = science(history, zones, planes, spots)
    return {**result, "native_elf_sha256": elf, "native_ranks": ranks, "issue_sha256": iid,
            "terminal_sha256": outputs, "packet_sha256": expected}


def verify(packet_path, packet_sha256):
    """Measure a supplied native return against the original U0 test. An independent packet SHA-256 is required."""
    try:
        return _verify(Path(packet_path), packet_sha256)
    except (IndexError, KeyError, TypeError, AttributeError) as exc:
        raise ValueError(f"Incomplete native twelve-update packet: {exc}") from exc
