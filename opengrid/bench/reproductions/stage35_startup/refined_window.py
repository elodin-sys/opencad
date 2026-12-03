"""Prepare or independently compare the single registered Stage 35 refined U201 startup."""
import argparse
import hashlib
import io
import json
import math
import os
import shutil
import subprocess
import sys
import tempfile
import struct
from pathlib import Path
from zipfile import ZipFile

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE))

import collector
import wall_oscillation as oscillation

ASSET = "ee6fd0fd55f33d4a128673a9f09eb46cd1569d124c9c4fb7452a1f74b1d9b785"
RECIPE = "1f5e6b09131c055f259f93c9cf1dff540f8ade79fb730adde715868a64508487"
RECIPEREADER = "ebb228e90c4087f85f561b8cb40874ade8c8d3860420769b4071f34b905fb970"
TEMPLATE = "0e09d44f3bb09b2dd520340746c648d34101e387f427abe0ee5cedb3cbc5d860"
COLLECTOR = "acd0b54398b0c94c982619e89563856f665841056a7bfdf072981f97ce2be885"
SCANNER = "9126312036658ad089cda41e817eabf20e08d4af1f754e01e7bd00672ef9a4ed"
require = collector.require


def asset():
    return json.loads(oscillation.signed_file(HERE / "refined-u201.json", ASSET))


def stage_reader(root):
    """Build the same reader layout used by the native guest and the independent host receiver."""
    package = root / "package"
    reader = package / "analysis/reader"
    reader.mkdir(parents=True)
    source = oscillation.signed_file(HERE / "collector.py", COLLECTOR)
    old = collector.REFERENCE_SHA.encode()
    require(source.count(old) == 1, "missing original reference pin")
    (reader / "collector.py").write_bytes(source.replace(old, ASSET.encode()))
    (reader / "reference.json").write_bytes(oscillation.signed_file(HERE / "refined-u201.json", ASSET))
    collector.baseline(asset())
    shutil.copyfile(HERE / "stations.csv.gz", reader / "stations.csv.gz")
    scanner = oscillation.signed_file(HERE.parent / "stage35_thermal.py", SCANNER)
    (reader.parent / "stage35_thermal.py").write_bytes(scanner)
    with ZipFile(io.BytesIO(oscillation.signed_file(HERE / "refined-observer-template.zip", TEMPLATE))) as z:
        for name in ("guest.py", "pilot368.py", "receive.py"):
            ((root if name == "receive.py" else package) / name).write_bytes(z.read(name))
    return package


def check_link(source, dest, expected):
    require(collector.file_sha(source) == expected, "wrong native input: " + dest.name)
    os.link(source.resolve(), dest)


def prepare(previous, restart, out, mesh=None):
    """Reuse the actual #229 decks and leakage profiles; link complete independent #278 volumes."""
    spec = asset()
    out.mkdir()
    try:
        root = stage_reader(out)
        window = root / "window"
        window.mkdir()
        source_decks = collector.deck(spec["source_decks"], spec)
        for name, issued in source_decks.items():
            source = previous / name
            require(source.read_bytes() == issued.encode(), "different stock issued deck: " + name)
            (window / name).write_bytes(issued.encode())
        for name in ("inlet_leak.dat", "inlet_leak_0.dat"):
            check_link(previous / name, window / name, spec["input_sha256"]["window/" + name])
        for zone in spec["zones"]:
            name = f"initial_{zone['number']}.dat"
            check_link(restart / name, window / name, zone["U201_sha256"])
        rows = collector.terminal_rows(window / "initial_0.dat", spec["sites"], spec["zones"][0]["points"])
        require(all(row["temperature_K"] == spec["sites"][name]["U201_K"] for name, row in rows.items()),
                "different entering site gas")
        if mesh is not None:
            attach_mesh(out, mesh)
    except BaseException:
        shutil.rmtree(out)
        raise
    return {"prepared": str(root), "reference_sha256": ASSET, "expected_mesh": spec["input_sha256"]["mesh.su2"],
            "mesh_verified_on_destination": mesh is not None, "rank_count": spec["ranks"],
            "required_image": spec["image"], "required_elf": spec["elf_sha256"],
            "native_updates": collector.N, "solver_launched": False}


