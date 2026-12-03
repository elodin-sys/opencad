"""Versioned experimental measurement operators independent of solver scoring.

The conservative continuous-plane reduction remains the physics/accounting view.
These operators mimic sparse experimental sampling for comparison, while retaining
their own source, completeness and hash.  A reduction key binds raw solution files
to an operator without changing the CFD solve key.
"""

from __future__ import annotations

import argparse
import dataclasses
import hashlib
import json
import math
import re
from collections.abc import Iterable
from pathlib import Path
from typing import Any

import numpy as np

GAMMA = 1.4
CP = 1004.5


@dataclasses.dataclass(frozen=True)
class OperatorSpec:
    id: str
    version: int
    source: tuple[str, ...]
    stations: tuple[str, ...]
    reduction: str
    radial_spans: tuple[float, ...] = ()
    circumferential_samples: int = 0
    probe_sets: int = 1
    complete: bool = True
    missing: tuple[str, ...] = ()

    @property
    def hash(self) -> str:
        raw = json.dumps(dataclasses.asdict(self), sort_keys=True, separators=(",", ":"))
        return hashlib.sha256(raw.encode()).hexdigest()

    def record(self) -> dict[str, Any]:
        return {**dataclasses.asdict(self), "hash": self.hash}


ROTOR37_SPANS = (0.05001, 0.10001, 0.15002, 0.20001, 0.24999, 0.3, 0.37, 0.44, 0.51,
                 0.58, 0.65001, 0.70001, 0.75, 0.80001, 0.84999, 0.90002, 0.94001, 0.97)
STAGE35_SPANS = (0.05, 0.10, 0.15, 0.30, 0.50, 0.70, 0.85, 0.90, 0.95)

LS89_OUTLET = OperatorSpec(
    id="vki-ls89-outlet-22tap-two-pitch",
    version=1,
    source=(
        "VKI TN-174: outlet plane x=53.0 mm, 16 mm axially behind the trailing-edge plane",
        "Cação et al. 2019, IJTPP 4(4):37: 22 outlet wall taps over two pitches",
    ),
    stations=("outlet x=53.0 mm",),
    reduction="sample 22 equally spaced tap centres over two pitches; convert each static pressure to local isentropic Mach before averaging",
    circumferential_samples=22,
    complete=False,
    missing=("the public text does not tabulate the absolute pitchwise origin of the first outlet tap",),
)

ROTOR37_RAKE_V1 = OperatorSpec(
    id="nasa-rotor37-18-radius-rake",
    version=1,
    source=(
        "NASA TM-107310 sections 3.1/3.2: station 1 and 4 radial aerodynamic-probe surveys and reduction",
        "NASA TMR Rotor37_exp.zip, rotor 37 exp data.xlsx, exit data: 18 published span positions",
        "Szymanski and Zawadzki 2023 GPPS-TC-2023-0287: fixed annuli and 10 numerical pitch samples",
    ),
    stations=("station 1 z=-41.9 mm", "station 4 z=106.7 mm"),
    reduction=("mass-average total pressure, total temperature and velocity circumferentially at each radius; "
               "weight each radius by rho*Vz times its midpoint-bounded annulus; energy-average total pressure radially, "
               "mass-average total temperature and velocity radially"),
    radial_spans=ROTOR37_SPANS,
    circumferential_samples=10,
)

STAGE35_RAKE_V1 = OperatorSpec(
    id="nasa-stage35-9x9-two-probe-rake",
    version=1,
    source=(
        "NASA TP-1338 pp.3-4 and Tables V/VI: two probe sets, nine radial and nine circumferential positions",
        "NASA TP-1338: mass-average total temperature; energy-average total pressure; average the two reduced probe sets",
    ),
    stations=("station 1 upstream of rotor", "station 3 downstream of stator"),
    reduction=("reduce each probe set independently over nine circumferential positions at each of nine radii, then average "
               "the two sets; energy-average total pressure and mass-average total temperature radially"),
    radial_spans=STAGE35_SPANS,
    circumferential_samples=9,
    probe_sets=2,
    complete=False,
    missing=("TP-1338 does not numerically tabulate the two probes' circumferential offsets or raw station-3 samples",),
)

def _rotating_velocity_images(spec: OperatorSpec) -> OperatorSpec:
    return dataclasses.replace(spec, version=2, reduction=(
        spec.reduction + "; rotate Cartesian velocity with each periodic passage before interpolation"
    ))


ROTOR37_RAKE = _rotating_velocity_images(ROTOR37_RAKE_V1)
STAGE35_RAKE_V2 = _rotating_velocity_images(STAGE35_RAKE_V1)
STAGE35_RAKE = dataclasses.replace(
    STAGE35_RAKE_V2, version=3,
    reduction=("For a single midpoint-phased numerical probe set, mass-average total pressure's isentropic "
               "enthalpy equivalent both around each radius and across the annuli. Mass-average total temperature "
               "and velocity; rotate Cartesian velocity with each periodic passage before interpolation. "
               "The two measured probe-set phases are unknown."),
)
OPERATORS = {f"{spec.id}@{spec.version}": spec for spec in (
    LS89_OUTLET, ROTOR37_RAKE_V1, STAGE35_RAKE_V1, ROTOR37_RAKE, STAGE35_RAKE_V2, STAGE35_RAKE
)}


def reduction_key(spec: OperatorSpec, files: Iterable[Path]) -> tuple[str, dict[str, str]]:
    """Hash an operator and immutable raw solution files; independent of the solve key."""

    hashes = {}
    digest = hashlib.sha256((spec.hash + "\n").encode())
    for path in sorted((Path(p) for p in files), key=lambda p: str(p)):
        with path.open("rb") as stream:
            value = hashlib.file_digest(stream, "sha256").hexdigest()
        hashes[str(path)] = value
        digest.update(str(path).encode())
        digest.update(b"\0")
        digest.update(value.encode())
        digest.update(b"\0")
    return digest.hexdigest(), hashes


