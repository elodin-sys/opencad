"""The general OpenFOAM mesher for fluid domains without blade rows: cfMesh's `cartesianMesh` (OpenCFD's integration-cfmesh
module, built into the OpenFOAM worker image from `docker/cfd-worker/cfmesh.Dockerfile`).

Every OpenFOAM domain without `blade_rows` meshes here (a simulation that declares `blade_rows` meshes with OpenGrid; a `mesher`
setting may only name this mesher, `cfmesh`). The case's surface is the domains stage's labelled patch STL in metres
(`constant/triSurface/fluid.stl`, one `solid <label>` per boundary, closed by the domains stage); `surfaceFeatureEdges` adds its feature edges (normals
more than `feature_angle_deg`, default 45, apart, and every patch border) to `fluid.fms`, and `cartesianMesh` builds a hex-dominant
mesh inside it (after merging surface vertices closer than `weld_mm`, default 0.01 mm, and dropping the triangles that
collapse; a surface with no such pair, or one already closed, is used byte for byte): interior cells `cell_mm` (`maxCellSize`), walls `surface_level` halvings finer (`level_<patch>` overrides a patch;
rotating walls one level finer still; thin gaps and small
features are refined automatically down to the finest wall size, cfMesh's `minCellSize`), refinement regions as cfMesh
object refinements (`n` halvings past the finest wall size, or a cylinder/box's absolute `surface_level` below cell_mm), and
`layers` boundary layers on the walls. cfMesh sizes are
powers of two below `maxCellSize`, so the ladder's factor scales every size together. The patch types follow the boundary roles
(`renameBoundary`). cartesianMesh runs with `mesh_threads` OpenMP threads pinned to as many cores (default 16), so its thread
counts are the same on every host (cfMesh otherwise sizes many loops by the host's cores). In parallel its counts repeat but
its points (by a fraction of a cell) and face lists can differ from run to run; only a serial run (mesh_threads 1) repeats.
Stock `checkMesh` then reads the mesh. A mesh it does not pass is rebuilt once with cfMesh's optimiser aimed
at stricter targets (non-orthogonality 55, skewness 1), then once with the thin-gap refinement one level finer, each held to
the same checkMesh; the attempt kept is recorded (`mesh_attempt`), and `require_mesh_ok` holds every level to `Mesh OK.`: with it
on, the Allrun stops after a mesh no attempt passes instead of solving on it."""

from __future__ import annotations

import math
from pathlib import Path
from typing import Any

import numpy as np

NAME = "cfmesh"
FEATURE_ANGLE_DEG = 45.0
MESH_THREADS = 16
WELD_MM = 0.01  # surface vertices closer than this are one point (cfMesh cannot fit a surface through micrometre slivers)
LOGS = ("log.surfaceFeatureEdges", "log.cartesianMesh", "log.checkMesh", "log.topoSet")

# Retries, each held to the same native checkMesh: cfMesh's optimiser aimed at stricter targets, then the thin-gap
# refinement one level finer. A mesh that passes on its first attempt is exactly the first attempt's mesh.
RETRIES = (
    "meshQualitySettings {{ maxNonOrthogonality 55; maxSkewness 1; }}",
    "minCellSize {half_min:.9g};",
)