def attach_mesh(out, mesh):
    spec = asset()
    target = out / "package/mesh.su2"
    require((out / "package/analysis/reader/reference.json").read_bytes() ==
            oscillation.signed_file(HERE / "refined-u201.json", ASSET), "wrong prepared reader")
    require(mesh.stat().st_size == spec["refined_geometry"]["native_mesh_bytes"], "wrong emitted mesh size")
    check_link(mesh, target, spec["input_sha256"]["mesh.su2"])
    return {"mesh_sha256": spec["input_sha256"]["mesh.su2"], "path": str(target), "solver_launched": False}


def receive_stream(command, expected, size, dest=None):
    hasher = hashlib.sha256()
    count = 0
    with subprocess.Popen(command, stdout=subprocess.PIPE) as proc:
        try:
            for chunk in iter(lambda: proc.stdout.read(1024 * 1024), b""):
                count += len(chunk)
                require(count <= size, "mesh stream exceeded registered size")
                hasher.update(chunk)
                if dest is not None:
                    dest.write(chunk)
        finally:
            proc.stdout.close()
        require(proc.wait() == 0, "mesh producer failed")
    require(count == size and hasher.hexdigest() == expected, "incomplete or different emitted mesh")
    return {"bytes": count, "mesh_sha256": expected}


def stream_mesh(out, source, recipe, receiver, keep=False):
    spec = asset()
    expected = spec["input_sha256"]["mesh.su2"]
    size = spec["refined_geometry"]["native_mesh_bytes"]
    root = out / "package"
    require(collector.file_sha(root / "analysis/reader/reference.json") == ASSET, "wrong prepared reader")
    require(collector.file_sha(receiver) == RECIPEREADER and collector.file_sha(recipe) == RECIPE,
            "unknown mesh receiver or change recipe")
    command = [sys.executable, "-IB", str(receiver), "--source", str(source), "--recipe", str(recipe),
               "--recipe-sha256", RECIPE, "--stdout"]
    if keep:
        with tempfile.NamedTemporaryFile(dir=root) as draft:
            result = receive_stream(command, expected, size, draft)
            draft.flush()
            os.link(draft.name, root / "mesh.su2")
    else:
        result = receive_stream(command, expected, size)
    return {**result, "complete_stream_verified": True, "mesh_materialized": keep, "solver_launched": False}


def compare_files(files, spec):
    measured = oscillation.analyze(files, spec)
    original = oscillation.run()["baseline"]
    changes = {}
    for name, old in original["sites"].items():
        new = measured["sites"][name]
        metrics = ("mean_absolute_odd_even_gap_K", "mean_odd_minus_even_K", "odd_U201_to_U221_K", "even_U202_to_U222_K")
        changes[name] = {key: new[key] - old[key] for key in metrics}
    return {"original": original, "refined": measured, "refined_minus_original_K": changes}


