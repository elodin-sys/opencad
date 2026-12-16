#!/usr/bin/env python3
"""Dispatch one task to the local Codex CLI (the opt-in worker path) and collect its output.

  codex_exec.py [--private] [--cd DIR] [--read-only] [--image PATH]... [--resume THREAD_ID]
                [--run-dir DIR] [--timeout SEC] PROMPT [-- extra codex exec args]

PROMPT may be "-" to read the brief from stdin. Artifacts land in the run dir:
prompt.md, events.jsonl, stderr.log, result.md. Stdout is a short summary header
(run_dir, thread_id, exit, seconds, usage) followed by Codex's final message.
Exit code is Codex's own.
"""

from __future__ import annotations

import argparse
import json
import os
import subprocess
import sys
import time
from datetime import datetime, timezone
from pathlib import Path

SKILLS = Path(__file__).resolve().parents[2]
REPO_SRC = Path(__file__).resolve().parents[4] / "src"

# Preserve the selected worker or coordinator thread's model and effort. Without either, a
# fresh CLI uses its own configured defaults. The remaining execution knobs are independent.
SERVICE_TIER = os.environ.get("CODEX_SERVICE_TIER", "fast")
CONTEXT_WINDOW = os.environ.get("CODEX_CONTEXT_WINDOW", "")
COMPACT_LIMIT = os.environ.get("CODEX_COMPACT_LIMIT", "" if CONTEXT_WINDOW else "160000")
OVERRIDES = [
    "-c", "approval_policy=never",
    "-c", "sandbox_workspace_write.network_access=true",
]
if COMPACT_LIMIT:
    OVERRIDES += ["-c", f"model_auto_compact_token_limit={COMPACT_LIMIT}"]
if SERVICE_TIER:
    OVERRIDES += ["-c", f'service_tier="{SERVICE_TIER}"']
if CONTEXT_WINDOW:
    OVERRIDES += ["-c", f"model_context_window={CONTEXT_WINDOW}"]

RULES = """- Do not run `codex`, do not commit or push, and do not touch files outside the stated scope.
- End your final message with these sections: `## Result`, `## Files changed`, `## Verification` (commands run, measured vs expected values), `## Open questions` (anything unverified).

# Task
"""

CONTRACT = f"""You are a Codex worker dispatched by a Cursor orchestrator. Finish the task below on your own; nobody will answer questions mid-run.
- Skills live in {SKILLS} (one SKILL.md per folder). For Zoo/KCL work read backends/zoo/kcl-docs and backends/zoo/zoo-tooling first.
""" + RULES

# a resumed thread already holds the skills and the part in context: re-reading them costs minutes per turn
CONTRACT_RESUME = f"""You are a Codex worker continuing a thread you already worked in for a Cursor orchestrator. Finish the task below on your own; nobody will answer questions mid-run.
- The skills under {SKILLS} and the files you read earlier are still valid: do not re-read them unless you need one specific reference; do not restate what you did before.
""" + RULES


def parse(argv: list[str]) -> tuple[argparse.Namespace, list[str]]:
    extra: list[str] = []
    if "--" in argv:
        i = argv.index("--")
        argv, extra = argv[:i], argv[i + 1:]
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("prompt", help='task brief, or "-" for stdin')
    ap.add_argument("--cd", help="Codex working root (default cwd, or the selected private workspace)")
    ap.add_argument("--read-only", action="store_true", help="review mode: no writes, no network")
    ap.add_argument("--image", action="append", default=[], help="attach an image (repeatable)")
    ap.add_argument("--resume", metavar="THREAD_ID", help="continue an existing thread")
    ap.add_argument("--run-dir", help="where to write artifacts (default $TMPDIR/codex-worker/<utc>-<pid>)")
    ap.add_argument("--timeout", type=float, default=1800, help="seconds before Codex is killed (default 1800)")
    return ap.parse_args(argv), extra