def annulus_areas(spans: Iterable[float], hub_radius: float, tip_radius: float) -> tuple[np.ndarray, np.ndarray, np.ndarray]:
    """Probe radii, midpoint-bounded full-annulus areas, and their radial edges."""

    f = np.asarray(tuple(spans), float)
    if len(f) < 2 or np.any(np.diff(f) <= 0) or f[0] <= 0 or f[-1] >= 1 or not tip_radius > hub_radius > 0:
        raise ValueError("rake spans must be strictly inside (0, 1), ordered, with positive hub/tip radii")
    radii = hub_radius + f * (tip_radius - hub_radius)
    edges = np.r_[hub_radius, 0.5 * (radii[:-1] + radii[1:]), tip_radius]
    return radii, math.pi * np.diff(edges ** 2), edges


def energy_average(values: np.ndarray, weights: np.ndarray, gamma: float = GAMMA) -> float:
    """Pressure's isentropic-enthalpy (energy) average."""

    values, weights = np.asarray(values, float), np.asarray(weights, float)
    use = np.isfinite(values) & np.isfinite(weights) & (values > 0) & (weights > 0)
    if not use.any():
        return float("nan")
    k = (gamma - 1.0) / gamma
    return float(np.average(values[use] ** k, weights=weights[use]) ** (1.0 / k))


def mass_average(values: np.ndarray, weights: np.ndarray) -> float:
    values, weights = np.asarray(values, float), np.asarray(weights, float)
    use = np.isfinite(values) & np.isfinite(weights) & (weights > 0)
    return float(np.average(values[use], weights=weights[use])) if use.any() else float("nan")


def opposed_aperture_pressure(
    samples_pa: dict[str, np.ndarray],
    weights: dict[str, np.ndarray] | None = None,
    *,
    upstream: tuple[str, str] = ("p2a", "p2b"),
    downstream: tuple[str, str] = ("p3a", "p3b"),
) -> dict[str, Any]:
    """Area-average four aperture footprints and equal-weight each opposed pair; invalid samples never fall back."""

    means: dict[str, float] = {}
    counts: dict[str, int] = {}
    for name in (*upstream, *downstream):
        if name not in samples_pa:
            raise ValueError(f"missing pressure aperture {name!r}")
        values = np.asarray(samples_pa[name], float).reshape(-1)
        area = np.ones_like(values) if weights is None or name not in weights else np.asarray(weights[name], float).reshape(-1)
        if len(values) == 0 or len(values) != len(area):
            raise ValueError(f"pressure aperture {name!r} has invalid sample/weight count")
        if not np.isfinite(values).all() or not np.isfinite(area).all() or np.any(area <= 0):
            raise ValueError(f"pressure aperture {name!r} has nonfinite samples or nonpositive weights")
        means[name] = float(np.average(values, weights=area))
        counts[name] = len(values)
    p_up = 0.5 * (means[upstream[0]] + means[upstream[1]])
    p_down = 0.5 * (means[downstream[0]] + means[downstream[1]])
    return {
        "aperture_pressure_pa": means,
        "samples": counts,
        "upstream_pressure_pa": p_up,
        "downstream_pressure_pa": p_down,
        "pressure_difference_pa": p_down - p_up,
        "upstream_pair_spread_pa": abs(means[upstream[0]] - means[upstream[1]]),
        "downstream_pair_spread_pa": abs(means[downstream[0]] - means[downstream[1]]),
        "pair_weighting": "equal",
    }