def compare(captured, issue_file, issue_sha, boot, child):
    require(collector.file_sha(issue_file) == issue_sha, "wrong externally issued occurrence")
    spec = asset()
    issue = json.loads(issue_file.read_bytes())
    expected = {**spec["input_sha256"], **{
        f"window/initial_{i}.dat": zone["U201_sha256"] for i, zone in enumerate(spec["zones"])}}
    for name, content in collector.deck(spec["source_decks"], spec).items():
        expected["window/" + name] = collector.digest(content.encode())
    require(issue["ranks"] == spec["ranks"] and issue["image"] == spec["image"] and
            issue["max_native_updates"] == collector.N and
            all(issue["case_files_sha256"].get(k) == v for k, v in expected.items()), "different issued native case")
    with tempfile.TemporaryDirectory() as folder:
        root = Path(folder)
        stage_reader(root)
        for f in (root / "package").rglob("*"):
            if f.is_file():
                key = str(f.relative_to(root / "package"))
                require(issue["case_files_sha256"].get(key) == collector.file_sha(f), "unbound issued observer: " + key)
        cmd = [sys.executable, "-IB", str(root / "receive.py"), "--returns", str(captured.resolve()),
               "--issue", str(issue_file.resolve()), "--boot-id", boot, "--child", child]
        completed = subprocess.run(cmd, capture_output=True, text=True, timeout=30)
        require(completed.returncode == 0, "native receipt rejected: " + completed.stderr[-400:])
        evidence = json.loads(completed.stdout)
    if not evidence["scientific_endpoint"]:
        return {"status": "partial", "evidence": evidence}
    files = {name: (captured / name).read_bytes() for name in oscillation.MEMBERS}
    report = compare_files(files, spec)
    # Per-cycle extrema add information that the original report summarizes only as a mean.
    with ZipFile(io.BytesIO(oscillation.signed_file(HERE / "warm21-native.zip", oscillation.PACKET_SHA))) as z:
        stock_record = json.loads(z.read("observation.json"))
    candidate_record = json.loads(files["observation.json"])
    gas = json.loads((captured / "terminal-rows.json").read_bytes())["0"]["selected_row_hex"]
    for name in spec["sites"]:
        values = struct.unpack("<13d", bytes.fromhex(gas[name]))
        x, y = values[:2]
        omega = (x * values[11] - y * values[10]) / (x*x + y*y)
        require(math.isclose(omega, 220 * 1803.29513 / 3000, abs_tol=1e-9, rel_tol=1e-12),
                "wrong terminal native grid speed at " + name)
        for label, record in (("original", stock_record), ("refined", candidate_record)):
            trace = record["sites"][name]["history_K"]
            gaps = [abs(trace[i] - .5 * (trace[i-1] + trace[i+1])) for i in range(1, 20, 2)]
            report[label]["sites"][name]["maximum_absolute_odd_even_gap_K"] = max(gaps)
    report.update(status="measured", ranks=evidence["ranks"], reference_sha256=ASSET,
                  terminal_gas_checked=evidence["terminal_whole_zones_at_or_above_100K"],
                  stations=evidence["stations"])
    return report


def main():
    cli = argparse.ArgumentParser(description=__doc__)
    sub = cli.add_subparsers(dest="mode", required=True)
    sub.add_parser("reference")
    build = sub.add_parser("prepare")
    build.add_argument("--stock-window", type=Path, required=True)
    build.add_argument("--refined-restarts", type=Path, required=True)
    build.add_argument("--out", type=Path, required=True)
    build.add_argument("--mesh", type=Path)
    attach = sub.add_parser("attach-mesh")
    attach.add_argument("--out", type=Path, required=True)
    attach.add_argument("--mesh", type=Path, required=True)
    streaming = sub.add_parser("stream-mesh")
    for flag in ("out", "source", "recipe", "receiver"):
        streaming.add_argument("--" + flag, required=True, type=Path)
    streaming.add_argument("--keep", action="store_true", help="also materialize verified bytes on the destination")
    read = sub.add_parser("compare")
    read.add_argument("--captured", type=Path, required=True)
    read.add_argument("--issue", type=Path, required=True)
    read.add_argument("--issue-sha256", required=True)
    read.add_argument("--boot-id", required=True)
    read.add_argument("--child", required=True)
    args = cli.parse_args()
    try:
        if args.mode == "reference":
            result = asset()
        elif args.mode == "prepare":
            result = prepare(args.stock_window, args.refined_restarts, args.out, args.mesh)
        elif args.mode == "attach-mesh":
            result = attach_mesh(args.out, args.mesh)
        elif args.mode == "stream-mesh":
            result = stream_mesh(args.out, args.source, args.recipe, args.receiver, args.keep)
        else:
            result = compare(args.captured, args.issue, args.issue_sha256, args.boot_id, args.child)
    except (OSError, KeyError, ValueError, TypeError, subprocess.SubprocessError) as error:
        print(json.dumps({"status": "invalid", "reason": str(error)}))
        return 2
    print(json.dumps(result, indent=2, allow_nan=False))
    return int(result.get("status") == "partial")


if __name__ == "__main__":
    sys.exit(main())

