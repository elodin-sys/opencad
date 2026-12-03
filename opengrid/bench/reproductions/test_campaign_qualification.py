"""The candidate cannot choose its producer, its comparison arm, or the required campaign coverage."""

import copy
import csv
import hashlib
import io
import json
import runpy
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import Mock

import campaign_qualification as gate
import pytest
import yaml


@pytest.mark.parametrize("mass,energy,eligible", [
    (0.00102, 0.00101023, True), (0.00102, 0.00100826, True),
    (0.002, 0.002, True), (0.00200001, 0.002, False), (0.002, 0.00200001, False),
])
def test_stage_current_bound_on_historical_measurements(mass, energy, eligible):
    import stage35_admission as entry

    limits = {"interface_mass": 0.001, "interface_total_enthalpy": 0.001}
    historical = {"purpose": "all-pass-assembly", "status": "unchanged_all_pass_assembly_precluded",
                  "immutable_conservation_lower_bounds_exceeding_limit": {
                      name: {"limit": limit, "lower_bound": 0.0015, "necessarily_failing_slots": ["1/peak"]}
                      for name, limit in limits.items()}}
    limits["interface_tangential_momentum"] = 0.001
    previous = copy.deepcopy(historical)
    measured = {
        "max_among_five": {name: {"tolerance": limit} for name, limit in limits.items()},
        "cases": {slot: {"relative_defects": dict.fromkeys(limits, 0.0012)}
                  for slot in ("1/choke", "0.8/choke", "0.64/choke", "1/peak", "0.8/peak")},
    }
    fine = {"slot": "0.64/peak", "limits": limits,
            "relative_defects": {"interface_mass": mass, "interface_total_enthalpy": energy, "interface_tangential_momentum": 0.0012}}

    allowed, report = entry.current_bound(historical, measured, fine)
    bounds = report["immutable_conservation_lower_bounds_exceeding_limit"]
    assert report["interface_mass_limit"] == report["interface_total_enthalpy_limit"] == 0.002
    assert allowed is eligible and entry.ordinary_allowed(report) is eligible
    assert len(report["completed_case_checks"]) == 6
    for name, value in fine["relative_defects"].items():
        if value > 0.002:
            assert bounds[name] == {"limit": 0.002, "lower_bound": value, "necessarily_failing_slots": ["0.64/peak"]}
        else:
            assert name not in bounds
    assert historical == previous


@pytest.fixture
def coupled(pilot, monkeypatch):
    """Actual 98-column histories, synthetic native custody and small replacement U2 field/surface specimens."""
    root, release, review = pilot
    stage = gate.stage_restart
    traces = stage.check.fixture()
    provenance = json.loads((stage.check.HERE / "provenance.json").read_bytes())
    plan = {"component": "solver", "resumed_deck_sha256": provenance["records"]["carried"]["input_deck_sha256"]}
    release["repair_claims"] = {stage.CLAIM: plan}
    release_pin = put(root, "prospect.json", release)["sha256"]
    observed = {}
    review["repair_claims"] = {stage.CLAIM: observed}
    monkeypatch.setattr(stage, "terminal_pins", lambda provenance: {name: pin(name) for name in stage.STATES})
    for role in stage.ARMS:
        entered = stage.inputs(role, provenance, plan["resumed_deck_sha256"])
        issue = put(
            root,
            role + "-issue.json",
            {
                "schema": "opengrid.stage35-restart-issue/1",
                "role": role,
                "campaign_release_sha256": release_pin,
                "occurrence_id": role,
                "inputs_sha256": entered,
            },
        )
        outputs = {}
        for name in stage.OUTPUTS:
            path = root / (role + "-" + name)
            payload = name
            if name in stage.check.HISTORIES:
                payload = traces["uninterrupted"][name]
                if role == "resumed":
                    header, _, final = csv.reader(io.StringIO(payload), skipinitialspace=True)
                    final[1] = "0"
                    stream = io.StringIO()
                    csv.writer(stream).writerows([header, final])
                    payload = stream.getvalue()
            path.write_bytes(payload.encode("ascii"))
            outputs[name] = {"path": path.name, "sha256": gate.sha(path)}
        returned = put(
            root,
            role + "-return.json",
            {
                "schema": "opengrid.stage35-restart-return/1",
                "issue_sha256": issue["sha256"],
                "role": role,
                "occurrence_id": role,
                "rank_elf_sha256": {str(i): pin("stage-35solver") for i in range(8)},
                "native_exit_code": 0,
                "loaded_inputs_sha256": entered,
                "outputs_sha256": {n: f["sha256"] for n, f in outputs.items()},
            },
        )
        observed[role] = {"issue": issue, "return": returned, "outputs": outputs}
    return root, release, review, observed


@pytest.mark.parametrize("trace,count", [(None, 0), ("original", 88), ("carried", 43)])
def test_enrolled_coupled_restart_uses_all_histories(coupled, trace, count):
    root, release, review, arms = coupled
    stage = gate.stage_restart
    if trace:
        row = arms["resumed"]
        receipt = json.loads((root / row["return"]["path"]).read_bytes())
        for name, text in stage.check.fixture()[trace].items():
            file = row["outputs"][name]
            (root / file["path"]).write_bytes(text.encode("ascii"))
            file["sha256"] = receipt["outputs_sha256"][name] = gate.sha(root / file["path"])
        row["return"] = put(root, "new-receipt.json", receipt)
    release_pin, _ = enroll(root, release, review)
    code, report = gate.assess(release_pin)
    assert len(report["controls"]) == 24 and code == int(bool(count))
    assert report["campaign_short_gate_passed"] is (count == 0)
    result = report["repair_claims"][stage.CLAIM]["evidence"]
    assert result["resumed_history_comparison"]["physical_columns"] == 98
    assert result["resumed_history_comparison"]["mismatches"] == count
    assert result["uninterrupted_target_meets_whole_stage_mass_limit"] is False


