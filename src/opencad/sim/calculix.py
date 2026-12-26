"""CalculiX adapter (the ccx bundled with FreeCAD, `OPENCAD_CCX`): gmsh tetrahedra (C3D10), SI units, one analysis per
refinement level, results parsed from the .dat file.

thermal_transient, `settings.source: friction_brake`: a vehicle decelerating from `initialSpeed` at `deceleration` between
`brakeStart` and `brakeEnd` puts P(t) = vehicleMass v(t) a(t) / brakeCount into each brake. The disc share (Charron's
effusivity ratio unless `discHeatFraction` is given) is spread over the band of the disc's contact face that the pad sweeps
(ring-averaged: the pad's passes are faster than conduction across the band); the pad share goes into the pad's contact face.
Every other face except `symmetry` boundaries loses heat by forced convection (flat plate, U = v(t)) and radiation.
structural_static: fixed boundaries, centrifugal load from the body's drive speed, `pressure.<boundary>` loads.
modal: fixed boundaries, `settings.modes` natural frequencies."""

from __future__ import annotations

import copy
import math
import os
import re
import subprocess
import time
from itertools import pairwise
from pathlib import Path
from typing import Any

import numpy as np

from opencad.assembly.joints import chain
from opencad.sim import FORMAL_ORDER, failed, observable, predict, refinement, study, unavailable


def _studies(sim: Any, obs: list[Any], levels: dict[str, list[float]]) -> tuple[dict[str, Any], dict[str, Any] | None]:
    """Observable rows and the refinement verdict of a global ladder (every level computed, in the declared order)."""
    factors = [lv.factor for lv in sim.levels()]
    tol = float(sim.settings.get("refinement_tolerance", 0.05))
    studies, out = {}, {}
    for ob in obs:
        rows = [{"label": f"{f:g}", "factor": f, "value": v} for f, v in zip(factors, levels.get(ob.id) or [])]
        studies[ob.id] = study(rows, expected=len(factors), tolerance=tol, formal_order=float(sim.settings.get("formal_order", FORMAL_ORDER)))
        out[ob.id] = predict(rows, studies[ob.id], ob.unit, ob.case)
    return out, (refinement(studies, tol) if len(factors) > 1 else None)

DOC = """`calculix` — physics thermal_transient | structural_static | modal (gmsh C3D10 on the placed bodies, SI units):
- thermal_transient needs settings.source: friction_brake; bodies [disc, pad] (settings.disc / settings.pad; the disc is on a rotating joint).
  Inputs: vehicleMass (kg), initialSpeed (m/s), deceleration (m/s2, positive), brakeStart, brakeEnd, endTime (s), brakeCount (brakes sharing
  the vehicle's heat), ambientTemperature and initialTemperature (K), <body>.density, <body>.conductivity, <body>.specificHeat,
  <body>.emissivity for both bodies, and filmCoefficient (W/m2K) or airConductivity, airDensity, airSpecificHeat, airViscosity (Pa s),
  convectionLength (m) for flat-plate forced convection at the vehicle speed; optional discHeatFraction (default: Charron's effusivity
  ratio); wheelRadius (m) adds the moving-source flash rise under the pad to the ring-averaged field (settings.flash: false omits it).
  Boundaries: one `contact` boundary on each body; `symmetry` boundaries are insulated; every other face convects and radiates.
  Settings: end_time, time_step (s), mesh_size_mm, contact_mesh_size_mm, line_radius_mm. Quantities: max_temperature (observable.body),
  time_of_max_temperature, line_max_temperature (observable.line), temperature (observable.location), produced_heat, stored_heat,
  dissipated_heat (J), hotspot_radius (unit m or mm).
- structural_static: one body; inputs <body>.youngsModulus (Pa), <body>.poissonRatio, <body>.density, pressure.<boundary> (Pa); `fixed`
  boundaries clamp; centrifugal load at each observable's case speed (the drive's case_value read from that case, else the drive's
  reference speed; an observable without a case uses the first of sim.cases), one solve per distinct speed. Quantities:
  max_displacement, displacement (location), tip_radial_displacement (the largest outward radial displacement about the rotating
  joint's axis within settings.tip_band_mm, default 0.5, of the outer radius: tip-clearance growth), mm; max_von_mises and
  max_von_mises_away_from_clamp (excluding elements touching a clamped node), Pa or MPa, at integration points; each run records
  both peaks and their element centroids. Settings: mesh_size_mm, solver, timeout_s (per ccx run, default 7200);
  fixed_frame: cylindrical with fixed_dofs (1 radial, 2 tangential, 3 axial about the rotating joint) holds only those components,
  e.g. [2, 3] for a bore free to grow. settings.supports {<fixed boundary>: {dofs, toward, half_angle_deg, line}} holds each
  boundary its own way in that frame, for a hinge that turns and a roller that carries on a line: dofs as above (3 only on the
  face's axial middle), toward [x, y, z] with half_angle_deg keeps the nodes on that side of the axis (the loaded side of a
  bore), line near | far keeps the edge of the face nearest to or farthest from the axis, spread: true holds the face's mean
  instead of its nodes, one mean on each side of its axial middle: a load spread evenly over a narrow contact that may still
  tilt. A line is a logarithmic singularity whose displacement grows with every finer mesh; a spread contact settles. Every
  fixed boundary must be listed.
- modal: as structural_static without loads; settings.modes; quantities natural_frequency_<k> (Hz).
- Both: settings.cyclic_sectors N models one of N identical sectors about the body's rotating joint (a blisk: N blades) with
  *CYCLIC SYMMETRY MODEL, cut where a half-plane crosses the least material (settings.cyclic_phase_deg fixes the angle); a static
  is then the nodal-diameter-0 solution (loads that repeat every sector); a modal run solves settings.nodal_diameters [min, max]
  (default 0 to N/2) with `modes` modes each. A modal ladder sweeps that range on its coarsest level; finer levels solve the
  coarsest minimum's nodal diameter and its neighbours (the two nearest at an end, within the configured range).
  settings.cyclic_full_sweep: true keeps the full sweep at every level; single-level runs and static cases are unchanged.
  Each cyclic modal run records its solved diameters and, when narrowed, the coarsest level and its per-diameter minima;
  reuse keys include the selected range. natural_frequency_k counts the whole wheel's modes among the solved diameters."""

DOC += """
- structural_static, also with thermal_static: settings.stress_at integration_points (default) | surface says where max_von_mises and
  max_von_mises_away_from_clamp are read. The integration points lie inside the elements, so under a surface with a steep gradient they
  read low, by less on a finer mesh. surface carries each element's stress components from its integration points to its nodes, averages
  them over the elements that share a node (across a cyclic cut too) and takes the largest von Mises of the averaged components; a
  mid-edge node lies between two corners and never exceeds both. Away from the clamp: no node of an element that touches a clamped node.
  The run then records both peaks, their places and reading_depth_mm, how far the integration point lies under the surface. The deck is
  the same for both, so a finished level is read again from its job.inp and job.dat, not solved again. Creep screens keep to the
  integration points.
- settings.surface_mesh {<boundary>: {size_mm: h}} (static and modal): elements of size h at refinement factor 1 on that named
  boundary, growing to mesh_size_mm away from it; the ladder refines both together. For a fillet or bore that the general mesh is too
  coarse to resolve. Name the face the peak lies on or beside.
- pressure.<boundary> with cyclic_sectors: the load is the pressure on the whole ring, F / A for a ring that carries F.
- structural_static with settings.thermal_static: true: one full body; steady conduction followed by small-strain static elasticity.
  Inputs <body>.conductivity (W/mK), youngsModulus (Pa), poissonRatio (1), thermalExpansion (1/K), referenceTemperature (K);
  temperature.<boundary> (K), or filmCoefficient.<boundary> (W/m2K) and sinkTemperature.<boundary> (K). Unspecified faces are insulated.
  Existing fixed boundaries, pressure.<boundary> and case centrifugal loads apply. Quantities max_temperature (K), max_von_mises
  (Pa or MPa), max_displacement/displacement (m or mm). Creep inputs <body>.larsonMillerConstant (1) and indexed
  <body>.larsonMiller.<i>.stress (Pa), .parameter (K, unscaled), each with source and stated/measured provenance.
  Larson and Miller (1952), A Time-Temperature Relationship for Rupture and Creep Stresses, doi:10.1115/1.4015909:
  P=T_K*(C+log10(t_hours)); piecewise linear P versus log10(stress_Pa), no extrapolation. Quantities larson_miller_parameter (K),
  creep_life_hours (h), evaluated at the hottest integration point with von Mises >= settings.creep_stress_fraction (default .8)
  of peak. This is a rupture screen, not creep deformation. Inputs' independent standard uncertainties are propagated by centered
  perturbations on the finest mesh (u_input); failed perturbations leave uncertainty unavailable with reasons.
- modal settings.engine_orders: positive integers; settings.speed_key (default speedRpm) selects rpm from sim.cases.
  Campbell: constant unloaded modal frequencies, crossing rpm=60*f/order; margin=min distance from operating rpm interval to
  each crossing divided by crossing rpm (zero if inside). Per-case margins use the case rpm. Quantity campbell_margin (1).
  Per-level Campbell families and diagram series report every computed family; enabling this check disables cyclic sweep narrowing.
- settings.solver: pardiso runs ccx with Intel MKL PARDISO from settings.image (default opencad/calculix-pardiso:2.22, linux/amd64,
  under Rosetta on Apple silicon) via opencad.sim.runtime; no automatic fallback. settings.container_solver: spooles explicitly
  selects the image's SPOOLES fallback. Other solver settings retain host ccx. The container gets the solver's threads (8 at
  most) and settings.memory (e.g. 16G), else a request from the deck's node count (8 GB at least, capped by
  OPENCAD_FEA_MEMORY_CAP_GB, 40); a run killed for memory is retried once at twice the request."""

ASSUMPTIONS = [
    "Steady heat conduction with constant isotropic conductivity and prescribed film coefficients; unspecified faces are insulated.",
    "One-way thermal-to-elastic coupling, constant isotropic expansion and elastic properties, small displacement and no plasticity.",
    "Larson-Miller life is a screening estimate using local von Mises stress and the supplied material curve, with no extrapolation.",
    "Campbell lines use unloaded frequencies independent of speed; centrifugal stiffening, gyroscopic splitting and damping are omitted.",
]


def _input_record(iv: Any) -> dict[str, Any]:
    return {k: getattr(iv, k, None) for k in ("value", "unit", "provenance", "source", "formula", "rationale", "uncertainty")}


CCX = os.environ.get("OPENCAD_CCX", "/Applications/FreeCAD.app/Contents/Resources/bin/ccx")
SIGMA = 5.670374419e-8
MM = 1e-3
SMOOTH_S = 0.1  # half-width of the speed-corner smoothing (COMSOL's 0.2 s transition zone)
ITERATIVE_NODES = 200_000  # past this a static deck uses ITERATIVE CHOLESKY: SPOOLES ran a 0.9 M-node blisk out of 64 GB


def available() -> bool:
    return Path(CCX).exists()


def version() -> str:
    try:
        out = subprocess.run([CCX, "-v"], capture_output=True, text=True, timeout=30, check=False).stdout
    except (OSError, subprocess.TimeoutExpired):
        return "unknown"
    m = re.search(r"Version\s+([\d.]+)", out)
    return m.group(1) if m else out.strip()[:40]


# ---------------------------------------------------------------------------------------------------------------- input deck

def _set(body: str) -> str:
    return f"E{re.sub(r'[^A-Za-z0-9]', '', body).upper()}"


def deck_mesh(mesh: Any) -> list[str]:
    lines = ["*HEADING", "opencad", "*NODE, NSET=NALL"]
    lines += [f"{int(n)},{x:.9e},{y:.9e},{z:.9e}" for n, (x, y, z) in zip(mesh.ids, mesh.nodes * MM)]
    for body, el in mesh.elements.items():
        lines.append(f"*ELEMENT, TYPE={'C3D10' if el.shape[1] == 10 else 'C3D4'}, ELSET={_set(body)}")
        lines += [f"{int(e)}," + ",".join(str(int(n)) for n in row) for e, row in zip(mesh.elem_ids[body], el)]
    return lines


def deck_material(body: str, props: dict[str, float]) -> list[str]:
    name = f"M{_set(body)[1:]}"
    out = [f"*MATERIAL, NAME={name}"]
    if "density" in props:
        out += ["*DENSITY", f"{props['density']:.9e}"]
    if "conductivity" in props:
        out += ["*CONDUCTIVITY", f"{props['conductivity']:.9e}"]
    if "specificHeat" in props:
        out += ["*SPECIFIC HEAT", f"{props['specificHeat']:.9e}"]
    if "youngsModulus" in props:
        out += ["*ELASTIC", f"{props['youngsModulus']:.9e},{props.get('poissonRatio', 0.3):.6f}"]
    if "thermalExpansion" in props:
        out += [f"*EXPANSION, ZERO={props['referenceTemperature']:.9e}", f"{props['thermalExpansion']:.9e}"]
    return out + [f"*SOLID SECTION, ELSET={_set(body)}, MATERIAL={name}"]


PARDISO_IMAGE = "opencad/calculix-pardiso:2.22"  # docker/calculix-pardiso (MKL has no arm64 build)


def _container_solver(sim: Any) -> bool:
    return str(sim.settings.get("solver", "")).lower() == "pardiso"


def _solver(sim: Any, nodes: int = 0) -> str | None:
    selected = sim.settings.get("solver")
    if _container_solver(sim):
        selected = str(sim.settings.get("container_solver", "pardiso")).upper()
        if selected not in ("PARDISO", "SPOOLES"):
            raise ValueError("container_solver must be pardiso or spooles")
    return str(selected).upper() if selected else ("ITERATIVE CHOLESKY" if nodes > ITERATIVE_NODES else None)


def _execute(sim: Any, work: Path, deck: list[str]) -> dict[str, Any]:
    default_timeout = float(os.environ.get("OPENCAD_CCX_TIMEOUT_S", "14400"))
    kwargs = {"timeout": float(sim.settings.get("timeout_s", default_timeout))}
    if _container_solver(sim):
        kwargs.update(solver="pardiso", image=str(sim.settings.get("image", PARDISO_IMAGE)), memory=sim.settings.get("memory"))
    return run_ccx(work, deck, **kwargs)


AZURE_IMAGE = os.environ.get(  # the PARDISO image without its built-in limit of four threads
    "OPENCAD_FEA_AZURE_IMAGE",
    "opencadhpc65eca3.azurecr.io/calculix-pardiso@sha256:204c93577ff4a8d3eea2623c29db52e467c39adb4c08203550bf3f4a0e41f34c")
FEA_MEMORY_CAP_GB = float(os.environ.get("OPENCAD_FEA_MEMORY_CAP_GB", "40.0"))  # this host's container budget


