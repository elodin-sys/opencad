"""ROSS lateral beam rotor reduced adapter, with geometry measured from placed OCP solids."""
from __future__ import annotations

import importlib
import itertools
import json
import math
from dataclasses import dataclass
from typing import Any

import numpy as np
from scipy import linalg, optimize

from opencad.sim import failed, observable, unavailable

DOC = """reduced:rotordynamics builds ROSS Timoshenko/Cowper shaft elements from placed solid sections and rigid disks from OCP mass properties. Settings: shaft (body), discs (body list), bearings ([{name, axial_mm}]; axial_mm is signed distance from the rotating joint origin), speed_range_rpm ([start, stop]), max_speed_rpm; optional shaft_elements=24, speed_points=41, modes=6, speed_key=speedRpm. Encode discs and bearings as JSON strings for the current Simulation.settings schema. Inputs: <shaft>.density (kg/m3), <shaft>.youngsModulus (Pa), optional <shaft>.poissonRatio (dimensionless, default 0.3), <disc>.density (kg/m3), <bearing>.stiffness (N/m), <bearing>.damping (N s/m), with independent absolute standard uncertainties. Quantities: first_critical_speed and second_critical_speed (rpm, distinct damped 1x intersections within the requested range), separation_margin ((first_critical_speed-max_speed_rpm)/max_speed_rpm, fraction), natural_frequency_<mode> (Hz, one-based frequency rank, damped at the operating case speed), campbell (series, rpm versus Hz, damped and zero-damping frequencies). ROSS equations and Cowper shear correction: https://ross.readthedocs.io/en/stable/references/generated/elements/ross.ShaftElement.html; disk convention: https://ross.readthedocs.io/en/stable/references/generated/elements/ross.DiskElement.html. No coefficients are fitted."""

ASSUMPTIONS = [
    "Small linear lateral vibration of one rigidly connected rotating joint subtree; axial and torsional DOFs are excluded.",
    "Shaft sections are replaced by concentric circular annuli preserving measured area and polar area moment; the two bending moments are rotationally averaged.",
    "Shaft geometry is sampled at element midpoints, with nodes at shape vertices, bearing stations and disk centroids; refine shaft_elements for a mesh ladder.",
    "ROSS Timoshenko beams use Cowper shear correction, rotary inertia and gyroscopic terms; shaft Poisson ratio is 0.3 unless explicitly supplied.",
    "Zero shaft density is allowed only as an explicit idealisation; massless DOFs are statically condensed and may not carry damping or gyroscopic terms.",
    "Each centered rigid disk has its measured centroidal polar inertia and the mean of its two diametral inertias; disk flexibility and imbalance forcing are excluded.",
    "Bearings have equal constant direct stiffness and damping in the two lateral directions, with no cross coupling or support inertia.",
    "Undamped frequencies are solved separately with bearing damping set to zero; damped frequencies are positive imaginary parts of poles divided by 2 pi.",
    "Modes are ascending frequency ranks at each speed, including forward/backward pairs, not tracked physical mode identities; coincident critical speeds are merged.",
    "Critical speeds are bracketed 1x crossings in the supplied speed grid and refined with Brent's method; tangencies or multiple crossings inside a grid interval may need finer speed_points.",
    "The signed separation margin uses the first critical, including support modes; a negative margin is not an assessment of safe supercritical operation.",
    "Input standard uncertainties are independent and propagated by local finite differences in quadrature; geometry, model-form and discretisation uncertainties are not included.",
    "A single run is not validated prediction evidence: a mesh ladder and the repository validation envelope are still required.",
]


class MissingInput(Exception):
    """Unavailable data or an unsupported geometry configuration."""


@dataclass(frozen=True)
class Section:
    left_m: float
    right_m: float
    inner_radius_m: float
    outer_radius_m: float


@dataclass(frozen=True)
class Disk:
    body: str
    axial_m: float
    volume_m3: float
    polar_volume_m5: float
    diametral_volume_m5: float
    centroid_mm: tuple[float, float, float]


def _ross():
    rs = importlib.import_module("ross")
    if not all(hasattr(rs, key) for key in ("Rotor", "ShaftElement", "DiskElement", "BearingElement", "Material")):
        raise ImportError("install ross-rotordynamics, not the unrelated ross package")
    return rs


