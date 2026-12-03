"""Compare the registered moving-wall solver with its untreated twelve-update two-ring control."""

import math
import re

from stage35_five_update import check, mature_peak, measure, two_ring_candidate, wall_work_candidate

EXTRA_SITES = (2406415, 2406669, 2406412)
STOCK_PACKET_SHA256 = "22f5b0723fff0232f8ce39f6385661e249fb766decbf40043e3165c5495e6ced"


def same_input_pair(stock, original, issued, stock_case, case, coords):
    check.need(
        original == stock and issued.keys() == stock.keys(), "Different control mesh, source transfer or input roster"
    )
    zone = "zone_1_warm.cfg"
    for key, digest in issued.items():
        check.need(key == zone or digest == stock[key], "Different matched input or donor " + key)
        check.checked(case / key, digest)
    base = (stock_case / zone).read_text()
    actual = (case / zone).read_text()
    if actual == base:
        return ()
    # The native test adds only three named temperature probes to its existing output declaration.
    check.need(base.endswith("]'\n") and base.count("CUSTOM_OUTPUTS=") == 1, "Unexpected control output declaration")
    additions = "".join(
        f"; AP{index}_T : Probe{{TEMPERATURE}}[{', '.join(format(v, '.17g') for v in coords[str(gid)])}]"
        for index, gid in enumerate(EXTRA_SITES, 4)
    )
    check.need(actual == base[:-2] + additions + "'\n", "Unmatched rotor deck physics or output probes")
    return EXTRA_SITES


def check_editions(reference, stock_issue, stock_pin, comparison, staged, stock_return):
    elf = reference["on"]["elf_sha256"]
    check.need(
        comparison["issue"] != stock_pin
        and comparison["same_mesh_stock_observations_sha256"] == staged["stock"] == stock_return,
        "Same native occurrence or mismatched untreated return",
    )
    check.need(
        stock_issue["elf"] == reference["stock"]["elf_sha256"] != elf == staged["binary"] == comparison["elf"]
        and staged["optional_mode_off"] == reference["off"]["sha256"]["receipt.json"]
        and staged["mode_on_witness"] == reference["on"]["sha256"]["case/wall-ranks.json"],
        "Different stock or treated solver, or unmatched wall-mode controls",
    )