def _deck_nodes(deck: list[str]) -> int:
    """Data lines of the deck's *NODE blocks."""
    n, on = 0, False
    for line in deck:
        if line.startswith("**"):
            continue
        if line.startswith("*"):
            on = line.split(",")[0].strip().upper() == "*NODE"
        elif on and line.strip():
            n += 1
    return n


def _needed_gb(nodes: int) -> float:
    """PARDISO's factor of a solid mesh grows about as nodes^(4/3); 88.6 k C3D8I nodes failed in 2 GB and solved in 4 GB, so
    the request is half again that estimate, at least 8 GB."""
    return max(8.0, float(math.ceil(1.5 * 4.0 * (max(nodes, 1) / 88.6e3) ** (4 / 3))))


def _container_memory_gb(nodes: int) -> float:
    return min(FEA_MEMORY_CAP_GB, _needed_gb(nodes))


def _run_remote(work: Path, hosts: str, timeout: float) -> dict[str, Any]:
    """One deck on one whole Azure machine, for meshes whose factor does not fit this host. The deck stays here; results and log come back."""
    from opencad.sim import remote

    threads = "MKL_NUM_THREADS=64 CCX_NPROC_EQUATION_SOLVER=64 OMP_NUM_THREADS=64 CCX_NPROC_RESULTS=32 CCX_NPROC_STIFFNESS=32 OPENBLAS_NUM_THREADS=1"
    (work / "run.sh").write_text(f"set -e\ncd /case\nulimit -s unlimited\nexport {threads}\nexec ccx -i job\n", encoding="utf-8")
    quiet = {"preprocess_s": timeout, "first_iteration_s": timeout, "no_progress_s": timeout}  # ccx is silent while it factorises
    job = {"case_dir": work, "image": AZURE_IMAGE, "argv": ["bash", "/case/run.sh"], "cpus": None, "memory": None, "timeout": timeout,
           "log": work / "ccx.log", "pull": ["job.dat", "job.frd", "job.sta", "job.cvg"], "exclude": ["job.inp"],
           "monitor": {"solver": "calculix", "simulation": work.name}, "watchdog": quiet}
    out = remote.run_many([job], hosts)[0]
    host = out.get("host") or {}
    return {k: out.get(k) for k in ("code", "runtime", "image", "digest", "command")} | {"log": str(work / "ccx.log"), "host": {k: host.get(k) for k in ("region", "size", "vm")}}


def run_ccx(work: Path, deck: list[str], *, timeout: float = 7200, solver: str | None = None,
            image: str = PARDISO_IMAGE, memory: str | None = None) -> dict[str, Any]:
    """Keep every deck and log; the PARDISO image runs through the container runtime with the host's threads and a memory
    request from the deck's size (`memory` overrides it; a run killed for memory is retried once at twice the request, up to
    the cap) and records its digest. With OPENCAD_FEA_HOSTS set (an Azure host spec), a deck that needs more than the cap goes there."""
    work.mkdir(parents=True, exist_ok=True)
    (work / "job.inp").write_text("\n".join(deck) + "\n", encoding="utf-8")
    (work / "job.dat").unlink(missing_ok=True)
    t0 = time.time()
    threads = str(min(8, os.cpu_count() or 2))
    env = {"OMP_NUM_THREADS": threads, "MKL_NUM_THREADS": threads, "CCX_NPROC_EQUATION_SOLVER": threads, "OPENBLAS_NUM_THREADS": "1"}
    extra: dict[str, Any] = {}
    try:
        if str(solver).lower() == "pardiso":
            from opencad.sim import runtime

            nodes = _deck_nodes(deck)
            gb = _container_memory_gb(nodes)
            hosts = os.environ.get("OPENCAD_FEA_HOSTS", "").strip()
            remote = bool(hosts) and _needed_gb(nodes) > FEA_MEMORY_CAP_GB
            if remote:
                extra = _run_remote(work, hosts, timeout)
                code = extra["code"]
            for _ in range(0 if remote else 2):
                request = memory or f"{gb:g}G"
                extra = runtime.run(image, ["ccx", "-i", "job"], mounts={work.resolve(): "/work"}, workdir="/work",
                                    env=env, timeout=timeout, log=work / "ccx.log", platform="linux/amd64",
                                    cpus=int(threads), memory=request)
                extra["memory"] = request
                code = extra["code"]
                if code != 137 or memory or gb >= FEA_MEMORY_CAP_GB:
                    break
                gb = min(FEA_MEMORY_CAP_GB, 2 * gb)
        else:
            with (work / "ccx.log").open("w", encoding="utf-8") as fh:
                code = subprocess.run([CCX, "-i", "job"], cwd=work, stdout=fh, stderr=subprocess.STDOUT,
                                      timeout=timeout, env={**os.environ, **env}, check=False).returncode
    except subprocess.TimeoutExpired:
        code = 124
    except (OSError, RuntimeError) as exc:
        code = 127
        (work / "ccx.log").write_text(str(exc), encoding="utf-8")
    log = (work / "ccx.log").read_text(encoding="utf-8", errors="replace")
    ok = code == 0 and (work / "job.dat").exists() and "*ERROR" not in log
    return {**extra, "ok": ok, "code": code, "seconds": round(time.time() - t0, 1), "log_tail": log[-1500:] if not ok else ""}


def parse_dat(path: Path, what: str) -> dict[float, dict[int, np.ndarray]]:
    """Blocks of `<what> for set ... and time T` -> {time: {node or element: values}}."""
    out: dict[float, dict[int, np.ndarray]] = {}
    cur: dict[int, np.ndarray] | None = None
    head = re.compile(rf"^\s*{what}.*time\s+([-+0-9.Ee]+)")
    for line in path.read_text(encoding="utf-8", errors="replace").splitlines():
        m = head.match(line)
        if m:
            cur = out.setdefault(float(m.group(1)), {})
            continue
        if cur is None:
            continue
        parts = line.split()
        if not parts:
            continue
        if parts[-1] == "L":  # a node under *TRANSFORM printed in its local system
            parts = parts[:-1]
        try:
            cur[int(parts[0])] = np.asarray([float(x) for x in parts[1:]], float)
        except ValueError:
            cur = None
    return out


def parse_frequencies(path: Path) -> list[float]:
    text = path.read_text(encoding="utf-8", errors="replace")
    block = text.split("E I G E N V A L U E   O U T P U T", 1)
    if len(block) < 2:
        return []
    freqs = []
    for line in block[1].splitlines():
        parts = line.split()
        if len(parts) >= 4 and parts[0].isdigit():
            try:
                freqs.append(float(parts[3]))
            except ValueError:
                continue
        elif freqs and not parts:
            break
    return freqs


# ------------------------------------------------------------------------------------------------------------- shared pieces

def _labels(geom: Any, bodies: list[str]) -> dict[str, dict[str, list[dict[str, Any]]]]:
    out: dict[str, dict[str, list[dict[str, Any]]]] = {}
    for b in bodies:
        for f in geom.boundaries(b).get("faces") or []:
            if f.get("label"):
                out.setdefault(b, {}).setdefault(f["label"], []).append(f)
    return out


def _roles(geom: Any, body: str) -> dict[str, str]:
    return {b.name: b.role for b in geom.contract.boundaries if b.body == body}


def _props(sim: Any, body: str, keys: tuple[str, ...]) -> dict[str, float]:
    out = {}
    for k in keys:
        iv = sim.inputs.get(f"{body}.{k}")
        if iv is not None:
            out[k] = float(iv.value)
    return out


def _v(sim: Any, key: str, default: float | None = None) -> float:
    if key in sim.inputs:
        return float(sim.inputs[key].value)
    if default is None:
        raise KeyError(f"simulation {sim.id}: input {key!r} is missing")
    return default


def _quadratic_weights(n: int) -> np.ndarray:
    """Integration weights of the element's nodal values over its volume (linear: 1/4 each; quadratic: -1/20 corners, 1/5 edges)."""
    return np.full(4, 0.25) if n == 4 else np.array([-0.05] * 4 + [0.2] * 6)


# --------------------------------------------------------------------------------------------------------- friction brake

def smoothstep(x: np.ndarray) -> np.ndarray:
    x = np.clip(x, 0.0, 1.0)
    return x * x * x * (x * (6 * x - 15) + 10)


def brake_history(sim: Any, t: np.ndarray) -> dict[str, np.ndarray]:
    """Vehicle speed, deceleration and per-brake heat rate on the time grid (C2-smoothed corners)."""
    v0, dec = _v(sim, "initialSpeed"), _v(sim, "deceleration")
    ts, te = _v(sim, "brakeStart"), _v(sim, "brakeEnd")
    m, n = _v(sim, "vehicleMass"), _v(sim, "brakeCount", 1.0)
    on = smoothstep((t - (ts - SMOOTH_S)) / (2 * SMOOTH_S)) - smoothstep((t - (te - SMOOTH_S)) / (2 * SMOOTH_S))
    a = -abs(dec) * on
    v = v0 + np.concatenate([[0.0], np.cumsum((a[1:] + a[:-1]) / 2 * np.diff(t))])
    power = np.maximum(0.0, -m * v * a / n)
    return {"t": t, "v": v, "a": a, "power": power}


def film_coefficient(sim: Any, speed: np.ndarray) -> np.ndarray:
    """Averaged flat-plate forced convection (Churchill-Ozoe laminar, Re <= 5e5; turbulent above), or a constant filmCoefficient."""
    if "filmCoefficient" in sim.inputs:
        return np.full_like(speed, _v(sim, "filmCoefficient"))
    k, rho, cp, mu, length = (_v(sim, x) for x in ("airConductivity", "airDensity", "airSpecificHeat", "airViscosity", "convectionLength"))
    pr = cp * mu / k
    re_ = np.maximum(rho * np.abs(speed) * length / mu, 1e-9)
    lam = 2 * k / length * 0.3387 * pr ** (1 / 3) * np.sqrt(re_) / (1 + (0.0468 / pr) ** (2 / 3)) ** 0.25
    turb = 2 * k / length * pr ** (1 / 3) * (0.037 * re_ ** 0.8 - 871)
    return np.where(re_ <= 5e5, lam, turb)


def charron(sim: Any, disc: str, pad: str) -> float:
    if "discHeatFraction" in sim.inputs:
        return _v(sim, "discHeatFraction")
    e = {b: math.sqrt(_v(sim, f"{b}.conductivity") * _v(sim, f"{b}.density") * _v(sim, f"{b}.specificHeat")) for b in (disc, pad)}
    return e[disc] / (e[disc] + e[pad])


def pad_footprint(points: np.ndarray, o: np.ndarray, ax: np.ndarray, bins_mm: float = 1.0) -> dict[str, Any]:
    """The pad contact face in polar coordinates about the disc axis: per radius bin the angular span (relative to the pad's
    centre angle), from points sampled on its triangulation (mm)."""
    u = np.cross(ax, [1.0, 0.0, 0.0]) if abs(ax[0]) < 0.9 else np.cross(ax, [0.0, 1.0, 0.0])
    u /= np.linalg.norm(u)
    v = np.cross(ax, u)
    w = points - o
    r = np.linalg.norm(w - np.outer(w @ ax, ax), axis=1)
    th = np.arctan2(w @ v, w @ u)
    c = math.atan2(float(np.mean(np.sin(th))), float(np.mean(np.cos(th))))
    phi = (th - c + math.pi) % (2 * math.pi) - math.pi
    edges = np.arange(r.min(), r.max() + bins_mm, bins_mm)
    lo, hi, mid = [], [], []
    for a, b in pairwise(edges):
        sel = (r >= a) & (r < b)
        if sel.sum() >= 2:
            lo.append(float(phi[sel].min()))
            hi.append(float(phi[sel].max()))
            mid.append((a + b) / 2)
    return {"u": u, "v": v, "centre": c, "r": np.asarray(mid), "phi_lo": np.asarray(lo), "phi_hi": np.asarray(hi), "r_in": float(r.min()), "r_out": float(r.max())}


def _sample_triangles(p: np.ndarray, n: int = 6) -> np.ndarray:
    """Points on each triangle (barycentric grid), for a dense footprint of a coarse contact mesh."""
    out = [p.reshape(-1, 3)]
    for i in range(1, n):
        for j in range(1, n - i):
            a, b = i / n, j / n
            out.append(p[:, 0] * (1 - a - b) + p[:, 1] * a + p[:, 2] * b)
    return np.vstack(out)


def flash_rise(fp: dict[str, Any], pts: np.ndarray, o: np.ndarray, ax: np.ndarray, *, power: np.ndarray, speed: np.ndarray, xi: float, a_pad: float,
               a_ring: float, e_disc: float, wheel: float, sense: float) -> np.ndarray:
    """Moving band-source rise [time, point] at disc surface points under the pad (Jaeger, high Peclet): the excess flux
    (q_pad - q_ring) acting for the time the point has spent under the pad at the local surface speed."""
    w = pts - o
    r = np.linalg.norm(w - np.outer(w @ ax, ax), axis=1)
    phi = (np.arctan2(w @ fp["v"], w @ fp["u"]) - fp["centre"] + math.pi) % (2 * math.pi) - math.pi
    lo, hi = np.interp(r, fp["r"], fp["phi_lo"]), np.interp(r, fp["r"], fp["phi_hi"])
    inside = (r >= fp["r_in"]) & (r <= fp["r_out"]) & (phi >= lo) & (phi <= hi)
    frac = np.clip(((phi - lo) if sense >= 0 else (hi - phi)) / np.maximum(hi - lo, 1e-9), 0.0, 1.0)
    dwell = np.where(inside, frac * np.maximum(hi - lo, 0.0) * r * MM, 0.0)  # arc length already travelled under the pad, m
    q = xi * power / a_pad * max(0.0, 1.0 - a_pad / a_ring)
    surf = np.maximum(np.abs(speed) / wheel, 1e-9)[:, None] * (r * MM)[None, :]
    return np.where((power > 0)[:, None] & inside[None, :], 2 * q[:, None] * np.sqrt(dwell[None, :] / (math.pi * surf)) / e_disc, 0.0)


def _output_times(t_end: float, ts: float, te: float) -> list[float]:
    pts = set(np.round(np.arange(0.0, t_end + 1e-9, 0.5), 4)) | set(np.round(np.arange(ts, min(te + 1.0, t_end) + 1e-9, 0.05), 4))
    return sorted(float(x) for x in pts if 0 < x <= t_end)


