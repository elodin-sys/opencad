"""Run short failure reproductions. A remaining physical failure makes the release gate fail."""

import argparse
import base64
import hashlib
import json
import runpy
import subprocess
import sys
import time
from pathlib import Path

HERE = Path(__file__).resolve().parent
ROOT = HERE.parents[2]
TAKEOVER = ROOT / "results/_spikes/opengrid/_recovery-review/m9-takeover"
HISTORICAL = TAKEOVER / "combined-budget-public-restarts-20261128"
PRESSURE = HISTORICAL / "stage35-infeasible-ring-control"
ROTOR = HISTORICAL / "rotor37-native-issue-repros"


def run(script, *args, timeout=60, expected_exit=0):
    begin = time.monotonic()
    process = subprocess.run(
        [sys.executable, "-IB", str(script), *args],
        cwd=ROOT,
        capture_output=True,
        text=True,
        timeout=timeout,
        check=False,
    )
    if process.returncode != expected_exit:
        detail = process.stderr or process.stdout
        raise RuntimeError(f"{script.name} exited {process.returncode}: {detail[-1000:]}")
    return json.loads(process.stdout), round(time.monotonic() - begin, 4)


def checked_bytes(path, pin):
    data = path.read_bytes()
    if hashlib.sha256(data).hexdigest() != pin:
        raise ValueError(f"The enrolled evidence changed: {path}")
    return data


def checked_json(path, pin):
    return json.loads(checked_bytes(path, pin))


def case_score(name, *edition_args):
    score, elapsed = run(HERE / "scored_cases.py", name, *edition_args)
    geometry = score["archived_required_geometry"]
    failures = [f"{row['id']}: archived geometry check failed" for row in geometry if row["ok"] is not True]
    for row in score["required_rows"]:
        if row["status"] == "no-prediction":
            failures.append(f"{row['id']}: required prediction missing or unavailable")
        elif row["status"] == "unresolved":
            failures.append(f"{row['id']}: unresolved across the mesh ladder")
        elif row["ok"] is not True:
            failures.append(f"{row['id']}: resolved prediction missed its reference")
    if score["verdict"] != "PASS" and not failures:
        raise ValueError(f"The {score['verdict']} verdict has no classified required failure.")
    if score["terminal_audit"] != "PASS" or score["terminal_exit"] != 0:
        failures.append(f"Independent terminal audit {score['terminal_audit']} (exit {score['terminal_exit']}).")
    gates = score["assembly_gates"]
    if gates["ok"] is not True:
        failed_ids = ", ".join(gates["failed"]) or "no individual gate recorded a failure"
        failures.append(f"Assembly evaluation failed ({failed_ids}).")
    return {
        "verdict": score["verdict"],
        "assembly_gates": gates,
        "unresolved_mesh_observables": score["unresolved_mesh_observables"],
        "terminal_audit": score["terminal_audit"],
        "archive_manifest": score["archive_manifest"],
        "rows_recomputed": score["identical_rows"],
        "archived_required_geometry_checks": len(geometry),
        "seconds": elapsed,
    }, failures


def stage35():
    controller, ctime = run(HERE / "stage35_search.py", "--archived")
    pressure, ptime = run(PRESSURE / "comparison/decision.py")
    restart, rtime = run(HERE / "stage35_restart.py")
    october, october_seconds = run(HERE / "stage35_october.py")
    launch = stage35_guest_entry()
    thermal = stage35_thermal_check()
    onset = stage35_tip_onset()
    wall = stage35_wall_work()
    conservation = stage35_conservation()
    fine, fine_seconds = run(HERE / "historical_sources.py", "stage35-fine-terminal")
    admission = runpy.run_path(str(HERE / "stage35_admission.py"))
    release = admission["read"](admission["BOUND"] / "release.json", admission["BOUND_PIN"])
    measured = admission["read"](admission["BOUND"] / "readback.json", release["files"]["readback.json"])
    _, current = admission["current_bound"](conservation, measured, fine)
    failing = {name: row["necessarily_failing_slots"] for name, row in
               current["immutable_conservation_lower_bounds_exceeding_limit"].items()}
    mature, mature_seconds = run(HERE / "stage35_mature_interface/check.py")
    mature_candidate, candidate_seconds = run(
        HERE / "stage35_mature_interface/check.py", "--history", str(HERE / "stage35_mature_interface/candidate.csv")
    )
    limiter = HERE / "stage35_five_update/mature_limiter.py"
    cold_tip_control, control_seconds = run(limiter, "--mature-peak-temperature", "candidate")
    fine_abort, abort_seconds = run(limiter, "--fine-candidate-capture", expected_exit=1)
    pressure_repeat, repeat_seconds = run(HERE / "stage35_pressure_repeat.py", expected_exit=1)
    if not pressure_repeat["healthy_25_pressure_prefix_preserved"] or pressure_repeat["pressure_repeat_eligible"]:
        raise ValueError("The early pressure control or the original repeat decision changed.")
    pressure_window, pressure_seconds = run(HERE / "stage35_pressure_window.py", expected_exit=1)
    if [row["outer"] for row in pressure_window["out_of_band"]] != [8363, 8367, 8368, 8373, 8379, 8380, 8381]:
        raise ValueError("The original fine-grid production pressure window changed.")
    if not (
        controller["targeted_fix_passed"]
        and controller["healthy_controls"] == 2
        and len(pressure["checks"]) == 7
        and all(pressure["checks"].values())
        and pressure["base"]["miss_count"] > 0
        and pressure["area"]["miss_count"] == 0
    ):
        raise ValueError("The original failure or its candidate correction did not reproduce.")
    original = HISTORICAL / "stage35-followon-coordinator/live-20261129T0051Z"
    count = checked_json(
        original / "coordinator-final-administrative-count.json",
        "47694a2f32e0a4778a9b878a16e63ddfb7231ddcbeb5b9264f0583bda20daae8",
    )
    error = checked_json(
        original / "coordinator-final-error-readback-20261129.json",
        "d912d982e8f525ba2db149810a942aac9cf7b5d398ca5e9a610dc11874f2b0ea",
    )
    nearstall, signature_seconds = run(HERE / "stage35_nearstall/check.py", expected_exit=1)
    captured, capture_seconds = run(HERE / "historical_sources.py", "stage35-monitor")
    public_error = captured["public_old_case"]["last_and_rotated_logs_all_show"]
    winner = captured["normal_monitor_with_historical_text"]
    current_reason = captured["existing_closed_D133_case"]["native_reason"]
    if public_error != "su2_nan_and_mpi_abort" or public_error not in winner["progress"] or current_reason != "unknown":
        raise ValueError("The public native logs or the separate closed-run attribution did not reproduce.")
    return (
        {
            "short_launcher": launch,
            "public_rotor_temperature": thermal,
            "five_update_rotor_tip": onset,
            "mature_coarse_candidate_temperature": {"replay_seconds": control_seconds, **cold_tip_control},
            "mature_fine_candidate_abort": {"replay_seconds": abort_seconds, **fine_abort},
            "moving_wall_work": wall,
            "one_update_observer_control": stage35_observer_control(),
            "five_completed_interface_checks": {"policy": "original D133", **conservation},
            "six_completed_ordinary_cases": {
                "completed": 6,
                "remaining": 3,
                "failing_slots_by_quantity": failing,
                "current_checks": current["completed_case_checks"],
                "fine_peak_terminal": {"replay_seconds": fine_seconds, **fine},
                "scientific_score_produced": False,
            },
            "fine_native_pressure_window": {"replay_seconds": pressure_seconds, **pressure_window},
            "fine_pressure_repeat": {"replay_seconds": repeat_seconds, **pressure_repeat},
            "mature_coarse_peak_station": {"replay_seconds": mature_seconds, **mature},
            "mature_coarse_peak_candidate_station": {"replay_seconds": candidate_seconds, **mature_candidate},
            "public_two_zone_restart": {"replay_seconds": rtime, **restart},
            "public_october_peak": {"replay_seconds": october_seconds, **october},
            "public_native_failure_capture": {
                "seconds": capture_seconds,
                "original_log_files": len(captured["public_old_case"]["native_log_sha256"]),
                "failure_seen": public_error,
                "separate_november_28_failure_reason": current_reason,
            },
            "public_pressure_search": {
                "seconds": ctime,
                "candidate_prevented_untested_final": True,
                "healthy_controls": 2,
            },
            "public_outlet_pressure": {
                "seconds": ptime,
                "real_updates_per_run": 9,
                "max_original_error_pa": pressure["base"]["max_abs_error_Pa"],
                "max_candidate_error_pa": pressure["area"]["max_abs_error_Pa"],
            },
            "coarse_near_stall": {
                "november_27_native_signature": {**nearstall, "replay_seconds": signature_seconds},
                "pressure_selections": count["completed_pressure_selections"],
                "original_disposition": error["interpretation"],
            },
        },
        [
            "Coarse near-stall: the physical cause of three failed finals has no verified short native reproduction.",
            "The accepted fine peak ended with three rotor points below 100 K. The five-update moving-wall repair passes temperature but fails all four flow limits.",
            "The limiter recovered the mature coarse peak temperature. The fine candidate stopped after four updates "
            "with a nonfinite residual. Two of the three monitored fine tip points were still below 100 K.",
            "The fine peak missed its pressure target band in seven of the original 44 readings and in 114 of the final 1,000. A matched native repair and qualification on all three meshes remain open.",
        ],
        [
            *(f"Production {name} exceeds its limit in {len(slots)} completed cases." for name, slots in failing.items()),
            "The historical edition has no complete Stage 35 performance score.",
        ],
    )


