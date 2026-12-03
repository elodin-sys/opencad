"""Stage or verify a separate 20-update stock final after a stopped Stage 35 search."""

import argparse
import hashlib
import json
import math
import re
import shutil
import sys
import tempfile
from pathlib import Path
from uuid import UUID
from zipfile import ZipFile

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE.parent))
from stage35_nearstall import checkpoint_observer, ordinary_source, paired, search_boundary

PRESSURE = 142686.411328125
PROFILES = ("inlet_leak.dat", "inlet_leak_0.dat")
STEPS = ("producer_issue", "producer_return", "occurrence", "receipt")
ISSUE_KEY = "stage35_ordinary_source_issue_sha256"
RETURN_KEY = "stage35_search_source_return_sha256"


def ledger_chain(spec):
    return [(key, paired.digest(spec[n]["sha256"])) for n, key in zip(STEPS, (ISSUE_KEY, RETURN_KEY) * 2)]


def stock_deck(search=False):
    """Rebuild the issued November master with the original pressure and ramp formatting."""
    fixture = HERE / "pressure-trials.zip"
    paired.require(paired.sha(fixture) == search_boundary.PIN, "Different November pressure fixture")
    with ZipFile(fixture) as archive:
        prefix = "level-1/nearstall/"
        final = archive.read(prefix + ("warm.cfg" if search else "final.cfg"))
        if search:
            row = json.loads(archive.read(prefix + "search.json"))["steps"][12]
            settings = next(
                c for c in json.loads(archive.read("level-1/cases.json"))["cases"] if c["dir"] == "nearstall"
            )
    full, n = re.subn(rb"(outlet, STATIC_PRESSURE_1D, )100000\b", rb"\g<1>142686.411", final)
    paired.require(n == 1, "Different November final outlet")
    if search:
        paired.require(row["p"] == PRESSURE and row["passes"] == 1, "Different selected November step")
        full, n = re.subn(rb"(?m)^OUTER_ITER= 8000$", f"OUTER_ITER= {settings['step_iterations']}".encode(), full)
        paired.require(n == 1, "Different November step iterations")
        return (
            full.rstrip(b"\n")
            + (f"\nRAMP_OUTLET= YES\nRAMP_OUTLET_COEFF= ({row['start']:.9g}, 10, {settings['ramp_outlet']})\n").encode()
        )
    short, count, ramped = paired.master(full, PRESSURE, True)
    paired.require(count == 8000 and not ramped, "November final edition changed")
    return short


def physical(cp, packet, producer_sha, recovery, recovery_sha):
    """Verify both returning channels. The producer stores histories; recovery stores the two full volumes."""
    paired.require(paired.digest(producer_sha) and paired.digest(recovery_sha), "Expected original source digests")
    record = cp.verify(packet, producer_sha)
    cp.verify_search_recovery(record, recovery, recovery_sha)
    a, ident = record["invocation"], record["identity"]
    paired.require(
        ident["case"] == "nearstall"
        and ident["level"] == "1"
        and ident[cp.SEARCH_STEP] == 12
        and a["arguments"] == paired.ARGV[:-1] + ["step.cfg"]
        and a["mesh_sha256"] == ident["mesh_sha256"] == paired.MESH_SHA256
        and a["native_binary"]["sha256"] == paired.STOCK
        and a["measurement"]["p"] == PRESSURE
        and math.isfinite(a["measurement"]["mass_flow"])
        and a["measurement"]["mass_flow"] > 0
        and list(cp.names((packet / "step.cfg").read_text())) == list(paired.ZONES),
        "Different native November coarse search operating point, binary or actual mesh",
    )
    paired.boundary_edition("high", [a["zone_sha256"][n] for n in paired.ZONES], [paired.INLET] * 2)
    paired.require(
        (packet / "step.cfg").read_bytes() == stock_deck(search=True), "Different original step-12 deck or ramp"
    )
    master = (packet / "step.cfg").read_text()
    count, cfl = int(cp.setting(master, "OUTER_ITER")), float(cp.setting(master, "CFL_NUMBER"))
    source = paired.observed(
        (packet / "log.su2").read_bytes(),
        [(packet / n).read_bytes() for n in cp.SEARCH_HISTORIES],
        a["native_exit"],
        count,
        [cfl] * 2,
        count,
    )
    paired.require(source["completed"] and source["rows"] == [count] * 3, "Incomplete source pressure step")
    pair = [v["sha256"] for v in a["output_pair"]]
    paired.require(len(set(pair)) == 2, "Duplicate native zones")
    native = [recovery.parent / n for n in paired.VOLUMES]
    thermal = paired.source_thermal(native, pair, False)
    inputs = {
        "mesh.su2": paired.MESH_SHA256,
        "run.cfg": hashlib.sha256(stock_deck()).hexdigest(),
        **a["zone_sha256"],
        **dict.fromkeys(PROFILES, paired.INLET),
        **{f"initial_{z}.dat": h for z, h in enumerate(pair)},
    }
    return record, inputs, thermal