def _list_setting(settings, name):
    if name not in settings:
        raise MissingInput(f"missing setting {name}")
    value = settings[name]
    if isinstance(value, str):
        value = json.loads(value)
    if not isinstance(value, list):
        raise TypeError(f"{name} must be a list or a JSON-encoded list")
    return value


def _rotating_joint(geom, body):
    seen = set()
    while body not in seen:
        seen.add(body)
        joint = geom.joint_of(body)
        if joint is None:
            break
        if joint.rotates:
            return joint
        if getattr(joint, "kind", None) != "rigid":
            raise MissingInput(f"{body}: a nonrigid joint interrupts the rotor chain")
        body = joint.parent
    raise MissingInput(f"{body}: no rotating joint on its rigid parent chain")


def _axis(geom, shaft):
    joint = _rotating_joint(geom, shaft)
    origin, axis = (np.asarray(v, dtype=float) for v in geom.joint_axis(joint.name))
    if origin.shape != (3,) or axis.shape != (3,) or not np.isfinite([origin, axis]).all() or np.linalg.norm(axis) == 0:
        raise ValueError("invalid rotating joint axis")
    return joint, origin, axis / np.linalg.norm(axis)


def measure_disk(shape, body, origin, axis, *, axis_tol_mm: float = 1e-3):
    """Density-independent mass moments; OCP's volume inertia tensor is centroidal."""
    from OCP.BRepGProp import BRepGProp
    from OCP.GProp import GProp_GProps

    props = GProp_GProps()
    BRepGProp.VolumeProperties_s(shape, props)
    volume = props.Mass()
    if volume <= 0:
        raise ValueError(f"{body}: placed shape has no positive solid volume")
    c = np.array(props.CentreOfMass().Coord())
    tensor = props.MatrixOfInertia()
    inertia = np.array([[tensor.Value(i + 1, j + 1) for j in range(3)] for i in range(3)])
    axial = float((c - origin) @ axis)
    if np.linalg.norm(c - origin - axial * axis) > axis_tol_mm:
        raise MissingInput(f"{body}: centroid is off the rotating axis by more than {axis_tol_mm:g} mm")
    ip = float(axis @ inertia @ axis)
    return Disk(body, axial * 1e-3, volume * 1e-9, ip * 1e-15,
                (float(np.trace(inertia)) - ip) / 2 * 1e-15, tuple(c.tolist()))


def _local_shape(shape, origin, axis):
    from OCP.BRepBuilderAPI import BRepBuilderAPI_Transform
    from OCP.gp import gp_Trsf

    helper = np.array([1., 0., 0.]) if abs(axis[0]) < 0.9 else np.array([0., 1., 0.])
    x = np.cross(helper, axis)
    x /= np.linalg.norm(x)
    rotation = np.stack([x, np.cross(axis, x), axis])
    matrix = np.column_stack([rotation, -rotation @ origin])
    transform = gp_Trsf()
    transform.SetValues(*matrix.flatten().tolist())
    return BRepBuilderAPI_Transform(shape, transform, True).Shape()


def _slice_face(z: float, extent: float, max_radius_mm: float | None = None):
    from OCP.BRepBuilderAPI import BRepBuilderAPI_MakeEdge, BRepBuilderAPI_MakeFace, BRepBuilderAPI_MakeWire
    from OCP.gp import gp_Ax2, gp_Circ, gp_Dir, gp_Pln, gp_Pnt

    if max_radius_mm is not None:
        circ = gp_Circ(gp_Ax2(gp_Pnt(0, 0, z), gp_Dir(0, 0, 1)), float(max_radius_mm))
        wire = BRepBuilderAPI_MakeWire(BRepBuilderAPI_MakeEdge(circ).Edge()).Wire()
        return BRepBuilderAPI_MakeFace(wire, True).Face()
    return BRepBuilderAPI_MakeFace(gp_Pln(gp_Pnt(0, 0, z), gp_Dir(0, 0, 1)),
                                   -extent, extent, -extent, extent).Face()


