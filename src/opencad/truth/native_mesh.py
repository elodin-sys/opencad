"""Scorer evidence `independent_native_mesh` (opengrid/ARCHITECTURE.md §10, D59).

A finished solve's mesh is independent native evidence only when it was produced by OpenGrid, written natively in the
scoring solver's own format with no conversion, matched by SHA-256 to the run's MeshProvenance, and passes that
solver's profile (D31) under the solver's own check, which the scorer reruns here on the exact bytes the solve read:
stock `checkMesh -allGeometry -allTopology` (a literal `Mesh OK.`) for OpenFOAM, the `ITER= 0` dry run of SU2 8.5 for
SU2. OpenGrid's recorded verdict alone never satisfies it.

`record` (the writer) reads what the solve read from the solver's own configuration (`MESH_FILENAME` of every SU2
configuration in the solve directory; the case's `constant/polyMesh` for OpenFOAM), hashes it and sets it against the
MeshProvenance. `rerun` copies those files to a scratch case, re-hashes the copies immediately before the container
starts, and runs the pinned image, sized by order 049's law; above the machine's cap it goes to `remote` with the same
image digest or is missing (`over_local_cap`). `judge` turns both into the verdict, one named reason per failed clause.
"""

from __future__ import annotations

import gzip
import hashlib
import json
import math
import os
import re
import shlex
import shutil
import subprocess
import tempfile
import time
from collections.abc import Callable
from dataclasses import asdict, dataclass
from pathlib import Path
from typing import Any

SCHEMA = 1
REASONS = ("not_opengrid", "converted", "hash_mismatch", "profile_failed", "rerun_missing", "verdict_only")
CLAUSES = {"opengrid": "not_opengrid", "native": "converted", "hash": "hash_mismatch", "profile": "profile_failed",
           "rerun": "rerun_missing"}
TIMEOUT_S = 1800.0


class NativeMeshError(RuntimeError):
    pass


@dataclass(frozen=True)
class Image:
    """A pinned solver image: its tag and the OCI index and platform manifest digests it must resolve to."""

    tag: str
    digests: tuple[str, ...]


SU2_IMAGE = Image("opencad/su2:8.5.0-oc1",
                  ("sha256:b456b3c8ccc6695cac9a8c8ca688cadb0d8b7b4d0446a1624008ccbb1e8a0ec9",
                   "sha256:45a6976754e588020df2ec3f5c54d1706c42813ff69ba2e6020c041c938d1187",
                   "sha256:62eecea38c9a53a311b27dd0ac96a2b3932e104ae971c960aad0b344a03b990a"))
OPENFOAM_IMAGE = Image("opencfd/openfoam-default:2412",
                       ("sha256:1ba02114b1c025c370f2e269a07677c16c9bea8d990fcd75ac8378aff9d41b50",
                        "sha256:b8b674f7d634a7b272efa00beabfe13eefdfe9d83b28281522544d06d47a17e4",
                        "sha256:adbf625ac47ed81b34018602a6caeb4076bfacc2046b2f8cd36f82adb376946b"))
IMAGES = {"su2": SU2_IMAGE, "openfoam": OPENFOAM_IMAGE}


@dataclass(frozen=True)
class MemoryLaw:
    """A native check's peak memory, fixed + per million cells (order 049, `oracle-law.md`)."""

    fixed_mib: float
    mib_per_million_cells: float


LAWS = {"su2": MemoryLaw(79.6, 1888.0), "openfoam": MemoryLaw(55.7, 1260.0)}
MARGIN = 1.25
GUEST_MIB = 512.0
FLOOR_GIB = 8
HOST_RESERVE_GIB = 16  # OpenGrid's own 8 GiB (NFR-3) and 8 GiB for the host

OPENFOAM_SHELL = ("source /usr/lib/openfoam/openfoam2412/etc/bashrc && cd /case && "
                  "checkMesh -constant -allGeometry -allTopology -noFunctionObjects")
# Apple container's /dev/shm is too small for OpenMPI's shared-memory window (as in opencad.sim.su2)
SU2_SHELL = ("export OMPI_ALLOW_RUN_AS_ROOT=1 OMPI_ALLOW_RUN_AS_ROOT_CONFIRM=1 OMPI_MCA_osc=pt2pt "
             "OMPI_MCA_btl_vader_backing_directory=/tmp && cd /case && /opt/su2/bin/SU2_CFD {config}")
PEAK = "OPENCAD_MEMORY_PEAK_BYTES="
PEAK_PROBE = (f"; rc=$?; echo {PEAK}$(cat /sys/fs/cgroup/memory.peak 2>/dev/null "
              "|| cat /sys/fs/cgroup/memory/memory.max_usage_in_bytes 2>/dev/null || echo unknown); exit $rc")
POLY_MESH_REQUIRED = ("points", "faces", "owner", "neighbour", "boundary")
SU2_WALL_KEYS = ("MARKER_HEATFLUX", "MARKER_ISOTHERMAL", "MARKER_EULER")
SU2_PAIRED_WALL_KEYS = ("MARKER_HEATFLUX", "MARKER_ISOTHERMAL")


