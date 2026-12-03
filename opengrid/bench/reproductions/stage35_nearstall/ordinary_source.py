"""Original ordinary-driver checkpoint intake for the bounded Stage 35 paired diagnostic."""

import hashlib
import importlib.util
import math
from pathlib import Path
from uuid import UUID

from stage35_nearstall import checkpoint_observer

# The preceding primary writer emitted this exact guest for both first-final modes.
PREVIOUS_WRITER_DRIVER = (
    "0a583710ad923ecd986836fe1ad85a5f71f422d9957c1dfcdb40304dd9020534",
    "be192222d0772083ea4d9ad70b1210972a542b335216b3afc009f4aba1935002",
)


def intake(reader, root, spec, state, enrollment):

    need, pinned, read, sha = reader.require, reader.pinned, reader.read, reader.sha
    receipt = pinned(root, spec["receipt"])
    packet = receipt.parent
    issue_path = pinned(root, spec["occurrence"])
    issue = read(issue_path)
    witness_path = pinned(root, spec["guest_witness"])
    witness = read(witness_path)
    data = read(receipt)
    ident, a = data["identity"], data["invocation"]
    case = "nearstall" if state == "high" else "peak"
    mode = "failed_final_from_step" if state == "high" else "completed_fixed_final"
    native = reader.ARGV
    issue_hash = sha(issue_path)
    need(
        sha(receipt) == witness["manifest_sha256"]
        and witness["occurrence"] == ident["occurrence"] == issue["checkpoint_occurrence"]
        and witness_path.resolve() == packet.with_suffix(".json").resolve()
        and packet.name == "stage-checkpoint-" + UUID(hex=ident["occurrence"]).hex
        and receipt.name == "manifest.json"
        and data["schema"] == 1
        and data["status"] == "captured"
        and issue["schema"] == "stage35.ordinary-checkpoint-issue/1"
        and issue_hash in enrollment
        and issue["machine"] == "stage-35"
        and issue["simulation"] == "stageRans"
        and issue["case"] == ident["case"] == case
        and issue["level"] == ident["level"] == "1"
        and issue["key"] == ident["key"]
        and issue["image"] == ident["image"]
        and issue["ranks"] == reader.RANKS
        and issue["pressure_pa"] == spec["pressure_pa"]
        and issue["mesh_sha256"] == ident["mesh_sha256"] == reader.MESH_SHA256
        and issue["elf_sha256"] == a["native_binary"]["sha256"] == reader.STOCK
        and str(UUID(issue["issue_id"])) == issue["issue_id"]
        and issue["boot_id"] == a["guest_boot_id"]
        and str(UUID(issue["boot_id"])) == issue["boot_id"]
        and str(UUID(issue["vm_uuid"])) == issue["vm_uuid"]
        and a["mode"] == mode
        and a["arguments"] == native
        and a["attempt"] == 0
        and a["source_master_sha256"] == a["master_sha256"] == issue["expected_final_sha256"]
        and a["zone_decks"] == list(reader.ZONES),
        "Unbound ordinary source issue, capture mode, runtime or first-final deck",
    )
    cp = prepared_guest(reader, root, spec, issue, ident, state)
    records = data["files"]
    need(
        {p.name for p in packet.iterdir()} == set(records) | {"manifest.json"}
        and all(p.is_file() and not p.is_symlink() for p in packet.iterdir()),
        "Incomplete or replaced packet",
    )
    fields = [f"zone-{z}.bin" for z in (0, 1)]
    required = set(reader.FILES) | set(fields) | set(reader.ZONES) | {"run.cfg", "inlet_leak.dat", "inlet_leak_0.dat"}
    if state == "high":
        required |= {"source-" + n for n in reader.ZONES} | {
            "source-step.cfg",
            "source-step.csv",
            "source-log.su2",
            "source-history_0.csv",
            "source-history_1.csv",
        }
    need(set(records) == required, "Missing original native histories, applied profiles or search donor")
    for n, item in records.items():
        need((packet / n).stat().st_size == item["bytes"], "Incorrect member size " + n)
        if n not in fields:
            need(sha(packet / n) == reader.digest(item["sha256"]), "Changed checkpoint member " + n)
    pair = [records[n]["sha256"] for n in fields]
    pressure = spec["pressure_pa"]
    need(
        a["loaded"] == [records[n] for n in fields]
        and a["sizes"] == [r["bytes"] for r in a["loaded"]]
        and len(set(pair)) == 2,
        "Different entering native fields",
    )
    if state == "healthy":
        need(ident[mode] is True and issue["entering_pair_sha256"] == pair, "Unregistered held healthy source fields")
    else:
        rows = a["search_step"]
        need(
            ident[mode] == rows["index"]
            and (state != "high" or rows["index"] == 12)
            and rows["measurement"]["code"] == 0
            and rows["measurement"]["stalled"] is False
            and math.isfinite(rows["measurement"]["mass_flow"])
            and rows["measurement"]["mass_flow"] > 0
            and rows["measurement"]["p"] == pressure
            and a["selected_start"] == [pressure, f"step{rows['index']}"]
            and a["sizes"] == [records[n]["bytes"] for n in fields]
            and rows["state"] == a["loaded"] == [records[n] for n in fields]
            and len(set(pair)) == 2,
            "Missing nominated successful native donor or different entering fields",
        )
    need(
        all(
            (state == "healthy" or records["source-" + n] == records[n]) and a["zone_sha256"][n] == records[n]["sha256"]
            for n in reader.ZONES
        )
        and all(a["profiles"][n] == records[n] for n in ("inlet_leak.dat", "inlet_leak_0.dat")),
        "Different actual source decks or leakage profile",
    )
    reader.boundary_edition(
        state,
        [records[n]["sha256"] for n in reader.ZONES],
        [records[n]["sha256"] for n in ("inlet_leak.dat", "inlet_leak_0.dat")],
    )
    if state == "high":
        step_cfg = (packet / "source-step.cfg").read_text()
        tokens = [s.strip() for s in cp.setting(step_cfg, "MARKER_GILES").strip("()").split(",")]
        need(
            tokens.count("outlet") == 1
            and tokens[tokens.index("outlet") + 1] == "STATIC_PRESSURE_1D"
            and float(tokens[tokens.index("outlet") + 2]) == float(format(pressure, ".9g"))
            and cp.names(step_cfg) == list(reader.ZONES)
            and (packet / "source-step.csv").stat().st_size > 0,
            "Unmatched search source pressure or zones",
        )
        donor = rows["producer"]
        need(
            donor["native_binary"] == a["native_binary"]
            and donor["master_sha256"] == records["source-step.cfg"]["sha256"]
            and donor["arguments"] == reader.ARGV[:-1] + ["step.cfg"]
            and donor["native_exit"] == 0
            and 0 <= donor["attempt"] < 3
            and donor["launcher_pid"] > 0
            and donor["launcher_start_ticks"] > 0
            and donor["launched_ns"] < donor["returned_ns"] < a["launched_ns"],
            "Different or unverified native producer of the selected step",
        )
        cfl = float(cp.setting(step_cfg, "CFL_NUMBER"))
        limit = int(cp.setting(step_cfg, "OUTER_ITER"))
        source_result = reader.observed(
            (packet / "source-log.su2").read_bytes(),
            [(packet / n).read_bytes() for n in ("source-step.csv", "source-history_0.csv", "source-history_1.csv")],
            0,
            limit,
            [cfl, cfl],
            limit,
        )
        need(source_result["completed"], "Selected step did not complete cleanly on both native zones")
    short, count, ramped = reader.master((packet / "run.cfg").read_bytes(), pressure, True)
    measured = reader.observed(
        (packet / "log.su2").read_bytes(),
        [(packet / n).read_bytes() for n in reader.FILES[1:]],
        a["native_exit"],
        reader.WINDOW if state == "high" else count,
        [10.0, 10.0],
        count,
    )
    need(
        not ramped
        and (
            measured["first_residual_abort"]
            if state == "high"
            else measured["completed"] and measured["rows"][0] >= reader.WINDOW
        ),
        "Missing original abort or completed healthy control",
    )
    loaded = {
        "mesh.su2": reader.MESH_SHA256,
        "run.cfg": a["master_sha256"],
        **{f"initial_{z}.dat": h for z, h in enumerate(pair)},
        **a["zone_sha256"],
        **{n: records[n]["sha256"] for n in ("inlet_leak.dat", "inlet_leak_0.dat")},
    }
    rank_progress(reader, root, spec, issue, issue_hash, a, native, loaded)
    thermal = reader.source_thermal([packet / n for n in fields], pair, state == "healthy")
    return {
        "first_unramped_search_final": state == "high",
        "ramped": False,
        "receipt_sha256": sha(receipt),
        "source_issue_id": issue["issue_id"],
        "source_image": issue["image"],
        "source_pair": pair,
        "inputs": loaded | {"run.cfg": hashlib.sha256(short).hexdigest()},
        "columns": measured["columns"],
        "source_rows": measured["rows"],
        "thermal": thermal,
    }


