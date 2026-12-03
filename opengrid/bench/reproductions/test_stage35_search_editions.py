"""Keep the archived controller reproducible when the live producer changes."""
import ast
import gzip
import hashlib
import json
from pathlib import Path
import runpy

import pytest


TOOLS = Path(__file__).resolve().parent


def test_current_checkout_replays_both_native_pressure_decisions_and_stops_exhaustion():
    module = runpy.run_path(str(TOOLS / "stage35_search.py"))
    result = module["check"]()
    assert result["fixed_driver_source"] == "current checkout"
    assert result["fixed_driver_sha256"] in module["DEPLOYED"]
    assert result["original_failure_reproduced"] and result["targeted_fix_passed"]
    assert result["healthy_controls"] == 2 and result["native_processes_launched"] == 0


def test_archived_search_is_independent_of_working_source(tmp_path, monkeypatch):
    module = runpy.run_path(str(TOOLS / "stage35_search.py"))
    pair = module["driver_pair"]
    monkeypatch.setitem(pair.__globals__, "ROOT", tmp_path)
    src = tmp_path / "src/opencad/sim/su2.py"
    src.parent.mkdir(parents=True)
    src.write_text("DRIVER = 'unrecognized edition'")

    with pytest.raises(ValueError, match="Unrecognized checkout driver"):
        pair(tmp_path)
    result = module["check"](archived=True)
    assert result["original_failure_reproduced"] and result["targeted_fix_passed"]
    assert result["healthy_controls"] == 2 and result["native_processes_launched"] == 0
    assert result["fixed_driver_source"] == "archived source and recovery patch"
    assert result["fixed_driver_sha256"] == module["AFTER"]


def test_new_candidate_can_reproduce_the_failure_without_becoming_a_recognized_edition(tmp_path, monkeypatch):
    module = runpy.run_path(str(TOOLS / "stage35_search.py"))
    check = module["check"]
    monkeypatch.setitem(check.__globals__, "ROOT", tmp_path)
    original = gzip.decompress((TOOLS / "public-stage35-original-drive.py.gz").read_bytes())
    candidate = original + b"\n# Candidate with the original behavior.\n"
    source = tmp_path / "src/opencad/sim/su2.py"
    source.parent.mkdir(parents=True)
    source.write_text("DRIVER = " + repr(candidate.decode()))
    with pytest.raises(ValueError, match="digest differs"):
        check(checkout_sha256=module["BEFORE"])
    result = check(checkout_sha256=module["digest"](candidate))
    assert result["original_failure_reproduced"] and not result["targeted_fix_passed"]
    assert result["healthy_controls"] == 2 and result["native_processes_launched"] == 0
    assert result["tests"]["exhausted"]["fixed"]["next"][0]["updates"] == 8000