def machine_bytes() -> int | None:
    try:
        return int(os.sysconf("SC_PAGE_SIZE")) * int(os.sysconf("SC_PHYS_PAGES"))
    except (ValueError, OSError, AttributeError):
        return None


def container_memory(solver: str, cells: int, machine: int | None = None) -> dict[str, Any]:
    """Order 049's size for a native check of `cells`: ceil to GiB of 1.25 × the fitted peak + 512 MiB, at least 8 GiB;
    `over_local_cap` when the law asks more than the machine's memory less 16 GiB (the check is then remote or missing,
    never squeezed)."""
    law = LAWS[solver]
    peak_mib = law.fixed_mib + law.mib_per_million_cells * cells / 1e6
    law_gib = math.ceil((MARGIN * peak_mib + GUEST_MIB) / 1024.0)
    machine = machine_bytes() if machine is None else machine
    cap_gib = (machine >> 30) - HOST_RESERVE_GIB if machine else None
    gib = max(FLOOR_GIB, law_gib)
    return {"limit": f"{gib}g", "gib": gib, "cells": cells, "law": asdict(law), "law_gib": law_gib, "cap_gib": cap_gib,
            "over_local_cap": cap_gib is not None and gib > cap_gib, "source": "law (order 049)"}


def sha256_file(path: Path) -> str:
    h = hashlib.sha256()
    with open(path, "rb") as f:
        for chunk in iter(lambda: f.read(1 << 20), b""):
            h.update(chunk)
    return h.hexdigest()


# --- the solver's own configuration -------------------------------------------------------------------------------

def read_su2_config(path: Path) -> dict[str, str]:
    """`KEY= value` lines of an SU2 configuration (`%` starts a comment); the last assignment wins, as in SU2."""
    out: dict[str, str] = {}
    for raw in Path(path).read_text(encoding="utf-8", errors="replace").splitlines():
        line = raw.split("%", 1)[0].strip()
        if "=" in line:
            key, value = line.split("=", 1)
            out[key.strip().upper()] = value.strip()
    return out


def _su2_list(value: str | None) -> list[str]:
    return [x.strip() for x in (value or "").strip().strip("()").split(",") if x.strip()]


def _su2_configs(solve: Path) -> list[Path]:
    """The top-level configurations of a solve directory: every `*.cfg` naming a mesh, less any listed as a zone of another."""
    cfgs = sorted(p for p in solve.glob("*.cfg") if p.is_file())
    parsed = {p: read_su2_config(p) for p in cfgs}
    zones = {(solve / z).resolve() for c in parsed.values() for z in _su2_list(c.get("CONFIG_LIST"))}
    return [p for p in cfgs if "MESH_FILENAME" in parsed[p] and p.resolve() not in zones]


def _finished(solve: Path, solver: str) -> list[str]:
    names = ("done.json", "result.json", "log.su2", "history.csv") if solver == "su2" else ()
    found = [n for n in names if (solve / n).is_file()]
    if solver == "openfoam":
        found += sorted(p.name for p in solve.glob("log.*") if p.is_file())
    return found


def detect_solver(solve: Path) -> str:
    if _su2_configs(solve):
        return "su2"
    if (solve / "system" / "controlDict").is_file() and (solve / "constant").is_dir():
        return "openfoam"
    raise NativeMeshError(f"{solve}: no SU2 configuration naming MESH_FILENAME and no OpenFOAM case")


def _scan_su2(path: Path) -> dict[str, Any]:
    """One pass over a native SU2 mesh: its SHA-256, volume elements (each zone's `NELEM=`), marker tags and header."""
    h = hashlib.sha256()
    cells, markers, ndime, nzone, size = 0, [], None, None, 0
    with open(path, "rb") as f:
        for line in f:
            h.update(line)
            size += len(line)
            if line[:1] not in (b"N", b"M"):
                continue
            text = line.decode("ascii", "replace").strip()
            if text.startswith("NELEM="):
                cells += int(text.split("=", 1)[1])
            elif text.startswith("MARKER_TAG="):
                markers.append(text.split("=", 1)[1].strip())
            elif text.startswith("NDIME=") and ndime is None:
                ndime = int(text.split("=", 1)[1])
            elif text.startswith("NZONE="):
                nzone = int(text.split("=", 1)[1])
    return {"sha256": h.hexdigest(), "bytes": size, "cells": cells, "markers": markers, "ndime": ndime, "nzone": nzone}


def _foam_header(path: Path) -> str:
    opener = gzip.open if path.suffix == ".gz" else open
    with opener(path, "rb") as f:
        return f.read(4096).decode("ascii", "replace")


