import json
import os
import subprocess
import sys
from pathlib import Path

import pytest

from opencad.codex import thread_settings
from opencad.worker.codex_backend import dispatch

WORKFLOW_LAUNCHER = Path(__file__).resolve().parents[1] / ".agents/skills/codex-worker/scripts/run_workflow.py"


def rollout(home, thread_id, model, effort):
    path = home / "sessions/2026/01/01" / f"rollout-2026-01-01T00-00-00-{thread_id}.jsonl"
    path.parent.mkdir(parents=True, exist_ok=True)
    with path.open("a") as stream:
        print(json.dumps({"timestamp": "2026-01-01T00:00:00Z", "type": "turn_context",
                          "payload": {"model": model, "effort": effort}}), file=stream)
    return path


@pytest.fixture
def worker(tmp_path, monkeypatch):
    home = tmp_path / "codex-home"
    monkeypatch.setenv("CODEX_HOME", str(home))
    for key in (
        "CODEX_MODEL", "CODEX_REASONING_EFFORT", "CODEX_THREAD_ID", "CODEX_SESSION_ID",
        "CODEX_SERVICE_TIER", "CODEX_CONTEXT_WINDOW", "CODEX_COMPACT_LIMIT",
    ):
        monkeypatch.delenv(key, raising=False)
    # Mimic codex exec's real file/event protocols without making any network or model call.
    cli = tmp_path / "codex"
    cli.write_text(f"#!{sys.executable}\n" + """
import json, os, sys
from datetime import datetime, timezone
from pathlib import Path

argv = sys.argv[1:]
home = Path(os.environ["CODEX_HOME"])
home.mkdir(parents=True, exist_ok=True)
(home / "argv.json").write_text(json.dumps(argv))
(home / "cwd.txt").write_text(os.getcwd())
cfg = dict(argv[i + 1].split("=", 1) for i, arg in enumerate(argv) if arg == "-c")
thread = argv[2] if argv[1] == "resume" else "new-worker"
if not os.environ.get("NO_TEST_CONTEXT"):
    settings = {key: json.loads(cfg[key]) for key in ("model", "model_reasoning_effort") if key in cfg}
    model = os.environ.get("TEST_OBSERVED_MODEL", settings.get("model", "configured-cli-model"))
    effort = os.environ.get("TEST_OBSERVED_EFFORT", settings.get("model_reasoning_effort", "medium"))
    path = home / "sessions/2026/01/01" / f"rollout-2026-01-01T00-00-00-{thread}.jsonl"
    path.parent.mkdir(parents=True, exist_ok=True)
    with path.open("a") as f:
        print(json.dumps({"timestamp": datetime.now(timezone.utc).isoformat(), "type": "turn_context",
                          "payload": {"model": model, "effort": effort}}), file=f)
print(json.dumps({"type": "thread.started", "thread_id": thread}))
print(json.dumps({"type": "turn.completed", "usage": {"input_tokens": 4, "output_tokens": 2}}))
Path(argv[argv.index("-o") + 1]).write_text("## Result\\nDone.\\n")
""")
    cli.chmod(0o755)
    monkeypatch.setenv("PATH", str(tmp_path) + os.pathsep + os.environ["PATH"])

    def invoke(**kwargs):
        result = dispatch("make a report", cd=tmp_path, run_dir=tmp_path / "run", timeout=60,
                          echo=False, network_retries=0, **kwargs)
        assert result.ok, result.failure
        args = json.loads((home / "argv.json").read_text())
        config = dict(args[i + 1].split("=", 1) for i, arg in enumerate(args) if arg == "-c")
        chosen = {k: json.loads(config[k]) for k in ("model", "model_reasoning_effort") if k in config}
        settings = json.loads((result.run_dir / "settings.json").read_text())
        return chosen, settings, result

    return home, invoke


def test_inherits_only_the_named_coordinators_last_turn(worker, monkeypatch):
    home, invoke = worker
    rollout(home, "coordinator", "previous", "low")
    own = rollout(home, "coordinator", "gpt-6.2-astra", "ultra")
    rollout(home, "other-coordinator", "wrong", "medium")
    monkeypatch.setenv("CODEX_THREAD_ID", "coordinator")
    monkeypatch.setenv("CODEX_SESSION_ID", "other-coordinator")
    with own.open("a") as stream:
        print(json.dumps({"type": "event_msg", "payload": {"type": "turn_context"}}), file=stream)
        stream.write('{"type":"turn_context","payload":')
    assert thread_settings("*") == (None, None)
    chosen, settings, result = invoke()
    assert chosen == {"model": "gpt-6.2-astra", "model_reasoning_effort": "ultra"}
    assert result.model == settings["model"] == settings["requested_model"] == "gpt-6.2-astra"
    assert result.metrics["reasoning_effort"] == settings["reasoning_effort"] == "ultra"