# This previously issued observer could only watch run.cfg.
LEGACY_FINAL_OBSERVER = "4e504a03165768d047ad2d58ca526e6680ff972d880e84618ad5f2780982bc1a"


# Last genuine writer and driver issued before failed_warm_final became available.
BEFORE_FAILED_WARM = (
    "22088054712189e2479bccc7dc0b860ccc2cbff998b9503b291d6820297b92f2",
    "ae93f58fe4652c217e7da34a66f7961ec90a6975e655e85d479c048c6db35f6a",
)


def prepared_guest(reader, root, spec, issue, ident, state):
    need, pinned, read, sha = reader.require, reader.pinned, reader.read, reader.sha
    case = ident["case"]
    prepared = {n: pinned(root, ref) for n, ref in spec["prepared"].items()}
    need(
        set(prepared) == {"cases.json", "started.json", "drive.py", "su2_checkpoints.py"}
        and issue["prepared_sha256"] == {n: sha(p) for n, p in prepared.items()},
        "Different staged dispatcher inputs",
    )
    # Execute only this independent checkout's known verifier. The submitted helper is data.
    package = Path(__file__).resolve().parents[4] / "src/opencad/sim/su2_checkpoints.py"
    pins = issue["prepared_sha256"]
    pair = pins["su2_checkpoints.py"], pins["drive.py"]
    historical = pair == BEFORE_FAILED_WARM or (pair == PREVIOUS_WRITER_DRIVER and "completed_search_step" not in ident)
    need(
        pins["su2_checkpoints.py"] == sha(package) or historical,
        "Unsupported checkpoint writer edition",
    )
    module = importlib.util.spec_from_file_location("_stage35_known_checkpoint", package)
    cp = importlib.util.module_from_spec(module)
    module.loader.exec_module(cp)
    # Extract the exact maintained constant (rather than importing optional OpenCAD or trusting submitted Python).
    import ast

    tree = ast.parse((package.parent / "su2.py").read_bytes())
    [driver] = [
        n.value.value
        for n in tree.body
        if isinstance(n, ast.Assign) and any(isinstance(v, ast.Name) and v.id == "DRIVER" for v in n.targets)
    ]
    roster = read(prepared["cases.json"])["cases"]
    failed_warm = any(
        (item.get("stage_checkpoint") or {}).get("failed_warm_final") is True for item in roster if item["run"]
    )
    need(
        historical or prepared["drive.py"].read_bytes() == cp.instrument(driver, failed_warm=failed_warm).encode(),
        "Different ordinary checkpoint producer",
    )
    started = read(prepared["started.json"])
    cases = [item for item in roster if item["dir"] == case]
    need(
        len(cases) == 1
        and cases[0]["run"] is True
        and not cases[0].get("search_evidence")
        and (
            cases[0].get("target", 0) > 0
            if state == "high"
            else not cases[0].get("target") and (cases[0].get("p_out") or cases[0].get("fixed")) == issue["pressure_pa"]
        )
        and cases[0]["stage_checkpoint"] == ident
        and started == {"hash": ident["key"], "stage_checkpoint": ident},
        "Checkpoint disagrees with the actual staging",
    )
    return cp