def _su2_record(solve: Path) -> dict[str, Any]:
    cfgs = _su2_configs(solve)
    reads: dict[Path, list[str]] = {}
    fmt: set[str] = set()
    periodic: set[str] = set()
    walls: list[str] = []
    interfaces: list[list[str]] = []
    zones: list[str] = []
    for cfg in cfgs:
        c = read_su2_config(cfg)
        configs = [(cfg, c)] + [(cfg.parent / z, read_su2_config(cfg.parent / z)) for z in _su2_list(c.get("CONFIG_LIST"))
                                 if (cfg.parent / z).is_file()]
        zones = _su2_list(c.get("CONFIG_LIST")) or zones
        for path, conf in configs:
            if "MESH_FILENAME" in conf:
                mesh = (path.parent / conf["MESH_FILENAME"]).resolve()
                reads.setdefault(mesh, []).append(f"{path.relative_to(solve).as_posix()}: MESH_FILENAME= {conf['MESH_FILENAME']}")
                fmt.add(conf.get("MESH_FORMAT", "SU2").upper())
            if conf.get("MARKER_PERIODIC"):
                periodic.add(conf["MARKER_PERIODIC"])
            for key in SU2_WALL_KEYS:
                names = _su2_list(conf.get(key))
                walls += names[::2] if key in SU2_PAIRED_WALL_KEYS else names
            pairs = _su2_list(conf.get("MARKER_ZONE_INTERFACE"))
            interfaces += [pairs[i:i + 2] for i in range(0, len(pairs) - 1, 2)]
    if len(periodic) > 1:
        raise NativeMeshError(f"{solve}: its configurations disagree on MARKER_PERIODIC")
    missing = [str(p) for p in reads if not p.is_file()]
    if missing:
        raise NativeMeshError(f"{solve}: the mesh its configuration names does not exist: {missing}")
    root = min(reads).parent
    files, cells, markers, ndime = {}, 0, [], set()
    for mesh in sorted(reads):
        scan = _scan_su2(mesh)
        key = os.path.relpath(mesh, root).replace(os.sep, "/")
        files[key] = {"path": str(mesh), "sha256": scan["sha256"], "bytes": scan["bytes"], "resolved_from": reads[mesh]}
        cells += scan["cells"]
        markers += scan["markers"]
        ndime.add(scan["ndime"])
    native = fmt == {"SU2"} and None not in ndime and all(Path(k).suffix == ".su2" for k in files)
    return {"configs": [p.relative_to(solve).as_posix() for p in cfgs], "root": str(root), "files": files, "cells": cells,
            "format": "su2" if native else "+".join(sorted(fmt)).lower(), "native_format": native,
            "format_detail": f"MESH_FORMAT {sorted(fmt)}, NDIME {sorted(ndime, key=str)}",
            "su2": {"markers": list(dict.fromkeys(markers)), "periodic": next(iter(periodic), None),
                    "walls": list(dict.fromkeys(walls)), "interfaces": interfaces, "zone_configs": zones}}


def _openfoam_record(solve: Path, mounts: dict[str, Path]) -> dict[str, Any]:
    poly = Path(mounts.get("constant/polyMesh") or solve / "constant" / "polyMesh")
    resolved_from = ("bind mount constant/polyMesh <- " + str(poly)) if "constant/polyMesh" in mounts else "constant/polyMesh"
    found = sorted(p for p in poly.iterdir() if p.is_file()) if poly.is_dir() else []
    if not found:
        raise NativeMeshError(f"{solve}: constant/polyMesh is empty or absent (a bind mount? name it with mounts)")
    files = {f"constant/polyMesh/{p.name}": {"path": str(p.resolve()), "sha256": sha256_file(p), "bytes": p.stat().st_size,
                                             "resolved_from": [resolved_from]} for p in found}
    names = {p.name.removesuffix(".gz") for p in found}
    headers = {n: "FoamFile" in _foam_header(p) for p in found if (n := p.name.removesuffix(".gz")) in POLY_MESH_REQUIRED}
    native = set(POLY_MESH_REQUIRED) <= names and all(headers.values())
    cells = 0
    owner = next((p for p in found if p.name.removesuffix(".gz") == "owner"), None)
    if owner is not None and (m := re.search(r"nCells:\s*(\d+)", _foam_header(owner))):
        cells = int(m.group(1))
    return {"configs": ["system/controlDict"], "root": str(solve.resolve()), "files": files, "cells": cells,
            "cells_source": "owner nCells note" if cells else None,
            "format": "openfoam-polymesh" if native else "openfoam-incomplete", "native_format": native,
            "format_detail": f"polyMesh objects {sorted(names)}; FoamFile headers {headers}"}


def _owner_cells(path: Path) -> int:
    """Cells of a polyMesh from its `owner` labelList (ascii or binary): the largest owner label + 1."""
    import numpy as np

    opener = gzip.open if path.suffix == ".gz" else open
    with opener(path, "rb") as f:
        data = f.read()
    head_end = data.find(b"}", data.find(b"FoamFile"))
    header = data[:head_end].decode("ascii", "replace")
    m = re.compile(rb"(\d+)\s*\(").search(data, head_end + 1)
    if head_end < 0 or m is None:
        raise NativeMeshError(f"{path}: no labelList after the FoamFile header")
    n, start = int(m.group(1)), m.end()
    if n == 0:
        return 0
    if re.search(r"format\s+binary", header):
        width = 8 if re.search(r"label\s*=\s*64", header) else 4
        labels = np.frombuffer(data, dtype=f"<i{width}", count=n, offset=start)
    else:
        labels = np.array(data[start:data.rindex(b")")].split(), dtype=np.int64)
    if labels.size != n:
        raise NativeMeshError(f"{path}: the owner list holds {labels.size} labels, its size says {n}")
    return int(labels.max()) + 1