def stage35_observer_control():
    root = TAKEOVER / "failure-reproductions-20261129/stage35/interface-transfer/ordinary-d133/one-update-observer"
    stock = checked_json(
        root / "runs/stock/receipt.json", "3ca9cb0c6f4c64034319149be093db8a41ed5eb4509e4cc9f88455e77b25f88a"
    )
    off = checked_json(
        root / "runs/off/receipt.json", "0733f9e9f019ef6be521743d653443063aa64d3443d9dfefdc3821dffe3275b0"
    )
    audit = checked_json(
        root / "post-readback/volume-diff.json", "7546771e14c0bb8a5464ecd29a123511c9239f20d79215b9eacf135daecd457b"
    )
    changed = {name for name, digest in stock["native_outputs"].items() if off["native_outputs"][name] != digest}
    if (
        stock["registration"] != off["registration"]
        or off["registration"] != audit["registration"]
        or audit["enrolled_gate"] != [True, False]
        or not stock["ready_for_successor"]
        or off["ready_for_successor"]
        or changed != {"restart_0.dat", "restart_1.dat"}
        or off["observation"] is not None
    ):
        raise ValueError("The original disabled-observer parity failure did not reproduce.")
    for entry in audit["restart"]:
        name = f"restart_{entry['zone']}.dat"
        if entry["hashes"] != [stock["native_outputs"][name], off["native_outputs"][name]]:
            raise ValueError("Different native fields were compared.")
    traced = root.parent / "original-marker-observer-02/runs/traced"
    fields = checked_json(traced / "normal-return.json", "c17c7bcae19c95ad0722675f498e44f376041496b255a80d41ebb5781c97714d")
    receipt = checked_json(traced / "receipt.json", "d8215c6f9a58859d62d2250abaf4ebcddb752aa650e5b047673d267b82640143")
    points = receipt["observations"]
    if (
        fields["outputs"] != stock["native_outputs"] or not fields["qualified"] or not receipt["normal_parity"]
        or len({(p["zone"], p["node"]) for p in points}) != 5
        or any(not any(p["giles_net_RHS"]) or any(p["between_markers_net_RHS"]) for p in points)
        or any(abs(p["wall"]["wall_energy_residual_W"]) > 2e-9 for p in points)
        or receipt["whole_interface_conservation_assessed"] or receipt["physical_correction_assessed"]
    ):
        raise ValueError("The original executable's five boundary observations or field identity changed.")
    all_points = checked_json(
        root.parent / "original-marker-balance-01/runs/traced/receipt.json",
        "423b2f0703a69deec17a9bc57f7bcf5879a66cd6e046f7e3a9d5ed3dcb19b08f",
    )
    interface = all_points["interface"]
    gaps = interface["mass_and_energy"]
    if (
        not all_points["seven_original_match"] or not interface["all_geometric_areas_match"]
        or [r["vertices"] for r in interface["roster"]] != [14874, 12103]
        or any(a * b >= 0 for a, b in zip(gaps["numerical"], gaps["mixed_out_monitor"], strict=True))
        or not all_points["untouched_five_star_positive"] or all_points["long_window_qualified"]
    ):
        raise ValueError("Full-marker fluxes or their separate comparison with the native stations changed.")
    return {
        "identical_histories_and_surfaces": len(stock["native_outputs"]) - len(changed),
        "differing_restart_nodes": [entry["changed_nodes"] for entry in audit["restart"]],
        "disabled_check_passed": False,
        "wall_work_measured": False,
        "separate_stock_run": {
            "identical_native_outputs": len(fields["outputs"]),
            "observed_shared_wall_nodes": len(points),
            "pointwise_wall_work_measured": True,
            "whole_interface_conservation_assessed": False,
        },
        "complete_interface_single_update": {
            "vertices": sum(r["vertices"] for r in interface["roster"]),
            "numerical_imbalance_kg_s_and_W": gaps["numerical"],
            "station_imbalance_kg_s_and_W": gaps["mixed_out_monitor"],
            "physical_return_minus_station_kg_s_and_W": gaps["return_minus_monitor"],
            "mature_station_failure_explained": False,
        },
    }


def stage35_wall_work():
    folder = TAKEOVER / "failure-reproductions-20261129/stage35/tip-local-flux/wall-update/runs"
    pins = {
        "stock": "edf35e0c5d7e091dd8c45a6e07e9a9c14f07e9c41c8f2ce20dccc6d29cc83724",
        "off": "a068c4cebebd1b240d0cf12c57c6ac31986203714ec6213bd76fd147b851f08f",
        "on": "89b5c5c54ba3b6c5c71cb5ac9790cad122ec5123d3672dd44e5acc5eeb7298f7",
    }
    receipts = {arm: checked_json(folder / arm / "receipt.json", digest) for arm, digest in pins.items()}
    for arm, receipt in receipts.items():
        if receipt["role"] != arm or receipt["registration"] != receipts["stock"]["registration"]:
            raise ValueError("The moving-wall trials do not share their registered comparison.")
        if any(len(rows) != 5 for rows in receipt["histories"].values()):
            raise ValueError("The five-update wall trial is incomplete.")
    stock, off, on = (receipts[key] for key in ("stock", "off", "on"))
    if len(stock["returned"]) != 7 or stock["returned"] != off["returned"]:
        raise ValueError("The disabled wall setting changed a native return.")
    original = stock["signed"]["volumes"]
    candidate = on["signed"]["volumes"]
    flows = on["absolute_balance_fractions"]
    if (
        [r["points_below_100K"] for r in original] != [1, 0]
        or [r["points_below_100K"] for r in candidate] != [0, 0]
        or [r["points"] for r in candidate] != [2541800, 1952157]
        or any(r["minima"]["T"] < 100 or not r["all_exact_original_xyz"] for r in candidate)
        or not on["checks"]["healthy_controls"]
        or not on["checks"]["signed_planes_agree_with_history"]
        or set(flows) != {"rotor", "mixing", "stator", "stage"}
        or not all(abs(v) > 0.004 for v in flows.values())
        or on["combined_short_result"] is not False
    ):
        raise ValueError("The measured thermal improvement and four remaining flow failures did not reproduce.")
    return {
        "stock_rotor_minimum_K": original[0]["minima"]["T"],
        "candidate_rotor_stator_minimum_K": [r["minima"]["T"] for r in candidate],
        "nodes_checked": sum(r["points"] for r in candidate),
        "disabled_native_outputs_identical": len(off["returned"]),
        "signed_balance_fractions": flows,
        "short_balance_limit": 0.004,
        "combined_repair_passed": False,
    }


def stage35_conservation():
    operator = HERE / "stage35_completed_cases.py"
    decision, elapsed = run(operator, "--purpose", "all-pass-assembly", expected_exit=2)
    bounds = decision["immutable_conservation_lower_bounds_exceeding_limit"]
    counts = {key: len(row["necessarily_failing_slots"]) for key, row in bounds.items()}
    if (
        decision["status"] != "unchanged_all_pass_assembly_precluded"
        or counts != {"interface_mass": 5, "interface_total_enthalpy": 5, "interface_tangential_momentum": 3}
        or any(row["limit"] != 0.001 or row["lower_bound"] <= row["limit"] for row in bounds.values())
        or decision["number_of_remaining_unmeasured_slots"] != 4
        or decision["scientific_score_produced"]
    ):
        raise ValueError("The five measured interface failures or the scope of the release decision changed.")
    return {"replay_seconds": elapsed, **decision}


