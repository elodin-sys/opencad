"""Evaluate caller-supplied short-run artifacts through the existing diagnostic readers."""
import hashlib
import json
from pathlib import Path
import subprocess
import sys
import time

HERE = Path(__file__).resolve().parent
ROOT = HERE.parents[2]

# Each template passes every candidate input explicitly. No reader may use its archived default.
CONTROLS = {
    "stage-35": {
        "mature-peak-eight-update": ("stage35_five_update/mature_endpoint.py", "--packet", "{packet}",
                                     "--packet-sha256", "{packet_sha256}"),
        "five-update-tip-flow": ("stage35_five_update/check.py", "--packet", "{packet}",
                                 "--packet-sha256", "{packet_sha256}"),
        "nearstall-first-final": ("stage35_nearstall/paired.py", "--comparison", "{comparison}",
                                 "--comparison-sha256", "{comparison_sha256}"),
        "final-start": ("stage35_final_start.py", "--history", "{history}"),
        "periodic-leak-wall": ("stage35_periodic_leak/check.py", "--pair", "{pair}", "--pair-sha256", "{pair_sha256}"),
        "outlet-window": ("stage35_pressure_window.py", "--history", "{history}"),
        "pressure-repeat": ("stage35_pressure_repeat.py", "--candidate", "{directory}",
                            "--plan-sha256", "{plan_sha256}", "--handback-sha256", "{handback_sha256}"),
        "mature-interface": ("stage35_mature_interface/check.py", "--history", "{history}"),
        "paired-interface": ("stage35_mature_interface/paired.py", "--early", "{early}", "--mature", "{mature}"),
        "prepared-checkpoint": ("stage35_cloud_preflight.py", "--prepared", "{prepared}",
                                "--prepared-sha256", "{prepared_sha256}"),
        "checkpoint-temperature": ("stage35_thermal.py", "{rotor}", "{stator}", "--sha256",
                                   "{rotor_sha256}", "{stator_sha256}"),
        "final-entrance-packet": ("stage35_final_entrance/tool.py", "receive", "--packet", "{packet}",
                                  "--profile", "{profile}", "--profile-sha256", "{profile_sha256}",
                                  "--winning-final", "{winning_final}", "--winning-sha256", "{winning_sha256}"),
        "portable-images": ("run.py", "--preflight", "stage35-portable-images", "--implementation", "{implementation}"),
    },
    "rotor-37": {
        "steady-restart-pair": ("rotor37_restart_history/paired.py", "--comparison", "{comparison}",
                                "--comparison-sha256", "{comparison_sha256}"),
        "peak-pressure-ladder": ("public_cases.py", "--case", "rotor-37", "--design-limits", "--candidate", "{measurements}"),
        "hub-inlet": ("rotor37_hub_inlet/reproduce.py", "--profile", "corrected",
                      "--coarse", "{coarse}", "--middle", "{middle}"),
        "matched-thermal": ("rotor37_matched_thermal/reproduce.py", "--candidate-run", "{directory}",
                            "--elf-sha256", "{elf_sha256}"),
        "wall-startup": ("rotor37_wall_startup/check.py", "--level", "{level}", "--restart", "{restart}",
                         "--restart-sha256", "{restart_sha256}"),
        "moving-wall-step": ("rotor37_wall_startup/one_update.py", "--pair", "{pair}",
                             "--pair-sha256", "{pair_sha256}"),
        "first-write": ("run.py", "--preflight", "rotor37-first-write", "--implementation", "{implementation}"),
    },
    "ls-89": {
        "pressure-load": ("ls89_pressure_ports/check.py", "--candidate", "{index}",
                          "--candidate-sha256", "{index_sha256}", "--pressure-load"),
        "mean-heat-ladder": ("ls89_mean_heat/check.py", "--directory", "{directory}", "--manifest", "{manifest}",
                             "--manifest-sha256", "{manifest_sha256}"),
        "blade-mach-ladder": ("ls89_blade_ladder/check.py", "--candidate", "{ladder}", "--candidate-sha256", "{ladder_sha256}"),
        "outlet-station": ("public_cases.py", "--case", "ls-89", "--candidate", "{measurements}"),
    },
}
# Each of these reads a small saved history or numeric sample without opening a native mesh.
FIRST_CONTROL = {"stage-35": "final-start", "rotor-37": "peak-pressure-ladder", "ls-89": "outlet-station"}

