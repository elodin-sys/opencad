"""Geometry-driven axial blade-row meanline screening; see README.md for conventions."""
from __future__ import annotations

import json
import math
from dataclasses import asdict, dataclass
from typing import Any

import numpy as np

from opencad.sim import failed, observable, unavailable

DOC = """reduced:meanline: settings machine=compressor|turbine and rows, an ordered JSON string of
{body, kind: rotor|stator} objects (the current Simulation schema does not accept object lists).
Optional axis_joint chooses the common placed joint axis; otherwise the first rotor joint is used.
Inputs inletTotalPressure (Pa), inletTotalTemperature (K), gamma (1), gasConstant (J/kg/K),
axialVelocity (m/s) or massFlow (kg/s), optional inletFlowAngle (deg, default axial),
isentropicEfficiency (1, optional per-rotor suffix _<body>), profileLossMultiplier (1, default 1),
and turbine profileLossCoefficient (1, optional per-row suffix). Cases use speedRpm and optionally
massFlowKgs (which overrides the inlet flow input). Geometry supplies every metal angle, radius,
chord, pitch, solidity and blade count. Quantities stage_pressure_ratio, stage_temperature_ratio,
isentropic_efficiency, diffusion_factor[_<row>], flow_coefficient, loading_coefficient,
degree_of_reaction (1); deviation_deg_<row>, incidence_deg_<row>, exit_flow_angle (deg);
additional stage_work (J/kg), profile_loss_<row> (1). Stage ratios cover the configured row train;
individual stages and signed velocity triangles are in cases. Compressor PR is outlet/inlet,
turbine PR inlet/outlet; temperature ratio is always outlet/inlet. Carter deviation is the guide's
circular-arc rule; Lieblein diffusion and equivalent diffusion use NACA RM E57A28; compressor wake
thickness uses NACA TN 4318 (0.004/[1-1.17 ln Deq]), and profile loss the thin-wake relation of
Lieblein and Roudebush, NACA TN 3662. A supplied total-to-total efficiency closes stage pressure
without adding profile loss twice; absent efficiency, profile entropy loss closes it. All stated
independent InputValue uncertainties propagate by local finite differences into u_input."""

ASSUMPTIONS = [
    "Steady perfect gas with constant gamma and R; cp=gamma*R/(gamma-1); adiabatic Euler work.",
    "The positive joint axis is downstream; circumferential geometry angles are right-handed about that axis.",
    "Signed relative velocity is Wtheta=Ctheta-U; the guide's compressor beta magnitudes are minus these signed angles.",
    "One complete periodic blade row per named body, including an optional hub or shroud; no counts or metal angles are input.",
    "Mean radius bisects the complete blade-section span; matching cylindrical caps define exact boundaries when present, otherwise section bisection is used.",
    "Cylinder sections are unwrapped; physical camber is the midpoint of paired flanks normal to the chord, not a fitted parent circle.",
    "Constant axial speed within each stage; subsonic inlet continuity uses the measured unobstructed annulus, with no blockage model.",
    "Angular momentum r*Ctheta is conserved in inter-row gaps; rotor work is U*(Ctheta_out-Ctheta_in).",
    "Carter: delta=(0.23+abs(passage exit angle)/500)*signed camber/sqrt(solidity), solved implicitly (guide section 4.3/Appendix B).",
    "Carter is a compressor design-incidence correlation; its turbine use is an explicit screening extrapolation, not a validated turbine correlation.",
    "Lieblein DF=1-Vout/Vin+abs(Vtheta_out-Vtheta_in)/(2*solidity*Vin), in the row's stationary or rotating frame.",
    "Compressor profile losses: Lieblein RM E57A28 equivalent diffusion, TN 4318 wake thickness, TN 3662 thin-wake mixing.",
    "Turbine profile loss requires a declared coefficient referenced to inlet relative (rotor) or absolute (stator) dynamic pressure.",
    "Declared total-to-total efficiency includes all stage losses; profile loss is then diagnostic only. No coefficient is fitted.",
    "Without declared efficiency, row entropy rise is approximated as loss_coefficient*Vin^2/(2*Tstatic), with profile loss only.",
    "No shock, tip leakage, secondary flow, Reynolds correction, stall/surge or off-design incidence-loss model; limitations are reported.",
    "Input standard uncertainties are independent; first-order derivatives include thermodynamic and correlation inputs but not geometric error.",
]


class MissingInput(ValueError):
    """Insufficient input or unsupported geometry/model envelope."""


@dataclass(frozen=True)
class Row:
    name: str
    kind: str
    radius_m: float
    hub_m: float
    tip_m: float
    chord_m: float
    blade_count: int
    metal_in_deg: float
    metal_out_deg: float

    @property
    def pitch_m(self) -> float:
        return 2 * math.pi * self.radius_m / self.blade_count

    @property
    def solidity(self) -> float:
        return self.chord_m / self.pitch_m

    def report(self) -> dict:
        return {**asdict(self), "pitch_m": self.pitch_m, "solidity": self.solidity}


