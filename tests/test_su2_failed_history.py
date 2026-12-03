"""The ordinary generated SU2 driver retains fresh failure evidence before a retry overwrites it."""
import json
import os
import shutil
import subprocess
import sys

import pytest

from opencad.sim import remote, su2


DECK = "MULTIZONE= YES\nCONFIG_LIST= ( rotor.cfg, stator.cfg )\nWRT_ZONE_HIST= YES\nOUTER_ITER= 8\nCFL_NUMBER= 10\n"
HISTORIES = ("run.csv", "history_0.csv", "history_1.csv")
CHILD = r"""
import os, sys
from pathlib import Path
first = not Path('called').exists()
Path('called').touch()
mode = os.environ['NATIVE_MODE']
fail = first and mode != 'healthy'
master = Path(sys.argv[-1]).with_suffix('.csv').name
for name in (master, 'history_0.csv', 'history_1.csv'):
    if fail and mode in ('stale', 'touch') and name != 'history_0.csv':
        if mode == 'touch':
            os.utime(name)
        continue
    value = 'first' if fail else 'retry'
    n = 24000 if fail and mode == 'large' else 4 if fail else 8
    append = fail and mode == 'append'
    with Path(name).open('a' if append else 'w') as output:
        if not append:
            output.write('Outer_Iter,marker\n')
        for i in range(n):
            output.write(f'{i},{value}\n')
if fail:
    print('WARNING: Open MPI tried to bind a process but failed')
    if mode == 'large':
        print('large native banner\n' * 22000)
    print('Error in function CSolver::SetResidual_RMS')
    print('A NaN was detected in the residual')
    if mode == 'large':
        print('MPI shutdown detail\n' * 22000)
    print('MPI_ABORT was invoked')
    sys.exit(7)
print('Exit Success (SU2_CFD)')
"""


def exercise(tmp_path, monkeypatch, mode):
    monkeypatch.chdir(tmp_path)
    monkeypatch.setenv("PATH", str(tmp_path) + os.pathsep + os.environ["PATH"])
    monkeypatch.setenv("NATIVE_MODE", mode)
    (tmp_path / "cases.json").write_text('{"cases":[]}')
    exe = tmp_path / "mpirun"
    exe.write_text(f"#!{sys.executable}\n" + CHILD)
    exe.chmod(0o755)
    directory = tmp_path / "peak"
    directory.mkdir()
    (directory / "case.cfg").write_text(DECK)
    for name in HISTORIES:
        (directory / name).write_text("Outer_Iter,marker\n0,previous-phase\n")
    ns = {}
    exec(compile(su2.DRIVER, "drive.py", "exec"), ns)
    ns.update(c={"dir": "peak", "row_scales": [1, 1]}, guard_search=False, trial_recorder=None)
    assert ns["solve"]("peak", DECK, "run.cfg") == (0, int(mode != "healthy"))
    for name in HISTORIES:
        assert (directory / name).read_text().splitlines()[-1] == "7,retry"
    return directory, ns


@pytest.mark.parametrize("mode", ["fresh", "stale", "touch", "append"])
def test_two_zone_retry_retains_just_the_first_fresh_failure(tmp_path, monkeypatch, mode):
    directory, ns = exercise(tmp_path, monkeypatch, mode)
    [capture] = directory.glob("failed-attempt-*-run")
    record = json.loads((capture / "manifest.json").read_bytes())
    assert (record["config"], record["attempt"], record["exit_code"]) == ("run.cfg", 0, 7)
    assert "NaN" in (capture / "log.su2").read_text()
    assert record["log"]["native_error_excerpt"]["text"].startswith("Error in function")
    wanted = ("history_0.csv",) if mode in ("stale", "touch") else HISTORIES
    for name in wanted:
        assert (capture / name).read_text().splitlines() == ["Outer_Iter,marker"] + [f"{i},first" for i in range(4)]
        assert record["histories"][name]["complete_rows"] == 4
    for name in set(HISTORIES) - set(wanted):
        assert not (capture / name).exists()
        cause = record["histories"][name]["status"]
        assert cause in ({"unchanged", "prior_bytes_indistinguishable"} if mode == "touch" else {"unchanged"})
    assert "first" not in (directory / "history.csv").read_text()
    # Another failing search/final with the same phase cannot replace this first packet.
    (directory / "called").unlink()
    assert ns["solve"]("peak", DECK, "run.cfg") == (0, 1)
    assert list(directory.glob("failed-attempt-*-run")) == [capture]
    assert json.loads((capture / "manifest.json").read_bytes()) == record
    (directory / "called").unlink()
    if mode == "touch":
        (directory / "start.csv").write_text("Outer_Iter,marker\n0,previous-phase\n")
    assert ns["solve"]("peak", DECK, "start.cfg") == (0, 1)
    assert len(list(directory.glob("failed-attempt-*-start"))) == 1


