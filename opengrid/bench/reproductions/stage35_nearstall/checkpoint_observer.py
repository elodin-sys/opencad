"""One external Linux /proc sample of the actual first-final MPI process tree, for a preissued Stage 35 source."""

import argparse
import hashlib
import json
import os
import time
from pathlib import Path

PROC = Path("/proc")
RANKS = 368
VM_UUID = Path("/sys/class/dmi/id/product_uuid")


def sha(path):
    with path.open("rb") as stream:
        return hashlib.file_digest(stream, "sha256").hexdigest()


def stat(pid):
    fields = (PROC / str(pid) / "stat").read_bytes().rsplit(b")", 1)[1].split()
    return int(fields[1]), int(fields[19]), int(fields[11]) + int(fields[12])


def argv(pid):
    return [os.fsdecode(v) for v in (PROC / str(pid) / "cmdline").read_bytes().split(b"\0") if v]


def below(pid, ancestor):
    seen = set()
    while pid > 1 and pid not in seen:
        if pid == ancestor:
            return True
        seen.add(pid)
        pid = stat(pid)[0]
    return False


def snapshot(case, launcher, issue, issue_sha, master="run.cfg"):
    if sha(issue) != issue_sha:
        raise ValueError("external issue changed")
    ext = json.loads(issue.read_bytes())
    if master not in ("run.cfg", "step.cfg"):
        raise ValueError("unrecognized native master")
    case = case.resolve(strict=True)
    before = time.monotonic_ns()
    launch_argv = argv(launcher)
    launch_argv[0] = Path(launch_argv[0]).name
    birth = stat(launcher)[1]
    if (
        launch_argv != ["mpirun", "-np", str(RANKS), "SU2_CFD", master]
        or (PROC / str(launcher) / "cwd").resolve(strict=True) != case
    ):
        raise ValueError("not the expected MPI final in the selected case")
    roles, elf_cache = {}, {}
    for d in PROC.iterdir():
        if not d.name.isdecimal() or not (d / "cmdline").exists():
            continue
        try:
            args = argv(int(d.name))
            if not args or Path(args[0]).name != "SU2_CFD" or args[1:] != [master] or not below(int(d.name), launcher):
                continue
            if (d / "cwd").resolve(strict=True) != case:
                raise ValueError("rank has a different working directory")
            env = (d / "environ").read_bytes().split(b"\0")
            rank, size = [
                [v.split(b"=", 1)[1] for v in env if v.startswith(key + b"=")]
                for key in (b"OMPI_COMM_WORLD_RANK", b"OMPI_COMM_WORLD_SIZE")
            ]
            if len(rank) != 1 or size != [str(RANKS).encode()] or str(int(rank[0])) in roles:
                raise ValueError("unknown or duplicated rank")
            procstat = stat(int(d.name))
            key = (d / "exe").stat()
            ident = (key.st_dev, key.st_ino, key.st_size, key.st_ctime_ns)
            if ident not in elf_cache:
                elf_cache[ident] = sha(d / "exe")
            if stat(int(d.name))[1] != procstat[1]:
                raise ValueError("rank PID reused during census")
            roles[str(int(rank[0]))] = [int(d.name), procstat[1], procstat[2], elf_cache[ident]]
        except (FileNotFoundError, ProcessLookupError, PermissionError):
            continue
    if set(roles) != {str(i) for i in range(RANKS)} or stat(launcher)[1] != birth:
        raise ValueError("missing ranks or changed launcher")
    files = {master: case / master, "mesh.su2": case.parent / "mesh.su2"}
    for n in (
        "initial_0.dat",
        "initial_1.dat",
        "zone_1_warm.cfg",
        "zone_2_warm.cfg",
        "inlet_leak.dat",
        "inlet_leak_0.dat",
    ):
        files[n] = case / n
    actual = {n: sha(p) for n, p in files.items()}
    if stat(launcher)[1] != birth:
        raise ValueError("launcher exited while sampling inputs")
    return {
        "schema": "stage35.ordinary-rank-sample/1",
        "observer_sha256": sha(Path(__file__)),
        "issue_sha256": issue_sha,
        "issue_id": ext["issue_id"],
        "boot_id": (PROC / "sys/kernel/random/boot_id").read_text().strip(),
        "vm_uuid": VM_UUID.read_text().strip().lower(),
        "case": case.name,
        **(
            {"logical_cpus": len(os.sched_getaffinity(0))}
            if ext.get("schema") in ("stage35.stopped-search-issue/1", "stage35.separate-stock-final-issue/1")
            else {}
        ),
        "launcher_pid": launcher,
        "launcher_start_ticks": birth,
        "argv": launch_argv,
        "begin_ns": before,
        "end_ns": time.monotonic_ns(),
        "ranks": roles,
        "inputs_sha256": actual,
    }


if __name__ == "__main__":
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument("case", type=Path)
    p.add_argument("launcher_pid", type=int)
    p.add_argument("issue", type=Path)
    p.add_argument("issue_sha256")
    p.add_argument("output", type=Path)
    p.add_argument("--master", choices=("run.cfg", "step.cfg"), default="run.cfg")
    a = p.parse_args()
    result = snapshot(a.case, a.launcher_pid, a.issue, a.issue_sha256, a.master)
    with a.output.open("x") as stream:
        json.dump(result, stream, sort_keys=True)
        stream.write("\n")