# Historical readers still replay a supplied 100 kPa fine-grid final. That final is not the
# current method's operating point: a 100 to 90 kPa outlet sweep moved inlet flow by 0.00553%.
# A replacement packet must carry its own mesh, executable and flow-matched final.
FLOW_MATCHED_RESPECIFICATION = {
    "nearstall-first-final": (
        "Not a current-method baseline. Do not admit the deleted 100 kPa choke-line final. "
        "Require a prospectively enrolled near-stall final at the registered flow, with mesh and "
        "executable hashes supplied by that packet."
    ),
    "pressure-repeat": (
        "Not a current-method baseline. Do not repeat the 100000 Pa fine-peak discharge. "
        "The outlet-pressure window applies only to a flow-matched final whose mesh and solver "
        "identity travel with the packet."
    ),
    "final-entrance-packet": (
        "Not a current-method baseline. Do not bind the first-final entrance to the deleted "
        "100 kPa fine peak. A new entrance packet must carry its own mesh, executable and "
        "winning-final hashes."
    ),
}

# These gaps belong to the coverage of this command. None is an observed failure of a new candidate.
OUTSIDE_SHORT_CHECKS = {
    "stage-35": ["Near-stall behavior beyond the bounded first-final window", "All operating points and mesh levels"],
    "rotor-37": ["Peak efficiency and remaining required mesh-ladder quantities",
                 "Full-duration fourth-grid memory"],
    "ls-89": ["MUR43 and MUR47 experimental blade-loading comparisons", "Local and experimental heat-transfer comparisons"],
}
ERRORS = (ValueError, TypeError, OSError, subprocess.TimeoutExpired)


def fields(template):
    return [token[1:-1] for token in template[1:] if token.startswith("{")]


def run_control(template, inputs, directory, *, archive_root=None):
    names = fields(template)
    paired = template[0] == "stage35_mature_interface/paired.py"
    if (template[0] == "stage35_mature_interface/check.py" and isinstance(inputs, dict)
            and {"stock_history", "comparison", "comparison_sha256"}.intersection(inputs)):
        template += ("--stock-history", "{stock_history}", "--comparison", "{comparison}",
                     "--comparison-sha256", "{comparison_sha256}")
        names = fields(template)
    if template[0] == "stage35_thermal.py" and isinstance(inputs, dict):
        if "native_return" in inputs:
            template = ("stage35_five_update/checkpoint_custody.py", "--native-return", "{native_return}",
                        "--return-sha256", "{native_return_sha256}", "--sha256", "{rotor_sha256}", "{stator_sha256}")
            names = fields(template)
        for zone in ("rotor", "stator"):
            if set(inputs) == {zone, zone + "_sha256"}:
                template = ("stage35_one_zone_thermal.py", "--zone", zone, "{" + zone + "}",
                            "--sha256", "{" + zone + "_sha256}")
                names = fields(template)
                break
    if paired and isinstance(inputs, dict) and inputs.keys() <= set(names):
        # Assessment of the supplied state survives an absent companion row.
        selected = [template[0]]
        for name in names:
            if name in inputs:
                selected.extend((f"--{name}", "{" + name + "}"))
        template = tuple(selected)
        names = fields(template)
    if template[0] == "stage35_cloud_preflight.py" and isinstance(inputs, dict) and "predecessor" in inputs:
        template += ("--predecessor", "{predecessor}")
        names = fields(template)
    if not isinstance(inputs, dict) or set(inputs) != set(names):
        raise ValueError("Expected fields: " + ", ".join(names))
    values = {}
    for name in names:
        value = inputs[name]
        if not isinstance(value, str) or not value:
            raise ValueError(f"Expected a nonempty string for {name}")
        # Pin syntax and scientific eligibility belong to the underlying verifier.
        values[name] = value if name.endswith("_sha256") else str((directory / value).resolve(strict=not paired))
    script = template[0]
    if archive_root is not None and script == "stage35_cloud_preflight.py":
        script = "stage35_archived_checkpoint.py"
    argv = [sys.executable, "-IB", str(HERE / script), *(token.format(**values) for token in template[1:])]
    if archive_root is not None and template[0] in {"stage35_cloud_preflight.py", "run.py"}:
        argv.extend(("--archive-root", str(archive_root.resolve())))
    process = subprocess.run(argv, cwd=ROOT, capture_output=True, text=True, timeout=300, check=False)
    try:
        evidence = json.loads(process.stdout)
    except ValueError:
        raise ValueError(process.stderr.strip()[-1200:] or "Verifier did not return a JSON report") from None
    status = {0: "passed", 1: "failed", 2: "unavailable"}.get(process.returncode, "unavailable")
    return {"status": status, "reader_exit": process.returncode, "evidence": evidence}


