"""Run an OpenCAD skill command with the active Codex turn's worker settings."""

import os
import sys

from opencad.codex import thread_settings


def main() -> None:
    args = sys.argv[1:]
    if not args:
        raise SystemExit("Usage: run_workflow.py <Python arguments>")

    parent = os.environ.get("CODEX_THREAD_ID") or os.environ.get("CODEX_SESSION_ID")
    model, effort = thread_settings(parent)
    if not model or not effort:
        raise SystemExit(
            "Could not read the active Codex turn's model and reasoning effort. Run the skill in local Codex."
        )

    # Role overrides would take precedence over the model and effort supplied to codex_exec.py.
    overrides = {"OPENCAD_MODEL", "OPENCAD_CODEX_EFFORT"}
    role_prefixes = ("OPENCAD_MODEL_", "OPENCAD_CODEX_EFFORT_")
    env = {
        key: value for key, value in os.environ.items() if key not in overrides and not key.startswith(role_prefixes)
    }
    env.update(
        OPENCAD_WORKER="codex",
        OPENCAD_CODEX_NO_FALLBACK="1",
        CODEX_MODEL=model,
        CODEX_REASONING_EFFORT=effort,
    )
    os.execve(sys.executable, [sys.executable, *args], env)


if __name__ == "__main__":
    main()
