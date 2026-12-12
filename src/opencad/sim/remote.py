"""One disposable Azure VM per solver case, with concurrent foreground supervision.

Bootstrap a regional network, upload the case, and supervise a detached Docker job
through atomic start/done markers. Retrieve selected outputs and provenance before
deleting the VM, including on failure or cancellation (OPENCAD_REMOTE_KEEP=1 keeps it).
A managed job that fails without explanation keeps its serial console tail and an
incremental OS-disk snapshot, tagged with a delete-after date, instead of its VM.
`python -m opencad.sim.remote` also provides `status`, `image build` and `prune-snapshots`.
"""

from __future__ import annotations

import argparse
import fcntl
import ipaddress
import json
import math
import os
import re
import shlex
import signal
import subprocess
import tempfile
import threading
import time
import urllib.request
import uuid
from concurrent.futures import ThreadPoolExecutor
from dataclasses import dataclass
from datetime import UTC, datetime, timedelta
from functools import cache
from pathlib import Path
from typing import Any

from opencad.sim import remote_artifacts
from opencad.sim.monitor import JobMonitor, WatchdogPolicy, summary

AZURE_SIZE = "Standard_HB368rs_v5"
AZURE_CORES = 368

# Run after the image entrypoint so its affinity and thread limits also govern the check.
_AZURE_JOB_GUARD = r"""set -eu
expected=$1
shift
visible=$(nproc)
affinity=$(unset OMP_NUM_THREADS OMP_THREAD_LIMIT; nproc)
if [ "$visible" != "$expected" ] || [ "$affinity" != "$expected" ]; then
    echo "OpenCAD Azure job requires $expected usable CPUs after the image entrypoint (nproc=$visible, affinity=$affinity)" >&2
    exit 2
fi
if [ -r /sys/fs/cgroup/cpu.max ]; then
    read -r quota period < /sys/fs/cgroup/cpu.max
    if [ "$quota" != max ] && [ "$quota" -lt "$((expected * period))" ]; then
        echo "OpenCAD Azure job requires $expected usable CPUs (cgroup cpu.max=$quota $period)" >&2
        exit 2
    fi
fi
exec "$@"
"""

SOLVER_IMAGES = ("opencfd/openfoam-default:2412",
                 "opencadhpc65eca3.azurecr.io/su2:8.5.0-oc1-amd64-v3@sha256:031787984d6ce5ac6726c3a422755271637961a2246b3a2eabebdde6b4ea890f")
UBUNTU_IMAGE = "Canonical:ubuntu-24_04-lts:server:latest"
GALLERY_GROUP = "rg-opencad-hpc"
GALLERY = "galOpencad"
GALLERY_IMAGE = "opencad-solver"
USER = "azureuser"
POLL_SECONDS = float(os.environ.get("OPENCAD_REMOTE_POLL_S", "15"))
FINALIZE_SECONDS = 360  # kill, inspect, log collection and ownership repair on the VM
SERIAL_TAIL_BYTES = 1024**2  # the console's last MiB: a kernel panic and the boot after it
FAILURE_SNAPSHOT_DAYS = 14  # how long an unexplained managed failure keeps its OS disk (OPENCAD_REMOTE_SNAPSHOT_DAYS, 0 = none)
DEFAULT_PULL = ("log.*", "*.json", "*.csv", "*.dat", "postProcessing/***", "constant/polyMesh/***")
DEFAULT_EXCLUDE = ("processor*",)
_SETUP_LOCK = threading.RLock()


@dataclass(frozen=True)
class HostSpec:
    provider: str
    region: str
    size: str
    spot: bool = False

    def __post_init__(self) -> None:
        if self.size != AZURE_SIZE:
            host = f"azure:{self.region}:{AZURE_SIZE}" + (":spot" if self.spot else "")
            raise ValueError(f"Azure jobs require {AZURE_SIZE}; set settings.remote or --hosts to {host!r}")

    def __str__(self) -> str:
        return f"{self.provider}:{self.region}:{self.size}" + (":spot" if self.spot else "")


def _capacity_pools() -> list[HostSpec]:
    """Approved Azure pools from cfd/azure-capacity.yaml for `azure:auto` multi-region scheduling."""
    import yaml

    path = Path(__file__).resolve().parents[3] / "cfd" / "azure-capacity.yaml"
    if not path.is_file():
        return [HostSpec("azure", "eastus", AZURE_SIZE, False)]
    data = yaml.safe_load(path.read_text(encoding="utf-8")) or {}
    spot = bool((data.get("policy") or {}).get("spot", False))
    pools = []
    for row in data.get("pools") or []:
        region, size = row.get("region"), row.get("size")
        if region and size == AZURE_SIZE and int(row.get("approved_nodes", 1)) > 0:
            pools.append(HostSpec("azure", str(region), str(size), spot))
    return pools or [HostSpec("azure", "eastus", AZURE_SIZE, False)]


def parse_specs(spec: str) -> list[HostSpec]:
    """Parse an ordered, cyclic list of azure:region:size[:spot] hosts (or `azure:auto` for all approved pools)."""
    out = []
    for item in spec.split(","):
        token = item.strip()
        if token.lower() == "azure:auto":
            out.extend(_capacity_pools())
            continue
        m = re.fullmatch(r"azure:([a-z0-9]+):(Standard_[A-Za-z0-9_]+)(:spot)?", token)
        if not m:
            raise ValueError(f"invalid remote host {item!r}; expected azure:<region>:<vm size>[:spot] or azure:auto")
        out.append(HostSpec("azure", m[1], m[2], bool(m[3])))
    return out


def _command(argv: list[str], *, input: str | None = None, timeout: float = 1800) -> str:
    r = subprocess.run(argv, input=input, capture_output=True, text=True, timeout=timeout, check=False)
    if r.returncode:
        # Never include stdin: it can contain a registry password.
        raise RuntimeError(f"{shlex.join(argv)}: {r.stderr.strip() or r.stdout.strip()}")
    return r.stdout


CLI_CRASH = ("The command failed with an unexpected error", "_DeadlockError")  # the CLI's own failures, not Azure's answer


def _az(*args: str) -> dict | str:
    timeout = 7200 if args[:3] == ("sig", "image-version", "create") else 1800
    if args[:3] in (("storage", "blob", "generate-sas"), ("storage", "container", "show")):
        timeout = 45
    for attempt in range(3):
        try:
            out = _command(["az", *args, "--only-show-errors", "--output", "json"], timeout=timeout)
            break
        except RuntimeError as e:
            if attempt == 2 or not any(s in str(e) for s in CLI_CRASH):
                raise
            time.sleep(5 * (attempt + 1))
    try:
        value = json.loads(out)
    except json.JSONDecodeError:
        return out
    return value if isinstance(value, dict) else out


def _json(value: Any) -> Any:
    return json.loads(value) if isinstance(value, str) else value


def _home() -> Path:
    return Path(os.environ.get("OPENCAD_REMOTE_HOME", "~/.config/opencad/remote")).expanduser()


def _key() -> Path:
    with _SETUP_LOCK:
        home = _home()
        home.mkdir(parents=True, exist_ok=True, mode=0o700)
        key = home / "id_ed25519"
        if not key.exists():
            _command(["ssh-keygen", "-t", "ed25519", "-N", "", "-f", str(key)])
        if not key.with_suffix(".pub").exists():
            key.with_suffix(".pub").write_text(_command(["ssh-keygen", "-y", "-f", str(key)]))
        return key


def _ssh_args() -> list[str]:
    return ["ssh", "-i", str(_key()), "-o", "BatchMode=yes", "-o", "StrictHostKeyChecking=accept-new",
            "-o", f"UserKnownHostsFile={_home() / 'known_hosts'}", "-o", "ConnectTimeout=20",
            "-o", "ServerAliveInterval=30", "-o", "ServerAliveCountMax=3"]