def evaluate(path, cases, checks, editions, score, *, fail_fast=False, archive_root=None):
    raw = path.read_bytes()
    manifest = json.loads(raw)
    if not isinstance(manifest, dict) or set(manifest) - {"candidate", "controls"}:
        raise ValueError("Expected a JSON object with controls and an optional candidate label")
    if "candidate" in manifest and not isinstance(manifest["candidate"], str):
        raise ValueError("Expected a text candidate label")
    supplied = manifest.get("controls")
    if not isinstance(supplied, dict) or set(supplied) - CONTROLS.keys():
        raise ValueError("Unknown candidate machine or invalid controls")
    for case, group in supplied.items():
        if not isinstance(group, dict) or set(group) - CONTROLS[case].keys():
            raise ValueError(f"Unknown control or invalid entries for {case}")
    counts = dict(selected=0, passed=0, failed=0, missing=0, unavailable=0, not_run=0)
    report = {"candidate": manifest.get("candidate"), "manifest_sha256": hashlib.sha256(raw).hexdigest(),
              "short_check_counts": counts,
              "cases": {}, "failed": [], "missing_or_unavailable": [],
              "campaign_short_qualification": "not assessed", "full_release_assessed": False, "spending_authorized": False}
    if archive_root is not None:
        report["archive_root"] = str(archive_root.resolve())
    if fail_fast:
        report.update(stopped_at=None, not_run=[])
    for case in cases:
        selected = [key for key in CONTROLS[case] if not checks or key in checks]
        counts["selected"] += len(selected)
        if fail_fast and FIRST_CONTROL[case] in selected:
            selected.remove(FIRST_CONTROL[case])
            selected.insert(0, FIRST_CONTROL[case])
        result = {"controls": {}, "outside_short_checks": OUTSIDE_SHORT_CHECKS[case]}
        report["cases"][case] = result
        for key in selected:
            if report.get("stopped_at"):
                report["not_run"].append(f"{case}/{key}")
                counts["not_run"] += 1
                continue
            group = supplied.get(case, {})
            if key not in group:
                answer = {"status": "missing", "expected_fields": fields(CONTROLS[case][key])}
            else:
                started = time.monotonic()
                try:
                    template = CONTROLS[case][key]
                    inputs = group[key]
                    if key == "five-update-tip-flow" and isinstance(inputs, dict) and "nominal_mesh" in inputs:
                        # A changed mesh has different input hashes. This diagnostic reads its
                        # signed field reductions; campaign qualification still verifies native job outputs.
                        template = ("stage35_five_update/nominal_pair.py", "--candidate", "{nominal_mesh}",
                                    "--measurements-sha256", "{measurements_sha256}")
                    answer = run_control(template, inputs, path.resolve().parent, archive_root=archive_root)
                except ERRORS as exc:
                    answer = {"status": "unavailable", "reason": str(exc)}
                answer["wall_seconds"] = round(time.monotonic() - started, 4)
            if case == "stage-35" and key in FLOW_MATCHED_RESPECIFICATION:
                answer["current_method_baseline"] = False
                answer["specification"] = FLOW_MATCHED_RESPECIFICATION[key]
            result["controls"][key] = answer
            counts[answer["status"]] += 1
            if answer["status"] == "failed":
                report["failed"].append(f"{case}/{key}")
            elif answer["status"] != "passed":
                report["missing_or_unavailable"].append(f"{case}/{key}")
            if fail_fast and answer["status"] != "passed":
                report["stopped_at"] = f"{case}/{key}"
        if case in editions and report.get("stopped_at"):
            report["not_run"].append(f"{case}/official-score")
            result["official_score"] = {"status": "not run"}
        elif case in editions:
            archive, pin = editions[case]
            try:
                evidence, failures = score(case, "--archive", archive, "--manifest-sha256", pin)
                result["official_score"] = {"evidence": evidence, "failed_checks": failures}
                if failures:
                    report["failed"].append(f"{case}/official-score")
                    if fail_fast:
                        report["stopped_at"] = f"{case}/official-score"
            except (ValueError, TypeError, OSError, subprocess.TimeoutExpired, KeyError, AssertionError, RuntimeError) as exc:
                result["official_score"] = {"status": "unavailable", "reason": str(exc)}
                report["missing_or_unavailable"].append(f"{case}/official-score")
                if fail_fast:
                    report["stopped_at"] = f"{case}/official-score"
        else:
            result["official_score"] = {"status": "not requested"}
    code = 2 if report["missing_or_unavailable"] else int(bool(report["failed"]))
    report["selected_checks_passed"] = code == 0
    return code, report


def run(path, cases, checks, editions, score, *, fail_fast=False, archive_root=None):
    start = time.monotonic()
    try:
        code, report = evaluate(path, cases, checks, editions, score, fail_fast=fail_fast, archive_root=archive_root)
    except ERRORS as exc:
        code, report = 2, {"status": "unavailable", "reason": str(exc),
                           "campaign_short_qualification": "not assessed", "full_release_assessed": False, "spending_authorized": False}
    report["elapsed_seconds"] = round(time.monotonic() - start, 4)
    print(json.dumps(report, indent=2, allow_nan=False))
    return code