@pytest.mark.parametrize(
    "defect,code",
    [
        ("missing claim", 2),
        ("missing stator history", 2),
        ("crossed return", 2),
        ("old issue", 2),
        ("same occurrence", 2),
        ("wrong predecessor", 2),
        ("wrong solver", 2),
        ("changed CSV", 2),
        ("relabel archive", 2),
        ("wrong surface", 1),
        ("unhealthy continuous first row", 1),
    ],
)
def test_coupled_restart_refuses_missing_mixed_or_adverse_evidence(coupled, defect, code):
    root, release, review, arms = coupled
    stage = gate.stage_restart
    claim = stage.CLAIM
    if defect == "missing claim":
        del review["repair_claims"]
        key, _ = enroll(root, release, review)
        with pytest.raises(ValueError, match="missing"):
            gate.assess(key)
        return
    row = arms["uninterrupted" if defect == "unhealthy continuous first row" else "resumed"]
    receipt = json.loads((root / row["return"]["path"]).read_bytes())
    if defect == "missing stator history":
        del row["outputs"]["history_1.csv"]
    elif defect == "crossed return":
        row["return"] = arms["uninterrupted"]["return"]
    elif defect in {"old issue", "same occurrence"}:
        issued = json.loads((root / row["issue"]["path"]).read_bytes())
        if defect == "old issue":
            issued["campaign_release_sha256"] = pin("a different release")
        else:
            issued["occurrence_id"] = receipt["occurrence_id"] = "uninterrupted"
        row["issue"] = put(root, "old.json", issued)
        receipt["issue_sha256"] = row["issue"]["sha256"]
    elif defect == "wrong predecessor":
        receipt["loaded_inputs_sha256"]["initial_1.dat"] = receipt["loaded_inputs_sha256"]["initial_0.dat"]
    elif defect == "wrong solver":
        receipt["rank_elf_sha256"]["7"] = pin("other solver")
    elif defect == "changed CSV":
        (root / row["outputs"]["history_0.csv"]["path"]).write_bytes(b"no native rotor values")
    elif defect == "relabel archive":
        row["archive"] = "uninterrupted"
    else:
        name = "run.csv" if defect == "unhealthy continuous first row" else "surface_flow_1.dat"
        file = row["outputs"][name]
        path = root / file["path"]
        if defect == "unhealthy continuous first row":
            rows = list(csv.reader(io.StringIO(path.read_text()), skipinitialspace=True))
            rows[1][3] = "1000000"
            with path.open("w", newline="") as stream:
                csv.writer(stream).writerows(rows)
        else:
            path.write_bytes(b"a genuinely different stator surface")
        file["sha256"] = receipt["outputs_sha256"][name] = gate.sha(path)
    if defect != "crossed return":
        row["return"] = put(root, "mutated-return.json", receipt)
    key, _ = enroll(root, release, review)
    actual, report = gate.assess(key)
    assert actual == code and not report["campaign_short_gate_passed"]
    assert report["repair_claims"][claim]["status"] == ("unavailable" if code == 2 else "failed")


def pin(value):
    return hashlib.sha256(value.encode()).hexdigest()


def put(root, name, obj):
    path = root / name
    path.write_text(json.dumps(obj))
    return {"path": name, "sha256": gate.sha(path)}


def panel(root):
    """One small positive per machine, all required arms tested with regular files and independently pinned receipts."""
    release = {"schema": "opengrid.campaign-short-release/1", "machines": {}}
    review = {"schema": "opengrid.campaign-short-return/1", "machines": {}}
    for case in gate.readers.CONTROLS:
        observed, plans = {}, {}
        component, settings = pin(case + "solver"), pin(case + "base deck")
        production = {
            "freeze_sha256": pin(case),
            "components": {"solver": component},
            "issue_profiles": [
                {"producer_sha256": pin(case + "owner"), "fields": [{"field": ["settings"], "sha256": settings}]}
            ],
        }
        for name in gate.readers.CONTROLS[case]:
            plans[name], observed[name] = {}, {}
            for role in sorted(gate.ROLES):
                id_ = case + "-" + name + "-" + role
                run_settings = pin(id_ + "deck")
                issue = put(root, id_ + "-issue.json", {"settings": run_settings, "id": id_})
                artifact = put(root, id_ + ".json", {"value": 42})
                returned = put(
                    root,
                    id_ + "-returned.json",
                    {"issue": issue["sha256"], "solver": component, "output": artifact["sha256"]},
                )
                plans[name][role] = {
                    "reader": name,
                    "origins": {
                        "candidate": {
                            "component": "solver",
                            "settings_sha256": run_settings,
                            "issue_id_field": None,
                            "occurrence_fields": [["id"]],
                            "return_issue_field": ["issue"],
                            "implementation_field": ["solver"],
                            "settings_field": ["settings"],
                            "output_field": ["output"],
                        }
                    },
                }
                observed[name][role] = {
                    "inputs": {"history": artifact["path"]},
                    "files": {artifact["path"]: artifact["sha256"]},
                    "origins": {"candidate": {"issue": issue, "return": returned, "native_output": artifact["path"]}},
                    "measurement_sha256": gate.measurement_sha256({"preflights": {"": {}}, "value": 42}),
                }
        release["machines"][case] = {"production": production, "controls": plans}
        review["machines"][case] = observed
    return release, review


def enroll(root, release, review):
    prospect = put(root, "release.json", release)
    review["release_sha256"] = prospect["sha256"]
    independent = put(root, "review.json", review)
    log = root / "calibration-log.yaml"
    log.write_text(
        yaml.safe_dump(
            {
                "entries": [
                    {"campaign_short_release": {"path": str(root / prospect["path"]), "sha256": prospect["sha256"]}},
                    {
                        "campaign_short_return": {
                            "path": str(root / independent["path"]),
                            "sha256": independent["sha256"],
                            "release_sha256": prospect["sha256"],
                        }
                    },
                ]
            }
        )
    )
    return prospect["sha256"], log


@pytest.fixture
def pilot(tmp_path, monkeypatch):
    # Mock the scientific reader boundary only. This test exercises all 24 names and both campaign roles.
    # The native-source reader and an actual passing scientific CSV also run in independent tests below.
    release, review = panel(tmp_path)
    auth = gate.authority
    monkeypatch.setattr(gate, "authority", lambda p: auth(p, tmp_path / "calibration-log.yaml"))
    monkeypatch.setattr(
        gate.readers,
        "run_control",
        lambda template, args, cwd: {
            "status": "passed",
            "evidence": {"preflights": {"": {}}, **json.loads((cwd / args["history"]).read_bytes())},
        },
    )
    monkeypatch.setattr(
        gate, "candidate_outputs", lambda name, args, cwd, ev: {"candidate": gate.sha(cwd / args["history"])}
    )
    monkeypatch.setattr(gate, "pressure_trajectory", lambda *args: None)
    monkeypatch.setattr(gate, "nearstall_sources", lambda *args: None)
    monkeypatch.setattr(gate, "mature_endpoint_source", lambda *args: None)
    monkeypatch.setattr(gate, "final_entrance_source", lambda cwd, role, *args: (role,))
    revisions = gate.source_return
    # This fixture has one file-only native reader shape. Typed projections and the real source-only
    # evidence are tested independently with their real readers below.
    monkeypatch.setattr(
        gate,
        "source_return",
        lambda cwd, plan, obs, files, parts, pre, name, pin_, projected: revisions(
            cwd, plan, obs, files, parts, None, name, pin_, False
        ),
    )
    template = ("fixture.py", "", "")
    for case, controls in gate.readers.CONTROLS.items():
        monkeypatch.setitem(gate.readers.CONTROLS, case, dict.fromkeys(controls, template))
    return tmp_path, release, review