def stage35_tip_onset():
    folder = HISTORICAL / "stage35-five-update-onset/runs"
    stock = checked_json(
        folder / "stock/receipt.json", "ea25a30b169b4a898eaca1ba71f59d4587f38028a40ef099167ffd8adfc6bc28"
    )
    changed = checked_json(
        folder / "first-order/receipt.json", "592a7c823a648321dcb0bc4c4a74cf0e213001f9d7e96b49cd40ded7fd87ddc6"
    )
    if stock["registration"] != changed["registration"] or stock["historical_parent"] != changed["historical_parent"]:
        raise ValueError("The five-update arms do not share their registered starting state.")
    operator = folder.parent / "admission-feasibility/check.py"
    checked_bytes(operator, "eae0f41702a227cc70d9cdab6509a0b2f14697457a8b8dd44cbf962bdf84ddea")
    feasibility, _ = run(operator)
    if feasibility["any_possible_pass_under_original_inequalities"] or not all(
        row["disjoint"] for row in feasibility["comparison"].values()
    ):
        raise ValueError("The failed-stock flow criteria no longer reproduce their disjoint limits.")
    rows = {}
    for receipt in (stock, changed):
        if receipt["active_ranks"] != 8 or [r["outer"] for r in receipt["rows"]] != list(range(5)):
            raise ValueError("Stage 35 is missing an expected rank or update.")
        rows[receipt["role"]] = [r["apices"]["2406162"]["T"] for r in receipt["rows"]]
    if (
        [i for i, t in enumerate(rows["stock"]) if t < 100] != [4]
        or min(rows["first-order"]) < 100
        or stock["below100_by_zone"] != [1, 0]
        or changed["below100_by_zone"] != [0, 0]
        or changed["five_update_thermal_prevention"] is not False
        or "first-order/absolute/mixing" not in changed["flow_screens"]["failures"]
    ):
        raise ValueError("The original temperature crossing or the candidate flow failure changed.")
    return {
        "tip_temperature_K_by_update": rows,
        "first_order_sub_100K_rotor_stator": changed["below100_by_zone"],
        "first_order_interface_imbalance_kg_s": changed["signed"]["stage_balances_kg_s"]["mixing"],
        "failed_flow_checks": changed["flow_screens"]["failures"],
        "original_flow_criteria_feasible": False,
        "original_flow_bounds": feasibility["comparison"],
        "combined_repair_passed": False,
    }


def stage35_thermal_check():
    original = checked_json(
        TAKEOVER / "operating-point-check/choke-pressure/stage35/thermal-phases.json",
        "9043306b76e03c55e86dec4be5ce3ebade7a829c44f7263b1fb9014563ebf07f",
    )["states"]
    fine = HISTORICAL / "stage35-d133-follow-on-owner/fine-public-first"
    issue = checked_json(
        fine / "input-receipt.json", "f71248212497e2fed15c86a465d1752b101589deffc143158c1ecebb671bd3e0"
    )
    pair = issue["first"]["consumed"]
    if pair != issue["external_predecessor"]["files"]:
        raise ValueError("The two fine startup fields differ from the consumed pair.")
    fields = [
        {"file": fine / "level-0.64/peak" / name, "sha256": pair[name]} for name in ("initial_0.dat", "initial_1.dat")
    ]
    output = {}
    for name, zones, bad_count, min_k in (
        ("healthy_coarse", original["cold_first_order_peak_4000"], 0, 148.5600255),
        ("failed_coarse", original["warm_second_order_peak_1500"], 2, 40.4129703),
        ("fine_peak_input", fields, 2, 7.6697561),
    ):
        native, elapsed = run(
            HERE / "stage35_thermal.py",
            *(str(ROOT / z["file"]) for z in zones),
            "--sha256",
            *(z["sha256"] for z in zones),
            expected_exit=int(bad_count > 0),
        )
        rotor, stator = native["rotor"], native["stator"]
        if (
            native["release_assessed"]
            or native["floor_K"] != 100
            or native["new_solver_steps"] != 0
            or rotor["invalid_rows"]
            or stator["invalid_rows"]
            or stator["below_floor"]
            or rotor["below_floor"] != bad_count
            or abs(rotor["minimum_K"] - min_k) > 1e-5
        ):
            raise ValueError("The failing native temperature field or its healthy control changed.")
        output[name] = {"seconds": elapsed, "rotor": rotor, "stator": stator}
    return output


def stage35_guest_entry():
    evidence = PRESSURE / "amd64-short-guest-entry-diagnosis"
    failed = checked_json(
        PRESSURE / "amd64-short-concurrent-recovery/s35short-b38a32242e9645c7/disposition.json",
        "a24072a48f32e5e34bbed2e0f220e1f7e4cc7932a71c4e182823c435cf30f989",
    )["transfer"]
    local = checked_json(
        evidence / "image-adapter/docker-controls.json",
        "712627261d20655b448d5f324ca34e53d01ead74d28216c379d3612c254a30d9",
    )
    objects = checked_json(
        evidence / "verified-docker-identity.json", "92d47461eb4a8e8d89de7f14700826678ea9217b36fca5bd1012df2987f54841"
    )["roles"]
    recovery = checked_json(
        evidence / "capture/checks.json", "4bf354934bf554996fdcde2bbc92ad5d7ed13b2b56bcc255824a190aec20de57"
    )
    if (
        failed["native_status"]["image_load_exit"] != 0
        or failed["guest_exit"] != 1
        or failed["native_completed"]
        or failed["files"]
        or recovery["frozen_control"]["retained_stderr"]
        or recovery["real_original_package_and_adapter_entry"] != local["source_attestation"]
        or not recovery["retained_when_inventory_invalid"]
    ):
        raise ValueError("The failed Stage 35 guest entry or its error-capture control changed.")
    for role in ("stock", "candidate"):
        old = local["original_failures"][role]
        repaired = local["actual_returns"][role]
        reference = objects[role]
        if (
            old["rc"] != 1
            or "No such image" not in old["stderr"]
            or reference["original_config"] not in old["stderr"]
            or repaired["container_reported_image"] != reference["docker_loaded_manifest"]
            or repaired["actual_elf_witness"]["verified_elf"] != reference["verified_ELF"]
        ):
            raise ValueError(f"The failed image lookup or the repaired {role} executable identity changed.")
    portable = PRESSURE / "amd64-short-portable-image-discovery"
    azure_v3 = checked_json(
        evidence / "s35short-2934d3da943c4035/guest-entry-evidence.json",
        "1cebeda051f086f9327ed41fd4f161295f4b732f3ff2f12e361ca179c74ef5a0",
    )
    error = json.loads(base64.b64decode(azure_v3["diagnostic"]["stderr"]["docker_error_tail_b64"], validate=True))
    adapter = "78f79faa2848b6aa44c203ea225e99b18fc03aba5b355a0e80b2269a4901a5f0"
    tests = portable / "image-adapter/test_portable.py"
    checked_bytes(tests, "fee165dbcddc3d721a9bc3ed515c88b38a1df6801dd21b1586b675f51ec1a2fd")
    checked_bytes(tests.with_name("image_adapter.py"), adapter)
    fixture, elapsed = run(tests)
    saved = checked_json(
        tests.with_name("checks.json"), "2c18875b14ee07467f81401f7d44bc1348ae9703b06d8c29960ee8b2abfa7b40"
    )
    peer = checked_json(
        portable / "coordinator-peer-stock-discovery.json",
        "b8254a91229703e14950ba640672e85d4d23698e26b6b8afc88ce7ec44b5f49b",
    )
    discovered = json.loads(peer["stdout"])
    if not (
        azure_v3["image_load_exit"] == 0
        and azure_v3["guest_exit"] == 1
        and azure_v3["diagnostic"]["last_arm"] is None
        and error == fixture["real_original_guest_error"]
        and error["operation"] == "image"
        and error["returncode"] == 1
        and ("No such image: " + objects["candidate"]["docker_loaded_manifest"]) in error["stderr"]
        and fixture == saved
        and fixture["next_runtime_source"]["adapter_sha256"] == adapter
        and peer["exit"] == 0
        and peer["adapter_sha256"] == adapter
        and discovered["family"] == "stock"
        and discovered["config"] == objects["stock"]["original_config"]
        and discovered["runnable_id"] in discovered["observed_inventory"]
        and discovered["descriptor_chain"] == [discovered["runnable_id"], discovered["config"]]
        and len(discovered["diffids"]) == 7
    ):
        raise ValueError("The Azure guest exception, portable controls or independent stock-image observation changed.")
    return {
        "original_cloud_guest_exit": failed["guest_exit"],
        "original_cloud_solver_measurements": len(failed["files"]),
        "original_cloud_exception": "unrecorded",
        "real_local_docker_roles_checked": sorted(objects),
        "original_local_control_seconds": local["wall_seconds"],
        "local_linux_early_error_captured": recovery["real_native_refusal"],
        "v3_azure": {
            "image_load_exit": azure_v3["image_load_exit"],
            "guest_exit": azure_v3["guest_exit"],
            "last_native_arm": azure_v3["diagnostic"]["last_arm"],
            "error": error["stderr"].strip(),
        },
        "portable_file_controls": {
            "replay_seconds": elapsed,
            "negative_cases": len(fixture["rejections"]),
            "families": sorted(fixture["original_OCI_and_synthetic_Docker_and_nested_index"]),
        },
        "real_linux_peer": {
            "role": discovered["family"],
            "observed_utc": peer["observed_utc"],
            "runnable_id": discovered["runnable_id"],
            "config": discovered["config"],
            "ordered_diffids": len(discovered["diffids"]),
            "container_or_solver_started": False,
        },
        "production_image_and_25_step_return": stage35_portable_return(portable),
    }