def _frame(origin, axis):
    o, a = np.asarray(origin, float), np.asarray(axis, float)
    if o.shape != (3,) or a.shape != (3,) or not np.isfinite([o, a]).all() or np.linalg.norm(a) == 0:
        raise ValueError("invalid placed joint axis")
    a = a / np.linalg.norm(a)
    e = np.eye(3)[int(np.argmin(abs(a)))]
    e = e - a * np.dot(a, e)
    e /= np.linalg.norm(e)
    return o, a, e, np.cross(a, e)


def _cylinder_loops(shape, radius_mm, frame, samples=80):
    """Intersect the placed B-rep with an infinite cylinder; retain closed local profiles."""
    from OCP.BRepAdaptor import BRepAdaptor_Curve
    from OCP.BRepAlgoAPI import BRepAlgoAPI_Section
    from OCP.Geom import Geom_CylindricalSurface
    from OCP.gp import gp_Ax3, gp_Dir, gp_Pnt
    from OCP.TopAbs import TopAbs_EDGE
    from OCP.TopExp import TopExp_Explorer
    from OCP.TopoDS import TopoDS

    o, a, e, f = frame
    cut = None
    for dr in (0.0, 1e-3, -1e-3, 5e-3, -5e-3):
        surface = Geom_CylindricalSurface(gp_Ax3(gp_Pnt(*o), gp_Dir(*a), gp_Dir(*e)), radius_mm + dr)
        trial = BRepAlgoAPI_Section(shape, surface, False)
        trial.Approximation(True)
        trial.Build()
        if trial.IsDone():
            cut = trial
            break
    if cut is None:
        raise MissingInput("OpenCascade cylinder section failed")
    edges = []
    ex = TopExp_Explorer(cut.Shape(), TopAbs_EDGE)
    edge_cast = getattr(TopoDS, "Edge_s", None) or TopoDS.Edge
    while ex.More():
        curve = BRepAdaptor_Curve(edge_cast(ex.Current()))
        pts = np.array([tuple(curve.Value(float(t)).Coord()) for t in
                        np.linspace(curve.FirstParameter(), curve.LastParameter(), samples)])
        if np.linalg.norm(np.diff(pts, axis=0), axis=1).sum() > 1e-5:
            edges.append(pts)
        ex.Next()
    loops = []
    tol = 5e-4  # mm; section approximation and vertex stitching only
    while edges:
        chain = edges.pop()
        while np.linalg.norm(chain[-1] - chain[0]) > tol:
            if not edges:
                raise MissingInput("open cylinder section; cannot recover closed blade camber")
            ds = [(np.linalg.norm(chain[-1] - p[k]), i, k) for i, p in enumerate(edges) for k in (0, -1)]
            d, i, k = min(ds)
            if d > tol:
                raise MissingInput("disconnected cylinder section; cannot recover blade camber")
            pts = edges.pop(i)
            if k == -1:
                pts = pts[::-1]
            chain = np.vstack([chain, pts[1:]])
        w = chain - o
        theta = np.unwrap(np.arctan2(w @ f, w @ e))
        # A hub or shroud section winds around the axis. It is not a blade.
        if np.ptp(theta) >= math.pi or abs(theta[-1] - theta[0]) > 1e-3:
            continue
        profile = np.column_stack([w @ a, radius_mm * theta])
        if np.ptp(profile[:, 0]) < 1e-4:
            continue
        loops.append(profile)
    return loops


