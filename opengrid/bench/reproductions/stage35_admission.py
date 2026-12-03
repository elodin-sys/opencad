"""Adopted entry and return receiver for future ordinary Stage 35 cases."""

import argparse
import contextlib
import hashlib
import json
import math
import re
import runpy
import subprocess
import sys
from pathlib import Path
from types import FunctionType
from unittest.mock import patch

SELF = Path(__file__).resolve()
ROOT = SELF.parents[3]
TAKEOVER = ROOT / "results/_spikes/opengrid/_recovery-review/m9-takeover"
CAMPAIGN = TAKEOVER / "combined-budget-public-restarts-20261128"
GUARD = TAKEOVER / "failure-reproductions-20261129/stage35/thermal-admission"
GUARD_PIN = "132b1937247e7334d6cf13d9735c9e718796366b8865fd0035f2008b9edc42a0"
HISTORICAL = runpy.run_path(str(SELF.with_name("historical_sources.py")))["TAKEOVER"]
BOUND = HISTORICAL / "combined-budget-public-restarts-20261128/stage35-five-public-conservation"
BOUND_PIN = "a86113e2e75c906be0a54d52cb047eb42700c1c62099d06c2b195c80bb30e6d1"
ROUTER = CAMPAIGN / "stage35-d133-two-cap-handoff/two_cap_route.py"
ROUTER_PIN = "85354bcf926b38a1c00486c68fbd756802fa3062d12b64f014dc9bf44818a7c8"
EDITION = "stage35.ordinary-thermal/1"
PURPOSES = ("all-pass-assembly", "diagnostic")
STATION_CHECK = runpy.run_path(str(SELF.parent / "stage35_mature_interface/check.py"))
STATION_LIMITS = STATION_CHECK["RELATIVE_LIMITS"]
MOMENTUM_LIMITS = STATION_CHECK["MOMENTUM_LIMITS"]
FINE = HISTORICAL / "failure-reproductions-20261129/stage35/followon-terminal/fine-terminal.json"
FINE_SHA = "11e45742f2f41626a31f37e095e2aee80137c949e7977c7ae4ad3a855f2a5152"


def need(condition, reason):
    if not condition:
        raise ValueError(reason)


def sha(path):
    with path.open("rb") as stream:
        return hashlib.file_digest(stream, "sha256").hexdigest()


def checked(path, digest):
    need(path == path.resolve() and path.is_file() and sha(path) == digest, f"Missing, indirect or changed {path}")
    return path


def read(path, digest):
    return json.loads(checked(path, digest).read_bytes())


def guard():
    release = read(GUARD / "release.json", GUARD_PIN)
    source = GUARD / "guard.py"
    checked(source, release["sources"][str(source.relative_to(ROOT))])
    module = runpy.run_path(str(source))
    module["release"](GUARD_PIN)
    return module


def current_bound(historical, measured, fine):
    """Apply the current policy to six authenticated returns while preserving their historical measurements."""
    limits = {name: result["tolerance"] for name, result in measured["max_among_five"].items()}
    need(fine["slot"] == "0.64/peak" and fine["slot"] not in measured["cases"]
         and fine["limits"] == limits, "Fine peak is not a matching additional D133 return")
    limits.update(interface_mass=STATION_LIMITS["mass"], interface_total_enthalpy=STATION_LIMITS["energy"],
                  interface_tangential_momentum=MOMENTUM_LIMITS["tangential"])
    cases = measured["cases"] | {fine["slot"]: fine}
    bounds = {}
    checks = {slot: {} for slot in cases}
    for quantity, limit in limits.items():
        values = {slot: row["relative_defects"][quantity] for slot, row in cases.items()}
        need(all(math.isfinite(v) and v >= 0 for v in values.values()), "Invalid completed-case " + quantity)
        for slot, value in values.items():
            checks[slot][quantity] = {"relative_error": value, "limit": limit, "passed": value <= limit}
        failed = sorted(slot for slot, value in values.items() if value > limit)
        if failed:
            bounds[quantity] = {"limit": limit, "lower_bound": max(values.values()), "necessarily_failing_slots": failed}
    diagnostic = historical["purpose"] == "diagnostic"
    status = "diagnostic_purpose_only" if diagnostic else (
        "unchanged_all_pass_assembly_precluded" if bounds else "no_measured_conservation_contradiction"
    )
    return diagnostic or not bounds, {
        **historical, "scope": "same D133 ordinary edition retaining six completed slots", "status": status,
        "number_of_remaining_unmeasured_slots": 9 - len(cases), "assessed_slots": sorted(cases),
        "completed_case_checks": checks,
        "interface_mass_limit": limits["interface_mass"], "interface_total_enthalpy_limit": limits["interface_total_enthalpy"],
        "interface_tangential_momentum_limit": limits["interface_tangential_momentum"],
        "immutable_conservation_lower_bounds_exceeding_limit": bounds,
    }


