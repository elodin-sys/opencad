"""The admission guard must bind two fields to the selected producer, even when both are individually genuine."""

import hashlib
import json
import subprocess
import sys
from pathlib import Path

import pytest

CLI = Path(__file__).with_name("stage35_cloud_preflight.py")
ROOT = CLI.resolve().parents[3]
ARCHIVE = ROOT / "results/_spikes/opengrid/105-su2-convergence-speed/runs/G-s35l1"


def invoke(*args):
    job = subprocess.run(
        [sys.executable, "-IB", str(CLI), *map(str, args)], capture_output=True, text=True, timeout=20, check=False
    )
    return job.returncode, json.loads(job.stdout)


@pytest.mark.skipif(
    not ARCHIVE.is_dir(), reason="The original Stage 35 native fields are required"
)
def test_valid_files_from_different_native_steps_are_refused():
    # These have matching point counts, grid, native field names and row length.
    valid, healthy = invoke("--public-control", "coarse-first-4000")
    assert valid == 0 and healthy["rotor"]["minimum_K"] > 100
    # The other stator is itself an authentic, healthy stator from the subsequent native execution.
    other_code, other = invoke("--public-control", "coarse-step-1500")
    assert other_code == 1 and other["stator"]["below_floor"] == other["stator"]["invalid_rows"] == 0
    result, mismatch = invoke(
        "--public-control", "coarse-first-4000", "--pair", ARCHIVE / "first_0.dat", ARCHIVE / "step_1.dat"
    )
    assert result == 2 and mismatch["status"] == "input_error"
    assert "differs from its supplied receipt" in mismatch["detail"] and mismatch["provider_calls"] == 0


def test_unknown_prepared_receipt_does_not_authorize_even_with_its_own_digest(tmp_path):
    unregistered = tmp_path / "input-receipt.json"
    unregistered.write_text('{"slot":"unregistered/peak"}')
    code, result = invoke(
        "--prepared", unregistered, "--prepared-sha256", hashlib.sha256(unregistered.read_bytes()).hexdigest()
    )
    assert code == 2 and result["status"] == "input_error" and result["provider_calls"] == 0