def stage(cp, packet, producer_sha, recovery, recovery_sha, mesh, inlet, destination):
    record, inputs, _ = physical(cp, packet, producer_sha, recovery, recovery_sha)
    if destination.exists():
        raise FileExistsError(destination)
    with tempfile.TemporaryDirectory(dir=destination.parent) as scratch:
        build = Path(scratch) / "inputs"
        build.mkdir()
        case = build / "nearstall"
        case.mkdir()
        paths = {
            "mesh.su2": mesh,
            **{n: packet / n for n in paired.ZONES},
            **dict.fromkeys(PROFILES, inlet),
            **{f"initial_{z}.dat": recovery.parent / n for z, n in enumerate(paired.VOLUMES)},
        }
        for name, source in paths.items():
            dest = (build if name == "mesh.su2" else case) / name
            with source.open("rb") as raw, dest.open("xb") as opened:
                shutil.copyfileobj(raw, opened, 1 << 20)
            paired.require(paired.sha(dest) == inputs[name], "Different staged input " + name)
        (case / "run.cfg").write_bytes(stock_deck())
        ready = {
            "schema": "stage35.stopped-search-stock-inputs/1",
            "producer_manifest_sha256": producer_sha,
            "recovery_sha256": recovery_sha,
            "producer_occurrence": record["identity"]["occurrence"],
            "inputs_sha256": inputs,
            "argv": paired.ARGV,
            "updates": paired.WINDOW,
            "ordinary_credit": False,
        }
        with (build / "ready.json").open("x") as out:
            json.dump(ready, out, sort_keys=True, indent=2)
        # Reserve exclusively, then publish the finished directory in one rename on the same volume.
        destination.mkdir()
        build.replace(destination)
    return ready


def issue(ref, schema, where):
    i = paired.read(ref)
    paired.require(
        i["schema"] == schema
        and i["case"] == "nearstall"
        and i["machine"] == "stage-35"
        and i["simulation"] == "stageRans"
        and i["level"] == "1"
        and i["ranks"] == paired.RANKS
        and i["vm_size"] == "Standard_HB368rs_v5"
        and i["pressure_pa"] == PRESSURE
        and i["elf_sha256"] == paired.STOCK
        and i["mesh_sha256"] == paired.MESH_SHA256
        and i["observer_sha256"] == paired.sha(Path(checkpoint_observer.__file__))
        and re.fullmatch(r".+@sha256:[0-9a-f]{64}", i["image"])
        and all(str(UUID(i[k])) == i[k] for k in ("issue_id", "boot_id", "vm_uuid")),
        "Different " + where + " issue, boot or runtime",
    )
    return i