def test_campaign_final_entrance_requires_the_physical_role_and_independent_packet(tmp_path):
    from stage35_final_entrance.test_stage35_final_entrance_packet import packet, tool

    args = packet(tmp_path)
    directory, profile, profile_pin, winner, winner_pin = args
    evidence = tool.receive(*args)  # the one-rank engineering receiver accepts this complete fixture
    profile_file = put(tmp_path, "issue.json", profile)
    inputs = {"profile": profile_file["path"], "profile_sha256": profile_pin,
              "winning_final": winner.name, "winning_sha256": winner_pin}
    receipt = {"path": str(directory / "manifest.json"), "sha256": gate.sha(directory / "manifest.json")}
    zones = ("zone0.bin", "zone1.bin")
    observed = {"inputs": inputs, "origins": {z: {"issue": profile_file, "return": receipt} for z in zones}}
    plan = {"profile_sha256": profile_pin, "origins": {z: {"component": "solver"} for z in zones}}
    components = {"solver": evidence["solver_sha256"]}

    def check(role, expected=plan, actual=observed, verified=evidence, programs=components):
        return gate.final_entrance_source(tmp_path, role, expected, actual, verified, programs)

    for role in ("repair", "healthy"):
        with pytest.raises(ValueError, match="required slot or rank"):
            check(role)
    healthy = {**plan, "slot": "local-public-two-zone/peak"}
    with pytest.raises(ValueError, match="affected final entrance"):
        check("repair", healthy)
    assert check("healthy", healthy) == tuple(evidence["identity"][key] for key in ("slot", "issue_id", "vm_uuid", "boot_id"))

    # Only the role join is exercised here; the native receiver verified the local packet above.
    fine = {**evidence, "identity": {**evidence["identity"], "slot": "0.64/peak"}}
    with pytest.raises(ValueError, match="required slot or rank"):
        check("repair", verified=fine)
    command = ["mpirun", "-np", "368", "SU2_CFD", "run.cfg"]
    with pytest.raises(ValueError, match="required slot or rank"):
        check("repair", verified={**evidence, "command": command})
    assert check("repair", verified={**fine, "command": command})[0] == "0.64/peak"

    with pytest.raises(ValueError, match="prospective final-entrance profile"):
        check("healthy", {**healthy, "profile_sha256": pin("another profile")})
    for ref in ("issue", "return"):
        altered = copy.deepcopy(observed)
        altered["origins"]["zone1.bin"][ref]["sha256"] = pin("different occurrence")
        with pytest.raises(ValueError, match="captured issue, return or solver"):
            check("healthy", healthy, altered)
    with pytest.raises(ValueError, match="captured issue, return or solver"):
        check("healthy", healthy, programs={"solver": pin("other solver")})


def test_campaign_identifies_an_explicit_healthy_entrance_fixture(pilot):
    folder, release, review = pilot
    name = "final-entrance-packet"
    release["machines"]["stage-35"]["controls"][name]["healthy"]["slot"] = "local-public-two-zone/peak"
    key, _ = enroll(folder, release, review)
    _, result = gate.assess(key)
    assert result["controls"]["stage-35/" + name] == {
        "repair": "passed", "repair_slot": "0.64/peak", "healthy": "passed",
        "healthy_slot": "local-public-two-zone/peak", "healthy_scope": "one-rank collector fixture",
    }


def test_mature_peak_healthy_cannot_use_an_unrelated_solver(pilot):
    folder, release, review = pilot
    machine = release["machines"]["stage-35"]
    name = "mature-peak-eight-update"
    different = pin("unrelated healthy executable")
    machine["production"]["components"]["other"] = different
    machine["controls"][name]["healthy"]["origins"]["candidate"]["component"] = "other"
    healthy = review["machines"]["stage-35"][name]["healthy"]["origins"]["candidate"]
    actual = json.loads((folder / healthy["return"]["path"]).read_bytes())
    healthy["return"] = put(folder, "different-healthy-return.json", {**actual, "solver": different})
    key, _ = enroll(folder, release, review)
    code, report = gate.assess(key)
    assert code == 2
    assert "different solvers" in report["controls"]["stage-35/" + name]["unavailable"]


@pytest.mark.parametrize("trial, expected_code", [
    ("clear", 0), ("cold at update nine", 1), ("changed packet", 2), ("wrong issue", 2),
    ("different executable", 2), ("different terminal", 2), ("reused peak issue", 2),
])
def test_coarse_wall_claim_blocks_early_thermal_success(pilot, monkeypatch, trial, expected_code):
    from stage35_five_update import wall_work_candidate

    folder, release, review = pilot
    issue_pin = pin("twelve native updates")
    if trial == "reused peak issue":
        issue_pin = review["machines"]["stage-35"]["mature-peak-eight-update"]["healthy"]["origins"]["candidate"]["issue"]["sha256"]
    outputs = {"restart_0.dat": pin("rotor field")}
    measured = {"passed": trial != "cold at update nine", "issue_sha256": issue_pin,
                "terminal_sha256": outputs, "native_elf_sha256": pin("stage-35solver")}
    packet = put(folder, "coarse-wall-packet.json", measured)
    release["repair_claims"] = {gate.COARSE_WALL_CLAIM: {"issue_sha256": issue_pin}}
    review["repair_claims"] = {gate.COARSE_WALL_CLAIM: {"packet": packet, "terminal_sha256": outputs}}
    if trial == "changed packet":
        (folder / packet["path"]).write_bytes(b"different")
    elif trial == "wrong issue":
        release["repair_claims"][gate.COARSE_WALL_CLAIM]["issue_sha256"] = pin("another issue")
    elif trial == "different executable":
        measured["native_elf_sha256"] = pin("other executable")
    elif trial == "different terminal":
        review["repair_claims"][gate.COARSE_WALL_CLAIM]["terminal_sha256"] = {"restart_0.dat": pin("old field")}
    # The native reader has separate tests using the original seven outputs.
    monkeypatch.setattr(wall_work_candidate, "verify", lambda path, digest: measured)
    case = "stage-35"
    ordinary = put(folder, "prepared-stage.json", {"settings": pin(case + "base deck"), "case": case})
    review["ordinary_issues"] = {case: {ordinary["sha256"]: pin(case + "owner")}}
    key, _ = enroll(folder, release, review)
    code, report = gate.assess(key, requested=(case, pin(case), pin(case + "owner"),
                                              folder / ordinary["path"], ordinary["sha256"]))
    assert len(report["controls"]) == 24 and code == expected_code
    assert report["campaign_short_gate_passed"] is (code == 0)
    assert report["repair_claims"][gate.COARSE_WALL_CLAIM]["status"] == ("passed", "failed", "unavailable")[code]


