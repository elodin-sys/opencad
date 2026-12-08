---
name: create-cad
description: Build an initialized OpenCAD part or assembly in local Codex, verify its gates, and deliver the CAD handoff, interactive HTML review and public or private design review.
---

# Create CAD in Codex

Use `$create-cad designs/<name>` with optional `--backend <id>` and `--private`. Run this workflow when the user asks to build an initialized design.

Read the [shared build procedure](../../../.cursor/skills/create-cad/SKILL.md) and apply `AGENTS.md`. Follow its argument resolution, part or assembly route, and preconditions. If the design has no contract, direct the user to `$initialize-cad`. Use the backend-scoped paths in `AGENTS.md` for assembly parts. Check for pending orders before driving the design. With `--private`, first resolve the Elodin workspace and log path using the [private workspace procedure](../../../.cursor/skills/initialize-cad/SKILL.md#private-workspace). Pass the flag through the launcher to every design command. Read the contract, evidence and handoff from that workspace.

## Run the build

- From the repository root, use the [Codex workflow launcher](../codex-worker/scripts/run_workflow.py) for OpenCAD commands. Pass the selected backend and run its preflight before changing the design. The same launcher applies to a prerequisite blockout, authorized correction or amendment, and resumed drive.

  ```bash
  .venv/bin/python .agents/skills/codex-worker/scripts/run_workflow.py -m opencad preflight --backend <id>
  ```

- Run `drive designs/<name>` for a part or `assembly drive <name>` for an assembly. Honor the existing blockout and contract checks. Before any expensive or cloud solve, follow the [assembly diagnostic requirements](../../../.cursor/skills/create-assembly/SKILL.md#cloud-cores-and-short-diagnostics).
- The launcher selects the pipeline's Codex workers, applies the active chat's model and reasoning effort to new workers, and disables Cursor fallback. Use it in place of Cursor Task dispatch, `--continue` handbacks, and the assembly worker watch loop. Run pipeline segments in foreground shell sessions from the repository root with output redirected to `results/_logs/`. Follow the session to exit and read its log. If a command reports a worker startup or dispatch error, report the error and any pending order.

## Verify and report

- Follow [part QA](../../../.cursor/skills/cad-qa/SKILL.md) or the [assembly review](../../../.cursor/skills/create-assembly/SKILL.md#5-review). The coordinator reviews gate evidence and independently verifies the relevant exported STEP measurements.
- Delegate render comparisons to a separate [read-only visual review worker](../initialize-cad/SKILL.md#visual-review). For assembly motion, ask a read-only Codex subagent with viewer access to inspect the animation. Let it inherit the active chat's model and reasoning effort. Include observed per-view or motion findings and identify unavailable evidence. Use the measured gates and the review together when reporting the verdict.
- For public builds, complete the [design gallery step](../../../.cursor/skills/create-cad/SKILL.md#refresh-the-design-gallery) for every new or corrected handoff. Check the current backend's gallery page, its GLB viewer and gate results before reporting completion.
- For private builds, check the portable viewer and scored report over loopback from the selected result directory. Skip the gallery build, including on corrections and failed gates. Return the private review or public gallery page and handoff viewer alongside the report, CAD files, measured evidence, worker telemetry, and open questions. For assemblies, include the simulation status and the numerical resolution and validation basis of each prediction as defined in the assembly review.