def _ssh(host: str, command: str, *, input: str | None = None, timeout: float = 120) -> str:
    return _command([*_ssh_args(), f"{USER}@{host}", command], input=input, timeout=timeout)


def _artifact_transport(host: str, config: dict, *, timeout: float, limit: int) -> dict:
    command, payload = remote_artifacts.guest_command(config)
    return json.loads(remote_artifacts.bounded_command(
        [*_ssh_args(), f"{USER}@{host}", command], payload=payload, timeout=timeout, limit=limit,
    ))


def _rsync(host: str, local: Path, remote: str, *, pull: bool = False,
           include: tuple | list = (), exclude: tuple | list = (), timeout: float = 1800) -> None:
    argv = ["rsync", "-az", "--no-owner", "--no-group", "--prune-empty-dirs", "-e", shlex.join(_ssh_args())]
    # First match wins: an excluded output must never be re-included below.
    for pattern in exclude:
        argv += ["--exclude", pattern]
    if include:
        for pattern in ["*/", *include]:
            argv += ["--include", pattern]
        argv += ["--exclude", "*"]
    endpoints = [str(local.resolve()) + "/", f"{USER}@{host}:{remote}/"]
    command = argv + (endpoints[::-1] if pull else endpoints)
    for attempt in range(3):
        try:
            _command(command, timeout=timeout)
            return
        except (RuntimeError, OSError, subprocess.TimeoutExpired):
            if attempt == 2:
                raise
            time.sleep(5 * (attempt + 1))


@cache
def _public_ip() -> str:
    with urllib.request.urlopen("https://api.ipify.org", timeout=20) as response:
        return str(ipaddress.ip_address(response.read().decode().strip()))


@cache
def _prepare_region(region: str) -> dict:
    # Callers hold the setup lock, including across the cache miss; the region's lock file holds off other processes,
    # whose concurrent rule updates on the same NSG fail.
    _key()
    home = _home()
    home.mkdir(parents=True, exist_ok=True, mode=0o700)
    group, vnet, subnet, nsg = f"rg-opencad-{region}", "opencad-vnet", "solvers", "opencad-ssh"
    with open(home / f"region-{region}.lock", "w") as lock:
        fcntl.flock(lock, fcntl.LOCK_EX)
        _az("group", "create", "--name", group, "--location", region, "--tags", "opencad=network")
        _az("network", "vnet", "create", "-g", group, "-n", vnet, "--location", region,
            "--address-prefixes", "10.42.0.0/16", "--subnet-name", subnet, "--subnet-prefixes", "10.42.0.0/24")
        _az("network", "nsg", "create", "-g", group, "-n", nsg, "--location", region)
        ip = ipaddress.ip_address(_public_ip())
        _az("network", "nsg", "rule", "create", "-g", group, "--nsg-name", nsg, "-n", "ssh-controller",
            "--priority", "100", "--direction", "Inbound", "--access", "Allow", "--protocol", "Tcp",
            "--source-address-prefixes", f"{ip}/{ip.max_prefixlen}", "--destination-port-ranges", "22")
        _az("network", "nsg", "rule", "create", "-g", group, "--nsg-name", nsg, "-n", "ssh-deny-others",
            "--priority", "110", "--direction", "Inbound", "--access", "Deny", "--protocol", "Tcp",
            "--source-address-prefixes", "*", "--destination-port-ranges", "22")
    return {"group": group, "vnet": vnet, "subnet": subnet, "nsg": nsg}


@cache
def _skus(region: str) -> list[dict]:
    return _json(_az("vm", "list-skus", "--location", region, "--resource-type", "virtualMachines", "--all"))


def _cores(region: str, size: str) -> int:
    for sku in _skus(region):
        if sku["name"] == size:
            caps = {c["name"]: c["value"] for c in sku.get("capabilities", [])}
            return int(caps.get("vCPUsAvailable") or caps["vCPUs"])
    raise ValueError(f"Azure has no VM SKU {size!r} in {region}")


def _missing(exc: Exception) -> bool:
    return any(s in str(exc).lower() for s in ("resourcenotfound", "resourcegroupnotfound", "could not be found", "was not found"))


def _gallery_args() -> list[str]:
    return ["-g", GALLERY_GROUP, "--gallery-name", GALLERY, "--gallery-image-definition", GALLERY_IMAGE]


def _versions() -> list[dict]:
    try:
        return _json(_az("sig", "image-version", "list", *_gallery_args()))
    except RuntimeError as exc:
        if _missing(exc):
            return []
        raise


def _gallery_image(region: str) -> str:
    versions = sorted(_versions(), key=lambda v: tuple(int(n) for n in v["name"].split(".")), reverse=True)
    for version in versions:
        profile = version.get("publishingProfile", {})
        targets = {r["name"].lower().replace(" ", "") for r in profile.get("targetRegions", [])}
        if version.get("provisioningState") != "Succeeded" or profile.get("excludeFromLatest") or region not in targets:
            continue
        detail = _json(_az("sig", "image-version", "show", *_gallery_args(), "--gallery-image-version", version["name"],
                           "--expand", "ReplicationStatus"))
        states = detail.get("replicationStatus", {}).get("summary", [])
        if any(s["region"].lower().replace(" ", "") == region and s["state"] == "Completed" for s in states):
            return version["id"]
    return UBUNTU_IMAGE


def _cloud_init(*, install: bool, images: tuple[str, ...] = ()) -> str:
    commands = [f"usermod -aG docker {USER}", "systemctl enable --now docker",
                f"mkdir -p /data && chown {USER}:{USER} /data"]
    for image in images:
        if image.split("/", 1)[0].endswith(".azurecr.io"):
            # The builder supplies registry credentials over SSH stdin once Docker is ready.
            # Neither cloud-init nor the captured image contains those credentials.
            commands.append("while [ ! -f /run/opencad-registry-ready ]; do sleep 2; done")
        commands.append(shlex.join(["docker", "pull", image]))
    commands.append("touch /var/lib/cloud/instance/opencad-ready")
    return ("#cloud-config\n" + ("package_update: true\npackages: [docker.io, rsync, tmux, jq]\n" if install else "")
            + "runcmd:\n  - " + json.dumps(["bash", "-ec", "\n".join(commands)]) + "\n")


def _create_vm(spec: HostSpec, vm: str, image: str, network: dict, *, images: tuple[str, ...] = ()) -> dict:
    home = _home()
    home.mkdir(parents=True, exist_ok=True, mode=0o700)
    with tempfile.TemporaryDirectory(prefix="cloud-init-", dir=home) as directory:
        cloud = Path(directory) / "cloud-init.yaml"
        cloud.write_text(_cloud_init(install=image == UBUNTU_IMAGE, images=images))
        args = ["vm", "create", "-g", network["group"], "-n", vm, "--location", spec.region, "--size", spec.size,
                "--image", image, "--admin-username", USER, "--ssh-key-values", str(_key().with_suffix(".pub")),
                "--vnet-name", network["vnet"], "--subnet", network["subnet"], "--nsg", network["nsg"], "--nsg-rule", "NONE",
                "--os-disk-size-gb", "256", "--os-disk-name", f"{vm}-os", "--os-disk-delete-option", "Delete",
                "--nic-delete-option", "Delete", "--public-ip-address", f"{vm}-ip", "--public-ip-sku", "Standard",
                "--security-type", "Standard", "--custom-data", str(cloud), "--tags", "opencad=job", f"case={vm[8:-9]}"]
        if spec.spot:
            args += ["--priority", "Spot", "--eviction-policy", "Delete", "--max-price", "-1"]
        result = _json(_az(*args))
    # The CLI exposes NIC/disk delete options, but the IP option is on the NIC's ARM resource.
    nic = _json(_az("network", "nic", "show", "-g", network["group"], "-n", f"{vm}VMNic"))
    ip = {"id": nic["ipConfigurations"][0]["publicIPAddress"]["id"], "properties": {"deleteOption": "Delete"}}  # the reference carries only its id
    _az("resource", "update", "--ids", nic["id"], "--api-version", "2024-05-01", "--set",
        f"properties.ipConfigurations[0].properties.publicIPAddress={json.dumps(ip)}")
    return result


