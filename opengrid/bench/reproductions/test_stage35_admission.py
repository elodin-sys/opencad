"""File-only prospective policy tests. Historical returns never acquire credit from a manufactured pilot."""

import argparse
import json
import runpy
from copy import deepcopy
from pathlib import Path
from types import FunctionType, SimpleNamespace
from unittest.mock import Mock

import pytest

A = runpy.run_path(str(Path(__file__).with_name("stage35_admission.py")))
B = A["CAMPAIGN"]
OWNER = B / "stage35-d133-follow-on-owner"
COORDINATOR = B / "stage35-followon-coordinator"
MIDDLE = COORDINATOR / "middle-peak-live-20261129T1231Z"
FINE = COORDINATOR / "fine-peak-live-20261129T1702Z"
FRESH = OWNER / "cold-public-first/input-receipt.json"
COLD = OWNER / "fine-public-first/input-receipt.json"
SHA = A["sha"]
POLICY = A["registration_policy"]("diagnostic")


def needs_archive(*files):
    # Partial checkouts may have the campaign directory without these original occurrences.
    # Existing files, including changed or indirect ones, still go through the ordinary checks.
    missing = [p.name for p in files if not p.exists() and not p.is_symlink()]
    return pytest.mark.skipif(bool(missing), reason="Missing original Stage 35 fixture(s): " + ", ".join(missing))


GUARD_RELEASE = A["GUARD"] / "release.json"
MIDDLE_REGISTRATION = MIDDLE / "registration.json"


def read(path):
    return json.loads(path.read_bytes())


@needs_archive(A["BOUND"] / "release.json", A["FINE"])
def test_completed_slots_clear_current_station_limits_without_funding(monkeypatch):
    check = A["bound"]
    funds = Mock(side_effect=AssertionError("unexpected paid path"))
    monkeypatch.setitem(check.__globals__, "guard", funds)
    allowed, report = check("all-pass-assembly")
    assert allowed and report["status"] == "no_measured_conservation_contradiction"
    assert report["interface_mass_limit"] == report["interface_total_enthalpy_limit"] == 0.002
    assert report["interface_tangential_momentum_limit"] == 0.0012
    assert len(report["assessed_slots"]) == 6 and report["number_of_remaining_unmeasured_slots"] == 3
    assert not report["immutable_conservation_lower_bounds_exceeding_limit"]
    assert all(value["passed"] for row in report["completed_case_checks"].values() for value in row.values())
    with pytest.raises(ValueError, match="different edition"):
        check("diagnostic", "0" * 64)
    funds.assert_not_called()


@needs_archive(A["BOUND"] / "readback.json", A["FINE"])
def test_clear_current_errors_can_remove_historical_denial():
    measured = read(A["BOUND"] / "readback.json")
    fine = read(A["FINE"])
    for row in [*measured["cases"].values(), fine]:
        row["relative_defects"].update(interface_mass=0.002, interface_total_enthalpy=0.002,
                                       interface_tangential_momentum=0.0012)
    previous = {"purpose": "all-pass-assembly", "status": "unchanged_all_pass_assembly_precluded"}
    allowed, decision = A["current_bound"](previous, measured, fine)
    assert allowed and A["ordinary_allowed"](decision) and decision["status"] == "no_measured_conservation_contradiction"
    fine["relative_defects"]["interface_tangential_momentum"] = 0.001200001
    allowed, decision = A["current_bound"](previous, measured, fine)
    assert not allowed
    assert set(decision["immutable_conservation_lower_bounds_exceeding_limit"]) == {"interface_tangential_momentum"}
    fine["relative_defects"]["interface_tangential_momentum"] = 0.0012
    fine["relative_defects"]["interface_mass"] = 0.0020001
    allowed, decision = A["current_bound"](previous, measured, fine)
    assert not allowed and not A["ordinary_allowed"](decision)
    assert set(decision["immutable_conservation_lower_bounds_exceeding_limit"]) == {"interface_mass"}


