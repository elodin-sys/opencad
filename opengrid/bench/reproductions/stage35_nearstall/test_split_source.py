"""File-only split-issue controls. No solver and no real authorization or observations."""

import ast
import json
import sys
from pathlib import Path
from uuid import UUID
from zipfile import ZipFile

import pytest
import yaml

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE.parent))
from stage35_nearstall import checkpoint_observer, paired, split_source
from stage35_nearstall.test_stage35_nearstall_pair import evidence, field, write

from opencad.sim import su2
from opencad.sim import su2_checkpoints as cp


def ref(path):
    return {"path": str(path), "sha256": paired.sha(path)}


def make_split(root, monkeypatch):
    root.mkdir(exist_ok=True)
    mesh = root / "mesh.su2"
    mesh.write_bytes(b"miniature mesh identity")
    inlet = root / "inlet.dat"
    inlet.write_bytes(b"miniature profile")
    monkeypatch.setattr(paired, "MESH_SHA256", paired.sha(mesh))
    monkeypatch.setattr(paired, "INLET", paired.sha(inlet))
    monkeypatch.setattr(paired, "POINTS", (3, 2))
    c = {"id": "nearstall", "dir": "nearstall", "key": "test", "target": 0.5055555555555555, "run": True}
    mode = [{"case": "nearstall", "level": "1", cp.SEARCH_STEP: 12, "max_bytes": 6_000_000}]
    case = root / "nearstall"
    case.mkdir()
    image = "su2@sha256:" + "c" * 64
    driver, _ = cp.stage(
        root, [c], cp.options(mode, "stage", ["nearstall"], ["1"], 2), "1", image, paired.sha, su2.DRIVER
    )
    ident = c["stage_checkpoint"]
    staged = {
        "cases.json": write(root / "cases.json", {"cases": [c]}),
        "drive.py": write(root / "drive.py", driver.encode()),
        "started.json": write(case / "started.json", {"hash": ident["key"], "stage_checkpoint": ident}),
        "su2_checkpoints.py": ref(root / "su2_checkpoints.py"),
    }
    rec = case / "pressure-search-recovery"
    rec.mkdir()
    packet = case / ("stage-checkpoint-" + ident["occurrence"])
    packet.mkdir()
    with ZipFile(HERE / "pressure-trials.zip") as z:
        for name in paired.ZONES:
            (packet / name).write_bytes(z.read("level-1/nearstall/" + name))
        step = json.loads(z.read("level-1/nearstall/search.json"))["steps"]
    p = split_source.PRESSURE
    (packet / "step.cfg").write_bytes(split_source.stock_deck(search=True))
    for n, b in zip(("log.su2", *cp.SEARCH_HISTORIES), evidence(1500, False, p, 1500)):
        (packet / n).write_bytes(b)
    for n in ("step.cfg", "step.csv", *paired.ZONES):
        (rec / n).write_bytes((packet / n).read_bytes())
    for j, n in enumerate(paired.VOLUMES):
        (rec / n).write_bytes(field(paired.POINTS[j], 0.01 + j, j))
    image_id = lambda i: str(UUID(int=i))
    issue0 = {
        "machine": "stage-35",
        "simulation": "stageRans",
        "case": "nearstall",
        "level": "1",
        "ranks": 368,
        "image": image,
        "pressure_pa": p,
        "mesh_sha256": paired.MESH_SHA256,
        "elf_sha256": paired.STOCK,
        "observer_sha256": paired.sha(Path(checkpoint_observer.__file__)),
        "vm_size": "Standard_HB368rs_v5",
    }
    prod = issue0 | {
        "schema": "stage35.stopped-search-issue/1",
        "issue_id": image_id(17),
        "boot_id": image_id(18),
        "vm_uuid": image_id(19),
        "key": ident["key"],
        "checkpoint_occurrence": ident["occurrence"],
        "prepared_sha256": {n: r["sha256"] for n, r in staged.items()},
    }
    pi = write(root / "pi.json", prod)
    a = {
        "mode": cp.SEARCH_STEP,
        "index": 12,
        "measurement": step[12],
        "arguments": paired.ARGV[:-1] + ["step.cfg"],
        "native_exit": 0,
        "attempt": 0,
        "native_binary": {"bytes": 100, "sha256": paired.STOCK},
        "guest_boot_id": prod["boot_id"],
        "launcher_pid": 191,
        "launcher_start_ticks": 109,
        "launched_ns": 10009,
        "returned_ns": 7010009,
        "master_sha256": paired.sha(packet / "step.cfg"),
        "zone_sha256": {n: paired.sha(packet / n) for n in paired.ZONES},
        "mesh_sha256": paired.MESH_SHA256,
        "output_pair": [cp.info(rec / n) for n in paired.VOLUMES],
    }
    manifest = write(
        packet / "manifest.json",
        {
            "schema": 1,
            "status": "captured",
            "identity": ident,
            "invocation": a,
            "files": {f.name: cp.info(f) for f in packet.iterdir()},
        },
    )
    witness = write(
        packet.with_suffix(".json"), {"occurrence": ident["occurrence"], "manifest_sha256": manifest["sha256"]}
    )
    recovered = write(
        rec / "manifest.json",
        {
            "role": "search_restart_only",
            "selection_index": 12,
            "measurement": step[12],
            "commanded_pressure_pa": float(format(p, ".9g")),
            "files": {f.name: cp.info(f) for f in rec.iterdir()},
        },
    )
    done = write(
        case / "done.json",
        {
            "code": 5,
            "ranks": 368,
            "retries": 0,
            "corrections": [],
            "outlet_pressure": None,
            "steps": step,
            "unresolved": {
                "reason": "target_beyond_numerical_boundary",
                "restart_manifest": {"path": "pressure-search-recovery/manifest.json", "sha256": recovered["sha256"]},
            },
        },
    )
    inputs = split_source.stage(
        cp, packet, manifest["sha256"], rec / "manifest.json", recovered["sha256"], mesh, inlet, root / "consumer"
    )["inputs_sha256"]
    different_start = {**inputs, "initial_0.dat": "3" * 64, "initial_1.dat": "4" * 64, "step.cfg": a["master_sha256"]}
    del different_start["run.cfg"]

    def samples(dir_, pins, inv, issue_, issuer, loads, argv_):
        out = []
        for j in range(2):
            s = {
                "schema": "stage35.ordinary-rank-sample/1",
                "observer_sha256": issue_["observer_sha256"],
                "issue_sha256": pins["sha256"],
                "logical_cpus": 368,
                "argv": argv_,
                "inputs_sha256": loads,
                "case": "nearstall",
                **{k: issue_[k] for k in ("issue_id", "boot_id", "vm_uuid")},
                **{k: inv[k] for k in ("launcher_pid", "launcher_start_ticks")},
                "begin_ns": inv["launched_ns"] + 1 + 6 * j,
                "end_ns": inv["launched_ns"] + 3 + 6 * j,
                "ranks": {str(k): [10000 + k, 123, 20 + j, paired.STOCK] for k in range(368)},
            }
            out.append(write(dir_ / f"{issuer}-sample-{j}.json", s))
        return out

    pr = write(
        root / "pr.json",
        {
            "schema": "stage35.stopped-search-return/1",
            "issue_sha256": pi["sha256"],
            "checkpoint": manifest,
            "recovery": recovered,
            "done": done,
            "guest_witness": witness,
            "prepared": staged,
            "rank_samples": samples(root, pi, a, prod, "prod", different_start, a["arguments"]),
        },
    )
    cons = issue0 | {
        "schema": "stage35.separate-stock-final-issue/1",
        "issue_id": image_id(21),
        "boot_id": image_id(22),
        "vm_uuid": image_id(23),
        "producer_return_sha256": pr["sha256"],
        "inputs_sha256": inputs,
        "argv": paired.ARGV,
        "updates": 20,
        "max_seconds": 120,
        "expected_empty_outputs": list(paired.FILES),
    }
    ci = write(root / "ci.json", cons)
    out = root / "consumer/nearstall"
    logs = {n: write(out / n, b) for n, b in zip(paired.FILES, evidence(14, True, p))}
    end = {
        "schema": "stage35.separate-stock-final-return/1",
        "issue_sha256": ci["sha256"],
        **{k: cons[k] for k in ("issue_id", "boot_id", "vm_uuid")},
        "native_launches": 1,
        "retries": 0,
        "native_exit": 1,
        "stop_reason": None,
        "launcher_pid": 110,
        "launcher_start_ticks": 79,
        "launched_ns": 770,
        "returned_ns": 17700,
        "files": logs,
        "observed_fresh_outputs": list(paired.FILES),
        "observed_empty_before_launch": list(paired.FILES),
        "argv": paired.ARGV,
        "loaded_inputs_sha256": inputs,
    }
    end["rank_samples"] = samples(root, ci, end, cons, "consumer", inputs, paired.ARGV)
    cr = write(root / "cr.json", end)
    return (
        root,
        {
            "kind": "stopped-search-final",
            "pressure_pa": p,
            "producer_issue": pi,
            "producer_return": pr,
            "occurrence": ci,
            "receipt": cr,
        },
        inputs,
    )