def _delete_vm(group: str, vm: str, *, force: bool = False) -> None:
    if not force and os.environ.get("OPENCAD_REMOTE_KEEP") == "1":
        return
    errors = []
    # Explicit residual cleanup also handles a create that failed before a VM existed.
    for args in (("vm", "delete", "-g", group, "-n", vm, "--yes"),
                 ("network", "nic", "delete", "-g", group, "-n", f"{vm}VMNic"),
                 ("network", "public-ip", "delete", "-g", group, "-n", f"{vm}-ip"),
                 ("disk", "delete", "-g", group, "-n", f"{vm}-os", "--yes")):
        try:
            _az(*args)
        except (RuntimeError, OSError, subprocess.SubprocessError) as exc:
            if not _missing(exc):
                errors.append(str(exc))
    if errors:
        raise RuntimeError("remote cleanup failed: " + "; ".join(errors))


def _enable_boot_diagnostics(group: str, vm: str) -> dict[str, Any]:
    """Send the VM's serial console to Azure-managed storage, so a crash or a restart leaves a console log to read before the
    teardown. `vm create` takes only a storage account for it, so the new VM is updated. Best effort: a job runs without it."""
    try:
        _az("vm", "boot-diagnostics", "enable", "-g", group, "-n", vm)
    except (RuntimeError, OSError, subprocess.SubprocessError) as exc:
        return {"enabled": False, "error": str(exc)[-300:]}
    return {"enabled": True, "storage": "managed"}


def _download_tail(url: str, *, limit: int = SERIAL_TAIL_BYTES, read_limit: int = 64 * 1024**2, timeout: float = 60) -> bytes:
    """The last `limit` bytes of a blob without its NUL padding (the console log is a page blob), reading at most `read_limit`."""
    if not url.startswith("https://"):
        raise ValueError("the boot diagnostics log URI is not https")
    tail, read = bytearray(), 0
    with urllib.request.urlopen(url, timeout=timeout) as response:  # an https SAS URI that Azure returned
        while read < read_limit:
            chunk = response.read(min(1024**2, read_limit - read))
            if not chunk:
                break
            read += len(chunk)
            tail += chunk.replace(b"\0", b"")
            del tail[:-limit]
    return bytes(tail)


def _snapshot_days() -> int:
    try:
        return max(0, int(os.environ.get("OPENCAD_REMOTE_SNAPSHOT_DAYS", FAILURE_SNAPSHOT_DAYS)))
    except ValueError:
        return FAILURE_SNAPSHOT_DAYS


def _unexplained(result: dict[str, Any], status: dict[str, Any]) -> str | None:
    """Why a submitted managed job failed without explaining itself: the watchdog stopped it (a stall, a lost container, a VM
    restart) or it ended without the runner's remote-done.json. None for a success, a cancellation, or a solver that exited and
    reported its code (its logs come back in the handback)."""
    if result.get("watchdog"):
        return str(result["watchdog"].get("reason") or "watchdog abort")
    if result.get("code") in (0, 130) or (status or {}).get("done"):
        return None
    return str(result.get("error") or f"remote job ended with code {result.get('code')} without remote-done.json")


def _failure_evidence(case: Path, group: str, vm: str, reason: str) -> dict[str, Any]:
    """Keep what deleting the VM would destroy when a managed job failed without explanation (`_unexplained`): the tail of its
    serial console (diagnostics/serial-<time>.log) and an incremental snapshot of its OS disk, tagged with the request, the VM,
    the reason and a delete-after date (`python -m opencad.sim.remote prune-snapshots` deletes expired ones). The VM itself is
    still deleted. Each part is best effort and reports its own error; neither may stop the teardown."""
    out: dict[str, Any] = {"reason": reason[:300]}
    try:
        uris = _az("vm", "boot-diagnostics", "get-boot-log-uris", "-g", group, "-n", vm)
        url = uris.get("serialConsoleLogBlobUri") if isinstance(uris, dict) else None
        if url:
            root = case / "diagnostics"
            root.mkdir(parents=True, exist_ok=True)
            path = root / f"serial-{int(time.time())}.log"
            path.write_bytes(_download_tail(url))
            out["serial_log"] = str(path)
        else:
            out["serial_error"] = "the VM has no boot diagnostics log"
    except Exception as exc:  # noqa: BLE001 -- evidence is best effort; the VM must still be deleted
        out["serial_error"] = str(exc)[-300:] or type(exc).__name__
    days = _snapshot_days()
    if not days:
        return out
    name = f"{vm}-os-failure"
    request = case.name.removeprefix("request-")
    delete_after = (datetime.now(UTC) + timedelta(days=days)).strftime("%Y-%m-%d")
    snapshot: dict[str, Any] = {"name": name, "group": group, "source_disk": f"{vm}-os", "request": request,
                                "delete_after": delete_after,
                                "cleanup": shlex.join(["az", "snapshot", "delete", "-g", group, "-n", name])}
    tags = ["opencad=failure-snapshot", f"request={request}", f"vm={vm}", f"delete-after={delete_after}",
            "reason=" + re.sub(r"[^\w .:,;()+=-]", " ", reason)[:200]]
    try:
        created = _az("snapshot", "create", "-g", group, "-n", name, "--source", f"{vm}-os", "--incremental", "true",
                      "--tags", *tags)
        snapshot["id"] = created.get("id") if isinstance(created, dict) else None
    except Exception as exc:  # noqa: BLE001 -- evidence is best effort; the VM must still be deleted
        snapshot["error"] = str(exc)[-300:] or type(exc).__name__
    out["snapshot"] = snapshot
    return out


class _Cancelled(Exception):
    pass


def _pause(cancel: threading.Event, seconds: float) -> None:
    if cancel.wait(max(0, seconds)):
        raise _Cancelled("remote jobs cancelled")


def _wait_for(host: str, cancel: threading.Event, command: str) -> None:
    deadline = time.monotonic() + 1200
    while True:
        _pause(cancel, 0)
        try:
            _ssh(host, command, timeout=60)
            return
        except (RuntimeError, OSError, subprocess.TimeoutExpired):
            if time.monotonic() >= deadline:
                raise
            _pause(cancel, 10)


def _ready(host: str, cancel: threading.Event) -> None:
    _wait_for(host, cancel, "cloud-init status --wait >/dev/null && sudo docker info >/dev/null")


def _registry_login(host: str, image: str) -> None:
    registry = image.split("/", 1)[0]
    if not registry.endswith(".azurecr.io"):
        return
    credentials = _json(_az("acr", "credential", "show", "--name", registry.split(".", 1)[0]))
    _ssh(host, shlex.join(["sudo", "docker", "login", registry, "--username", credentials["username"], "--password-stdin"]),
         input=credentials["passwords"][0]["value"] + "\n")


