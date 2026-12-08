"""Process-local paths for design-bearing caches and scratch used by a private run."""

from __future__ import annotations

import os
import tempfile
from pathlib import Path


def engine_cwd() -> Path:
    """Engine wrappers run from the code root or a worker's own directory."""
    from opencad.workspace import CODE_ROOT, data_root, guard_path, private

    cwd = Path.cwd()
    return data_root() if private() and cwd == CODE_ROOT else guard_path(cwd)


def configure_private_runtime(root: Path) -> None:
    """Apply before importing backend modules which capture their cache paths on import."""
    from opencad.workspace import guard_path

    cache = guard_path(root / "results" / "_cache")
    temp = guard_path(root / "results" / "_tmp")
    for directory in (temp, cache):
        directory.mkdir(mode=0o700, parents=True, exist_ok=True)
    # gettempdir() memoizes its first result, and a child process starts with the inherited environment.
    tempfile.tempdir = str(temp)
    os.environ["TMPDIR"] = str(temp)

    for key, target in {
        "OPENCAD_CACHE_DIR": "evaluator",
        "OPENCAD_ENGINE_CACHE": "engine",
        "OPENCAD_TESS_CACHE": "tess",
        "OPENCAD_BISECT_CACHE": "bisect",
        "OPENCAD_ENGINE_PROBE": "engine-probe.json",
        "OPENCAD_ENGINE_LEDGER": "engine-ledger.jsonl",
    }.items():
        override = os.environ.get(key)
        # A nested critic can inherit an order-specific ledger or cache inside this same checkout.
        path = Path(override).resolve() if override else None
        dest = path if path and path.is_relative_to(root) else cache / target
        os.environ[key] = str(guard_path(dest))