def reduce_plane_flux(
    *,
    area_m2: np.ndarray,
    density_kg_m3: np.ndarray,
    velocity_m_s: np.ndarray,
    pressure_pa: np.ndarray,
    points_m: np.ndarray | None = None,
    axis: tuple[float, float, float] | np.ndarray = (0.0, 0.0, 1.0),
    origin_m: tuple[float, float, float] | np.ndarray = (0.0, 0.0, 0.0),
    temperature_k: np.ndarray | None = None,
    cp_j_kg_k: float = CP,
    mass_floor_kg_s: float = 1e-6,
    conditioning_ratio_min: float = 0.01,
) -> dict[str, Any]:
    """Signed full-plane mass/energy/angular-momentum reduction with separately retained forward and reverse flow."""

    area = np.asarray(area_m2, float).reshape(-1)
    rho = np.asarray(density_kg_m3, float).reshape(-1)
    velocity = np.asarray(velocity_m_s, float)
    pressure = np.asarray(pressure_pa, float).reshape(-1)
    if velocity.shape != (len(area), 3) or any(len(values) != len(area) for values in (rho, pressure)):
        raise ValueError("plane samples need matching area, density, pressure and Nx3 velocity arrays")
    if not np.isfinite(area).all() or not np.isfinite(rho).all() or not np.isfinite(velocity).all() or not np.isfinite(pressure).all():
        raise ValueError("plane samples must be finite")
    if np.any(area <= 0) or np.any(rho <= 0):
        raise ValueError("plane samples need positive area and density")
    axis = np.asarray(axis, float)
    if axis.shape != (3,) or not np.isfinite(axis).all() or np.linalg.norm(axis) == 0:
        raise ValueError("plane axis must be a finite nonzero vector")
    axis /= np.linalg.norm(axis)
    un = velocity @ axis
    volume = un * area
    mass = rho * volume
    forward, reverse = mass > 0, mass < 0
    mplus, mminus, mnet = float(mass[forward].sum()), float(mass[reverse].sum()), float(mass.sum())
    qplus, qminus, qnet = float(volume[forward].sum()), float(volume[reverse].sum()), float(volume.sum())
    through = mplus - mminus
    conditioned = abs(mnet) > mass_floor_kg_s and (through <= mass_floor_kg_s or abs(mnet) / through >= conditioning_ratio_min)

    def means(values: np.ndarray) -> dict[str, float | None]:
        values = np.asarray(values, float)
        return {
            "forward": float(np.sum(values[forward] * mass[forward]) / mplus) if mplus > mass_floor_kg_s else None,
            "reverse": float(np.sum(values[reverse] * mass[reverse]) / mminus) if -mminus > mass_floor_kg_s else None,
            "net": float(np.sum(values * mass) / mnet) if conditioned else None,
        }

    speed2 = np.einsum("ij,ij->i", velocity, velocity)
    total_pressure = pressure + 0.5 * rho * speed2
    result: dict[str, Any] = {
        "mass_flow_kg_s": {"net": mnet, "forward": mplus, "reverse": mminus},
        "volume_flow_m3_s": {"net": qnet, "forward": qplus, "reverse": qminus},
        "reverse_area_fraction": float(area[reverse].sum() / area.sum()),
        "static_pressure_pa": means(pressure),
        "total_pressure_pa": means(total_pressure),
        "mechanical_energy_flux_w": float(np.sum(volume * total_pressure)),
        "net_mean_conditioned": conditioned,
    }
    if points_m is not None:
        points = np.asarray(points_m, float)
        origin = np.asarray(origin_m, float)
        if points.shape != velocity.shape or origin.shape != (3,):
            raise ValueError("plane points must be Nx3 and origin must be length 3")
        angular_momentum = np.cross(points - origin, velocity) @ axis
        radius = np.linalg.norm((points - origin) - np.outer((points - origin) @ axis, axis), axis=1)
        tangential = np.divide(angular_momentum, radius, out=np.full(len(radius), np.nan), where=radius > 0)
        result["angular_momentum_flux_nm"] = float(np.sum(mass * angular_momentum))
        result["tangential_velocity_m_s"] = means(tangential)
    if temperature_k is not None:
        temperature = np.asarray(temperature_k, float).reshape(-1)
        if len(temperature) != len(area) or not np.isfinite(temperature).all() or np.any(temperature <= 0):
            raise ValueError("plane temperature samples must be finite and positive")
        total_temperature = temperature + speed2 / (2 * cp_j_kg_k)
        result["total_temperature_k"] = means(total_temperature)
        result["total_enthalpy_flux_w"] = float(np.sum(mass * cp_j_kg_k * total_temperature))
    return result


def reduce_surface_moment(
    *,
    points_m: np.ndarray,
    area_m2: np.ndarray,
    pressure_pa: np.ndarray,
    solid_to_fluid_normal: np.ndarray,
    viscous_traction_pa: np.ndarray | None = None,
    origin_m: tuple[float, float, float] | np.ndarray = (0.0, 0.0, 0.0),
) -> dict[str, Any]:
    """Fluid-on-solid force and moment from pressure plus viscous traction on a declared rotating surface."""

    points = np.asarray(points_m, float)
    area = np.asarray(area_m2, float).reshape(-1)
    pressure = np.asarray(pressure_pa, float).reshape(-1)
    normal = np.asarray(solid_to_fluid_normal, float)
    viscous = np.zeros_like(normal) if viscous_traction_pa is None else np.asarray(viscous_traction_pa, float)
    if points.shape != normal.shape or normal.shape != viscous.shape or points.ndim != 2 or points.shape[1] != 3:
        raise ValueError("surface points, normals and viscous traction must be matching Nx3 arrays")
    if len(area) != len(points) or len(pressure) != len(points):
        raise ValueError("surface area and pressure sample counts must match points")
    if not all(np.isfinite(values).all() for values in (points, area, pressure, normal, viscous)) or np.any(area <= 0):
        raise ValueError("surface samples must be finite with positive areas")
    unit = np.linalg.norm(normal, axis=1)
    if np.any(unit <= 0):
        raise ValueError("surface normals must be nonzero")
    normal = normal / unit[:, None]
    force_samples = (-pressure[:, None] * normal + viscous) * area[:, None]
    moment_samples = np.cross(points - np.asarray(origin_m, float), force_samples)
    pressure_force = (-pressure[:, None] * normal) * area[:, None]
    viscous_force = viscous * area[:, None]
    return {
        "force_n": force_samples.sum(axis=0).tolist(),
        "moment_nm": moment_samples.sum(axis=0).tolist(),
        "pressure_force_n": pressure_force.sum(axis=0).tolist(),
        "viscous_force_n": viscous_force.sum(axis=0).tolist(),
        "pressure_moment_nm": np.cross(points - np.asarray(origin_m, float), pressure_force).sum(axis=0).tolist(),
        "viscous_moment_nm": np.cross(points - np.asarray(origin_m, float), viscous_force).sum(axis=0).tolist(),
    }


def turbine_power(moment_nm: np.ndarray, omega_rad_s: np.ndarray) -> dict[str, float]:
    moment = np.asarray(moment_nm, float)
    omega = np.asarray(omega_rad_s, float)
    if moment.shape != (3,) or omega.shape != (3,) or not np.isfinite([moment, omega]).all():
        raise ValueError("moment and angular velocity must be finite length-3 vectors")
    power = float(moment @ omega)
    return {"fluid_moment_nm": moment.tolist(), "omega_rad_s": omega.tolist(), "extracted_power_w": power}