def main() -> int:
    if str(REPO_SRC) not in sys.path:
        sys.path.insert(0, str(REPO_SRC))
    from opencad.codex import record_worker_settings, sum_turn_usage, thread_settings
    from opencad.workspace import WorkspaceError, attachment_path, bootstrap, data_root, guard_path, private

    try:
        args, extra = parse(bootstrap(sys.argv[1:]))
        cwd = guard_path(Path(args.cd) if args.cd else data_root() if private() else Path.cwd())
        args.image = [str(attachment_path(Path(image))) for image in args.image]
        stamp = datetime.now(timezone.utc).strftime("%Y%m%dT%H%M%SZ")
        if args.run_dir:
            run = guard_path(Path(args.run_dir))
        else:
            scratch = (data_root() / "results" / "_spikes") if private() else Path(os.environ.get("TMPDIR", "/tmp")) / "codex-worker"
            run = guard_path(scratch / f"{stamp}-{os.getpid()}")
        for i, arg in enumerate(extra):
            if arg in ("--add-dir", "--cd", "-C") and i + 1 < len(extra):
                extra[i + 1] = str(guard_path(Path(extra[i + 1])))
            elif arg.startswith(("--add-dir=", "--cd=")):
                option, value = arg.split("=", 1)
                extra[i] = f"{option}={guard_path(Path(value))}"
    except WorkspaceError as e:
        print(f"codex-worker: {e}", file=sys.stderr)
        return 2

    prompt = sys.stdin.read() if args.prompt == "-" else args.prompt
    scope = ""
    if private():
        scope = f"\nUse the private design workspace at {data_root()}. Include --private in every OpenCAD CLI command.\n"
    prompt = (CONTRACT_RESUME if args.resume else CONTRACT) + scope + prompt.strip() + "\n"

    if args.resume:
        model, effort = thread_settings(args.resume)
    else:
        parent = os.environ.get("CODEX_THREAD_ID") or os.environ.get("CODEX_SESSION_ID")
        parent_model, parent_effort = thread_settings(parent)
        model = os.environ.get("CODEX_MODEL") or parent_model
        effort = os.environ.get("CODEX_REASONING_EFFORT") or parent_effort

    run.mkdir(parents=True, exist_ok=True)
    (run / "prompt.md").write_text(prompt, encoding="utf-8")
    settings = {
        "model": None, "reasoning_effort": None, "requested_model": model, "requested_reasoning_effort": effort,
        "service_tier": SERVICE_TIER or None, "compact_limit": COMPACT_LIMIT or "catalog",
        "context_window": CONTEXT_WINDOW or "catalog", "resume": args.resume or None, "started": stamp,
        "workspace": "ocad" if private() else "public",
    }
    (run / "settings.json").write_text(json.dumps(settings, indent=2) + "\n", encoding="utf-8")
    result = run / "result.md"

    def build_cmd(resume_id: str | None, turn_prompt: str, turn_images: list[str]) -> list[str]:
        built = ["codex", "exec"]
        turn_extra = list(extra)
        if resume_id:
            built += ["resume", resume_id]
            sandbox = "read-only" if args.read_only else "workspace-write"
            built += ["-c", f"sandbox_mode={json.dumps(sandbox)}"]
            if not args.read_only:
                roots: list[str] = [str(cwd)]
                parts_dir = data_root() / "parts"
                if parts_dir.is_dir():
                    roots.append(str(parts_dir))
                if private():
                    for name in ("_cache", "_tmp"):
                        roots.append(str(data_root() / "results" / name))
                if cwd.name.startswith(".staging-"):
                    for sibling in sorted(cwd.parent.glob(f"{cwd.name}-*")):
                        if sibling.is_dir():
                            roots.append(str(sibling))
                filtered_extra: list[str] = []
                i = 0
                while i < len(turn_extra):
                    if turn_extra[i] == "--add-dir" and i + 1 < len(turn_extra):
                        roots.append(turn_extra[i + 1])
                        i += 2
                    elif turn_extra[i].startswith("--add-dir="):
                        roots.append(turn_extra[i].split("=", 1)[1])
                        i += 1
                    else:
                        filtered_extra.append(turn_extra[i])
                        i += 1
                turn_extra = filtered_extra
                built += ["-c", f"sandbox_workspace_write.writable_roots={json.dumps(list(dict.fromkeys(roots)))}"]
        else:
            built += ["--cd", str(cwd), "--sandbox", "read-only" if args.read_only else "workspace-write"]
            if private() and not args.read_only:
                for name in ("_cache", "_tmp"):
                    built += ["--add-dir", str(data_root() / "results" / name)]
        built += OVERRIDES
        if model:
            built += ["-c", f"model={json.dumps(model)}"]
        if effort:
            built += ["-c", f"model_reasoning_effort={json.dumps(effort)}"]
        for img in turn_images:
            built += ["-i", img]
        return built + turn_extra + ["--json", "-o", str(result), turn_prompt]

    def parse_events() -> tuple[str, str, int, list[dict]]:
        tid, fail, cmds, rows = "", "", 0, []
        for line in (run / "events.jsonl").read_text(encoding="utf-8").splitlines():
            try:
                e = json.loads(line)
            except json.JSONDecodeError:
                continue
            rows.append(e)
            t = e.get("type")
            if t == "thread.started":
                tid = e.get("thread_id", "") or tid
            elif t == "turn.completed":
                fail = ""
            elif t in ("turn.failed", "error"):
                fail = json.dumps(e.get("error", e))[:300]
            elif t == "item.completed" and e.get("item", {}).get("type") == "command_execution":
                cmds += 1
        return tid, fail, cmds, rows

    def is_transient_tpm(fail: str) -> bool:
        low = fail.lower()
        return (
            "tokens per min" in low
            or "requests per min" in low
            or "please try again in" in low
            or "429 too many requests" in low
        ) and "quota" not in low and "billing" not in low and "spend" not in low

    t0 = time.time()
    run_cwd = cwd if private() or (args.cd and cwd.is_dir()) else None
    cmd = build_cmd(args.resume, prompt, list(args.image))
    mode = "w"
    code = 1
    for tpm_try in range(4):
        remaining = args.timeout - (time.time() - t0)
        if remaining <= 30 and tpm_try > 0:
            break
        with (run / "events.jsonl").open(mode, encoding="utf-8") as events, (run / "stderr.log").open(mode, encoding="utf-8") as err:
            try:
                code = subprocess.run(cmd, cwd=run_cwd, stdin=subprocess.DEVNULL, stdout=events, stderr=err, timeout=max(30.0, remaining)).returncode
            except subprocess.TimeoutExpired:
                err.write(f"\ncodex_exec.py: killed after {args.timeout:.0f}s\n")
                code = 124
        thread_id, failure, commands, parsed = parse_events()
        if code == 0 or not is_transient_tpm(failure) or not (thread_id or args.resume) or tpm_try == 3:
            break
        wait_s = 20 * (tpm_try + 1)
        with (run / "stderr.log").open("a", encoding="utf-8") as err:
            err.write(f"\ncodex_exec.py: transient TPM rate limit ({failure[:120]}); sleeping {wait_s}s and resuming thread {thread_id or args.resume}\n")
        time.sleep(wait_s)
        cmd = build_cmd(
            thread_id or args.resume,
            "The previous turn hit a transient per-minute rate limit on our side. Continue the same task from where you left off and finish cleanly with the required final report.",
            [],
        )
        mode = "a"
    seconds = time.time() - t0
    thread_id, failure, commands, parsed = parse_events()
    record_worker_settings(run, thread_id or args.resume, t0)

    summary = sum_turn_usage(parsed)
    usage = {key: summary[key] for key in ("input", "cached", "output", "reasoning")}
    (run / "usage.json").write_text(json.dumps({
        "seconds": round(seconds, 3), "turns": summary["turns"], "mode": summary["mode"], "note": summary["note"],
        "usage": usage, "events": summary["events"],
    }, indent=2) + "\n", encoding="utf-8")
    if code == 0 and not result.exists():
        code = 1
        failure = failure or "codex exited 0 without a final message"

    print(f"codex-worker run_dir={run}")
    print(f"thread_id={thread_id or '?'} exit={code} seconds={seconds:.0f} commands={commands} "
          f"usage=in:{usage['input']} cached:{usage['cached']} "
          f"out:{usage['output']} reasoning:{usage['reasoning']}")
    if summary["mode"] not in ("", "empty"):
        print(f"usage_mode={summary['mode']}")
    if failure:
        print(f"failure={failure}")
    print("--- final message ---")
    print(result.read_text(encoding="utf-8") if result.exists() else "(none)")
    return code


if __name__ == "__main__":
    sys.exit(main())