def _openfoam_cells(mesh: dict[str, Any], prov: dict[str, Any] | None, matched: dict[str, Any]) -> tuple[int, str | None]:
    """An OpenFOAM mesh's cell count for container sizing when the owner header has no `nCells` note (OpenGrid writes
    none): the MeshProvenance's `cells` when every file the solve read matches its hash, else the owner labels."""
    if prov and prov.get("valid") and prov.get("cells") and matched and all(m["ok"] for m in matched.values()):
        return int(prov["cells"]), "MeshProvenance.cells (hash-verified)"
    owner = next((f for k, f in mesh["files"].items() if k.removesuffix(".gz").endswith("/owner")), None)
    if owner is None:
        return 0, None
    return _owner_cells(Path(owner["path"])), "owner labels (max + 1)"


def _provenance(path: Path | None, root: Path, solve: Path) -> dict[str, Any] | None:
    from opencad.sim.interchange import MeshProvenance

    candidates = [Path(path)] if path else [root / "provenance.json", solve / "provenance.json"]
    for p in candidates:
        if p.is_file():
            try:
                prov = MeshProvenance.model_validate(json.loads(p.read_text(encoding="utf-8")))
            except (ValueError, json.JSONDecodeError) as e:
                return {"path": str(p), "valid": False, "error": str(e)[:300]}
            return {"path": str(p), "valid": True, **prov.model_dump(mode="json", exclude={"perf"})}
    return None


def _generator_verdict(prov: dict[str, Any] | None) -> dict[str, Any] | None:
    """OpenGrid's own recorded verdict (its manifest beside the provenance): reported, never evidence by itself."""
    if not prov or not prov.get("valid"):
        return None
    manifest = Path(prov["path"]).parent / "manifest.json"
    if not manifest.is_file():
        return None
    try:
        m = json.loads(manifest.read_text(encoding="utf-8"))
    except json.JSONDecodeError:
        return None
    v = m.get("verdict") or {}
    if not v and not m.get("native"):
        return None
    return {"source": str(manifest), "profile": v.get("profile") or m.get("profile"), "verdict": v.get("verdict"),
            "native": m.get("native")}


def record(solve: Path, *, solver: str | None = None, provenance: Path | None = None,
           mounts: dict[str, Path] | None = None) -> dict[str, Any]:
    """The writer: what a finished solve read, resolved from the solver's own configuration, hashed and set against the
    run's MeshProvenance (`provenance.json` beside the SU2 mesh or in the OpenFOAM case, unless named)."""
    solve = Path(solve)
    solver = solver or detect_solver(solve)
    finished = _finished(solve, solver)
    if not finished:
        raise NativeMeshError(f"{solve}: not a finished {solver} solve (no log, done or result file)")
    mesh = _su2_record(solve) if solver == "su2" else _openfoam_record(solve, {k: Path(v) for k, v in (mounts or {}).items()})
    prov = _provenance(provenance, Path(mesh["root"]), solve)
    matched = {}
    for key, f in mesh["files"].items():
        want = ((prov or {}).get("files") or {}).get(key)
        matched[key] = {"provenance_sha256": want, "read_sha256": f["sha256"], "ok": want == f["sha256"]}
    if solver == "openfoam" and not mesh["cells"]:
        mesh["cells"], mesh["cells_source"] = _openfoam_cells(mesh, prov, matched)
    return {"schema": SCHEMA, "solver": solver, "solve_dir": str(solve.resolve()), "finished": finished, "mesh": mesh,
            "provenance": prov, "provenance_match": matched, "generator_verdict": _generator_verdict(prov),
            "recorded_at": time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime())}


# --- the scorer's rerun --------------------------------------------------------------------------------------------