# Executed by systemd on the VM; the local orchestrator never detaches.
_RUNNER = '''import json, pathlib, subprocess, time
c = json.loads(CONFIG)
d = pathlib.Path(c["directory"])
def marker(name, value):
    p = d / (name + ".tmp")
    p.write_text(json.dumps(value))
    p.replace(d / name)
def started_container():
    """Whether the job's container exists already: a restarted runner (needrestart, a host event) waits on it, never starts
    a second under the same name."""
    try:
        return subprocess.run(["docker", "inspect", "--format", "{{.State.Status}}", c["name"]], capture_output=True,
                              text=True, timeout=60).returncode == 0
    except Exception:
        return False
start = d / "remote-start.json"
started = json.loads(start.read_text())["started"] if start.exists() else time.time()
if not start.exists():
    marker("remote-start.json", {"started": started})
code = 2
with (d / "log.container").open("a") as log:
    try:
        if not started_container():
            subprocess.run(c["command"], check=True, stdout=log, stderr=subprocess.STDOUT, timeout=c["timeout"])
        remaining = max(0.001, c["timeout"] - (time.time() - started))
        waited = subprocess.run(["docker", "wait", c["name"]], capture_output=True, text=True,
                                check=True, timeout=remaining)
        code = int(waited.stdout.strip())
    except subprocess.TimeoutExpired:
        code = 124
        try:
            subprocess.run(["docker", "kill", c["name"]], stdout=log, stderr=subprocess.STDOUT, timeout=60)
        except Exception as exc:
            log.write(str(exc) + "\\n")
    except subprocess.CalledProcessError as exc:
        code = exc.returncode
        log.write(str(exc) + "\\n")
    except Exception as exc:
        log.write(str(exc) + "\\n")
    finally:
        ended = time.time()
        seconds = round(ended - started, 1)
        if code != 124:
            try:
                oom = subprocess.run(["docker", "inspect", "--format", "{{.State.OOMKilled}}", c["name"]],
                                     capture_output=True, text=True, check=True, timeout=30).stdout.strip()
                if oom == "true":
                    code = 137
            except Exception as exc:
                log.write(str(exc) + "\\n")
        for command in (["docker", "logs", c["name"]], ["chown", "-R", "azureuser:azureuser", str(d)]):
            try:
                subprocess.run(command, stdout=log, stderr=subprocess.STDOUT, timeout=120)
            except Exception as exc:
                log.write(str(exc) + "\\n")
        marker("remote-done.json", {"code": code, "seconds": seconds, "started": started, "ended": ended})
'''

# A fresh VM runs unattended-upgrades 30 to 60 min after boot and needrestart then restarts the units whose libraries
# changed, the job runner's among them; nothing on a job VM upgrades or restarts until it is deleted.
QUIET = ("sudo systemctl stop apt-daily.timer apt-daily-upgrade.timer unattended-upgrades.service; "
         "sudo systemctl mask apt-daily.timer apt-daily-upgrade.timer apt-daily.service apt-daily-upgrade.service "
         "unattended-upgrades.service >/dev/null 2>&1; sudo mkdir -p /etc/needrestart/conf.d && "
         "echo \"\\$nrconf{restart} = 'l';\" | sudo tee /etc/needrestart/conf.d/90-opencad.conf >/dev/null")

_POLL = '''import csv, decimal, json, pathlib, re, subprocess, time
d = pathlib.Path(DIRECTORY)
marker = d / "remote-done.json"
container_name = d.name

def newest(paths):
    found = [p for p in paths if p.is_file()]
    return max(found, key=lambda p: p.stat().st_mtime) if found else None

def info(path):
    if path is None:
        return {}
    stat = path.stat()
    return {"path": path.relative_to(d).as_posix(), "size": stat.st_size, "mtime": stat.st_mtime}

def tail(path, size=16384):
    if path is None:
        return ""
    with path.open("rb") as f:
        f.seek(max(0, path.stat().st_size - size))
        return f.read().decode(errors="replace")

def command(args):
    try:
        result = subprocess.run(args, capture_output=True, text=True, timeout=10, check=False)
        return result.stdout.strip() if result.returncode == 0 else ""
    except Exception:
        return ""

progress_file = d / "progress.json"
progress_data = {}
if progress_file.is_file():
    try:
        progress_data = json.loads(progress_file.read_text())
    except (OSError, json.JSONDecodeError):
        pass
logs = sorted((p for p in d.rglob("log.*") if p.is_file()), key=lambda p: p.stat().st_mtime)
line = "waiting for solver output"
if logs:
    lines = tail(logs[-1], 4096).splitlines()
    line = lines[-1] if lines else "(empty log)"
hist = newest(d.rglob("history.csv"))
iteration = None
history_rows = 0
metrics = {}
if hist:
    try:
        with hist.open() as fh:
            header = [x.strip().strip('"') for x in next(csv.reader(fh))]
    except (OSError, StopIteration):
        header = []
    rows = list(csv.reader(tail(hist).splitlines()))
    valid = [r for r in rows if r and all(x.strip() for x in r)]
    # SU2 counts a steady single zone in Inner_Iter and a multizone run in Outer_Iter, the other staying 0, as Time_Iter (the
    # first column) does in a steady run
    columns = [header.index(name) for name in ("Inner_Iter", "Outer_Iter") if name in header] or [0]
    last_row = None
    for row in reversed(valid):
        try:
            iteration = max(float(row[k].strip().strip('"')) for k in columns)
            history_rows = int(iteration)
            last_row = row
            break
        except (ValueError, TypeError, IndexError):
            pass
    if last_row is not None and len(last_row) == len(header):
        for name, raw_value in zip(header, last_row):
            if len(metrics) >= 16:
                break
            if re.search(r"(rms|massflow|pressureratio|temperatureratio|efficiency)", name, re.I):
                try:
                    metrics[name] = float(raw_value)
                except ValueError:
                    pass
search_file = newest(d.rglob("search.json"))
search = {}
if search_file:
    try:
        value = json.loads(search_file.read_text())
        search = {"path": search_file.relative_to(d).as_posix(), "steps": len(value.get("steps") or []),
                  "stall_pressure": value.get("stall_pressure")}
    except (OSError, json.JSONDecodeError):
        pass
restarts = sorted((p for p in d.rglob("restart*.dat") if p.is_file()), key=lambda p: p.stat().st_mtime)
restart = restarts[-1] if restarts else None
times = []
for p in d.iterdir():
    if p.is_dir():
        try:
            n = decimal.Decimal(p.name)
            if n.is_finite():
                times.append((n, p.name))
        except decimal.InvalidOperation:
            pass
state = {}
top = ""
if (d / "remote-start.json").exists():
    raw = command(["sudo", "docker", "inspect", "--format", "{{json .State}}", container_name])
    if raw:
        try:
            value = json.loads(raw)
            state = {"status": value.get("Status"), "running": value.get("Running"), "pid": value.get("Pid"),
                     "oom_killed": value.get("OOMKilled"), "started_at": value.get("StartedAt"),
                     "finished_at": value.get("FinishedAt"), "exit_code": value.get("ExitCode"), "error": value.get("Error")}
        except json.JSONDecodeError:
            pass
    raw = command(["sudo", "docker", "stats", "--no-stream", "--format", "{{json .}}", container_name])
    if raw:
        try:
            value = json.loads(raw.splitlines()[-1])
            state.update(cpu=value.get("CPUPerc"), memory=value.get("MemUsage"), pids=value.get("PIDs"),
                         block_io=value.get("BlockIO"), net_io=value.get("NetIO"))
        except json.JSONDecodeError:
            pass
    top = command(["sudo", "docker", "top", container_name, "-eo", "comm"])
ranks = sum(1 for row in top.splitlines() if "SU2_CFD" in row)
phase = progress_data.get("phase")
log_text = tail(logs[-1]) if logs else ""
if not phase and (iteration is not None or "Begin Solver" in log_text or any("simpleFoam" in p.name for p in logs[-2:])):
    phase = "solver"
elif not phase and logs:
    phase = "mesh" if any(x in logs[-1].name for x in ("surfaceFeatureEdges", "cartesianMesh", "checkMesh")) else "preprocess"
files = {"log": info(logs[-1] if logs else None), "history": info(hist), "restart": info(restart),
         "progress": info(progress_file if progress_file.is_file() else None)}
# host facts: the boot time tells a VM restart from a container exit (a crash leaves the case files unflushed), and the free
# disk and memory tell an exhausted host from a failed solver
host = {}
try:
    host["boot_time"] = next(float(row.split()[1]) for row in open("/proc/stat") if row.startswith("btime "))
except (OSError, StopIteration, ValueError, IndexError):
    pass
try:
    import os
    fs = os.statvfs(d)
    host["disk_free_gb"] = round(fs.f_bavail * fs.f_frsize / 2**30, 2)
    host["disk_total_gb"] = round(fs.f_blocks * fs.f_frsize / 2**30, 2)
except OSError:
    pass
try:
    host["mem_available_gb"] = round(next(int(row.split()[1]) for row in open("/proc/meminfo")
                                          if row.startswith("MemAvailable:")) / 2**20, 2)
except (OSError, StopIteration, ValueError, IndexError):
    pass
print(json.dumps({"done": json.loads(marker.read_text()) if marker.exists() else None,
                  "progress": line, "latest": max(times)[1] if times else None, "phase": phase,
                  "case": progress_data.get("case"), "config": progress_data.get("config"),
                  "attempt": progress_data.get("attempt"), "iteration": iteration, "history_rows": history_rows,
                  "total_iterations": progress_data.get("total_iterations"), "metrics": metrics,
                  "search": search, "files": files, "checkpoints": [p.relative_to(d).as_posix() for p in restarts[-8:]],
                  "container": state, "host": host, "ranks": ranks, "observed_at": time.time()}))
'''