def camber_measurement(profile: np.ndarray) -> dict:
    """Pair physical flank intersections in a chord frame; differentiate local camber."""
    from scipy.spatial import ConvexHull, distance

    pts = np.asarray(profile, float)
    hull = pts[ConvexHull(pts).vertices]
    i, j = np.unravel_index(np.argmax(distance.cdist(hull, hull)), (len(hull), len(hull)))
    le, te = hull[i], hull[j]
    if te[0] < le[0]:
        le, te = te, le
    direction = te - le
    chord = float(np.linalg.norm(direction))
    direction /= chord
    normal = np.array([-direction[1], direction[0]])
    q = np.column_stack([(pts - le) @ direction, (pts - le) @ normal]) / chord
    if np.linalg.norm(q[-1] - q[0]) > 1e-8:
        q = np.vstack([q, q[0]])
    xs = np.linspace(0.015, 0.985, 241)
    ys, thickness = [], []
    p0, p1 = q[:-1], q[1:]
    for x in xs:
        keep = (np.minimum(p0[:, 0], p1[:, 0]) <= x) & (np.maximum(p0[:, 0], p1[:, 0]) > x)
        aa, bb = p0[keep], p1[keep]
        hits = aa[:, 1] + (x - aa[:, 0]) * (bb[:, 1] - aa[:, 1]) / (bb[:, 0] - aa[:, 0])
        if len(hits) != 2:
            raise MissingInput("section is not a simple two-flank blade in its chord frame")
        ys.append(float(np.mean(hits)))
        thickness.append(float(np.ptp(hits)))
    if max(thickness) > 0.4 or max(thickness) < 1e-5:
        raise MissingInput("cylinder section is not a thin blade profile")
    ys = np.asarray(ys)
    slopes = []
    # Local quartics through the physical chord endpoints, avoiding cap surface tangents.
    for end in (0, 1):
        mask = xs < 0.18 if end == 0 else xs > 0.82
        x = xs[mask] - end
        coeff = np.linalg.lstsq(np.column_stack([x ** k for k in range(1, 5)]), ys[mask], rcond=None)[0]
        slopes.append(float(coeff[0]))
    stagger = math.atan2(direction[1], direction[0])
    return {"chord_mm": chord, "metal_in_deg": math.degrees(stagger + math.atan(slopes[0])),
            "metal_out_deg": math.degrees(stagger + math.atan(slopes[1])),
            "clock_tangent_mm": float((le[1] + te[1])/2), "thickness_ratio": max(thickness)}


def _cylindrical_caps(shape, frame):
    """Count exact coaxial, partial-cylinder faces (blade roots/tips, not hub rings)."""
    from OCP.BRepAdaptor import BRepAdaptor_Surface
    from OCP.GeomAbs import GeomAbs_Cylinder
    from OCP.TopAbs import TopAbs_FACE
    from OCP.TopExp import TopExp_Explorer
    from OCP.TopoDS import TopoDS

    origin, axis, _, _ = frame
    radii = []
    face_cast = getattr(TopoDS, "Face_s", None) or TopoDS.Face
    ex = TopExp_Explorer(shape, TopAbs_FACE)
    while ex.More():
        surface = BRepAdaptor_Surface(face_cast(ex.Current()))
        if surface.GetType() == GeomAbs_Cylinder and surface.LastUParameter()-surface.FirstUParameter() < math.pi:
            cylinder = surface.Cylinder()
            direction = np.asarray(cylinder.Axis().Direction().Coord())
            offset = np.asarray(cylinder.Location().Coord())-origin
            if abs(np.dot(direction, axis)) > 1-1e-10 and np.linalg.norm(offset-axis*np.dot(offset, axis)) < 1e-5:
                radii.append(cylinder.Radius())
        ex.Next()
    groups = []
    for radius in sorted(radii):
        if groups and abs(radius-groups[-1][0]) < 1e-5:
            groups[-1][1] += 1
        else:
            groups.append([radius, 1])
    return groups