def measure_sections(shape, origin, axis, stations_mm, elements=24, *, axis_tol_mm: float = 1e-3,
                     z_bounds_mm: tuple[float, float] | None = None, max_radius_mm: float | None = None):
    """Cut the actual solid with planes; equivalent radii preserve area and mean EI."""
    from OCP.Bnd import Bnd_Box
    from OCP.BRep import BRep_Tool
    from OCP.BRepAlgoAPI import BRepAlgoAPI_Common
    from OCP.BRepBndLib import BRepBndLib
    from OCP.BRepGProp import BRepGProp
    from OCP.GProp import GProp_GProps
    from OCP.TopAbs import TopAbs_VERTEX
    from OCP.TopExp import TopExp_Explorer
    from OCP.TopoDS import TopoDS

    local = _local_shape(shape, origin, axis)
    box = Bnd_Box()
    BRepBndLib.AddOptimal_s(local, box, False, False)
    xmin, ymin, zmin = box.CornerMin().Coord()
    xmax, ymax, zmax = box.CornerMax().Coord()
    if z_bounds_mm is not None:
        zmin = max(zmin, float(z_bounds_mm[0]))
        zmax = min(zmax, float(z_bounds_mm[1]))
    if zmax <= zmin:
        raise ValueError("shaft has zero axial length")
    tol = 1e-6
    if any(z < zmin - tol or z > zmax + tol for z in stations_mm):
        raise MissingInput("a bearing or disk centroid lies outside the measured shaft; supply a shaft spanning every station")
    mandatory = [zmin, zmax, *[min(zmax, max(zmin, z)) for z in stations_mm]]
    exp = TopExp_Explorer(local, TopAbs_VERTEX)
    vertex_cast = getattr(TopoDS, "Vertex_s", None) or TopoDS.Vertex
    verts = []
    while exp.More():
        zv = BRep_Tool.Pnt_s(vertex_cast(exp.Current())).Z()
        if zmin - tol <= zv <= zmax + tol:
            verts.append(min(zmax, max(zmin, zv)))
        exp.Next()
    # Keep mandatory stations exact (1e-6 mm); thin dense helical/fillet vertices to avoid hundreds of sub-mm cuts.
    step = (zmax - zmin) / elements
    min_gap = step / 4 if len(verts) > 4 * elements else tol
    unique = []
    for z in sorted(mandatory):
        if not unique or z - unique[-1] > tol:
            unique.append(z)
    for z in sorted(verts):
        if all(abs(z - u) > min_gap for u in unique):
            unique.append(z)
    unique.sort()
    nodes = [unique[0]]
    for lo, hi in itertools.pairwise(unique):
        nodes.extend(np.linspace(lo, hi, max(1, math.ceil((hi - lo) / step)) + 1)[1:])
    extent = max(abs(xmin), abs(xmax), abs(ymin), abs(ymax)) * 2 + 1
    sections = []
    for lo, hi in itertools.pairwise(nodes):
        z = (lo + hi) / 2
        face = _slice_face(z, extent, max_radius_mm)
        cut = BRepAlgoAPI_Common(local, face)
        if not cut.IsDone():
            raise ValueError(f"shaft section failed at {z:g} mm")
        props = GProp_GProps()
        BRepGProp.SurfaceProperties_s(cut.Shape(), props)
        area = props.Mass()
        if area <= 1e-12:
            raise MissingInput(f"shaft is disconnected or empty at {z:g} mm")
        c = props.CentreOfMass()
        if math.hypot(c.X(), c.Y()) > axis_tol_mm:
            raise MissingInput(f"shaft section is not centered at {z:g} mm")
        polar = props.MatrixOfInertia().Value(3, 3)
        ri2 = polar / area - area / (2 * math.pi)
        ro2 = polar / area + area / (2 * math.pi)
        if ri2 < -1e-5 * ro2:
            raise ValueError("section area moments do not define a circular annulus")
        sections.append(Section(lo * 1e-3, hi * 1e-3, math.sqrt(max(0., ri2)) * 1e-3,
                                math.sqrt(ro2) * 1e-3))
    return sections