def stage35_portable_return(portable):
    """Check the actual rerun of the pre-solver refusal against its signed package and native files."""
    run_dir = portable / "s35short-3f275a09addc4398"
    image = checked_json(
        run_dir / "image-preflight.json", "1f4c5b07cda0b5a59aab221f02f2153d4a74b1583db4f70e5ec6067858da594f"
    )
    claim = checked_json(
        run_dir / "single-return-claim.json", "eaf4cae9fcb9016c24731d5241379c38e3aeb3a05fc4e3d5496779f9b89a78a3"
    )
    proof = checked_json(
        portable / "coordinator-issue-20261129T2002Z/coordinator-physical-readback.json",
        "92112e747698718675fc29ce3e8eeba56e51bfef03b26cd76bc78f6e7f75f7b4",
    )
    paid = checked_json(
        run_dir / "financial-close/settled.json", "3a368c0756b7878f3bc6fbd09b24cb255f7a0567ce5b4b006a0020d6865a5366"
    )
    terminal = claim["terminal"]
    if not (
        image["passed"]
        and set(image["roles"]) == {"candidate", "stock"}
        and image["identity"] == terminal["identity"]
        and terminal["identity"]["run_id"] == paid["run_id"]
        and terminal["guest_exit"] == 0
        and terminal["idle_after_native"]
        and len(claim["files"]) == 46
        and paid["owner_error"] is None
        and proof["settlement"]["sha256"] == "3a368c0756b7878f3bc6fbd09b24cb255f7a0567ce5b4b006a0020d6865a5366"
    ):
        raise ValueError("The repaired Stage 35 launcher did not return three complete native runs.")
    for name, record in claim["files"].items():
        data = checked_bytes(run_dir / "return" / name, record["sha256"])
        if len(data) != record["bytes"]:
            raise ValueError(f"The returned file length differs for {name}.")
    measured = proof["measurements"]["measurement"]
    parity = proof["measurements"]["default_off_full_volume_parity"]
    if len(parity) != 7 or any(pair["stock"] != pair["off"] for pair in parity.values()):
        raise ValueError("Disabled solver controls lost native output parity.")
    arms = {}
    for role in ("stock", "off", "on"):
        directory = run_dir / "return" / role
        native = json.loads((directory / "native-receipt.json").read_bytes())
        ranks = json.loads((directory / "active-ranks.json").read_bytes())
        if native["code"] or native["steps"] != 25 or ranks["mpi_ranks"] != list(range(368)):
            raise ValueError(f"The {role} arm failed its rank or progress check.")
        readback = measured["measurements"][role]
        arms[role] = {
            "native_seconds": native["wall_s"],
            "worst_pressure_error_pa": readback["worst_error_pa"],
            "excursions_outside_250_pa": len(readback["outside_250_pa"]),
            "rotor_surface_min_k": readback["min_surface_K"]["0"],
        }
    return {
        "passed": True,
        "arms": arms,
        "machine_seconds": paid["inclusive_s"],
        "native_files": len(claim["files"]),
        "formal_arms": proof["formal_arms"],
    }


def rotor37_pressure_response():
    folder = HISTORICAL / "rotor37-fine-pressure-200-owner/r37peak-297d1faff40147f8"
    result = checked_json(
        folder / "scientific-result.json", "e53a56afa5f32773f7b9507cd4dbbefa865d85478946f338c42524a48edd599d"
    )
    channels = {"static_out_pa", "in_kg_s", "out_kg_s", "pr", "tr", "eta"}
    for role in ("baseline200", "changed200"):
        arm = result["arms"][role]
        prefix = arm["prefix"]
        if (
            result["completed_rows"][role] != 200
            or not arm["passed"]
            or not arm["physical_health"]
            or arm["native_resources"]["active_ranks"] != 368
            or prefix["rows"] != 50
            or prefix["max_abs_by_channel"] != dict.fromkeys(channels, 0)
        ):
            raise ValueError("Rotor 37 did not return both native runs with their original 50-row prefixes.")
    crossings = result["first_five_row_crossing"]
    snapshot = result["comparison"]["samples"]["200"]
    if (
        set(crossings) != channels
        or any(abs(snapshot["delta"][c]) <= result["empirical_floors"][c] for c in channels)
        or crossings["in_kg_s"] != {"direction": "increase", "update": 184}
        or result["comparison"]["settled_endpoint"] is not False
        or result["matched_flow_endpoint"] is not None
        or result["formal_score"] is not None
    ):
        raise ValueError("The measured pressure response or its scope changed.")
    return {
        "updates_in_each_arm": 200,
        "first_sustained_response_by_channel": crossings,
        "delta_at_update_200": snapshot["delta"],
        "noise_floors": result["empirical_floors"],
        "settled_flow_measured": False,
    }


def rotor37_coarse_recorder():
    base = (
        TAKEOVER
        / "failure-reproductions-20261129/rotor37/public-efficiency-diagnosis/independent-temperature-traverse/flow-match-search"
    )
    control = checked_json(
        base / "recorder-local-25-v2/results.json", "9ceb0d4a08e880dd9a0e3f5c309091177693074ed6496aff0b8a27b33711fb7e"
    )
    response = checked_json(
        base / "secant-pressure-25/run/result.json", "dd193c4e5ca6911bbd465162257b0671e7e87d442cb82fe8269d777edab42300"
    )
    if (
        not control["both_25_raw_bytes_identical"]
        or control["numeric_history_cells_checked"] != 1400
        or not response["actual_station_pressure_response"]
        or response["flow_direction"] != "unresolved"
        or response["full_target_pressure_reached"]
        or response["settled_experimental_match"]
    ):
        raise ValueError("The source-matched short pressure response or recorder control changed.")
    return {
        "identical_control_cells": control["numeric_history_cells_checked"],
        "same_donor_cells": control["native_mesh_cells"],
        "measured_transient_inlet_change_kg_s": response["corrected_inlet_change_kg_s"],
        "inlet_resolution_kg_s": response["direction_resolution_kg_s"],
        "outlet_responded": True,
        "full_target_reached": False,
        "first_full_target_and_hub_correction": rotor37_hub_response(base),
    }


def rotor37_hub_response(base):
    ramp = checked_json(
        base / "secant-full-target-302/run/descriptive-readback.json",
        "61049eca6e05b255c5356266059b47f7ecd68edefea1a5ac107b7fcbbf7fa77d",
    )
    limit = ramp["threshold_fraction"]
    if (
        not ramp["all_first_1400_cells_match"] or ramp["raw"]["rows"] != 302
        or limit != 0.002 or ramp["measured_fraction"] <= limit or ramp["eligible_healthy_full_target"]
        or ramp["settled_or_scored"]
    ):
        raise ValueError("The original full-pressure refusal or its native control changed.")
    root = base / "secant-mass-balance/constant-pressure/runs"
    profiles = {"original": "old", "corrected": "new"}
    pins = {
        "old2": "c3ad49a1bd4e2d698e6275c49acac9b32b49f5b9678c7870562f45d146b2d9f1",
        "new2": "002d19a61c8af4025e4f52682b121f14898d5c49cb43480b246a27afcaddd172",
        "old10": "6565c4e4ffb1b02972367b53d8cc3ed231bb218d99e9e0a7dd2976bd4540b1c9",
        "new10": "c881c828cb0b51ecb9b3a2dc25e8c6f4684396d88982eb29a36c4c39bf305973",
    }
    responses = {}
    for profile, prefix in profiles.items():
        two_rows = None
        responses[profile] = {}
        for count in (2, 10):
            name = f"{prefix}{count}"
            result = checked_json(root / name / "readback.json", pins[name])
            raw = result["raw"]
            history = checked_bytes(root / name / "peak/history.csv", raw["files"]["history.csv"])
            if count == 2:
                two_rows = history
            balance = raw["independent"]["leak_adjusted_mass_imbalance_fraction"]
            if (
                not history.startswith(two_rows) or raw["rows"] != count or not result["other_health_checks_pass"]
                or result["balance_pass"] != (balance <= limit) or result["balance_pass"] != (count == 10)
            ):
                raise ValueError(f"The native prefix or independent flow balance changed for {name}.")
            responses[profile][count] = {
                "hub_kg_s": result["native_hub_leak_kg_s"],
                "passage_imbalance_fraction": balance,
                "corrected_inlet_kg_s": raw["corrected_inlet_kg_s"],
            }
    requested = 0.0505
    gap_reduction = {}
    for n in (2, 10):
        original_error = abs(responses["original"][n]["hub_kg_s"] - requested)
        corrected_error = abs(responses["corrected"][n]["hub_kg_s"] - requested)
        gap_reduction[n] = 1 - corrected_error / original_error
    if not all(improvement > 0 for improvement in gap_reduction.values()):
        raise ValueError("The public short native comparison no longer reproduces the measured inlet improvement.")
    return {
        "original_ramp_imbalance_fraction": ramp["measured_fraction"],
        "registered_limit_fraction": limit,
        "original_ramp_inlet_kg_s": ramp["corrected_inlet_at_302"],
        "requested_hub_kg_s": requested,
        "native_hub_error_reduction_fraction": gap_reduction,
        "paired_native_measurements": responses,
        "equilibrium_or_efficiency_qualified": False,
    }


