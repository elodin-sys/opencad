"""Replay the LS-89 physical-depth repair using its one changed grid and two authenticated earlier grids."""

import argparse
import gzip
import hashlib
import json
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from ls89_mean_heat import check, trajectory, trajectory_pressure, wall_pressure

HERE = Path(__file__).resolve().parent
MANIFEST = HERE / "candidate-107.json"
MANIFEST_SHA = "f16a4761cbbf27f0f8edea00fe6b40bbf674d9f2c89b84e06580ad4ff6405f07"
FIXTURE = HERE / "common-depth-107.json"
FIXTURE_SHA = "d2a736872ae55073775ce8cde4b81bdb1a4e0c8129ec36001ee60b0e1dc8ab09"
SCHEMA = "opencad.ls89-mean-heat-physical-depth-107/1"


def original():
    return json.loads(gzip.decompress(check.checked(trajectory.FIXTURE, trajectory.FIXTURE_SHA256).read_bytes()))


def pressure_summary(grids):
    limit = wall_pressure.POINTWISE_PRESSURE_LIMIT
    for g, v in grids.items():
        peak = v["worst"]
        check.need(peak["grid"] == g and peak["update"] in trajectory_pressure.UPDATES
                   and v["paired_node_readings"] == len(trajectory_pressure.UPDATES) * v["blade_nodes"]
                   and 0 <= v["nodes_exceeding"] <= v["paired_node_readings"], "Invalid pressure evidence")
        measured = wall_pressure.pointwise_pressure_change([peak["node"]], [peak["stock_Pa"]], [peak["candidate_Pa"]])
        check.need(measured["max_relative_change"] == peak["fraction"] and
                   (peak["fraction"] <= limit) == (v["nodes_exceeding"] == 0), "Invalid worst matched pressure")
    return {"limit_fraction": limit, "worst": max((g["worst"] for g in grids.values()), key=lambda r: r["fraction"]),
            "paired_node_readings": sum(g["paired_node_readings"] for g in grids.values()),
            "nodes_exceeding": sum(g["nodes_exceeding"] for g in grids.values()),
            "passed": all(g["nodes_exceeding"] == 0 for g in grids.values())}


def evaluate(packet):
    baseline = original()
    manifest = check.read(check.checked(MANIFEST, MANIFEST_SHA))
    check.need(packet["schema"] == SCHEMA and packet["source"]["manifest_sha256"] == MANIFEST_SHA
               and packet["source"]["original_heat_sha256"] == trajectory.FIXTURE_SHA256
               and packet["source"]["original_pressure_sha256"] == trajectory_pressure.FIXTURE_SHA256
               and packet["updates"] == list(trajectory.UPDATES), "Wrong historical comparison")
    pressure = trajectory_pressure.historical(baseline)["grids"]
    observations = {}
    for g in ("coarse", "middle"):
        info = manifest["roles"][g]
        old = baseline["levels"][g]
        branch = old["arms"]["guarded"]
        check.need(info["reuse_106"] == "guarded" and info["issue_sha256"] == branch["issue_sha256"]
                   and info["return_sha256"] == branch["return_sha256"], "Wrong reused native role")
        observations[g] = {"branch": branch, "terminal_blade_pressure": old["terminal_blade_pressure"]}
    fine = packet["fine"]
    branch = fine["branch"]
    source = packet["source"]
    ref = trajectory.historical()["levels"]["fine"]
    check.need(source["mesh_sha256"] == ref["mesh_sha256"] and source["seed_sha256"] == ref["seed_sha256"]
               and source["elf_sha256"] == manifest["elf_sha256"] and source["registration_sha256"] == manifest["registration_sha256"]
               and source["prior_fine_guarded_return_sha256"] == baseline["levels"]["fine"]["arms"]["guarded"]["return_sha256"]
               and source["prior_fine_guarded_issue_sha256"] == baseline["levels"]["fine"]["arms"]["guarded"]["issue_sha256"]
               and source["fine_stock_return_sha256"] == baseline["levels"]["fine"]["arms"]["stock"]["return_sha256"]
               and branch["role"] == "fine-on" and "reuse_106" not in manifest["roles"]["fine"]
               and all(branch[k] == manifest["roles"]["fine"][k] for k in ("issue_sha256", "return_sha256"))
               and fine["numerical_roster_sha256"] == manifest["roles"]["fine"]["numerical_roster_sha256"],
               "Wrong original fine mesh, seed, solver or role")
    pressure["fine"] = packet["fine_matched_pressure"]
    check.need(pressure["fine"]["candidate_return_sha256"] == branch["return_sha256"]
               and pressure["fine"]["stock_return_sha256"] == source["fine_stock_return_sha256"]
               and pressure["fine"]["mesh_sha256"] == source["mesh_sha256"], "Unrelated blade-pressure measurements")
    observations["fine"] = fine
    analysis = trajectory.evaluate(baseline, candidate=observations)
    analysis["matched_blade_pressure"] = pressure_summary(pressure)
    analysis["candidate_passed"] = (analysis["results"]["candidate"]["through_fifty_passed"]
                                    and analysis["matched_blade_pressure"]["passed"])
    analysis["source"] = source
    return analysis


