"""Replay the independently enrolled three-machine short controls before ordinary production."""

import argparse
import csv
import hashlib
import json
import math
import re
import sys
from pathlib import Path

import yaml

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE))
import candidate_controls as readers
from stage35_restart_history import qualification as stage_restart

ROOT = HERE.parents[2]
LOG = ROOT / "truth/calibration-log.yaml"
ROLES = {"repair", "healthy"}
COARSE_WALL_CLAIM = "stage-35/coarse-wall-temperature"


def require(value, reason):
    if not value:
        raise ValueError(reason)


def digest(value):
    require(isinstance(value, str) and re.fullmatch("[0-9a-f]{64}", value), "Expected a SHA-256 digest")
    return value


def sha(path):
    with path.open("rb") as stream:
        return hashlib.file_digest(stream, "sha256").hexdigest()


def pinned(directory, ref):
    path = (directory / ref["path"]).resolve(strict=True)
    require(sha(path) == digest(ref["sha256"]), f"Changed file {path}")
    return path


def json_record(path, pin):
    raw = path.read_bytes()
    require(hashlib.sha256(raw).hexdigest() == digest(pin), f"Changed file {path}")
    return json.loads(raw)


def stage_precursor(plan, earlier_rows):
    if (
        not isinstance(plan, dict)
        or set(plan) != {"attempt", "method_sha256", "study_release_sha256", "calibration_entry_sha256"}
        or type(plan["attempt"]) is not int
        or plan["attempt"] < 1
    ):
        raise ValueError("Incomplete Stage 35 precursor registration")
    entry, method, study = (
        digest(plan[k]) for k in ("calibration_entry_sha256", "method_sha256", "study_release_sha256")
    )
    require(len({entry, method, study}) == 3, "Crossed Stage 35 precursor identities")
    matches = [r for r in earlier_rows if r.get("case") == "stage-35" and r.get("attempt") == plan["attempt"]]
    require(len(matches) == 1, "Stage 35 native precursor requires its own prior coordinator registration")
    row = matches[0]
    canonical = json.dumps(row, sort_keys=True, separators=(",", ":"), default=str, allow_nan=False).encode()
    # This is the calibration entry digest and prospective 'change' field used by the original Stage issuer.
    change_digests = set(re.findall(r"(?<![0-9a-f])[a-f0-9]{64}(?![0-9a-f])", row.get("change", "")))
    require(
        hashlib.sha256(canonical).hexdigest() == entry and {method, study} <= change_digests,
        "Stage 35 precursor row does not prospectively bind this method and native release",
    )
    return earlier_rows.index(row)


def authority(release_pin, log=LOG):
    """Only coordinator records in the ordinary calibration log can supply these two independent pins."""
    digest(release_pin)
    issued = returned = None
    later_issues = {}
    try:
        rows = yaml.safe_load(log.read_bytes())["entries"]
    except yaml.YAMLError as exc:
        raise ValueError("Unreadable coordinator calibration log") from exc
    for index, row in enumerate(rows):
        entry = row.get("campaign_short_release")
        if entry and entry["sha256"] == release_pin:
            require(issued is None and not row.get("campaign_short_return"), "Ambiguous prospective enrollment")
            issued = entry
            document = json_record(ROOT / issued["path"], release_pin)
            claim = document.get("repair_claims", {}).get(stage_restart.CLAIM, {})
            if "precursor" in claim:
                stage_precursor(claim["precursor"], rows[:index])
            if "precursors" in claim:
                from stage35_restart_history.sst_checkpoint import precursor_pair

                writer_index, control_index = [stage_precursor(study, rows[:index]) for study in precursor_pair(claim)]
                require(writer_index < control_index, "The checkpoint study must precede the ordinary control")
        review = row.get("campaign_short_return")
        if review and review["release_sha256"] == release_pin:
            require(issued is not None and returned is None, "Missing prior release or ambiguous independent readback")
            returned = review
        actual = row.get("campaign_short_issue")
        if actual and actual["release_sha256"] == release_pin:
            require(returned is not None and actual["case"] in readers.CONTROLS, "Later issue lacks a reviewed release")
            key = (actual["case"], digest(actual["sha256"]))
            require(key not in later_issues, "Duplicated later issue enrollment")
            later_issues[key] = digest(actual["producer_sha256"])
    require(issued and returned, "No prospectively enrolled release and independently collected return for this digest")
    return ROOT / issued["path"], ROOT / returned["path"], digest(returned["sha256"]), later_issues