def measure_row(geom: Any, body: str, kind: str, axis_joint: str | None = None,
                radial_samples: int = 25, section_samples: int = 401) -> tuple[Row, dict]:
    """Measure a complete row, rejecting circumferential rings and recovering blade span."""
    if not 3 <= radial_samples <= 201 or not 81 <= section_samples <= 4001:
        raise ValueError("radial_samples must be 3..201 and section_samples 81..4001")
    joint = geom.joint_of(body)
    if axis_joint is None:
        if joint is None:
            raise MissingInput(f"{body}: no joint axis; set axis_joint")
        axis_joint = joint.name
    frame = _frame(*geom.joint_axis(axis_joint))
    shape = geom.shape(body)
    # Geometry.radial_extent accepts a named axis even for rigid descendants/stators.
    rmin, rmax = map(float, geom.radial_extent(body, axis_joint))
    if not 0 <= rmin < rmax or not np.isfinite([rmin, rmax]).all():
        raise ValueError(f"{body}: invalid radial extent")
    cache = {}

    def profiles(r):
        if r not in cache:
            try:
                loops = _cylinder_loops(shape, r, frame)
            except MissingInput:
                cache[r] = []
                return []
            good = []
            for loop in loops:
                try:
                    m = camber_measurement(loop)
                except (MissingInput, ValueError):
                    continue
                good.append((loop, m))
            cache[r] = good
        return cache[r]

    grid = np.linspace(rmin + (rmax-rmin)*1e-5, rmax - (rmax-rmin)*1e-5, radial_samples)
    counts = [len(profiles(float(r))) for r in grid]
    count = max(counts)
    if count == 0:
        raise MissingInput(f"{body}: no isolated blade sections found in the radial scan")
    runs, current = [], []
    for i, n in enumerate(counts + [-1]):
        if n == count:
            current.append(i)
        elif current:
            runs.append(current)
            current = []
    selected = max(runs, key=len)
    if len(selected) < 2:
        raise MissingInput(f"{body}: blade span unresolved; increase radial_samples")
    first, last = selected[0], selected[-1]
    caps = [r for r, n in _cylindrical_caps(shape, frame) if n == count]
    boundary_sources = []

    def boundary(outside, inside):
        # Near a trimmed cylinder face, OCCT may omit an otherwise valid cut.
        # A matching partial cylindrical cap on EVERY blade is exact B-rep
        # boundary evidence. Restrict it to this scan's transition bracket.
        margin = (rmax-rmin)*1.01e-5
        candidates = [r for r in caps if min(outside, inside)-margin <= r <= max(outside, inside)+margin]
        if len(candidates) == 1:
            boundary_sources.append("exact cylindrical caps on every blade")
            return candidates[0]
        boundary_sources.append("complete-section bisection")
        for _ in range(13):
            mid = (outside + inside) / 2
            if len(profiles(float(mid))) == count:
                inside = mid
            else:
                outside = mid
        return (outside + inside) / 2

    hub = rmin if first == 0 else boundary(float(grid[first-1]), float(grid[first]))
    tip = rmax if last == len(grid)-1 else boundary(float(grid[last+1]), float(grid[last]))
    radius = (hub + tip) / 2
    sections = [camber_measurement(p) for p in _cylinder_loops(shape, radius, frame, section_samples)]
    if len(sections) != count:
        raise MissingInput(f"{body}: ambiguous blade count at the measured mean radius")
    # Chord midpoint is independent of edge subdivision at the cylinder seam.
    clocks = np.sort(np.array([p["clock_tangent_mm"] / radius for p in sections]) % (2*math.pi))
    pitches = np.diff(np.r_[clocks, clocks[0] + 2*math.pi]) * radius
    if np.ptp(pitches) > 0.02 * np.mean(pitches):
        raise MissingInput(f"{body}: row is incomplete or circumferential pitch is not periodic")
    for key, tolerance in (("metal_in_deg", 1.0), ("metal_out_deg", 1.0), ("chord_mm", 0.02*np.mean(pitches))):
        if np.ptp([p[key] for p in sections]) > tolerance:
            raise MissingInput(f"{body}: nonuniform blade profiles cannot be represented by one mean section")
    row = Row(body, kind, radius*1e-3, hub*1e-3, tip*1e-3,
              float(np.mean([p["chord_mm"] for p in sections]))*1e-3, count,
              float(np.mean([p["metal_in_deg"] for p in sections])),
              float(np.mean([p["metal_out_deg"] for p in sections])))
    return row, {"axis_joint": axis_joint, "axis_origin_mm": frame[0].tolist(), "axis_direction": frame[1].tolist(),
                 "radial_scan_count": radial_samples, "section_samples_per_edge": section_samples,
                 "radial_boundary_methods": boundary_sources or ["geometry radial extent"],
                 "pitch_min_mm": float(min(pitches)), "pitch_max_mm": float(max(pitches)),
                 "sections": sections}


def carter_exit(metal_in: float, metal_out: float, solidity: float) -> tuple[float, float]:
    from scipy.optimize import brentq

    if solidity <= 0 or max(abs(metal_in), abs(metal_out)) >= 89:
        raise ValueError("Carter needs positive solidity and axial-throughflow metal angles below 89 degrees")
    camber = metal_in - metal_out
    def residual(out):
        return out - metal_out - (0.23 + abs(out)/500) * camber / math.sqrt(solidity)
    try:
        out = brentq(residual, -89, 89)
    except ValueError as exc:
        raise MissingInput("Carter deviation has no axial-throughflow solution") from exc
    return out, out - metal_out


def triangle(row: Row, speed_rpm: float, axial_velocity: float, ctheta_in: float) -> dict:
    """Signed triangles; all speeds m/s, angles degrees, specific work J/kg to the gas."""
    u = speed_rpm * math.pi / 30 * row.radius_m if row.kind == "rotor" else 0.0
    angle_out, deviation = carter_exit(row.metal_in_deg, row.metal_out_deg, row.solidity)
    vt_in = ctheta_in - u
    vt_out = axial_velocity * math.tan(math.radians(angle_out))
    ct_out = vt_out + u
    v1, v2 = math.hypot(axial_velocity, vt_in), math.hypot(axial_velocity, vt_out)
    angle_in = math.degrees(math.atan2(vt_in, axial_velocity))
    return {"U_m_s": u, "Cx_m_s": axial_velocity, "Ctheta_in_m_s": ctheta_in, "Ctheta_out_m_s": ct_out,
            "frame_velocity_in_m_s": v1, "frame_velocity_out_m_s": v2,
            "C_in_m_s": math.hypot(axial_velocity, ctheta_in), "C_out_m_s": math.hypot(axial_velocity, ct_out),
            "frame_angle_in_deg": angle_in, "frame_angle_out_deg": angle_out,
            "alpha_in_deg": math.degrees(math.atan2(ctheta_in, axial_velocity)),
            "alpha_out_deg": math.degrees(math.atan2(ct_out, axial_velocity)),
            "incidence_deg": angle_in - row.metal_in_deg, "deviation_deg": deviation,
            "diffusion_factor": 1 - v2/v1 + abs(vt_out-vt_in)/(2*row.solidity*v1),
            "de_haller": v2/v1, "work_to_gas_j_kg": u*(ct_out-ctheta_in)}