def measure_composite_sections(segments: list[tuple[Any, tuple[float, float] | None, float | None]],
                               origin, axis, stations_mm, elements=24, *, axis_tol_mm: float = 1e-3):
    """Slice a coaxial multi-body bolted shaft across contiguous axial spans."""
    if len(segments) == 1 and segments[0][1] is None and segments[0][2] is None:
        return measure_sections(segments[0][0], origin, axis, stations_mm, elements, axis_tol_mm=axis_tol_mm)
    from OCP.Bnd import Bnd_Box
    from OCP.BRepBndLib import BRepBndLib

    spans = []
    for shape, zb, rmax in segments:
        local = _local_shape(shape, origin, axis)
        box = Bnd_Box()
        BRepBndLib.AddOptimal_s(local, box, False, False)
        z0, z1 = box.CornerMin().Coord()[2], box.CornerMax().Coord()[2]
        if zb is not None:
            z0, z1 = max(z0, float(zb[0])), min(z1, float(zb[1]))
        spans.append((z0, z1, shape, rmax))
    spans.sort(key=lambda row: row[0])
    total = sum(max(0.0, z1 - z0) for z0, z1, _, _ in spans)
    if total <= 0:
        raise ValueError("composite shaft has zero axial length")
    tol = 1e-4
    for prev, nxt in itertools.pairwise(spans):
        if abs(nxt[0] - prev[1]) > tol:
            raise MissingInput(f"composite shaft segments do not meet contiguously ({prev[1]:g} vs {nxt[0]:g} mm)")
    if any(z < spans[0][0] - tol or z > spans[-1][1] + tol for z in stations_mm):
        raise MissingInput("a bearing or disk centroid lies outside the measured shaft; supply a shaft spanning every station")
    out = []
    for z0, z1, shape, rmax in spans:
        sub_stations = [z for z in stations_mm if z0 - tol <= z <= z1 + tol]
        sub_el = max(2, round(elements * (z1 - z0) / total))
        out.extend(measure_sections(shape, origin, axis, sub_stations, sub_el,
                                    axis_tol_mm=axis_tol_mm, z_bounds_mm=(z0, z1), max_radius_mm=rmax))
    return out


def build_rotor(rs, shaft, sections, disks, bearings, values):
    """Build ROSS only from measured SI geometry and explicit physical inputs."""
    nu = values.get(f"{shaft}.poissonRatio", .3)
    material = rs.Material(name="shaft_material", rho=values[f"{shaft}.density"],
                           E=values[f"{shaft}.youngsModulus"], Poisson=nu)
    shafts = [rs.ShaftElement(L=s.right_m-s.left_m, idl=2*s.inner_radius_m, odl=2*s.outer_radius_m,
                             material=material, n=i, shear_effects=True, rotary_inertia=True,
                             gyroscopic=True, shear_method_calc="cowper") for i, s in enumerate(sections)]
    nodes = np.array([sections[0].left_m, *[s.right_m for s in sections]])

    def node(z):
        i = int(np.argmin(abs(nodes - z)))
        if abs(nodes[i] - z) > 2e-9:
            raise ValueError(f"no shaft node at {z:g} m")
        return i

    lumps = [rs.DiskElement(n=node(d.axial_m), m=d.volume_m3*values[f"{d.body}.density"],
                            Id=d.diametral_volume_m5*values[f"{d.body}.density"],
                            Ip=d.polar_volume_m5*values[f"{d.body}.density"], tag=d.body) for d in disks]
    supports = [rs.BearingElement(n=node(float(b["axial_mm"])*1e-3),
                                  kxx=values[f'{b["name"]}.stiffness'], kyy=values[f'{b["name"]}.stiffness'],
                                  cxx=values[f'{b["name"]}.damping'], cyy=values[f'{b["name"]}.damping'],
                                  tag=b["name"]) for b in bearings]
    return rs.Rotor(shafts, lumps, supports)