MESH_SCRIPT = """    progress mesh
    rm -rf constant/polyMesh .cfmesh-retry log.cartesianMesh.retry* log.checkMesh.attempt*
    # cfMesh sizes many loops by the CPUs it may run on (3 x omp_get_num_procs threads), not by OMP_NUM_THREADS: on a 368-core
    # worker that is 1104 threads; pinned to mesh_threads cores it is the same on every host
    mesh_cpus=$(nproc 2> /dev/null || echo {threads})
    if [ "$mesh_cpus" -gt {threads} ]; then mesh_cpus={threads}; fi
    cartesian() {{
        if command -v taskset > /dev/null; then OMP_NUM_THREADS={threads} taskset -c 0-$((mesh_cpus - 1)) cartesianMesh
        else OMP_NUM_THREADS={threads} cartesianMesh; fi
    }}
    surfaceFeatureEdges -angle {angle:g} constant/triSurface/fluid.stl constant/triSurface/fluid.fms > log.surfaceFeatureEdges 2>&1
    cartesian > log.cartesianMesh 2>&1
    checkMesh > log.checkMesh 2>&1 || true
    attempt=0
    for retry in {retries}; do
        if grep -q "Mesh OK." log.checkMesh; then break; fi
        attempt=$retry
        mv log.checkMesh log.checkMesh.attempt$((retry - 1))
        rm -rf constant/polyMesh .cfmesh-retry
        mkdir -p .cfmesh-retry/constant
        cp -r system .cfmesh-retry/system
        cp system/meshDict.retry$retry .cfmesh-retry/system/meshDict
        cp -r constant/triSurface .cfmesh-retry/constant/triSurface
        (cd .cfmesh-retry && cartesian > ../log.cartesianMesh.retry$retry 2>&1)
        mv .cfmesh-retry/constant/polyMesh constant/polyMesh
        rm -rf .cfmesh-retry
        checkMesh > log.checkMesh 2>&1 || true
    done
    echo $attempt > mesh.attempt
    if [ {require_ok} -eq 1 ] && ! grep -q "Mesh OK." log.checkMesh; then
        echo "checkMesh did not report Mesh OK. on any of the $((attempt + 1)) cfMesh attempts; not solving (require_mesh_ok)" >&2
        exit 4
    fi
    topoSet > log.topoSet 2>&1
    cp mesh.request mesh.key
    if [ {procs} -gt 1 ] && [ ! -d processor0 ]; then decomposePar -force -copyZero > log.decomposePar 2>&1; fi"""


def mesh_script(procs: int, settings: dict[str, Any]) -> str:
    """Allrun's mesh step: features, cartesianMesh and checkMesh; while checkMesh does not report `Mesh OK.`, the next retry
    dictionary (system/meshDict.retry<n>) meshes again in a scratch copy of the case; the attempt that is kept is written to
    mesh.attempt (0 = the first). When no attempt passes and `require_mesh_ok` is on (the default), the step stops the Allrun
    (exit 4) before the mesh key is written, so nothing is solved on a mesh the consumer rejects anyway and a re-run meshes
    again. Then the MRF zone and the decomposition for the solve."""
    return MESH_SCRIPT.format(
        angle=feature_angle(settings),
        threads=mesh_threads(settings),
        procs=procs,
        retries=" ".join(str(i + 1) for i in range(len(RETRIES))),
        require_ok=int(settings.get("require_mesh_ok", True) is not False),
    )


def feature_angle(settings: dict[str, Any]) -> float:
    return float(settings.get("feature_angle_deg", FEATURE_ANGLE_DEG))


def mesh_threads(settings: dict[str, Any]) -> int:
    return max(1, int(settings.get("mesh_threads", MESH_THREADS)))


def _vec(v: Any) -> str:
    return "(" + " ".join(f"{float(x):.9g}" for x in v) + ")"


def _open_edges(triangles: np.ndarray) -> int:
    """Edges of a triangle-index array that do not have exactly two faces (open or non-manifold)."""
    edges = np.sort(np.concatenate([triangles[:, [0, 1]], triangles[:, [1, 2]], triangles[:, [2, 0]]]), axis=1)
    _, uses = np.unique(edges, axis=0, return_counts=True)
    return int((uses != 2).sum())