def _poll(host: str, directory: str) -> dict:
    script = _POLL.replace("DIRECTORY", repr(directory))
    return json.loads(_ssh(host, shlex.join(["python3", "-c", script]), timeout=30))


def _poll_compact(host: str, directory: str) -> dict:
    command = shlex.join(["python3", "-c", _POLL.replace("DIRECTORY", repr(directory))])
    return json.loads(remote_artifacts.bounded_command(
        [*_ssh_args(), f"{USER}@{host}", command], timeout=30, limit=64 * 1024,
    ))


def _stop_compact(host: str, unit: str, container: str) -> None:
    # Stop the launcher first so it cannot create a new writer during the capture.
    _ssh(host, shlex.join(["sudo", "systemctl", "stop", unit]) + "; "
         + shlex.join(["sudo", "docker", "kill", container]) + " >/dev/null 2>&1 || "
         + shlex.join(["sudo", "docker", "inspect", "--format", "{{.State.Running}}", container])
         + " 2>/dev/null | (read -r running; test \"$running\" != true)", timeout=60)


def _diagnostics(host: str, directory: str, container: str, unit: str, snapshot: dict[str, Any]) -> dict[str, Any]:
    """Best-effort facts captured before a watchdog kills a container."""

    commands = {
        "docker_inspect": ["sudo", "docker", "inspect", container],
        "docker_stats": ["sudo", "docker", "stats", "--no-stream", container],
        "docker_top": ["sudo", "docker", "top", container, "-eo", "pid,ppid,pcpu,pmem,rss,etime,comm,args"],
        "systemd": ["sudo", "systemctl", "show", unit, "--no-pager"],
    }
    out: dict[str, Any] = {"snapshot": snapshot, "captured_at": time.time()}
    for name, argv in commands.items():
        try:
            out[name] = _ssh(host, shlex.join(argv), timeout=30)[-100_000:]
        except (RuntimeError, OSError, subprocess.SubprocessError) as exc:
            out[name] = {"error": str(exc)[-1000:]}
    return out


_COMPACT_DIAGNOSTICS = r"""
echo "== uptime -s"; uptime -s
echo "== boots"; journalctl --list-boots --no-pager 2>&1 | tail -4
echo "== kernel log, previous boot (tail)"; sudo journalctl -k -b -1 --no-pager 2>&1 | tail -120
echo "== kernel log, this boot (tail)"; sudo journalctl -k -b 0 --no-pager 2>&1 | tail -40
echo "== last reboot"; last -x reboot shutdown 2>&1 | head -6
echo "== df"; df -h / DIRECTORY 2>&1
echo "== du"; sudo du -sh DIRECTORY 2>&1
echo "== free"; free -g
echo "== container"; sudo docker inspect --format '{{json .State}}' CONTAINER 2>&1
echo "== unit"; sudo systemctl status UNIT --no-pager 2>&1 | tail -20
"""


def _diagnostics_compact(host: str, directory: str, container: str, unit: str, snapshot: dict[str, Any]) -> dict[str, Any]:
    """Bounded text facts from a managed (compact) VM before it is deleted: boots, the kernel log of the previous boot, free disk
    and memory, the container's state. A few kilobytes, never case files; a VM that does not answer gives an error entry."""
    script = (_COMPACT_DIAGNOSTICS.replace("DIRECTORY", shlex.quote(directory)).replace("CONTAINER", shlex.quote(container))
              .replace("UNIT", shlex.quote(unit)))
    out: dict[str, Any] = {"snapshot": snapshot, "captured_at": time.time()}
    try:
        out["facts"] = remote_artifacts.bounded_command(
            [*_ssh_args(), f"{USER}@{host}", "bash -s"], payload=script.encode(), timeout=90, limit=256 * 1024,
        ).decode(errors="replace")
    except (RuntimeError, OSError, subprocess.SubprocessError, TimeoutError, ValueError) as exc:
        out["error"] = str(exc)[-1000:]
    return out


def _save_diagnostics(case: Path, data: dict[str, Any]) -> Path:
    root = case / "diagnostics"
    root.mkdir(parents=True, exist_ok=True)
    path = root / f"watchdog-{int(time.time())}.json"
    path.write_text(json.dumps(data, indent=2, default=str) + "\n", encoding="utf-8")
    return path


def _pull_diagnostics(host: str, case: Path, directory: str, snapshot: dict[str, Any]) -> None:
    include = ["progress.json", "remote-*.json", "log.*", "*/log.su2*", "*/history.csv", "*/search.json", "*/done.json",
               "*/failed-attempt-*/*"]
    include += list(snapshot.get("checkpoints") or [])
    _rsync(host, case, directory, pull=True, include=include, exclude=["processor*", ".failed-attempt-*"], timeout=300)


def _name(case: str) -> str:
    return re.sub(r"[^a-zA-Z0-9_.-]", "-", case).strip(".-")[:40] or "case"