def rotor37():
    score, remaining = case_score("rotor-37")
    efficiency, etime = run(TAKEOVER / "failure-reproductions-20261129/rotor37-peak-efficiency/read.py")
    loss, ltime = run(ROTOR / "loss_unit.py")
    gather, gtime = run(ROTOR / "gather_unit.py")
    if loss["roles"]["stock"]["exit_code"] == 0 or loss["roles"]["loss-fix"]["exit_code"] != 0:
        raise ValueError("The native loss defect or its repair did not reproduce.")
    cases = gather["native"]["cases"]
    for version in ("stock", "repair"):
        for ranks in ("1", "2"):
            sample = cases[version]["ranks"][ranks]
            for row in sample["calls"]:
                expected = 33024 * row["call"] if version == "stock" and row["rank"] else 0
                if row["outstanding_bytes"] != expected or not row["all_4128_public_synthetic_station_values_correct"]:
                    raise ValueError("The short MPI run did not reproduce the buffer or field control.")
            if {row["rank"] for row in sample["calls"]} != set(range(int(ranks))):
                raise ValueError("The short MPI run did not return every rank.")
    writer, wtime = run(HERE / "rotor37_writer.py")
    operating = runpy.run_path(str(HERE / "rotor37_operating_point.py"))["check"]()
    runtime_limits = []
    if not operating["screen_passed"]:
        runtime_limits.append("Single-row pressure selection or terminal operating-point rejection failed its controls.")
    if not writer["whole_run_memory_qualified"]:
        runtime_limits.append(
            "Fourth-grid full-length memory remains unmeasured. The short 368-rank binary-write test passed."
        )
    return (
        {
            "official_score": score,
            "single_row_operating_point": operating,
            "fine_pressure_response": rotor37_pressure_response(),
            "coarse_pressure_and_recorder": rotor37_coarse_recorder(),
            "fourth_grid_first_write": {"replay_seconds": wtime, **writer},
            "public_peak_efficiency": {
                "seconds": etime,
                "middle_pressure_effect": efficiency["middle_same_grid_efficiency_change"],
                "original_middle_to_fine_change": efficiency["middle_to_fine_efficiency_change"],
                "fine_12500_step_change": efficiency["fine_12500_step_efficiency_change"],
            },
            "compressor_loss": {"seconds": ltime, "unchanged_control_comparisons": loss["other_six_exact_pairs"]},
            "send_buffer_lifetime": {
                "seconds": gtime,
                "controls": "one-rank and two-rank compiled MPI, original and repaired",
            },
        },
        runtime_limits,
        remaining,
    )


def ls89():
    score, remaining = case_score("ls-89")
    development, seconds = run(TAKEOVER / "failure-reproductions-20261129/ls89/development.py")
    manufactured, mesh_seconds = run(HERE / "curve_resolution/reproduce.py")
    comparison = manufactured["experiment"]["cancelling"]
    if (
        not comparison["prior_resolved"]
        or comparison["candidate_resolved"]
        or comparison["oracle_failed_stations"] != 47
    ):
        raise ValueError("The curve with cancelling errors did not reproduce.")
    public, ptime = run(HERE / "historical_sources.py", "ls89-pointwise")
    cold, cold_seconds = run(TAKEOVER / "failure-reproductions-20261129/ls89/reynolds-short/read-native.py")
    if not (
        cold["owner_run_had_four_solver_calls"]
        and cold["reader_solver_calls"] == 0
        and all(
            row["numeric_values_matched"] == 344 and row["max_abs_difference"] == 0
            for row in cold["complete_numeric_prefix"].values()
        )
        and set(cold["complete_numeric_prefix"]) == {"original", "nominal"}
    ):
        raise ValueError("The native cold-start pair did not reproduce its controls.")
    ls_root = TAKEOVER / "failure-reproductions-20261129/ls89"
    warm, warm_seconds = run(
        ls_root / "mature-restart/warm-pilot.py",
        "read",
        "--out",
        str(ls_root / "mature-restart/native-warm-20261129T1921Z"),
        "--rows",
        "25",
    )
    stop, stop_seconds = run(ls_root / "stopping-controller/check.py")
    normal_stop = ls89_native_stop(ls_root / "native-settle-stop")
    repeat_folder = ls_root / "public-repeat"
    checked_bytes(repeat_folder / "sources.json", "d391cc5dcbb1d3bcb8fd08a45aa1e8bb7c9cab063ec6b0216db2dd3c5d47404d")
    checked_bytes(repeat_folder / "read.py", "cd287c19bf758d597d30d91a1a603a60a108ab30bd475a0cad6a8ddee72ee21f")
    repeat, repeat_seconds = run(repeat_folder / "read.py")
    aft = repeat["groups"]["aft_suction"]
    if (
        repeat["groups"]["all"]["points"] != 27
        or aft["points"] != 9
        or aft["repeat_rms"] >= 0.001
        or aft["original_to_prediction_rms"] < 0.03
        or aft["repeat_to_prediction_rms"] < 0.03
    ):
        raise ValueError("The independent public repeat no longer reproduces the aft blade-loading discrepancy.")
    monitor = stop["existing_D111_stop_file_replay"]
    if (
        warm["rows"] != 25
        or warm["exact_matched_history_cells_per_arm"] != 344
        or warm["decision"] != "below materiality in this short observation; stop"
        or stop["native_tests"]["true_8000_warm_mass"]["original_type_first_stop"] != -1
        or not monitor["real_old_mature"]["ok"]
        or monitor["real_cold_25"]["ok"]
    ):
        raise ValueError("The native warm pair or the changed-flow stopping control did not reproduce.")
    common = public["common_diagnostic"]
    if public["native_runtime_calls"] != 0 or public["joint_public_scorer_taps"]["on_common_domain"] != 27:
        raise ValueError("The archived public levels did not reproduce coverage of the measurement taps.")
    rig = ls89_public_rig(ls_root)
    station_reader = ls_root / "outlet-fig3/compare.py"
    checked_bytes(station_reader, "d6008704f5d636825f7f7bcaf23a02c30d1d62164bbf7c3d6cd66269325ae8bf")
    station, station_seconds = run(station_reader)
    levels = station["comparison_levels"]
    if (
        station["symbols"] != 24
        or station["solver_launches"] != 0
        or set(levels) != {"1", "0.8", "0.64"}
        or any(record["symbols_outside_even_with_graphical_radius"] != 10 for record in levels.values())
    ):
        raise ValueError("The published downstream pressure variation or its native station readback changed.")
    return (
        {
            "independent_public_repeat": {
                "replay_seconds": repeat_seconds,
                "groups": repeat["groups"],
                "worst_original": repeat["worst_original"],
            },
            "official_score": score,
            "public_MUR43_rig_and_loading": rig,
            "public_MUR43_station_variation": ls89_outlet_variation(ls_root),
            "public_MUR43_outlet_symbols": {
                "replay_seconds": station_seconds,
                "observed_Mach_range": station["experimental_Mach_range"],
                "readings": station["symbols"],
                "levels": levels,
            },
            "public_reynolds_cold_start": {
                "replay_seconds": cold_seconds,
                "four_native_arms_seconds": cold["sum_arm_wall_s"],
                "mach_rms_between_conditions_after_25_steps": cold["pair"]["25"]["blade_mach_rms"],
                "mach_rms_original_vs_settled_after_25_steps": cold["pair"]["25"]["rms_original_vs_settled"],
            },
            "public_reynolds_mature_start": {
                "replay_seconds": warm_seconds,
                "paired_rms_mach": warm["paired_rms_Mis"],
                "rms_including_observed_drift": warm["d_plus_w"],
                "decision": warm["decision"],
            },
            "stopping_rule": {
                "ordinary_native_return": normal_stop,
                "seconds": stop_seconds,
                "historical_rows": monitor["real_old_mature"]["rows"],
                "healthy_trace_first_qualified_after_rows": monitor["real_old_mature"]["rows_at_first_hit_or_total"],
                "accepted_changing_control": monitor["real_cold_25"]["ok"],
            },
            "public_pointwise_mesh": {
                "seconds": ptime,
                "shared_stations": common["points"],
                "unresolved": common["unresolved"],
                "experimental_taps_in_domain": public["joint_public_scorer_taps"]["on_common_domain"],
            },
            "manufactured_profile": {
                "seconds": mesh_seconds,
                "bad_stations": comparison["oracle_failed_stations"],
                "compared_stations": comparison["compared_stations"],
                "original_mesh_uncertainty": comparison["prior_u_numerical"],
                "candidate_mesh_uncertainty_max": comparison["candidate_max_pointwise_spatial_u"],
            },
            "surface_operator": {
                "seconds": seconds,
                "scope": development["scope"],
                "grids_checked": len(development["levels"]),
            },
        },
        [],
        remaining,
    )