def weld(stl: Path, tol_m: float) -> dict[str, Any]:
    """Merge the surface's vertices closer than `tol_m` (the union of every k-d tree pair; each group keeps its root's
    coordinates), drop the triangles that collapse and rewrite the multi-solid STL, keeping each `solid <label>` region. Points
    a few micrometres apart (a CAD seam tessellated twice) give zero-quality triangles that cartesianMesh's surface fitting
    cannot use. Nothing is rewritten when no pair lies within the tolerance or when the surface is already closed (every edge
    has exactly two faces; `skipped` says so); a weld that leaves more edges without exactly two faces than the surface had is
    refused (both counts are recorded)."""
    from scipy.spatial import cKDTree

    labels: list[str] = []
    region: list[int] = []
    verts: list[tuple[float, float, float]] = []
    for line in stl.read_text(encoding="utf-8").splitlines():
        words = line.split()
        if not words:
            continue
        if words[0] == "solid":
            labels.append(words[1] if len(words) > 1 else "unnamed")
        elif words[0] == "vertex":
            verts.append((float(words[1]), float(words[2]), float(words[3])))
            if len(verts) % 3 == 0:
                region.append(len(labels) - 1)
    record: dict[str, Any] = {"tolerance_mm": tol_m / 1e-3, "pairs": 0, "merged_points": 0, "dropped_triangles": 0}
    if not verts or tol_m <= 0:
        return record
    unique, inverse = np.unique(np.asarray(verts), axis=0, return_inverse=True)
    pairs = cKDTree(unique).query_pairs(tol_m, output_type="ndarray")
    record["pairs"] = int(len(pairs))
    if not len(pairs):
        return record
    before = _open_edges(inverse.ravel().reshape(-1, 3))
    if not before:
        # a closed surface (the domains stage closes it by topology) is used as it is: close pairs there are the two sides
        # of a knife edge, which a distance weld would join into non-manifold edges
        record.update(open_edges_before=0, open_edges_after=0, skipped="closed surface")
        return record
    parent = np.arange(len(unique))

    def find(i: int) -> int:
        while parent[i] != i:
            parent[i] = parent[parent[i]]
            i = parent[i]
        return int(i)

    for a, b in pairs:
        ra, rb = find(int(a)), find(int(b))
        if ra != rb:
            parent[max(ra, rb)] = min(ra, rb)
    root = np.array([find(i) for i in range(len(unique))])
    tri = root[inverse.ravel()].reshape(-1, 3)
    keep = (tri[:, 0] != tri[:, 1]) & (tri[:, 1] != tri[:, 2]) & (tri[:, 0] != tri[:, 2])
    kept, regions = tri[keep], np.asarray(region)[keep]
    after = _open_edges(kept)
    record.update(open_edges_before=before, open_edges_after=after)
    if after > before:
        raise ValueError(
            f"welding {stl.name} at {tol_m / 1e-3:g} mm leaves {after} edges without exactly two faces (it had {before}); "
            "set weld_mm below the surface's smallest feature"
        )
    lines = []
    for r, label in enumerate(labels):
        lines.append(f"solid {label}")
        for t in kept[regions == r]:
            a, b, c = unique[t]
            n = np.cross(b - a, c - a)
            n = n / (np.linalg.norm(n) or 1.0)
            lines += [f"  facet normal {n[0]:.6e} {n[1]:.6e} {n[2]:.6e}", "    outer loop"]
            lines += [f"      vertex {v[0]:.9e} {v[1]:.9e} {v[2]:.9e}" for v in (a, b, c)]
            lines += ["    endloop", "  endfacet"]
        lines.append(f"endsolid {label}")
    stl.write_text("\n".join(lines) + "\n", encoding="utf-8")
    record.update(
        merged_points=int((root != np.arange(len(unique))).sum()),
        dropped_triangles=int((~keep).sum()),
        triangles={label: int((regions == r).sum()) for r, label in enumerate(labels)},
    )
    return record


