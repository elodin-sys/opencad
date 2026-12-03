import json
import subprocess
import sys
from pathlib import Path

HERE = Path(__file__).resolve().parent


def call(*args):
    proc = subprocess.run([sys.executable, "-IB", str(HERE / "check.py"), *args],
                          capture_output=True, text=True, check=False)
    return proc.returncode, json.loads(proc.stdout)


def test_observed_failure_and_independent_same_grid_control():
    code, run = call()
    assert code == 1 and run["assessment"] == "observed_native_nan"
    abort = run["same_grid_cases"]["nearstall"]
    assert (abort["written_rows"], abort["last_written_outer"], abort["reporter_rank"]) == (14, 13, 39)
    assert abort["first_bad_point_or_equation"] is None and not run["native_restart_replayed"]
    code, control = call("--case", "peak")
    assert code == 0 and control["assessment"] == "completed_native_control"
    assert control["same_grid_cases"] == run["same_grid_cases"]
    assert control["same_grid_cases"]["peak"]["last_printed_outer"] == 7999


def test_mixed_or_missing_evidence_is_unverified(tmp_path):
    evidence = tmp_path / "evidence.json"
    code, result = call("--evidence", evidence)
    assert code == 2 and result["assessment"] == "unverified"
    packet = json.loads((HERE / "evidence.json").read_bytes())
    sources = packet["sources"]
    sources["level-1/nearstall/log.su2.0"] = sources["level-1/peak/log.su2"]
    evidence.write_text(json.dumps(packet))
    code, result = call("--evidence", evidence)
    assert code == 2 and result["assessment"] == "unverified"


def test_partial_original_archive_is_unverified(tmp_path):
    (tmp_path / "level-1").mkdir()
    (tmp_path / "level-1/cases.json").write_text('{"cases": []}')
    code, result = call("--archive", tmp_path)
    assert code == 2 and result["assessment"] == "unverified"