@pytest.fixture()
def returned(tmp_path, monkeypatch):
    return make_split(tmp_path, monkeypatch)


def test_complete_split_occurrence_and_refusal_paths(returned):
    root, spec, inputs = returned
    enrolled = [spec[n]["sha256"] for n in ("producer_issue", "occurrence")]
    result = paired.source(root, spec, "high", enrolled)
    assert result["first_unramped_search_final"] and result["source_rows"] == [14] * 3 and result["inputs"] == inputs
    assert result["producer_issue_id"] != result["source_issue_id"]
    manifest = paired.read(Path(spec["producer_return"]["path"]))
    with pytest.raises(ValueError, match="enrolled"):
        paired.source(root, spec, "high", enrolled[:1])
    for n, changed, why in [
        ("retries", 1, "invocation"),
        ("stop_reason", "native_timeout", "invocation"),
        ("boot_id", str(UUID(int=42)), "invocation"),
        ("native_exit", 0, "contradictory"),
    ]:
        ret = paired.read(Path(spec["receipt"]["path"]))
        ret[n] = changed
        modified = spec | {"receipt": write(root / "bad.json", ret)}
        with pytest.raises(ValueError, match=why):
            paired.source(root, modified, "high", enrolled)
    good = paired.read(Path(spec["receipt"]["path"]))
    for n, b in zip(paired.FILES, evidence(20, False, split_source.PRESSURE)):
        good["files"][n] = write(root / ("success-" + n), b)
    good["native_exit"] = 0
    with pytest.raises(ValueError, match="did not reproduce"):
        paired.source(root, spec | {"receipt": write(root / "success.json", good)}, "high", enrolled)
    sample_path = Path(good["rank_samples"][1]["path"])
    sample = paired.read(sample_path)
    sample["ranks"]["25"][2] -= 1
    good["rank_samples"][1] = write(sample_path, sample)
    with pytest.raises(ValueError, match="progress"):
        paired.source(root, spec | {"receipt": write(root / "bad.json", good)}, "high", enrolled)
    path = Path(manifest["recovery"]["path"]).parent / "restart_0.dat"
    original = path.read_bytes()
    path.write_bytes(original[:-8])
    with pytest.raises(ValueError, match="extent"):
        paired.source(root, spec, "high", enrolled)