def region_entries(
    sim: Any, geom: Any, rotor: str | None, levels: dict[str, int], finest_mm: float, cell_mm: float
) -> tuple[str, float, dict[str, Any]]:
    """cfMesh objectRefinements for the regions a level refines: `n` halvings past the finest surface cells (`finest_mm`), or a
    cylinder/box's absolute `surface_level` halvings below the interior `cell_mm`. Returns the entries, their volume in cells at that
    size (for the memory estimate) and a record of each."""
    from opencad.sim.openfoam import MM, tip_band

    text, cells, placed = "", 0.0, {}
    for name, n in sorted(levels.items()):
        reg = next(r for r in sim.regions if r.name == name)
        absolute = getattr(reg, "surface_level", None) if reg.shape in ("cylinder", "box") else None
        h = finest_mm / 2**n if absolute is None else cell_mm / 2**absolute
        if reg.shape == "rotor_tip":
            o, ax, r_tip, t0, t1 = tip_band(geom, reg.body or rotor, reg.inside_mm)
            p1, p2 = o + (t0 - reg.axial_margin_mm) * ax, o + (t1 + reg.axial_margin_mm) * ax
            r_out, r_in = r_tip + reg.outside_mm, max(0.0, r_tip - reg.inside_mm)
            text += (
                f"    {name} {{ type hollowCone; cellSize {h * MM:.9g}; p0 {_vec(p1 * MM)}; p1 {_vec(p2 * MM)}; "
                f"radius0_Inner {r_in * MM:.9g}; radius0_Outer {r_out * MM:.9g}; "
                f"radius1_Inner {r_in * MM:.9g}; radius1_Outer {r_out * MM:.9g}; }}\n"
            )
            vol = math.pi * (r_out**2 - r_in**2) * float(np.linalg.norm(p2 - p1))
            placed[name] = {
                "shape": reg.shape,
                "tip_radius_mm": r_tip,
                "radii_mm": [r_in, r_out],
                "axial_mm": [t0 - reg.axial_margin_mm, t1 + reg.axial_margin_mm],
            }
        elif reg.shape == "cylinder":
            p1, p2 = np.asarray(reg.point1, float), np.asarray(reg.point2, float)
            text += (
                f"    {name} {{ type cone; cellSize {h * MM:.9g}; p0 {_vec(p1 * MM)}; p1 {_vec(p2 * MM)}; "
                f"radius0 {reg.radius * MM:.9g}; radius1 {reg.radius * MM:.9g}; }}\n"
            )
            vol = math.pi * reg.radius**2 * float(np.linalg.norm(p2 - p1))
            placed[name] = {"shape": reg.shape}
        else:
            lo, hi = np.asarray(reg.min, float), np.asarray(reg.max, float)
            size = hi - lo
            text += (
                f"    {name} {{ type box; cellSize {h * MM:.9g}; centre {_vec((lo + hi) / 2 * MM)}; "
                f"lengthX {size[0] * MM:.9g}; lengthY {size[1] * MM:.9g}; lengthZ {size[2] * MM:.9g}; }}\n"
            )
            vol = float(np.prod(size))
            placed[name] = {"shape": reg.shape}
        cells += vol / h**3
        placed[name].update(cell_mm=h, volume_mm3=vol)
    return text, cells, placed