class Spectrum:
    """Full lateral ROSS matrix eigenproblem, with exact massless static condensation."""
    def __init__(self, rotor, modes):
        self.modes = modes
        stride = rotor.number_dof
        if stride not in (4, 6):
            raise ValueError(f"unsupported ROSS node DOFs: {stride}")
        local = (0, 1, 2, 3) if stride == 4 else (0, 1, 3, 4)
        indices = [i*stride+j for i in range(len(rotor.nodes)) for j in local]
        sub = np.ix_(indices, indices)
        mass, stiff = rotor.M()[sub], rotor.K(0)[sub]
        damping, gyro = rotor.C(0)[sub], rotor.G()[sub]
        massless = ~np.any(mass != 0, axis=1)
        if np.any(damping[massless]) or np.any(gyro[massless]):
            raise MissingInput("massless DOFs carrying damping or gyroscopic terms cannot be statically condensed")
        rank = len(mass) - np.count_nonzero(massless)
        if rank < modes:
            raise MissingInput("not enough massive lateral DOFs for the requested modes")
        # Reciprocal problem M v = mu K v: low frequencies correspond to large mu,
        # avoiding cancellation in omega^2 for very light shafts / stiff bearings.
        compliance, basis = linalg.eigh(mass, stiff, check_finite=True)
        compliance, basis = compliance[-rank:][::-1], basis[:, -rank:][:, ::-1]
        if compliance[-1] <= 0:
            raise ValueError("nonpositive mass or unresolved ill-conditioned rotor eigenproblem")
        self.w0 = 1 / np.sqrt(compliance)
        basis = basis / np.sqrt(compliance)[None, :]
        self.c = basis.T @ damping @ basis
        self.g = basis.T @ gyro @ basis
        self.cache = {}

    def at(self, rpm, damped=True):
        key = (float(rpm), damped)
        if key in self.cache:
            return self.cache[key]
        damping = (self.c if damped else np.zeros_like(self.c)) + rpm*math.pi/30*self.g
        if not np.any(damping):
            frequency = self.w0[:self.modes] / (2*math.pi)
            ratio = np.zeros(self.modes)
        else:
            diagonal = np.diag(self.w0)
            state = np.block([[np.zeros_like(diagonal), diagonal], [-diagonal, -damping]])
            poles = linalg.eigvals(state, check_finite=False)
            oscillatory = poles[poles.imag > 1e-7]
            if len(oscillatory) != len(self.w0):
                raise MissingInput("nonoscillatory/overdamped modes present; this adapter requires oscillatory lateral modes")
            poles = oscillatory[np.argsort(oscillatory.imag)][:self.modes]
            frequency = poles.imag / (2*math.pi)
            ratio = -poles.real / abs(poles)
        if len(frequency) < self.modes or not np.isfinite(frequency).all():
            raise ValueError("not enough finite lateral modes")
        self.cache[key] = (frequency, ratio)
        return frequency, ratio

    def crossings(self, speeds, damped):
        frequency = np.array([self.at(s, damped)[0] for s in speeds])
        roots = []
        for mode in range(self.modes):
            delta = frequency[:, mode] - speeds / 60
            for i in range(len(speeds) - 1):
                root = None
                if abs(delta[i]) < 1e-8:
                    root = float(speeds[i])
                elif delta[i] * delta[i+1] < 0:
                    root = optimize.brentq(lambda rpm, mode=mode: self.at(rpm, damped)[0][mode] - rpm/60,
                                           speeds[i], speeds[i+1], xtol=1e-5, rtol=1e-10)
                if root is not None:
                    roots.append({"rpm": float(root), "modes": [mode+1]})
            if abs(delta[-1]) < 1e-8:
                roots.append({"rpm": float(speeds[-1]), "modes": [mode+1]})
        merged = []
        for root in sorted(roots, key=lambda r: r["rpm"]):
            if merged and math.isclose(root["rpm"], merged[-1]["rpm"], rel_tol=1e-6, abs_tol=1e-4):
                merged[-1]["modes"] = sorted(set(merged[-1]["modes"] + root["modes"]))
            else:
                merged.append(root)
        return merged