def test_coarse_wall_claim_rereads_actual_twelve_update_failure():
    from stage35_five_update import wall_work_candidate as native

    packet = native.HERE / "wall-work-242-native-packet.json"
    layout = gate.json_record(packet, native.HISTORICAL_PACKET)
    run = packet.parent / layout["directory"]
    if not (run / layout["case"] / "restart_0.dat").is_file():
        pytest.skip("Original twelve-update native archive is required")
    original = gate.json_record(run / layout["receipt"]["path"], layout["receipt"]["sha256"])
    elf = gate.pinned(run / layout["case"], {"path": "binary.sha256",
                                            "sha256": layout["witness_sha256"]["binary.sha256"]}).read_text().split()[0]
    key = "mature-peak-eight-update"
    machine = {"production": {"components": {"solver": elf}}, "controls": {key: {
        role: {"origins": {"candidate": {"component": "solver"}}} for role in gate.ROLES}}}
    # Deployment bindings are local fixtures. The measured failure comes from the genuine volumes and native histories.
    observations = {key: {role: {"origins": {"candidate": {"issue": {"sha256": pin(role)}}}} for role in gate.ROLES}}
    collected = {"packet": {"path": packet.name, "sha256": native.HISTORICAL_PACKET},
                 "terminal_sha256": original["owner"]["terminal_seven_sha256"]}
    result = gate.coarse_wall_claim(packet.parent, {"issue_sha256": layout["issue"]["sha256"]}, collected,
                                    machine, observations)
    assert result["passed"] is False and result["checks"]["thermal"] is False
    assert result["checks"]["native_mass"] and result["checks"]["native_enthalpy"]
    assert result["candidate"]["U12_full_volume_summaries"][0]["below_floor"] == 12


def test_full_roster_and_machine_specific_dispatch(pilot):
    folder, release, review = pilot
    review["ordinary_issues"] = {
        case: {
            put(folder, case + "-prepared.json", {"settings": pin(case + "base deck"), "case": case})["sha256"]: pin(
                case + "owner"
            )
        }
        for case in gate.readers.CONTROLS
    }
    key, _ = enroll(folder, release, review)
    for case in gate.readers.CONTROLS:
        issue = put(folder, "dispatch.json", {"settings": pin(case + "base deck"), "case": case})
        params = (case, pin(case), pin(case + "owner"), folder / issue["path"], issue["sha256"])
        code, result = gate.assess(key, requested=params)
        assert code == (2 if case == "stage-35" else 0) and len(result["controls"]) == 24
        assert result["campaign_short_gate_passed"] is (case != "stage-35")
        if case == "stage-35":
            assert result["repair_claims"][gate.COARSE_WALL_CLAIM]["status"] == "unavailable"
        for control, row in result["controls"].items():
            expected = {"repair": "passed", "healthy": "passed"}
            if control == "stage-35/final-entrance-packet":
                expected.update(repair_slot="0.64/peak", healthy_slot="0.64/peak")
            assert row == expected
        assert result["requested_issue"]["issue_sha256"] == issue["sha256"]
        assert not result["spending_authorized"] and not result["full_release_assessed"]
        with pytest.raises(ValueError, match="Actual issue"):
            gate.assess(key, requested=(*params[:2], pin("other owner"), *params[3:]))
        with pytest.raises(ValueError, match="freeze"):
            gate.assess(key, requested=(case, pin("other method"), *params[2:]))
        other = put(folder, "other.json", {"settings": pin("wrong scientific deck")})
        with pytest.raises(ValueError, match="Actual issue"):
            gate.assess(key, requested=(*params[:3], folder / other["path"], other["sha256"]))
        fabricated = put(folder, "copied-field.json", {"settings": pin(case + "base deck"), "case": case, "edits": 1})
        with pytest.raises(ValueError, match="independent coordinator"):
            gate.assess(key, requested=(*params[:3], folder / fabricated["path"], fabricated["sha256"]))
    del review["machines"]["ls-89"]["pressure-load"]
    key, _ = enroll(folder, release, review)
    with pytest.raises(ValueError, match="Incomplete"):
        gate.assess(key)


@pytest.mark.parametrize(
    "change,reason",
    [
        ("solver", "implementation"),
        ("issue", "different issue"),
        ("settings", "settings"),
        ("payload", "Changed file"),
        ("measurement", "measurement"),
        ("healthy", "duplicates"),
        ("mixed reader", "did not consume"),
        ("missing role", "Missing matching"),
    ],
)
def test_cannot_join_another_implementation_or_skip_a_healthy_arm(pilot, change, reason):
    root, release, review = pilot
    name = "mature-interface"
    pair = review["machines"]["stage-35"][name]
    expectations = release["machines"]["stage-35"]["controls"][name]
    row = pair["repair"]
    origin = row["origins"]["candidate"]
    if change in {"solver", "issue"}:
        original = json.loads((root / origin["return"]["path"]).read_bytes())
        original[change] = pin("other native program or issue")
        origin["return"] = put(root, "other-return.json", original)
    elif change == "settings":
        expectations["repair"]["origins"]["candidate"]["settings_sha256"] = pin("other case deck")
    elif change == "payload":
        (root / row["inputs"]["history"]).write_text('{"alternate": 42}')
    elif change == "measurement":
        row["measurement_sha256"] = pin("a different readback")
    elif change == "mixed reader":
        # A real but unrelated matched return is present in the independently collected list.
        alternate = put(root, "alternate-candidate.json", {"value": 19})
        row["files"][alternate["path"]] = alternate["sha256"]
        row["inputs"]["history"] = alternate["path"]
    elif change == "healthy":
        pair["healthy"] = copy.deepcopy(row)
        expectations["healthy"] = copy.deepcopy(expectations["repair"])
    else:
        del pair["healthy"]
    key, _ = enroll(root, release, review)
    code, result = gate.assess(key)
    assert code == 2 and not result["campaign_short_gate_passed"]
    assert reason.lower() in str(result["controls"]["stage-35/" + name]).lower()


def test_caller_supplied_pins_are_not_coordinator_enrollment(pilot):
    folder, release, review = pilot
    key, log = enroll(folder, release, review)
    rows = yaml.safe_load(log.read_bytes())["entries"]
    log.write_text(yaml.safe_dump({"entries": rows[::-1]}))
    with pytest.raises(ValueError, match="prior release"):
        gate.assess(key)
    log.write_text(yaml.safe_dump({"entries": [rows[0]]}))
    with pytest.raises(ValueError, match="independently collected"):
        gate.assess(key)