def thermal_transient(sim: Any, obs: list[Any], geom: Any, cases: dict[str, Any]) -> dict[str, Any]:
    from opencad.sim.mesh import check_tet10, tet_mesh

    if sim.settings.get("source") != "friction_brake":
        return unavailable("thermal_transient needs settings.source: friction_brake (the only heat source model implemented)")
    bodies = list(sim.bodies)
    disc = str(sim.settings.get("disc") or bodies[0])
    pad = str(sim.settings.get("pad") or next(b for b in bodies if b != disc))
    joint = geom.joint_of(disc)
    if joint is None or not joint.rotates:
        return unavailable(f"{disc} has no rotating joint: the pad's swept band is undefined")
    o, ax = geom.joint_axis(joint.name)
    labels = _labels(geom, [disc, pad])
    roles = {b: _roles(geom, b) for b in (disc, pad)}
    contact = {b: [lab for lab, r in roles[b].items() if r == "contact"] for b in (disc, pad)}
    if not contact[disc] or not contact[pad]:
        return unavailable("friction_brake needs a `contact` boundary on both the disc and the pad")
    t_end = float(sim.settings.get("end_time") or _v(sim, "endTime", 12.0))
    dt0 = float(sim.settings.get("time_step", 0.05))
    h0 = float(sim.settings.get("mesh_size_mm", 6.0))
    hc0 = float(sim.settings.get("contact_mesh_size_mm", 1.5))
    t_amb = _v(sim, "ambientTemperature")
    t0 = _v(sim, "initialTemperature", t_amb)
    xi = charron(sim, disc, pad)
    grid = np.arange(0.0, t_end + 1e-9, 0.005)
    hist = brake_history(sim, grid)
    hfilm = film_coefficient(sim, hist["v"])
    p_ref, h_ref = float(hist["power"].max()), float(hfilm.max())
    ts, te = _v(sim, "brakeStart"), _v(sim, "brakeEnd")
    times = _output_times(t_end, ts, te)
    levels: dict[str, list[float]] = {}
    runs = []
    rows_by_level = []
    work_root = geom.work_dir(sim.id)
    for f in (lv.factor for lv in sim.levels()):
        work = work_root / f"level-{f:g}"
        mesh = tet_mesh({disc: geom.step(disc), pad: geom.step(pad)}, labels, size=h0 * f, size_min=hc0 * f,
                        refine={f"{disc}:{contact[disc][0]}": hc0 * f, f"{pad}:{contact[pad][0]}": hc0 * f})
        if any(mesh.unmatched.values()):
            return failed(f"gmsh surfaces did not match boundary faces: {mesh.unmatched}")
        pad_nodes = mesh.coords(mesh.surface_nodes(f"{pad}:{contact[pad][0]}")) - o
        radial = np.linalg.norm(pad_nodes - np.outer(pad_nodes @ ax, ax), axis=1)
        r_in, r_out = float(radial.min()), float(radial.max())
        key_d = f"{disc}:{contact[disc][0]}"
        tri_c = mesh.coords(mesh.tris[key_d]).mean(axis=1) - o
        tri_r = np.linalg.norm(tri_c - np.outer(tri_c @ ax, ax), axis=1)
        band = (tri_r >= r_in) & (tri_r <= r_out)
        a_band = float(mesh.tri_areas(key_d)[band].sum()) * MM * MM
        key_p = f"{pad}:{contact[pad][0]}"
        a_pad = float(mesh.tri_areas(key_p).sum()) * MM * MM
        q_disc, q_pad = xi * p_ref / a_band, (1 - xi) * p_ref / a_pad
        eps = {b: _v(sim, f"{b}.emissivity", 0.0) for b in (disc, pad)}
        deck = deck_mesh(mesh)
        for b in (disc, pad):
            deck += deck_material(b, _props(sim, b, ("density", "conductivity", "specificHeat")))
        deck += ["*PHYSICAL CONSTANTS, ABSOLUTE ZERO=0., STEFAN BOLTZMANN=5.670374419E-8", "*INITIAL CONDITIONS, TYPE=TEMPERATURE", f"NALL,{t0:.6f}"]
        deck += ["*AMPLITUDE, NAME=APOWER"] + [f"{t:.5f},{p / p_ref:.9e}" for t, p in zip(grid[::4], hist["power"][::4])]
        deck += ["*AMPLITUDE, NAME=AFILM"] + [f"{t:.5f},{h / h_ref:.9e}" for t, h in zip(grid[::4], hfilm[::4])]
        deck += ["*TIME POINTS, NAME=TP"] + [f"{t:.5f}" for t in times]
        dt = dt0 * f
        deck += ["*STEP, INC=100000", f"*HEAT TRANSFER, SOLVER={_solver(sim) or 'ITERATIVE CHOLESKY'}",
                 f"{dt:.6f},{t_end:.6f},{dt / 100:.8f},{dt:.6f}", "*DFLUX, AMPLITUDE=APOWER"]
        deck += [f"{e},S{k},{q_disc:.9e}" for (e, k), inb in zip(mesh.faces[key_d], band) if inb]
        deck += [f"{e},S{k},{q_pad:.9e}" for e, k in mesh.faces[key_p]]
        exposed = {b: [lab for lab, r in roles[b].items() if r != "symmetry" and not (b == pad and lab in contact[pad])] for b in (disc, pad)}
        deck += ["*FILM, FILM AMPLITUDE=AFILM"]
        for b in (disc, pad):
            for lab in exposed[b]:
                deck += [f"{e},F{k},{t_amb:.6f},{h_ref:.9e}" for e, k in mesh.faces.get(f"{b}:{lab}", [])]
        deck += ["*RADIATE"]
        for b in (disc, pad):
            if eps[b] > 0:
                for lab in exposed[b]:
                    deck += [f"{e},R{k},{t_amb:.6f},{eps[b]:.6f}" for e, k in mesh.faces.get(f"{b}:{lab}", [])]
        deck += ["*NODE PRINT, NSET=NALL, TIME POINTS=TP", "NT", "*END STEP"]
        r = _execute(sim, work, deck)
        runs.append({"level": f, "mesh": mesh.size, "tet10_midnode_error": check_tet10(mesh, disc), "dt": dt, "band_mm": [r_in, r_out],
                     "band_area_m2": a_band, "pad_area_m2": a_pad, **r})
        if not r["ok"]:
            return failed(f"ccx failed at refinement {f}: {r['log_tail'][-600:]}", runs=runs)
        temps = parse_dat(work / "job.dat", "temperatures")
        flash = None
        if sim.settings.get("flash", True) and "wheelRadius" in sim.inputs:
            fp = pad_footprint(_sample_triangles(mesh.coords(mesh.tris[key_p])), o, ax)
            d = joint.drive
            speeds = [s for _, s in (d.history if d is not None else [])] or ([d.speed] if d is not None and d.speed is not None else [1.0])
            flash = {"fp": fp, "key": key_d, "xi": xi, "a_pad": a_pad, "a_ring": math.pi * (r_out ** 2 - r_in ** 2) * MM * MM, "wheel": _v(sim, "wheelRadius"),
                     "e": math.sqrt(_v(sim, f"{disc}.conductivity") * _v(sim, f"{disc}.density") * _v(sim, f"{disc}.specificHeat")),
                     "sense": 1.0 if float(np.mean(speeds)) >= 0 else -1.0}
        row = _brake_observables(sim, obs, mesh, temps, disc, pad, exposed, eps, hist, hfilm, grid, t0, t_amb, o, ax, flash)
        rows_by_level.append(row)
        for k, v in row["values"].items():
            levels.setdefault(k, []).append(v)
    last = rows_by_level[-1]
    out_obs, ref = _studies(sim, [ob for ob in obs if levels.get(ob.id)], levels)
    for ob in obs:
        if not levels.get(ob.id):
            out_obs[ob.id] = observable(None, ob.unit, case=ob.case, note=f"quantity {ob.quantity!r} is not computed by friction_brake")
    tol = float(sim.settings.get("energy_balance_tolerance", 0.03))
    residual = last["energy"]["residual_rel"]
    return {"status": "ok", "solver": {"name": "calculix", "version": version(), "binary": CCX}, "model": "transient heat conduction, friction_brake source",
            "observables": out_obs, "conservation": {"energy_balance": {"value": residual, "tolerance": tol, "ok": abs(residual) <= tol, **last["energy"]}},
            "refinement": ref,
            "series": last["series"], "runs": runs, "heat_fraction_disc": xi, "peak_power_w": p_ref, "peak_film_w_m2k": h_ref, "peak_flash_K": last["peak_flash_K"],
            "assumptions": ["heat source ring-averaged over the band the pad sweeps on the disc; under the pad the moving band-source flash rise "
                            "(Jaeger, high Peclet, excess flux q_pad - q_ring, wheelRadius sets the surface speed) is superposed on the mean field"
                            if last["peak_flash_K"] else "heat source ring-averaged over the band the pad sweeps on the disc (no flash term: settings.flash off or no wheelRadius)",
                            "no conduction across the pad/disc interface; the friction heat is split by Charron's effusivity ratio",
                            "forced convection on every non-symmetry face including the disc band; the pad's contact face is insulated",
                            f"speed corners smoothed over {2 * SMOOTH_S:g} s"]}


def _brake_observables(sim, obs, mesh, temps, disc, pad, exposed, eps, hist, hfilm, grid, t0, t_amb, o, ax, flash=None) -> dict[str, Any]:
    tt = np.array(sorted(temps))
    idx = mesh.index()
    temp = np.array([[temps[t].get(int(n), np.array([np.nan]))[0] for n in mesh.ids] for t in tt])
    surf = temp.copy()  # the disc surface under the pad also carries the flash rise; energy bookkeeping keeps the mean field
    peak_flash = 0.0
    if flash is not None:
        cnodes = mesh.surface_nodes(flash["key"])
        ccol = np.array([idx[int(n)] for n in cnodes])
        rise = flash_rise(flash["fp"], mesh.nodes[ccol], o, ax, power=np.interp(tt, grid, hist["power"]), speed=np.interp(tt, grid, hist["v"]), xi=flash["xi"],
                          a_pad=flash["a_pad"], a_ring=flash["a_ring"], e_disc=flash["e"], wheel=flash["wheel"], sense=flash["sense"])
        surf[:, ccol] += rise
        peak_flash = float(rise.max()) if rise.size else 0.0
    nodes_of = {b: np.unique(mesh.elements[b]) for b in (disc, pad)}
    col = {b: np.array([idx[int(n)] for n in nodes_of[b]]) for b in (disc, pad)}
    stored = np.zeros(len(tt))
    for b in (disc, pad):
        rho, cp = _v(sim, f"{b}.density"), _v(sim, f"{b}.specificHeat")
        vol = mesh.tet_volumes(b) * MM ** 3
        w = _quadratic_weights(mesh.elements[b].shape[1])
        el_idx = np.vectorize(lambda n: idx[int(n)])(mesh.elements[b])
        tbar = (temp[:, el_idx] - t0) @ w
        stored += rho * cp * (tbar * vol).sum(axis=1)
    produced = np.interp(tt, grid, np.concatenate([[0.0], np.cumsum((hist["power"][1:] + hist["power"][:-1]) / 2 * np.diff(grid))]))
    loss_rate = np.zeros(len(tt))
    h_t = np.interp(tt, grid, hfilm)
    for b in (disc, pad):
        for lab in exposed[b]:
            key = f"{b}:{lab}"
            if key not in mesh.tris:
                continue
            area = mesh.tri_areas(key) * MM * MM
            tri_idx = np.vectorize(lambda n: idx[int(n)])(mesh.tris[key])
            ts_ = temp[:, tri_idx].mean(axis=2)
            loss_rate += (h_t[:, None] * (ts_ - t_amb) * area).sum(axis=1) + (eps[b] * SIGMA * (ts_ ** 4 - t_amb ** 4) * area).sum(axis=1)
    tq = np.concatenate([[0.0], tt])
    lr = np.concatenate([[0.0], loss_rate])
    dissipated = np.concatenate([[0.0], np.cumsum((lr[1:] + lr[:-1]) / 2 * np.diff(tq))])[1:]
    residual = (produced[-1] - stored[-1] - dissipated[-1]) / produced[-1] if produced[-1] else 0.0
    tmax_d = np.nanmax(surf[:, col[disc]], axis=1)
    tmax_mean = np.nanmax(temp[:, col[disc]], axis=1)
    tmax_p = np.nanmax(temp[:, col[pad]], axis=1)
    k_star = int(np.nanargmax(tmax_d))
    # the weighted radius of the hottest 2 % of the rise converges under refinement where a single node's radius jumps by a spacing
    t_star = surf[k_star, col[disc]]
    floor = tmax_d[k_star] - 0.02 * (tmax_d[k_star] - float(np.nanmin(t_star)))
    w = np.clip(np.nan_to_num(t_star - floor, nan=0.0), 0.0, None)
    rel = mesh.nodes[col[disc]] - o
    radial = np.linalg.norm(rel - np.outer(rel @ ax, ax), axis=1)
    hot_radius = float((w * radial).sum() / w.sum()) if w.sum() > 0 else float(radial[int(np.nanargmax(t_star))])
    values: dict[str, float] = {}
    for ob in obs:
        q = ob.quantity
        body = ob.body or disc
        series = tmax_d if body == disc else tmax_p
        if q == "max_temperature":
            values[ob.id] = float(np.nanmax(series)) if ob.body else float(max(np.nanmax(tmax_d), np.nanmax(tmax_p)))
        elif q == "time_of_max_temperature":
            values[ob.id] = float(tt[int(np.nanargmax(series))])
        elif q in ("produced_heat", "stored_heat", "dissipated_heat"):
            values[ob.id] = float({"produced_heat": produced, "stored_heat": stored, "dissipated_heat": dissipated}[q][-1])
        elif q == "hotspot_radius":
            values[ob.id] = hot_radius * (MM if ob.unit == "m" else 1.0)
        elif q in ("temperature", "line_max_temperature") and (ob.location is not None or ob.line is not None):
            pts = mesh.nodes[col[body]]
            if ob.line is not None:
                a, b_ = np.asarray(ob.line[0], float), np.asarray(ob.line[1], float)
                d = b_ - a
                s = np.clip(((pts - a) @ d) / (d @ d), 0, 1)
                dist = np.linalg.norm(pts - (a + np.outer(s, d)), axis=1)
                near = col[body][dist <= float(sim.settings.get("line_radius_mm", 1.5))]
            else:
                near = col[body][[int(np.argmin(np.linalg.norm(pts - np.asarray(ob.location, float), axis=1)))]]
            if len(near) == 0:
                continue
            tl = np.nanmax((surf if body == disc else temp)[:, near], axis=1)
            values[ob.id] = float(tl[-1] if ob.averaging == "final" else np.nanmax(tl))
    return {"values": values, "energy": {"produced_j": float(produced[-1]), "stored_j": float(stored[-1]), "dissipated_j": float(dissipated[-1]),
                                         "residual_rel": float(residual)}, "peak_flash_K": peak_flash,
            "series": {"t_s": tt.tolist(), f"max_T_{disc}_K": tmax_d.tolist(), f"max_T_{disc}_mean_field_K": tmax_mean.tolist(), f"max_T_{pad}_K": tmax_p.tolist(),
                       "produced_J": produced.tolist(), "stored_J": stored.tolist(), "dissipated_J": dissipated.tolist()}}


# ------------------------------------------------------------------------------------------------------- structural and modal