def bound(purpose, edition=None):
    release = read(BOUND / "release.json", BOUND_PIN)
    for name in ("preflight.py", "analyze.py"):
        checked(BOUND / name, release["files"][name])
    cmd = [sys.executable, "-IB", str(SELF.with_name("stage35_completed_cases.py")), "--purpose", purpose]
    if edition is not None:
        cmd.extend(("--edition", edition))
    child = subprocess.run(cmd, cwd=ROOT, capture_output=True, text=True, timeout=120, check=False)
    if not child.stdout:
        raise ValueError(child.stderr.strip() or "Completed-case assessment unavailable")
    result = json.loads(child.stdout)
    excluded = child.returncode == 2 and result.get("status") == "unchanged_all_pass_assembly_precluded"
    assessed = child.returncode == 0 and result.get("status") in (
        "diagnostic_purpose_only", "no_measured_conservation_contradiction"
    )
    need(
        (excluded or assessed) and result.get("purpose") == purpose and result.get("edition") == release["ordinary_edition"],
        result.get("reason", "Unassessed completed-case evidence"),
    )
    measured = read(BOUND / "readback.json", release["files"]["readback.json"])
    return current_bound(result, measured, read(FINE, FINE_SHA))


def registration_policy(purpose):
    need(purpose in PURPOSES, "A recognized purpose is required")
    return {
        "edition": EDITION,
        "purpose": purpose,
        "guard_release_sha256": GUARD_PIN,
        "bound_release_sha256": BOUND_PIN,
        "fine_peak_sha256": FINE_SHA,
        "interface_mass_limit": STATION_LIMITS["mass"],
        "interface_total_enthalpy_limit": STATION_LIMITS["energy"],
        "interface_tangential_momentum_limit": MOMENTUM_LIMITS["tangential"],
        "entry_sha256": sha(SELF),
    }


def registration(reg):
    policy = reg.get("thermal_edition", {})
    need(
        policy.get("edition") == EDITION and policy == registration_policy(policy.get("purpose")),
        "No prospective registration for this thermal edition and entry",
    )
    intake = reg["thermal_admission"]
    need(
        intake
        == guard()["policy"](GUARD_PIN, reg["collector_release_sha256"], reg["prepared_sha256"], intake["intake"]),
        "Invalid registered intake guard",
    )
    before = intake["intake"]
    need(
        before["status"] in ("pass", "fresh_start")
        and before["prepared_sha256"] == reg["prepared_sha256"]
        and set(reg["fresh"]) == {before["slot"]}
        and reg["fresh"][before["slot"]]["issue_id"] == before["case_issue_id"],
        "Missing or mismatched positive intake",
    )
    return policy


def ordinary_allowed(decision):
    return not decision["immutable_conservation_lower_bounds_exceeding_limit"]


def require_ordinary(purpose, edition):
    allowed, decision = bound(purpose, edition)
    need(
        allowed and ordinary_allowed(decision),
        "Completed ordinary cases exclude production; use a separately registered short-only diagnostic",
    )