def _profile_loss(row, tr, machine, v):
    key = f"profileLossCoefficient_{row.name}"
    if key in v or "profileLossCoefficient" in v:
        loss = v.get(key, v.get("profileLossCoefficient"))
        if loss < 0:
            raise ValueError("profile loss coefficient must be nonnegative")
        return loss * v.get("profileLossMultiplier", 1), None
    if machine == "turbine":
        raise MissingInput("turbine requires a declared profileLossCoefficient (or per-row suffix)")
    v1, v2 = tr["frame_velocity_in_m_s"], tr["frame_velocity_out_m_s"]
    a1, a2 = map(math.radians, (tr["frame_angle_in_deg"], tr["frame_angle_out_deg"]))
    deq = v1/v2 * (1.12 + 0.61 * math.cos(a1)**2 / row.solidity * abs(math.tan(a1)-math.tan(a2)))
    denominator = 1 - 1.17 * math.log(deq)
    if denominator <= 0:
        raise MissingInput(f"{row.name}: Lieblein wake loss is singular at equivalent diffusion {deq:.3f}")
    theta_c = 0.004 / denominator
    loss = 2*theta_c*row.solidity*math.cos(a1)**2/math.cos(a2)**3
    return loss*v.get("profileLossMultiplier", 1), deq


def _static(pt, tt, cx, ct, gamma, gas_r):
    cp = gamma*gas_r/(gamma-1)
    ts = tt - (cx*cx+ct*ct)/(2*cp)
    if ts <= 0:
        raise ValueError("nonpositive static temperature")
    ps = pt*(ts/tt)**(gamma/(gamma-1))
    return ts, ps, ps/(gas_r*ts)


def axial_from_mass_flow(mass, area, pt, tt, ct, gamma, gas_r):
    """Subsonic axial branch; detect choking instead of returning the sonic limit."""
    from scipy.optimize import brentq

    cp = gamma*gas_r/(gamma-1)
    t_available = tt - ct*ct/(2*cp)
    if t_available <= 0 or mass <= 0 or area <= 0:
        raise ValueError("invalid mass flow, annulus or inlet swirl energy")
    critical = math.sqrt(gamma*gas_r*t_available*2/(gamma+1))
    def flow(cx):
        return _static(pt, tt, cx, ct, gamma, gas_r)[2]*cx*area
    maximum = flow(critical)
    if mass >= maximum:
        raise MissingInput(f"requested mass flow {mass:g} kg/s reaches/exceeds inlet choking {maximum:g} kg/s")
    return brentq(lambda cx: flow(cx)-mass, 1e-10, critical), maximum


def _stage_groups(rows, machine):
    groups = []
    for row in rows:
        if not groups or (machine == "compressor" and row.kind == "rotor") or (
                machine == "turbine" and row.kind == "stator" and any(r.kind == "rotor" for r in groups[-1])):
            groups.append([])
        groups[-1].append(row)
    if any(sum(r.kind == "rotor" for r in group) != 1 for group in groups):
        raise ValueError("each stage needs one rotor; use rotor/stators for compressor or stators/rotor for turbine")
    return groups