def test_real_station_and_branched_candidate_pointer(tmp_path):
    # Actual passing CSV; issue and return provenance for this isolated test are manufactured.
    path = gate.HERE / "stage35_mature_interface/candidate.csv"
    evidence = gate.readers.run_control(
        gate.readers.CONTROLS["stage-35"]["mature-interface"], {"history": str(path)}, tmp_path
    )
    assert evidence["status"] == "passed"
    elf, deck = pin("candidate ELF"), pin("mature start")
    issue = put(tmp_path, "issue.json", {"id": "native-one-update", "case": deck})
    ret = put(tmp_path, "native.json", {"issue": issue["sha256"], "candidate": elf, "history": gate.sha(path)})
    origin = {"issue": issue, "return": ret, "native_output": str(path)}
    plan = {
        "component": "solver",
        "settings_sha256": deck,
        "issue_id_field": None,
        "occurrence_fields": [["id"]],
        "return_issue_field": ["issue"],
        "implementation_field": ["candidate"],
        "settings_field": ["case"],
        "output_field": ["history"],
    }
    checked = {"reader": "mature-interface", "origins": {"history": plan}}
    response = {
        "origins": {"history": origin},
        "files": {str(path): gate.sha(path)},
        "inputs": {"history": str(path)},
        "measurement_sha256": gate.measurement_sha256(evidence["evidence"]),
    }
    assert gate.verify_role(tmp_path, "stage-35", checked, response, {"solver": elf})[0] == "passed"
    # The native method may have an original arm with a different ELF. Only the prospectively
    # fixed candidate-side field may supply the independently identified reader input.
    other = put(
        tmp_path,
        "other.json",
        {"issue": issue["sha256"], "baseline": pin("old program"), "candidate": elf, "history": gate.sha(path)},
    )
    origin["return"] = other
    assert gate.verify_role(tmp_path, "stage-35", checked, response, {"solver": elf})[0] == "passed"
    plan["implementation_field"] = ["baseline"]
    with pytest.raises(ValueError, match="implementation"):
        gate.verify_role(tmp_path, "stage-35", checked, response, {"solver": elf})


def test_paired_station_starts_require_two_native_runs(tmp_path):
    # The actual #55 mature history passes both numeric screens if copied into two files.
    original = gate.HERE / "stage35_mature_interface/attempt55-mature.csv"
    native_hash = gate.sha(original)
    issue = put(tmp_path, "issue.json", {"id": "one-mature-run", "case": pin("deck")})
    ret = put(tmp_path, "return.json", {"issue": issue["sha256"], "elf": pin("elf"), "history": native_hash})
    origin = {"component": "solver", "settings_sha256": pin("deck"), "settings_field": ["case"],
              "issue_id_field": None, "occurrence_fields": [["id"]], "return_issue_field": ["issue"],
              "implementation_field": ["elf"], "output_field": ["history"]}
    inputs = {"early": "early.csv", "mature": "mature.csv"}
    for filename in inputs.values():
        (tmp_path / filename).write_bytes(original.read_bytes())
    answer = gate.readers.run_control(gate.readers.CONTROLS["stage-35"]["paired-interface"], inputs, tmp_path)
    assert answer["status"] == "passed"
    plan = {"reader": "paired-interface", "origins": dict.fromkeys(inputs, origin)}
    observed = {"inputs": inputs, "files": dict.fromkeys(inputs.values(), native_hash),
                "origins": {k: {"issue": issue, "return": ret, "native_output": v} for k, v in inputs.items()},
                "measurement_sha256": gate.measurement_sha256(answer["evidence"])}
    with pytest.raises(ValueError, match="distinct native occurrences"):
        gate.verify_role(tmp_path, "stage-35", plan, observed, {"solver": pin("elf")})


def test_actual_held50_source_witness_cannot_be_relabelled(tmp_path):
    base = gate.ROOT / "results/_spikes/opengrid/_recovery-review/m9-takeover/combined-budget-public-restarts-20261128"
    native = base / "rotor37-short-writer-owner-v2/r37peak-389caabfdc5d4f9d"
    if not native.is_dir():
        pytest.skip("Original 368-rank return is unavailable on this checkout")
    receiver, csv = native / "input/writer.py", native / "peak-return/history.csv"
    issue, ret = native / "peak-issue.json", native / "peak-return/manifest.json"
    record = json.loads(issue.read_bytes())
    observed = {
        "issue": {"path": str(issue), "sha256": gate.sha(issue)},
        "return": {"path": str(ret), "sha256": gate.sha(ret)},
        "via": [],
        "native_output": str(csv),
    }
    plan = {
        "component": "solver",
        "settings_sha256": record["deck_sha256"],
        "issue_id_field": ["run_id"],
        "return_issue_field": ["issue", "run_id"],
        "binary_sha256_file_field": ["files", "binary.sha256", "sha256"],
        "settings_field": ["deck_sha256"],
        "output_field": ["files", "history.csv", "sha256"],
        "source_component": "writer",
    }
    parts = {"solver": record["binary_sha256"], "writer": gate.sha(receiver)}
    inputs = {"implementation": str(receiver)}
    answer = gate.readers.run_control(gate.readers.CONTROLS["rotor-37"]["first-write"], inputs, tmp_path)
    assert answer["status"] == "passed"
    preflight = answer["evidence"]["preflights"]["rotor37-first-write"]
    needed = gate.candidate_outputs("first-write", inputs, tmp_path, answer["evidence"])
    assert needed.keys() == {"held50", "preflight25"}
    files = {csv: gate.sha(csv), receiver: gate.sha(receiver)}
    observed["binary_sha256_file"] = str(native / "peak-return/binary.sha256")
    files[Path(observed["binary_sha256_file"])] = gate.sha(Path(observed["binary_sha256_file"]))
    args = (tmp_path, plan, observed, files)
    gate.source_return(*args, parts, preflight, "held50", needed["held50"], False)
    with pytest.raises(ValueError, match="implementation"):
        gate.source_return(*args, dict(parts, solver=pin("new binary")), preflight, "held50", needed["held50"], False)
    with pytest.raises(ValueError, match="matching native occurrence"):
        gate.source_return(*args, parts, preflight, "preflight25", needed["held50"], False)
    role = {"inputs": inputs, "files": {str(k): v for k, v in files.items()}, "origins": {"held50": observed}}
    with pytest.raises(ValueError, match="Missing or extra"):
        gate.verify_role(tmp_path, "rotor-37", {"reader": "first-write", "origins": {"held50": plan}}, role, parts)