def _fixed_nodes(mesh: Any, geom: Any, body: str) -> np.ndarray:
    # mid-edge nodes too: a quadratic face held only at its corners is a soft support
    labs = [lab for lab, r in _roles(geom, body).items() if r == "fixed"]
    return np.unique(np.concatenate([mesh.face_nodes.get(f"{body}:{lab}", np.array([], int)) for lab in labs])) if labs else np.array([], int)


def _supports(sim: Any, geom: Any, body: str, mesh: Any) -> dict[str, tuple[np.ndarray, list[int]]]:
    """settings.supports resolved on a mesh: per fixed boundary the held nodes and their cylindrical components."""
    spec = sim.settings["supports"]
    labs = {lab for lab, r in _roles(geom, body).items() if r == "fixed"}
    if set(spec) != labs:
        raise ValueError(f"settings.supports names {sorted(spec)}; the fixed boundaries of {body} are {sorted(labs)}")
    if sim.settings.get("cyclic_sectors"):
        raise ValueError("settings.supports does not combine with settings.cyclic_sectors")
    j, o, ax = _spin(geom, body)
    if j is None:
        raise ValueError(f"{body} turns on no rotating joint: settings.supports needs its axis")
    index = {int(n): i for i, n in enumerate(mesh.ids)}
    out = {}
    for lab, how in spec.items():
        if unknown := set(how) - {"dofs", "toward", "half_angle_deg", "line", "spread"}:
            raise ValueError(f"settings.supports.{lab}: unknown {sorted(unknown)}")
        dofs = sorted({int(d) for d in how.get("dofs", [])})
        if not dofs or any(d not in (1, 2, 3) for d in dofs):
            raise ValueError(f"settings.supports.{lab}.dofs must be a nonempty subset of [1, 2, 3]")
        nodes = np.unique(mesh.face_nodes[f"{body}:{lab}"])
        rel = mesh.nodes[[index[int(n)] for n in nodes]] - o
        rel = rel - np.outer(rel @ ax, ax)
        r = np.linalg.norm(rel, axis=1)
        keep = np.ones(len(nodes), bool)
        if "toward" in how:
            side = np.asarray(how["toward"], float)
            side = side - (side @ ax) * ax
            side /= np.linalg.norm(side)
            keep &= np.degrees(np.arccos(np.clip(rel @ side / r, -1.0, 1.0))) <= float(how.get("half_angle_deg", 90.0))
        if how.get("spread") and (dofs == [3] or 3 in dofs or "toward" in how or "line" in how):
            raise ValueError(f"settings.supports.{lab}: spread takes the whole face and holds components 1 and 2 only")
        if "line" in how:
            if how["line"] not in ("near", "far"):
                raise ValueError(f"settings.supports.{lab}.line must be near or far")
            edge = r.min() if how["line"] == "near" else r.max()
            keep &= np.abs(r - edge) < 1e-3
        if not keep.any():
            raise ValueError(f"settings.supports.{lab} keeps no node")
        out[lab] = (nodes[keep], dofs)
    return out


def _support_note(sim: Any) -> str:
    parts = []
    for lab, how in sim.settings["supports"].items():
        where = " as the mean of each half" if how.get("spread") else f" on the {how['line']} edge" if "line" in how else f" within {how.get('half_angle_deg', 90)} degrees of {how['toward']}" if "toward" in how else ""
        parts.append(f"{lab}{where} holds {sorted(how['dofs'])}")
    return "supports in cylindrical components (1 radial, 2 tangential, 3 axial) about the rotating joint: " + "; ".join(parts)


def _support_lines(sim: Any, geom: Any, body: str, mesh: Any, size: float) -> list[str]:
    """*BOUNDARY lines of settings.supports; the axial component is held on a face's axial middle only, so that nothing is squeezed."""
    _, o, ax = _spin(geom, body)
    a, b = o * MM, (o + ax) * MM
    index = {int(n): i for i, n in enumerate(mesh.ids)}
    lines, bounds = ["*TRANSFORM, NSET=NFIXED, TYPE=C", ",".join(f"{x:.9e}" for x in (*a, *b))], []
    for k, (lab, (nodes, dofs)) in enumerate(_supports(sim, geom, body, mesh).items()):
        if sim.settings["supports"][lab].get("spread"):
            lines += _mean_equations(mesh, body, lab, dofs, o, ax)
            continue
        lines += _nset(f"NSUP{k}", nodes)
        bounds += [f"NSUP{k},{d},{d}" for d in dofs if d != 3]
        if 3 in dofs:
            z = (mesh.nodes[[index[int(n)] for n in nodes]] - o) @ ax
            off = np.abs(z - 0.5 * (z.min() + z.max()))
            lines += _nset(f"NSUP{k}Z", nodes[off <= max(off.min() + 1e-6, 0.25 * size)])
            bounds.append(f"NSUP{k}Z,3,3")
    return lines + (["*BOUNDARY", *bounds] if bounds else [])


def _mean_equations(mesh: Any, body: str, lab: str, dofs: list[int], o: np.ndarray, ax: np.ndarray) -> list[str]:
    """*EQUATION per component and per half of a face along the axis: its mean displacement under an even pressure is zero. The
    weights are the nodal shares of that pressure, a third of a quadratic face's area at each mid-edge node and none at its corners."""
    from opencad.sim.mesh import TET10_EDGES, TET_FACES

    mids = {tuple(sorted((a, b))): m for a, b, m in TET10_EDGES}
    row = {int(e): r for r, e in enumerate(mesh.elem_ids[body])}
    index = {int(n): i for i, n in enumerate(mesh.ids)}
    share: dict[int, float] = {}
    for e, k in mesh.faces[f"{body}:{lab}"]:
        el, corner = mesh.elements[body][row[int(e)]], TET_FACES[int(k) - 1]
        p = mesh.nodes[[index[int(el[c])] for c in corner]]
        area = float(np.linalg.norm(np.cross(p[1] - p[0], p[2] - p[0]))) / 2
        for i, j in ((0, 1), (1, 2), (0, 2)):
            n = int(el[mids[tuple(sorted((corner[i], corner[j])))]])
            share[n] = share.get(n, 0.0) + area / 3
    nodes = np.array(sorted(share))
    z = (mesh.nodes[[index[int(n)] for n in nodes]] - o) @ ax
    z -= 0.5 * (z.min() + z.max())
    lines = []
    for side in (-1, 1):
        half = nodes[side * z > 1e-6]
        if len(half) == 0:
            raise ValueError(f"settings.supports.{lab}: spread needs mid-edge nodes on both sides of the face's axial middle")
        half = half[np.argsort([-share[int(n)] for n in half], kind="stable")]
        for d in dofs:
            terms = [f"{int(n)},{d},{share[int(n)] / share[int(half[0])]:.9e}" for n in half]
            lines += ["*EQUATION", str(len(terms)), *(",".join(terms[i:i + 4]) for i in range(0, len(terms), 4))]
    return lines


def _spin(geom: Any, body: str) -> tuple[Any, np.ndarray, np.ndarray] | tuple[None, None, None]:
    """The rotating joint the body turns on (a blade row fixed to a spinning drum turns on the drum's joint) and its axis."""
    j = next((x for x in reversed(chain(geom.contract, body)) if x.rotates), None)
    if j is None:
        return None, None, None
    o, ax = geom.joint_axis(j.name)
    return j, np.asarray(o, float), np.asarray(ax, float) / np.linalg.norm(ax)


def _clamp(sim: Any, geom: Any, body: str, *, mesh: Any = None, fixed: np.ndarray | None = None, size: float | None = None) -> list[str]:
    """`fixed` nodes hold all three translations. settings.fixed_frame: cylindrical holds only settings.fixed_dofs (1 radial,
    2 tangential, 3 axial about the body's rotating joint): [2, 3] lets a bore grow with its disc. For static solves on a
    radially-free bore (`1 not in dofs` and `3 in dofs`), axial DOF 3 is held on the bore's axial-midplane ring so the boss
    can contract axially by Poisson's ratio without artificial end-of-bore shear singularities."""
    if sim.settings.get("supports"):
        return _support_lines(sim, geom, body, mesh, float(size or 1.0))
    frame = sim.settings.get("fixed_frame", "cartesian")
    if frame == "cartesian":
        return ["*BOUNDARY", "NFIXED,1,3"]
    if frame != "cylindrical":
        raise ValueError(f"settings.fixed_frame must be cartesian or cylindrical, not {frame!r}")
    j, o, ax = _spin(geom, body)
    if j is None:
        raise ValueError(f"{body} turns on no rotating joint: a cylindrical clamp needs its axis")
    dofs = sorted({int(d) for d in sim.settings.get("fixed_dofs", [1, 2, 3])})
    if not dofs or any(d not in (1, 2, 3) for d in dofs):
        raise ValueError("settings.fixed_dofs must be a nonempty subset of [1, 2, 3]")
    a, b = o * MM, (o + ax) * MM
    lines = ["*TRANSFORM, NSET=NFIXED, TYPE=C", ",".join(f"{x:.9e}" for x in (*a, *b))]
    mid_axial = (
        sim.physics == "structural_static"
        and 1 not in dofs
        and 3 in dofs
        and mesh is not None
        and fixed is not None
        and len(fixed) > 0
    )
    if mid_axial:
        index = {int(n): i for i, n in enumerate(mesh.ids)}
        coords = mesh.nodes[[index[int(n)] for n in fixed]]
        zs = (coords - o) @ ax
        span = float(zs.max() - zs.min())
        if span > max(2.0, 2.0 * float(size or 1.0)):
            z_mid = 0.5 * float(zs.min() + zs.max())
            dz = np.abs(zs - z_mid)
            # Pick a single interior bore node closest to the axial midplane and sector mid-angle:
            # centrifugal loading has identically zero net axial force, so a single u_z = 0 node
            # removes the axial rigid-body mode with zero reaction force and zero Poisson restraint,
            # while staying strictly away from cyclic-symmetry cut faces.
            rel = coords - o - np.outer(zs, ax)
            ref = np.array([1.0, 0.0, 0.0]) if abs(ax[0]) < 0.9 else np.array([0.0, 1.0, 0.0])
            e1 = np.cross(ax, ref)
            e1 /= np.linalg.norm(e1)
            e2 = np.cross(ax, e1)
            ang_raw = np.arctan2(rel @ e2, rel @ e1)
            a_mid = float(math.atan2(float(np.sin(ang_raw).mean()), float(np.cos(ang_raw).mean())))
            r_mean = float(np.linalg.norm(rel, axis=1).mean()) or 1.0
            scale = max(float(size or 1.0), 1e-3)
            if int(sim.settings.get("cyclic_sectors") or 0) > 1:
                da = np.abs(np.arctan2(np.sin(ang_raw - a_mid), np.cos(ang_raw - a_mid)))
                score = (dz / scale) ** 2 + (r_mean * da / scale) ** 2
                mid_nodes = fixed[[int(np.argmin(score))]]
            else:
                targets = (a_mid, a_mid + 2.0 * math.pi / 3.0, a_mid - 2.0 * math.pi / 3.0)
                picks = []
                for t_ang in targets:
                    da = np.abs(np.arctan2(np.sin(ang_raw - t_ang), np.cos(ang_raw - t_ang)))
                    score = (dz / scale) ** 2 + (r_mean * da / scale) ** 2
                    picks.append(int(fixed[int(np.argmin(score))]))
                mid_nodes = np.array(sorted(set(picks)), dtype=int)
            lines += _nset("NFIXED_Z", mid_nodes)
            lines.append("*BOUNDARY")
            for d in dofs:
                lines.append(f"{'NFIXED_Z' if d == 3 else 'NFIXED'},{d},{d}")
            return lines
    return lines + ["*BOUNDARY"] + [f"NFIXED,{d},{d}" for d in dofs]


def _drive_rpm(j: Any, case: Any) -> float | None:
    """The case's own speed when the drive reads one from the case; otherwise the drive's reference speed."""
    if j is None or j.drive is None:
        return None
    d = j.drive
    if case is not None and d.case_value and d.case_value in case.values:
        return float(case.values[d.case_value])
    return d.speed


def _peak_stress(mesh: Any, body: str, stress: dict[tuple[int, int], np.ndarray], fixed: np.ndarray,
                 o: np.ndarray | None, ax: np.ndarray | None) -> dict[str, Any]:
    """Peak integration-point von Mises over the body, and over the elements that touch no clamped node (a clamp is a stress
    raiser of its own), with the element centroid of each peak."""
    el, ids = mesh.elements[body], np.asarray(mesh.elem_ids[body])
    index = {int(n): i for i, n in enumerate(mesh.ids)}
    row = {int(e): k for k, e in enumerate(ids)}
    clamped = np.isin(el, fixed).any(axis=1)
    vm: dict[int, float] = {}
    for (e, _), s in stress.items():
        v = von_mises(s)
        if v > vm.get(e, -1.0):
            vm[e] = v

    def site(e: int) -> dict[str, Any]:
        c = mesh.nodes[[index[int(n)] for n in el[row[e]][:4]]].mean(axis=0)
        out = {"von_mises_Pa": vm[e], "element": e, "centroid_mm": [float(x) for x in c]}
        if o is not None:
            w = c - o
            out |= {"radius_mm": float(np.linalg.norm(w - (w @ ax) * ax)), "axial_mm": float(w @ ax)}
        return out

    out: dict[str, Any] = {}
    if vm:
        out["peak"] = site(max(vm, key=vm.get))
        free = [e for e in vm if not clamped[row[e]]]
        if free:
            out["peak_away_from_clamp"] = site(max(free, key=vm.get))
    return out


STRESS_AT = ("integration_points", "surface")
STRESS_QUANTITIES = {"max_von_mises": "peak", "max_von_mises_away_from_clamp": "peak_away_from_clamp"}


def _stress_at(sim: Any) -> str:
    where = sim.settings.get("stress_at", STRESS_AT[0])
    if where not in STRESS_AT:
        raise ValueError(f"settings.stress_at must be one of {', '.join(STRESS_AT)}, not {where!r}")
    return where


def _numbers(text: bytes) -> np.ndarray:
    text = text.replace(b"\n", b",").rstrip(b", \r")
    return np.fromstring(text, sep=",") if text else np.empty(0)