def isentropic_efficiency(pressure_ratio: float, temperature_ratio: float, gamma: float = GAMMA) -> float:
    return (pressure_ratio ** ((gamma - 1.0) / gamma) - 1.0) / (temperature_ratio - 1.0)


def corrected_compressor_conditions(
    mass_flow_kgs: float,
    speed_rpm: float,
    inlet_total_pressure_pa: float,
    inlet_total_temperature_k: float,
    *,
    reference_pressure_pa: float = 101325.0,
    reference_temperature_k: float = 288.15,
) -> dict[str, float]:
    if min(mass_flow_kgs, speed_rpm, inlet_total_pressure_pa, inlet_total_temperature_k) <= 0:
        raise ValueError("corrected compressor conditions need positive flow, speed, pressure and temperature")
    theta = inlet_total_temperature_k / reference_temperature_k
    delta = inlet_total_pressure_pa / reference_pressure_pa
    return {
        "corrected_mass_flow_kgs": mass_flow_kgs * math.sqrt(theta) / delta,
        "corrected_speed_rpm": speed_rpm / math.sqrt(theta),
        "theta": theta,
        "delta": delta,
    }


def compressor_performance(inlet: dict[str, float], outlet: dict[str, float], *, gamma: float = GAMMA) -> dict[str, float]:
    pr = float(outlet["p0_pa"]) / float(inlet["p0_pa"])
    tr = float(outlet["t0_k"]) / float(inlet["t0_k"])
    if pr <= 0 or tr <= 1:
        raise ValueError("compressor performance needs positive pressure ratio and a total-temperature rise")
    return {
        "total_pressure_ratio": pr,
        "total_temperature_ratio": tr,
        "isentropic_efficiency": isentropic_efficiency(pr, tr, gamma),
    }


def physical_stall_classification(
    pressure_ratio: np.ndarray,
    casing_pressure: np.ndarray,
    vibration: np.ndarray,
    *,
    exit_code: int = 0,
) -> dict[str, Any]:
    """Rig-only stall label; a solver exit can never become physical stall evidence."""

    pr, casing, vib = (np.asarray(values, float) for values in (pressure_ratio, casing_pressure, vibration))
    if exit_code != 0:
        return {"classification": "solver_failure", "physical": False, "reason": f"solver exit {exit_code}"}
    if min(len(pr), len(casing), len(vib)) < 32 or not all(np.isfinite(x).all() for x in (pr, casing, vib)):
        return {"classification": "missing", "physical": False, "reason": "finite rig histories are required"}
    n = min(len(pr), len(casing), len(vib)) // 4
    pr_drop = (float(np.mean(pr[:n])) - float(np.mean(pr[-n:]))) / max(abs(float(np.mean(pr[:n]))), 1e-30)

    def growth(values: np.ndarray) -> float:
        return float(np.std(values[-n:]) / max(np.std(values[-2 * n:-n]), 1e-30))

    casing_growth, vibration_growth = growth(casing), growth(vib)
    if pr_drop >= 0.05 and max(casing_growth, vibration_growth) >= 1.5:
        label, reason = "stalled", "sustained pressure-ratio collapse with growing casing/vibration signature"
    elif max(casing_growth, vibration_growth) >= 1.5:
        label, reason = "unstable", "growing casing-pressure or vibration signature"
    else:
        label, reason = "stable", "bounded rig dynamics and no sustained pressure-ratio collapse"
    return {"classification": label, "physical": True, "pressure_ratio_drop": pr_drop,
            "casing_growth": casing_growth, "vibration_growth": vibration_growth, "reason": reason}


def reduce_rake(samples: dict[str, np.ndarray], spans: Iterable[float], hub_radius: float, tip_radius: float,
                *, gamma: float = GAMMA, operator: OperatorSpec | None = None) -> dict[str, Any]:
    """Reduce one sampled probe set. The legacy default mass-averages pressure around each radius."""

    required = ("rho", "axial_velocity", "tangential_velocity", "radial_velocity", "p0", "t0")
    arrays = {name: np.asarray(samples[name], float) for name in required}
    shape = arrays["rho"].shape
    if len(shape) != 2 or any(value.shape != shape for value in arrays.values()):
        raise ValueError("rake sample fields must share shape (radial positions, circumferential samples)")
    radii, areas, edges = annulus_areas(spans, hub_radius, tip_radius)
    if shape[0] != len(radii):
        raise ValueError(f"rake has {shape[0]} radial rows, operator needs {len(radii)}")
    cell_area = areas[:, None] / shape[1]
    signed = arrays["rho"] * arrays["axial_velocity"] * cell_area
    positive = np.clip(signed, 0.0, None)
    finite = np.logical_and.reduce([np.isfinite(value) for value in arrays.values()])
    weights = np.where(finite, positive, 0.0)
    row_flow = weights.sum(axis=1)

    def row_mean(name: str) -> np.ndarray:
        return np.array([mass_average(arrays[name][i], weights[i]) for i in range(shape[0])])

    if operator is not None and (operator.id, operator.version) == (STAGE35_RAKE.id, STAGE35_RAKE.version):
        p0 = np.array([energy_average(p, w, gamma) for p, w in zip(arrays["p0"], weights)])
    else:
        p0 = row_mean("p0")
    t0 = row_mean("t0")
    va, vt, vr = row_mean("axial_velocity"), row_mean("tangential_velocity"), row_mean("radial_velocity")
    profile = [
        {
            "span_pct": 100.0 * float(span),
            "radius_m": float(radius),
            "annulus_area_m2": float(area),
            "mass_flow_kgs": float(flow),
            "p0_pa": float(pp),
            "t0_k": float(tt),
            "axial_velocity_ms": float(ax),
            "tangential_velocity_ms": float(tan),
            "radial_velocity_ms": float(rad),
            "flow_angle_deg": float(np.degrees(np.arctan2(tan, ax))),
        }
        for span, radius, area, flow, pp, tt, ax, tan, rad in zip(
            spans, radii, areas, row_flow, p0, t0, va, vt, vr
        )
    ]
    all_weights = row_flow
    return {
        "mass_flow_kgs": float(signed[finite].sum()),
        "positive_mass_flow_kgs": float(weights.sum()),
        "reverse_mass_fraction": float(abs(signed[signed < 0].sum()) / max(weights.sum(), 1e-30)),
        "p0_pa": energy_average(p0, all_weights, gamma),
        "t0_k": mass_average(t0, all_weights),
        "axial_velocity_ms": mass_average(va, all_weights),
        "tangential_velocity_ms": mass_average(vt, all_weights),
        "radial_velocity_ms": mass_average(vr, all_weights),
        "coverage": float(finite.sum() / finite.size),
        "radial_edges_m": edges.tolist(),
        "profile": profile,
    }


