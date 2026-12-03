"""Inventory, verify and remove OpenCAD scratch without copying the original payloads."""

import argparse
import gzip
import hashlib
import json
import os
import shutil
import stat
import subprocess
from pathlib import Path


def digest(path):
    with path.open("rb") as stream:
        return hashlib.file_digest(stream, "sha256").hexdigest()


def entries(path):
    with os.scandir(path) as children:
        for item in children:
            current = Path(item.path)
            info = item.stat(follow_symlinks=False)
            yield current, info
            if stat.S_ISDIR(info.st_mode):
                yield from entries(current)


def metadata(info):
    return [info.st_dev, info.st_ino, stat.S_IFMT(info.st_mode), info.st_size,
            info.st_mtime_ns, info.st_blocks, info.st_nlink]


def record(path, value):
    with path.open("x", encoding="utf-8") as stream:
        json.dump(value, stream, indent=2)
        stream.write("\n")


def keep_paths(root, names):
    paths = set()
    for raw in names:
        relative = Path(raw)
        if relative.is_absolute() or not relative.parts or ".." in relative.parts:
            raise ValueError(f"Unsafe keep entry: {raw}")
        current = root / relative
        if not current.exists() and not current.is_symlink():
            raise ValueError(f"Missing keep file: {current}")
        if current.parent.resolve() != current.parent:
            raise ValueError(f"Keep entry traverses a symbolic link: {current}")
        if current.is_symlink():
            target = current.resolve(strict=True)
            if target.is_relative_to(root):
                key = target.relative_to(root).as_posix()
                if key not in names and not (target.is_dir() and any(name.startswith(key + "/") for name in names)):
                    raise ValueError(f"Keep entry needs its in-tree symbolic-link target: {current}")
        if current.is_dir() and not current.is_symlink():
            raise ValueError(f"List the individual keep files instead of a directory: {current}")
        paths.add(relative.as_posix())
    return paths


def category(relative):
    parts = Path(relative).parts
    if {"target", "__pycache__", ".pytest_cache", ".ruff_cache", "site-packages", ".venv"}.intersection(parts):
        return "build-cache"
    if {"polyMesh", "TURBOMACHINERY"}.intersection(parts) or Path(relative).suffix in {".dat", ".blocks", ".su2", ".cgns"}:
        return "mesh-or-field"
    return "superseded"


def inventory(plan, checkouts, keep, reviewed_nested):
    staging = plan / "originals"
    staging.mkdir(mode=0o700, parents=True)
    checkouts = [Path(path).resolve(strict=True) for path in checkouts]
    if len(set(checkouts)) != len(checkouts) or any(staging.is_relative_to(root) for root in checkouts):
        raise ValueError("Originals staging must be outside both checkouts")
    roots, measurements = {}, {}
    for i, checkout in enumerate(checkouts):
        if subprocess.check_output(["git", "-C", checkout, "ls-files", "-z", "--", "results/_spikes"]):
            raise ValueError(f"Git-tracked paths under {checkout}/results/_spikes")
        root = checkout / "results/_spikes"
        device = root.stat().st_dev
        if root.resolve(strict=True) != root or device != staging.stat().st_dev:
            raise ValueError(f"Expected a real scratch tree on the staging volume: {root}")
        key = str(i)
        roots[key] = str(root)
        pinned = keep_paths(root, keep.get(str(checkout), []))
        sizes = {"keep": {"paths": 0, "logical_bytes": 0},
                 **{name: {"paths": 0, "logical_bytes": 0} for name in ("build-cache", "mesh-or-field", "superseded")}}
        unknown_repos = []
        with gzip.open(plan / f"files-{key}.jsonl.gz", "xt", compresslevel=1) as stream:
            for path, info in entries(root):
                relative = path.relative_to(root).as_posix()
                if info.st_dev != device:
                    raise ValueError(f"Mounted filesystem in scratch: {path}")
                if path.name == ".git" and str(path.parent) not in reviewed_nested:
                    unknown_repos.append(str(path.parent))
                if stat.S_ISDIR(info.st_mode):
                    row = [relative, metadata(info), "directory", None]
                elif stat.S_ISREG(info.st_mode) or stat.S_ISLNK(info.st_mode):
                    kind = "keep" if relative in pinned else category(relative)
                    sizes[kind]["paths"] += 1
                    sizes[kind]["logical_bytes"] += info.st_size
                    proof = (os.readlink(path) if path.is_symlink() else digest(path)) if kind == "keep" else None
                    row = [relative, metadata(info), kind, proof]
                else:
                    raise ValueError(f"Special filesystem entry in scratch: {path}")
                stream.write(json.dumps(row, separators=(",", ":")) + "\n")
        if unknown_repos:
            record(plan / f"unreviewed-git-{key}.json", unknown_repos)
            raise ValueError("Review the nested Git checkouts before continuing")
        if sizes["keep"]["paths"] != len(pinned):
            raise ValueError(f"Keep inventory changed while walking {root}")
        measurements[key] = sizes
    record(plan / "inventory.json", {"roots": roots, "measurements": measurements,
                                      "before_free_bytes": shutil.disk_usage(staging).free})