def test_separate_issue_ledger_order_and_actual_staged_inputs(returned):
    root, spec, inputs = returned
    for name, expected in inputs.items():
        f = (root / ("consumer" if name == "mesh.su2" else "consumer/nearstall")) / name
        assert paired.sha(f) == expected
    events = split_source.ledger_chain(spec)
    profile, comp = "8" * 64, "7" * 64
    rows = [{"case": "stage-35", k: v} for k, v in events]
    rows += [
        {"case": "stage-35", "stage35_nearstall_profile_sha256": profile},
        {"case": "stage-35", "source_profile_sha256": profile, "stage35_nearstall_comparison_sha256": comp},
    ]
    ledger = root / "fixture.yaml"
    specfile = Path(write(root / "split.json", spec)["path"])
    ledger.write_text(yaml.safe_dump({"entries": rows[:4]}))
    assert split_source.verify_source(specfile, paired.sha(specfile), ledger)["source_rows"] == [14] * 3
    for seq, valid in [(rows, True), ([rows[0], rows[2], rows[1], *rows[3:]], False), (rows[1:], False)]:
        ledger.write_text(yaml.safe_dump({"entries": seq}))
        if valid:
            assert paired.authority(profile, comp, ledger, source_chain=events)
        else:
            with pytest.raises(ValueError, match="unordered"):
                paired.authority(profile, comp, ledger, source_chain=events)
    with pytest.raises(FileExistsError):
        manifest = paired.read(Path(spec["producer_return"]["path"]))
        split_source.stage(
            cp,
            Path(manifest["checkpoint"]["path"]).parent,
            manifest["checkpoint"]["sha256"],
            Path(manifest["recovery"]["path"]),
            manifest["recovery"]["sha256"],
            root / "mesh.su2",
            root / "inlet.dat",
            root / "consumer",
        )


