---
name: initialize-cad
description: Initialize a new OpenCAD part or assembly in local Codex. Use for requests to draft contracts from design intent and references and run the envelope-only blockout checkpoint.
---

# Initialize CAD in Codex

Use `$initialize-cad <name> "<intent>"` with the supplied source files and optional `--kind part|assembly` and `--backend <id>`, plus `--private` for Elodin designs. Run this workflow when the user asks to initialize a design.

Read the [shared initialization procedure](../../../.cursor/skills/initialize-cad/SKILL.md). Use its part or assembly route, source handling, checks, and reporting with the Codex instructions below. Apply `AGENTS.md` throughout. State the goal and what determined it before staging, and resolve source files to paths the worker can access. For `--private`, use the [private workspace procedure](../../../.cursor/skills/initialize-cad/SKILL.md#private-workspace) first. Run every design command with that flag and resolve shell log redirections against the verified workspace before launch.

## Run the checkpoint

- From the repository root, use the [Codex workflow launcher](../codex-worker/scripts/run_workflow.py) for OpenCAD commands. Pass the selected backend and run its preflight before staging or changing the design.

  ```bash
  .venv/bin/python .agents/skills/codex-worker/scripts/run_workflow.py -m opencad preflight --backend <id>
  ```

- Check that the requested design has no pending orders or existing design or result bundle, using the backend-scoped paths in `AGENTS.md`. For a part, stage, draft, check, publish, and run `blockout`. For an assembly, follow section 8 and run `assembly drive <name> --stop-after blockout`. Use the same launcher for draft, blockout, and authorized revision commands.
- The launcher selects the pipeline's Codex workers, applies the active chat's model and reasoning effort to new workers, and disables Cursor fallback. Use it in place of Cursor Task dispatch, `--continue` handbacks, and the assembly worker watch loop. Run pipeline segments in foreground shell sessions from the repository root with output redirected to `results/_logs/`. Follow the session to exit and read its log. If a command reports a worker startup or dispatch error, report the error and any pending order.
- Keep the checkpoint bounded. Follow the shared procedure for worker-driven revisions and report the contract, source provenance, open questions, and blockout evidence. Hand off with `$create-cad designs/<name>`, preserving the selected backend and `--private`.

## Visual review

Use a separate, bounded read-only Codex worker for any drawing, section, silhouette, or render review that the coordinator is asked to perform. Draft drawings still go to the draft via `--image`. For separate reviews, pass the relevant images and a brief on stdin describing the comparison and findings required.

```bash
.venv/bin/python .agents/skills/codex-worker/scripts/run_workflow.py \
  .agents/skills/codex-worker/scripts/codex_exec.py --cd . --read-only \
  --run-dir results/_spikes/<name>/<unique-review> --image <path> -
```

For a private review, pass `--private` to `codex_exec.py`, set `--cd` to the verified Elodin workspace, and put `--run-dir` under its `results/_spikes/`. Supply absolute image paths inside that workspace. Repeat `--image` as needed. Check the numerical contract and exported STEP evidence independently and include the worker's observed visual findings. Disclose any unavailable visual evidence.