def read(path, packet):
    option = packet["same_mesh_wall_work"]
    stock_path = path.parent / option["stock"]["path"]
    stock_pin = option["stock"]["sha256"]
    check.need(stock_pin == STOCK_PACKET_SHA256, "Different registered twelve-update control")
    stock_packet, control = two_ring_candidate.read_packet(stock_path, stock_pin)
    stock_root = stock_path.parent / stock_packet["directory"]
    stock_issue_pin = stock_packet["records"]["issue.json"]
    stock_issue = check.read_json(check.checked(stock_root / "issue.json", stock_issue_pin))
    comp_ref = option["comparison"]
    comp_path = check.checked(path.parent / comp_ref["path"], comp_ref["sha256"])
    comparison = check.read_json(comp_path)
    root = comp_path.parent
    issued = check.read_json(check.checked(root / "issue.json", comparison["issue"]))
    staged = check.read_json(check.checked(root / "preflight.json", comparison["preflight"]))
    registration = check.read_json(check.checked(root / "registered.json", comparison["registered"]))
    check.checked(root / "METHOD.md", registration["method_sha256"])
    check.need(
        staged["registered"] == issued["release"] == comparison["registered"]
        and issued["preflight"] == comparison["preflight"]
        and registration["case"] == "stage-35"
        and registration["attempt"] == comparison["attempt"],
        "Unmatched registration or issued job",
    )
    reference = check.read_json(check.checked(check.HERE / "reference.json", check.REFERENCE))["historical_37"]
    check_editions(reference, stock_issue, stock_issue_pin, comparison, staged, stock_packet["native_return"]["sha256"])
    elf = reference["on"]["elf_sha256"]
    coords = two_ring_candidate.anchors()[0]
    inputs = staged["issued_inputs"]
    case = root / "readback" / "case"
    extra = same_input_pair(stock_issue["inputs"], staged["original_inputs"], inputs, stock_root / "case", case, coords)
    witnesses = root / "native" / "case"
    names = {"binary.sha256", "wall-ranks.json", "observer.json", "native.log"}
    check.need(comparison["native_witnesses"].keys() == names, "Missing native rank or executable evidence")
    for name in names:
        check.checked(witnesses / name, comparison["native_witnesses"][name])
    n = comparison["active_ranks"]
    check.need(n == control["native_ranks"], "Different MPI rank allocation between paired arms")
    wall_work_candidate.rank_witness(witnesses, elf, n, "on", "blade1")
    log = check.checked(case / "native.log", comparison["native_witnesses"]["native.log"]).read_text()
    end = check.read_json(root / "exit.json")
    check.need(
        end == comparison["native_exit"]
        and end["code"] == 0
        and end["stop"] is None
        and end["rows"] == dict.fromkeys(check.HISTORIES, 12)
        and math.isfinite(end["seconds"])
        and end["seconds"] > 0
        and log.count("Exit Success (SU2_CFD)") == 1
        and log.count("Read flow solution from: initial.dat.") == 2,
        "Incomplete treated occurrence",
    )
    outputs = comparison["native_files"]
    check.need(outputs.keys() == set(check.RETURNS), "Incomplete native return")
    report = two_ring_candidate.measure_run(case, inputs, outputs, coords, log, n, end["seconds"])
    temperatures = report["rotor_probe_K_per_update"]
    if extra:
        history = mature_peak.native_history((case / "history_0.csv").read_bytes(), 12)[1]
        rows = measure.native(
            case / "restart_0.dat",
            measure.stage35_thermal.BASE_FIELDS + measure.stage35_thermal.GRID_VELOCITY,
            report["U12_terminal_scans"][0]["points"],
        )
        for i, gid in enumerate(extra, 4):
            name = f"AP{i}_T"
            hits = re.findall(
                rf"Probe {name} is using global point (\d+), distance from target location is ([-+.\deE]+)", log
            )
            check.need(
                len(hits) == 1
                and int(hits[0][0]) == gid
                and 0 <= float(hits[0][1]) < 1e-11
                and math.dist(rows[gid, :3], coords[str(gid)]) < 1e-11,
                "Different supplemental probe " + name,
            )
            trace = [float(r[name]) for r in history]
            node_t = measure.states(rows, (gid,))[str(gid)]["T"]
            check.need(
                math.isclose(trace[-1], node_t, rel_tol=2e-5, abs_tol=2e-5), "Different terminal temperature " + name
            )
            temperatures[str(gid)] = trace
        first = next((i for i in range(12) if any(v[i] < check.FLOOR_K for v in temperatures.values())), None)
        if first is not None:
            report["checks"]["thermal"] = False
            report["first_monitored_crossing"] = {
                "update": first + 1,
                "sites_K": {k: v[first] for k, v in temperatures.items() if v[first] < check.FLOOR_K},
            }
    report["solver_comparison"] = {
        "stock_issue_sha256": stock_issue_pin,
        "candidate_issue_sha256": comparison["issue"],
        "stock_elf_sha256": stock_issue["elf"],
        "candidate_elf_sha256": elf,
        "candidate_wall_marker": "blade1",
        "control_native_seconds": control["native_seconds"],
        "stock_first_monitored_crossing": control["first_monitored_crossing"],
        "stock_U12_signed_ports_kg_s": control["U12_signed_ports_kg_s"],
        "stock_U12_signed_mass_imbalance_pct": control["U12_signed_mass_imbalance_pct"],
        "stock_U12_terminal_scans": control["U12_terminal_scans"],
        "stock_rotor_probe_K_per_update": control["rotor_probe_K_per_update"],
    }
    report["_verified_control"] = control
    return report