def ls89_outlet_variation(root):
    figure = root / "outlet-fig3"
    for path, digest in (
        (figure / "pitch-difference/check.py", "cfd78cda06ec9d80bf6dcb403c52a29d899e29f6e76be02ba1bc07a0e2624715"),
        (figure / "external-predictions/read.py", "3b4a750470e49d43347ff1b52115d859c1fcc1a2451c7fd33f172e27653eae2d"),
        (figure / "external-predictions/blade-response/read-v3.py", "1ef372c774539e14f3bb9c01bd554f7767cc66f7c23e1f09c48556a45062ef1c"),
    ):
        checked_bytes(path, digest)
    pitch, pitch_time = run(figure / "pitch-difference/check.py")
    external, external_time = run(figure / "external-predictions/read.py")
    blade, blade_time = run(figure / "external-predictions/blade-response/read-v3.py")
    aft = blade["regions"]["aft"]
    aft_response = aft["compared"]["3PQE"]["upper"]["rms"]
    if (
        blade["experimental_blade_points_used"] or blade["score_assessed"]
        or aft["common_1601"] / 1601 < 0.98 or aft["grid_check"] > 0.0001
        or aft_response - 2 * blade["line_half_width_Mach"] <= 0.005
    ):
        raise ValueError("The independent computed blade response or its public graphical controls changed.")
    warm = checked_json(
        root / "outlet-pressure-response/native/comparison.json",
        "67d4f14c877a1bc6af2d55f8dd97ae117822bce3d7f46ee7bd572d4aeacb4085",
    )
    wave = checked_json(
        root / "outlet-pressure-response/propagation/native/result.json",
        "ee21b11cb0d9bdb355ea68b00ed563cc565108c94749a4eb9f36a0aeda49d6cd",
    )
    if (
        not wave["first_25_rows_exact"]
        or not wave["original_pilot_native_equal"]
        or wave["scorable"]
        or set(wave["stages"]) != {"99", "198", "297", "396", "399"}
        or any(abs(arm["station_span"]) >= 0.005 for t in wave["stages"].values() for arm in t.values())
    ):
        raise ValueError("The bounded pressure response changed on a captured native checkpoint.")
    long_domain = external["external"]["3LQR"]
    if (
        not pitch["controls"]
        or pitch["pairs"] != 180
        or any(row["pairs_exceeding"] != 52 for row in pitch["levels"].values())
        or max(map(abs, long_domain["OpenCAD_minus_external_endpoints"]["0.64"])) >= 0.00030
        or warm["scorable"]
        or not all(row["reached_exit"] for row in warm["comparison"].values())
    ):
        raise ValueError("The public cross-pitch, independent prediction, or signed pressure checks changed.")
    return {
        "replay_seconds": round(pitch_time + external_time + blade_time, 4),
        "public_measurement_span_lower_Mach": pitch["measured_span_lower"],
        "fine_minimum_span_multiplier": pitch["levels"]["0.64"]["minimum_amplitude_multiplier"],
        "independent_long_domain_range": long_domain["range"],
        "aft_blade_response_to_measured_outlet_Mach_RMS": aft_response,
        "aft_blade_response_to_mean_nonreflecting_outlet_Mach_RMS": aft["compared"]["3PQN"]["upper"]["rms"],
        "earliest_25_update_responses": warm["comparison"],
        "400_update_response": wave["stages"]["399"],
    }


def ls89_native_stop(folder):
    """Recheck actual early-stop output and its unqualified short control."""
    measured = {}
    for name, digest, expected_rows in (
        ("pilot", "78b5a8e1d16705adff101796d21384f9c8a0f51082658c21540a507f5ed550cb", 25),
        ("run", "9d5b4e68a59fc758dddfd1c87145ef2a7080ef17341f5aa32008a01dd2113e4d", 3414),
    ):
        result = checked_json(folder / name / "result.json", digest)
        if set(result["outputs"]) != {"done.json", "history.csv", "restart.dat", "surface_flow.dat", "run.cfg"}:
            raise ValueError("Incomplete public cascade handback.")
        for filename, pin in result["outputs"].items():
            checked_bytes(folder / name / "MUR43" / filename, pin)
        done = json.loads((folder / name / "MUR43/done.json").read_bytes())
        if (
            result["rows"] != expected_rows
            or done["ranks"] != 3
            or done["retries"]
            or done["code"]
            or done["settle_stops"] != result["settle_stops"]
            or done["seconds"] != result["native_seconds"]
            or [s["settled_at"] for s in done["settle_stops"]] != ([] if name == "pilot" else [3400])
        ):
            raise ValueError("The ordinary LS-89 supervisor or its completed native return changed.")
        measured[name] = {
            "rows": expected_rows,
            "native_seconds": done["seconds"],
            "container_seconds": result["container_seconds"],
            "blade_mach_rms_to_original_8000": result["wall_mach_rms_to_original"],
            "settle_decision": done["settle_stops"],
        }
    return measured


def ls89_public_rig(ls_root):
    """Exercise the public signed blade shape and every alignment of the independent downstream rig array."""
    shape, shape_seconds = run(ls_root / "public-shape/check.py")
    rig, rig_seconds = run(ls_root / "public-accuracy-diagnosis/read.py")
    saved = checked_json(
        ls_root / "public-accuracy-diagnosis/readback.json",
        "5d0342748984aedea8d0f9b08ef157f75dcbd989bca6204f55d8f79227ef4066",
    )
    if rig != saved:
        raise ValueError("The independent public MUR43 rig reconstruction changed.")
    curve = checked_json(
        ls_root / "public-shape/result.json", "61bb84f9d8ad3559a0d2a7dad3319122208a9aa7a02dc77529975410c84de10a"
    )
    if any(
        shape[key] != curve[key] for key in ("signed_taps", "groups", "criterion_sha256", "redundant_measured_operator")
    ):
        raise ValueError("The public signed blade residual or pressure reconstruction changed.")
    fine = rig["levels"]["0.64"]
    array = fine["discrete_rig_readbacks"]["27"]
    lo, hi = array["mean_of_individual_exit_Mis"]["equal"]
    taps = shape["signed_taps"]
    if not (len(taps) == 27 and len(rig["levels"]) == 3 and array["taps"] == 27 and lo < 0.840 < hi):
        raise ValueError("The modeled rig array no longer brackets the measured MUR43 operating point.")
    return {
        "replay_seconds": round(shape_seconds + rig_seconds, 4),
        "shared_blade_taps": len(taps),
        "blade_Mach_RMS": shape["scorer_rms"],
        "squared_error_share_strict_positive_suction": sum(e**2 for s, e in taps if s > 0) / sum(e**2 for _, e in taps),
        "station_origins_segments": array["segments_checked"],
        "fine_27_tap_mean_exit_Mach_range": [lo, hi],
        "public_operating_point_exit_Mach": 0.840,
        "inlet_total_pressure_readback_effect_on_blade_Mach_RMS": fine[
            "total_pressure_reference_effect_on_blade_Mis_rms"
        ],
        "native_launches": 0,
    }


def require_witness(ok, reason):
    if not ok:
        raise ValueError(reason)


def verified_module(path, pin):
    # Execute the exact checked reader bytes. User-supplied implementation files are only hashed.
    namespace = {"__name__": "verified_preflight_reader", "__file__": str(path)}
    exec(compile(checked_bytes(path, pin), str(path), "exec"), namespace)  # noqa: S102 — only digest-pinned reader bytes
    return namespace