def _run_job(job: dict, spec: HostSpec, cancel: threading.Event) -> dict:
    started = time.monotonic()
    case = Path(job["case_dir"])
    log = Path(job["log"])
    image = job["image"]
    host_info = {"provider": spec.provider, "region": spec.region, "size": spec.size,
                 "vm": None, "image": None, "provision_s": 0.0, "wall_s": 0.0}
    result = {"code": 2, "runtime": "remote", "image": image, "digest": None, "seconds": 0.0,
              "log": str(log), "command": "", "host": host_info}
    vm = None
    network = None
    provisioned = False
    host: str | None = None
    monitor: JobMonitor | None = None
    status: dict[str, Any] = {}
    watchdog_reason: str | None = None
    compact = None
    compact_enrolled = False
    submitted = False
    directory = None
    restores = {}
    work_mount = "/case"
    try:
        timeout = float(job["timeout"])
        if not math.isfinite(timeout) or timeout <= 0:
            raise ValueError("remote timeout must be finite and positive")
        if job.get("cpus") not in (None, AZURE_CORES, str(AZURE_CORES)):
            raise ValueError(f"Azure jobs require the full {AZURE_CORES}-core allocation")
        if not case.is_dir():
            raise ValueError(f"case directory does not exist: {case}")
        if "compact_handback" in job:
            compact = remote_artifacts.configuration(job["compact_handback"])
            if os.environ.get("OPENCAD_REMOTE_KEEP") == "1":
                raise ValueError("Managed Azure jobs require VM teardown; unset OPENCAD_REMOTE_KEEP")
            if any(os.path.lexists(case / name) for name in (remote_artifacts.MANIFEST, remote_artifacts.RECEIPTS)):
                raise ValueError("Managed Azure jobs require a fresh handback directory")
            if "work_mount" in job:
                if job["work_mount"] != "/opencad-job":
                    raise ValueError("Managed Azure work_mount must be /opencad-job")
                work_mount = job["work_mount"]
            compact_enrolled = True
        elif "work_mount" in job:
            raise ValueError("A separate Azure work_mount requires compact handback")
        monitor = JobMonitor(
            case,
            case.name,
            policy=WatchdogPolicy.from_job(job),
            metadata={**(job.get("monitor") or {}), "region": spec.region, "size": spec.size},
        )
        monitor.event("provision", progress=f"preparing {spec.region} {spec.size}")
        log.parent.mkdir(parents=True, exist_ok=True)
        _pause(cancel, 0)
        if compact is not None:
            remote_artifacts.preflight(_az, compact)
        with _SETUP_LOCK:
            network = _prepare_region(spec.region)
            cores = _cores(spec.region, spec.size)
            if cores != AZURE_CORES:
                raise ValueError(f"Azure reports {cores} usable cores for {spec.size} in {spec.region}; expected {AZURE_CORES}")
            host_info["image"] = _gallery_image(spec.region)
        host_info["cores"] = cores
        for attempt in range(2):
            _pause(cancel, 0)
            vm = f"opencad-{_name(case.name)}-{uuid.uuid4().hex[:8]}"
            host_info["vm"] = vm
            try:
                created = _create_vm(spec, vm, host_info["image"], network)
                host = str(ipaddress.ip_address(created["publicIpAddress"]))
                host_info["boot_diagnostics"] = _enable_boot_diagnostics(network["group"], vm)
                monitor.event("boot", progress=f"{vm} at {host}")
                _ready(host, cancel)
                break
            except _Cancelled:
                raise
            except Exception as exc:
                definitive = any(token in str(exc).lower() for token in ("quotaexceeded", "authorizationfailed", "invalidsubscription"))
                if attempt or definitive:
                    raise
                if compact is None:
                    _delete_vm(network["group"], vm)
                else:
                    _delete_vm(network["group"], vm, force=True)
                vm = None
        host_info["provision_s"] = round(time.monotonic() - started, 1)
        provisioned = True
        _pause(cancel, 0)
        _ssh(host, QUIET)
        monitor.event("image", progress=f"pulling {image}")
        _registry_login(host, image)
        _ssh(host, shlex.join(["sudo", "docker", "pull", image]), timeout=1800)
        inspected = json.loads(_ssh(host, shlex.join(["sudo", "docker", "image", "inspect", "--format", "{{json .}}", image])))
        digests = inspected.get("RepoDigests") or []
        if "@sha256:" in image:
            requested = image.rsplit("@", 1)[1]
            result["digest"] = next((ref for ref in digests if ref.rsplit("@", 1)[-1] == requested), None)
            if not result["digest"]:
                raise ValueError(f"pulled image lacks the requested digest {requested}")
        else:
            result["digest"] = digests[0] if digests else inspected["Id"]
        guard = ["/bin/sh", "-c", _AZURE_JOB_GUARD, "opencad-azure-job", str(AZURE_CORES)]
        nonce = uuid.uuid4().hex
        tag = "OPENCAD_AZURE_CPU_PROBE "
        probe = ["sudo", "docker", "run", "--rm", result["digest"], *guard,
                 "printf", f"\\n{tag}%s %s\\n", nonce, str(AZURE_CORES)]
        try:
            output = _ssh(host, shlex.join(probe), timeout=60)
        except RuntimeError as exc:
            mismatch = re.search(r"usable CPUs after the image entrypoint \(nproc=(\d+), affinity=\d+\)\s*$", str(exc))
            if mismatch:
                host_info["container_cores"] = int(mismatch.group(1))
            raise
        # The guard emits this complete line only via its final exec. Entrypoint banners may surround it.
        records = [line for line in output.splitlines() if line.startswith(tag)]
        if records != [f"{tag}{nonce} {AZURE_CORES}"]:
            raise ValueError(f"solver image did not confirm its {AZURE_CORES} usable cores")
        host_info["container_cores"] = AZURE_CORES
        _pause(cancel, 0)
        directory = f"/data/{_name(case.name)}"
        monitor.event("upload", progress=f"uploading to {directory}")
        _ssh(host, f"sudo mkdir -p {shlex.quote(directory)} && sudo chown {USER}:{USER} {shlex.quote(directory)}")
        upload_exclude = ["log.*", "*.log", "remote-*.json", "remote.json", "remote-run.py", "monitor*.json*", "diagnostics"]
        upload_exclude.extend(job.get("upload_exclude", ()))
        if compact is not None:
            upload_exclude.extend([remote_artifacts.MANIFEST, remote_artifacts.RECEIPTS])
            upload_exclude.extend(f"/{row['name']}" for row in compact["restore"])
        if not job.get("upload_processors"):
            upload_exclude.append("processor*")
        _rsync(host, case, directory, exclude=upload_exclude)
        if compact is not None and compact["restore"]:
            _pause(cancel, 0)
            restores = remote_artifacts.restore(lambda request, **limits: _artifact_transport(host, request, **limits),
                                                _az, directory, compact)
        cmd = ["docker", "run", "-d", "--name", _name(case.name)]
        if job.get("memory"):
            cmd += ["-m", job["memory"]]
        # mpirun opens pipes per local rank; Docker's default 1024 descriptors stop it near 300 ranks (an HBv5 node has 368)
        cmd += ["--shm-size", "16g", "--ulimit", "nofile=1048576:1048576", "-v", f"{directory}:{work_mount}", "-w", work_mount,
                result["digest"], *guard, *job["argv"]]
        result["command"] = shlex.join(cmd)
        config = {"directory": directory, "name": _name(case.name), "command": cmd, "timeout": timeout}
        script = _RUNNER.replace("CONFIG", repr(json.dumps(config)))
        script_path = f"{directory}/remote-run.py"
        _pause(cancel, 0)
        submitted = True
        _ssh(host, f"cat > {shlex.quote(script_path)} && " + shlex.join(
            ["sudo", "systemd-run", "--quiet", "--collect", "--unit", vm, "/usr/bin/python3", script_path]), input=script)
        monitor.event("startup", progress="container submitted", container={"status": "created"})
        # The VM enforces the solver timeout; leave time for its bounded finalizers and one last poll.
        deadline = time.monotonic() + timeout + FINALIZE_SECONDS + POLL_SECONDS
        while True:
            _pause(cancel, 0)
            try:
                status = (_poll if compact is None else _poll_compact)(host, directory)
                decision = monitor.observe(status)
                print(f"remote {case.name} [{vm}]: {summary(status, decision)}", flush=True)
                if status.get("done"):
                    result.update({k: status["done"][k] for k in ("code", "seconds")})
                    if watchdog_reason:
                        result.update(code=124, error=watchdog_reason, watchdog={"reason": watchdog_reason})
                    break
                if decision.state == "abort" and watchdog_reason is None:
                    watchdog_reason = f"watchdog: {decision.reason}"
                    # set before any SSH: a rebooted VM has no container to kill and never writes remote-done.json
                    deadline = min(deadline, time.monotonic() + FINALIZE_SECONDS)
                    if compact is not None:
                        result["diagnostics"] = str(_save_diagnostics(
                            case, _diagnostics_compact(host, directory, _name(case.name), vm, status)))
                    if compact is None:
                        diagnostic = _diagnostics(host, directory, _name(case.name), vm, status)
                        path = _save_diagnostics(case, diagnostic)
                        result["diagnostics"] = str(path)
                        try:
                            _pull_diagnostics(host, case, directory, status)
                        except (RuntimeError, OSError, subprocess.SubprocessError) as exc:
                            diagnostic["pull_error"] = str(exc)
                            path.write_text(json.dumps(diagnostic, indent=2, default=str) + "\n", encoding="utf-8")
                    try:
                        _ssh(host, shlex.join(["sudo", "docker", "kill", _name(case.name)]), timeout=60)
                    except (RuntimeError, OSError, subprocess.SubprocessError) as exc:
                        if compact is None:
                            diagnostic["kill_error"] = str(exc).splitlines()[-1][:300] if str(exc) else type(exc).__name__
                            path.write_text(json.dumps(diagnostic, indent=2, default=str) + "\n", encoding="utf-8")
            except (RuntimeError, OSError, subprocess.TimeoutExpired, ValueError) as exc:
                reason = str(exc).splitlines()[-1][:300]
                print(f"remote {case.name} [{vm}]: SSH retry ({reason})", flush=True)
            if time.monotonic() >= deadline:
                result.update(code=124, seconds=timeout)
                if watchdog_reason:
                    result.update(error=watchdog_reason, watchdog={"reason": watchdog_reason})
                else:
                    _ssh(host, shlex.join(["sudo", "docker", "kill", _name(case.name)]))
                status = {"latest": None}
                break
            _pause(cancel, min(POLL_SECONDS, max(0, deadline - time.monotonic())))
        if compact is None:
            include = list(job.get("pull") or DEFAULT_PULL)
            if not job.get("pull") and status.get("latest"):
                include.append(f"/{status['latest']}/***")
            _rsync(host, case, directory, pull=True, include=include, exclude=job.get("exclude") or DEFAULT_EXCLUDE)
            log.write_text(_ssh(host, shlex.join(["sudo", "docker", "logs", _name(case.name)]) + " 2>&1"), encoding="utf-8")
    except _Cancelled as exc:
        if compact is None and provisioned and host and vm:
            try:
                status = status or _poll(host, f"/data/{_name(case.name)}")
                diagnostic = _diagnostics(host, f"/data/{_name(case.name)}", _name(case.name), vm, status)
                result["diagnostics"] = str(_save_diagnostics(case, diagnostic))
                _pull_diagnostics(host, case, f"/data/{_name(case.name)}", status)
            except (RuntimeError, OSError, subprocess.SubprocessError, json.JSONDecodeError) as diagnostic_error:
                result["diagnostic_error"] = str(diagnostic_error)
        result.update(code=130, error=str(exc))
    except KeyboardInterrupt:
        result.update(code=130, error="remote job interrupted")
        raise
    except Exception as exc:  # noqa: BLE001 -- each job reports failures without aborting the other jobs
        if result["code"] not in (124, 137):
            result["code"] = 2
        result["error"] = str(exc)
    finally:
        if not provisioned:
            host_info["provision_s"] = round(time.monotonic() - started, 1)
        try:
            if compact is not None and submitted and host and directory and vm:
                code = result["code"]
                done = status.get("done") or {}
                outcome = "cancelled" if code == 130 else "success" if code == 0 else "failed"
                try:
                    if not done:
                        _stop_compact(host, vm, _name(case.name))
                    handback = remote_artifacts.collect(
                        lambda request, **limits: _artifact_transport(host, request, **limits), _az, directory, case, compact,
                        native_exit=done.get("code"), outcome=outcome, restores=restores,
                    )
                    result["compact_handback"] = handback
                    if code == 0 and handback["status"] != "complete":
                        result.update(code=2, error="Named Azure handback is incomplete")
                except (RuntimeError, OSError, subprocess.SubprocessError, ValueError) as exc:
                    result["compact_handback"] = {"schema": 1, "status": "unavailable", "outcome": outcome,
                                                  "native_exit": done.get("code"), "restored": restores}
                    if code == 0:
                        result.update(code=2, error=f"Compact Azure handback failed: {type(exc).__name__}")
            if compact_enrolled and not (case / remote_artifacts.MANIFEST).exists():
                handback = result.setdefault("compact_handback", {
                    "schema": 1, "status": "unavailable", "outcome": "cancelled" if result["code"] == 130 else "failed",
                    "native_exit": None, "restored": restores,
                })
                try:
                    remote_artifacts.publish_manifest(case, handback)
                except OSError:
                    pass  # remote.json carries the unavailable result when it can be written
            reason = _unexplained(result, status) if compact is not None and submitted and vm and network else None
            if reason:
                print(f"remote {case.name} [{vm}]: unexplained failure; keeping its serial console and an OS-disk snapshot",
                      flush=True)
                result["failure_evidence"] = _failure_evidence(case, network["group"], vm, reason)
            if monitor is not None:
                monitor.close(status or {"phase": "complete", "done": {"code": result["code"]}, "progress": result.get("error") or "finished"})
        finally:
            if vm and network:
                try:
                    if compact is None:
                        _delete_vm(network["group"], vm)
                    else:
                        _delete_vm(network["group"], vm, force=True)
                except (RuntimeError, OSError, subprocess.SubprocessError) as exc:
                    result["cleanup_error"] = str(exc)
                    if result["code"] == 0:
                        result["code"] = 2
        host_info["wall_s"] = round(time.monotonic() - started, 1)
        try:
            if result.get("error"):
                log.parent.mkdir(parents=True, exist_ok=True)
                with log.open("a", encoding="utf-8") as stream:
                    stream.write(result["error"] + "\n")
            if case.is_dir():
                metadata = {"spec": str(spec), "size": spec.size, "region": spec.region, "vm": host_info["vm"],
                            "image": image, "digest": result["digest"], "provision_s": host_info["provision_s"],
                            "wall_s": host_info["wall_s"], "code": result["code"],
                            **{k: host_info[k] for k in ("cores", "container_cores", "boot_diagnostics") if k in host_info}}
                for key in ("error", "cleanup_error", "diagnostics", "diagnostic_error", "watchdog", "failure_evidence",
                            "compact_handback"):
                    if key in result:
                        metadata[key] = result[key]
                (case / "remote.json").write_text(json.dumps(metadata, indent=2) + "\n", encoding="utf-8")
        except OSError as exc:
            if result["code"] == 0:
                result["code"] = 2
            result["error"] = f"{result.get('error', '')} Could not save remote provenance: {exc}".strip()
    return result