def _values(sim, shaft, disks, bearings):
    units = {f"{shaft}.density": "kg/m3", f"{shaft}.youngsModulus": "Pa"}
    units.update({f"{d}.density": "kg/m3" for d in disks})
    for b in bearings:
        units.update({f'{b["name"]}.stiffness': "N/m", f'{b["name"]}.damping': "N s/m"})
    if f"{shaft}.poissonRatio" in sim.inputs:
        units[f"{shaft}.poissonRatio"] = "1"
    values = {}
    for key, unit in units.items():
        if key not in sim.inputs:
            raise MissingInput(f"missing input {key} ({unit})")
        value = sim.inputs[key]
        normalized = value.unit.replace(" ", "").replace("*", "").replace("^", "").replace("³", "3")
        if normalized not in ({"", "1"} if unit == "1" else {unit.replace(" ", "")}):
            raise ValueError(f"{key} must be supplied in {unit}, got {value.unit}")
        x = float(value.value)
        if not math.isfinite(x) or (value.uncertainty is not None and not math.isfinite(value.uncertainty)):
            raise ValueError(f"{key} and its uncertainty must be finite")
        if key.endswith(".poissonRatio"):
            if not -1 < x < .5:
                raise ValueError("Poisson ratio must be between -1 and 0.5")
        elif x < 0 or (x == 0 and not (key.endswith(".damping") or key == f"{shaft}.density")):
            raise ValueError(f"{key} must be positive (damping and idealised shaft density may be zero)")
        values[key] = x
    return values


