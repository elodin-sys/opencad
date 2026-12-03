"""Run the real Azure job guard shell with controlled nproc and cgroup fixtures."""

import json
import os
import shlex
import subprocess
import sys

import pytest

from opencad.sim import remote


@pytest.mark.parametrize(("visible", "affinity", "quota", "should_run"), [
    (368, 368, "max 100000", True),
    (368, 368, "36800000 100000", True),
    (367, 367, "max 100000", False),
    (1, 368, "max 100000", False),
    (368, 1, "max 100000", False),
    (368, 368, "36799999 100000", False),
])
def test_guard_checks_availability_before_forwarding_original_argv(tmp_path, visible, affinity, quota, should_run):
    cpu_max = tmp_path / "cpu.max"
    cpu_max.write_text(quota + "\n")
    guard = remote._AZURE_JOB_GUARD.replace("/sys/fs/cgroup/cpu.max", shlex.quote(str(cpu_max)))
    nproc = 'nproc() { if [ -n "${OMP_NUM_THREADS:-}" ]; then echo "$VISIBLE"; else echo "$AFFINITY"; fi; }\n'
    env = {**os.environ, "OMP_NUM_THREADS": "1", "VISIBLE": str(visible), "AFFINITY": str(affinity)}
    args = ["", "two words", "$HOME; exit 99", "single'quote", "line\nbreak", "--help"]
    payload = "import json,sys; print(json.dumps(sys.argv[1:])); sys.exit(17)"
    result = subprocess.run(
        ["/bin/sh", "-c", nproc + guard, "opencad-azure-job", "368", sys.executable, "-c", payload, *args],
        env=env, capture_output=True, text=True,
    )
    if should_run:
        assert result.returncode == 17 and json.loads(result.stdout) == args
    else:
        assert result.returncode == 2 and result.stdout == ""
        assert "requires 368 usable CPUs" in result.stderr