def case(
    case_dir: Path,
    *,
    sim: Any,
    geom: Any,
    fluid: str,
    rotor: str | None,
    cell_mm: float,
    regions: dict[str, int] | None,
) -> dict[str, Any]:
    """The cfMesh route's mesh inputs (constant/triSurface/fluid.stl, system/meshDict) and their record."""
    from opencad.sim.openfoam import MM, _write, scaled_stl

    roles = {
        b.name: b.role
        for b in geom.contract.boundaries
        if b.body == fluid and getattr(b, "select", None) != "mesh_patch"
    }
    areas: dict[str, float] = {}
    counts = scaled_stl(
        geom.actx.results_dir / "boundaries" / f"{fluid}.stl",
        case_dir / "constant" / "triSurface" / "fluid.stl",
        areas=areas,
    )
    welded = weld(case_dir / "constant" / "triSurface" / "fluid.stl", float(sim.settings.get("weld_mm", WELD_MM)) * MM)
    counts = {**counts, **welded.pop("triangles", {})}
    missing = [lab for lab in roles if lab not in counts]
    if missing or "unassigned" in counts:
        raise ValueError(f"patch STL regions {sorted(counts)} do not match the fluid boundaries {sorted(roles)}")
    signed, dropped = areas.pop("_signed_volume", 0.0), int(areas.pop("_dropped", 0))
    if signed <= 0:
        raise ValueError(
            f"the fluid surface {fluid}.stl encloses {signed:.3g} m3: its triangles face inward or it is open"
        )
    fl = geom.fluid(fluid) or {}
    moving = ("rotating_wall", "moving_wall")
    rotating = [lab for lab, r in roles.items() if r in moving]
    walls = [lab for lab, r in roles.items() if r not in ("inlet", "outlet", *moving)]
    surface_level = int(sim.settings.get("surface_level", 1))
    patch_levels = {
        lab: int(sim.settings.get(f"level_{lab}", surface_level)) + (1 if roles[lab] in moving else 0) for lab in roles
    }
    patch_mm = {lab: cell_mm / 2**level for lab, level in patch_levels.items()}
    wall_mm = cell_mm / 2**surface_level
    finest_mm = min(patch_mm.values(), default=wall_mm)
    local = "\n".join(
        f"    {lab} {{ cellSize {patch_mm[lab] * MM:.9g}; }}" for lab in roles if patch_levels[lab] != surface_level
    )
    objects, region_cells, placed = region_entries(sim, geom, rotor, regions or {}, finest_mm, cell_mm)
    n_layers = int(sim.settings.get("layers", 0))
    first_layer_mm = float(sim.settings["first_layer_mm"]) if n_layers and "first_layer_mm" in sim.settings else None
    expansion = float(sim.settings.get("layer_expansion", 1.2))
    layer_patches = "\n".join(
        f"        {lab} {{ nLayers {n_layers}; thicknessRatio {expansion:g};"
        + (f" maxFirstLayerThickness {first_layer_mm * MM:.9g};" if first_layer_mm is not None else "")
        + " allowDiscontinuity 0; }"
        for lab in walls + rotating
    )
    layers = (
        f"boundaryLayers\n{{\n    nLayers 0;\n    optimiseLayer 1;\n    patchBoundaryLayers\n    {{\n{layer_patches}\n    }}\n}}\n"
        if n_layers
        else ""
    )
    rename = "\n".join(
        f"        {lab} {{ newName {lab}; type {'patch' if r in ('inlet', 'outlet') else 'wall'}; }}"
        for lab, r in roles.items()
    )
    wall_cells = sum(areas.get(lab, 0.0) / MM**2 / patch_mm[lab] ** 2 for lab in walls + rotating)
    cells_estimate = float(fl.get("volume") or 0.0) / cell_mm**3 + 3.0 * wall_cells * (1 + n_layers / 3) + region_cells
    mesh_dict = (
        f"""
// opencad cfMesh: surfaceFeatureEdges -angle {feature_angle(sim.settings):g}; cartesianMesh with {mesh_threads(sim.settings)} OpenMP threads
surfaceFile "constant/triSurface/fluid.fms";
maxCellSize {cell_mm * MM:.9g};
boundaryCellSize {wall_mm * MM:.9g};
minCellSize {finest_mm * MM:.9g};
localRefinement
{{
{local}
}}
objectRefinements
{{
{objects}}}
{layers}renameBoundary
{{
    newPatchNames
    {{
{rename}
    }}
}}
"""
    )
    _write(case_dir / "system" / "meshDict", "dictionary", "meshDict", mesh_dict)
    for i, retry in enumerate(RETRIES, start=1):
        _write(
            case_dir / "system" / f"meshDict.retry{i}",
            "dictionary",
            "meshDict",
            mesh_dict + "\n// opencad cfMesh retry " + str(i) + "\n" + retry.format(half_min=finest_mm * MM / 2) + "\n",
        )
    return {
        "mesher": NAME,
        "cell_mm": cell_mm,
        "surface_level": surface_level,
        "wall_cell_mm": wall_mm,
        "patch_cell_mm": patch_mm,
        "min_cell_mm": finest_mm,
        "layers": n_layers,
        "cells_estimate": round(cells_estimate),
        "fluid_signed_volume_m3": signed,
        "degenerate_facets_dropped": dropped,
        "weld": welded,
        "patches": roles,
        "refinement_regions": placed,
        "patch_area_m2": {lab: float(areas.get(lab, 0.0)) for lab in roles},
        "regions": counts,
        "layer_sizing": ("physical" if first_layer_mm is not None else "relative") if n_layers else "none",
        "first_layer_mm": first_layer_mm,
        "feature_angle_deg": feature_angle(sim.settings),
        "mesh_threads": mesh_threads(sim.settings),
    }