def read_deck(path: Path) -> dict[str, Any]:
    """Nodes (mm), elements (rows into the nodes), clamped rows and cyclic symmetry of a deck this adapter wrote."""
    raw = path.read_bytes()

    def block(head: bytes) -> tuple[bytes, bytes]:
        k = raw.find(b"\n" + head)
        if k < 0:
            return b"", b""
        a = raw.index(b"\n", k + 1)
        b = raw.find(b"\n*", a)
        return raw[k + 1 : a], raw[a + 1 : b if b >= 0 else len(raw)]

    table = _numbers(block(b"*NODE, NSET=NALL")[1]).reshape(-1, 4)
    head, body = block(b"*ELEMENT, TYPE=C3D")
    per = {b"C3D10": 10, b"C3D4": 4}[head.split(b"TYPE=")[1].split(b",")[0].strip()]
    rows = _numbers(body).reshape(-1, per + 1).astype(int)
    ids = table[:, 0].astype(int)
    index = np.zeros(int(ids.max()) + 1, int)
    index[ids] = np.arange(len(ids))
    out = {"ids": ids, "nodes": table[:, 1:] / MM, "elem_ids": rows[:, 0], "elements": index[rows[:, 1:]],
           "fixed": index[_numbers(block(b"*NSET, NSET=NFIXED\n")[1]).astype(int)], "cyclic": None}
    head, body = block(b"*CYCLIC SYMMETRY MODEL")
    if head:
        axis = _numbers(body).reshape(2, 3) / MM
        out["cyclic"] = {"sectors": int(re.search(rb"N=(\d+)", head)[1]), "origin": axis[0], "axis": (axis[1] - axis[0]) / np.linalg.norm(axis[1] - axis[0])}
    return out


def stress_table(path: Path, elem_ids: np.ndarray, points: int) -> np.ndarray:
    """The last stress block of a .dat as (elements in the deck's order, integration points, xx yy zz xy xz yz), Pa."""
    raw = path.read_bytes()
    k = raw.rfind(b"stresses (")
    want = 8 * points * len(elem_ids)
    a = np.fromstring(raw[raw.index(b"\n", k):].replace(b"D", b"E"), sep=" ") if k >= 0 else np.empty(0)
    if len(a) != want:
        raise RuntimeError(f"{path} does not hold a stress for every element")
    a = a.reshape(-1, 8)
    a = a[np.lexsort((a[:, 1], a[:, 0]))].reshape(-1, points, 8)
    order = np.argsort(elem_ids)
    if not np.array_equal(a[:, 0, 0].astype(int), elem_ids[order]) or not np.isfinite(a).all():
        raise RuntimeError(f"{path} does not belong to its deck")
    out = np.empty((len(elem_ids), points, 6))
    out[order] = a[:, :, 2:]
    return out


def _von_mises(s: np.ndarray) -> np.ndarray:
    xx, yy, zz, xy, xz, yz = np.moveaxis(s, -1, 0)
    return np.sqrt(((xx - yy) ** 2 + (yy - zz) ** 2 + (zz - xx) ** 2) / 2 + 3 * (xy * xy + xz * xz + yz * yz))


def _point_weights(points: int) -> np.ndarray:
    """Barycentric coordinates of the integration points of C3D10 (ccx gauss3d5, point k beside corner k); C3D4 has one, its centroid."""
    if points == 1:
        return np.full((1, 4), 0.25)
    lam = np.full((4, 4), (5 - math.sqrt(5)) / 20)
    np.fill_diagonal(lam, (5 + 3 * math.sqrt(5)) / 20)
    return lam


def _cyclic_pairs(nodes: np.ndarray, rows: np.ndarray, cyc: dict[str, Any]) -> tuple[np.ndarray, np.ndarray, np.ndarray]:
    """Rows on one cut face, the rows they become after one pitch, and that rotation."""
    from scipy.spatial import cKDTree

    from opencad.sim.sector import rotation

    rot = rotation(cyc["origin"], cyc["axis"], 2 * math.pi / cyc["sectors"])
    d, k = cKDTree(nodes[rows]).query(nodes[rows] @ rot[:3, :3].T + rot[:3, 3], distance_upper_bound=0.01)
    hit = np.isfinite(d)
    return rows[hit], rows[k[hit]], rot[:3, :3]


def node_stress(deck: dict[str, Any], stress: np.ndarray) -> tuple[np.ndarray, np.ndarray]:
    """Rows of the corner nodes and their six components: each element's field carried to its corners, averaged over the elements that
    share the node; on a cyclic cut also over the neighbouring sector's elements, turned back by one pitch."""
    el = deck["elements"][:, :4]
    n = len(deck["nodes"])
    at = stress if stress.shape[1] == 4 else np.repeat(stress, 4, axis=1)
    if stress.shape[1] == 4:
        at = np.einsum("ck,mkj->mcj", np.linalg.inv(_point_weights(4)), stress)
    flat = el.ravel()
    count = np.bincount(flat, minlength=n).astype(float)
    total = np.stack([np.bincount(flat, at[:, :, j].ravel(), n) for j in range(6)], axis=1)
    rows = np.flatnonzero(count)
    if deck["cyclic"]:
        a, b, r = _cyclic_pairs(deck["nodes"], rows, deck["cyclic"])
        full = [[0, 3, 4], [3, 1, 5], [4, 5, 2]]
        pick = ([0, 1, 2, 0, 0, 1], [0, 1, 2, 1, 2, 2])
        both = total[a][:, full] + np.einsum("ji,mjk,kl->mil", r, total[b][:, full], r)
        total[a] = both[:, pick[0], pick[1]]
        total[b] = np.einsum("ij,mjk,lk->mil", r, both, r)[:, pick[0], pick[1]]
        count[a] = count[b] = count[a] + count[b]
    return rows, total[rows] / count[rows][:, None]


def _depth(deck: dict[str, Any], point: np.ndarray, free: np.ndarray) -> float:
    """Distance (mm) from a point to the body's own surface: the nearest free faces, curved ones sampled on a fine grid."""
    p = deck["nodes"]
    near = free[np.argsort(np.linalg.norm(p[free[:, :3]].mean(axis=1) - point, axis=1))[:40]]
    i, j = np.meshgrid(np.arange(25), np.arange(25))
    lam = np.stack([24 - i - j, i, j], axis=-1).reshape(-1, 3)
    lam = lam[lam[:, 0] >= 0] / 24
    if near.shape[1] == 6:
        lam = np.hstack([lam * (2 * lam - 1), 4 * lam * np.roll(lam, -1, axis=1)])
    return float(np.linalg.norm(np.einsum("sk,mkc->msc", lam, p[near]) - point, axis=2).min())


def _free_faces(deck: dict[str, Any]) -> np.ndarray:
    """Faces of one element only (corners, then their mid-edge nodes), without the cut faces of a cyclic sector."""
    from opencad.sim.mesh import TET10_EDGES, TET_FACES

    el = deck["elements"]
    mids = {frozenset((a, b)): m for a, b, m in TET10_EDGES}
    local = [list(f) + ([mids[frozenset((f[i], f[(i + 1) % 3]))] for i in range(3)] if el.shape[1] == 10 else []) for f in TET_FACES]
    faces = np.vstack([el[:, f] for f in local])
    key = np.sort(faces[:, :3], axis=1)
    order = np.lexsort(key.T)
    same = (key[order][1:] == key[order][:-1]).all(axis=1)
    alone = np.ones(len(order), bool)
    alone[1:] &= ~same
    alone[:-1] &= ~same
    free = faces[order[alone]]
    if deck["cyclic"]:
        a, b, _ = _cyclic_pairs(deck["nodes"], np.unique(free[:, :3]), deck["cyclic"])
        cut = np.zeros(len(deck["nodes"]), int)
        cut[a] |= 1
        cut[b] |= 2
        free = free[np.bitwise_and.reduce(cut[free[:, :3]], axis=1) == 0]
    return free


def surface_peaks(work: Path, clamp: bool, o: np.ndarray | None, ax: np.ndarray | None) -> dict[str, Any]:
    """The peaks of a finished solve read at the surface, from its own job.inp and job.dat; `clamp` false counts no node as clamped (a
    bore free to grow). For each: von Mises, node and place, and the depth of the integration point the default reading takes."""
    deck = read_deck(work / "job.inp")
    el = deck["elements"]
    stress = stress_table(work / "job.dat", deck["elem_ids"], 4 if el.shape[1] == 10 else 1)
    rows, at_node = node_stress(deck, stress)
    vm, inside = _von_mises(at_node), _von_mises(stress)
    held = np.zeros(len(deck["nodes"]), bool)
    held[deck["fixed"] if clamp else []] = True
    touching = held[el].any(axis=1)
    barred = np.zeros(len(deck["nodes"]), bool)
    barred[el[touching].ravel()] = True
    lam = _point_weights(stress.shape[1])
    if el.shape[1] == 10:
        from opencad.sim.mesh import TET10_EDGES

        lam = np.column_stack([lam * (2 * lam - 1), *[4 * lam[:, a] * lam[:, b] for a, b, _ in TET10_EDGES]])
    free = _free_faces(deck)
    out = {}
    for name, nodes_ok, elements_ok in (("peak", np.ones(len(rows), bool), np.ones(len(el), bool)), ("peak_away_from_clamp", ~barred[rows], ~touching)):
        if not nodes_ok.any() or not elements_ok.any():
            continue
        k = int(np.argmax(np.where(nodes_ok, vm, -1.0)))
        e, q = np.unravel_index(int(np.argmax(np.where(elements_ok[:, None], inside, -1.0))), inside.shape)
        p = deck["nodes"][rows[k]]
        site = {"von_mises_Pa": float(vm[k]), "node": int(deck["ids"][rows[k]]), "position_mm": p.tolist(), "integration_point_von_mises_Pa": float(inside[e, q]),
                "reading_depth_mm": _depth(deck, lam[q] @ deck["nodes"][el[e]], free)}
        if o is not None:
            w = p - o
            site |= {"radius_mm": float(np.linalg.norm(w - (w @ ax) * ax)), "axial_mm": float(w @ ax)}
        out[f"surface_{name}"] = site
    return out


def _nset(name: str, ids: np.ndarray) -> list[str]:
    return [f"*NSET, NSET={name}"] + [",".join(str(int(n)) for n in ids[i:i + 12]) for i in range(0, len(ids), 12)]


def _surface_mesh(sim: Any, labels: dict[str, Any], body: str, size: float) -> dict[str, Any]:
    """tet_mesh arguments of settings.surface_mesh, scaled like the general mesh; empty without it."""
    spec = sim.settings.get("surface_mesh")
    if not spec:
        return {}
    general = float(sim.settings.get("mesh_size_mm", 5.0 if sim.physics == "modal" else 3.0))
    out = {}
    for lab, how in spec.items():
        if lab not in (labels.get(body) or {}):
            raise ValueError(f"settings.surface_mesh names {lab}; the boundaries of {body} are {sorted(labels.get(body) or {})}")
        h = how.get("size_mm") if isinstance(how, dict) and set(how) == {"size_mm"} else None
        if not isinstance(h, (int, float)) or isinstance(h, bool) or not h > 0:
            raise ValueError(f"settings.surface_mesh.{lab} takes size_mm, a positive element size, and nothing else")
        out[f"{body}:{lab}"] = float(h) * size / general
    return {"refine": out, "size_min": min(size / 4, *out.values())}


def _solid_deck(sim: Any, geom: Any, body: str, size: float, work: Path) -> tuple[Any, list[str], np.ndarray, dict[str, Any] | None]:
    """The body's mesh, material and clamp; with settings.cyclic_sectors N, one sector about the body's rotating joint tied to its
    neighbours by *CYCLIC SYMMETRY MODEL (the returned `cyclic` describes the cut)."""
    from opencad.sim import sector
    from opencad.sim.mesh import tet_mesh

    labels = _labels(geom, [body])
    fine = _surface_mesh(sim, labels, body, size)
    n = int(sim.settings.get("cyclic_sectors", 0) or 0)
    cyc = None
    if n:
        j, o, ax = _spin(geom, body)
        if j is None:
            raise ValueError(f"{body} turns on no rotating joint: settings.cyclic_sectors needs its axis")
        roles = _roles(geom, body)
        keep = {lab: rows for lab, rows in (labels.get(body) or {}).items() if roles.get(lab) == "fixed" or f"pressure.{lab}" in sim.inputs or f"{body}:{lab}" in fine.get("refine", {})}
        work.mkdir(parents=True, exist_ok=True)
        phase = sim.settings.get("cyclic_phase_deg")
        cut = sector.cut(geom.step(body), work / "sector.step", n, o, ax, keep, phase_deg=None if phase is None else float(phase))
        rot = sector.rotation(o, ax, cut["pitch"])
        mesh = tet_mesh({body: work / "sector.step"}, {body: cut["labels"]}, size=size, periodic={body: (sector.CYCLIC_LEFT, sector.CYCLIC_RIGHT, rot)}, **fine)
        if any(mesh.unmatched.values()):
            raise RuntimeError(f"gmsh surfaces of the {body} sector did not match its faces: {mesh.unmatched}")
        cyc = {"sectors": n, "origin": o.tolist(), "axis": ax.tolist(), "cut_angle_deg": math.degrees(cut["angle"]), "cut_area_mm2": cut["cut_area_mm2"],
               "node_mismatch_mm": sector.periodic_mismatch(mesh, body, rot), "_o": o, "_ax": ax, "_angle": cut["angle"], "_pitch": cut["pitch"]}
    else:
        mesh = tet_mesh({body: geom.step(body)}, labels, size=size, **fine)
    fixed = (np.unique(np.concatenate([n for n, _ in _supports(sim, geom, body, mesh).values()])) if sim.settings.get("supports")
             else _fixed_nodes(mesh, geom, body))
    deck = deck_mesh(mesh) + deck_material(body, _props(sim, body, ("density", "youngsModulus", "poissonRatio")))
    deck += _nset("NFIXED", fixed) + _clamp(sim, geom, body, mesh=mesh, fixed=fixed, size=size)
    if cyc:
        # a clamped node cannot also be a dependent of the cyclic constraint; its independent partner is clamped too
        left = np.setdiff1d(mesh.face_nodes[f"{body}:{sector.CYCLIC_LEFT}"], fixed)
        a, b = cyc["_o"] * MM, (cyc["_o"] + cyc["_ax"]) * MM
        deck += _nset("NCYCLEFT", left) + ["*SURFACE, NAME=SCYCLEFT, TYPE=NODE", "NCYCLEFT"]
        deck += ["*SURFACE, NAME=SCYCRIGHT, TYPE=ELEMENT"] + [f"{e},S{k}" for e, k in mesh.faces[f"{body}:{sector.CYCLIC_RIGHT}"]]
        deck += ["*TIE, NAME=CYC, CYCLIC SYMMETRY, POSITION TOLERANCE=1e-4", "SCYCLEFT,SCYCRIGHT",
                 f"*CYCLIC SYMMETRY MODEL, N={n}, NGRAPH=1, TIE=CYC", ",".join(f"{x:.9e}" for x in (*a, *b))]
    return mesh, deck, fixed, cyc


def _public(cyc: dict[str, Any] | None) -> dict[str, Any]:
    return {"cyclic": {k: v for k, v in cyc.items() if not k.startswith("_")}} if cyc else {}