def value_at(document, keys):
    require(isinstance(keys, list) and keys, "A native receipt field path is required")
    for key in keys:
        document = document[key]
    return document


def measurement_sha256(evidence):
    # Existing readers sometimes include their own wall clock. No scientific field is rounded or dropped.
    def stable(value):
        if isinstance(value, dict):
            return {k: stable(v) for k, v in value.items() if k != "elapsed_seconds"}
        if isinstance(value, list):
            return [stable(v) for v in value]
        return value

    data = json.dumps(stable(evidence), allow_nan=False, sort_keys=True, separators=(",", ":")).encode()
    return hashlib.sha256(data).hexdigest()


EMBEDDED_HEALTHY = {"portable-images", "first-write", "moving-wall-step", "steady-restart-pair", "nearstall-first-final"}


def candidate_outputs(reader, inputs, directory, evidence):
    """Enumerate *every* candidate-producing arm of this reader; original comparisons keep their own identities."""

    def doc(key):
        return json.loads((directory / inputs[key]).read_bytes())

    def direct(*keys):
        return {key: sha(directory / inputs[key]) for key in keys}

    if reader == "mature-interface" and "comparison" in inputs:
        return evidence["native_output_sha256"]
    if reader in {"final-start", "mature-interface", "outlet-window"}:
        return direct("history")
    if reader == "paired-interface":
        return direct("early", "mature")
    if reader == "hub-inlet":
        return direct("coarse", "middle")
    if reader == "wall-startup":
        return {"restart": evidence["restart_sha256"]}
    if reader in {"checkpoint-temperature", "prepared-checkpoint"}:
        if reader == "prepared-checkpoint" and evidence.get("status") == "fresh_start":
            raise ValueError("Cold-start intake did not exercise the known checkpoint failure")
        return {zone: evidence[zone]["sha256"] for zone in ("rotor", "stator")}
    if reader == "moving-wall-step":
        return {role: evidence["arms"][role]["terminal_sha256"] for role in ("stock", "variant")}
    if reader == "periodic-leak-wall":
        return {"new": evidence["arms"]["new"]["terminal_sha256"]}
    if reader in {"matched-thermal", "five-update-tip-flow", "mature-peak-eight-update", "nearstall-first-final"}:
        return evidence["native_output_sha256"]
    if reader in {"blade-mach-ladder", "mean-heat-ladder"}:
        rows = evidence["native_sources" if reader == "blade-mach-ladder" else "levels"]
        values = {row["level"]: row["surface_sha256"] for row in rows}
        require(values.keys() == {"1", "0.8", "0.64"} and len(rows) == 3, "Need all three native surfaces")
        return values
    if reader in {"peak-pressure-ladder", "outlet-station"}:
        # The public summary contains numbers but no native provenance. Require each independently collected
        # per-level reduction to reproduce the exact row. The original source and reducer are reviewed at enrollment.
        return {row["level"]: measurement_sha256(row) for row in doc("measurements")["levels"]}
    if reader == "steady-restart-pair":
        arms = doc("comparison")["arms"]
        return {
            f"{arm}/{i}": item["sha256"]
            for arm, data in arms.items()
            for i, item in [("reference", data["reference"]), *enumerate(data["segments"])]
        }
    if reader == "pressure-load":
        return {"MUR43": doc("index")["files"]["micro3d.json"]}
    if reader == "pressure-repeat":
        required = {}
        for window, result in evidence["windows"].items():
            # The normal guest links history.csv only after a successful complete short.
            name = "run.csv" if result.get("stopped_at_pressure_failure") is True else "history.csv"
            required[window] = sha(directory / inputs["directory"] / window / "case" / name)
        return required
    if reader == "final-entrance-packet":
        return {zone: evidence["files"][zone]["sha256"] for zone in ("zone0.bin", "zone1.bin")}
    if reader in {"portable-images", "first-write"}:
        (preflight,) = evidence["preflights"].values()
        return {role: native["output_sha256"] for role, native in preflight["source_bound_native_returns"].items()}
    raise ValueError("No maintained candidate-side evidence mapping for " + reader)


