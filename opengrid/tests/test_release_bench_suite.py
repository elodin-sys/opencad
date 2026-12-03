"""The release bench suite must travel with its inputs and be selectable by the normal recipe."""
import hashlib
import json
import os
from pathlib import Path
import shutil
import subprocess
import sys

import pytest
try:
    import tomllib
except ModuleNotFoundError:
    import tomli as tomllib

ROOT = Path(__file__).resolve().parents[1]


def test_release_suite_and_corpus():
    packet = (ROOT / "bench/fixtures-release.toml").read_bytes()
    assert hashlib.sha256(packet).hexdigest() == "bfd1d423ad9d3c27b4cd7237d0f10b0ce8eb231d2a93632706b11becc7d413e1"
    fixtures = tomllib.loads(packet.decode())["fixture"]
    assert len({f["id"] for f in fixtures}) == 17
    assert sum(2*f["repeats"] for f in fixtures) == 462
    assert sum(f["repeats"] == 30 for f in fixtures) == 6
    for fixture in fixtures:
        for key in ("path", "case", "spec"):
            if key in fixture:
                path = (ROOT / fixture[key]).resolve()
                assert path.is_relative_to(ROOT) and path.exists(), (fixture["id"], key, path)


@pytest.mark.skipif(shutil.which("just") is None, reason="the just recipe requires just")
def test_bench_selects_the_supplied_suite_before_work(tmp_path):
    # Only record the build/run/compare arguments. Never start a complete benchmark in this test.
    venv = tmp_path / "venv"
    target = tmp_path / "target"
    recorder = tmp_path / "args.jsonl"
    for exe in (venv / "bin/python", target / "release/opengrid"):
        exe.parent.mkdir(parents=True)
        exe.write_text(f"#!{sys.executable}\nimport json,sys\nwith open({str(recorder)!r}, 'a') as f: print(json.dumps(sys.argv[1:]), file=f)\n")
        exe.chmod(0o755)
    env = dict(os.environ, OPENGRID_VENV=str(venv), CARGO_TARGET_DIR=str(target),
               OPENGRID_BENCH_OUTPUT_ROOT=str(tmp_path / "out"))
    for args, expected in (([], "bench/fixtures.toml"), (["bench/fixtures-release.toml"], "bench/fixtures-release.toml")):
        subprocess.run(["just", "bench", *args], cwd=ROOT, env=env, check=True, capture_output=True)
        build, run, compare = map(json.loads, recorder.read_text().splitlines())
        assert build[0] == "bench/locked_build.py"
        assert run[:4] == ["bench", "run", "--suite", expected] and compare[:2] == ["bench", "compare"]
        recorder.unlink()
    fail = subprocess.run(["just", "bench", "missing.toml"], cwd=ROOT, env=env, capture_output=True, text=True)
    assert fail.returncode == 2 and "missing.toml" in fail.stderr and not recorder.exists()