def check_prepared_spans(mesh, settings):
    """Use the named stations and periodic sides in the actual OpenCAD stage master deck."""
    kind = settings.get("SPANWISE_KIND", "AUTOMATIC").strip()
    if kind == "EQUISPACED":
        return None  # SU2 uses the requested number of sections instead of counting seam vertices.
    need(kind == "AUTOMATIC", f"Unknown SU2 spanwise mode {kind}")
    stations = re.findall(r"[^(),\s]+", settings["MARKER_TURBOMACHINERY"])
    periodic = re.findall(r"[^(),\s]+", settings["MARKER_PERIODIC"])
    # Each periodic pair in an OpenCAD master names both surfaces, then nine transformation values.
    need(len(stations) >= 2 and len(stations) % 2 == 0 and len(periodic) == 11 * (len(stations) // 2),
         "Expected one inlet, outlet and periodic pair per OpenCAD stage row")
    rows = [
        {"inlet": stations[2 * i], "outlet": stations[2 * i + 1], "periodic1": periodic[11 * i]}
        for i in range(len(stations) // 2)
    ]
    checker = runpy.run_path(str(ROOT / "src/opencad/sim/su2_stage_spans.py"))
    return checker["check_automatic_stage_spans"](mesh, rows)


def prepared_span_counts(path, pin):
    packet = read(path.resolve(), pin)
    level = Path(packet["case_root"])
    mesh = level / "mesh.su2"
    master = level.parent / "first-native/master.cfg"
    need(sha(mesh) == packet["regular_input_files"]["mesh.su2"] == packet["slot_authority"]["mesh_sha256"],
         "Prepared span check received a different mesh")
    need(sha(master) == packet["first"]["decks"]["master"], "Prepared span check received a different master deck")
    settings = {}
    for line in master.read_text().splitlines():
        key, sep, value = line.partition("%")[0].partition("=")
        if sep:
            settings[key.strip()] = value.strip()
    counts = check_prepared_spans(mesh, settings)
    return [list(pair) for pair in counts] if counts is not None else None


def campaign_gate(release, freeze, producer, prepared, prepared_sha256):
    need(release, "Ordinary production needs a prospectively enrolled three-machine short qualification")
    gate = runpy.run_path(str(SELF.with_name("campaign_qualification.py")))
    code, result = gate["assess"](release, requested=("stage-35", freeze, producer, prepared, prepared_sha256))
    wall = result["repair_claims"][gate["COARSE_WALL_CLAIM"]]
    need(wall["status"] == "passed", "Twelve-update coarse blade and flow check " + wall["status"]
         + (". " + wall["reason"] if "reason" in wall else ""))
    need(code == 0 and result["campaign_short_gate_passed"], "Three-machine short qualification did not pass")
    replay = runpy.run_path(str(SELF.with_name("stage35_search.py")))["check_prepared"](prepared, prepared_sha256)
    need(replay["targeted_fix_passed"], "Prepared guest failed a pressure-search or healthy controller comparison")
    return {"release_sha256": release, "independent_return_sha256": result["independent_return_sha256"],
            "coarse_wall_issue_sha256": wall["evidence"]["issue_sha256"],
            "prepared_span_sections": prepared_span_counts(prepared, prepared_sha256),
            "prepared_pressure_search": {"driver_sha256": replay["fixed_driver_sha256"],
                                         "healthy_controls": replay["healthy_controls"],
                                         "stopped_untested_final": replay["stopped_untested_final"],
                                         "numerical_boundary": replay["numerical_boundary"]},
            "requested_issue": result["requested_issue"]}


def admitted(args):
    allowed, decision = bound(args.purpose, args.edition)
    if not allowed:
        return 2, decision
    need(args.prepared is not None and args.prepared_sha256, "Prepared case and its coordinator digest are required")
    api = guard()
    ns = api["patched_admission"](GUARD_PIN, args.predecessor)
    args.producer_sha256 = args.producer_sha256 or ns["STANDARD"].digest
    producer = ns["PRODUCERS"][args.producer_sha256]
    intake = runpy.run_path(str(SELF.with_name("stage35_cloud_preflight.py")))["prepared"](
        args.prepared, args.prepared_sha256, args.predecessor
    )
    need(intake["slot"] in producer.cap_hours, "Slot outside selected ordinary producer")
    if intake["status"] not in ("fresh_start", "pass"):
        return 1, {"status": "thermal_intake_refused", "intake": intake}
    if not args.execute:
        return 0, {
            "status": "file_checks_passed",
            "prepared_span_sections": prepared_span_counts(args.prepared, args.prepared_sha256),
            "purpose": args.purpose,
            "intake": intake,
            "positive_same_boot_25_row_pilot_required": True,
            "paid_authorization": False,
            "ordinary_execution_allowed_by_completed_cases": ordinary_allowed(decision),
        }
    if not ordinary_allowed(decision):
        return 2, {
            "status": "ordinary_execution_refused",
            "purpose": args.purpose,
            "intake": intake,
            "completed_case_bound": decision,
            "paid_authorization": False,
            "action": "Use a separately registered short-only diagnostic for the failure under investigation.",
        }
    need(
        args.out and args.settlement and args.settlement_sha256,
        "Execution requires normal settlement, digest and output",
    )
    short = campaign_gate(getattr(args, "campaign_release_sha256", None), decision["edition"], args.producer_sha256,
                          args.prepared, args.prepared_sha256)
    # Bind the policy before the original issuer hashes the registration for funding and independent witnessing.
    real_save = ns["save"]

    def save(path, document):
        if path == args.out / "registration.json":
            need("thermal_edition" not in document, "Duplicate thermal enrollment")
            need(document["freeze_sha256"] == decision["edition"] and
                 document["collector_release_sha256"] == args.producer_sha256, "Owner issued a different release")
            document["campaign_short_qualification"] = short
            document["thermal_edition"] = registration_policy(args.purpose)
        return real_save(path, document)

    ns.update(guarded_entry=str(SELF), save=save)
    ns["operate"](args)
    return 0, {"status": "ordinary_owner_returned", "receiver_required": True}


def attach_pilot(node, gate, document):
    """Add one digest to the yet-unwritten original gate; its owner seals the gate before production."""
    need(document["accepted"] is True, "Original pilot declined")
    pilot_file = node.out / "short-thermal.json"
    raw = pilot_file.read_bytes()
    pilot = json.loads(raw)
    ident = pilot["identity"]
    guard()["validate_short"](pilot, ident)
    need(
        ident["parent_result"] == document["genuine_short"]
        and all(ident[key] == document[key] for key in ("vm_uuid", "boot_id", "occurrence_sha256"))
        and ident["issue_id"] == node.prep["case_issue_id"]
        and ident["slot"] == node.prep["slot"]
        and ident["guard_release_sha256"] == GUARD_PIN
        and gate == node.out / "pilot-gate.json",
        "Positive thermal pilot belongs to a different allocation",
    )
    return {
        **document,
        "thermal_edition": registration(node.registration),
        "short_thermal_sha256": hashlib.sha256(raw).hexdigest(),
    }


def install_pilot(transport):
    original = transport.Owned.invoke_pilot
    operations = original.__globals__["p"]

    class Operations:
        def __init__(self, node):
            self.node = node

        def __getattr__(self, name):
            return getattr(operations, name)

        def save(self, path, document):
            if path == self.node.out / "pilot-gate.json":
                document = attach_pilot(self.node, path, document)
            return operations.save(path, document)

    def invoke(node, *args):
        scoped = FunctionType(
            original.__code__,
            {**original.__globals__, "p": Operations(node)},
            original.__name__,
            original.__defaults__,
            original.__closure__,
        )
        return scoped(node, *args)

    transport.Owned.invoke_pilot = invoke


def collector(argv):
    parser = argparse.ArgumentParser(add_help=False, allow_abbrev=False)
    parser.add_argument("--guard-release", required=True)
    parser.add_argument("--collector-release", required=True)
    parser.add_argument("--predecessor", type=Path)
    args, rest = parser.parse_known_args(argv)
    need(args.guard_release == GUARD_PIN, "Unknown thermal release")
    path = Path(rest[rest.index("--registration") + 1])
    reg = read(path, rest[rest.index("--registration-sha256") + 1])
    policy = registration(reg)
    require_ordinary(policy["purpose"], reg["freeze_sha256"])
    short = reg.get("campaign_short_qualification", {})
    need(args.collector_release == reg["collector_release_sha256"], "Collector differs from enrolled release")
    need(rest.count("--prepared") == rest.count("--prepared-sha256") == 1 and
         rest[rest.index("--prepared-sha256") + 1] == reg["prepared_sha256"], "Wrong prepared case")
    prepared = Path(rest[rest.index("--prepared") + 1])
    need(short == campaign_gate(short.get("release_sha256"), reg["freeze_sha256"], args.collector_release,
                                prepared, reg["prepared_sha256"]),
         "Collector differs from independent short qualification")
    base = guard()["collector"](GUARD_PIN, args.collector_release, rest, args.predecessor)
    install_pilot(base["t"])
    sys.argv = [str(SELF), *rest]
    base["main"]()


def verify_positive(api, pilot, gate, policy, expected):
    need(gate["accepted"] is True and gate["thermal_edition"] == policy, "Wrong edition or rejected native pilot")
    api["validate_short"](pilot, expected)
    for zone in pilot["zones"].values():
        need(
            re.fullmatch("[a-f0-9]{64}", zone["sha256"])
            and math.isfinite(zone["minimum_K"])
            and type(zone["minimum_native_id"]) is int
            and 0 <= zone["minimum_native_id"] < zone["points"],
            "Invalid full-zone observation",
        )
    need(
        gate["genuine_short"] == expected["parent_result"]
        and all(gate[k] == expected[k] for k in ("occurrence_sha256", "boot_id", "vm_uuid")),
        "Thermal pilot and sealed ordinary pilot disagree",
    )


def bind_return(api, slot, row, witnessed, identity, ordinary, reg, policy):
    owner_file = Path(row["owner"]["path"])
    owner = read(owner_file, row["owner"]["sha256"])
    gate = read(owner_file.with_name("pilot-gate.json"), owner["normal_pilot_sha256"])
    pilot = read(owner_file.with_name("short-thermal.json"), gate["short_thermal_sha256"])
    level = Path(ordinary["directory"]).parent
    root = Path(row["root"])
    occ = read(root / row["transfer"]["issue_file"], witnessed["occurrence_sha256"])
    mesh_pin = occ["files"]["mesh.json"]
    mesh = read(level / "mesh.json", mesh_pin)
    short = gate["genuine_short"]
    need(
        mesh["row_names"] == ["rotor", "stator"]
        and len(mesh["zones"]) == 2
        and json.loads((level / "short-readback/native-result.json").read_bytes()) == short
        and short["mode"] == "short"
        and short["rows"] == 25
        and gate["acknowledgement_sha256"] == witnessed["acknowledgement_sha256"]
        and reg["thermal_admission"]["intake"]["slot"] == slot
        and ordinary["source_sha256"] == row["terminal_sha256"],
        "Original short, witness, mesh or positive case differs",
    )
    ranks = read(level / "short-readback/active-ranks.json", short["active_ranks_sha256"])
    need(
        sorted(ranks["mpi_ranks"]) == list(range(368)) and ranks["sample"]["ranks_with_positive_ticks"] == 368,
        "Need 368 observed native ranks",
    )
    expected = {
        "slot": slot,
        "case": identity["slots"][slot]["case"],
        "issue_id": witnessed["issue_id"],
        "boot_id": occ["boot_id"],
        "vm_uuid": occ["vm_uuid"],
        "raw_key": identity["slots"][slot]["solve_key"],
        "occurrence_sha256": witnessed["occurrence_sha256"],
        "mesh_metadata_sha256": mesh_pin,
        "zone_points": [z["counts"]["points"] for z in mesh["zones"]],
        "guard_release_sha256": GUARD_PIN,
        "parent_result": short,
    }
    need(
        short["issue_id"] == expected["issue_id"]
        and short["boot_id"] == expected["boot_id"]
        and short["vm_uuid"] == expected["vm_uuid"]
        and short["raw_key"] == expected["raw_key"],
        "Short belongs to another issue, boot or solve",
    )
    verify_positive(api, pilot, gate, policy, expected)
    return {**ordinary, "thermal_edition": policy, "positive_pilot_sha256": gate["short_thermal_sha256"]}


def router():
    return runpy.run_path(str(checked(ROUTER, ROUTER_PIN)))


@contextlib.contextmanager
def selected(module):
    """A publisher can enter this scope for a thermal-edition ordinary case. Its original scientific reader still runs."""
    with module["selected"]():
        terminals = module["t"]
        original = terminals.generic

        def receive(slot, row, witnessed, identity, predecessor):
            rp, reg = terminals.ref(row["registration"])
            need(sha(rp) == witnessed["registration_sha256"], "Witness and registration disagree")
            policy = registration(reg)
            require_ordinary(policy["purpose"], reg["freeze_sha256"])
            normal = original(slot, row, witnessed, identity, predecessor)
            return bind_return(guard(), slot, row, witnessed, identity, normal, reg, policy)

        with patch.object(terminals, "generic", receive):
            yield


def accept(args):
    module = router()
    terminals = module["t"]

    def descriptor(path, digest):
        data = read(path, digest)
        return data["slot"], terminals.ref(data["transfer"])[1], terminals.ref(data["witness"])[1]

    slot, row, witness = descriptor(args.descriptor, args.descriptor_sha256)
    registration(terminals.ref(row["registration"])[1])  # refuse earlier editions before reading numerical returns
    ids = module["b"].authority()
    prior = None
    required = ids["starting_policy"][slot].get("predecessor")
    if required:
        need(args.predecessor and args.predecessor_sha256, "Original same-grid peak descriptor and digest are required")
        pslot, prow, pwit = descriptor(args.predecessor, args.predecessor_sha256)
        need(pslot == required, "Wrong predecessor slot")
        with module["selected"]():
            prior = (
                terminals.coarse(prow, pwit, ids)
                if pslot == "1/peak"
                else terminals.generic(pslot, prow, pwit, ids, None)
            )
    else:
        need(not args.predecessor and not args.predecessor_sha256, "Unexpected predecessor")
    with selected(module):
        result = terminals.generic(slot, row, witness, ids, prior)
    return {
        "status": "qualified_ordinary_case_with_positive_thermal_pilot",
        "slot": slot,
        "issue_id": result["issue_id"],
        "ordinary_terminal_sha256": result["source_sha256"],
        "positive_pilot_sha256": result["positive_pilot_sha256"],
        "edition": EDITION,
        "assembly_score_produced": False,
    }


def main(argv=None):
    argv = list(sys.argv[1:] if argv is None else argv)
    if argv[:1] == ["collector"]:
        collector(argv[1:])
        return 0
    parser = argparse.ArgumentParser(description=__doc__, allow_abbrev=False)
    subs = parser.add_subparsers(dest="action", required=True)
    issue = subs.add_parser("issue", help="Check completed cases and intake; --execute enters the ordinary owner")
    issue.add_argument("--purpose", choices=PURPOSES, default="all-pass-assembly")
    issue.add_argument("--edition", help="Expected ordinary freeze digest")
    for name in ("prepared", "settlement", "out", "predecessor"):
        issue.add_argument("--" + name, type=lambda p: Path(p).resolve())
    for key in ("prepared", "settlement", "producer"):
        issue.add_argument("--" + key + "-sha256")
    issue.add_argument("--campaign-release-sha256", help="Independently enrolled three-machine release required for ordinary production")
    issue.add_argument("--execute", action="store_true")
    credit = subs.add_parser("accept", help="Consume a positive ordinary case together with its enrolled pilot")
    for name in ("descriptor", "predecessor"):
        credit.add_argument("--" + name, required=name == "descriptor", type=lambda p: Path(p).resolve())
        credit.add_argument("--" + name + "-sha256", required=name == "descriptor")
    args = parser.parse_args(argv)
    try:
        code, result = admitted(args) if args.action == "issue" else (0, accept(args))
    except (
        OSError,
        KeyError,
        IndexError,
        AttributeError,
        ValueError,
        TypeError,
        RuntimeError,
        subprocess.SubprocessError,
    ) as exc:
        code, result = 2, {"status": "evidence_refused", "reason": str(exc)}
    print(json.dumps(result, indent=2, allow_nan=False))
    return code


if __name__ == "__main__":
    sys.exit(main())
