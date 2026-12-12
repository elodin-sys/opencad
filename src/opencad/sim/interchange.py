"""Solver-neutral CFD case/result manifests and CGNS naming conventions."""

from __future__ import annotations

import argparse
import hashlib
import json
import os
import shutil
from pathlib import Path
from typing import Any, Literal

import numpy as np
from pydantic import BaseModel, ConfigDict, Field, model_validator


class Strict(BaseModel):
    model_config = ConfigDict(extra="forbid")


class Frame(Strict):
    length_unit: Literal["m"] = "m"
    axis: tuple[float, float, float]
    origin: tuple[float, float, float]
    flow_direction: Literal["positive_axis", "negative_axis"] = "positive_axis"
    rotation_sign: Literal["right_handed", "none"] = "none"


class Boundary(Strict):
    name: str
    role: Literal["inlet", "outlet", "wall", "rotating_wall", "periodic", "mixing_in", "mixing_out"]
    zone: str
    cgns_type: Literal[
        "BCInflowSubsonic", "BCOutflowSubsonic", "BCWallViscous", "BCWallViscousHeatFlux",
        "BCPeriodic", "FamilySpecified",
    ]
    pair: str | None = None

    @model_validator(mode="after")
    def paired(self) -> Boundary:
        if self.role in ("periodic", "mixing_in", "mixing_out") and not self.pair:
            raise ValueError(f"{self.role} boundary {self.name} needs its paired boundary")
        return self


class MeasurementPlane(Strict):
    id: str
    station: str
    point_m: tuple[float, float, float]
    normal: tuple[float, float, float]
    operator_id: str
    operator_hash: str


class MeshProvenance(Strict):
    generator: str
    version: str
    topology: str
    native_to_solver: bool
    files: dict[str, str]
    cells: int = Field(gt=0)
    points: int = Field(gt=0)
    manifest_semantic_sha256: str | None = None  # an OpenGrid mesh's manifest
    perf: dict[str, Any] | None = None  # that manifest's per-stage wall times and rates


class SolverCase(Strict):
    schema_version: Literal[1] = 1
    id: str
    physics: Literal["compressible_rans", "compressible_urans", "harmonic_balance"]
    frame: Frame
    boundaries: list[Boundary]
    measurement_planes: list[MeasurementPlane]
    mesh: MeshProvenance
    operating_condition: dict[str, float]
    method: dict[str, Any]

    @model_validator(mode="after")
    def unique_boundaries(self) -> SolverCase:
        names = [row.name for row in self.boundaries]
        if len(names) != len(set(names)):
            raise ValueError("boundary names must be unique")
        have = set(names)
        missing = [row.pair for row in self.boundaries if row.pair and row.pair not in have]
        if missing:
            raise ValueError(f"boundary pairs are missing: {missing}")
        return self

    @property
    def hash(self) -> str:
        payload = self.model_dump_json(exclude_none=True)
        return hashlib.sha256(payload.encode()).hexdigest()


class RawResult(Strict):
    schema_version: Literal[1] = 1
    case_hash: str
    solver: str
    solver_version: str
    image_or_binary: str
    exit_code: int
    completed: bool
    fields: dict[str, str]
    histories: dict[str, str]
    provenance: dict[str, Any] = Field(default_factory=dict)


def file_hashes(paths: list[Path], root: Path) -> dict[str, str]:
    return {
        path.relative_to(root).as_posix(): hashlib.sha256(path.read_bytes()).hexdigest()
        for path in sorted(paths)
    }


def write_case(path: Path, case: SolverCase) -> Path:
    """Write the manifest beside a CGNS mesh; the manifest hash is the interchange identity."""

    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps({**case.model_dump(mode="json"), "case_hash": case.hash}, indent=2) + "\n", encoding="utf-8")
    return path


def write_result(path: Path, result: RawResult) -> Path:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(result.model_dump_json(indent=2) + "\n", encoding="utf-8")
    return path