@needs_archive(GUARD_RELEASE, FRESH, COLD)
def test_diagnostic_preflight_funding_boundary(tmp_path, monkeypatch):
    entry = A["admitted"]
    api = A["guard"]()
    ns = api["patched_admission"](A["GUARD_PIN"], None)
    provider = Mock(side_effect=AssertionError("unexpected provider activity"))
    enrollment = Mock(side_effect=InterruptedError("test stopped at funding boundary"))
    new_key = Mock(return_value=(None, "test-only; no private key"))
    monkeypatch.setitem(ns, "enrollment", enrollment)
    monkeypatch.setitem(ns, "new_key", new_key)
    monkeypatch.setattr(ns["admin"], "az", provider)
    monkeypatch.setenv("OPENCAD_REMOTE_HOME", str(tmp_path))
    monkeypatch.setitem(entry.__globals__, "guard", lambda: {**api, "patched_admission": lambda *a: ns})
    args = argparse.Namespace(
        purpose="diagnostic",
        edition=None,
        prepared=COLD,
        prepared_sha256=SHA(COLD),
        producer_sha256=None,
        predecessor=None,
        settlement=tmp_path / "absent",
        settlement_sha256="0" * 64,
        out=COORDINATOR / "test-unissued-edition-only",
        execute=True,
    )
    code, result = entry(args)
    assert code == 1 and result["intake"]["rotor"]["below_floor"] == 2
    with pytest.raises(ValueError):
        entry(argparse.Namespace(**{**vars(args), "prepared_sha256": "0" * 64}))
    enrollment.assert_not_called()
    new_key.assert_not_called()
    args.prepared, args.prepared_sha256, args.execute = FRESH, SHA(FRESH), False
    code, result = entry(args)
    assert (
        code == 0 and result["intake"]["status"] == "fresh_start" and result["positive_same_boot_25_row_pilot_required"]
    )
    enrollment.assert_not_called()
    args.execute = True
    with pytest.raises(ValueError, match="prospectively enrolled three-machine short qualification"):
        entry(args)
    enrollment.assert_not_called()
    new_key.assert_not_called()
    provider.assert_not_called()


@needs_archive(MIDDLE_REGISTRATION, FINE / "registration.json", MIDDLE / "coordinator-middle-predecessor.json")
def test_current_fine_and_completed_middle_have_no_prospective_registration():
    for run in (MIDDLE, FINE):
        with pytest.raises(ValueError, match="No prospective registration"):
            A["registration"](read(run / "registration.json"))
    descriptor = MIDDLE / "coordinator-middle-predecessor.json"
    # Real original descriptor and verified transfer/registration; the ordinary numerical data stays unopened.
    with pytest.raises(ValueError, match="No prospective registration"):
        A["accept"](argparse.Namespace(descriptor=descriptor, descriptor_sha256=SHA(descriptor)))