def analyze(rows: list[Row], values: dict[str, float], speed_rpm: float,
            machine="compressor", mass_flow: float | None = None) -> dict:
    """Numerical core. run() exclusively obtains Row objects from placed geometry."""
    v = values
    if machine not in ("compressor", "turbine") or not math.isfinite(speed_rpm) or speed_rpm == 0:
        raise ValueError("machine must be compressor/turbine and speed must be finite and nonzero")
    pt0, tt0, gamma, gas_r = (v[k] for k in ("inletTotalPressure", "inletTotalTemperature", "gamma", "gasConstant"))
    if pt0 <= 0 or tt0 <= 0 or gamma <= 1 or gas_r <= 0 or v.get("profileLossMultiplier", 1) < 0:
        raise ValueError("invalid gas state or profile loss multiplier")
    cp = gamma*gas_r/(gamma-1)
    pt, tt = pt0, tt0
    ct, previous_r = None, None
    stages, row_results, warnings = [], {}, []
    mass = mass_flow if mass_flow is not None else v.get("massFlow")
    if mass is None and "axialVelocity" not in v:
        raise MissingInput("massFlow or axialVelocity is required (or case massFlowKgs)")
    for group in _stage_groups(rows, machine):
        pin, tin = pt, tt
        first, rotor = group[0], next(r for r in group if r.kind == "rotor")
        if previous_r is not None:
            ct *= previous_r/first.radius_m
        if ct is None:
            alpha = math.radians(v.get("inletFlowAngle", 0))
            if abs(alpha) >= math.radians(85):
                raise ValueError("inletFlowAngle must be below 85 degrees")
            if mass is None:
                cx = v["axialVelocity"]
            else:
                # Solve in absolute speed along the prescribed inlet direction.
                speed, _ = axial_from_mass_flow(mass, math.pi*(first.tip_m**2-first.hub_m**2)*math.cos(alpha),
                                               pt, tt, 0, gamma, gas_r)
                cx = speed*math.cos(alpha)
            ct = cx*math.tan(alpha)
        elif mass is None:
            cx = v["axialVelocity"]
        else:
            cx, _ = axial_from_mass_flow(mass, math.pi*(first.tip_m**2-first.hub_m**2), pt, tt, ct, gamma, gas_r)
        if cx <= 0:
            raise ValueError("axial velocity must be positive")
        work, entropy, static_rotor = 0.0, 0.0, 0.0
        c_start = math.hypot(cx, ct)
        for row in group:
            if row is not first:
                ct *= previous_r/row.radius_m
            tr = triangle(row, speed_rpm, cx, ct)
            loss, deq = _profile_loss(row, tr, machine, v)
            ts, ps, rho = _static(pt, tt, cx, ct, gamma, gas_r)
            dh = tr["work_to_gas_j_kg"]
            ds = loss*tr["frame_velocity_in_m_s"]**2/(2*ts)
            entropy += ds
            work += dh
            static_change = dh-(tr["C_out_m_s"]**2-tr["C_in_m_s"]**2)/2
            if row.kind == "rotor":
                static_rotor += static_change
            tt += dh/cp
            if tt <= 0:
                raise ValueError("Euler work gives nonpositive exit total temperature")
            # Intermediate row states use the profile entropy approximation.
            pt *= (tt/(tt-dh/cp))**(gamma/(gamma-1))*math.exp(-ds/gas_r)
            mach = tr["frame_velocity_in_m_s"]/math.sqrt(gamma*gas_r*ts)
            if mach > 0.8 or abs(tr["incidence_deg"]) > 5 or tr["diffusion_factor"] > 0.6 or (deq and deq > 2):
                warnings.append(f"{row.name}: outside conservative cascade screening envelope (Mach={mach:.3f}, incidence={tr['incidence_deg']:.3f}, DF={tr['diffusion_factor']:.3f})")
            row_results[row.name] = {**row.report(), **tr, "profile_loss_coefficient": loss,
                                     "profile_loss_pa": loss*rho*tr["frame_velocity_in_m_s"]**2/2,
                                     "equivalent_diffusion": deq, "entropy_rise_j_kg_k": ds,
                                     "inlet_frame_mach": mach, "inlet_static_temperature_k": ts,
                                     "inlet_static_pressure_pa": ps}
            ct, previous_r = tr["Ctheta_out_m_s"], row.radius_m
        sign = 1 if machine == "compressor" else -1
        useful = sign*work
        if useful <= 1e-8:
            raise MissingInput(f"Euler work has the wrong sign for {machine}; check blade handedness and speed")
        eta = v.get(f"isentropicEfficiency_{rotor.name}", v.get("isentropicEfficiency"))
        if eta is not None:
            if not 0 < eta <= 1:
                raise ValueError("isentropicEfficiency must be in (0,1]")
            ts_out = tin + work/cp*(eta if machine == "compressor" else 1/eta)
            if ts_out <= 0:
                raise ValueError("nonpositive isentropic outlet temperature")
            pt = pin*(ts_out/tin)**(gamma/(gamma-1))
            closure = "declared total-to-total efficiency; profile loss diagnostic only"
        else:
            pt = pin*(tt/tin)**(gamma/(gamma-1))*math.exp(-entropy/gas_r)
            ts_out = tin*(pt/pin)**((gamma-1)/gamma)
            eta = (ts_out-tin)/(tt-tin) if machine == "compressor" else (tt-tin)/(ts_out-tin)
            if not 0 < eta <= 1:
                raise MissingInput("profile losses exceed useful compressor work")
            closure = "profile entropy only"
        c_end = math.hypot(cx, ct)
        static_stage = work-(c_end*c_end-c_start*c_start)/2
        if abs(static_stage) < 1e-8:
            raise MissingInput("degree of reaction undefined at zero stage static enthalpy change")
        u = row_results[rotor.name]["U_m_s"]
        stages.append({"rotor": rotor.name, "rows": [r.name for r in group], "pressure_ratio": (pt/pin)**sign,
                       "temperature_ratio": tt/tin, "work_j_kg": useful, "isentropic_efficiency": eta,
                       "flow_coefficient": cx/abs(u), "loading_coefficient": useful/(u*u),
                       "degree_of_reaction": static_rotor/static_stage, "closure": closure,
                       "outlet_total_pressure_pa": pt, "outlet_total_temperature_k": tt})
    sign = 1 if machine == "compressor" else -1
    ts_final = tt0*(pt/pt0)**((gamma-1)/gamma)
    eta_total = (ts_final-tt0)/(tt-tt0) if machine == "compressor" else (tt-tt0)/(ts_final-tt0)
    if machine == "turbine":
        warnings.append("Carter and Lieblein diffusion are compressor correlations; turbine deviation is an unvalidated extrapolation")
    quantities = {"stage_pressure_ratio": (pt/pt0)**sign, "stage_temperature_ratio": tt/tt0,
                  "isentropic_efficiency": eta_total, "stage_work": sign*cp*(tt-tt0),
                  "diffusion_factor": max(t["diffusion_factor"] for t in row_results.values()),
                  "exit_flow_angle": math.degrees(math.atan2(ct, cx))}
    # A scalar coefficient is unambiguous only for a single stage.
    if len(stages) == 1:
        for k in ("flow_coefficient", "loading_coefficient", "degree_of_reaction"):
            quantities[k] = stages[0][k]
    for name, tr in row_results.items():
        for q, key in (("diffusion_factor", "diffusion_factor"), ("deviation_deg", "deviation_deg"),
                       ("incidence_deg", "incidence_deg"), ("profile_loss", "profile_loss_coefficient")):
            quantities[f"{q}_{name}"] = tr[key]
    return {"quantities": quantities, "rows": row_results, "stages": stages, "warnings": warnings,
            "speed_rpm": speed_rpm, "mass_flow_kg_s": mass,
            "outlet_total_pressure_pa": pt, "outlet_total_temperature_k": tt}