def rank_progress(reader, root, spec, issue, issue_hash, a, native, loaded):
    need, pinned, read, sha = reader.require, reader.pinned, reader.read, reader.sha
    samples = [read(pinned(root, r)) for r in spec["rank_samples"]]
    need(
        len(samples) == 2
        and (
            issue["observer_sha256"] == sha(Path(checkpoint_observer.__file__))
            or (native == reader.ARGV and issue["observer_sha256"] == LEGACY_FINAL_OBSERVER)
        ),
        "Missing independent rank observer",
    )
    for s in samples:
        need(
            s["schema"] == "stage35.ordinary-rank-sample/1"
            and s["observer_sha256"] == issue["observer_sha256"]
            and s["issue_sha256"] == issue_hash
            and all(s[k] == issue[k] for k in ("boot_id", "vm_uuid", "issue_id", "case"))
            and s["inputs_sha256"] == loaded
            and s["argv"] == native
            and s["launcher_pid"] == a["launcher_pid"] > 0
            and s["launcher_start_ticks"] == a["launcher_start_ticks"] > 0
            and a["launched_ns"] <= s["begin_ns"] <= s["end_ns"] <= a["returned_ns"]
            and set(s["ranks"]) == {str(i) for i in range(reader.RANKS)}
            and len({v[0] for v in s["ranks"].values()}) == reader.RANKS
            and all(
                len(v) == 4
                and all(type(x) is int for x in v[:3])
                and v[0] > 0
                and v[1] > 0
                and v[2] >= 0
                and v[3] == reader.STOCK
                for v in s["ranks"].values()
            ),
            "Rank observation not from the actual first final",
        )
    first, second = samples
    need(
        first["end_ns"] < second["begin_ns"]
        and all(a[:2] == second["ranks"][k][:2] and a[2] < second["ranks"][k][2] for k, a in first["ranks"].items()),
        "Incomplete independent rank progress or PID reuse",
    )