def su2_dry_run_config(rec: dict[str, Any]) -> dict[str, str]:
    """OpenGrid's `ITER= 0` explicit Euler dry run (Su2DryRunConfig) on the solve's mesh: its walls as Euler walls, its
    MARKER_PERIODIC verbatim, its zone interfaces, every other marker of the mesh far field. Returns file name -> text."""
    s = rec["mesh"]["su2"]
    mesh = next(iter(rec["mesh"]["files"]))
    periodic = _su2_list(s["periodic"])
    paired = {m for i in range(0, len(periodic), 11) for m in periodic[i:i + 2]}
    coupled = {m for pair in s["interfaces"] for m in pair}
    walls = [m for m in s["markers"] if m in set(s["walls"]) and m not in paired | coupled]
    far = [m for m in s["markers"] if m not in set(walls) | paired | coupled]
    text = (f"MULTIZONE= YES\nCONFIG_LIST= ( {', '.join(s['zone_configs'])} )\n" if s["zone_configs"] else "")
    text += ("SOLVER= EULER\nMATH_PROBLEM= DIRECT\n"
             f"MESH_FILENAME= {mesh}\nMESH_FORMAT= SU2\nRESTART_SOL= NO\nMACH_NUMBER= 0.2\nAOA= 0.0\n"
             "FREESTREAM_PRESSURE= 101325.0\nFREESTREAM_TEMPERATURE= 300.0\nCONV_NUM_METHOD_FLOW= ROE\n"
             "TIME_DISCRE_FLOW= EULER_EXPLICIT\n")
    if walls:
        text += f"MARKER_EULER= ( {', '.join(walls)} )\n"
    if far:
        text += f"MARKER_FAR= ( {', '.join(far)} )\n"
    if s["periodic"]:
        text += f"MARKER_PERIODIC= {s['periodic']}\n"
    if s["interfaces"]:
        pairs = ", ".join(m for pair in s["interfaces"] for m in pair)
        text += (f"MARKER_ZONE_INTERFACE= ( {pairs} )\nMARKER_FLUID_INTERFACE= ( {pairs} )\n"
                 "KIND_INTERPOLATION= NEAREST_NEIGHBOR\n")
    text += ("OUTER_ITER= 0\n" if s["zone_configs"] else "ITER= 0\n") + "OUTPUT_FILES= ( RESTART_ASCII )\n"
    return {"native-dry-run.cfg": text, **{z: "GRID_MOVEMENT= NONE\n" for z in s["zone_configs"]}}


OPENFOAM_SYSTEM = {
    "controlDict": ("FoamFile { version 2.0; format ascii; class dictionary; object controlDict; }\n"
                    "application checkMesh;\nstartFrom startTime;\nstartTime 0;\nstopAt endTime;\nendTime 1;\n"
                    "deltaT 1;\nwriteControl timeStep;\nwriteInterval 1;\nrunTimeModifiable false;\n"),
    "fvSchemes": ("FoamFile { version 2.0; format ascii; class dictionary; object fvSchemes; }\n"
                  "ddtSchemes { default Euler; }\ngradSchemes { default Gauss linear; }\ndivSchemes { default none; }\n"
                  "laplacianSchemes { default Gauss linear corrected; }\ninterpolationSchemes { default linear; }\n"
                  "snGradSchemes { default corrected; }\n"),
    "fvSolution": ("FoamFile { version 2.0; format ascii; class dictionary; object fvSolution; }\n"
                   "solvers {}\nSIMPLE { nNonOrthogonalCorrectors 0; }\n"),
}


def prepare(rec: dict[str, Any], case: Path) -> tuple[str, dict[str, str]]:
    """Copy the files the solve read into `case` and write the check's own inputs; returns the shell command and the
    copies' SHA-256, hashed after the copy, immediately before the container starts."""
    case.mkdir(parents=True, exist_ok=True)
    for key, f in rec["mesh"]["files"].items():
        dst = case / key
        dst.parent.mkdir(parents=True, exist_ok=True)
        shutil.copyfile(f["path"], dst)
    if rec["solver"] == "su2":
        cfgs = su2_dry_run_config(rec)
        for name, text in cfgs.items():
            (case / name).write_text(text, encoding="utf-8")
        shell = SU2_SHELL.format(config=next(iter(cfgs)))
    else:
        system = Path(rec["solve_dir"]) / "system"
        (case / "system").mkdir(exist_ok=True)
        for name, text in OPENFOAM_SYSTEM.items():
            src = system / name
            if src.is_file():
                shutil.copyfile(src, case / "system" / name)
            else:
                (case / "system" / name).write_text(text, encoding="utf-8")
        shell = OPENFOAM_SHELL
    return shell, {key: sha256_file(case / key) for key in rec["mesh"]["files"]}


def parse_su2(transcript: str, exit_status: int) -> dict[str, Any]:
    exit_success = "Exit Success (SU2_CFD)" in transcript
    oriented = "All volume elements are correctly oriented" in transcript
    periodic = [{"matched_points": int(m.group(1)), "max_distance_m": float(m.group(2).rstrip("."))}
                for m in re.finditer(r"Matched (\d+) points with a max distance of:\s*([-+0-9.eE]+)", transcript)]
    return {"passed": exit_status == 0 and exit_success and oriented, "exit_success": exit_success,
            "volume_elements_oriented": oriented, "periodic": periodic,
            "reorientations": [ln.strip() for ln in transcript.splitlines() if "re-orientation" in ln],
            "errors": [ln.strip() for ln in transcript.splitlines() if "Error" in ln and "Exit Success" not in ln][:20]}


