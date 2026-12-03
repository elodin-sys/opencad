"""Run the public CLI on a mixture of supplied controls. Original fixtures never fill a gap."""
import gzip
import hashlib
import json
from pathlib import Path
import subprocess
import sys

HERE = Path(__file__).resolve().parent


def check(path, *args):
    run = subprocess.run([sys.executable, "-IB", str(HERE / "run.py"), "--candidate", str(path), *args],
                         capture_output=True, text=True)
    return run.returncode, json.loads(run.stdout)


def test_mature_interface_with_matched_fields(tmp_path):
    import campaign_qualification

    directory = HERE / "stage35_mature_interface"
    manifest = directory / "attempt45.json"
    code, result = check(manifest, "--case", "stage-35", "--control", "mature-interface")
    assert code == 0 and not result["full_release_assessed"]
    evidence = result["cases"]["stage-35"]["controls"]["mature-interface"]["evidence"]
    assert evidence["directional_pass"]
    assert evidence["absolute_100K_floor_passed"] == {"rotor": False, "stator": True}
    spec = json.loads(manifest.read_text())
    inputs = spec["controls"]["stage-35"]["mature-interface"]
    collected = campaign_qualification.candidate_outputs("mature-interface", inputs, directory, evidence)
    expected = json.loads((directory / inputs["comparison"]).read_text())["all_output_sha256"]
    assert collected == expected and len(collected) == 7

    del inputs["stock_history"]
    partial = tmp_path / "partial.json"
    partial.write_text(json.dumps(spec))
    code, result = check(partial, "--case", "stage-35", "--control", "mature-interface")
    control = result["cases"]["stage-35"]["controls"]["mature-interface"]
    assert code == 2 and "stock_history" in control["reason"]


def test_mixed_candidates_and_missing_case(tmp_path):
    # An actual candidate station row passes while the independently supplied adverse whole-grid data fails.
    (tmp_path / "candidate-station.csv").write_bytes((HERE / "stage35_mature_interface/candidate.csv").read_bytes())
    with gzip.open(HERE / "public-flow-samples.json.gz") as stream:
        original = json.load(stream)
    (tmp_path / "rotor.json").write_text(json.dumps(original["rotor-37"]))
    manifest = {"controls": {"stage-35": {"mature-interface": {"history": "candidate-station.csv"}},
                             "rotor-37": {"peak-pressure-ladder": {"measurements": "rotor.json"}}}}
    path = tmp_path / "candidate.json"
    path.write_text(json.dumps(manifest))
    code, mixed = check(path, "--control", "mature-interface", "--control", "peak-pressure-ladder")
    assert code == 1 and mixed["failed"] == ["rotor-37/peak-pressure-ladder"]
    assert mixed["cases"]["stage-35"]["controls"]["mature-interface"]["status"] == "passed"
    assert not mixed["spending_authorized"] and not mixed["full_release_assessed"]

    code, partial = check(path, "--control", "mature-interface", "--control", "peak-pressure-ladder",
                          "--control", "outlet-station")
    assert code == 2 and partial["failed"] == mixed["failed"]
    assert partial["missing_or_unavailable"] == ["ls-89/outlet-station"]
    assert partial["cases"]["ls-89"]["controls"]["outlet-station"]["status"] == "missing"

    code, only = check(path, "--case", "stage-35", "--control", "mature-interface")
    assert code == 0 and only["selected_checks_passed"] and not only["failed"]
    assert only["cases"]["stage-35"]["outside_short_checks"]
    assert only["cases"]["stage-35"]["official_score"]["status"] == "not requested"


def test_hundred_kilopascal_finals_are_not_the_current_baseline(tmp_path):
    path = tmp_path / "candidate.json"
    path.write_text(json.dumps({"controls": {}}))
    names = ("nearstall-first-final", "pressure-repeat", "final-entrance-packet")
    code, output = check(path, "--case", "stage-35", *(arg for name in names for arg in ("--control", name)))
    assert code == 2 and not output["failed"]
    for name in names:
        row = output["cases"]["stage-35"]["controls"][name]
        assert row["status"] == "missing" and row["current_method_baseline"] is False
        assert "flow-matched" in row["specification"] or "100" in row["specification"]