def average_probe_sets(results: Iterable[dict[str, Any]]) -> dict[str, Any]:
    """TP-1338 reduces each probe set, then averages the two resulting values."""

    rows = list(results)
    if not rows:
        raise ValueError("at least one probe set is required")
    scalar = ("mass_flow_kgs", "p0_pa", "t0_k", "axial_velocity_ms", "tangential_velocity_ms", "radial_velocity_ms")
    out = {name: float(np.mean([row[name] for row in rows])) for name in scalar}
    out["coverage"] = float(min(row["coverage"] for row in rows))
    out["probe_sets"] = len(rows)
    out["profile"] = []
    for values in zip(*(row["profile"] for row in rows)):
        base = {k: v for k, v in values[0].items() if k in ("span_pct", "radius_m", "annulus_area_m2")}
        base.update({k: float(np.mean([v[k] for v in values])) for k in values[0] if k not in base})
        out["profile"].append(base)
    return out


def _basis(axis: np.ndarray) -> tuple[np.ndarray, np.ndarray, np.ndarray]:
    a = np.asarray(axis, float)
    a /= np.linalg.norm(a)
    seed = np.array([1.0, 0.0, 0.0])
    if abs(seed @ a) > 0.9:
        seed = np.array([0.0, 1.0, 0.0])
    u = seed - (seed @ a) * a
    u /= np.linalg.norm(u)
    return a, u, np.cross(a, u)


def sample_annular_surface(surf: dict[str, np.ndarray], marker_points: np.ndarray, spec: OperatorSpec,
                           *, axis: np.ndarray, origin: np.ndarray, blade_count: int,
                           gamma: float = GAMMA, cp: float = CP) -> tuple[dict[str, np.ndarray], float, float]:
    """Linearly interpolate a one-passage outlet surface onto a sparse virtual rake."""

    from scipy.interpolate import LinearNDInterpolator

    idx = np.unique(np.asarray(marker_points, int))
    xyz = np.column_stack([surf[name][idx] for name in ("x", "y", "z")])
    a, u, v = _basis(axis)
    rel = xyz - np.asarray(origin, float)
    axial = rel @ a
    radial = rel - np.outer(axial, a)
    radii = np.linalg.norm(radial, axis=1)
    theta = np.arctan2(radial @ v, radial @ u)
    centre = float(np.angle(np.mean(np.exp(1j * theta))))
    theta = np.angle(np.exp(1j * (theta - centre)))
    pitch = 2.0 * math.pi / blade_count
    target_r, _, _ = annulus_areas(spec.radial_spans, float(radii.min()), float(radii.max()))
    target_t = np.linspace(-0.5 * pitch, 0.5 * pitch, spec.circumferential_samples, endpoint=False)
    target_t += 0.5 * pitch / spec.circumferential_samples
    rr, tt = np.meshgrid(target_r, target_t, indexing="ij")
    coords = np.column_stack([
        np.tile(radii, 3),
        np.r_[theta - pitch, theta, theta + pitch],
    ])

    def interpolate(values: np.ndarray) -> np.ndarray:
        source = np.tile(np.asarray(values, float)[idx], 3)
        return np.asarray(LinearNDInterpolator(coords, source, fill_value=np.nan)(rr, tt), float)

    rho = interpolate(surf["Density"])
    pressure = interpolate(surf["Pressure"])
    temperature = interpolate(surf["Temperature"])
    vectors = np.column_stack([surf[name][idx] for name in ("Velocity_x", "Velocity_y", "Velocity_z")])
    if spec in (ROTOR37_RAKE_V1, STAGE35_RAKE_V1):
        # Preserve the Cartesian component copies used by the original operators.
        image_velocity = np.tile(vectors, (3, 1))
    else:
        axial_velocity = np.outer(vectors @ a, a)
        transverse = vectors - axial_velocity
        projected = axial_velocity + math.cos(pitch) * transverse
        turned = math.sin(pitch) * np.cross(a, vectors)
        image_velocity = np.concatenate((projected - turned, vectors, projected + turned))
    velocity = LinearNDInterpolator(coords, image_velocity, fill_value=np.nan)(rr, tt)
    target_theta = tt + centre
    tangential_unit = -np.sin(target_theta)[..., None] * u + np.cos(target_theta)[..., None] * v
    radial_unit = np.cos(target_theta)[..., None] * u + np.sin(target_theta)[..., None] * v
    va = velocity @ a
    vt = np.einsum("ijk,ijk->ij", velocity, tangential_unit)
    vr = np.einsum("ijk,ijk->ij", velocity, radial_unit)
    speed2 = np.einsum("ijk,ijk->ij", velocity, velocity)
    t0 = temperature + speed2 / (2.0 * cp)
    p0 = pressure * (t0 / temperature) ** (gamma / (gamma - 1.0))
    return {"rho": rho, "axial_velocity": va, "tangential_velocity": vt, "radial_velocity": vr, "p0": p0, "t0": t0}, \
        float(radii.min()), float(radii.max())