def test_missing_coordinator_lets_the_cli_choose_and_reports_what_it_ran(worker):
    home, invoke = worker
    rollout(home, "unrelated", "wrong", "ultra")
    chosen, settings, result = invoke()
    assert chosen == {}
    assert settings["requested_model"] is None and settings["requested_reasoning_effort"] is None
    assert result.model == settings["model"] == "configured-cli-model"
    assert result.metrics["reasoning_effort"] == settings["reasoning_effort"] == "medium"


def test_env_and_role_overrides_and_separate_observed_identity(worker, monkeypatch):
    home, invoke = worker
    rollout(home, "coordinator", "default", "low")
    monkeypatch.setenv("CODEX_SESSION_ID", "coordinator")
    monkeypatch.setenv("CODEX_MODEL", "from-env")
    monkeypatch.setenv("TEST_OBSERVED_MODEL", "actual-provider-model")
    monkeypatch.setenv("TEST_OBSERVED_EFFORT", "low")
    chosen, settings, result = invoke(effort="ultra")
    assert chosen == {"model": "from-env", "model_reasoning_effort": "ultra"}
    assert settings["requested_model"] == "from-env" and settings["requested_reasoning_effort"] == "ultra"
    assert result.metrics["reasoning_effort"] == settings["reasoning_effort"] == "low"
    assert result.model == settings["model"] == "actual-provider-model"
    monkeypatch.setenv("CODEX_REASONING_EFFORT", "high")
    chosen, _, _ = invoke(model="role-model")
    assert chosen == {"model": "role-model", "model_reasoning_effort": "high"}
    monkeypatch.delenv("CODEX_MODEL")
    chosen, _, _ = invoke()
    assert chosen == {"model": "default", "model_reasoning_effort": "high"}


def test_resume_keeps_worker_settings_and_cannot_attest_a_stale_turn(worker, monkeypatch):
    home, invoke = worker
    rollout(home, "coordinator", "different-parent", "high")
    rollout(home, "existing-worker", "previous-worker-model", "low")
    monkeypatch.setenv("CODEX_THREAD_ID", "coordinator")
    chosen, settings, result = invoke(resume="existing-worker", model="new-override", effort="ultra")
    assert chosen == {"model": "previous-worker-model", "model_reasoning_effort": "low"}
    assert result.thread_id == "existing-worker"
    assert result.model == settings["model"] == "previous-worker-model"
    assert result.metrics["reasoning_effort"] == "low"
    monkeypatch.setenv("NO_TEST_CONTEXT", "1")
    _, settings, result = invoke(resume="existing-worker")
    assert result.model == "" and result.metrics == {}
    assert settings["model"] is None and settings["reasoning_effort"] is None


def test_resume_without_a_readable_prior_turn_delegates_to_native_resume(worker, monkeypatch):
    home, invoke = worker
    rollout(home, "coordinator", "parent", "ultra")
    monkeypatch.setenv("CODEX_THREAD_ID", "coordinator")
    chosen, _, result = invoke(resume="remote-worker", model="fresh-override")
    assert chosen == {}
    assert result.thread_id == "remote-worker"


def test_workflow_launcher_uses_the_active_turn_despite_ambient_overrides(worker, monkeypatch):
    home, _ = worker
    overrides = {
        "CODEX_THREAD_ID": "coordinator",
        "CODEX_MODEL": "ambient-model",
        "CODEX_REASONING_EFFORT": "low",
        "OPENCAD_MODEL": "global-model",
        "OPENCAD_MODEL_DRAFT": "role-model",
        "OPENCAD_CODEX_EFFORT": "max",
        "OPENCAD_CODEX_EFFORT_DRAFT": "minimal",
        "OPENCAD_WORKER": "cursor",
        "OPENCAD_CODEX_NO_FALLBACK": "0",
    }
    for key, value in overrides.items():
        monkeypatch.setenv(key, value)

    probe = """
import json
import os
from opencad.worker import profiles, selected_backend

draft = profiles.profile("draft")
print(json.dumps([
    selected_backend(), os.environ["OPENCAD_CODEX_NO_FALLBACK"], draft.model, draft.codex_effort,
    os.environ["CODEX_MODEL"], os.environ["CODEX_REASONING_EFFORT"],
]))
"""
    for model, effort in [("gpt-6.2-astra", "ultra"), ("gpt-6.2-sol", "high")]:
        rollout(home, "coordinator", model, effort)
        result = subprocess.run(
            [sys.executable, str(WORKFLOW_LAUNCHER), "-c", probe],
            check=True,
            capture_output=True,
            text=True,
            timeout=10,
        )
        assert json.loads(result.stdout) == ["codex", "1", "inherit", None, model, effort]

    assert {key: os.environ[key] for key in overrides} == overrides