def parse_check_mesh(transcript: str, exit_status: int) -> dict[str, Any]:
    mesh_ok = re.search(r"(?m)^Mesh OK\.\s*$", transcript) is not None
    failed = re.search(r"(?m)^\s*Failed (\d+) mesh checks\.", transcript)
    fatal = "FOAM FATAL" in transcript
    return {"passed": exit_status == 0 and mesh_ok and not failed and not fatal, "mesh_ok_literal": mesh_ok,
            "failed_checks": int(failed.group(1)) if failed else 0, "fatal_error": fatal,
            "failures": [ln.strip() for ln in transcript.splitlines() if ln.lstrip().startswith("***")][:40]}


def image_digest(image: Image, rt: str) -> str:
    """Read a local image identity and check it against the approved OCI digests."""
    r = subprocess.run([rt, "image", "inspect", image.tag], capture_output=True, text=True, timeout=60, check=False)
    if r.returncode != 0:
        raise NativeMeshError(f"image_unavailable: {image.tag}")
    data = json.loads(r.stdout)
    first = data[0] if isinstance(data, list) else data
    if rt == "container":
        digest = ((first.get("configuration") or {}).get("descriptor") or {}).get("digest") or first.get("id")
    else:
        repo = next(iter(first.get("RepoDigests") or []), "")
        digest = repo.rsplit("@", 1)[-1] if "@" in repo else first.get("Id")
    digest = digest if str(digest).startswith("sha256:") else f"sha256:{digest}"
    if digest not in image.digests:
        raise NativeMeshError(f"image_digest_mismatch: {image.tag} is {digest}, pinned {list(image.digests)}")
    return digest


def container_runner(image: Image, case: Path, shell: str, memory: str, timeout: float) -> dict[str, Any]:
    """One foreground native check in the pinned image (Apple `container`, else Docker), 2 CPUs and `memory`."""
    from opencad.sim import runtime

    rt = runtime.detect()
    if rt is None:
        raise NativeMeshError("no_runtime: no Apple container or Docker runtime is running")
    digest = image_digest(image, rt)
    mount = (["--mount", f"type=bind,source={case.resolve()},target=/case"] if rt == "container"
             else ["-v", f"{case.resolve()}:/case"])
    limits = ["-c", "2", "-m", memory] if rt == "container" else ["--cpus", "2", "--memory", memory]
    argv = [rt, "run", "--rm", *mount, "-w", "/case", *limits, image.tag, "bash", "-lc", shell + PEAK_PROBE]
    t0 = time.monotonic()
    try:
        p = subprocess.run(argv, capture_output=True, text=True, timeout=timeout, check=False)
    except subprocess.TimeoutExpired as e:
        raise NativeMeshError(f"timeout: the native check ran past {timeout:.0f} s") from e
    return {"runtime": rt, "digest": digest, "command": shlex.join(argv[:-1] + [shell]), "exit_status": p.returncode,
            "seconds": round(time.monotonic() - t0, 2), "transcript": p.stdout + "\n" + p.stderr}


def remote_runner(spec: str, image_ref: str) -> Callable[..., dict[str, Any]]:
    """A rerun above the local cap on `opencad.sim.remote` (spec `provider:region:size`), with `image_ref` resolving to
    one of the pinned digests; the digest the VM pulled is checked by `rerun` like a local one."""
    from opencad.sim import remote

    def run(image: Image, case: Path, shell: str, memory: str, timeout: float) -> dict[str, Any]:
        if "@" in image_ref and image_ref.rsplit("@", 1)[1] not in image.digests:
            raise NativeMeshError(f"image_digest_mismatch: {image_ref} is outside the approved {image.tag} digests")
        log = case.parent / "remote-native-check.log"
        job = {"case_dir": str(case), "log": str(log), "image": image_ref, "argv": ["bash", "-lc", shell + PEAK_PROBE],
               "timeout": timeout, "memory": memory, "pull": ["log.*"], "monitor": {"kind": "native-mesh"}}
        r = remote.run_many([job], spec)[0]
        digest = str(r.get("digest") or "")
        return {"runtime": "remote", "digest": digest.rsplit("@", 1)[-1], "command": r.get("command", ""),
                "exit_status": int(r.get("code", 2)), "seconds": float(r.get("seconds") or 0.0),
                "transcript": log.read_text(encoding="utf-8", errors="replace") if log.is_file() else "", "host": r.get("host")}

    run.requested_image = image_ref
    return run


Runner = Callable[[Image, Path, str, str, float], dict[str, Any]]