def rotor_writer_preflight(archive_root=ROOT):
    historical = archive_root / HISTORICAL.relative_to(ROOT)
    original = "72ff0550267b8826ea9905c1a4bccb2a8a03dda3bcbb36adf91be73ddb83e190"
    repair = "8ae610c415a6c9bc0fe210fee24af6c80f29800be1e1a09bc184bf19406fcd73"
    old = verified_module(historical / "rotor37-short-writer-profile/writer.py", original)
    new = verified_module(historical / "rotor37-short-writer-profile-v2/writer.py", repair)
    folder = historical / "rotor37-short-writer-owner-v2/r37peak-389caabfdc5d4f9d"
    checked_bytes(folder / "input/writer.py", repair)
    hook = "cd7ca3fc5a8640e6670580eb3e5741d0337f4b00b8f45b5343568f8977d969b8"
    checked_bytes(folder / "input/write-watch.so", hook)
    result = checked_json(
        folder / "scientific-result.json", "1525534b475d531dbf49a5b6689b0dfe02a21305eb05db8ec4acd8290523197f"
    )
    short = checked_json(folder / "preflight25.json", result["preflight25_receipt_sha256"])
    manifest = checked_json(folder / "peak-return/manifest.json", result["candidate_manifest_sha256"])
    observer = checked_json(folder / "peak-return/observer.json", manifest["files"]["observer.json"]["sha256"])
    issue25 = checked_json(
        folder / "preflight25-issue.json", "e29e8829ac6a44ee4ee9297742c90f7ee064ccc0f5a814d4dc31d401deb94efd"
    )
    issue50 = checked_json(
        folder / "peak-issue.json", "adb5bdb4a4e1637d3f8ad0d0b1ab5be5b8d8fa1565cc8f2076213d04d010ee5a"
    )
    require_witness(
        short["issue"] == issue25
        and observer["issue"] == manifest["issue"] == issue50
        and issue25["rows"] == 25
        and issue50["rows"] == 50
        and issue25["condition"] == issue50["condition"] == "peak"
        and all(
            issue25[key] == issue50[key]
            for key in ("run_id", "vm_uuid", "boot_id", "mesh_sha256", "seed_sha256", "binary_sha256")
        )
        and all(v["writer"]["attestation"]["mapped_library_sha256"] == hook for v in (short, observer)),
        "Crossed Rotor occurrence, condition or mapped writer hook.",
    )
    for phase, args, row in (
        ("validate_preflight", (short, issue25), 24),
        ("observer_check", (observer, "held50", manifest["files"]), 49),
    ):
        try:
            old[phase](*args)
        except ValueError as exc:
            require_witness(
                str(exc) == "missing, repeated, or out-of-order writer event", "Wrong original writer failure."
            )
        else:
            raise ValueError("The original receiver accepted the genuine five-event tape.")
        require_witness(new[phase](*args)["row"] == row, "Repaired receiver failed the actual native writer row.")
    reader = verified_module(
        HERE / "rotor37_writer.py", "ab0ddeda68f041f52dfca8d129043fee6550747acd663bb18ed48450d8a5f67e"
    )
    # The pinned legacy reader takes its data directory from its private module namespace.
    reader["RUN"] = folder
    measured = reader["read"]()
    require_witness(
        set(result["science_files"]) == {"run.cfg", "history.csv", "surface_flow.dat", "restart.dat"}
        and measured["native_ranks"] == 368
        and result["all_ranks_observed_during_writer"] is True,
        "Missing healthy stock comparison or native rank observations.",
    )
    return {
        "original_sha256": original,
        "repaired_sha256": repair,
        "condition": "Public fourth-grid Rotor 37 peak, 368 ranks, binary volume writes at updates 25 and 50.",
        "original_failure": "The original receiver rejects both genuine five-event writes because it requires a sixth surface MPI-close event.",
        "healthy_control": "The repaired receiver accepts both writes and four science-file hashes match stock.",
        "occurrence": folder.name,
        "native_measurements": measured,
        "source_bound_native_returns": {
            "held50": {"return_sha256": result["candidate_manifest_sha256"], "solver_sha256": issue50["binary_sha256"],
                       "output_sha256": manifest["files"]["history.csv"]["sha256"]},
            "preflight25": {"return_sha256": result["preflight25_receipt_sha256"], "solver_sha256": short["executable_sha256"],
                            "output_sha256": short["files"]["history.csv"]["sha256"]},
        },
        "remaining_qualification": "Whole-run memory, ordinary lower-grid retention and formal score are outside this short check.",
    }


def stage_image_preflight(archive_root=ROOT):
    pressure = archive_root / PRESSURE.relative_to(ROOT)
    original = "4f46728fdf9e15cd64e29f6b2e8a98820fde0c937ff39dea2f9a1422e24821f5"
    repair = "78f79faa2848b6aa44c203ea225e99b18fc03aba5b355a0e80b2269a4901a5f0"
    prior = pressure / "amd64-short-guest-entry-diagnosis"
    portable = pressure / "amd64-short-portable-image-discovery"
    folder = portable / "s35short-3f275a09addc4398"
    checked_bytes(prior / "image-adapter/image_adapter.py", original)
    checked_bytes(portable / "image-adapter/image_adapter.py", repair)
    failure = checked_json(
        prior / "s35short-2934d3da943c4035/guest-entry-evidence.json",
        "1cebeda051f086f9327ed41fd4f161295f4b732f3ff2f12e361ca179c74ef5a0",
    )
    error = json.loads(base64.b64decode(failure["diagnostic"]["stderr"]["docker_error_tail_b64"], validate=True))
    require_witness(
        failure["diagnostic"]["adapter_sha256"] == original
        and failure["diagnostic"]["last_arm"] is None
        and failure["image_load_exit"] == 0
        and failure["guest_exit"] == 1
        and error["operation"] == "image"
        and error["returncode"] == 1
        and "No such image: sha256:6ee329946ffb0b978dc56aa96628f7624213d2b3d10babf06ed08c13fc2c6d03" in error["stderr"],
        "Different original guest failure.",
    )
    gate = checked_json(
        folder / "image-preflight.json", "1f4c5b07cda0b5a59aab221f02f2153d4a74b1583db4f70e5ec6067858da594f"
    )
    claim = checked_json(
        folder / "single-return-claim.json", "eaf4cae9fcb9016c24731d5241379c38e3aeb3a05fc4e3d5496779f9b89a78a3"
    )
    terminal, ident = claim["terminal"], claim["identity"]
    boot = checked_json(
        folder / "independent-boot.json", "16ac293f8871b987ac4c24cb348683b72cbbdcdb02ddd633ab759df3842651fd"
    )
    require_witness(
        boot["azure"]["vmId"] == boot["ssh"]["imds"]["vmId"] == ident["vm_uuid"]
        and boot["azure"]["size"] == boot["ssh"]["imds"]["vmSize"] == "Standard_HB368rs_v5"
        and boot["azure"]["region"] == boot["ssh"]["imds"]["location"] == "eastus"
        and boot["ssh"]["boot_id"] == ident["boot_id"],
        "Unverified production VM or boot for the short image check.",
    )
    package = checked_json(
        pressure / "amd64-short-per-machine/coordinator-staging-20261129T1853Z/pack/package.json",
        ident["package_sha256"],
    )
    require_witness(
        gate["identity"] == terminal["identity"] == ident
        and ident["run_id"] == folder.name
        and ident["package_sha256"] == failure["identity"]["package_sha256"]
        and gate["observed_boot_id"] == ident["boot_id"]
        and gate["adapter_sha256"] == terminal["diagnostic"]["adapter_sha256"] == repair
        and gate["passed"] is True
        and terminal["native_started"] is True
        and terminal["idle_after_native"] is True
        and gate["image_load_exit"] == terminal["guest_exit"] == 0
        and claim["control_error"] is None,
        "Missing matched native terminal or portable image preflight.",
    )

    def returned(name):
        return checked_json(folder / "return" / name, claim["files"][name]["sha256"])

    parity = returned("default-parity.json")
    fields = {"history.csv", "history_0.csv", "history_1.csv", "surface_flow_0.dat", "surface_flow_1.dat"}
    volumes = {"restart_0.dat", "restart_1.dat"}
    require_witness(set(parity) == fields | volumes, "Incomplete stock versus off control.")
    for role in ("stock", "off", "on"):
        family = "stock" if role == "stock" else "candidate"
        image = package["images"][family]
        early = gate["roles"][family]
        host = returned(f"{role}/host.json")
        active = returned(f"{role}/active-ranks.json")
        native = returned(f"{role}/native-receipt.json")
        final = returned(f"{role}/final-volumes.json")
        proof = host["local_image_proof"]
        require_witness(
            host["role"] == role
            and host["vm_uuid"] == ident["vm_uuid"]
            and all(
                r["boot_id"] == ident["boot_id"] and r["issue_id"] == host["issue_id"]
                for r in (host, active, native, final)
            )
            and host["runtime_source"]["adapter_sha256"] == repair
            and host["runtime_source"]["original_node_sha256"] == package["scripts"]["node.py"]
            and host["runtime_source"]["effective_node_sha256"]
            == "4bd2427f9aa754d6fee1845262c4e325d41df104d6e18095040d89c506f9e740"
            and host["runtime_source"]["package_sha256"] == host["package_sha256"] == ident["package_sha256"]
            and host["image"] == image
            and early["config"] == proof["config"] == image["config"]
            and early["runnable_id"] == proof["runnable_id"]
            and host["docker_manifest"] in proof["descriptor_chain"]
            and proof["descriptor_chain"] == early["descriptor_chain"]
            and early["descriptor_chain"][-1] == image["config"]
            and early["elf_observed"] == proof["elf_observed"] == native["solver_sha256"] == image["elf"]
            and native["runtime_image"] == image["image"]
            and native["code"] == 0
            and native["pressure_pa"] == 100000
            and native["steps"] == final["rows"] == 25
            and active["mpi_ranks"] == list(range(368))
            and active["rank_activity"]["cpu_active_ranks"] == 368
            and set(native["files"]) == fields
            and set(final["files"]) == volumes,
            f"Incomplete or crossed native image, rank or role proof for {role}.",
        )
        for name in fields:
            rec = native["files"][name]
            path = f"{role}/case/{name}"
            require_witness(rec == claim["files"][path], f"Crossed native return: {path}")
            checked_bytes(folder / "return" / path, rec["sha256"])
        if role in ("stock", "off"):
            for name, rec in {**native["files"], **final["files"]}.items():
                expected = rec if name in volumes else rec["sha256"]
                require_witness(parity[name]["stock"] == parity[name]["off"] == expected, "Stock/off parity changed.")
    return {
        "original_sha256": original,
        "repaired_sha256": repair,
        "condition": "Public Stage 35 at 100000 Pa on native AMD64, 368 ranks, 25 updates per arm.",
        "original_failure": error["stderr"].strip(),
        "healthy_control": "Stock and disabled-candidate returns match for all seven enrolled scientific files.",
        "occurrence": folder.name,
        "verified_native_roles": ["stock", "off", "on"],
        "source_bound_native_returns": {
            role: {"return_sha256": claim["files"][role + "/native-receipt.json"]["sha256"],
                   "solver_sha256": package["images"]["candidate"]["elf"],
                   "output_sha256": claim["files"][role + "/case/history.csv"]["sha256"]}
            for role in ("off", "on")
        },
        "remaining_qualification": "The first pressure excursion, full-length pressure response and official performance are separate tests.",
    }