def test_ordinary_long_issue_label_cannot_bypass_guard(monkeypatch, tmp_path):
    normal = runpy.run_path(str(gate.HERE / "stage35_admission.py"))["admitted"]
    env = normal.__globals__
    guard = Mock(side_effect=ValueError("missing campaign witness"))
    owner = Mock(side_effect=AssertionError("no real provider"))
    producer = SimpleNamespace(digest=pin("owner"), cap_hours={"1/peak": 1})
    ns = {"STANDARD": producer, "PRODUCERS": {producer.digest: producer}, "operate": owner}
    monkeypatch.setitem(
        env,
        "bound",
        lambda *args: (True, {"edition": pin("freeze"), "immutable_conservation_lower_bounds_exceeding_limit": []}),
    )
    monkeypatch.setitem(env, "guard", lambda: {"patched_admission": lambda *_: ns})
    monkeypatch.setattr(
        env["runpy"], "run_path", lambda _: {"prepared": lambda *_: {"status": "fresh_start", "slot": "1/peak"}}
    )
    monkeypatch.setitem(env, "prepared_span_counts", lambda *_: [[4, 4], [3, 3]])
    monkeypatch.setitem(env, "campaign_gate", guard)
    for purpose in ("diagnostic", "all-pass-assembly"):
        args = SimpleNamespace(
            purpose=purpose,
            edition=pin("freeze"),
            prepared=tmp_path,
            prepared_sha256=pin("inputs"),
            predecessor=None,
            producer_sha256=producer.digest,
            execute=False,
            out=tmp_path,
            settlement=tmp_path,
            settlement_sha256=pin("close"),
        )
        assert normal(args)[0] == 0
        args.execute = True
        with pytest.raises(ValueError, match="missing campaign"):
            normal(args)
    assert guard.call_count == 2
    owner.assert_not_called()


def test_compound_native_roles_cannot_borrow_a_companion(tmp_path):
    def history(name, rows):
        p = tmp_path / name
        p.write_text("Time_Iter,Outer_Iter,Inner_Iter,Pressure\n" + rows)
        return {"path": name, "sha256": gate.sha(p)}

    ref = history("original.csv", "0,0,0,0\n0,0,1,100\n0,0,2,101\n")
    one = history("one.csv", "0,0,0,100\n")
    two = history("two.csv", "0,0,0,101\n")
    packet = put(
        tmp_path,
        "pair.json",
        {
            "first_update": 1,
            "updates": 2,
            "arms": {
                key: {"reference": ref, "segments": [one, two]} for key in ("constant_pressure", "changing_pressure")
            },
        },
    )
    inputs = {"comparison": "pair.json", "comparison_sha256": packet["sha256"]}
    names = gate.candidate_outputs("steady-restart-pair", inputs, tmp_path, {})
    assert names == {
        f"{arm}/{n}": source["sha256"]
        for arm in ("constant_pressure", "changing_pressure")
        for n, source in [("reference", ref), (0, one), (1, two)]
    }
    box = {"reader": "steady-restart-pair", "origins": {"changing_pressure/0": {}}}
    data = {"inputs": inputs, "origins": box["origins"], "files": {"pair.json": packet["sha256"]}}
    assert (
        gate.readers.run_control(gate.readers.CONTROLS["rotor-37"]["steady-restart-pair"], inputs, tmp_path)["status"]
        == "passed"
    )
    with pytest.raises(ValueError, match="Missing or extra candidate arm"):
        gate.verify_role(tmp_path, "rotor-37", box, data, {})
    field = {"arms": {"stock": {"terminal_sha256": pin("s")}, "variant": {"terminal_sha256": pin("v")}}}
    assert gate.candidate_outputs("moving-wall-step", {}, tmp_path, field) == {"stock": pin("s"), "variant": pin("v")}
    assert gate.candidate_outputs(
        "periodic-leak-wall",
        {},
        tmp_path,
        {"arms": {"old": {"terminal_sha256": pin("comparison")}, "new": {"terminal_sha256": pin("candidate")}}},
    ) == {"new": pin("candidate")}


@pytest.mark.parametrize("reuse", [None, "occurrence", "raw data"])
def test_three_reduced_levels_need_three_native_producers_and_their_raw_sources(tmp_path, reuse):
    levels = [
        {"level": level, "cells": count, "inlet_total_pressure_pa": 100.0, "outlet_total_pressure_pa": 190.0}
        for level, count in zip(("1", "0.8", "0.64"), (100, 150, 230), strict=True)
    ]
    measure = put(tmp_path, "measurement.json", {"case": "rotor-37", "condition": "peak", "levels": levels})
    args = {"measurements": "measurement.json"}
    evidence = gate.readers.run_control(gate.readers.CONTROLS["rotor-37"]["peak-pressure-ladder"], args, tmp_path)
    assert evidence["status"] == "passed"
    native = {}
    expected = {"reader": "peak-pressure-ladder", "origins": {}}
    observed = {
        "inputs": args,
        "files": {measure["path"]: measure["sha256"]},
        "origins": native,
        "measurement_sha256": gate.measurement_sha256(evidence["evidence"]),
    }
    for row in levels:
        level = row["level"]
        reduced = put(tmp_path, level + "-reduced.json", row)
        raw = {"station_pa": [100, 190]} if reuse == "raw data" else {"synthetic_level": level}
        source = put(tmp_path, level + "-surface.json", raw)
        observed["files"].update({r["path"]: r["sha256"] for r in (reduced, source)})
        occurrence = "1" if level == "0.8" and reuse == "occurrence" else level
        issue = put(tmp_path, level + "-issue.json", {"id": occurrence, "settings": pin(level)})
        returned = put(
            tmp_path,
            level + "-return.json",
            {
                "case": issue["sha256"],
                "elf": pin("solver"),
                "reducer": pin("reducer"),
                "files": {"native": source["sha256"], "reduced": reduced["sha256"]},
            },
        )
        expected["origins"][level] = {
            "component": "solver",
            "settings_sha256": pin(level),
            "issue_id_field": None,
            "occurrence_fields": [["id"]],
            "return_issue_field": ["case"],
            "implementation_field": ["elf"],
            "settings_field": ["settings"],
            "output_field": ["files", "reduced"],
            "native_source_field": ["files", "native"],
            "reducer_field": ["reducer"],
            "reducer_component": "reducer",
        }
        native[level] = {
            "issue": issue,
            "return": returned,
            "native_output": reduced["path"],
            "native_source": source["path"],
        }
    if reuse == "occurrence":
        with pytest.raises(ValueError, match="distinct native occurrences"):
            gate.verify_role(tmp_path, "rotor-37", expected, observed, {"solver": pin("solver"), "reducer": pin("reducer")})
        return
    assert (
        gate.verify_role(
            tmp_path, "rotor-37", expected, observed, {"solver": pin("solver"), "reducer": pin("reducer")}
        )[0]
        == "passed"
    )
    if reuse == "raw data":
        # Separate native occurrences may return identical station bytes at the solver's output precision.
        return
    native["0.8"]["native_source"] = native["1"]["native_source"]
    with pytest.raises(ValueError, match="separate independently collected native source"):
        gate.verify_role(tmp_path, "rotor-37", expected, observed, {"solver": pin("solver"), "reducer": pin("reducer")})
    del native["0.64"]
    del expected["origins"]["0.64"]
    with pytest.raises(ValueError, match="Missing or extra"):
        gate.verify_role(tmp_path, "rotor-37", expected, observed, {"solver": pin("solver"), "reducer": pin("reducer")})