def parse_cyclic_frequencies(path: Path) -> dict[int, list[float]]:
    """Frequencies (Hz) per nodal diameter from a cyclic-symmetry .dat. CalculiX lists each eigenvalue of a nodal diameter twice
    (its cosine and sine modes); each pair is one entry here."""
    out: dict[int, list[float]] = {}
    for blk in path.read_text(encoding="utf-8", errors="replace").split("E I G E N V A L U E   O U T P U T")[1:]:
        rows, seen = [], False
        for line in blk.splitlines():
            parts = line.split()
            if len(parts) >= 5 and parts[0].isdigit() and parts[1].isdigit():
                seen = True
                rows.append((int(parts[0]), float(parts[4])))
            elif seen and not parts:
                break
        for nd in sorted({r[0] for r in rows}):
            fs = [f for d, f in rows if d == nd]
            paired = len(fs) % 2 == 0 and all(abs(fs[i] - fs[i + 1]) <= 1e-6 * max(abs(fs[i]), 1.0) for i in range(0, len(fs), 2))
            out.setdefault(nd, []).extend(fs[::2] if paired else fs)
    return out


REUSE_REV = 5  # bump when a change here alters what a level computes from the same inputs


def _step_bytes(path: Path) -> bytes:
    """A STEP file without what changes from one export to the next: OpenCascade numbers its products through the session, so a
    body added to the assembly renames every later one, and the header holds a time stamp."""
    data = re.sub(rb"(Open CASCADE STEP translator [0-9.]+) [0-9.]+", rb"\1", path.read_bytes())
    return re.sub(rb"(FILE_NAME\([^,]*),'[^']*'", rb"\1,''", data, count=1)


def _level_key(sim: Any, obs: list[Any], geom: Any, body: str, factor: float, rpm: float | None, *,
               cyclic: dict[str, Any] | None = None, raw: bool = False) -> str:
    """Digest of everything one level reads (the body's STEP, its labelled faces, inputs, settings, the observables, the speed);
    the mesh itself is not in it, since gmsh's parallel mesher does not repeat node for node. raw: over the STEP file's own bytes,
    as levels were keyed before the export's product numbers were left out."""
    import hashlib
    import json

    step = Path(geom.step(body))
    h = hashlib.sha256(step.read_bytes() if raw else _step_bytes(step))
    spec = {"rev": REUSE_REV, "physics": sim.physics, "body": body, "factor": factor, "rpm": rpm,
            "settings": {k: v for k, v in sim.settings.items() if k not in ("timeout_s", "stress_at")},  # neither is in the deck
            "inputs": {k: _input_record(v) for k, v in sim.inputs.items()}, "labels": _labels(geom, [body]), "roles": _roles(geom, body),
            "observables": [[o.id, o.quantity, o.unit, o.case, None if o.location is None else list(o.location)] for o in obs]}
    if cyclic is not None:
        # Selection depends on the coarsest result, not just settings; retain its provenance on adoption too.
        spec["cyclic"] = cyclic
    if sim.physics == "structural_static":
        # a cylindrical clamp's nodes printed in their local frame were dropped before U went global
        spec["outputs"] = "U global,S" if sim.settings.get("fixed_frame", "cartesian") != "cartesian" else "U,S"
        dofs = sorted({int(d) for d in sim.settings.get("fixed_dofs", [1, 2, 3])})
        if sim.settings.get("fixed_frame", "cartesian") == "cylindrical" and 1 not in dofs and 3 in dofs:
            spec["axial_clamp"] = "midplane_node_v3"
    h.update(json.dumps(spec, sort_keys=True, default=str).encode())
    return h.hexdigest()


def _reused(geom: Any, sim_id: str, name: str, key: str, raw: str | None = None) -> dict[str, Any] | None:
    """A finished level with these inputs in this attempt's work directory, or the last attempt's (moved into place). `raw` is the
    level's key over the STEP's own bytes; a level stored under it is taken over and stored under `key`."""
    import shutil

    from opencad.io import dump_json, load_json

    work, old = geom.work_dir(sim_id) / name, geom.previous_dir(sim_id) / name
    for d in (work, old):
        if (d / "result.json").exists() and load_json(d / "result.json").get("hash") in {key, raw or key}:
            if d == old:
                shutil.rmtree(work, ignore_errors=True)
                old.rename(work)
            done = load_json(work / "result.json")
            if done["hash"] != key:
                dump_json(work / "result.json", {**done, "hash": key})
            return done
    return None


def _finish(work: Path, key: str, values: dict[str, float], run: dict[str, Any]) -> None:
    from opencad.io import dump_json

    dump_json(work / "result.json", {"hash": key, "values": values, "run": run})


def _stress_note(at_surface: bool) -> str:
    if at_surface:
        return ("von Mises at the surface: stress components extrapolated from the integration points to the nodes and averaged over the elements that "
                "share a node (settings.stress_at: surface); max_von_mises_away_from_clamp excludes every node of an element touching a clamped node")
    return "von Mises at integration points (not extrapolated to nodes); max_von_mises_away_from_clamp excludes elements touching a clamped node"


def _radially_free(sim: Any) -> bool:
    return sim.settings.get("fixed_frame", "cartesian") == "cylindrical" and 1 not in {int(d) for d in sim.settings.get("fixed_dofs", [1, 2, 3])}


def _read_at_surface(sim: Any, work: Path, run: dict[str, Any], obs: list[Any], rpm_of: Any, o: Any, ax: Any) -> dict[str, float] | None:
    """The stress observables of a finished level read at the surface; the peaks join the run's records. None: its files are gone."""
    for solve in run.get("solves") or [{"rpm": None, "stress": None}]:
        peaks = solve.get("stress")
        if peaks is None:
            return None
        if "surface_peak" not in peaks:
            sub = work if len(run["solves"]) == 1 else work / f"rpm-{solve['rpm']:g}"
            if not (sub / "job.inp").exists() or not (sub / "job.dat").exists():
                return None
            peaks |= surface_peaks(sub, not _radially_free(sim), o, ax)
    run["stress"] = run["solves"][0]["stress"]
    out = {}
    for ob in obs:
        if ob.quantity in STRESS_QUANTITIES:
            peaks = next(s["stress"] for s in run["solves"] if s["rpm"] == rpm_of(ob))
            site = peaks.get(f"surface_{STRESS_QUANTITIES[ob.quantity]}")
            if site is not None:
                out[ob.id] = site["von_mises_Pa"] * {"Pa": 1.0, "MPa": 1e-6}[ob.unit]
    return out


def structural_static(sim: Any, obs: list[Any], geom: Any, cases: dict[str, Any]) -> dict[str, Any]:
    at_surface = _stress_at(sim) == "surface"
    if sim.settings.get("thermal_static", False):
        return structural_thermal(sim, obs, geom, cases)
    body = sim.bodies[0]
    h0 = float(sim.settings.get("mesh_size_mm", 3.0))
    band = float(sim.settings.get("tip_band_mm", 0.5))
    levels: dict[str, list[float]] = {}
    runs = []
    j, o, ax = _spin(geom, body)
    first = cases.get(sim.cases[0]) if sim.cases else None
    groups: dict[float | None, list[Any]] = {}

    def rpm_of(ob: Any) -> float | None:
        return _drive_rpm(j, cases.get(ob.case) if ob.case is not None else first)

    for ob in obs:
        groups.setdefault(rpm_of(ob), []).append(ob)
    if not groups:
        groups[_drive_rpm(j, first)] = []
    speeds = list(groups)
    for f in (lv.factor for lv in sim.levels()):
        work = geom.work_dir(sim.id) / f"level-{f:g}"
        key, raw = (_level_key(sim, obs, geom, body, f, speeds[0] if len(speeds) == 1 else speeds, raw=r) for r in (False, True))
        done = _reused(geom, sim.id, work.name, key, raw)
        if done is not None:
            read = _read_at_surface(sim, work, done["run"], obs, rpm_of, o, ax) if at_surface else {}
            if read is not None:
                if at_surface:
                    _finish(work, key, done["values"], done["run"])
                runs.append({**done["run"], "reused": True})
                for k, v in {**done["values"], **read}.items():
                    levels.setdefault(k, []).append(v)
                continue
        mesh, base, fixed, cyc = _solid_deck(sim, geom, body, h0 * f, work)
        if len(fixed) == 0:
            return unavailable(f"{body} has no `fixed` boundary: the static problem is singular")
        solver = _solver(sim, len(mesh.nodes))
        vals: dict[str, float] = {}
        solves = []
        for rpm, group in groups.items():
            deck = base + ["*STEP", "*STATIC" + (f", SOLVER={solver}" if solver else "")]
            if rpm:
                w = rpm * 2 * math.pi / 60
                deck += ["*DLOAD", f"{_set(body)},CENTRIF,{w * w:.9e},{o[0] * MM:.9e},{o[1] * MM:.9e},{o[2] * MM:.9e},{ax[0]:.9f},{ax[1]:.9f},{ax[2]:.9f}"]
            for name, iv in sim.inputs.items():
                if name.startswith("pressure."):
                    faces = mesh.faces.get(f"{body}:{name.split('.', 1)[1]}", [])
                    if not faces:
                        raise ValueError(f"{name} has no matched element faces")
                    deck += ["*DLOAD"] + [f"{e},P{k},{float(iv.value):.9e}" for e, k in faces]
            deck += ["*NODE PRINT, NSET=NALL, GLOBAL=YES", "U", f"*EL PRINT, ELSET={_set(body)}", "S", "*END STEP"]
            sub = work if len(groups) == 1 else work / f"rpm-{rpm:g}"
            r = _execute(sim, sub, deck)
            solves.append({"rpm": rpm, "cases": sorted({str(ob.case) for ob in group}), **r})
            if not r["ok"]:
                runs.append({"level": f, "mesh": mesh.size, **_public(cyc), **solves[0], "solves": solves})
                return failed(f"ccx failed: {r['log_tail'][-600:]}", runs=runs)
            disp = parse_dat(sub / "job.dat", "displacements")
            u = next(iter(disp.values())) if disp else {}
            mags = {n: float(np.linalg.norm(v[:3])) / MM for n, v in u.items()}
            stresses = parse_stresses(sub / "job.dat")
            clamp_mask = np.array([], dtype=int) if _radially_free(sim) else fixed
            peaks = _peak_stress(mesh, body, stresses[max(stresses)] if stresses else {}, clamp_mask, o, ax)
            solves[-1]["stress"] = peaks
            for ob in group:
                if ob.quantity == "max_displacement":
                    vals[ob.id] = max(mags.values(), default=float("nan"))
                elif ob.quantity == "displacement" and ob.location is not None:
                    p = np.asarray(ob.location, float)
                    if cyc:
                        from opencad.sim.sector import into_sector

                        p = into_sector(p, cyc["_o"], cyc["_ax"], cyc["_angle"], cyc["_pitch"])
                    k = int(np.argmin(np.linalg.norm(mesh.nodes - p, axis=1)))
                    vals[ob.id] = mags.get(int(mesh.ids[k]), float("nan"))
                elif ob.quantity == "tip_radial_displacement" and j is not None:
                    vals[ob.id] = tip_radial(mesh, u, o, ax, band)
                elif ob.quantity in ("max_von_mises", "max_von_mises_away_from_clamp") and peaks:
                    scale = {"Pa": 1.0, "MPa": 1e-6}.get(ob.unit)
                    if scale is None:
                        raise ValueError(f"{ob.quantity} does not support unit {ob.unit!r}")
                    site = peaks.get("peak" if ob.quantity == "max_von_mises" else "peak_away_from_clamp")
                    if site is not None:
                        vals[ob.id] = site["von_mises_Pa"] * scale
        solves[0]["seconds"] = sum(s.get("seconds", 0.0) for s in solves)
        runs.append({"level": f, "mesh": mesh.size, **_public(cyc), **solves[0], "solves": solves})
        read = (_read_at_surface(sim, work, runs[-1], obs, rpm_of, o, ax) or {}) if at_surface else {}
        for k, v in {**vals, **read}.items():
            levels.setdefault(k, []).append(v)
        _finish(work, key, vals, runs[-1])  # the stored values keep the default reading; the records hold both
    clamp = (_support_note(sim) if sim.settings.get("supports") else
             "fixed boundaries clamp all three translations" if sim.settings.get("fixed_frame", "cartesian") == "cartesian" else
             f"fixed boundaries hold cylindrical components {sorted(set(map(int, sim.settings.get('fixed_dofs', [1, 2, 3]))))} "
             "(1 radial, 2 tangential, 3 axial) about the rotating joint")
    notes = ["linear elastic, small displacement", clamp,
             "centrifugal speed is the operating case's own value (drive.case_value), else the drive's reference speed; one solve per distinct speed",
             _stress_note(at_surface)]
    if any(ob.quantity == "tip_radial_displacement" for ob in obs):
        notes.append(f"tip_radial_displacement: the largest outward radial displacement about the rotating joint's axis of the nodes within "
                     f"{band:g} mm of the body's outer radius")
    return _pack(sim, obs, levels, runs, notes + _cyclic_notes(sim))


# -------------------------------------------------------------------------------------------- steady thermal / elastic

THERMAL_KEYS = ("youngsModulus", "poissonRatio", "conductivity", "thermalExpansion", "referenceTemperature")


def parse_stresses(path: Path) -> dict[float, dict[tuple[int, int], np.ndarray]]:
    """.dat stresses retain (element, integration point); parse_dat intentionally keys nodal fields only."""
    out: dict[float, dict[tuple[int, int], np.ndarray]] = {}
    cur = None
    for line in path.read_text(encoding="utf-8", errors="replace").splitlines():
        m = re.match(r"\s*stresses .*time\s+([-+0-9.EeDd]+)", line)
        if m:
            cur = out.setdefault(float(m[1].replace("D", "E")), {})
        elif cur is not None and line.strip():
            parts = line.split()
            try:
                if len(parts) != 8:
                    raise ValueError("not a stress row")
                cur[int(parts[0]), int(parts[1])] = np.array([float(v.replace("D", "E")) for v in parts[2:]])
            except ValueError:
                cur = None
    return out


def von_mises(s: np.ndarray) -> float:
    xx, yy, zz, xy, xz, yz = s
    return math.sqrt(((xx - yy)**2 + (yy - zz)**2 + (zz - xx)**2) / 2 + 3 * (xy*xy + xz*xz + yz*yz))


def _ip_temperature(mesh: Any, body: str, temp: dict[int, np.ndarray]) -> dict[tuple[int, int], float]:
    """C3D4/C3D10 shape interpolation at ccx gauss.f's gauss3d4/gauss3d5 locations."""
    el = mesh.elements[body]
    if el.shape[1] == 4:
        weights = np.full((1, 4), .25)
    elif el.shape[1] == 10:
        from opencad.sim.mesh import TET10_EDGES

        lam = np.full((4, 4), (5 - math.sqrt(5)) / 20)
        np.fill_diagonal(lam, (5 + 3 * math.sqrt(5)) / 20)
        weights = np.column_stack([lam * (2 * lam - 1), *[4 * lam[:, a] * lam[:, b] for a, b, _ in TET10_EDGES]])
    else:
        raise ValueError("thermal screening supports only C3D4 and C3D10")
    nodal = np.array([[temp[int(n)][0] for n in row] for row in el])
    values = nodal @ weights.T
    return {(int(e), k + 1): float(t) for e, ts in zip(mesh.elem_ids[body], values) for k, t in enumerate(ts)}