def test_healthy_inputs_are_not_substituted(tmp_path):
    manifest = {"controls": {"rotor-37": {"hub-inlet": {"coarse": "coarse-only.dat"}}}}
    path = tmp_path / "candidate.json"
    path.write_text(json.dumps(manifest))
    code, output = check(path, "--case", "rotor-37", "--control", "hub-inlet")
    assert code == 2 and not output["failed"]
    result = output["cases"]["rotor-37"]["controls"]["hub-inlet"]
    assert result["status"] == "unavailable" and "middle" in result["reason"]


def test_official_pass_cannot_clear_an_independent_candidate_failure(tmp_path):
    import candidate_controls

    with gzip.open(HERE / "public-flow-samples.json.gz") as stream:
        rotor = json.load(stream)["rotor-37"]
    (tmp_path / "rotor.json").write_text(json.dumps(rotor))
    path = tmp_path / "candidate.json"
    path.write_text(json.dumps({"controls": {"rotor-37": {"peak-pressure-ladder": {"measurements": "rotor.json"}}}}))

    def score(case, *arguments):
        assert (case, *arguments) == ("rotor-37", "--archive", "sealed-edition", "--manifest-sha256", "pin")
        return {"verdict": "PASS"}, []

    code, output = candidate_controls.evaluate(path, ["rotor-37"], {"peak-pressure-ladder"},
                                               {"rotor-37": ("sealed-edition", "pin")}, score)
    assert code == 1 and output["failed"] == ["rotor-37/peak-pressure-ladder"]
    assert output["cases"]["rotor-37"]["official_score"]["evidence"]["verdict"] == "PASS"


def test_wall_startup_requires_full_geometry_and_independent_pin(tmp_path):
    path = tmp_path / "candidate.json"
    path.write_text(json.dumps({"controls": {"rotor-37": {"wall-startup": {}}}}))
    code, output = check(path, "--case", "rotor-37", "--control", "wall-startup")
    result = output["cases"]["rotor-37"]["controls"]["wall-startup"]
    assert code == 2 and result["status"] == "unavailable"
    assert all(key in result["reason"] for key in ("level", "restart", "restart_sha256"))

    # A healthy station row still has an independent verdict with an absent startup.
    path.write_text(json.dumps({"controls": {"stage-35": {"mature-interface": {
        "history": str(HERE / "stage35_mature_interface/candidate.csv")}}}}))
    code, output = check(path, "--control", "wall-startup", "--control", "mature-interface")
    assert code == 2 and output["missing_or_unavailable"] == ["rotor-37/wall-startup"]
    assert output["cases"]["stage-35"]["controls"]["mature-interface"]["status"] == "passed"


def test_five_update_requires_a_pinned_paired_native_return(tmp_path):
    path = tmp_path / "candidate.json"
    path.write_text(json.dumps({"controls": {"stage-35": {"five-update-tip-flow": {}}}}))
    code, report = check(path, "--case", "stage-35", "--control", "five-update-tip-flow")
    evidence = report["cases"]["stage-35"]["controls"]["five-update-tip-flow"]
    assert code == 2 and evidence["status"] == "unavailable"
    assert all(field in evidence["reason"] for field in ("packet", "packet_sha256"))


def test_changed_nominal_mesh_is_an_engineering_comparison(tmp_path):
    from stage35_five_update import nominal_pair

    path = tmp_path / "candidate.json"
    inputs = {"nominal_mesh": str(nominal_pair.FIXTURE), "measurements_sha256": nominal_pair.MEASUREMENTS_SHA256}
    path.write_text(json.dumps({"controls": {"stage-35": {"five-update-tip-flow": inputs}}}))
    code, report = check(path, "--case", "stage-35", "--control", "five-update-tip-flow")
    assert code == 1
    observed = report["cases"]["stage-35"]["controls"]["five-update-tip-flow"]["evidence"]
    assert observed["candidate_thermal_pass"] and not observed["candidate_five_update_pass"]
    assert not report["full_release_assessed"] and not report["spending_authorized"]
    # Release qualification continues to require the recorded job inputs and native outputs.
    import candidate_controls
    assert candidate_controls.fields(candidate_controls.CONTROLS["stage-35"]["five-update-tip-flow"]) == [
        "packet", "packet_sha256"]