def source_return(directory, plan, origin, files, components, preflight, role, expected, projected):
    """Check the actual native program, settings, issued occurrence and consumed output for this logical arm."""
    issue_ref, return_ref = origin["issue"], origin["return"]
    issue = json_record(directory / issue_ref["path"], issue_ref["sha256"])
    returned = json_record(directory / return_ref["path"], return_ref["sha256"])
    require(issue_ref["sha256"] != return_ref["sha256"], "Issue and return must be distinct records")
    issue_keys = plan["issue_id_field"]
    issued = value_at(issue, issue_keys) if issue_keys is not None else issue_ref["sha256"]
    link = value_at(returned, plan["return_issue_field"])
    require(
        isinstance(issued, str) and issued and (link == issued or (issue_keys is None and link == issue)),
        "Return is from a different issue",
    )
    component = digest(components[plan["component"]])
    if "binary_sha256_file_field" in plan:
        binary_record = (directory / origin["binary_sha256_file"]).resolve(strict=True)
        require(
            binary_record in files and files[binary_record] == value_at(returned, plan["binary_sha256_file_field"]),
            "Unbound observed native executable hash file",
        )
        lines = binary_record.read_text().splitlines()
        require(len(lines) == 1 and len(lines[0].split()) >= 1, "Invalid observed executable digest file")
        actual_component = lines[0].split()[0]
    else:
        field = plan["implementation_field"]
        require(field and returned.get(field[0]) != issue, "An issued program identifier is not an observed program")
        actual_component = value_at(returned, field)
    require(actual_component == component, "Observed candidate implementation differs from the prospective release")
    require(
        value_at(issue, plan["settings_field"]) == digest(plan["settings_sha256"]),
        "Issued case settings differ from the prospective release",
    )
    path = (directory / origin["native_output"]).resolve(strict=True)
    require(
        path in files and value_at(returned, plan["output_field"]) == files[path],
        "Missing independently collected native candidate output",
    )
    if projected:
        native = (directory / origin["native_source"]).resolve(strict=True)
        require(
            native != path and native in files and value_at(returned, plan["native_source_field"]) == files[native],
            "Reduced level has no separate independently collected native source",
        )
        require(
            value_at(returned, plan["reducer_field"]) == digest(components[plan["reducer_component"]]),
            "Wrong native reduction implementation",
        )
        actual = measurement_sha256(json.loads(path.read_bytes()))
    else:
        actual = files[path]
    require(actual == digest(expected), "Reader did not consume the native candidate output for " + role)
    if preflight is not None:
        require(
            preflight["implementation_sha256"] == preflight["repaired_sha256"] == components[plan["source_component"]],
            "Source-only check differs from the observed implementation",
        )
        require(
            preflight["source_bound_native_returns"][role]
            == {"return_sha256": return_ref["sha256"], "solver_sha256": component, "output_sha256": files[path]},
            "Source-only control lacks a matching native occurrence",
        )
    # Native occurrence, not the independent recipient's filename or administrative serialization.
    keys = plan.get("occurrence_fields", [issue_keys] if issue_keys is not None else [])
    require(isinstance(keys, list) and keys, "A native occurrence identifier is required")
    values = tuple(value_at(issue, key) for key in keys)
    require(all(isinstance(v, (str, int)) and v != "" for v in values), "Invalid native occurrence identity")
    return values


def stock_pressure(deck, rows):
    """SU2 8.5 CConfig initializes the Giles target; CFluidIteration::SetRamp writes after the update."""
    settings = {}
    for line in deck.splitlines():
        key, sep, value = line.partition("%")[0].partition("=")
        if sep:
            key = key.strip()
            require(key not in settings, "Duplicate native deck setting")
            settings[key] = value.strip()
    markers = [x.strip() for x in settings["MARKER_GILES"].strip("() ").split(",")]
    require(
        markers.count("STATIC_PRESSURE_1D") == 1
        and not ({"STATIC_PRESSURE", "MASS_FLOW_OUTLET", "RADIAL_EQUILIBRIUM"} & set(markers)),
        "Unsupported Giles boundary for the stock pressure projection",
    )
    final = float(markers[markers.index("STATIC_PRESSURE_1D") + 1])
    ramp = settings.get("RAMP_OUTLET", "NO")
    require(ramp in {"YES", "NO"}, "Unknown native outlet ramp")
    if ramp == "NO":
        return [final] * rows
    initial, frequency, end = map(float, settings["RAMP_OUTLET_COEFF"].strip("() ").split(","))
    require(frequency.is_integer() and end.is_integer() and frequency > 0 and end > 0, "Unknown native ramp timing")
    frequency, end = int(frequency), int(end)
    applied, pressure = [], initial
    for index in range(rows):
        applied.append(pressure)
        if (index < end and index % frequency == 0) or index == end:
            pressure = initial + index * (final - initial) / end
    return applied