def manifest(plan, key):
    with gzip.open(plan / f"files-{key}.jsonl.gz", "rt") as stream:
        for line in stream:
            row = json.loads(line)
            relative = row[0]
            if not relative or relative.startswith("/") or ".." in relative.split("/"):
                raise ValueError(f"Unsafe path in the scratch manifest: {relative}")
            yield row


def settings(plan):
    return json.loads((plan / "inventory.json").read_text())["roots"]


def restore(plan):
    if (plan / "deletion-started.json").exists():
        raise ValueError("Permanent deletion has begun; preserve the verified keep view")
    for key, name in settings(plan).items():
        root, original = Path(name), plan / "originals" / key
        if original.exists():
            if root.exists():
                root.rename(plan / f"rejected-view-{key}")
            original.rename(root)


def stage(plan):
    try:
        for key, name in settings(plan).items():
            root, original = Path(name), plan / "originals" / key
            checked = plan / f"keep-view-{key}"
            checked.mkdir()
            for relative, saved, kind, proof in manifest(plan, key):
                if kind != "keep":
                    continue
                path = root / relative
                if metadata(path.lstat())[:6] != saved[:6]:
                    raise ValueError(f"Keep file changed: {path}")
                target = checked / relative
                target.parent.mkdir(parents=True, exist_ok=True)
                if path.is_symlink():
                    if os.readlink(path) != proof:
                        raise ValueError(f"Keep symlink changed: {path}")
                    target.symlink_to(proof)
                else:
                    os.link(path, target)
            root.rename(original)
            checked.rename(root)
    except BaseException:
        restore(plan)
        raise


def verify_originals(plan):
    for key in settings(plan):
        original = plan / "originals" / key
        for relative, saved, _, _ in manifest(plan, key):
            check = metadata((original / relative).lstat())
            if check[:6] != saved[:6]:
                raise ValueError(f"Original changed after inventory: {original / relative}")


def verify_kept(plan):
    for key, name in settings(plan).items():
        keep = {relative: proof for relative, _, kind, proof in manifest(plan, key) if kind == "keep"}
        root = Path(name)
        for path, info in entries(root):
            if stat.S_ISDIR(info.st_mode):
                continue
            relative = path.relative_to(root).as_posix()
            proof = os.readlink(path) if path.is_symlink() else digest(path)
            if relative not in keep or proof != keep.pop(relative):
                raise ValueError(f"Unexpected or changed file in keep view: {path}")
        if keep:
            raise ValueError(f"Missing keep files: {sorted(keep)[:10]}")


def remove_parked(path, directory=False):
    remove = Path.rmdir if directory else Path.unlink
    try:
        remove(path)
    except PermissionError:
        # Some old evidence directories have an owner-read-only seal. The projected
        # keep view has its own directories, so lifting the seal here affects only disposal.
        parent = path.parent.lstat()
        if parent.st_uid != os.getuid() or parent.st_mode & stat.S_IWUSR or not stat.S_ISDIR(parent.st_mode):
            raise
        path.parent.chmod(parent.st_mode | stat.S_IWUSR)
        remove(path)


