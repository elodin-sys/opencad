"""Structured solver monitoring and phase-aware watchdog policy."""

import json
from pathlib import Path

from opencad.sim.monitor import JobMonitor, WatchdogPolicy, summary

FIXTURES = Path(__file__).parent / "fixtures" / "sim-monitor"


def test_stage35_begin_solver_without_one_iteration_aborts_at_thirty_minutes(tmp_path):
    policy = WatchdogPolicy(warning_s=300, first_iteration_s=1800, no_progress_s=900, preprocess_s=3600, consecutive=3)
    monitor = JobMonitor(tmp_path, "level-0.64", policy=policy, now=0)
    stuck = {
        "phase": "solver",
        "case": "choke",
        "config": "start.cfg",
        "progress": "Begin Solver",
        "iteration": None,
        "history_rows": 0,
        "container": {"status": "running", "cpu": "36800%"},
        "files": {"history": {"size": 927, "mtime": 1}, "log": {"size": 18231, "mtime": 1}},
    }
    assert monitor.observe(stuck, now=0).state == "ok"
    assert monitor.observe(stuck, now=600).state == "warning"
    assert monitor.observe(stuck, now=1200).state == "warning"
    decision = monitor.observe(stuck, now=1800)
    assert decision.state == "abort"
    assert "no first solver iteration" in decision.reason
    rows = [json.loads(line) for line in (tmp_path / "monitor.jsonl").read_text().splitlines()]
    assert rows[-1]["watchdog"]["state"] == "abort"
    assert json.loads((tmp_path / "monitor-current.json").read_text())["snapshot"]["case"] == "choke"


def test_healthy_solver_iterations_reset_staleness_and_never_abort(tmp_path):
    monitor = JobMonitor(
        tmp_path,
        "level-1",
        policy=WatchdogPolicy(warning_s=300, first_iteration_s=1800, no_progress_s=900, preprocess_s=3600, consecutive=3),
        now=0,
    )
    for elapsed, iteration in ((0, None), (60, 1), (240, 50), (420, 100), (780, 150), (1140, 200)):
        snapshot = {
            "phase": "solver",
            "case": "peak",
            "iteration": iteration,
            "history_rows": iteration or 0,
            "progress": "Begin Solver" if iteration is None else f"iteration {iteration}",
            "container": {"status": "running"},
            "files": {"history": {"size": 1000 + (iteration or 0), "mtime": elapsed}},
        }
        assert monitor.observe(snapshot, now=elapsed).state == "ok"


def test_cpu_activity_does_not_count_as_solver_progress(tmp_path):
    policy = WatchdogPolicy(warning_s=10, first_iteration_s=20, no_progress_s=20, preprocess_s=30, consecutive=2)
    monitor = JobMonitor(tmp_path, "job", policy=policy, now=0)
    base = {
        "phase": "solver",
        "iteration": None,
        "history_rows": 0,
        "files": {"history": {"size": 100, "mtime": 1}},
        "container": {"status": "running", "cpu": "100%"},
    }
    monitor.observe(base, now=0)
    monitor.observe({**base, "container": {**base["container"], "cpu": "200%"}}, now=10)
    decision = monitor.observe({**base, "container": {**base["container"], "cpu": "300%"}}, now=20)
    assert decision.state == "abort"


def test_container_exit_without_done_marker_aborts_after_the_finalize_window(tmp_path):
    monitor = JobMonitor(tmp_path, "job", policy=WatchdogPolicy(finalize_s=360), now=0)
    snapshot = {"phase": "solver", "iteration": 8000, "container": {"status": "exited"}}
    assert monitor.observe(snapshot, now=1).state == "warning"
    assert monitor.observe(snapshot, now=300).state == "warning"
    decision = monitor.observe(snapshot, now=361)
    assert decision.state == "abort"
    assert "container exited" in decision.reason


def test_a_finished_run_finalizing_on_the_vm_is_not_aborted(tmp_path):
    monitor = JobMonitor(tmp_path, "job", policy=WatchdogPolicy(finalize_s=360), now=0)
    monitor.observe({"phase": "solver", "iteration": 7999, "container": {"status": "running"}}, now=0)
    assert monitor.observe({"phase": "solver", "iteration": 8000, "container": {"status": "exited"}}, now=15).state == "warning"
    assert monitor.observe({"phase": "postprocess", "container": {"status": "exited"}}, now=200).state == "warning"
    assert monitor.observe({"done": {"code": 0, "seconds": 19885.4}, "container": {"status": "exited"}}, now=215).state == "ok"


def test_plain_summary_includes_phase_case_iteration_and_watchdog(tmp_path):
    monitor = JobMonitor(tmp_path, "job", policy=WatchdogPolicy(warning_s=1, consecutive=2), now=0)
    snapshot = {"phase": "solver", "case": "peak", "iteration": 42, "ranks": 176, "progress": "advance"}
    monitor.observe(snapshot, now=0)
    monitor.observe(snapshot, now=1)
    decision = monitor.observe(snapshot, now=2)
    text = summary(snapshot, decision)
    assert "solver | peak | iter 42 | 176 ranks" in text
    assert "WARNING" in text


def test_archived_stage35_and_rotor37_traces_replay_without_false_decisions(tmp_path):
    policy = WatchdogPolicy(warning_s=300, first_iteration_s=1800, no_progress_s=900, preprocess_s=3600, consecutive=3)
    outcomes = {}
    for name in ("stage35-level064-hang", "rotor37-level064-healthy"):
        trace = json.loads((FIXTURES / f"{name}.json").read_text())
        monitor = JobMonitor(tmp_path / name, name, policy=policy, now=0)
        outcomes[name] = [monitor.observe(row["snapshot"], now=row["at_s"]).state for row in trace["events"]]
    assert outcomes["stage35-level064-hang"][-1] == "abort"
    assert "abort" not in outcomes["rotor37-level064-healthy"]