def test_distinct_native_pressure_trajectories_and_untouched_comparator_implementation(tmp_path):
    settings = pin("case settings")
    release_components, old = {"solver": pin("new program")}, {"historical": pin("archived solver")}
    plans, origins, files, arms = {}, {}, {}, {}
    for arm, pressures in (("constant_pressure", [101, 101, 101]), ("changing_pressure", [101, 104, 105])):
        for part in ("reference", "0"):
            ref = part == "reference"
            name = arm + "-" + part
            series = pressures if ref else pressures[1:]
            path = tmp_path / (name + ".csv")
            path.write_text(
                "Time_Iter,Outer_Iter,Inner_Iter,P\n" + "".join(f"0,0,{i},{v}\n" for i, v in enumerate(series))
            )
            field = {"path": path.name, "sha256": gate.sha(path)}
            files[path.name] = field["sha256"]
            issue = put(tmp_path, name + "-issue.json", {"id": name, "settings": settings})
            returned = put(
                tmp_path,
                name + "-return.json",
                {
                    "issue": name,
                    "history": field["sha256"],
                    "elf": old["historical"] if ref else release_components["solver"],
                    "boundary_pa": series,
                },
            )
            label = arm + "/" + part
            plans[label] = {
                "component": "historical" if ref else "solver",
                "settings_sha256": settings,
                "issue_id_field": ["id"],
                "return_issue_field": ["issue"],
                "implementation_field": ["elf"],
                "settings_field": ["settings"],
                "output_field": ["history"],
                "applied_pressure_pa_field": ["boundary_pa"],
            }
            origins[label] = {"issue": issue, "return": returned, "native_output": path.name}
            arms.setdefault(arm, {})
            arms[arm]["reference" if ref else "segments"] = field if ref else [field]
    pair = put(tmp_path, "pair.json", {"first_update": 1, "updates": 2, "arms": arms})
    inputs = {"comparison": pair["path"], "comparison_sha256": pair["sha256"]}
    evidence = gate.readers.run_control(gate.readers.CONTROLS["rotor-37"]["steady-restart-pair"], inputs, tmp_path)
    assert evidence["status"] == "passed"
    role = {
        "inputs": inputs,
        "origins": origins,
        "files": {**files, pair["path"]: pair["sha256"]},
        "measurement_sha256": gate.measurement_sha256(evidence["evidence"]),
    }
    spec = {"reader": "steady-restart-pair", "origins": plans}
    assert gate.verify_role(tmp_path, "rotor-37", spec, role, release_components, old)[0] == "passed"
    for data in origins.values():
        p = tmp_path / data["return"]["path"]
        r = json.loads(p.read_bytes())
        r["boundary_pa"] = 101
        data["return"] = put(tmp_path, p.name, r)
    with pytest.raises(ValueError, match="distinct changing-pressure"):
        gate.verify_role(tmp_path, "rotor-37", spec, role, release_components, old)
    del origins["changing_pressure/reference"]
    del plans["changing_pressure/reference"]
    with pytest.raises(ValueError, match="Missing or extra"):
        gate.verify_role(tmp_path, "rotor-37", spec, role, release_components, old)


def test_real_71_both_resumed_and_uninterrupted_arms_with_actual_native_boundary_trajectory():
    base = (
        gate.ROOT
        / "results/_spikes/opengrid/_recovery-review/m9-takeover/failure-reproductions-20261129/candidate-short-controls"
    )
    panel = base / "rotor71-physical-restart-pair.json"
    if not panel.is_file():
        pytest.skip("The original four physical native returns are not installed")
    files = {panel.name: gate.sha(panel)}
    grammar = {"comparison": panel.name, "comparison_sha256": files[panel.name]}
    answer = gate.readers.run_control(gate.readers.CONTROLS["rotor-37"]["steady-restart-pair"], grammar, base)
    assert answer["status"] == "passed"
    elf = "b41506ca3ac39d003765ecf2d93527658f4f5806ad7a0e5eb7638eaf8b6481b0"
    plans, origins = {}, {}
    record = json.loads(panel.read_bytes())
    for arm, data in record["arms"].items():
        for role, item in [("reference", data["reference"]), ("0", data["segments"][0])]:
            history = (base / item["path"]).resolve()
            run = history.parent
            ret, issue = run / "manifest.json", run.parent / (run.name + "-issue.json")
            binary, deck = run / "binary.sha256", run / "run.cfg"
            for f in (history, binary, deck):
                files[str(f)] = gate.sha(f)
            key = f"{arm}/{role}"
            plans[key] = {
                "component": "production",
                "settings_sha256": gate.sha(deck),
                "settings_field": ["deck_sha256"],
                "issue_id_field": None,
                "occurrence_fields": [["run_id"], ["phase"]],
                "return_issue_field": ["issue"],
                "binary_sha256_file_field": ["files", "binary.sha256", "sha256"],
                "stock_giles_deck_field": ["files", "run.cfg", "sha256"],
                "output_field": ["files", "history.csv", "sha256"],
            }
            origins[key] = {
                "issue": {"path": str(issue), "sha256": gate.sha(issue)},
                "executed_deck": str(deck),
                "return": {"path": str(ret), "sha256": gate.sha(ret)},
                "native_output": str(history),
                "binary_sha256_file": str(binary),
            }
    spec = {"reader": "steady-restart-pair", "origins": plans}
    observed = {
        "inputs": grammar,
        "files": files,
        "origins": origins,
        "measurement_sha256": gate.measurement_sha256(answer["evidence"]),
    }
    assert gate.verify_role(base, "rotor-37", spec, observed, {"production": elf})[0] == "passed"


def test_independent_notes_on_one_native_occurrence_do_not_make_a_healthy_case(pilot):
    folder, release, review = pilot
    runs = review["machines"]["stage-35"]["mature-interface"]
    plans = release["machines"]["stage-35"]["controls"]["mature-interface"]
    runs["healthy"], plans["healthy"] = copy.deepcopy(runs["repair"]), copy.deepcopy(plans["repair"])
    native = runs["healthy"]["origins"]["candidate"]
    republished = json.loads((folder / native["return"]["path"]).read_bytes())
    republished["independent_note"] = "same physical run read a second time"
    native["return"] = put(folder, "second-receiver.json", republished)
    key, _ = enroll(folder, release, review)
    code, evidence = gate.assess(key)
    assert code == 2
    assert "duplicates" in evidence["controls"]["stage-35/mature-interface"]["unavailable"]


