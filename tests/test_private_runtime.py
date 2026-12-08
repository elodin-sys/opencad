"""Exercise worker and cache isolation with synthetic trees, offline."""

import importlib.util
import json
import os
from pathlib import Path
import sys
import tempfile
from unittest.mock import patch

import pytest

from opencad import paths, workspace
from opencad.runtime_paths import configure_private_runtime
from opencad.worker import orders, state


@pytest.fixture
def private_root(tmp_path, monkeypatch):
    root = tmp_path / "app"
    mount = root / "ocad"
    mount.mkdir(parents=True)
    monkeypatch.setattr(workspace, "CODE_ROOT", root)
    monkeypatch.setattr(workspace, "validate_private_mount", lambda: mount)
    monkeypatch.setattr(paths, "DESIGNS", mount / "designs")
    monkeypatch.setattr(paths, "PARTS_BASE", mount / "parts")
    monkeypatch.setattr(paths, "RESULTS_BASE", mount / "results")
    monkeypatch.setattr(tempfile, "tempdir", None)
    with patch.dict(os.environ, {"OPENCAD_WORKSPACE": "ocad"}):
        yield mount


def test_private_managed_caches_and_temp_follow_children(private_root, tmp_path, monkeypatch):
    from opencad import cache, quick

    ledger = private_root / "results" / "a" / "order" / "ledger.jsonl"
    monkeypatch.setenv("OPENCAD_ENGINE_LEDGER", str(ledger))
    monkeypatch.setenv("OPENCAD_ENGINE_CACHE", str(tmp_path / "unrelated-engine"))
    configure_private_runtime(private_root)
    assert cache.root().is_relative_to(private_root)
    assert quick.engine_cache_dir().is_relative_to(private_root)
    assert Path(os.environ["OPENCAD_TESS_CACHE"]).is_relative_to(private_root)
    assert os.environ["OPENCAD_ENGINE_LEDGER"] == str(ledger)
    with tempfile.NamedTemporaryFile() as temporary:
        assert Path(temporary.name).is_relative_to(private_root)
    assert os.environ["TMPDIR"] == tempfile.gettempdir()
    assert not (tmp_path / "unrelated-engine").exists()


def test_private_orders_and_checkpoints_cannot_resume_in_another_workspace(private_root, monkeypatch):
    from opencad.backends.registry import get

    result = private_root / "results" / "cadquery" / "demo"
    order = orders.issue(result, key="model", role="model", part="demo", brief="Model the part.",
                         cwd=private_root / "parts" / "cadquery" / "demo", model="inherit", budget_s=60)
    record = json.loads(orders.next_line(order, idle=True).removeprefix("NEXT "))
    assert record["workspace"] == "ocad" and "--private" in record["dispatch"]
    assert "--private" in get("cadquery").language.critics()["quick"]
    assert "--private" in order.brief_path.read_text()
    state.save(result, {"stage": "gates"})
    for path in (state.path(result), order.dir / orders.ORDER_FILE):
        raw = json.loads(path.read_text())
        raw.pop("workspace")  # an order/checkpoint copied from a pre-feature public run
        path.write_text(json.dumps(raw))
    with pytest.raises(workspace.WorkspaceError, match="different workspace"):
        state.load(result)
    with pytest.raises(workspace.WorkspaceError, match="different workspace"):
        orders.load(order.dir)


def test_private_standalone_review_rejects_public_output_before_prompt_is_written(private_root, monkeypatch):
    script = paths.REPO_ROOT / ".agents" / "skills" / "codex-worker" / "scripts" / "codex_exec.py"
    spec = importlib.util.spec_from_file_location("ocad_review_test", script)
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    public_dir = private_root.parent / "results" / "_spikes" / "test"
    monkeypatch.setattr(sys, "argv", [str(script), "--private", "--read-only", "--cd", str(private_root),
                                     "--run-dir", str(public_dir), "synthetic review"])
    assert module.main() == 2
    assert not public_dir.exists()