def run(sim: Any, obs: list[Any], geom: Any, cases: dict[str, Any]) -> dict[str, Any]:
    try:
        rs = _ross()
        importlib.import_module("OCP")
    except ImportError as exc:
        return unavailable(f"rotordynamics needs ross-rotordynamics and cadquery-ocp: {exc}")
    except Exception as exc:  # noqa: BLE001 -- a dependency that cannot load is a failed analysis, recorded
        return failed(f"rotordynamics dependency import failed: {type(exc).__name__}: {exc}")
    try:
        settings = sim.settings
        shaft = settings.get("shaft")
        if not isinstance(shaft, str) or not shaft:
            raise MissingInput("missing setting shaft (body name)")
        disc_names = _list_setting(settings, "discs")
        bearings = _list_setting(settings, "bearings")
        if any(not isinstance(d, str) or not d for d in disc_names) or len(set(disc_names)) != len(disc_names) or shaft in disc_names:
            raise ValueError("discs must be unique body names excluding the shaft")
        if len(bearings) < 2 or any(not isinstance(b, dict) or set(b) != {"name", "axial_mm"} for b in bearings):
            raise ValueError("bearings needs at least two {name, axial_mm} entries")
        if any(not isinstance(b["name"], str) or not b["name"] or not math.isfinite(float(b["axial_mm"])) for b in bearings):
            raise ValueError("invalid bearing name or axial_mm")
        if len({b["name"] for b in bearings}) != len(bearings) or len({float(b["axial_mm"]) for b in bearings}) < 2:
            raise ValueError("bearing names must be unique, with at least two separate stations")
        bearings = [{"name": b["name"], "axial_mm": float(b["axial_mm"])} for b in bearings]
        for key in ("speed_range_rpm", "max_speed_rpm"):
            if key not in settings:
                raise MissingInput(f"missing setting {key}")
        span = np.array(_list_setting(settings, "speed_range_rpm"), dtype=float)
        maximum = float(settings["max_speed_rpm"])
        if span.shape != (2,) or not np.isfinite(span).all() or not 0 <= span[0] < span[1] or not math.isfinite(maximum) or maximum <= 0:
            raise ValueError("speed range must be [start, stop], 0 <= start < stop; max_speed_rpm must be positive")
        if span[0] != 0 or span[1] < maximum:
            raise ValueError("speed_range_rpm must begin at zero and cover max_speed_rpm so the first critical is meaningful")
        modes, elements, points = (int(settings.get(k, default)) for k, default in
                                    (("modes", 6), ("shaft_elements", 24), ("speed_points", 41)))
        if modes < 2 or elements < 2 or points < 3:
            raise ValueError("modes and shaft_elements must be >= 2; speed_points must be >= 3")
        axis_tol_mm = float(settings.get("axis_tol_mm", 1e-3))
        if not math.isfinite(axis_tol_mm) or axis_tol_mm <= 0:
            raise ValueError("axis_tol_mm must be finite and positive")
        values = _values(sim, shaft, disc_names, bearings)
        joint, origin, axis = _axis(geom, shaft)
        for name in disc_names:
            if _rotating_joint(geom, name).name != joint.name:
                raise MissingInput(f"{name} is not on the same rotating joint chain as {shaft}")
        disks = [measure_disk(geom.shape(d), d, origin, axis, axis_tol_mm=axis_tol_mm) for d in disc_names]
        segments: list[tuple[Any, tuple[float, float] | None, float | None]] = [(geom.shape(shaft), None, None)]
        if "shaft_extensions" in settings and settings["shaft_extensions"]:
            exts = _list_setting(settings, "shaft_extensions")
            for ext in exts:
                if not isinstance(ext, dict) or "body" not in ext:
                    raise ValueError("shaft_extensions entries must be dicts with 'body'")
                eb = str(ext["body"])
                if _rotating_joint(geom, eb).name != joint.name:
                    raise MissingInput(f"{eb} is not on the same rotating joint chain as {shaft}")
                zb = (float(ext["z_min_mm"]), float(ext["z_max_mm"])) if "z_min_mm" in ext and "z_max_mm" in ext else None
                rmax = float(ext["max_radius_mm"]) if ext.get("max_radius_mm") is not None else None
                segments.append((geom.shape(eb), zb, rmax))
        sections = measure_composite_sections(segments, origin, axis,
                                              [b["axial_mm"] for b in bearings] + [d.axial_m*1e3 for d in disks],
                                              elements, axis_tol_mm=axis_tol_mm)
        speeds = np.linspace(*span, points)
        case_speeds = {}
        speed_key = settings.get("speed_key", "speedRpm")
        for ob in obs:
            if ob.quantity.startswith("natural_frequency_"):
                case = cases.get(ob.case)
                if case is not None and speed_key in case.values:
                    rpm = float(case.values[speed_key])
                    if not math.isfinite(rpm) or not span[0] <= rpm <= span[1]:
                        raise ValueError(f"case {ob.case}: speed lies outside speed_range_rpm")
                    if case.units.get(speed_key, "rpm") != "rpm":
                        raise ValueError(f"case {ob.case}: {speed_key} must be in rpm")
                    case_speeds[ob.case] = rpm

        def evaluate(v):
            spectrum = Spectrum(build_rotor(rs, shaft, sections, disks, bearings, v), modes)
            damped = np.array([spectrum.at(s)[0] for s in speeds])
            undamped = np.array([spectrum.at(s, False)[0] for s in speeds])
            critical = spectrum.crossings(speeds, True)
            critical_u = spectrum.crossings(speeds, False)
            scalar = {}
            for ob in obs:
                q = ob.quantity
                if q in ("first_critical_speed", "second_critical_speed", "separation_margin"):
                    index = 1 if q == "second_critical_speed" else 0
                    val = critical[index]["rpm"] if len(critical) > index else None
                    scalar[ob.id] = (val/maximum - 1) if q == "separation_margin" and val is not None else val
                elif q.startswith("natural_frequency_"):
                    suffix = q.removeprefix("natural_frequency_")
                    mode = int(suffix) if suffix.isdigit() else 0
                    scalar[ob.id] = float(spectrum.at(case_speeds[ob.case])[0][mode-1]) if ob.case in case_speeds and 1 <= mode <= modes else None
                else:
                    scalar[ob.id] = None
            return {"scalars": scalar, "damped": damped, "undamped": undamped, "critical": critical, "undamped_critical": critical_u,
                        "damping_ratio": np.array([spectrum.at(s)[1] for s in speeds])}

        result = evaluate(values)
        variance = {key: 0. for key in result["scalars"]}
        series_variance = {key: np.zeros_like(result[key]) for key in ("damped", "undamped")}
        uncertain = {key: float(sim.inputs[key].uncertainty) for key in values if sim.inputs[key].uncertainty}
        for key, uncertainty in uncertain.items():
            value = values[key]
            h = max(abs(value)*1e-4, uncertainty*1e-3, 1e-8)
            if key.endswith(".poissonRatio"):
                h = min(h, (.5-value)/2, (value+1)/2)
            elif value > 0:
                h = min(h, value/2)
            plus = evaluate({**values, key: value+h})
            if value == 0:
                minus, width = result, h
            else:
                minus, width = evaluate({**values, key: value-h}), 2*h
            # If a crossing enters/leaves the range, local propagation cannot assert a finite uncertainty.
            topology_changed = any(len(r["critical"]) != len(result["critical"]) for r in (plus, minus))
            for ob in obs:
                vp, vm = plus["scalars"][ob.id], minus["scalars"][ob.id]
                if vp is None or vm is None or (topology_changed and ob.quantity in ("first_critical_speed", "second_critical_speed", "separation_margin")):
                    variance[ob.id] = math.nan
                else:
                    variance[ob.id] += ((vp-vm)/width*uncertainty)**2
            for kind in series_variance:
                series_variance[kind] += ((plus[kind]-minus[kind])/width*uncertainty)**2
        series = {"x": speeds.tolist(), "x_unit": "rpm", "y_unit": "Hz", "synchronous_1x": (speeds/60).tolist()}
        for kind in ("damped", "undamped"):
            series[kind] = {f"mode_{i+1}": result[kind][:, i].tolist() for i in range(modes)}
        series["y"] = series["damped"]
        series["u_input"] = {kind: {f"mode_{i+1}": np.sqrt(array[:, i]).tolist() for i in range(modes)}
                             for kind, array in series_variance.items()}
        series["damping_ratio"] = {f"mode_{i+1}": result["damping_ratio"][:, i].tolist() for i in range(modes)}
        out = {}
        expected_units = {"first_critical_speed": "rpm", "second_critical_speed": "rpm", "separation_margin": "1", "campbell": "Hz"}
        for ob in obs:
            unit = "Hz" if ob.quantity.startswith("natural_frequency_") else expected_units.get(ob.quantity)
            if unit is None or ob.unit not in ({"1", "", "fraction"} if unit == "1" else {unit}):
                out[ob.id] = observable(None, ob.unit, case=ob.case, note=f"unsupported quantity/unit; expected {unit}")
            elif ob.quantity == "campbell":
                out[ob.id] = {**observable(None, ob.unit, case=ob.case), "status": "ok", "value": None, "series": series}
            else:
                val = result["scalars"][ob.id]
                u = math.sqrt(variance[ob.id])
                extra = {"model": "rotordynamics", "u_input": u if math.isfinite(u) else None}
                if not math.isfinite(u):
                    extra["uncertainty_note"] = "local uncertainty unavailable because the crossing set changed or the quantity is unavailable"
                if val is None:
                    extra["note"] = "no crossing within the speed range and retained modes, or missing operating case/speed or mode"
                out[ob.id] = observable(val, ob.unit, case=ob.case, **extra)
        return {"status": "ok", "solver": {"name": "reduced:rotordynamics", "version": getattr(rs, "__version__", "unknown")},
                "observables": out, "assumptions": ASSUMPTIONS, "critical_speeds": result["critical"],
                "undamped_critical_speeds": result["undamped_critical"], "series": {"campbell": series},
                "inputs_used": {"physical": {k: sim.inputs[k].model_dump() for k in values},
                                "poisson_ratio": values.get(f"{shaft}.poissonRatio", .3),
                                "joint": joint.name, "joint_origin_mm": origin.tolist(), "joint_axis": axis.tolist(),
                                "shaft_sections": [vars(s) for s in sections], "shaft_elements": len(sections),
                                "disks": [{**vars(d), "mass_kg": d.volume_m3*values[f"{d.body}.density"],
                                           "Ip_kg_m2": d.polar_volume_m5*values[f"{d.body}.density"],
                                           "Id_kg_m2": d.diametral_volume_m5*values[f"{d.body}.density"]} for d in disks],
                                "bearings": bearings, "settings": dict(settings)},
                "resolved": None, "unresolved_because": ["no mesh ladder or validation-envelope coverage established by this adapter"]}
    except (MissingInput, KeyError, FileNotFoundError) as exc:
        return unavailable(str(exc), solver={"name": "reduced:rotordynamics"})
    except Exception as exc:  # noqa: BLE001 -- a model that cannot be built or solved is a failed analysis, recorded
        return failed(f"{type(exc).__name__}: {exc}", solver={"name": "reduced:rotordynamics"})
