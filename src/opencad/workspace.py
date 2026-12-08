"""Select the design workspace for one OpenCAD process and its children."""

from __future__ import annotations

import os
import subprocess
from pathlib import Path

CODE_ROOT = Path(__file__).resolve().parents[2]
PRIVATE_NAME = "ocad"
_ENV = "OPENCAD_WORKSPACE"
_DATA_TREES = {"designs", "parts", "results"}


class WorkspaceError(ValueError):
    pass


def private() -> bool:
    selection = os.environ.get(_ENV, "")
    if selection not in ("", PRIVATE_NAME):
        raise WorkspaceError(f"unknown OpenCAD workspace {selection!r}")
    return selection == PRIVATE_NAME


def data_root() -> Path:
    return CODE_ROOT / PRIVATE_NAME if private() else CODE_ROOT


def private_flag() -> str:
    """Suffix for a command copied into a new shell or separate worker turn."""
    return " --private" if private() else ""


def validate_private_mount() -> Path:
    mount = CODE_ROOT / PRIVATE_NAME
    try:
        gitlink = subprocess.check_output(
            ["git", "-C", str(CODE_ROOT), "ls-files", "--stage", "--", PRIVATE_NAME],
            text=True, stderr=subprocess.DEVNULL,
        ).split()
        if len(gitlink) == 4 and gitlink[0] == "160000" and gitlink[2:] == ["0", PRIVATE_NAME] and not mount.is_symlink():
            top, _head = subprocess.check_output(
                ["git", "-C", str(mount), "rev-parse", "--show-toplevel", "HEAD^{commit}"],
                text=True, stderr=subprocess.DEVNULL,
            ).splitlines()
            if Path(top).resolve() == mount:
                return mount
    except (OSError, ValueError, subprocess.CalledProcessError):
        pass
    raise WorkspaceError("the private workspace requires the initialized ocad submodule; "
                         "run git submodule update --init -- ocad from the OpenCAD root")


def bootstrap(argv: list[str]) -> list[str]:
    """Apply the workspace before importing modules that bind their trees. Preserve engine arguments after --."""
    boundary = argv.index("--") if "--" in argv else len(argv)
    options = argv[:boundary]
    if "--private" in options:
        validate_private_mount()
        os.environ[_ENV] = PRIVATE_NAME
        options = [option for option in options if option != "--private"]
    elif private():
        validate_private_mount()
    args = options + argv[boundary:]
    if private() and args[:2] in (["telemetry", "bench"], ["telemetry", "promote"]):
        raise WorkspaceError("campaign benchmark and promotion commands require the public workspace")
    if private() and args[:1] != ["workspace"]:
        from opencad.runtime_paths import configure_private_runtime

        configure_private_runtime(data_root())
    return args


def _located(path: str | Path) -> Path:
    p = Path(path)
    if not p.is_absolute() and p.parts:
        if p.parts[0] == PRIVATE_NAME:
            return CODE_ROOT / p
        if p.parts[0] in _DATA_TREES:
            return data_root() / p
    return p.absolute()


def guard_path(path: str | Path, *, root: Path | None = None) -> Path:
    """Check a physical read or write path, including existing symlinks in an unfinished path."""
    path = Path(path).absolute()
    target = path.resolve()
    mount = CODE_ROOT / PRIVATE_NAME
    if private():
        if not target.is_relative_to(mount) or (path.is_relative_to(CODE_ROOT) and not path.is_relative_to(mount)):
            raise WorkspaceError(f"{path} is outside the private ocad workspace")
    elif path.is_relative_to(mount) or target.is_relative_to(mount):
        raise WorkspaceError(f"{path} belongs to the private ocad workspace; use --private")
    if root is not None and not target.is_relative_to(root.resolve()):
        raise WorkspaceError(f"{path} is outside {root}")
    return target


def check_tree(directory: Path) -> Path:
    """Check existing links before a stage copies, updates or removes an entire design's working tree."""
    directory = guard_path(directory)
    if directory.is_dir():
        for parent, subdirs, files in os.walk(directory):
            for name in [*subdirs, *files]:
                path = Path(parent) / name
                if path.is_symlink():
                    guard_path(path)
    return directory


def workspace_path(path: str | Path) -> Path:
    """Resolve logical designs/, parts/ and results/ paths, or a physical path in the selected workspace."""
    return guard_path(_located(path))


def attachment_path(path: str | Path) -> Path:
    """External attachments are copied into the bundle. Public workflows cannot copy material out of ocad."""
    source = _located(path)
    return source.resolve() if private() else guard_path(source)


def note_argument(text: str) -> str:
    """A correction accepts either prose or a path. Resolve paths before the worker reads them."""
    if not text or "\n" in text:
        return text
    try:
        path = _located(text)
        if path.is_file():
            return str(attachment_path(path))
    except OSError:  # long inline notes need not be legal filesystem names
        pass
    return text


def log_path(filename: str) -> Path:
    if not filename or Path(filename).name != filename or filename in (".", ".."):
        raise WorkspaceError("the log name must be a single filename")
    directory = guard_path(data_root() / "results" / "_logs", root=data_root())
    target = guard_path(directory / filename, root=directory)
    directory.mkdir(parents=True, exist_ok=True)
    return target