def pressure_trajectory(directory, inputs, plans, observations, components, comparators):
    comparison = json.loads((directory / inputs["comparison"]).read_bytes())
    first, count = comparison["first_update"], comparison["updates"]
    conditions = {}
    for arm, data in comparison["arms"].items():
        restart = []
        for part in ["reference", *range(len(data["segments"]))]:
            name = f"{arm}/{part}"
            record, plan = observations[name], plans[name]
            receipt = json_record(directory / record["return"]["path"], record["return"]["sha256"])
            with (directory / record["native_output"]).open(newline="") as stream:
                rows = sum(bool(row) for row in csv.reader(stream)) - 1
            if "stock_giles_deck_field" in plan:
                require(
                    value_at(receipt, plan["stock_giles_deck_field"]) == plan["settings_sha256"]
                    and {**comparators, **components}[plan["component"]]
                    == receipt["issue"]["binary_sha256"]
                    == "b41506ca3ac39d003765ecf2d93527658f4f5806ad7a0e5eb7638eaf8b6481b0",
                    "Stock Giles projection requires the exact validated production ELF and execution deck",
                )
                deck = pinned(directory, {"path": record["executed_deck"], "sha256": plan["settings_sha256"]})
                applied = stock_pressure(deck.read_text(), rows)
            else:
                applied = value_at(receipt, plan["applied_pressure_pa_field"])
            if not isinstance(applied, list):
                applied = [applied] * rows
            require(
                len(applied) == rows and all(type(p) in (int, float) and math.isfinite(p) and p > 0 for p in applied),
                "Applied pressure does not cover the native history",
            )
            if part == "reference":
                reference = applied
            else:
                restart.extend(applied)
        require(restart == reference[first : first + count], "Resumed and uninterrupted boundary schedules differ")
        conditions[arm] = reference[: first + count]
    require(
        len(set(conditions["constant_pressure"])) == 1
        and len(set(conditions["changing_pressure"])) > 1
        and conditions["constant_pressure"] != conditions["changing_pressure"],
        "No distinct changing-pressure trajectory and constant control",
    )


def nearstall_sources(plan, collected, evidence):
    """Tie the four independently reviewed native logs to the same enrolled comparison."""
    require(digest(plan["profile_sha256"]) == evidence["profile_sha256"], "Different near-stall profile")
    names = {"stock_high", "candidate_high", "stock_healthy", "candidate_healthy"}
    require(names == evidence["roles"].keys() == evidence["native_output_sha256"].keys() == collected.keys(),
            "Incomplete near-stall arm roster")
    for name in names:
        record, origin = evidence["roles"][name], collected[name]
        require(record["issue_sha256"] == origin["issue"]["sha256"]
                and record["return_sha256"] == origin["return"]["sha256"],
                "Near-stall observation and campaign origin differ for " + name)


def mature_endpoint_source(observed, components, plan, evidence):
    origin = observed["origins"]["candidate"]
    require(origin["issue"]["sha256"] == evidence["issue_sha256"]
            and components[plan["origins"]["candidate"]["component"]] == evidence["solver_sha256"],
            "Mature endpoint and enrolled candidate issue or observed executable differ")