def intake(root, spec, state, enrolled):
    need, read, pinned, sha = paired.require, paired.read, paired.pinned, paired.sha
    need(state == "high" and spec["pressure_pa"] == PRESSURE, "Split issue applies only to the coarse high source")
    paths = [pinned(root, spec[n]) for n in STEPS]
    hashes = [sha(v) for v in paths]
    need(len(set(hashes)) == 4 and {hashes[0], hashes[2]} <= set(enrolled), "Missing distinct enrolled issues")
    prod, ret, cons, end = (
        issue(paths[0], "stage35.stopped-search-issue/1", "producer"),
        read(paths[1]),
        issue(paths[2], "stage35.separate-stock-final-issue/1", "consumer"),
        read(paths[3]),
    )
    need(
        ret["schema"] == "stage35.stopped-search-return/1"
        and ret["issue_sha256"] == hashes[0]
        and cons["producer_return_sha256"] == hashes[1]
        and end["schema"] == "stage35.separate-stock-final-return/1"
        and end["issue_sha256"] == hashes[2]
        and prod["issue_id"] != cons["issue_id"]
        and prod["image"] == cons["image"],
        "Crossed independent source issues or return",
    )
    home = paths[1].parent
    receipt, recovery, done, witness = [
        pinned(home, ret[n]) for n in ("checkpoint", "recovery", "done", "guest_witness")
    ]
    ident = read(receipt)["identity"]
    need(
        receipt.name == "manifest.json"
        and witness.resolve() == receipt.parent.with_suffix(".json").resolve()
        and read(witness) == {"occurrence": ident["occurrence"], "manifest_sha256": sha(receipt)}
        and UUID(hex=ident["occurrence"]).hex == prod["checkpoint_occurrence"] == ident["occurrence"]
        and prod["image"] == ident["image"]
        and prod["key"] == ident["key"],
        "Crossed staged search occurrence",
    )
    cp = ordinary_source.prepared_guest(paired, home, ret, prod, ident, "high")
    record, inputs, thermal = physical(cp, receipt.parent, sha(receipt), recovery, sha(recovery))
    a = record["invocation"]
    stop = read(done)
    search = stop["unresolved"]
    need(
        stop["code"] == 5
        and stop["ranks"] == paired.RANKS
        and stop["retries"] == 0
        and stop["outlet_pressure"] is None
        and stop["corrections"] == []
        and search["reason"] == "target_beyond_numerical_boundary"
        and search["restart_manifest"] == {"path": recovery.parent.name + "/manifest.json", "sha256": sha(recovery)}
        and stop["steps"][12] == a["measurement"]
        and a["guest_boot_id"] == prod["boot_id"],
        "Production search did not stop before the final on this donor",
    )
    for base, output in ((home, ret), (paths[3].parent, end)):
        samples = [read(pinned(base, ref)) for ref in output["rank_samples"]]
        need(
            len(samples) == 2 and all(s["logical_cpus"] == paired.RANKS for s in samples),
            "Independent observer did not see all CPUs on the issued source VM",
        )
    step_inputs = read(pinned(home, ret["rank_samples"][0]))["inputs_sha256"]
    entering = {n: paired.digest(step_inputs[n]) for n in ("initial_0.dat", "initial_1.dat")}
    expected = {n: inputs[n] for n in ("mesh.su2", *paired.ZONES, *PROFILES)}
    ordinary_source.rank_progress(
        paired, home, ret, prod, hashes[0], a, a["arguments"], {**expected, **entering, "step.cfg": a["master_sha256"]}
    )
    home = paths[3].parent
    need(
        cons["inputs_sha256"] == inputs
        and cons["argv"] == paired.ARGV
        and cons["updates"] == paired.WINDOW
        and math.isfinite(cons["max_seconds"])
        and cons["max_seconds"] > 0
        and all(end[k] == cons[k] for k in ("issue_id", "boot_id", "vm_uuid"))
        and math.isfinite(end["launched_ns"])
        and 0 < end["launched_ns"]
        and end["native_launches"] == 1
        and end["retries"] == 0
        and end["stop_reason"] is None
        and cons["expected_empty_outputs"]
        == end["observed_empty_before_launch"]
        == end["observed_fresh_outputs"]
        == list(paired.FILES)
        and end["argv"] == cons["argv"]
        and end["loaded_inputs_sha256"] == inputs
        and 0 < end["returned_ns"] - end["launched_ns"] <= cons["max_seconds"] * 1e9
        and set(end["files"]) == set(paired.FILES),
        "Different short final issue, elapsed budget, invocation or outputs",
    )
    ordinary_source.rank_progress(paired, home, end, cons, hashes[2], end, paired.ARGV, inputs)
    if prod["boot_id"] == cons["boot_id"]:
        need(
            prod["vm_uuid"] == cons["vm_uuid"] and a["returned_ns"] < end["launched_ns"],
            "Overlapping or crossed producer and consumer on the same Linux boot",
        )
    outputs = [pinned(home, end["files"][n]) for n in paired.FILES]
    need(len({p.resolve() for p in outputs}) == len(outputs), "Shared native output filenames")
    result = paired.observed(
        outputs[0].read_bytes(),
        [p.read_bytes() for p in outputs[1:]],
        end["native_exit"],
        paired.WINDOW,
        [10.0] * 2,
        paired.WINDOW,
    )
    need(result["first_residual_abort"], "Fresh first stock final did not reproduce the registered native NaN")
    return {
        "first_unramped_search_final": True,
        "ramped": False,
        "receipt_sha256": hashes[3],
        "source_issue_id": cons["issue_id"],
        "producer_issue_id": prod["issue_id"],
        "source_image": cons["image"],
        "source_pair": [inputs[f"initial_{z}.dat"] for z in (0, 1)],
        "inputs": inputs,
        "columns": result["columns"],
        "source_rows": result["rows"],
        "thermal": thermal,
    }