@needs_archive(GUARD_RELEASE, MIDDLE / "execution/transfer.json", MIDDLE / "execution/independent-issue.json")
def test_return_seal_and_crossed_or_missing_observations(tmp_path):
    api = A["guard"]()
    row = read(MIDDLE / "execution/transfer.json")
    witness = read(MIDDLE / "execution/independent-issue.json")
    slot = row["transfer"]["slot"]
    issue = read(Path(row["root"]) / row["transfer"]["issue_file"])
    registered = read(Path(row["registration"]["path"]))
    intake = {
        "slot": slot,
        "case_issue_id": witness["issue_id"],
        "prepared_sha256": registered["prepared_sha256"],
        "status": "fresh_start",
    }
    reg = {
        **registered,
        "thermal_edition": POLICY,
        "thermal_admission": api["policy"](
            A["GUARD_PIN"], registered["collector_release_sha256"], registered["prepared_sha256"], intake
        ),
    }
    assert A["registration"](reg) == POLICY
    level = Path(row["root"]) / issue["issue_id"] / "stage-35/sim/stageRans/level-0.8"
    original_owner = read(Path(row["owner"]["path"]))
    original_gate = A["read"](
        Path(row["owner"]["path"]).with_name("pilot-gate.json"), original_owner["normal_pilot_sha256"]
    )
    short = original_gate["genuine_short"]
    mesh = read(level / "mesh.json")
    expected = {
        "slot": slot,
        "case": "peak",
        "issue_id": issue["issue_id"],
        "boot_id": issue["boot_id"],
        "vm_uuid": issue["vm_uuid"],
        "raw_key": short["raw_key"],
        "occurrence_sha256": witness["occurrence_sha256"],
        "mesh_metadata_sha256": issue["files"]["mesh.json"],
        "zone_points": [z["counts"]["points"] for z in mesh["zones"]],
        "guard_release_sha256": A["GUARD_PIN"],
        "parent_result": short,
    }
    node = SimpleNamespace(out=tmp_path, registration=reg, prep={"case_issue_id": issue["issue_id"], "slot": slot})
    fixture = {
        "identity": expected,
        "rows": 25,
        "status": "pass",
        "zones": {
            f"restart_{i}.dat": {
                "sha256": str(i) * 64,
                "points": n,
                "below_floor": 0,
                "invalid_rows": 0,
                "minimum_K": 125,
                "minimum_native_id": 0,
            }
            for i, n in enumerate(expected["zone_points"])
        },
    }
    thermal = tmp_path / "short-thermal.json"
    pilot = tmp_path / "pilot-gate.json"
    owner = tmp_path / "owner.json"

    def write(path, data):
        path.write_text(json.dumps(data))

    def seal(data):
        write(thermal, data)
        write(pilot, A["attach_pilot"](node, pilot, original_gate))
        write(owner, {**original_owner, "normal_pilot_sha256": SHA(pilot)})
        return {**row, "owner": {"path": str(owner), "sha256": SHA(owner)}}

    def verify(control_row):
        return A["bind_return"](
            api,
            slot,
            control_row,
            witness,
            {"slots": {slot: {"case": "peak", "solve_key": short["raw_key"]}}},
            {"source_sha256": row["terminal_sha256"], "directory": str(level / "peak")},
            reg,
            POLICY,
        )

    # This fixture supplies the two otherwise missing observations. It never passes the ordinary independent verifier.
    valid = seal(fixture)
    assert verify(valid)["positive_pilot_sha256"] == SHA(thermal)
    # True positive rank, native-result, mesh, boot, case and occurrence files above are the archived ones.
    for key in ("zone_points", "raw_key", "case", "mesh_metadata_sha256"):
        crossed = deepcopy(fixture)
        crossed["identity"][key] = [3, 4] if key == "zone_points" else "wrong"
        with pytest.raises(ValueError):
            verify(seal(crossed))
    for key in ("boot_id", "vm_uuid", "issue_id", "occurrence_sha256"):
        crossed = deepcopy(fixture)
        crossed["identity"][key] = "wrong"
        with pytest.raises(ValueError):
            seal(crossed)
    missing = seal(fixture)
    thermal.unlink()
    with pytest.raises(ValueError, match="short-thermal"):
        verify(missing)
    write(thermal, {"status": "pass"})
    with pytest.raises(ValueError, match="short-thermal"):
        verify(missing)
    invalid = deepcopy(fixture)
    invalid["zones"]["restart_0.dat"]["minimum_K"] = 99.99
    with pytest.raises(ValueError):
        seal(invalid)


# Assigned only through FunctionType in the synthetic transport's private globals.
p = base = None


def _write_fixture_gate(self, host):
    p.save(self.out / "pilot-gate.json", base)
    return host