def final_entrance_source(directory, role, plan, observed, evidence, components):
    """Join the verified packet to the prospective role and the independent ordinary winning return."""
    slot = plan.get("slot", "0.64/peak")
    is_fixture = slot == "local-public-two-zone/peak" and role == "healthy"
    require(slot == "0.64/peak" or is_fixture, "The affected final entrance requires the Stage 35 fine peak")
    command = ["mpirun", "-np", "1" if is_fixture else "368", "SU2_CFD", "run.cfg"]
    identity = evidence["identity"]
    require(identity["slot"] == slot and evidence["command"] == command,
            "The captured final entrance differs from the required slot or rank count")
    inputs = observed["inputs"]
    require(plan.get("profile_sha256") == inputs["profile_sha256"] == evidence["profile_sha256"],
            "Different prospective final-entrance profile")
    profile_file_sha = sha(directory / inputs["profile"])
    winner = json_record(directory / inputs["winning_final"], inputs["winning_sha256"])
    for zone, origin in observed["origins"].items():
        require(origin["issue"]["sha256"] == profile_file_sha
                and origin["return"]["sha256"] == winner["first_final_entrance_sha256"]
                and components[plan["origins"][zone]["component"]] == evidence["solver_sha256"],
                "The final-entrance origin differs from the captured issue, return or solver")
    return tuple(identity[key] for key in ("slot", "issue_id", "vm_uuid", "boot_id"))


def verify_role(directory, case, expected, observed, components, comparators=None, *, role="repair"):
    template = readers.CONTROLS[case][expected["reader"]]
    if expected["reader"] == "mature-peak-eight-update" and role == "healthy":
        template += ("--grid", "coarse")
    inputs = observed["inputs"]
    files = {}
    for filename, pin in observed["files"].items():
        path = pinned(directory, {"path": filename, "sha256": pin})
        require(path not in files, "Duplicate file in readback")
        files[path] = pin
    for key, filename in inputs.items():
        if not key.endswith("_sha256"):
            path = (directory / filename).resolve(strict=True)
            require(
                path in files if path.is_file() else any(f.is_relative_to(path) for f in files),
                f"Reader input {key} is outside the collected files",
            )
    origins = expected["origins"]
    answer = readers.run_control(template, inputs, directory)
    if answer["status"] == "unavailable":
        raise ValueError("The underlying reader could not verify these inputs")
    reader, evidence = expected["reader"], answer["evidence"]
    required = candidate_outputs(reader, inputs, directory, evidence)
    require(
        required and required.keys() == origins.keys() == observed["origins"].keys(),
        "Missing or extra candidate arm, output or mesh level",
    )
    preflight = evidence["preflights"][template[2]] if reader in {"portable-images", "first-write"} else None
    projected = reader in {"peak-pressure-ladder", "outlet-station"}
    if reader == "mature-peak-eight-update":
        mature_endpoint_source(observed, components, expected, evidence)
    if reader == "nearstall-first-final":
        nearstall_sources(expected, observed["origins"], evidence)
    produced, references = set(), set()
    occurrences = set()
    for name, plan in origins.items():
        baseline = (reader == "steady-restart-pair" and name.endswith("/reference")
                    or reader == "nearstall-first-final" and name in {"stock_high", "stock_healthy"})
        allowed = {**(comparators or {}), **components} if baseline else components
        issue = source_return(
            directory, plan, observed["origins"][name], files, allowed, preflight, name, required[name], projected
        )
        if projected or reader in {"paired-interface", "nearstall-first-final"}:
            # These origins are separate runs. Several other controls use multiple outputs of one run.
            require(issue not in occurrences, f"{reader} requires distinct native occurrences for its arms")
            occurrences.add(issue)
        (references if baseline else produced).add(issue)
    if reader == "final-entrance-packet":
        produced = {final_entrance_source(directory, role, expected, observed, evidence, components)}
    if reader == "steady-restart-pair":
        require(references.isdisjoint(produced), "Restart supplied its own uninterrupted reference")
        pressure_trajectory(directory, inputs, origins, observed["origins"], components, comparators or {})
    require(
        measurement_sha256(answer["evidence"]) == digest(observed["measurement_sha256"]),
        "Independent measurement and current reader disagree",
    )
    return answer["status"], produced