def _curve(sim: Any, body: str) -> tuple[float, list[tuple[float, float]]]:
    prefix = f"{body}.larsonMiller."
    names = [k for k in sim.inputs if k.startswith(prefix)]
    ids = sorted({k[len(prefix):].split(".")[0] for k in names})
    if len(ids) < 2:
        raise KeyError("creep screen requires at least two material Larson-Miller curve points")
    required = [f"{body}.larsonMillerConstant"] + [f"{prefix}{i}.{k}" for i in ids for k in ("stress", "parameter")]
    for key in required:
        iv = sim.inputs[key]
        if getattr(iv, "provenance", None) not in ("stated", "measured", "measured (reference model)") or not getattr(iv, "source", None):
            raise ValueError(f"{key} needs stated/measured provenance and a material source")
        expected = "Pa" if key.endswith(".stress") else "K" if key.endswith(".parameter") else "1"
        if iv.unit != expected:
            raise ValueError(f"{key} must use {expected} (Larson-Miller P is unscaled kelvin)")
    points = sorted((_v(sim, f"{prefix}{i}.stress"), _v(sim, f"{prefix}{i}.parameter")) for i in ids)
    if not all(math.isfinite(x) and x > 0 for point in points for x in point):
        raise ValueError("Larson-Miller curve points must be finite and positive")
    if any(a[0] >= b[0] or a[1] <= b[1] for a, b in pairwise(points)):
        raise ValueError("Larson-Miller stresses must be unique and P must decrease with stress")
    c = _v(sim, f"{body}.larsonMillerConstant")
    if not math.isfinite(c):
        raise ValueError("Larson-Miller C must be finite")
    return c, points


def creep_screen(sim: Any, body: str, stresses: dict[tuple[int, int], np.ndarray],
                 temperatures: dict[tuple[int, int], float]) -> dict[str, Any]:
    c, points = _curve(sim, body)
    frac = float(sim.settings.get("creep_stress_fraction", .8))
    if not 0 < frac <= 1:
        raise ValueError("creep_stress_fraction must be in (0, 1]")
    vm = {k: von_mises(s) for k, s in stresses.items()}
    peak = max(vm.values(), default=0)
    if peak <= 0:
        return unavailable("no positive equivalent stress for the supplied rupture curve")
    candidates = [k for k, stress in vm.items() if stress >= frac * peak]
    if any(k not in temperatures for k in candidates):
        raise ValueError("temperature missing at a stress integration point")
    key = max(candidates, key=lambda k: (temperatures[k], vm[k], k))
    stress, temp = vm[key], temperatures[key]
    if not math.isfinite(temp) or temp <= 0:
        raise ValueError("Larson-Miller requires a positive absolute temperature")
    site = {"element": key[0], "integration_point": key[1], "temperature_K": temp, "von_mises_Pa": stress,
            "stress_threshold_Pa": frac * peak, "constant": c, "curve": [[x, y] for x, y in points],
            "provenance": {k: _input_record(v) for k, v in sim.inputs.items() if k.startswith(f"{body}.larsonMiller")}}
    if not points[0][0] <= stress <= points[-1][0]:
        return unavailable("local stress lies outside the stated Larson-Miller curve; no extrapolation", **site)
    p = float(np.interp(math.log10(stress), np.log10([x for x, _ in points]), [y for _, y in points]))
    exponent = p / temp - c
    if not -300 < exponent < 300:
        return unavailable("rupture life is outside the representable screening range", **site)
    return {"status": "ok", "larson_miller_parameter": p, "creep_life_hours": 10**exponent, **site}


def _thermal_conditions(sim: Any, mesh: Any, body: str) -> list[str]:
    labels = sorted({name.split(".", 1)[1] for name in sim.inputs
                     if name.startswith(("temperature.", "filmCoefficient.", "sinkTemperature."))})
    if not labels:
        raise KeyError("steady thermal analysis needs a fixed temperature or film boundary")
    deck, assigned = [], {}
    for lab in labels:
        nodes = mesh.face_nodes.get(f"{body}:{lab}", [])
        if not len(nodes):
            raise ValueError(f"thermal boundary {lab!r} has no matched mesh nodes")
        fixed = f"temperature.{lab}" in sim.inputs
        film = f"filmCoefficient.{lab}" in sim.inputs or f"sinkTemperature.{lab}" in sim.inputs
        if fixed and film:
            raise ValueError(f"{lab}: choose a fixed temperature or a film condition")
        if fixed:
            t = _v(sim, f"temperature.{lab}")
            if not math.isfinite(t) or t <= 0:
                raise ValueError(f"{lab}: temperature must be positive kelvin")
            deck += ["*BOUNDARY"]
            for node in nodes:
                n = int(node)
                if n in assigned and not math.isclose(assigned[n], t, rel_tol=0, abs_tol=1e-9):
                    raise ValueError(f"node {n} has conflicting fixed temperatures")
                assigned[n] = t
                deck.append(f"{n},11,11,{t:.9e}")
        else:
            h, sink = _v(sim, f"filmCoefficient.{lab}"), _v(sim, f"sinkTemperature.{lab}")
            if not (math.isfinite(h) and h > 0 and math.isfinite(sink) and sink > 0):
                raise ValueError(f"{lab}: film coefficient and sink temperature must be finite and positive")
            faces = mesh.faces.get(f"{body}:{lab}", [])
            if not len(faces):
                raise ValueError(f"film boundary {lab!r} has no matched element faces")
            deck += ["*FILM"] + [f"{e},F{k},{sink:.9e},{h:.9e}" for e, k in faces]
    return deck


def _thermal_solve(sim: Any, obs: list[Any], mesh: Any, fixed: np.ndarray, body: str, work: Path,
                   rpm: float | None, o: Any, ax: Any) -> tuple[dict[str, float], dict[str, Any]]:
    material_units = {"youngsModulus": "Pa", "poissonRatio": "1", "conductivity": "W/mK", "thermalExpansion": "1/K",
                      "referenceTemperature": "K", "density": "kg/m3"}
    for name, iv in sim.inputs.items():
        expected_unit = material_units.get(name[len(body) + 1:]) if name.startswith(f"{body}.") else None
        for prefix, unit in (("temperature.", "K"), ("filmCoefficient.", "W/m2K"), ("sinkTemperature.", "K"), ("pressure.", "Pa")):
            if name.startswith(prefix):
                expected_unit = unit
        if expected_unit and getattr(iv, "unit", expected_unit) != expected_unit:
            raise ValueError(f"{name} must use {expected_unit}")
        if not math.isfinite(float(iv.value)):
            raise ValueError(f"{name} must be finite")
    props = _props(sim, body, THERMAL_KEYS + ("density",))
    for key in THERMAL_KEYS:
        if key not in props:
            raise KeyError(f"{body}.{key}")
    if not all(math.isfinite(v) for v in props.values()):
        raise ValueError("material inputs must be finite")
    if props["youngsModulus"] <= 0 or props["conductivity"] <= 0 or props["referenceTemperature"] <= 0:
        raise ValueError("modulus, conductivity and reference temperature must be positive")
    if not -1 < props["poissonRatio"] < .5:
        raise ValueError("poissonRatio must be between -1 and .5")
    solver = _solver(sim, len(mesh.nodes))
    option = f", SOLVER={solver}" if solver else ""
    heat = deck_mesh(mesh) + deck_material(body, {"conductivity": props["conductivity"]})
    heat += ["*INITIAL CONDITIONS, TYPE=TEMPERATURE", f"NALL,{props['referenceTemperature']:.9e}",
             "*STEP", "*HEAT TRANSFER, STEADY STATE" + option, "1.,1."]
    heat += _thermal_conditions(sim, mesh, body) + ["*NODE PRINT, NSET=NALL", "NT", "*END STEP"]
    hr = _execute(sim, work / "heat", heat)
    if not hr["ok"]:
        raise RuntimeError(f"steady heat solve failed: {hr['log_tail']}")
    blocks = parse_dat(work / "heat" / "job.dat", "temperatures")
    temp = blocks[max(blocks)] if blocks else {}
    if set(temp) != set(map(int, mesh.ids)) or not all(len(v) == 1 and np.isfinite(v[0]) and v[0] > 0 for v in temp.values()):
        raise RuntimeError("heat solve did not return a finite positive temperature for every node")
    deck = deck_mesh(mesh) + deck_material(body, props) + _nset("NFIXED", fixed)
    deck += ["*BOUNDARY", "NFIXED,1,3", "*INITIAL CONDITIONS, TYPE=TEMPERATURE", f"NALL,{props['referenceTemperature']:.9e}",
             "*STEP", "*STATIC" + option, "*TEMPERATURE"]
    deck += [f"{n},{v[0]:.9e}" for n, v in sorted(temp.items())]
    if rpm:
        if props.get("density", 0) <= 0:
            raise KeyError(f"{body}.density (positive, required for centrifugal load)")
        w = rpm * 2 * math.pi / 60
        deck += ["*DLOAD", f"{_set(body)},CENTRIF,{w*w:.9e}," + ",".join(f"{x:.9e}" for x in (* (o * MM), *ax))]
    for name, iv in sim.inputs.items():
        if name.startswith("pressure."):
            faces = mesh.faces.get(f"{body}:{name.split('.', 1)[1]}", [])
            if not faces:
                raise ValueError(f"{name} has no matched element faces")
            deck += ["*DLOAD"] + [f"{e},P{k},{float(iv.value):.9e}" for e, k in faces]
    deck += ["*NODE PRINT, NSET=NALL", "U", f"*EL PRINT, ELSET={_set(body)}", "S", "*END STEP"]
    sr = _execute(sim, work / "static", deck)
    if not sr["ok"]:
        raise RuntimeError(f"thermal static solve failed: {sr['log_tail']}")
    blocks = parse_dat(work / "static" / "job.dat", "displacements")
    disp = blocks[max(blocks)] if blocks else {}
    stresses = parse_stresses(work / "static" / "job.dat")
    stress = stresses[max(stresses)] if stresses else {}
    expected = {(int(e), k) for e in mesh.elem_ids[body] for k in range(1, 5 if mesh.elements[body].shape[1] == 10 else 2)}
    if (set(stress) != expected or set(disp) != set(map(int, mesh.ids))
            or not all(np.isfinite(v).all() for v in [*disp.values(), *stress.values()])):
        raise RuntimeError("static solve returned incomplete or nonfinite displacement/stress fields")
    mags = {n: float(np.linalg.norm(v[:3])) for n, v in disp.items()}
    raw = {"max_temperature": max(v[0] for v in temp.values()), "max_displacement": max(mags.values()),
           "max_von_mises": max(von_mises(s) for s in stress.values())}
    peaks = {}
    if _stress_at(sim) == "surface":
        peaks = {"stress": {"integration_point_von_mises_Pa": raw["max_von_mises"], **surface_peaks(work / "static", True, o, ax)}}
        raw["max_von_mises"] = peaks["stress"]["surface_peak"]["von_mises_Pa"]
    screen = unavailable("no material Larson-Miller curve supplied")
    if any(k.startswith(f"{body}.larsonMiller") for k in sim.inputs):
        screen = creep_screen(sim, body, stress, _ip_temperature(mesh, body, temp))
        if screen["status"] == "ok":
            raw.update({k: screen[k] for k in ("larson_miller_parameter", "creep_life_hours")})
    vals = {}
    for ob in obs:
        q = ob.quantity
        value = raw.get(q)
        if q in ("temperature", "displacement") and ob.location is not None:
            node = int(mesh.ids[np.argmin(np.linalg.norm(mesh.nodes - np.asarray(ob.location), axis=1))])
            value = float(temp[node][0]) if q == "temperature" else mags[node]
        if q == "tip_radial_displacement" and o is not None:
            value = tip_radial(mesh, disp, o, ax, float(sim.settings.get("tip_band_mm", .5))) * MM
        units = {"max_temperature": {"K": 1}, "temperature": {"K": 1}, "max_von_mises": {"Pa": 1, "MPa": 1e-6},
                 "larson_miller_parameter": {"K": 1}, "creep_life_hours": {"h": 1},
                 **{k: {"m": 1, "mm": 1 / MM} for k in ("displacement", "max_displacement", "tip_radial_displacement")}}
        if q in units and ob.unit not in units[q]:
            raise ValueError(f"{q} does not support unit {ob.unit!r}")
        if value is not None:
            vals[ob.id] = float(value) * units[q][ob.unit]
    return vals, {"heat": hr, "static": sr, "creep_screen": screen, "max_temperature_K": float(raw["max_temperature"]),
                  "max_von_mises_Pa": float(raw["max_von_mises"]), "max_displacement_m": raw["max_displacement"], **peaks}