_UNIT_FACTORS = {
    "pressure": {"Pa": 1, "kPa": 1e3, "bar": 1e5}, "temperature": {"K": 1},
    "gas": {"J/kg/K": 1, "J/(kg K)": 1, "J/kg K": 1}, "speed": {"m/s": 1},
    "mass": {"kg/s": 1, "g/s": 1e-3}, "angle": {"deg": 1, "rad": 180/math.pi},
    "one": {"1": 1, "": 1, "-": 1, "dimensionless": 1},
}


def _input_kind(key):
    exact = {"inletTotalPressure": "pressure", "inletTotalTemperature": "temperature", "gamma": "one",
             "gasConstant": "gas", "axialVelocity": "speed", "massFlow": "mass", "inletFlowAngle": "angle",
             "profileLossMultiplier": "one"}
    if key in exact:
        return exact[key]
    if key in ("isentropicEfficiency", "profileLossCoefficient") or key.startswith(("isentropicEfficiency_", "profileLossCoefficient_")):
        return "one"
    raise ValueError(f"unknown input {key!r}; geometry may not be supplied as input")


def _unit_value(quantity, unit, value):
    if quantity.startswith(("incidence_deg_", "deviation_deg_")) or quantity == "exit_flow_angle":
        factors = {"deg": 1, "rad": math.pi/180}
    elif quantity == "stage_work":
        factors = {"J/kg": 1, "kJ/kg": 1e-3}
    else:
        factors = _UNIT_FACTORS["one"]
    if unit not in factors:
        raise ValueError(f"unsupported output unit {unit!r} for {quantity}")
    return value*factors[unit]


