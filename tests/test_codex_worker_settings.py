import json
import os
import sys

import pytest

from opencad.codex import thread_settings
from opencad.worker.codex_backend import dispatch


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
    for key in ("CODEX_MODEL", "CODEX_REASONING_EFFORT", "CODEX_THREAD_ID", "CODEX_SESSION_ID"):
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