@needs_archive(GUARD_RELEASE, MIDDLE_REGISTRATION)
def test_actual_collector_hook_writes_one_gate_with_thermal_digest(tmp_path):
    # Small transport boundary. No Docker, SSH, funding, field creation or native invocation.
    original = A["guard"]()
    middle = read(MIDDLE / "registration.json")
    i = next(iter(middle["fresh"].values()))["issue_id"]
    intake = {
        "slot": "0.8/peak",
        "case_issue_id": i,
        "status": "fresh_start",
        "prepared_sha256": middle["prepared_sha256"],
    }
    reg = {
        **middle,
        "thermal_edition": POLICY,
        "thermal_admission": original["policy"](
            A["GUARD_PIN"], middle["collector_release_sha256"], middle["prepared_sha256"], intake
        ),
    }
    base = read(MIDDLE / "execution/owner/pilot-gate.json")
    expected = {
        "boot_id": base["boot_id"],
        "vm_uuid": base["vm_uuid"],
        "occurrence_sha256": base["occurrence_sha256"],
        "issue_id": i,
        "slot": "0.8/peak",
        "parent_result": base["genuine_short"],
        "zone_points": [1, 1],
        "guard_release_sha256": A["GUARD_PIN"],
    }
    zones = {
        f"restart_{j}.dat": {"points": 1, "sha256": str(j) * 64, "minimum_K": 101, "below_floor": 0, "invalid_rows": 0}
        for j in (0, 1)
    }
    thermal_file = tmp_path / "short-thermal.json"
    thermal_file.write_text(json.dumps({"rows": 25, "identity": expected, "status": "pass", "zones": zones}))
    written = Mock()
    scope = {"p": SimpleNamespace(save=written), "base": base}
    # Use the real adapter's normal module-global operations lookup on this tiny transport.
    scope["base"] = base
    owner_type = type("FixtureBoundary", (), {"invoke_pilot": FunctionType(_write_fixture_gate.__code__, scope)})
    A["install_pilot"](SimpleNamespace(Owned=owner_type))
    node = owner_type()
    node.prep, node.out, node.registration = {"case_issue_id": i, "slot": "0.8/peak"}, tmp_path, reg
    assert node.invoke_pilot("no provider") == "no provider"
    written.assert_called_once()
    assert written.call_args.args[1] == {**base, "thermal_edition": POLICY, "short_thermal_sha256": SHA(thermal_file)}


@needs_archive(GUARD_RELEASE, MIDDLE_REGISTRATION)
def test_positive_pilot_cannot_promote_an_excluded_diagnostic(tmp_path, monkeypatch):
    reg = read(MIDDLE / "registration.json")
    api = A["guard"]()
    issue_id = reg["fresh"]["0.8/peak"]["issue_id"]
    intake = {
        "status": "fresh_start",
        "slot": "0.8/peak",
        "case_issue_id": issue_id,
        "prepared_sha256": reg["prepared_sha256"],
    }
    reg.update(
        thermal_edition=POLICY,
        thermal_admission=api["policy"](
            A["GUARD_PIN"], reg["collector_release_sha256"], reg["prepared_sha256"], intake
        ),
    )
    packet = tmp_path / "registration.json"
    packet.write_text(json.dumps(reg))
    positive = Mock(return_value={"rows": 25, "status": "pass"})
    provider = Mock(side_effect=AssertionError("provider/ordinary production reached"))
    opener = Mock(return_value={"t": object(), "main": provider})
    # A failed station still prevents production, even when a downstream pilot is positive.
    measured = read(A["BOUND"] / "readback.json")
    fine = read(A["FINE"])
    fine["relative_defects"]["interface_tangential_momentum"] = 0.00121
    def failed_bound(purpose, edition):
        return A["current_bound"]({"purpose": purpose}, measured, fine)

    monkeypatch.setitem(A["require_ordinary"].__globals__, "bound", failed_bound)
    start = A["collector"]
    monkeypatch.setitem(start.__globals__, "guard", lambda: {**api, "collector": opener})
    monkeypatch.setitem(start.__globals__, "install_pilot", positive)
    with pytest.raises(ValueError, match="separately registered short-only"):
        start(
            [
                "--guard-release",
                A["GUARD_PIN"],
                "--collector-release",
                reg["collector_release_sha256"],
                "issue",
                "--registration",
                str(packet),
                "--registration-sha256",
                SHA(packet),
            ]
        )
    opener.assert_not_called()
    positive.assert_not_called()
    provider.assert_not_called()