def native_packet(root):
    from ls89_mean_heat import trajectory_candidate

    baseline = original()
    manifest = check.read(check.checked(MANIFEST, MANIFEST_SHA))
    observations, sources = trajectory_candidate.measure(MANIFEST, MANIFEST_SHA, root, baseline)
    pressure = trajectory_pressure.native(root, baseline, sources)
    fine = root / manifest["roles"]["fine"]["directory"]
    case = fine.parent.parent
    check.checked(case / "candidate-107.json", MANIFEST_SHA)
    ref = trajectory.historical()
    stock = root / ref["study_directory"] / "through-fifty/issued-extension/runs/fine-off"
    stock_pin = baseline["levels"]["fine"]["arms"]["stock"]["return_sha256"]
    base = check.read(check.checked(stock / "return.json", stock_pin))
    ret = check.read(check.checked(fine / "return.json", manifest["roles"]["fine"]["return_sha256"]))
    issue = check.read(check.checked(fine / "issue.json", manifest["roles"]["fine"]["issue_sha256"]))
    pairs = [(u, base["files"][f"surface_flow_{u-1:06d}.dat"], ret["files"][f"surface_flow_{u-1:06d}.dat"])
             for u in trajectory_pressure.UPDATES]
    def digest(path):
        return hashlib.sha256(path.read_bytes()).hexdigest()
    source = {"manifest_sha256": MANIFEST_SHA, "original_heat_sha256": trajectory.FIXTURE_SHA256,
              "original_pressure_sha256": trajectory_pressure.FIXTURE_SHA256, "registration_sha256": issue["registration"],
              "mesh_sha256": issue["mesh"], "seed_sha256": issue["seed"], "deck_sha256": issue["deck"], "elf_sha256": issue["elf"],
              "prior_fine_guarded_return_sha256": baseline["levels"]["fine"]["arms"]["guarded"]["return_sha256"],
              "prior_fine_guarded_issue_sha256": issue["parent_issue"], "fine_stock_return_sha256": stock_pin,
              "terminal_surface_sha256": ret["files"]["surface_flow.dat"], "stock_terminal_surface_sha256": base["files"]["surface_flow.dat"],
              "numbered_pressure_pair_list_sha256": hashlib.sha256(json.dumps(pairs, separators=(",", ":")).encode()).hexdigest(),
              "independent_primary_read_sha256": digest(case / "result.json"),
              "archived_native_replay_sha256": digest(case / "independent-native-replay.json")}
    packet = {"schema": SCHEMA, "updates": list(trajectory.UPDATES), "fine": observations["fine"],
              "fine_matched_pressure": pressure["grids"]["fine"], "source": source}
    result = evaluate(packet)
    control = check.read(case / "result.json")
    native = check.read(case / "independent-native-replay.json")
    check.need(native["results"] == result["results"]
               and all(pressure[k] == result["matched_blade_pressure"][k] for k in result["matched_blade_pressure"])
               and pressure == native["matched_blade_pressure"], "Archived native heat or pressure comparison differs")
    for name, mode in (("candidate", "on"), ("stock", "off")):
        for row in result["results"][name]["windows"]:
            other = control["windows"][str(row["last_update"])][mode]
            check.need(row["passed"] == other["passes_mean_heat_mesh_gate"] and row["convergence"] == other["convergence"]
                       and abs(row["relative_gci"] - other["gci_fraction"]) < 1e-11
                       and max(abs(a-b) for a, b in zip(row["means_W_m2_K"], other["means_W_m2_K"], strict=True)) < 1e-9,
                       "Independent native heat integration differs")
    for grid, measured in pressure["grids"].items():
        independent = control["wall_pressure"][grid]["all_surfaces"]
        check.need([r["update"] for r in independent] == list(trajectory_pressure.UPDATES), "Incomplete pressure control")
        worst = max(independent, key=lambda r: r["relative_to_local_stock"]["abs_value"])
        pair = worst["relative_to_local_stock"]
        check.need(measured["worst"]["update"] == worst["update"] and measured["worst"]["node"] == pair["node"]
                   and measured["worst"]["stock_Pa"] == pair["stock_pa"]
                   and measured["worst"]["candidate_Pa"] == pair["treated_pa"]
                   and abs(measured["worst"]["fraction"] - pair["abs_value"]) <= 1e-15,
                   "Independent native pressure integration differs")
    return packet


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--fixture", type=Path, default=FIXTURE)
    parser.add_argument("--native-root", type=Path, help="also remeasure original native source files")
    args = parser.parse_args(argv)
    try:
        packet = check.read(check.checked(args.fixture, FIXTURE_SHA))
        if args.native_root:
            check.need(native_packet(args.native_root) == packet, "Different native common-depth extract")
        result = evaluate(packet)
        print(json.dumps(result, indent=2, allow_nan=False))
        return 0 if result["candidate_passed"] else 1
    except (OSError, ArithmeticError, ValueError, EOFError, KeyError, IndexError, TypeError) as exc:
        print(json.dumps({"error": str(exc)}))
        return 2


if __name__ == "__main__":
    sys.exit(main())