def test_shared_boot_requires_ordered_native_intervals(returned):
    root, spec, _ = returned
    prod = paired.read(Path(spec["producer_issue"]["path"]))
    cons = paired.read(Path(spec["occurrence"]["path"]))
    end = paired.read(Path(spec["receipt"]["path"]))
    changes = {k: prod[k] for k in ("boot_id", "vm_uuid")}
    ci = write(root / "shared-issue.json", cons | changes)

    def reissue(shift):
        stamp = (
            end
            | changes
            | {
                "issue_sha256": ci["sha256"],
                "launched_ns": end["launched_ns"] + shift,
                "returned_ns": end["returned_ns"] + shift,
            }
        )
        stamp["rank_samples"] = []
        for j, sample in enumerate(end["rank_samples"]):
            old = paired.read(Path(sample["path"]))
            fresh = (
                old
                | changes
                | {"issue_sha256": ci["sha256"], "begin_ns": old["begin_ns"] + shift, "end_ns": old["end_ns"] + shift}
            )
            stamp["rank_samples"].append(write(root / f"shared-sample-{j}.json", fresh))
        final = write(root / "shared-end.json", stamp)
        return paired.source(
            root, spec | {"occurrence": ci, "receipt": final}, "high", [spec["producer_issue"]["sha256"], ci["sha256"]]
        )

    with pytest.raises(ValueError, match="same Linux boot"):
        reissue(0)
    assert reissue(8_000_000)["first_unramped_search_final"]


def test_both_masters_match_ordinary_guest_formatter():
    tree = ast.parse(su2.DRIVER)
    defs = [n for n in tree.body if isinstance(n, ast.FunctionDef) and n.name in {"outlet", "iters", "ramped"}]
    import re

    namespace = {"re": re}
    exec(compile(ast.Module(defs, type_ignores=[]), "<ordinary-deck-helpers>", "exec"), namespace)  # noqa: S102 -- only the three maintained local helpers
    with ZipFile(HERE / "pressure-trials.zip") as z:
        step = json.loads(z.read("level-1/nearstall/search.json"))["steps"][12]
        for search, name, count, start in [(False, "final", 20, step["p"]), (True, "warm", 1500, step["start"])]:
            original = z.read(f"level-1/nearstall/{name}.cfg").decode()
            changed = namespace["iters"](namespace["outlet"](original, step["p"]), count)
            assert namespace["ramped"](changed, start, step["p"], 300).encode() == split_source.stock_deck(search)
