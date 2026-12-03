"""Container runtime for solver images: Apple `container` first, Docker (OrbStack) as the fallback; `OPENCAD_CONTAINER`
(container|docker) pins one. Runs are foreground subprocesses with bind mounts; the image digest goes into provenance."""

from __future__ import annotations

import json
import os
import shutil
import subprocess
import threading
from contextlib import contextmanager
from pathlib import Path
from typing import Any

RUNTIMES = ("container", "docker")
_AZURE_GUEST: tuple[Path, str, str, int] | None = None
_GUEST_CASE_LOCK = threading.Lock()


@contextmanager
def azure_guest(root: Path, image: str, digest: str, cores: int):
    """Expose the binaries in a dedicated Azure worker without a host Docker socket."""
    global _AZURE_GUEST
    if _AZURE_GUEST is not None or not root.is_dir():
        raise ValueError("Azure guest runtime is already active or has no working directory")
    _AZURE_GUEST = (root.resolve(), image, digest, cores)
    try:
        yield
    finally:
        _AZURE_GUEST = None


def _ok(argv: list[str]) -> bool:
    try:
        return subprocess.run(argv, capture_output=True, text=True, timeout=30, check=False).returncode == 0
    except (OSError, subprocess.TimeoutExpired):
        return False


def detect() -> str | None:
    if _AZURE_GUEST:
        return "azure-guest"
    pref = os.environ.get("OPENCAD_CONTAINER")
    for rt in ([pref] if pref else list(RUNTIMES)):
        if rt == "container" and shutil.which("container") and _ok(["container", "system", "status"]):
            return "container"
        if rt == "docker" and shutil.which("docker") and _ok(["docker", "info"]):
            return "docker"
    return None


def has_image(image: str, rt: str | None = None) -> bool:
    rt = rt or detect()
    if rt == "azure-guest":
        return _AZURE_GUEST is not None and _AZURE_GUEST[1] == image
    if rt == "container":
        out = subprocess.run(["container", "image", "list", "--format", "json"], capture_output=True, text=True, check=False).stdout
        try:
            names = {f"{i.get('reference') or i.get('name')}" for i in json.loads(out or "[]")}
        except json.JSONDecodeError:
            names = set(out.split())
        return any(image == n or n.endswith(f"/{image}") or n.startswith(image) for n in names) or image in out
    if rt == "docker":
        return _ok(["docker", "image", "inspect", image])
    return False


def pull(image: str, rt: str | None = None, *, arch: str = "arm64", timeout: float = 3600) -> subprocess.CompletedProcess[str]:
    rt = rt or detect()
    if rt is None:
        raise RuntimeError("no container runtime is running (Apple `container system start`, or OrbStack/Docker)")
    argv = ["container", "image", "pull", "--arch", arch, image] if rt == "container" else ["docker", "pull", "--platform", f"linux/{arch}", image]
    return subprocess.run(argv, capture_output=True, text=True, timeout=timeout, check=False)


def digest(image: str, rt: str | None = None) -> str | None:
    rt = rt or detect()
    if rt == "azure-guest":
        return _AZURE_GUEST[2] if _AZURE_GUEST and _AZURE_GUEST[1] == image else None
    if rt == "docker":
        r = subprocess.run(["docker", "image", "inspect", "--format", "{{index .RepoDigests 0}}", image], capture_output=True, text=True, check=False)
        return r.stdout.strip() or None
    if rt == "container":
        r = subprocess.run(["container", "image", "inspect", image], capture_output=True, text=True, check=False)
        try:
            data = json.loads(r.stdout)
            first = data[0] if isinstance(data, list) else data
            return (first.get("index") or {}).get("digest") or first.get("digest") or first.get("id")
        except (json.JSONDecodeError, AttributeError, IndexError):
            return None
    return None


def run(image: str, argv: list[str], *, mounts: dict[Path, str], workdir: str, env: dict[str, str] | None = None, timeout: float | None = None,
        cpus: int | None = None, memory: str | None = None, rt: str | None = None, log: Path | None = None,
        platform: str | None = None) -> dict[str, Any]:
    """Run argv in the image with host dirs bind-mounted; returns {code, runtime, image, digest, seconds, log}. platform
    (e.g. linux/amd64) runs an image of another architecture (Rosetta on Apple silicon)."""
    import time

    rt = rt or detect()
    if rt is None:
        raise RuntimeError("no container runtime is running")
    if rt == "azure-guest":
        if not _AZURE_GUEST or image != _AZURE_GUEST[1] or platform not in (None, "linux/amd64"):
            raise ValueError("Incorrect solver image for this Azure guest")
        root, _, image_digest, cores = _AZURE_GUEST
        if len(mounts) != 1 or workdir != "/case" or list(mounts.values()) != [workdir]:
            raise ValueError("Expected a single native case mount in the Azure guest")
        directory = next(iter(mounts)).resolve(strict=True)
        if not directory.is_relative_to(root) or cpus not in (None, cores):
            raise ValueError("CFD case escapes the Azure job or uses the wrong CPU count")
        link = root / "active-case"
        if not Path("/case").is_symlink() or os.readlink("/case") != str(link):
            raise ValueError("Azure worker image is missing its /case redirect")
        start = time.monotonic()
        cmd = (["timeout", "--kill-after=5s", str(timeout), *argv] if timeout else argv)
        with _GUEST_CASE_LOCK:
            link.symlink_to(directory, target_is_directory=True)
            try:
                with (log or Path(os.devnull)).open("w", encoding="utf-8") as stream:
                    result = subprocess.run(cmd, cwd=directory, env={**os.environ, **(env or {})}, stdout=stream,
                                            stderr=subprocess.STDOUT, check=False)
            finally:
                link.unlink()
        return {"code": result.returncode, "runtime": rt, "image": image, "digest": image_digest,
                "seconds": round(time.monotonic() - start, 1), "log": str(log) if log else None, "command": " ".join(cmd)}
    cmd = [rt, "run", "--rm"]
    for host, guest in mounts.items():
        cmd += ["--mount", f"type=bind,source={Path(host).resolve()},target={guest}"] if rt == "container" else ["-v", f"{Path(host).resolve()}:{guest}"]
    cmd += ["-w", workdir]
    for k, v in (env or {}).items():
        cmd += ["-e", f"{k}={v}"]
    if cpus:
        cmd += ["-c", str(cpus)] if rt == "container" else ["--cpus", str(cpus)]
    if memory:
        cmd += ["-m", memory]
    if platform:
        cmd += ["--platform", platform]
    cmd += [image, *argv]
    t0 = time.time()
    with (open(log, "w", encoding="utf-8") if log else open(os.devnull, "w")) as fh:
        try:
            p = subprocess.run(cmd, stdout=fh, stderr=subprocess.STDOUT, text=True, timeout=timeout, check=False)
            code = p.returncode
        except subprocess.TimeoutExpired:
            code = 124
    return {"code": code, "runtime": rt, "image": image, "digest": digest(image, rt), "seconds": round(time.time() - t0, 1), "log": str(log) if log else None,
            "command": " ".join(cmd)}