def test_healthy_native_has_no_failed_history_packet(tmp_path, monkeypatch):
    directory, _ = exercise(tmp_path, monkeypatch, "healthy")
    assert not list(directory.glob("failed-attempt-*"))


def test_large_failure_keeps_bounded_raw_log_segments_and_history_prefix(tmp_path, monkeypatch):
    directory, _ = exercise(tmp_path, monkeypatch, "large")
    [capture] = directory.glob("failed-attempt-*-run")
    log = (directory / "log.su2.0").read_bytes()
    assert (capture / "log.su2.head").read_bytes() == log[:64 * 1024]
    assert (capture / "log.su2.tail").read_bytes() == log[-192 * 1024:]
    record = json.loads((capture / "manifest.json").read_bytes())
    source = record["log"]["native_error_excerpt"]
    assert log[source["offset"]:].startswith(b"Error in function")
    for name in HISTORIES:
        meta = record["histories"][name]
        assert meta["truncated"] and meta["saved_bytes"] == 64 * 1024
        assert meta["complete_rows"] == (capture / name).read_bytes().count(b"\n") - 1


@pytest.mark.skipif(not shutil.which("rsync"), reason="requires rsync")
def test_rsync_upload_excludes_old_failure_and_normal_or_watchdog_pull_retains_new_failure(tmp_path, monkeypatch):
    # Use the production rsync arguments against local directories. No SSH or cloud program is invoked.
    def local_transfer(args, *, timeout):
        endpoints = [v.split("fake-host:", 1)[-1] for v in args[-2:]]
        return subprocess.run([*args[:-2], *endpoints], check=True, capture_output=True)

    monkeypatch.setattr(remote, "_command", local_transfer)
    submitted, guest, normal, watchdog = [tmp_path / name for name in ("submitted", "guest", "normal", "watchdog")]
    for path in (submitted, guest, normal, watchdog):
        path.mkdir()
    old = submitted / "peak/failed-attempt-old-run"
    old.mkdir(parents=True)
    (old / "manifest.json").write_text("previous occurrence")
    (old.parent / "run.cfg").write_text(DECK)
    remote._rsync("fake-host", submitted, str(guest), exclude=su2.FAILED_ATTEMPT_UPLOAD_EXCLUDE)
    assert (guest / "peak/run.cfg").is_file() and not (guest / "peak" / old.name).exists()
    fresh = guest / "peak/failed-attempt-new-run"
    fresh.mkdir()
    (fresh / "history_0.csv").write_text("new file")
    private = guest / "peak/.failed-attempt-incomplete"
    private.mkdir()
    (private / "manifest.json").write_text("in progress")
    remote._rsync("fake-host", normal, str(guest), pull=True, include=su2.PULL, exclude=su2.PULL_EXCLUDE)
    remote._pull_diagnostics("fake-host", watchdog, str(guest), {})
    for path in (normal, watchdog):
        assert (path / "peak" / fresh.name / "history_0.csv").read_text() == "new file"
        assert not (path / "peak" / private.name).exists()