def rerun(rec: dict[str, Any], *, runner: Runner | None = None, remote: Runner | None = None, scratch: Path | None = None,
          machine: int | None = None, timeout: float = TIMEOUT_S, keep: Path | None = None) -> dict[str, Any]:
    """The scorer's rerun of the solver's own check on copies of the exact files the solve read. `keep` saves the
    transcript. Never raises for the check's own failure: a missing rerun is a status with its reason."""
    solver = rec["solver"]
    image = IMAGES[solver]
    memory = container_memory(solver, int(rec["mesh"]["cells"] or 0), machine)
    base = {"tool": "SU2_CFD 8.5 dry run (ITER= 0)" if solver == "su2" else "stock checkMesh -allGeometry -allTopology",
            "image": image.tag, "pinned_digests": list(image.digests), "memory": memory}
    if memory["over_local_cap"] and remote is None:
        return {**base, "status": "missing", "reason": "over_local_cap",
                "detail": f"the law asks {memory['gib']} GiB, the machine leaves {memory['cap_gib']} GiB and no remote is given"}
    run, location = (remote, "remote") if memory["over_local_cap"] else (runner or container_runner, "local")
    root = Path(scratch) if scratch else Path(tempfile.gettempdir())
    root.mkdir(parents=True, exist_ok=True)
    work = Path(tempfile.mkdtemp(prefix="native-mesh-", dir=root))
    try:
        shell, rehash = prepare(rec, work / "case")
        try:
            r = run(image, work / "case", shell, memory["limit"], timeout)
        except NativeMeshError as e:
            reason, _, detail = str(e).partition(": ")
            return {**base, "status": "missing", "reason": reason, "detail": detail, "location": location, "rehash": rehash}
        digest = r["digest"] if str(r["digest"]).startswith("sha256:") else f"sha256:{r['digest']}"
        if digest not in image.digests:
            return {**base, "status": "missing", "reason": "image_digest_mismatch", "location": location, "rehash": rehash,
                    "detail": f"{location} ran {digest}, pinned {list(image.digests)}"}
        transcript = r["transcript"]
        peak = re.search(rf"{PEAK}(\d+)", transcript)
        parsed = (parse_su2 if solver == "su2" else parse_check_mesh)(transcript, int(r["exit_status"]))
        if keep is not None:
            keep.parent.mkdir(parents=True, exist_ok=True)
            keep.write_text(transcript, encoding="utf-8")
        return {**base, "status": "done", "location": location, "runtime": r["runtime"], "image_digest": digest,
                "command": r["command"], "exit_status": int(r["exit_status"]), "seconds": r["seconds"],
                "memory": {**memory, "peak_bytes": int(peak.group(1)) if peak else None},
                "rehash": rehash, "transcript_sha256": hashlib.sha256(transcript.encode()).hexdigest(),
                "transcript": str(keep) if keep else None, "passed": bool(parsed["passed"]), "check": parsed,
                **({"host": r["host"]} if r.get("host") else {})}
    finally:
        shutil.rmtree(work, ignore_errors=True)


# --- the verdict ---------------------------------------------------------------------------------------------------

def judge(rec: dict[str, Any], rr: dict[str, Any] | None) -> dict[str, Any]:
    """Every D59 clause, true only when all hold; one named reason per failed clause. The profile clause is decided only
    by a rerun: without one it is undecided and the rerun clause carries the reason (`verdict_only` when OpenGrid's own
    verdict is all there is)."""
    prov = rec.get("provenance")
    valid = bool(prov and prov.get("valid"))
    no_prov = "no MeshProvenance" if not prov else (None if valid else f"invalid MeshProvenance {prov['path']}")
    clauses: dict[str, bool | None] = {}
    reasons: list[dict[str, str]] = []

    def fail(clause: str, reason: str, detail: str) -> None:
        clauses[clause] = False
        reasons.append({"clause": clause, "reason": reason, "detail": detail})

    if valid and prov.get("generator") == "opengrid":
        clauses["opengrid"] = True
    else:
        fail("opengrid", "not_opengrid", no_prov or f"generator {prov.get('generator')!r} {prov.get('version')}")
    mesh = rec["mesh"]
    if valid and prov.get("native_to_solver") and mesh["native_format"]:
        clauses["native"] = True
    else:
        fail("native", "converted", no_prov or ("MeshProvenance native_to_solver is false" if not prov.get("native_to_solver")
                                                else f"not the solver's native format: {mesh['format_detail']}"))
    bad = [k for k, m in rec["provenance_match"].items() if not m["ok"]]
    if rr and rr.get("rehash"):
        bad += [k for k, h in rr["rehash"].items() if h != mesh["files"][k]["sha256"] and k not in bad]
    if valid and not bad:
        clauses["hash"] = True
    else:
        fail("hash", "hash_mismatch", no_prov or "; ".join(
            f"{k}: read {mesh['files'][k]['sha256'][:12]}, provenance {str(rec['provenance_match'][k]['provenance_sha256'])[:12]}"
            + (f", rerun copy {rr['rehash'][k][:12]}" if rr and rr.get("rehash") else "") for k in bad))
    done = bool(rr and rr.get("status") == "done")
    if done:
        clauses["rerun"] = True
        if rr["passed"]:
            clauses["profile"] = True
        else:
            c = rr["check"]
            fail("profile", "profile_failed", f"{rr['tool']} exit {rr['exit_status']}: " + (
                f"exit_success {c['exit_success']}, volume elements oriented {c['volume_elements_oriented']}"
                if rec["solver"] == "su2" else f"Mesh OK {c['mesh_ok_literal']}, failed {c['failed_checks']}, "
                                               f"fatal {c['fatal_error']}"))
    else:
        clauses["profile"] = None
        why = (rr or {}).get("reason") or "not_run"
        gv = rec.get("generator_verdict")
        if why == "not_run" and gv:
            fail("rerun", "verdict_only", f"OpenGrid recorded {gv.get('verdict')} under {gv.get('profile')}; the scorer did not rerun")
        else:
            fail("rerun", "rerun_missing", why + (f": {rr['detail']}" if rr and rr.get("detail") else ""))
    value = all(clauses.get(c) is True for c in CLAUSES)
    return {"independent_native_mesh": value, "clauses": clauses, "reasons": reasons}