def ls89_outlet_reduction(static_pressure: np.ndarray, inlet_total_pressure: float, *, gamma: float = GAMMA) -> dict[str, Any]:
    pressure = np.asarray(static_pressure, float)
    if np.any(pressure <= 0) or inlet_total_pressure <= float(np.max(pressure)):
        raise ValueError("isentropic Mach reduction needs 0 < static pressure < inlet total pressure")
    local = np.sqrt(2.0 / (gamma - 1.0) * ((inlet_total_pressure / pressure) ** ((gamma - 1.0) / gamma) - 1.0))
    mean_pressure = float(np.mean(pressure))
    from_mean = math.sqrt(2.0 / (gamma - 1.0) * ((inlet_total_pressure / mean_pressure) ** ((gamma - 1.0) / gamma) - 1.0))
    return {
        "tap_count": len(pressure),
        "local_isentropic_mach": local.tolist(),
        "mean_of_local_mach": float(np.mean(local)),
        "mach_from_mean_pressure": from_mean,
        "order_effect": float(np.mean(local) - from_mean),
    }


def sample_ls89_two_pitch(surf: dict[str, np.ndarray], marker_points: np.ndarray, *, taps: int = 22) -> tuple[np.ndarray, np.ndarray]:
    idx = np.unique(np.asarray(marker_points, int))
    y, pressure = np.asarray(surf["y"])[idx], np.asarray(surf["Pressure"])[idx]
    order = np.argsort(y)
    y, pressure = y[order], pressure[order]
    unique, inverse = np.unique(y, return_inverse=True)
    p = np.array([float(np.mean(pressure[inverse == i])) for i in range(len(unique))])
    pitch = float(unique[-1] - unique[0])
    phase = (np.arange(taps) + 0.5) / (taps / 2.0)
    y_two = unique[0] + phase * pitch
    sample_y = unique[0] + np.mod(phase, 1.0) * pitch
    return y_two, np.interp(sample_y, unique, p)


def _case_total_pressure(path: Path) -> float:
    text = path.read_text()
    match = re.search(r"inlet, TOTAL_CONDITIONS_PT, *([0-9.eE+-]+)", text)
    if not match:
        raise ValueError(f"no inlet total pressure in {path}")
    return float(match.group(1))


def _performance(inlet: dict[str, Any], outlet: dict[str, Any], gamma: float = GAMMA) -> dict[str, float]:
    pr, tr = outlet["p0_pa"] / inlet["p0_pa"], outlet["t0_k"] / inlet["t0_k"]
    return {"total_pressure_ratio": pr, "total_temperature_ratio": tr, "isentropic_efficiency": isentropic_efficiency(pr, tr, gamma)}


def _serial(value: Any) -> Any:
    if isinstance(value, (np.floating, np.integer)):
        return value.item()
    if isinstance(value, np.ndarray):
        return value.tolist()
    raise TypeError(type(value).__name__)