def _interrupt(signum: int, frame: Any) -> None:
    raise KeyboardInterrupt(f"signal {signum}")


def _capacity(spec: HostSpec) -> int:
    """How many VMs of the spec's size its region's vCPU quotas leave room for now: the size's family and the regional total, or
    the low-priority total for spot; at least one, and at most OPENCAD_REMOTE_MAX_VMS when set. One when the quotas cannot be
    read."""
    try:
        cores = _cores(spec.region, spec.size)
        family = next((s.get("family") for s in _skus(spec.region) if s.get("name") == spec.size), None)
        usage = {u["name"]["value"]: u for u in _json(_az("vm", "list-usage", "--location", spec.region)) or []}
        names = ["lowPriorityCores"] if spec.spot else [n for n in (family, "cores") if n]
        free = [int(usage[n]["limit"]) - int(usage[n]["currentValue"]) for n in names if n in usage]
        n = max(1, min(free) // cores) if free else 1
    except (RuntimeError, OSError, subprocess.SubprocessError, ValueError, KeyError, TypeError) as exc:
        print(f"remote: {spec}: quota unread ({str(exc)[-200:]}); one VM at a time", flush=True)
        n = 1
    cap = os.environ.get("OPENCAD_REMOTE_MAX_VMS")
    return max(1, min(n, int(cap))) if cap else n


def run_many(jobs: list[dict], spec: str, *, abort_on_failure: bool = False,
             should_abort: Any = None, abort_file: str | Path | None = None) -> list[dict]:
    """Run jobs concurrently on cyclic host specs, returning runtime.run-shaped results in input order. A spec with more than one
    job runs at most as many at once as its vCPU quotas allow (_capacity), the rest waiting for a VM to be deleted. A SIGTERM
    while they run cancels them like an interrupt, so every job thread still deletes its VM before the process exits.
    When `abort_on_failure`, `should_abort(outcome) -> reason`, or `abort_file` / `OPENCAD_ABORT_FILE` fires, `cancel` is set
    immediately so every running sibling VM terminates, archives compact diagnostics, and deletes itself cleanly."""
    from concurrent.futures import FIRST_COMPLETED, wait

    specs = parse_specs(spec)
    if not jobs:
        return []
    assigned = [specs[i % len(specs)] for i in range(len(jobs))]
    gates = {}
    for s in dict.fromkeys(assigned):
        count = assigned.count(s)
        cap = _capacity(s) if count > 1 else 1
        if cap < count:
            print(f"remote: {count} jobs on {s}, {cap} at a time (vCPU quota)", flush=True)
        gates[s] = threading.BoundedSemaphore(cap)
    cancel = threading.Event()
    abort_reasons: list[str] = []
    abort_lock = threading.Lock()
    raw_abort = abort_file if abort_file is not None else os.environ.get("OPENCAD_ABORT_FILE", "").strip()
    abort_path = Path(raw_abort) if raw_abort else None

    def trigger_abort(reason: str) -> None:
        with abort_lock:
            first = not cancel.is_set()
            abort_reasons.append(reason)
            cancel.set()
        if first:
            print(f"remote: ABORTING SWEEP ({reason}); cancelling all remaining Azure VMs", flush=True)

    def gated(job: dict, s: HostSpec) -> dict:
        cancelled = {"code": 130, "runtime": "remote", "image": job.get("image"), "digest": None, "seconds": 0.0, "log": str(job.get("log")),
                     "command": "", "error": "remote jobs cancelled before a VM was free",
                     "host": {"provider": s.provider, "region": s.region, "size": s.size, "vm": None}}
        while not gates[s].acquire(timeout=1.0):
            if cancel.is_set():
                return cancelled
        try:
            if cancel.is_set():
                return cancelled
            res = _run_job(job, s, cancel)
        finally:
            gates[s].release()
        if not cancel.is_set():
            reason = should_abort(res) if callable(should_abort) else None
            if not reason and abort_on_failure and res.get("code") not in (0, 130):
                reason = res.get("error") or f"remote job exited {res.get('code')}"
            if reason:
                trigger_abort(str(reason))
        return res

    previous = signal.signal(signal.SIGTERM, _interrupt) if threading.current_thread() is threading.main_thread() else None
    pool = ThreadPoolExecutor(max_workers=len(jobs), thread_name_prefix="opencad-remote")
    try:
        futures = [pool.submit(gated, job, s) for job, s in zip(jobs, assigned)]
        pending = set(futures)
        while pending:
            if abort_path is not None and not cancel.is_set() and abort_path.exists():
                trigger_abort(f"abort file present: {abort_path}")
            done, pending = wait(pending, timeout=0.5, return_when=FIRST_COMPLETED)
            for future in done:
                future.result()
        results = [future.result() for future in futures]
        if abort_reasons:
            for item in results:
                if item.get("code") == 130 and not item.get("abort_reason"):
                    item["abort_reason"] = abort_reasons[0]
        return results
    except BaseException:
        cancel.set()
        if previous is not None:  # prevent a second SIGTERM from cutting VM deletion short
            signal.signal(signal.SIGTERM, signal.SIG_IGN)
        raise
    finally:
        pool.shutdown(wait=True, cancel_futures=True)
        if previous is not None:
            signal.signal(signal.SIGTERM, previous)


def build_image() -> dict:
    """Bake and replicate the solver cache, deleting the temporary VM after capture."""
    with _SETUP_LOCK:
        network = _prepare_region("eastus")
    vm = f"opencad-image-{uuid.uuid4().hex[:8]}"
    try:
        created = _create_vm(HostSpec("azure", "eastus", AZURE_SIZE), vm, UBUNTU_IMAGE, network, images=SOLVER_IMAGES)
        host = str(ipaddress.ip_address(created["publicIpAddress"]))
        cancel = threading.Event()
        _wait_for(host, cancel, "sudo docker info >/dev/null")
        for image in SOLVER_IMAGES:
            _registry_login(host, image)
        _ssh(host, "sudo touch /run/opencad-registry-ready")
        _ready(host, cancel)
        _ssh(host, "sudo rm -f /root/.docker/config.json && sudo cloud-init clean --logs --machine-id && "
             "sudo waagent -deprovision+user -force", timeout=120)
        _az("vm", "deallocate", "-g", network["group"], "-n", vm)
        _az("vm", "generalize", "-g", network["group"], "-n", vm)
        _az("group", "create", "--name", GALLERY_GROUP, "--location", "eastus")
        _az("sig", "create", "-g", GALLERY_GROUP, "--gallery-name", GALLERY, "--location", "eastus")
        _az("sig", "image-definition", "create", *_gallery_args(), "--location", "eastus", "--publisher", "opencad",
            "--offer", "solver", "--sku", "ubuntu2404", "--os-type", "Linux", "--os-state", "Generalized",
            "--hyper-v-generation", "V2", "--architecture", "x64", "--features", "SecurityType=Standard")
        version = f"1.{time.time_ns() // 1_000_000_000}.{time.time_ns() % 1_000_000_000}"
        return _json(_az("sig", "image-version", "create", *_gallery_args(), "--gallery-image-version", version,
                         "--location", "eastus", "--virtual-machine", created["id"], "--target-regions", "eastus", "southcentralus"))
    finally:
        _delete_vm(network["group"], vm)


_SNAPSHOT_QUERY = ("[?tags.opencad=='failure-snapshot'].{name:name,id:id,group:resourceGroup,request:tags.request,vm:tags.vm,"
                   "deleteAfter:tags.\"delete-after\",reason:tags.reason,created:timeCreated}")


def status() -> dict:
    """List shared regions, gallery versions, live tagged VMs and kept failure snapshots without creating resources."""
    return {"regions": _json(_az("group", "list", "--query", "[?starts_with(name, 'rg-opencad-')].{name:name,region:location}")),
            "gallery_versions": _versions(),
            "vms": _json(_az("vm", "list", "--show-details", "--query", "[?tags.opencad=='job']")),
            "failure_snapshots": _json(_az("snapshot", "list", "--query", _SNAPSHOT_QUERY))}


def prune_snapshots(*, dry_run: bool = False, today: str | None = None) -> dict:
    """Delete the failure snapshots (`_failure_evidence`) whose delete-after date has passed; a snapshot without one is kept."""
    today = today or datetime.now(UTC).strftime("%Y-%m-%d")
    snapshots = _json(_az("snapshot", "list", "--query", _SNAPSHOT_QUERY)) or []
    expired = [s for s in snapshots if s.get("deleteAfter") and str(s["deleteAfter"]) < today]
    for snapshot in expired if not dry_run else ():
        _az("snapshot", "delete", "--ids", snapshot["id"])
    return {"today": today, "dry_run": dry_run, "expired": [s["name"] for s in expired],
            "kept": [s["name"] for s in snapshots if s not in expired]}


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(prog="python -m opencad.sim.remote", description=__doc__)
    commands = parser.add_subparsers(dest="command", required=True)
    commands.add_parser("status")
    commands.add_parser("image").add_subparsers(dest="action", required=True).add_parser("build")
    commands.add_parser("prune-snapshots", help="delete failure snapshots past their delete-after date").add_argument(
        "--dry-run", action="store_true")
    args = parser.parse_args(argv)
    try:
        if args.command == "prune-snapshots":
            print(json.dumps(prune_snapshots(dry_run=args.dry_run), indent=2))
            return 0
        print(json.dumps(status() if args.command == "status" else build_image(), indent=2))
        return 0
    except KeyboardInterrupt:
        return 130
    except (RuntimeError, ValueError, OSError, subprocess.SubprocessError) as exc:
        print(f"error: {exc}")
        return 2


if __name__ == "__main__":
    raise SystemExit(main())