def test_nondivisible_stock_giles_event_is_applied_after_the_update():
    text = "MARKER_GILES= ( outlet, STATIC_PRESSURE_1D, 120 )\nRAMP_OUTLET= YES\nRAMP_OUTLET_COEFF= (100,3,5)\n"
    assert gate.stock_pressure(text, 8) == [100, 100, 100, 100, 112, 112, 120, 120]


def test_later_prepared_issue_can_reuse_the_independent_short_readback(pilot):
    folder, release, review = pilot
    key, log = enroll(folder, release, review)
    case = "rotor-37"
    issue = put(folder, "late.json", {"settings": pin(case + "base deck"), "fresh_predecessor": pin("successor")})
    request = (case, pin(case), pin(case + "owner"), folder / issue["path"], issue["sha256"])
    with pytest.raises(ValueError, match="independent coordinator"):
        gate.assess(key, requested=request)
    state = yaml.safe_load(log.read_bytes())
    state["entries"].append(
        {
            "campaign_short_issue": {
                "release_sha256": key,
                "case": case,
                "sha256": issue["sha256"],
                "producer_sha256": request[2],
            }
        }
    )
    log.write_text(yaml.safe_dump(state))
    assert gate.assess(key, requested=request)[0] == 0


def test_rotor_formal_owner_prepared_roster_against_shared_qualification(pilot, monkeypatch):
    """Real producer, admission and issue bytes. Only the short scientific returns are fixtures."""
    folder, release, review = pilot
    m9 = gate.ROOT / "results/_spikes/opengrid/_recovery-review/m9-takeover"
    stock = m9 / "combined-budget-public-restarts-20261128/rotor37-four-grid-stock"
    source = stock / "ordinary/receipt.json"
    if not source.is_file():
        pytest.skip("The authentic D132 Rotor owner packet is not installed")
    admission = gate.json_record(
        m9 / "rotor37-four-grid-coordinator-registration/admission.json",
        "f103a6989b81d25a65366ce182318890868da81c897698d9ba372647519222d6",
    )
    producer = admission["release_sha256"]
    owner = gate.json_record(stock / "formal-owner/release.json", producer)
    source_pin = owner["files"]["../ordinary/receipt.json"]
    prepared = gate.json_record(source, source_pin)
    fields = []
    for field, file in (("mesh_sha256", "mesh.su2"), ("cases_json_sha256", "cases.json"), ("drive_sha256", "drive.py")):
        fields.append({"field": [field], "sha256": owner["inputs"][file]})
    assert admission["cases"] == prepared["complete_execution_order"] == ["choke", "peak", "nearstall"]
    for row in admission["fourth_case_scientific_identities"]:
        name = row["case"]
        for field, value in (("stock_override", row["key"]), ("formal_controls_sha256", row["complete_control_sha256"])):
            fields.append({"field": ["keys", name, field], "sha256": value})
        for file, expected in row["native_input_files_sha256"].items():
            assert owner["inputs"][name + "/" + file] == expected
            fields.append({"field": ["keys", name, "files", file], "sha256": expected})
    freeze = admission["scientific_edition_sha256"]
    release["machines"]["rotor-37"]["production"].update(
        freeze_sha256=freeze, issue_profiles=[{"producer_sha256": producer, "fields": fields}]
    )
    review["ordinary_issues"] = {"rotor-37": {source_pin: producer}}
    release_sha, _ = enroll(folder, release, review)
    requested = ("rotor-37", freeze, producer, source, source_pin)
    code, result = gate.assess(release_sha, requested=requested)
    assert code == 0 and result["campaign_short_gate_passed"] and result["requested_issue"]["issue_sha256"] == source_pin
    assert not result["spending_authorized"] and not result["full_release_assessed"]

    # A duplicate solve key on this roster cannot identify the pressure/stall conditions.
    assert prepared["keys"]["peak"]["stock_override"] == prepared["keys"]["nearstall"]["stock_override"]
    prepared["keys"]["nearstall"]["formal_controls_sha256"] = prepared["keys"]["peak"]["formal_controls_sha256"]
    swapped = put(folder, "crossed-roster.json", prepared)
    with pytest.raises(ValueError, match="Actual issue"):
        gate.assess(release_sha, requested=(*requested[:3], folder / swapped["path"], swapped["sha256"]))
    with pytest.raises(ValueError, match="Actual issue"):
        gate.assess(release_sha, requested=("rotor-37", freeze, pin("another producer"), source, source_pin))

    # One observed adverse physical short suffices even when the exact owner document still matches.
    original = gate.readers.run_control
    bad = next(iter(review["machines"]["rotor-37"].values()))["repair"]["inputs"]["history"]

    def adverse(template, args, cwd):
        value = original(template, args, cwd)
        return {**value, "status": "failed"} if args["history"] == bad else value

    monkeypatch.setattr(gate.readers, "run_control", adverse)
    code, result = gate.assess(release_sha, requested=requested)
    assert code == 1 and not result["campaign_short_gate_passed"] and not result["spending_authorized"]


def test_nearstall_campaign_requires_enrolled_profile_and_native_sources():
    names = ("stock_high", "candidate_high", "stock_healthy", "candidate_healthy")
    origins = {name: {"issue": {"sha256": pin(name+" issue")},
                      "return": {"sha256": pin(name+" return")}} for name in names}
    measured = {name: {"issue_sha256": data["issue"]["sha256"],
                       "return_sha256": data["return"]["sha256"]} for name, data in origins.items()}
    plan = {"profile_sha256": pin("prospective profile")}
    data = {"profile_sha256": plan["profile_sha256"], "roles": measured,
            "native_output_sha256": {name: pin(name+" native log") for name in names}}
    gate.nearstall_sources(plan, origins, data)
    assert gate.candidate_outputs("nearstall-first-final", {}, Path("."), data) == data["native_output_sha256"]
    with pytest.raises(ValueError, match="profile"):
        gate.nearstall_sources({"profile_sha256": pin("other profile")}, origins, data)
    with pytest.raises(ValueError, match="roster"):
        gate.nearstall_sources(plan, {k:v for k,v in origins.items() if k != "stock_high"}, data)
    replaced = {**origins, "candidate_high": origins["candidate_healthy"]}
    with pytest.raises(ValueError, match="differ"):
        gate.nearstall_sources(plan, replaced, data)