def test_prepared_guest_and_checkpoint_recorder_are_bound_at_admission(tmp_path, monkeypatch):
    search = runpy.run_path(str(TOOLS / "stage35_search.py"))
    admission = runpy.run_path(str(TOOLS / "stage35_admission.py"))["campaign_gate"]
    # The mesh/first-deck binding has its own prepared-file test. This fixture isolates the guest and recorder.
    monkeypatch.setitem(admission.__globals__, "prepared_span_counts", lambda *_: [[4, 4], [3, 3]])
    real_run_path = runpy.run_path

    def qualified_shorts(path, *args, **kwargs):
        if Path(path).name == "campaign_qualification.py":
            def assess(release, *, requested):
                return 0, {"campaign_short_gate_passed": True, "independent_return_sha256": "a" * 64,
                           "repair_claims": {"stage-35/coarse-wall-temperature": {
                               "status": "passed", "evidence": {"issue_sha256": "e" * 64}}},
                           "requested_issue": {"prepared": requested[-1]}}
            return {"assess": assess, "COARSE_WALL_CLAIM": "stage-35/coarse-wall-temperature"}
        return real_run_path(path, *args, **kwargs)

    monkeypatch.setattr(runpy, "run_path", qualified_shorts)
    root = TOOLS.parents[2]
    tree = ast.parse((root / "src/opencad/sim/su2.py").read_bytes())
    guest, = [ast.literal_eval(n.value) for n in tree.body if isinstance(n, ast.Assign)
              and any(getattr(t, "id", None) == "DRIVER" for t in n.targets)]
    helper = root / "src/opencad/sim/su2_checkpoints.py"
    instrument = real_run_path(str(helper))["instrument"]
    program = tmp_path / "drive.py"
    program.write_text(instrument(guest))
    (tmp_path / helper.name).write_bytes(helper.read_bytes())
    packet = tmp_path / "prepared.json"

    def issue(names):
        files = {n: hashlib.sha256((tmp_path / n).read_bytes()).hexdigest() for n in names}
        packet.write_text(json.dumps({"schema": "stage35.d133.prepared-slot/1", "case_root": str(tmp_path),
                                      "regular_input_files": files}))
        return hashlib.sha256(packet.read_bytes()).hexdigest()

    digest = issue(["drive.py"])
    with pytest.raises(ValueError, match="recorder missing"):
        search["check_prepared"](packet, digest)
    digest = issue(["drive.py", helper.name])
    receipt = admission("b" * 64, "c" * 64, "d" * 64, packet, digest)
    boundary = receipt["prepared_pressure_search"].pop("numerical_boundary")
    assert boundary["passed"]
    assert boundary["cases"]["level-1/nearstall"]["retained_trial_zero_based"] == 12
    assert boundary["cases"]["level-0.8/nearstall"]["retained_trial_zero_based"] == 6
    assert receipt["prepared_pressure_search"] == {
        "driver_sha256": hashlib.sha256(program.read_bytes()).hexdigest(),
        "healthy_controls": 2, "stopped_untested_final": True,
    }
    program.write_bytes(gzip.decompress((TOOLS / "public-stage35-original-drive.py.gz").read_bytes()))
    with pytest.raises(ValueError, match="Source changed"):
        search["check_prepared"](packet, digest)
    old_digest = issue(["drive.py"])
    with pytest.raises(ValueError, match="Prepared guest failed"):
        admission("b" * 64, "c" * 64, "d" * 64, packet, old_digest)


def test_rotor_response_replays_the_matched_native_pair():
    module = runpy.run_path(str(TOOLS / "stage35_pressure_arrival.py"))
    result = module["check"]()
    assert result["first_five_completed_update"] == {"pilot_scatter": 60, "same_update_platform": 67, "both": 67}
    assert result["rows"] == {"hold": 220, "rise": 217, "reference_368_hold": 401, "compared": 217}
    assert result["last_rise_minus_hold"]["rotor_enthalpy_rise_J_kg"] == pytest.approx(221.5098)
    assert result["last_rise_minus_hold"]["annulus_inlet_flow_kg_s"] == pytest.approx(-0.000033804)
    assert result["rotor_response_detected"] and result["native_processes_launched"] == 0


def test_rotor_response_short_pilot_and_rejected_inputs(tmp_path):
    import zipfile

    module = runpy.run_path(str(TOOLS / "stage35_pressure_arrival.py"))
    with zipfile.ZipFile(module["FIXTURE"]) as data:
        hold, rise = tmp_path / "hold.csv", tmp_path / "rise.csv"
        hold.write_bytes(data.read("pilot-hold.csv"))
        rise.write_bytes(data.read("pilot-rise.csv"))
    result = module["check"](hold, rise)
    assert not result["rotor_response_detected"] and result["rows"]["compared"] == 12
    assert result["last_rise_minus_hold"]["stator_outlet_static_pressure_Pa"] == pytest.approx(63.82251)
    with pytest.raises(ValueError, match="pilot"):
        module["check"](rise, hold)
    with pytest.raises(ValueError, match="both"):
        module["check"](hold)
    lines = rise.read_bytes().splitlines(keepends=True)
    with pytest.raises(ValueError, match="consecutive"):
        module["native_rows"](b"".join(lines[:4] + lines[5:]))
    with pytest.raises(ValueError, match="incomplete"):
        module["native_rows"](b"".join(lines).rstrip())