def test_workflow_launcher_reports_missing_chat_settings_before_running(worker):
    result = subprocess.run(
        [sys.executable, str(WORKFLOW_LAUNCHER), "-c", "print('child ran')"],
        check=False,
        capture_output=True,
        text=True,
        timeout=10,
    )
    assert result.returncode == 1
    assert result.stdout == ""
    assert "Could not read the active Codex turn's model and reasoning effort" in result.stderr


def test_resume_preserves_working_directory(worker, tmp_path):
    home, _ = worker
    work = tmp_path / "model-work"
    work.mkdir()
    rollout(home, "existing-worker", "gpt-6.2-astra", "ultra")
    result = dispatch("continue", cd=work, run_dir=tmp_path / "run-resume", resume="existing-worker", timeout=60, echo=False, network_retries=0)
    assert result.ok, result.failure
    assert Path((home / "cwd.txt").read_text()).resolve() == work.resolve()
    args = json.loads((home / "argv.json").read_text())
    cfg = dict(args[i + 1].split("=", 1) for i, arg in enumerate(args) if arg == "-c")
    assert json.loads(cfg["sandbox_mode"]) == "workspace-write"
    assert str(work.resolve()) in [str(Path(p).resolve()) for p in json.loads(cfg["sandbox_workspace_write.writable_roots"])]


def test_context_window_and_service_tier_overrides(worker, monkeypatch):
    home, invoke = worker
    _, settings, _ = invoke()
    args = json.loads((home / "argv.json").read_text())
    cfg = dict(args[i + 1].split("=", 1) for i, arg in enumerate(args) if arg == "-c")
    assert cfg["service_tier"] == '"fast"' and cfg["model_auto_compact_token_limit"] == "160000"
    assert "model_context_window" not in cfg and settings["compact_limit"] == "160000"

    monkeypatch.setenv("CODEX_SERVICE_TIER", "ultrafast")
    monkeypatch.setenv("CODEX_CONTEXT_WINDOW", "872000")
    _, settings, _ = invoke()
    args = json.loads((home / "argv.json").read_text())
    cfg = dict(args[i + 1].split("=", 1) for i, arg in enumerate(args) if arg == "-c")
    assert cfg["service_tier"] == '"ultrafast"' and cfg["model_context_window"] == "872000"
    assert "model_auto_compact_token_limit" not in cfg
    assert settings["service_tier"] == "ultrafast" and settings["context_window"] == "872000" and settings["compact_limit"] == "catalog"

    monkeypatch.setenv("CODEX_COMPACT_LIMIT", "750000")
    _, settings, _ = invoke()
    args = json.loads((home / "argv.json").read_text())
    cfg = dict(args[i + 1].split("=", 1) for i, arg in enumerate(args) if arg == "-c")
    assert cfg["model_auto_compact_token_limit"] == "750000" and settings["compact_limit"] == "750000"


def test_assembly_cli_accepts_worker_flag(monkeypatch):
    from opencad import worker as worker_mod
    from opencad.assembly import cli as asm_cli

    monkeypatch.delenv("OPENCAD_WORKER", raising=False)
    parser = asm_cli.build_parser()
    assert parser.parse_args(["drive", "demo", "--worker", "codex"]).worker == "codex"
    assert parser.parse_args(["part", "demo-leaf", "--worker", "codex"]).worker == "codex"

    seen: list[str] = []
    monkeypatch.setattr("opencad.assembly.parts.drive_part", lambda *a, **k: seen.append(worker_mod.selected_backend()) or 0)
    assert asm_cli.main(["part", "demo-leaf", "--worker", "codex"]) == 0
    assert seen == ["codex"] and worker_mod.selected_backend() == "codex"


def test_transient_rate_limit_error_cleared_on_turn_completed(tmp_path, monkeypatch):
    home = tmp_path / "codex-home"
    monkeypatch.setenv("CODEX_HOME", str(home))
    cli = tmp_path / "codex"
    cli.write_text(f"#!{sys.executable}\n" + """
import json, sys
from pathlib import Path

argv = sys.argv[1:]
print(json.dumps({"type": "thread.started", "thread_id": "retry-worker"}))
print(json.dumps({"type": "error", "message": "Reconnecting... 2/5 (rate limit exceeded: Please try again in 117ms.)"}))
print(json.dumps({"type": "turn.completed", "usage": {"input_tokens": 10, "output_tokens": 5}}))
Path(argv[argv.index("-o") + 1]).write_text("## Result\\nRecovered.\\n")
""")
    cli.chmod(0o755)
    monkeypatch.setenv("PATH", str(tmp_path) + os.pathsep + os.environ["PATH"])
    from opencad.worker import codex_backend

    result = dispatch("do work", cd=tmp_path, run_dir=tmp_path / "run", timeout=60, echo=False, network_retries=0)
    assert result.ok, result.failure
    assert result.failure == ""
    assert not codex_backend.result_exhausted(result)