def evidence(solve: Path, *, solver: str | None = None, provenance: Path | None = None, mounts: dict[str, Path] | None = None,
             run: bool = True, runner: Runner | None = None, remote: Runner | None = None, scratch: Path | None = None,
             machine: int | None = None, timeout: float = TIMEOUT_S, keep: Path | None = None,
             cache: dict[str, dict[str, Any]] | None = None) -> dict[str, Any]:
    """A finished solve's `independent_native_mesh` evidence: the record, the rerun (unless `run` is false) and the
    verdict. `cache` reuses one rerun per identical check (solver, mesh hashes, check inputs) across solves."""
    rec = record(solve, solver=solver, provenance=provenance, mounts=mounts)
    rr = None
    if run:
        cached = None
        if cache is not None:
            image = IMAGES[rec["solver"]]
            over_cap = container_memory(rec["solver"], int(rec["mesh"]["cells"] or 0), machine)["over_local_cap"]
            selected = remote if over_cap else (runner or container_runner)
            request = getattr(selected, "requested_image", None)
            # A remote tag can change between checks. Only a digest selects one immutable cache entry.
            reusable = request is None or "@" in request
            key = hashlib.sha256(json.dumps([rec["solver"], {k: f["sha256"] for k, f in rec["mesh"]["files"].items()},
                                             rec["mesh"].get("su2"), image.tag, image.digests, over_cap, request],
                                            sort_keys=True).encode()).hexdigest()
            if reusable:
                cached = cache.get(key)
        if cached is not None and cached.get("runner") is selected and "result" in cached:
            previous = cached["result"]
            rr = {**previous, "reused_from": previous.get("solve_dir")}
        else:
            rr = rerun(rec, runner=runner, remote=remote, scratch=scratch, machine=machine, timeout=timeout, keep=keep)
            rr["solve_dir"] = rec["solve_dir"]
            if cache is not None and reusable:
                cache[key] = {"runner": selected, "result": rr}
    return {**rec, "rerun": rr, **judge(rec, rr)}


def write(ev: dict[str, Any], path: Path) -> Path:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(ev, indent=2, default=str) + "\n", encoding="utf-8")
    return path


def main(argv: list[str] | None = None) -> int:
    import argparse

    ap = argparse.ArgumentParser(prog="python -m opencad.truth.native_mesh", description=__doc__.splitlines()[0])
    ap.add_argument("solve", type=Path, help="a finished solve's directory (the SU2 configuration's or the OpenFOAM case's)")
    ap.add_argument("--solver", choices=sorted(IMAGES))
    ap.add_argument("--provenance", type=Path, help="the run's MeshProvenance (default: beside the mesh or in the case)")
    ap.add_argument("--mount", action="append", default=[], metavar="GUEST=HOST",
                    help="a bind mount the solve read through, e.g. constant/polyMesh=<dir>")
    ap.add_argument("--no-rerun", action="store_true", help="record and judge without the scorer's rerun (never true)")
    ap.add_argument("--scratch", type=Path, help="where the rerun's copies go (removed after)")
    ap.add_argument("--timeout", type=float, default=TIMEOUT_S)
    ap.add_argument("--out", type=Path, help="evidence JSON (the transcript goes beside it)")
    a = ap.parse_args(argv)
    mounts = dict(m.split("=", 1) for m in a.mount)
    keep = a.out.with_suffix(".transcript.txt") if a.out else None
    try:
        ev = evidence(a.solve, solver=a.solver, provenance=a.provenance, mounts={k: Path(v) for k, v in mounts.items()},
                      run=not a.no_rerun, scratch=a.scratch, timeout=a.timeout, keep=keep)
    except NativeMeshError as e:
        print(f"error: {e}")
        return 2
    if a.out:
        write(ev, a.out)
    rr = ev["rerun"] or {}
    print(json.dumps({"independent_native_mesh": ev["independent_native_mesh"], "reasons": ev["reasons"],
                      "solver": ev["solver"], "files": {k: f["sha256"] for k, f in ev["mesh"]["files"].items()},
                      "rerun": {k: rr.get(k) for k in ("status", "reason", "passed", "image_digest", "seconds", "exit_status")},
                      "memory": rr.get("memory")}, indent=2))
    return 0 if ev["independent_native_mesh"] else 1


if __name__ == "__main__":
    raise SystemExit(main())