def audit_rotor(repo: Path, design: str, spec: OperatorSpec, *, simulation: str, stage: bool = False,
                peak_only: bool = False) -> Path:
    """Reprocess the requested available surfaces without consulting truth."""

    from opencad.io import load_json
    from opencad.sim import su2

    root = repo / "results" / "build123d" / design / "sim" / simulation
    rows, bound_files = [], []
    for level in sorted(root.glob("level-*")):
        meta_path, marker_path = level / "mesh.json", level / "markers.json"
        if not meta_path.is_file() or not marker_path.is_file():
            continue
        meta, markers = load_json(meta_path), load_json(marker_path)
        zones = meta.get("zones") or [meta]
        zin, zout = (0, len(zones) - 1) if stage else (0, 0)
        inlet_points_path = level / (f"points_{zin}.npy" if stage else "points.npy")
        outlet_points_path = level / (f"points_{zout}.npy" if stage else "points.npy")
        points_in, points_out = np.load(inlet_points_path), np.load(outlet_points_path)
        blade_in, blade_out = int(zones[zin]["blade_count"]), int(zones[zout]["blade_count"])
        interior_path = level / "interior-stations.json"
        interior = load_json(interior_path) if not stage and interior_path.is_file() else None
        cases = [level / "peak"] if peak_only else sorted(p for p in level.iterdir() if p.is_dir())
        for case in cases:
            if interior is not None:
                restart = case / "restart.dat"
                if not restart.is_file():
                    continue
                native = su2.rotor_station_report(
                    points_in,
                    restart,
                    interior,
                    blade_in,
                    {"gamma": GAMMA, "cp": CP, "R": CP * (GAMMA - 1.0) / GAMMA},
                    measurement_operator=spec,
                    strict_measurement=True,
                )
                conservative = native["conservative"]
                sampled = native["measurement"]
                cont_perf, rake_perf = conservative["performance"], sampled["performance"]
                cont = {
                    "mass_flow_in_kgs": cont_perf["mass_flow_in_kgs"],
                    "mass_flow_out_kgs": cont_perf["mass_flow_out_kgs"],
                    **{name: cont_perf[name] for name in
                       ("total_pressure_ratio", "total_temperature_ratio", "isentropic_efficiency")},
                    "stations": conservative["stations"],
                }
                rake_in, rake_out = sampled["stations"][0], sampled["stations"][-1]
                rake = {
                    "mass_flow_in_kgs": rake_perf["mass_flow_in_kgs"],
                    "mass_flow_out_kgs": rake_perf["mass_flow_out_kgs"],
                    **{name: rake_perf[name] for name in
                       ("total_pressure_ratio", "total_temperature_ratio", "isentropic_efficiency")},
                    "inlet": rake_in,
                    "outlet": rake_out,
                }
                rows.append({"level": level.name.removeprefix("level-"), "case": case.name, "continuous": cont, "rake": rake,
                             "delta": {name: rake[name] - cont[name] for name in
                                       ("total_pressure_ratio", "total_temperature_ratio", "isentropic_efficiency")},
                             "station_source": native["source"]})
                bound_files.extend([meta_path, marker_path, inlet_points_path, interior_path, restart])
                continue
            sin = case / (f"surface_flow_{zin}.dat" if stage else "surface_flow.dat")
            sout = case / (f"surface_flow_{zout}.dat" if stage else "surface_flow.dat")
            if not sin.is_file() or not sout.is_file():
                continue
            surf_in, elems_in = su2.read_tecplot_surface(sin)
            surf_out, elems_out = su2.read_tecplot_surface(sout)
            ids_in = su2._marker_points(points_in, np.asarray(markers["inlet"]), surf_in, 3)
            ids_out = su2._marker_points(points_out, np.asarray(markers["outlet"]), surf_out, 3)
            sample_in, hub_in, tip_in = sample_annular_surface(
                surf_in, ids_in, spec, axis=np.array([0.0, 0.0, 1.0]), origin=np.zeros(3), blade_count=blade_in
            )
            sample_out, hub_out, tip_out = sample_annular_surface(
                surf_out, ids_out, spec, axis=np.array([0.0, 0.0, 1.0]), origin=np.zeros(3), blade_count=blade_out
            )
            rake_in = reduce_rake(sample_in, spec.radial_spans, hub_in, tip_in, operator=spec)
            rake_out = reduce_rake(sample_out, spec.radial_spans, hub_out, tip_out, operator=spec)
            continuous_in = su2.plane_averages(surf_in, elems_in, ids_in, {"gamma": GAMMA, "cp": CP}, np.array([0, 0, 1]), 3)
            continuous_out = su2.plane_averages(surf_out, elems_out, ids_out, {"gamma": GAMMA, "cp": CP}, np.array([0, 0, 1]), 3)
            cont = {
                "mass_flow_in_kgs": abs(continuous_in["mass_flow"]) * blade_in,
                "mass_flow_out_kgs": abs(continuous_out["mass_flow"]) * blade_out,
                **_performance(
                    {"p0_pa": continuous_in["p0"], "t0_k": continuous_in["t0"]},
                    {"p0_pa": continuous_out["p0"], "t0_k": continuous_out["t0"]},
                ),
            }
            rake = {"mass_flow_in_kgs": abs(rake_in["mass_flow_kgs"]), "mass_flow_out_kgs": abs(rake_out["mass_flow_kgs"]),
                    **_performance(rake_in, rake_out), "inlet": rake_in, "outlet": rake_out}
            if spec == STAGE35_RAKE:
                rake["sampled_probe_sets"] = 1
            rows.append({"level": level.name.removeprefix("level-"), "case": case.name, "continuous": cont, "rake": rake,
                         "delta": {name: rake[name] - cont[name] for name in
                                   ("total_pressure_ratio", "total_temperature_ratio", "isentropic_efficiency")}})
            bound_files.extend([meta_path, marker_path, inlet_points_path, outlet_points_path, sin, sout])
    key, hashes = reduction_key(spec, set(bound_files)) if bound_files else (None, {})
    result_dir = repo / "results" / "build123d" / design
    if peak_only:
        out = result_dir / "diagnostics" / "measurement" / f"{spec.id}@{spec.version}-peak.json"
    else:
        out = result_dir / "measurement" / f"{spec.id}.json"
    out.parent.mkdir(parents=True, exist_ok=True)
    out.write_text(json.dumps({"schema": 1, "design": design, "operator": spec.record(), "reduction_key": key,
                               "solution_files": hashes, "rows": rows}, indent=2, default=_serial) + "\n")
    return out


def audit_ls89(repo: Path) -> Path:
    from opencad.io import load_json
    from opencad.sim import su2

    root = repo / "results" / "build123d" / "ls-89" / "sim" / "cascadeRans"
    rows, bound_files = [], []
    for level in sorted(root.glob("level-*")):
        markers = load_json(level / "markers.json")
        points = np.load(level / "points.npy")
        for case in sorted(p for p in level.iterdir() if p.is_dir()):
            surface, config = case / "surface_flow.dat", case / "case.cfg"
            if not surface.is_file() or not config.is_file():
                continue
            surf, _ = su2.read_tecplot_surface(surface)
            ids = su2._marker_points(points, np.asarray(markers["outlet"]), surf, 2)
            y, pressure = sample_ls89_two_pitch(surf, ids, taps=LS89_OUTLET.circumferential_samples)
            reduced = ls89_outlet_reduction(pressure, _case_total_pressure(config))
            rows.append({"level": level.name.removeprefix("level-"), "case": case.name, "pitch_coordinate_m": y.tolist(), **reduced})
            bound_files.extend([level / "markers.json", level / "points.npy", surface, config])
    key, hashes = reduction_key(LS89_OUTLET, set(bound_files)) if bound_files else (None, {})
    out = repo / "results" / "build123d" / "ls-89" / "measurement" / f"{LS89_OUTLET.id}.json"
    out.parent.mkdir(parents=True, exist_ok=True)
    out.write_text(json.dumps({"schema": 1, "design": "ls-89", "operator": LS89_OUTLET.record(), "reduction_key": key,
                               "solution_files": hashes, "rows": rows}, indent=2, default=_serial) + "\n")
    return out


