"""Keep a verifiable source capsule once per OpenCAD/OpenGrid working revision."""

from __future__ import annotations

import argparse
import fcntl
import gzip
import hashlib
import io
import json
import os
import stat
import subprocess
import sys
import tarfile
import tempfile
from pathlib import Path

ROOT_FILES = {
    "pyproject.toml", "uv.lock", ".python-version", ".gitattributes", ".gitignore",
    "opengrid/Cargo.toml", "opengrid/Cargo.lock", "opengrid/Justfile", "opengrid/LICENSE",
    "opengrid/pyproject.toml", "opengrid/uv.lock", "opengrid/rust-toolchain.toml", "opengrid/rustfmt.toml",
}
SOURCE_SUFFIXES = {".py", ".rs", ".c", ".h", ".cpp", ".hpp", ".sh", ".cmake", ".kcl", ".js", ".css", ".html", ".patch"}
CONFIG_SUFFIXES = {".cfg", ".ini", ".toml", ".yaml", ".yml", ".json"}
GENERATED = {".git", ".venv", "__pycache__", "target", "venv", "build", "dist", "node_modules", "fixtures", "results"}
MANIFEST_NAME = "SOURCE-MANIFEST.json"
LIMIT = 64 * 1024**2  # uncompressed source, including untracked source files


def git(root: Path, *args: str) -> bytes:
    return subprocess.check_output(["git", "-C", str(root), *args], stderr=subprocess.DEVNULL)


def selected(path: Path) -> bool:
    if path.as_posix() in ROOT_FILES:
        return True
    if GENERATED.intersection(path.parts):
        return False
    suffix = path.suffix
    domain = path.parts[0]
    if domain == "designs":
        return path.name in {"contract.yaml", "assembly.yaml"}
    if domain == "parts":
        return suffix in {".py", ".kcl"} and "sources" not in path.parts
    if domain in {"src", "tests", "docker"}:
        return suffix in SOURCE_SUFFIXES | CONFIG_SUFFIXES or path.name.startswith("Dockerfile")
    if domain == "opengrid" and len(path.parts) > 2:
        area = path.parts[1]
        if area in {"cases", "bench"}:
            return suffix in (SOURCE_SUFFIXES | CONFIG_SUFFIXES) - {".json"}
        if area in {".cargo", "crates", "python", "schemas", "cmake", "tests"}:
            return suffix in SOURCE_SUFFIXES | CONFIG_SUFFIXES
    return False


def records(root: Path) -> list[dict]:
    names = git(root, "ls-files", "--cached", "--others", "--exclude-standard", "-z")
    files = []
    total = 0
    for raw in sorted(set(names.split(b"\0")) - {b""}):
        relative = Path(os.fsdecode(raw))
        if not selected(relative):
            continue
        source = root / relative
        if not source.is_file() or source.resolve() != source:
            continue  # withdrawn files and symlinks are outside the regular-source format
        with source.open("rb") as stream:
            info = os.fstat(stream.fileno())
            total += info.st_size
            if total > LIMIT:
                raise ValueError("Source capsule exceeds its 64 MiB uncompressed limit")
            sha = hashlib.file_digest(stream, "sha256").hexdigest()
        files.append({"path": relative.as_posix(), "bytes": info.st_size,
                      "mode": 0o755 if info.st_mode & 0o111 else 0o644, "sha256": sha})
    if not files:
        raise ValueError("No OpenCAD/OpenGrid sources found in this working tree")
    return files


def verify(path: Path, manifest: bytes, files: list[dict]) -> str:
    if not stat.S_ISREG(path.lstat().st_mode):
        raise ValueError("Stored source capsule must be a regular file")
    with path.open("rb") as stream:
        with gzip.GzipFile(fileobj=stream) as decoded:
            with tarfile.open(fileobj=decoded, mode="r:") as archive:
                expected = [{"path": MANIFEST_NAME, "bytes": len(manifest), "mode": 0o644,
                             "sha256": hashlib.sha256(manifest).hexdigest()}, *files]
                for member, pin in zip(archive, expected, strict=True):
                    if (not member.isfile()
                            or (member.name, member.size, member.mode) != (pin["path"], pin["bytes"], pin["mode"])
                            or (member.uid, member.gid, member.uname, member.gname, member.mtime) != (0, 0, "", "", 0)):
                        raise ValueError("Stored source capsule members or canonical metadata differ")
                    with archive.extractfile(member) as content:
                        if hashlib.file_digest(content, "sha256").hexdigest() != pin["sha256"]:
                            raise ValueError(f"Stored source capsule bytes differ for {member.name}")
            tail = decoded.read(tarfile.RECORDSIZE + 1)  # consume the gzip checksum and its finite tar padding
            if len(tail) > tarfile.RECORDSIZE or tail.strip(b"\x00"):
                raise ValueError("Unexpected bytes after the source capsule members")
        stream.seek(0)
        return hashlib.file_digest(stream, "sha256").hexdigest()


def _add(archive: tarfile.TarFile, name: str, size: int, mode: int, stream) -> None:
    item = tarfile.TarInfo(name)
    item.size, item.mode = size, mode
    archive.addfile(item, stream)


def capsule(root: Path, store: Path) -> dict:
    root = root.resolve(strict=True)
    files = records(root)
    manifest = (json.dumps({"schema": 1, "files": files}, sort_keys=True, separators=(",", ":")) + "\n").encode("ascii")
    revision = hashlib.sha256(manifest).hexdigest()
    store.mkdir(parents=True, exist_ok=True)
    path = store.resolve() / f"{revision}.tar.gz"
    with (path.parent / ".capsule.lock").open("a") as lock:
        fcntl.flock(lock, fcntl.LOCK_EX)
        reused = os.path.lexists(path)
        if reused:
            checksum = verify(path, manifest, files)
        else:
            with tempfile.TemporaryDirectory(prefix=".capsule-", dir=path.parent) as temp:
                pending = Path(temp) / "source.tar.gz"
                with (pending.open("wb") as raw,
                      gzip.GzipFile(filename="", fileobj=raw, mode="wb", mtime=0) as encoded,
                      tarfile.open(fileobj=encoded, mode="w") as archive):
                    _add(archive, MANIFEST_NAME, len(manifest), 0o644, io.BytesIO(manifest))
                    for entry in files:
                        with (root / entry["path"]).open("rb") as stream:
                            _add(archive, entry["path"], entry["bytes"], entry["mode"], stream)
                checksum = verify(pending, manifest, files)
                os.link(pending, path)
    return {"revision_sha256": revision, "archive": str(path), "archive_sha256": checksum,
            "source_files": len(files), "reused": reused}


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--root", type=Path, default=Path.cwd(), help="Directory in the OpenCAD working tree")
    parser.add_argument("--store", type=Path, help="Shared source capsule directory outside experiment results")
    args = parser.parse_args()
    try:
        root = Path(os.fsdecode(git(args.root, "rev-parse", "--show-toplevel").strip()))
        common = Path(os.fsdecode(git(root, "rev-parse", "--path-format=absolute", "--git-common-dir").strip()))
        default_store = (common.parent if common.name == ".git" else root) / "results" / "_source-capsules"
        result = capsule(root, args.store or default_store)
    except (OSError, EOFError, ValueError, subprocess.CalledProcessError, tarfile.TarError) as exc:
        print(f"Source capsule refused: {exc}", file=sys.stderr)
        return 2
    print(json.dumps(result, indent=2))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