def write_cgns(path: Path, points: np.ndarray, cells: dict[str, np.ndarray]) -> str:
    """Write a neutral CGNS volume mesh; BC semantics live in the hash-bound case manifest beside it."""

    import meshio

    unsupported = set(cells) - {"tetra"}
    if unsupported or "tetra" not in cells:
        raise ValueError(f"the current CGNS writer supports tetra volume cells only, not {sorted(unsupported or cells)}")
    path.parent.mkdir(parents=True, exist_ok=True)
    meshio.write(path, meshio.Mesh(np.asarray(points, float), [(name, np.asarray(data, int)) for name, data in cells.items()]))
    return hashlib.sha256(path.read_bytes()).hexdigest()


def read_cgns(path: Path) -> tuple[np.ndarray, dict[str, np.ndarray]]:
    import meshio

    mesh = meshio.read(path)
    cells: dict[str, list[np.ndarray]] = {}
    for block in mesh.cells:
        cells.setdefault(block.type, []).append(np.asarray(block.data, int))
    return np.asarray(mesh.points, float), {name: np.vstack(blocks) for name, blocks in cells.items()}


def validate_cgns(path: Path) -> dict[str, Any]:
    points, cells = read_cgns(path)
    if points.ndim != 2 or points.shape[1] != 3 or not np.isfinite(points).all():
        raise ValueError("CGNS points must be finite xyz coordinates")
    supported = {"tetra": 4, "hexahedron": 8, "wedge": 6, "pyramid": 5}
    bad = [name for name, data in cells.items() if name in supported and (data.ndim != 2 or data.shape[1] != supported[name])]
    if bad or not any(name in supported and len(data) for name, data in cells.items()):
        raise ValueError(f"CGNS needs supported volume cells; malformed {bad}, have {sorted(cells)}")
    return {
        "sha256": hashlib.sha256(path.read_bytes()).hexdigest(),
        "points": len(points),
        "cells": {name: len(data) for name, data in cells.items()},
        "bbox_min": points.min(axis=0).tolist(),
        "bbox_max": points.max(axis=0).tolist(),
    }


def capability_report() -> dict[str, Any]:
    """No license inference: an executable is only a capability hint, never entitlement."""

    probes = {
        "cfx_turbogrid": ("cfx5solve", "cfx5pre", "turbogrid"),
        "fidelity_fine_turbo": ("fine", "autogrid5"),
        "turbostream": ("turbostream",),
        "dlr_trace": ("trace_cfd", "trace"),
    }
    commercial = {}
    for name, executables in probes.items():
        found = {exe: shutil.which(exe) for exe in executables}
        # macOS /usr/bin/trace is DTrace's user utility, never DLR TRACE.
        if found.get("trace") == "/usr/bin/trace":
            found["trace"] = None
        commercial[name] = {
            "executables": found,
            "installed": any(found.values()),
            "license": "unknown" if any(found.values()) else "unavailable",
            "scripted_setup": False,
            "raw_export": False,
        }
    return {
        "schema": 1,
        "host": os.uname().nodename,
        "commercial": commercial,
        "open": {
            "su2_8_5": {"qualified": True},
            "su2_8_6": {
                "digest": "sha256:e1206dad83a0b649dc34a3b45e77abf50a98c21c26564bf5e561d64eaf0a22fc",
                "qualified_for": ["cascade", "single_rotor"],
                "rejected_for": ["multizone_stage"],
            },
            "openfoam_2412": {"image": "opencfd/openfoam-default:2412", "native_mesh": "cfMesh cartesianMesh; OpenGrid for blade rows"},
        },
        "selection_gate": "choose a commercial pilot only after executable, entitlement, scripted setup and raw export all pass",
    }


def main() -> int:
    parser = argparse.ArgumentParser(prog="python -m opencad.sim.interchange")
    parser.add_argument("--out", type=Path, default=Path("results/_spikes/solver-capabilities.json"))
    args = parser.parse_args()
    args.out.parent.mkdir(parents=True, exist_ok=True)
    args.out.write_text(json.dumps(capability_report(), indent=2) + "\n", encoding="utf-8")
    print(args.out)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