def coarse_wall_claim(directory, plan, collected, machine, observations):
    """Rerun the twelve-update failure case on the same solver used by the peak controls."""
    from stage35_five_update import wall_work_candidate

    require(set(plan) == {"issue_sha256"} and set(collected) == {"packet", "terminal_sha256"},
            "The coarse wall claim needs its enrolled issue, native packet and independent output digests")
    issue_pin = digest(plan["issue_sha256"])
    packet = pinned(directory, collected["packet"])
    result = wall_work_candidate.verify(packet, collected["packet"]["sha256"])
    require(result["issue_sha256"] == issue_pin, "Coarse wall packet came from a different issue")
    require(result["terminal_sha256"] == collected["terminal_sha256"],
            "Coarse wall outputs differ from the independent collection")
    controls = machine["controls"]["mature-peak-eight-update"]
    components = machine["production"]["components"]
    for role in ROLES:
        component = controls[role]["origins"]["candidate"]["component"]
        require(result["native_elf_sha256"] == components[component],
                "Coarse wall solver differs from the enrolled peak solver")
        other = observations["mature-peak-eight-update"][role]["origins"]["candidate"]["issue"]
        require(issue_pin != other["sha256"], "Coarse wall and peak controls reused a native issue")
    return result


def profile_matches(profile, document):
    try:
        return bool(profile["fields"]) and all(
            value_at(document, field["field"]) == digest(field["sha256"]) for field in profile["fields"]
        )
    except (KeyError, IndexError, TypeError):
        return False


def match_issue(machine, freeze, producer, issue, issue_pin):
    require(machine["freeze_sha256"] == digest(freeze), "Requested machine freeze differs from the qualified release")
    document = json_record(issue, issue_pin)
    for profile in machine["issue_profiles"]:
        if profile["producer_sha256"] == digest(producer) and profile_matches(profile, document):
            return
    raise ValueError("Actual issue and producer do not match a prospective machine profile")