def run(sim: Any, obs: list[Any], geom: Any, cases: dict[str, Any]) -> dict[str, Any]:
    try:
        if "rows" not in sim.settings or "machine" not in sim.settings:
            raise MissingInput("settings.rows and settings.machine are required")
        config = sim.settings["rows"]
        config = json.loads(config) if isinstance(config, str) else config
        if not isinstance(config, list) or not config:
            raise ValueError("rows must be an ordered nonempty JSON list of {body, kind}")
        names = [r["body"] for r in config]
        if len(names) != len(set(names)) or any(r["kind"] not in ("rotor", "stator") for r in config):
            raise ValueError("row names must be unique and kind rotor or stator")
        for key in ("inletTotalPressure", "inletTotalTemperature", "gamma", "gasConstant"):
            if key not in sim.inputs:
                raise MissingInput(f"required input {key} is missing")
        v, uncertainties = {}, {}
        for key, inp in sim.inputs.items():
            units = _UNIT_FACTORS[_input_kind(key)]
            if inp.unit not in units:
                raise ValueError(f"unsupported unit {inp.unit!r} for {key}")
            v[key] = float(inp.value)*units[inp.unit]
            uncertainties[key] = float(inp.uncertainty or 0)*units[inp.unit]
            if not math.isfinite(v[key]) or not math.isfinite(uncertainties[key]):
                raise ValueError(f"nonfinite input {key}")
        machine = sim.settings["machine"]
        if machine not in ("compressor", "turbine"):
            raise ValueError("machine must be compressor or turbine")
        axis = sim.settings.get("axis_joint")
        if axis is None:
            rotor_cfg = next((r for r in config if r["kind"] == "rotor"), None)
            if rotor_cfg is None:
                raise MissingInput("at least one rotor row is required")
            j = geom.joint_of(rotor_cfg["body"])
            if j is None:
                raise MissingInput("rotor has no placed joint axis")
            axis = j.name  # Rigid rotor mounts are valid; the common axis determines the frame.
        rows, measured = [], {}
        for cfg in config:
            row, diagnostics = measure_row(geom, cfg["body"], cfg["kind"], axis,
                                          int(sim.settings.get("radial_samples", 25)),
                                          int(sim.settings.get("section_samples", 401)))
            rows.append(row)
            measured[row.name] = {**row.report(), **diagnostics}
        per, out, case_uncertainties = {}, {}, {}
        for ob in obs:
            case = cases.get(ob.case) if ob.case else None
            if case is None or "speedRpm" not in case.values:
                out[ob.id] = observable(None, ob.unit, case=ob.case, note="requires a case with speedRpm")
                continue
            if ob.case not in per:
                speed_unit = case.units.get("speedRpm", "rpm")
                if speed_unit not in ("rpm", "rad/s"):
                    raise ValueError("speedRpm unit must be rpm or rad/s")
                rpm = case.values["speedRpm"]*(30/math.pi if speed_unit == "rad/s" else 1)
                mass = case.values.get("massFlowKgs")
                if mass is not None:
                    unit = case.units.get("massFlowKgs", "kg/s")
                    if unit not in _UNIT_FACTORS["mass"]:
                        raise ValueError("massFlowKgs unit must be kg/s or g/s")
                    mass *= _UNIT_FACTORS["mass"][unit]
                res = analyze(rows, v, rpm, machine, mass)
                per[ob.case] = res
                variance = {q: 0.0 for q in res["quantities"]}
                for key, u in uncertainties.items():
                    if u == 0:
                        continue
                    h = max(abs(v[key])*1e-5, 1e-7)
                    # One-sided derivative at physical boundaries such as eta=1 or loss=0.
                    samples = []
                    for direction in (-1, 1):
                        vv = {**v, key: v[key]+direction*h}
                        try:
                            samples.append((direction, analyze(rows, vv, rpm, machine, mass)["quantities"]))
                        except (ValueError, MissingInput):
                            pass
                    if not samples:
                        raise MissingInput(f"uncertainty derivative for {key} is outside the model envelope")
                    for q, value in res["quantities"].items():
                        if len(samples) == 2:
                            derivative = (samples[1][1][q]-samples[0][1][q])/(2*h)
                        else:
                            d, prediction = samples[0]
                            derivative = (prediction[q]-value)/(d*h)
                        variance[q] += (derivative*u)**2
                case_uncertainties[ob.case] = {q: math.sqrt(x) for q, x in variance.items()}
            quantities = per[ob.case]["quantities"]
            if ob.quantity not in quantities:
                out[ob.id] = observable(None, ob.unit, case=ob.case,
                                        note="unsupported quantity, unknown row, or scalar coefficient requested for multiple stages")
                continue
            value = _unit_value(ob.quantity, ob.unit, quantities[ob.quantity])
            uncertainty = _unit_value(ob.quantity, ob.unit, case_uncertainties[ob.case][ob.quantity])
            out[ob.id] = observable(value, ob.unit, case=ob.case, u_input=uncertainty, model="meanline")
        return {"status": "ok", "solver": {"name": "reduced:meanline"}, "observables": out,
                "assumptions": ASSUMPTIONS, "cases": per,
                "inputs_used": {"values_si": v, "uncertainties_si": uncertainties,
                                "input_provenance": {k: x.model_dump() for k, x in sim.inputs.items()}, "rows": measured}}
    except (ImportError, ModuleNotFoundError) as exc:
        return unavailable(f"meanline dependency missing: {exc}")
    except (MissingInput, KeyError, FileNotFoundError) as exc:
        return unavailable(str(exc))
    except Exception as exc:  # noqa: BLE001 - adapter contract requires failed() for backend errors.
        return failed(f"meanline: {type(exc).__name__}: {exc}")