def verify_source(path, expected_sha, ledger):
    import yaml

    paired.require(paired.sha(path) == paired.digest(expected_sha), "Different source specification")
    spec = paired.read(path)
    paired.require(spec["kind"] == "stopped-search-final", "Wrong source specification")
    chain = ledger_chain(spec)
    paired.source_order(yaml.safe_load(ledger.read_bytes())["entries"], chain)
    return intake(path.parent, spec, "high", {v for k, v in chain if k == ISSUE_KEY})


if __name__ == "__main__":
    from opencad.sim import su2_checkpoints

    cli = argparse.ArgumentParser(description=__doc__)
    actions = cli.add_subparsers(dest="action", required=True)
    prepare = actions.add_parser("stage", help="Prepare inputs for a separately authorized short run")
    for key in ("producer", "recovery", "mesh", "inlet", "destination"):
        prepare.add_argument("--" + key, type=Path, required=True)
    for key in ("producer", "recovery"):
        prepare.add_argument("--" + key + "-sha256", required=True)
    verify = actions.add_parser("check", help="Verify both source issues against the coordinator ledger")
    verify.add_argument("source", type=Path)
    verify.add_argument("--sha256", required=True)
    opt = cli.parse_args()
    try:
        if opt.action == "check":
            result = verify_source(opt.source, opt.sha256, paired.LEDGER)
            result = {
                "status": "stock_residual_nan_reproduced",
                "ordinary_credit": False,
                **{n: result[n] for n in ("source_rows", "source_pair", "producer_issue_id", "source_issue_id")},
            }
        else:
            result = stage(
                su2_checkpoints,
                opt.producer,
                opt.producer_sha256,
                opt.recovery,
                opt.recovery_sha256,
                opt.mesh,
                opt.inlet,
                opt.destination,
            )
    except (ValueError, OSError, KeyError, TypeError, IndexError) as exc:
        cli.exit(2, str(exc) + "\n")
    print(json.dumps(result, sort_keys=True))