SHORT_PREFLIGHTS = {"rotor37-first-write": rotor_writer_preflight, "stage35-portable-images": stage_image_preflight}


def short_preflight(names, implementation, archive_root=ROOT):
    reports = {}
    codes = []
    for name in names:
        try:
            evidence = SHORT_PREFLIGHTS[name](archive_root)
            selected = (
                hashlib.sha256(implementation.read_bytes()).hexdigest()
                if implementation
                else evidence["repaired_sha256"]
            )
            if selected == evidence["repaired_sha256"]:
                status, code = "verified", 0
            elif selected == evidence["original_sha256"]:
                status, code = "failed", 1
            else:
                raise ValueError(f"No source-matched native evidence for implementation SHA-256 {selected}.")
            reports[name] = {"status": status, "implementation_sha256": selected, **evidence}
        except (OSError, KeyError, IndexError, TypeError, ValueError, AssertionError, RuntimeError) as exc:
            code = 2
            reports[name] = {"status": "unavailable", "reason": str(exc) or type(exc).__name__}
        codes.append(code)
    print(
        json.dumps(
            {
                "preflights": reports,
                "short_preflight_clear": max(codes) == 0,
                "full_release_assessed": False,
                "full_length_qualification_assessed": False,
                "official_score_assessed": False,
            },
            indent=2,
            allow_nan=False,
        )
    )
    return max(codes)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    lanes = {"stage-35": stage35, "rotor-37": rotor37, "ls-89": ls89}
    parser.add_argument("--case", choices=lanes, action="append", help="Run only this case. Can be repeated.")
    parser.add_argument(
        "--edition",
        nargs=3,
        action="append",
        metavar=("CASE", "ARCHIVE", "MANIFEST_SHA256"),
        help="Evaluate the truth result of another sealed edition after running the historical regressions for that case.",
    )
    parser.add_argument(
        "--report-only",
        action="store_true",
        help="Succeed if the evidence was reproduced, even with open physical failures.",
    )
    parser.add_argument(
        "--preflight",
        choices=SHORT_PREFLIGHTS,
        action="append",
        help="Check one source-matched short native repair using its enrolled file evidence. Repeatable.",
    )
    parser.add_argument(
        "--implementation",
        type=Path,
        help="With one --preflight, test whether this implementation file is covered by its native evidence.",
    )
    parser.add_argument("--archive-root", type=Path, help="With --candidate or --preflight, checkout holding the original results and pinned historical support files.")
    parser.add_argument("--candidate", type=Path, help="Run the selected short checks on artifacts in this JSON manifest.")
    parser.add_argument("--control", action="append", help="With --candidate, select a named short control. Repeatable.")
    parser.add_argument("--fail-fast", action="store_true",
                        help="With --candidate, stop at the first failed, missing or unreadable check and list the rest.")
    args = parser.parse_args()
    if args.archive_root is not None:
        if not (args.candidate or args.preflight):
            parser.error("--archive-root requires --candidate or --preflight.")
        args.archive_root = args.archive_root.resolve()
        if not (args.archive_root / "results").is_dir():
            parser.error("--archive-root must contain the original results directory.")
    if args.fail_fast and not args.candidate:
        parser.error("--fail-fast requires --candidate.")
    if args.control and not args.candidate:
        parser.error("--control requires --candidate.")
    if args.candidate and (args.preflight or args.report_only or args.implementation):
        parser.error("Candidate checks report their actual exits; use --control to select one.")
    if args.preflight:
        if args.case or args.edition or args.report_only:
            parser.error("--preflight is independent of --case, --edition and --report-only.")
        names = list(dict.fromkeys(args.preflight))
        if args.implementation and len(names) != 1:
            parser.error("--implementation requires exactly one named preflight.")
        return short_preflight(names, args.implementation, args.archive_root or ROOT)
    if args.implementation:
        parser.error("--implementation requires one named --preflight.")
    selected = dict.fromkeys(args.case or lanes)
    editions = {}
    for name, archive, digest in args.edition or []:
        if name not in selected or name in editions:
            parser.error("Each --edition must identify a unique selected case.")
        editions[name] = (archive, digest)
    if args.candidate:
        # Also support python -I, which does not add this script's directory to sys.path.
        sys.path.insert(0, str(HERE))
        import candidate_controls

        checks = set(args.control or [])
        known = {control for case in selected for control in candidate_controls.CONTROLS[case]}
        if checks - known:
            parser.error(f"Unknown control for the selected cases. Choose from {', '.join(sorted(known))}.")
        return candidate_controls.run(args.candidate, selected, checks, editions, case_score,
                                      fail_fast=args.fail_fast, archive_root=args.archive_root)
    started = time.monotonic()
    results = {}
    for name in selected:
        try:
            measurements, open_diagnostics, archived_score_failures = lanes[name]()
            remaining = open_diagnostics + archived_score_failures
            results[name] = {"measurements": measurements, "open": remaining}
            if name in editions:
                archive, pin = editions[name]
                candidate, current = case_score(name, "--archive", archive, "--manifest-sha256", pin)
                results[name].update(
                    historical_edition_open=remaining, selected_edition=candidate, open=open_diagnostics + current
                )
        except (OSError, KeyError, ValueError, AssertionError, RuntimeError, subprocess.TimeoutExpired) as exc:
            results[name] = {"unavailable": str(exc) or type(exc).__name__}
    unavailable = any("unavailable" in value for value in results.values())
    clear = not unavailable and not any(value.get("open") for value in results.values())
    print(
        json.dumps(
            {
                "cases": results,
                "release_gate_clear": clear,
                "scope": "Selected case editions and their pinned development reproductions",
                "elapsed_seconds": round(time.monotonic() - started, 4),
            },
            indent=2,
            allow_nan=False,
        )
    )
    return 2 if unavailable else int(not clear and not args.report_only)


if __name__ == "__main__":
    sys.exit(main())