def purge(plan, qualification, *, resume=False):
    proof = json.loads(qualification.read_text())
    originals = plan / "originals"
    if proof.get("inventory_sha256") != digest(plan / "inventory.json") or proof.get("qualified") is not True:
        raise ValueError("Missing verified keep-only replay for this inventory")
    files = {key: digest(plan / f"files-{key}.jsonl.gz") for key in settings(plan)}
    if proof.get("manifests_sha256") != files:
        raise ValueError("File manifests differ from the qualified cleanup")
    started = plan / "deletion-started.json"
    ledger_path = plan / "deletion-ledger.jsonl"
    qualification_sha = digest(qualification)
    if started.exists() != resume:
        raise ValueError("Use --resume only when continuing a previously started purge")
    verify_kept(plan)
    completed = set()
    if resume:
        if json.loads(started.read_text())["qualification_sha256"] != qualification_sha:
            raise ValueError("The resumed purge must use the original qualification")
        if ledger_path.exists():
            for line in ledger_path.read_text().splitlines():
                item = json.loads(line)
                completed.add((item["category"], item["checkout"]))
    else:
        verify_originals(plan)
        record(started, {"qualification_sha256": qualification_sha,
                         "before_free_bytes": shutil.disk_usage(originals).free})
    with ledger_path.open("a" if resume else "x", encoding="utf-8", buffering=1) as ledger:
        for kind in ("build-cache", "mesh-or-field", "superseded", "keep", "directory"):
            for key in settings(plan):
                if (kind, key) in completed:
                    continue
                root = originals / key
                count = size = 0
                directories = []
                last_parent = None
                for relative, saved, entry_kind, _ in manifest(plan, key):
                    if kind != entry_kind:
                        continue
                    path = root / relative
                    if kind == "directory":
                        directories.append(path)
                        continue
                    try:
                        info = path.lstat()
                    except FileNotFoundError:
                        if not resume:
                            raise
                        count += 1
                        size += saved[3]
                        continue
                    # Unlinking earlier aliases may change the link count but must never change their bytes.
                    if metadata(info)[:6] != saved[:6]:
                        raise ValueError(f"Deletion stopped on changed path: {path}")
                    if path.parent != last_parent:
                        if path.parent.resolve() != path.parent:
                            raise ValueError(f"Deletion stopped at symbolic link: {path.parent}")
                        last_parent = path.parent
                    remove_parked(path)
                    count += 1
                    size += saved[3]
                if kind == "directory":
                    for path in reversed(directories):
                        if not resume or path.exists():
                            remove_parked(path, directory=True)
                    if not resume or root.exists():
                        remove_parked(root, directory=True)
                ledger.write(json.dumps({"category": kind, "checkout": key, "paths": count,
                                         "logical_bytes": size, "free_bytes": shutil.disk_usage(originals).free}) + "\n")


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("plan", type=Path)
    commands = parser.add_subparsers(dest="command", required=True)
    scan = commands.add_parser("inventory")
    scan.add_argument("--keep", type=Path, required=True)
    scan.add_argument("--nested", type=Path, required=True)
    scan.add_argument("checkouts", nargs="+")
    for name in ("stage", "restore", "verify"):
        commands.add_parser(name)
    delete = commands.add_parser("purge")
    delete.add_argument("--qualification", type=Path, required=True)
    delete.add_argument("--resume", action="store_true")
    options = parser.parse_args()
    plan = options.plan.resolve()
    if options.command == "inventory":
        inventory(plan, options.checkouts, json.loads(options.keep.read_text()), json.loads(options.nested.read_text()))
    elif options.command == "stage":
        verify_originals_before_stage = plan / "inventory.json"
        if not verify_originals_before_stage.is_file():
            parser.error("Inventory is required before staging")
        stage(plan)
    elif options.command == "restore":
        restore(plan)
    elif options.command == "verify":
        verify_kept(plan)
        verify_originals(plan)
    else:
        purge(plan, options.qualification, resume=options.resume)


if __name__ == "__main__":
    main()