def assess(release_pin, *, requested=None):
    release_path, review_path, review_pin, later_issues = authority(release_pin)
    release = json_record(release_path, release_pin)
    review = json_record(review_path, review_pin)
    require(
        release["schema"] == "opengrid.campaign-short-release/1"
        and review["schema"] == "opengrid.campaign-short-return/1"
        and review["release_sha256"] == release_pin,
        "Unknown or crossed campaign edition",
    )
    machines, observations = release["machines"], review["machines"]
    require(
        machines.keys() == observations.keys() == readers.CONTROLS.keys(), "All three required machines must be present"
    )
    if requested:
        case, freeze, producer, issue, issue_pin = requested
        match_issue(machines[case]["production"], freeze, producer, issue, issue_pin)
        previously_collected = review.get("ordinary_issues", {}).get(case, {}).get(issue_pin)
        later = later_issues.get((case, issue_pin))
        require(
            {v for v in (previously_collected, later) if v is not None} == {producer},
            "Actual issue digest and producer lack independent coordinator collection",
        )
    report = {
        "release_sha256": release_pin,
        "independent_return_sha256": review_pin,
        "controls": {},
        "campaign_short_gate_passed": False,
        "full_release_assessed": False,
        "spending_authorized": False,
    }
    if requested:
        report["requested_issue"] = {
            "case": case,
            "freeze_sha256": freeze,
            "producer_sha256": producer,
            "issue_sha256": issue_pin,
        }
    claims, collected_claims = release.get("repair_claims", {}), review.get("repair_claims", {})
    require(
        isinstance(claims, dict)
        and isinstance(collected_claims, dict)
        and claims.keys() == collected_claims.keys()
        and claims.keys() <= {stage_restart.CLAIM, COARSE_WALL_CLAIM},
        "Unknown, missing or unrequested campaign repair claim",
    )
    for case, controls in readers.CONTROLS.items():
        machine = machines[case]
        digest(machine["production"]["freeze_sha256"])
        production = machine["production"]
        require(
            production["components"]
            and all(digest(p) for p in production["components"].values())
            and production["issue_profiles"],
            "Missing production identities",
        )
        for profile in production["issue_profiles"]:
            require(
                digest(profile["producer_sha256"])
                and profile["fields"]
                and all(row["field"] and digest(row["sha256"]) for row in profile["fields"]),
                "Missing issue profile",
            )
        plans, runs = machine["controls"], observations[case]
        require(plans.keys() == runs.keys() == controls.keys(), f"Incomplete or unknown {case} controls")
    code = 0
    for case, controls in readers.CONTROLS.items():
        for control in sorted(controls):
            name = case + "/" + control
            result = report["controls"][name] = {}
            plan, runs = machines[case]["controls"][control], observations[case][control]
            if not isinstance(plan, dict) or not isinstance(runs, dict) or plan.keys() != ROLES or runs.keys() != ROLES:
                code, result["unavailable"] = 2, "Missing matching repair or healthy control"
                continue
            sources = {}
            for role in ("repair", "healthy"):
                if role == "healthy" and plan[role] == runs[role] == "embedded" and control in EMBEDDED_HEALTHY:
                    result[role] = "passed by paired reader" if result["repair"] == "passed" else "unqualified"
                    continue
                try:
                    require(
                        plan[role]["reader"] == control, "The healthy and affected scenarios must exercise this control"
                    )
                    status, sources[role] = verify_role(
                        review_path.parent,
                        case,
                        plan[role],
                        runs[role],
                        machines[case]["production"]["components"],
                        machines[case]["production"].get("comparators", {}),
                        role=role,
                    )
                    result[role] = status
                    if control == "final-entrance-packet":
                        slot = result[role + "_slot"] = plan[role].get("slot", "0.64/peak")
                        if role == "healthy" and slot == "local-public-two-zone/peak":
                            result["healthy_scope"] = "one-rank collector fixture"
                    code = max(code, {"passed": 0, "failed": 1}[status])
                except (KeyError, IndexError, AttributeError, *readers.ERRORS) as exc:
                    code, result[role] = 2, "unavailable"
                    result[role + "_reason"] = str(exc)
            if control == "mature-peak-eight-update" and len(sources) == 2:
                components = machines[case]["production"]["components"]
                solvers = {components[plan[role]["origins"]["candidate"]["component"]] for role in ROLES}
                if len(solvers) != 1:
                    code, result["unavailable"] = 2, "Mature peak repair and healthy runs used different solvers"
            if len(sources) == 2 and not sources["repair"].isdisjoint(sources["healthy"]):
                code, result["unavailable"] = 2, "Healthy control duplicates an affected native occurrence"
    for claim, plan in claims.items():
        try:
            if claim == COARSE_WALL_CLAIM:
                evidence = coarse_wall_claim(review_path.parent, plan, collected_claims[claim],
                                             machines["stage-35"], observations["stage-35"])
            else:
                evidence = stage_restart.verify(review_path.parent, plan, collected_claims[claim],
                                                machines["stage-35"]["production"]["components"], release_pin, pinned)
            status = "passed" if evidence["passed"] else "failed"
            result = {"status": status, "evidence": evidence}
            code = max(code, int(not evidence["passed"]))
        except (KeyError, IndexError, AttributeError, csv.Error, EOFError, *readers.ERRORS) as exc:
            code, result = 2, {"status": "unavailable", "reason": str(exc)}
        report.setdefault("repair_claims", {})[claim] = result
    if requested and requested[0] == "stage-35" and COARSE_WALL_CLAIM not in claims:
        report.setdefault("repair_claims", {})[COARSE_WALL_CLAIM] = {
            "status": "unavailable", "reason": "Ordinary Stage 35 validation needs the twelve-update coarse wall return",
        }
        code = 2
    report["campaign_short_gate_passed"] = code == 0
    return code, report


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument(
        "--release-sha256", required=True, help="The coordinator's prospectively enrolled release digest"
    )
    parser.add_argument("--machine", choices=readers.CONTROLS)
    parser.add_argument("--freeze-sha256")
    parser.add_argument("--producer-sha256")
    parser.add_argument("--issue", type=Path, help="The actual prepared issue document inspected by its owner")
    parser.add_argument("--issue-sha256")
    args = parser.parse_args()
    requested = (args.machine, args.freeze_sha256, args.producer_sha256, args.issue, args.issue_sha256)
    if any(requested) and not all(requested):
        parser.error("For one actual issue supply the machine, freeze, producer, issue and issue digest together")
    try:
        code, result = assess(args.release_sha256, requested=requested if all(requested) else None)
    except (KeyError, IndexError, AttributeError, *readers.ERRORS, yaml.YAMLError) as exc:
        code, result = (
            2,
            {
                "reason": str(exc),
                "campaign_short_gate_passed": False,
                "full_release_assessed": False,
                "spending_authorized": False,
            },
        )
    print(json.dumps(result, indent=2, allow_nan=False))
    return code


if __name__ == "__main__":
    sys.exit(main())