def audit_stage_conservation(repo: Path) -> Path:
    """Recompute Stage 35 row-interface flux defects from existing histories."""

    from opencad.contract import load_assembly
    from opencad.io import load_json
    from opencad.sim import su2

    design = repo / "designs" / "stage-35" / "assembly.yaml"
    # An archived results-only tree retains the original common limit.
    settings = {}
    if design.is_file():
        settings = next((s.settings for s in load_assembly(design).simulations if s.id == "stageRans"), {})
    root = repo / "results" / "build123d" / "stage-35" / "sim" / "stageRans"
    rows, files = [], []
    for level in sorted(root.glob("level-*")):
        meta_path = level / "mesh.json"
        if not meta_path.is_file():
            continue
        meta = load_json(meta_path)
        counts = [int(zone["blade_count"]) for zone in meta.get("zones") or []]
        if len(counts) < 2:
            continue
        for case in sorted(p for p in level.iterdir() if p.is_dir()):
            history = case / "history.csv"
            if not history.is_file():
                continue
            try:
                interfaces = su2.stage_interface_balance(su2.read_history(history), counts)
            except (KeyError, ValueError):
                continue
            checks = su2.stage_interface_checks(interfaces, settings)
            limits = {name: check["tolerance"] for name, check in checks.items()}
            rows.append({"level": level.name.removeprefix("level-"), "case": case.name, "blade_counts": counts,
                         "interfaces": interfaces, "release_tolerances": limits,
                         **({"release_tolerance": limits["mass"]} if len(set(limits.values())) == 1 else {}),
                         "release_ok": all(check["ok"] for check in checks.values())})
            files.extend([meta_path, history])
    digest = hashlib.sha256()
    hashes = {}
    for path in sorted(set(files)):
        value = hashlib.sha256(path.read_bytes()).hexdigest()
        hashes[str(path)] = value
        digest.update(value.encode())
    out = repo / "results" / "build123d" / "stage-35" / "measurement" / "stage35-interface-conservation.json"
    out.parent.mkdir(parents=True, exist_ok=True)
    out.write_text(json.dumps({"schema": 2, "design": "stage-35", "method": "mixed-out history flux reconstruction",
                               "input_hash": digest.hexdigest(), "solution_files": hashes, "rows": rows},
                              indent=2, default=_serial) + "\n")
    return out


def check_records(results: Path) -> dict[str, Any]:
    """Whether every operator record under `results/measurement` is complete, carries its registered operator's current
    hash, and still binds the solution files it reduced: `{value, reason, detail}`."""
    records = []
    for path in sorted((results / "measurement").glob("*.json")):
        data = json.loads(path.read_text(encoding="utf-8"))
        if data.get("operator"):
            records.append((path, data))
    if not records:
        return {"value": False, "reason": "no_operator_record", "detail": f"no operator record under {results / 'measurement'}"}

    def sha256(path: Path) -> str:
        with path.open("rb") as stream:
            return hashlib.file_digest(stream, "sha256").hexdigest()

    problems = []
    for path, data in records:
        op = data["operator"]
        registered = OPERATORS.get(f"{op.get('id')}@{op.get('version')}")
        if not op.get("complete"):
            problems.append(f"{op.get('id')}: incomplete ({'; '.join(op.get('missing') or [])})")
        if registered is None or registered.hash != op.get("hash"):
            problems.append(f"{op.get('id')}: not the registered operator's current hash")
        bound = data.get("solution_files") or {}
        if registered == ROTOR37_RAKE:
            coordinates = {results / "sim/rotorRans" / f"level-{row.get('level')}" / "points.npy" for row in data.get("rows") or []}
            pinned = {Path(p).resolve() for p in bound}
            missing = [p.parent.name for p in coordinates if p.resolve() not in pinned]
            if missing:
                problems.append(f"{op['id']}: missing station-coordinate binding for {', '.join(sorted(missing))}")
        stale = [f for f, h in bound.items() if not Path(f).is_file() or sha256(Path(f)) != h]
        if stale:
            problems.append(f"{op.get('id')}: {len(stale)} bound solution file(s) changed since the reduction")
        if not data.get("rows"):
            problems.append(f"{op.get('id')}: no reduction rows in {path.name}")
    if problems:
        return {"value": False, "reason": "operator_not_exact", "detail": problems}
    return {"value": True, "reason": None, "detail": [d["operator"]["id"] for _, d in records]}


def audit(repo: Path) -> list[Path]:
    return [
        audit_ls89(repo),
        audit_rotor(repo, "rotor-37", ROTOR37_RAKE, simulation="rotorRans"),
        audit_rotor(repo, "stage-35", STAGE35_RAKE, simulation="stageRans", stage=True),
        audit_stage_conservation(repo),
    ]


def main() -> int:
    parser = argparse.ArgumentParser(prog="python -m opencad.sim.measurement")
    parser.add_argument("--repo-root", type=Path, default=Path.cwd())
    parser.add_argument("--stage35-peak-rake", action="store_true",
                        help="Apply the current Stage 35 rake only to its public peak surfaces on available meshes")
    args = parser.parse_args()
    repo = args.repo_root.resolve()
    paths = ([audit_rotor(repo, "stage-35", STAGE35_RAKE, simulation="stageRans", stage=True, peak_only=True)]
             if args.stage35_peak_rake else audit(repo))
    for path in paths:
        data = json.loads(path.read_text())
        state = ("operator " + ("complete" if data["operator"]["complete"] else "incomplete")) if data.get("operator") else data["method"]
        print(f"{path}: {len(data['rows'])} reductions, {state}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