def test_fail_fast_records_the_unexamined_controls_and_skips_the_scorer(tmp_path):
    import candidate_controls

    with gzip.open(HERE / "public-flow-samples.json.gz") as stream:
        original = json.load(stream)
    (tmp_path / "rotor.json").write_text(json.dumps(original["rotor-37"]))
    path = tmp_path / "candidate.json"
    path.write_text(json.dumps({"controls": {"rotor-37": {
        "peak-pressure-ladder": {"measurements": "rotor.json"}}}}))

    def unused_score(*args):
        raise AssertionError("An unexamined edition reached the scorer")

    code, output = candidate_controls.evaluate(
        path, ["rotor-37", "ls-89"], {"peak-pressure-ladder", "hub-inlet", "outlet-station"},
        {"rotor-37": ("unexamined", "pin")}, unused_score, fail_fast=True)
    assert code == 1
    assert output["stopped_at"] == "rotor-37/peak-pressure-ladder"
    assert output["short_check_counts"] == dict(selected=3, passed=0, failed=1, missing=0, unavailable=0, not_run=2)
    assert output["failed"] == [output["stopped_at"]]
    assert not output["missing_or_unavailable"]
    assert output["not_run"] == ["rotor-37/hub-inlet", "rotor-37/official-score", "ls-89/outlet-station"]
    assert not output["cases"]["ls-89"]["controls"]
    assert output["cases"]["rotor-37"]["official_score"]["status"] == "not run"


def test_fail_fast_missing_evidence_and_healthy_finish(tmp_path):
    path = tmp_path / "candidate.json"
    path.write_text(json.dumps({"controls": {"stage-35": {
        "mature-interface": {"history": str(HERE / "stage35_mature_interface/candidate.csv")}}}}))
    code, missing = check(path, "--case", "stage-35", "--fail-fast")
    assert code == 2 and missing["stopped_at"] == "stage-35/final-start"
    assert missing["failed"] == [] and missing["missing_or_unavailable"] == [missing["stopped_at"]]
    assert "stage-35/mature-interface" in missing["not_run"]
    code, healthy = check(path, "--case", "stage-35", "--control", "mature-interface", "--fail-fast")
    assert healthy["cases"]["stage-35"]["controls"]["mature-interface"]["wall_seconds"] > 0
    assert code == 0 and healthy["selected_checks_passed"]
    assert healthy["short_check_counts"] == dict(selected=1, passed=1, failed=0, missing=0, unavailable=0, not_run=0)
    assert healthy["stopped_at"] is None and healthy["not_run"] == []
    assert not healthy["spending_authorized"]


def test_restart_pair_retains_a_failure_and_refuses_unverified_evidence(tmp_path):
    def put(name, data):
        (tmp_path / name).write_bytes(data)
        return {"path": name, "sha256": hashlib.sha256(data).hexdigest()}

    head = b"Time_Iter,Outer_Iter,Inner_Iter,Pressure\n"
    ref = put("steady.csv", head + b"0,0,0,101\n0,0,1,101\n0,0,2,101\n")
    ramp = put("ramp.csv", head + b"0,0,0,101\n0,0,1,102\n0,0,2,103\n")
    flat_segments = [put("flat-1.csv", head + b"0,0,0,101\n0,0,1,101\n")]
    rising_segments = [put("ramp-1.csv", head + b"0,0,0,102\n"), put("ramp-2.csv", head + b"0,0,0,103\n")]
    spec = {"first_update": 1, "updates": 2, "arms": {
        "constant_pressure": {"reference": ref, "segments": flat_segments},
        "changing_pressure": {"reference": ramp, "segments": rising_segments}}}
    packet = tmp_path / "candidate.json"

    def run_pair():
        index = put("pair.json", json.dumps(spec).encode())
        packet.write_text(json.dumps({"controls": {"rotor-37": {"steady-restart-pair": {
            "comparison": index["path"], "comparison_sha256": index["sha256"]}}}}))
        code, report = check(packet, "--case", "rotor-37", "--control", "steady-restart-pair")
        return code, report["cases"]["rotor-37"]["controls"]["steady-restart-pair"]["evidence"]["arms"]

    code, arms = run_pair()
    assert code == 0 and arms["changing_pressure"]["updates"] == 2
    rising_segments[1] = put("ramp-2.csv", head + b"0,0,0,104\n")
    code, arms = run_pair()
    assert code == 1 and arms["changing_pressure"]["first_difference"]["global_index"] == 2
    assert arms["constant_pressure"]["matched"]
    flat_segments[0]["sha256"] = "0" * 64
    code, arms = run_pair()
    assert code == 2 and arms["constant_pressure"]["status"] == "unavailable"
    assert arms["changing_pressure"]["status"] == "failed"