def structural_thermal(sim: Any, obs: list[Any], geom: Any, cases: dict[str, Any]) -> dict[str, Any]:
    if len(sim.bodies) != 1:
        return unavailable("steady thermal/elastic analysis requires exactly one body")
    if sim.settings.get("cyclic_sectors"):
        return unavailable("steady thermal/elastic currently requires the full body; thermal cyclic constraints are not implemented")
    body = sim.bodies[0]
    if any(ob.body and ob.body != body for ob in obs):
        return unavailable("thermal observables must refer to the analyzed body")
    if len(sim.cases) > 1 and any(ob.case is None for ob in obs):
        return unavailable("thermal observables need explicit case ids when more than one case is selected")
    case_ids = sim.cases or [None]
    if any(ob.case is not None and ob.case not in case_ids for ob in obs):
        return unavailable("thermal observable case is not selected in sim.cases")
    levels, runs, uncertainties, incomplete = {}, [], {}, set()
    j, o, ax = _spin(geom, body)
    for ci, cid in enumerate(case_ids):
        if cid is not None and cid not in cases:
            raise KeyError(f"operating case {cid}")
        case = cases.get(cid)
        selected = [ob for ob in obs if ob.case == cid or ob.case is None]
        rpm = _drive_rpm(j, case)
        if j is not None and j.drive is not None and rpm is None and j.drive.case_value:
            raise KeyError(f"centrifugal speed {j.drive.case_value}")
        ladder = sim.levels()
        for li, lv in enumerate(ladder):
            work = geom.work_dir(sim.id) / (f"case-{ci}/level-{lv.factor:g}" if len(case_ids) > 1 else f"level-{lv.factor:g}")
            mesh, _, fixed, _ = _solid_deck(sim, geom, body, float(sim.settings.get("mesh_size_mm", 3)) * lv.factor, work)
            if not len(fixed):
                return unavailable(f"{body} has no fixed boundary: static problem is singular")
            if any(mesh.unmatched.values()):
                raise ValueError(f"unmatched boundary faces: {mesh.unmatched}")
            vals, detail = _thermal_solve(sim, selected, mesh, fixed, body, work, rpm, o, ax)
            runs.append({"level": lv.factor, "case": cid, "mesh": mesh.size, **detail})
            incomplete.update(ob.id for ob in selected if ob.id not in vals)
            for key, value in vals.items():
                levels.setdefault(key, []).append(value)
            if li != len(ladder) - 1:
                continue
            uncertain = [(k, iv) for k, iv in sim.inputs.items() if getattr(iv, "uncertainty", None)]
            sums, errors = {ob.id: 0.0 for ob in selected}, {ob.id: [] for ob in selected}
            for ui, (key, iv) in enumerate(uncertain):
                delta = float(iv.uncertainty)
                samples = []
                try:
                    for sign, label in ((-1, "minus"), (1, "plus")):
                        perturbed = copy.deepcopy(sim)
                        perturbed.inputs[key].value = float(iv.value) + sign * delta
                        v, _ = _thermal_solve(perturbed, selected, mesh, fixed, body, work / f"uncertainty-{ui}-{label}", rpm, o, ax)
                        samples.append(v)
                    for ob in selected:
                        if ob.id in samples[0] and ob.id in samples[1]:
                            sums[ob.id] += ((samples[1][ob.id] - samples[0][ob.id]) / 2)**2
                        else:
                            errors[ob.id].append(f"{key}: perturbed observable unavailable")
                except (KeyError, ValueError, RuntimeError) as exc:
                    for ob in selected:
                        errors[ob.id].append(f"{key}: {exc}")
            for ob in selected:
                uncertainties[ob.id] = {"u_input": None if errors[ob.id] else math.sqrt(sums[ob.id]),
                                        "input_uncertainty_errors": errors[ob.id], "input_uncertainty_method": "independent centered +/-1 sigma, finest mesh"}
    for key in incomplete:
        levels.pop(key, None)
    result = _pack(sim, obs, levels, runs, [*ASSUMPTIONS[:3], *([_stress_note(True)] if _stress_at(sim) == "surface" else [])])
    result["inputs_used"] = {k: _input_record(v) for k, v in sim.inputs.items()}
    for ob in obs:
        result["observables"][ob.id].update(uncertainties.get(ob.id, {}))
        if ob.id in incomplete:
            result["observables"][ob.id]["u_input"] = None
        if ob.quantity in ("creep_life_hours", "larson_miller_parameter") and ob.id not in levels:
            result["observables"][ob.id]["note"] = "creep screen unavailable; see runs[].creep_screen for missing curve or range limits"
    return result


def tip_radial(mesh: Any, u: dict[int, np.ndarray], o: np.ndarray, ax: np.ndarray, band: float) -> float:
    """Largest outward radial displacement (mm) about the axis over the nodes within `band` mm of the largest node radius."""
    w = mesh.nodes - o
    radial = w - np.outer(w @ ax, ax)
    r = np.linalg.norm(radial, axis=1)
    tip = r >= r.max() - band
    e = radial[tip] / r[tip, None]
    disp = np.array([u.get(int(n), np.full(3, np.nan))[:3] for n in mesh.ids[tip]]) / MM
    return float(np.nanmax(np.einsum("ij,ij->i", disp, e)))


def _cyclic_notes(sim: Any) -> list[str]:
    n = int(sim.settings.get("cyclic_sectors", 0) or 0)
    if not n:
        return []
    out = [(f"one of {n} identical sectors about the rotating joint's axis with cyclic symmetry (*CYCLIC SYMMETRY MODEL); the cut faces are "
            "meshed periodically and tied")]
    if sim.physics == "structural_static":
        out.append("a cyclic static is the nodal-diameter-0 solution: the load must repeat every sector (centrifugal, uniform pressure)")
    return out


def campbell_check(families: list[dict[str, Any]], engine_orders: list[int], speeds: dict[str, float]) -> dict[str, Any]:
    """Constant-frequency Campbell screen. Distances are normalized by each candidate crossing's rpm."""
    if not engine_orders or any(isinstance(n, bool) or not math.isfinite(float(n)) or int(n) != n or n <= 0 for n in engine_orders):
        raise ValueError("engine_orders must be a nonempty list of positive integers")
    if not speeds or any(not math.isfinite(v) or v < 0 for v in speeds.values()):
        raise ValueError("Campbell needs finite nonnegative case speeds in rpm")
    orders = sorted(set(map(int, engine_orders)))
    lo, hi = min(speeds.values()), max(speeds.values())
    rows, all_crossings = [], []
    for mode in families:
        freq = float(mode["frequency_hz"])
        if not math.isfinite(freq) or freq <= 0:
            raise ValueError("Campbell frequencies must be finite and positive")
        lines = []
        for order in orders:
            rpm = 60 * freq / order
            inside = lo <= rpm <= hi
            margin = max(lo - rpm, rpm - hi, 0.0) / rpm
            crossing = {"engine_order": order, "rpm": rpm, "in_range": inside, "campbell_margin": margin,
                        "case_margins": {cid: abs(v - rpm) / rpm for cid, v in speeds.items()}}
            lines.append(crossing)
            if inside:
                all_crossings.append({**mode, **crossing})
        nearest = min(lines, key=lambda row: (row["campbell_margin"], row["rpm"], row["engine_order"]))
        rows.append({**mode, "engine_orders": lines, "crossings": [r for r in lines if r["in_range"]],
                     "nearest_crossing_rpm": nearest["rpm"], "campbell_margin": nearest["campbell_margin"],
                     "case_margins": {cid: min(r["case_margins"][cid] for r in lines) for cid in speeds}})
    if not rows:
        raise ValueError("Campbell needs at least one computed mode family")
    grid = sorted({lo, hi, *speeds.values(), *(r["rpm"] for r in all_crossings)})
    return {"speed_range_rpm": [lo, hi], "case_speeds_rpm": speeds, "families": rows, "crossings": all_crossings,
            "campbell_margin": min(r["campbell_margin"] for r in rows),
            "case_margins": {cid: min(r["case_margins"][cid] for r in rows) for cid in speeds},
            "series": {"rpm": grid,
                       "engine_orders": [{"order": n, "frequency_hz": [n * rpm / 60 for rpm in grid]} for n in orders],
                       "mode_families": [{**m, "frequency_hz": [m["frequency_hz"] for _ in grid]} for m in families]},
            "assumption": ASSUMPTIONS[3]}


def _campbell_speeds(sim: Any, cases: dict[str, Any]) -> dict[str, float]:
    key = str(sim.settings.get("speed_key", "speedRpm"))
    if not sim.cases:
        raise KeyError("Campbell needs sim.cases containing operating speeds")
    speeds = {}
    for cid in sim.cases:
        case = cases[cid]
        if case.units.get(key, "rpm") != "rpm":
            raise ValueError(f"Campbell case {cid}: {key} must use rpm")
        speeds[cid] = float(case.values[key])
    return speeds


def modal(sim: Any, obs: list[Any], geom: Any, cases: dict[str, Any]) -> dict[str, Any]:
    body = sim.bodies[0]
    h0 = float(sim.settings.get("mesh_size_mm", 5.0))
    n = int(sim.settings.get("modes", 10))
    sectors = int(sim.settings.get("cyclic_sectors", 0) or 0)
    nd = tuple(int(k) for k in (sim.settings.get("nodal_diameters") or [0, sectors // 2]))
    ladder = sim.levels()  # declared coarse to fine
    orders = sim.settings.get("engine_orders")
    speeds = _campbell_speeds(sim, cases) if orders is not None else {}
    if orders is not None:
        campbell_check([{ "nodal_diameter": None, "mode": 1, "frequency_hz": 1.0}], orders, speeds)
    narrow = sectors and len(ladder) > 1 and not sim.settings.get("cyclic_full_sweep", False) and orders is None
    coarsest_min: dict[int, float] = {}
    coarsest_label = getattr(ladder[0], "label", f"{ladder[0].factor:g}") if ladder else ""
    levels: dict[str, list[float]] = {}
    runs = []
    for i, lv in enumerate(ladder):
        f = lv.factor
        selected = nd
        selection: dict[str, Any] = {"case_speeds_rpm": speeds} if orders is not None else {}
        if sectors:
            if narrow and i:
                argmin = min(coarsest_min, key=lambda d: (coarsest_min[d], d))
                width = min(3, nd[1] - nd[0] + 1)
                lo = max(nd[0], min(argmin - 1, nd[1] - width + 1))
                selected = (lo, lo + width - 1)
            selection["nodal_diameters"] = list(range(selected[0], selected[1] + 1))
            if selected != nd:
                selection.update(narrowed_from=coarsest_label,
                                 coarsest_min_frequencies_hz={str(k): v for k, v in coarsest_min.items()})
        work = geom.work_dir(sim.id) / f"level-{f:g}"
        key, raw = (_level_key(sim, obs, geom, body, f, None, cyclic=selection or None, raw=r) for r in (False, True))
        done = _reused(geom, sim.id, work.name, key, raw)
        if done is not None:
            run, vals = {**done["run"], "reused": True}, done["values"]
            runs.append(run)
        else:
            mesh, deck, _, cyc = _solid_deck(sim, geom, body, h0 * f, work)
            frequency = "*FREQUENCY" + (f", SOLVER={_solver(sim)}" if _solver(sim) else "")
            if cyc:
                cyc.update(selection)
                deck += ["*STEP", frequency, f"{2 * n}",
                         f"*SELECT CYCLIC SYMMETRY MODES, NMIN={selected[0]}, NMAX={selected[1]}", "*END STEP"]
            else:
                deck += ["*STEP", frequency, f"{n}", "*END STEP"]
            r = _execute(sim, work, deck)
            run = {"level": f, "mesh": mesh.size, **_public(cyc), **r}
            runs.append(run)
            if not r["ok"]:
                return failed(f"ccx failed: {r['log_tail'][-600:]}", runs=runs)
            if cyc:
                from opencad.sim.sector import full_wheel

                per_nd = parse_cyclic_frequencies(work / "job.dat")
                run["frequencies_by_nodal_diameter"] = {str(k): v for k, v in per_nd.items()}
                freqs = full_wheel(per_nd, sectors)
            else:
                freqs = parse_frequencies(work / "job.dat")
            run["frequencies_hz"] = freqs
            if orders is not None:
                families = ([{"nodal_diameter": d, "mode": k, "frequency_hz": freq}
                             for d, fs in sorted(per_nd.items()) for k, freq in enumerate(fs, 1)] if cyc else
                            [{"nodal_diameter": None, "mode": k, "frequency_hz": freq} for k, freq in enumerate(freqs, 1)])
                run["campbell"] = campbell_check(families, orders, speeds)
            vals: dict[str, float] = {}
            for ob in obs:
                m = re.match(r"natural_frequency_(\d+)$", ob.quantity)
                if m and 1 <= int(m.group(1)) <= len(freqs):
                    vals[ob.id] = freqs[int(m.group(1)) - 1]
                elif ob.quantity == "campbell_margin" and orders is not None:
                    if ob.unit not in ("1", "fraction"):
                        raise ValueError("campbell_margin requires unit 1 or fraction")
                    vals[ob.id] = (run["campbell"]["case_margins"][ob.case] if ob.case else run["campbell"]["campbell_margin"])
        if sectors:
            minima = {int(k): min(fs) for k, fs in run["frequencies_by_nodal_diameter"].items() if fs}
            if set(minima) != set(selection["nodal_diameters"]) or not all(math.isfinite(v) for v in minima.values()):
                return failed(f"the cyclic sweep at level {f:g} did not return a finite minimum for every selected nodal diameter", runs=runs)
            if narrow and i == 0:
                coarsest_min = minima
        for k, v in vals.items():
            levels.setdefault(k, []).append(v)
        if done is None:
            _finish(work, key, vals, run)
    notes = ["linear modal analysis about the unloaded state",
             _support_note(sim) if sim.settings.get("supports") else "fixed boundaries clamp all three translations"]
    if sectors:
        notes.append(f"nodal diameters {nd[0]} to {nd[1]}, {n} modes each; natural_frequency_k counts the whole wheel's modes among "
                     "the solved diameters (a nodal diameter between 0 and N/2 is a degenerate pair)")
        if narrow:
            notes.append(f"finer levels solve the minimum-frequency nodal diameter at level {coarsest_label} and its two nearest neighbours "
                         "within the swept range; the first frequency is the minimum over the solved diameters")
    result = _pack(sim, obs, levels, runs, notes + _cyclic_notes(sim))
    if orders is not None:
        result["campbell"] = runs[-1]["campbell"]
        result["series"] = {"campbell": result["campbell"]["series"]}
        result["assumptions"].append(ASSUMPTIONS[3])
        result["assumptions"].append("Campbell checks force the full configured nodal-diameter sweep on every mesh level.")
    return result


def _pack(sim: Any, obs: list[Any], levels: dict[str, list[float]], runs: list[dict[str, Any]], assumptions: list[str]) -> dict[str, Any]:
    out, ref = _studies(sim, obs, levels)
    solver = {}
    if _container_solver(sim):
        execution = (runs[-1].get("static") or runs[-1]) if runs else {}
        solver = {"name": "calculix", "linear_solver": _solver(sim).lower(), "version": "2.22 (image recipe; see digest)",
                  "image": execution.get("image", str(sim.settings.get("image", PARDISO_IMAGE))),
                  "runtime": execution.get("runtime"), "digest": execution.get("digest"), "binary": "ccx (container)"}
    else:
        solver = {"name": "calculix", "version": version(), "binary": CCX}
    return {"status": "ok", "solver": solver, "model": sim.physics, "observables": out, "runs": runs,
            "refinement": ref, "assumptions": assumptions}


def run(sim: Any, obs: list[Any], geom: Any, cases: dict[str, Any]) -> dict[str, Any]:
    try:
        if _container_solver(sim):
            _solver(sim)  # validate the explicit in-image fallback before checking the runtime
            from opencad.sim import runtime

            rt = runtime.detect()
            image = str(sim.settings.get("image", PARDISO_IMAGE))
            if rt is None or not runtime.has_image(image, rt):
                return unavailable(f"PARDISO needs a running container runtime and local image {image}")
        elif not available():
            return unavailable(f"CalculiX not found at {CCX} (OPENCAD_CCX)")
        fn = {"thermal_transient": thermal_transient, "structural_static": structural_static, "modal": modal}.get(sim.physics)
        if fn is None:
            return unavailable(f"physics {sim.physics} is not implemented in the CalculiX adapter")
        return fn(sim, obs, geom, cases)
    except (ImportError, KeyError) as exc:
        return unavailable(f"CalculiX dependency or input missing: {exc}")
    except (ValueError, RuntimeError, OSError, ArithmeticError) as exc:
        return failed(f"CalculiX: {exc}")
