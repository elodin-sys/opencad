"""Shared stationary datum rebuilt from the passed nozzle blockout.

The open duct is an annular extrusion. The only central solid is the local hub.
Vanes use the prescribed developed family, sampled into cylindrical spline
sections. Radial lofts are split at the parameter anchors and nose/taper break.
The datum preserves the connected blockout so parallel modules receive valid
stock. Group ownership is in partition.yaml; module changes must stay local.
No fasteners, seals, detailed root treatments, rotor, or external plenum.
"""

from math import asinh, cos, degrees, pi, radians, sin, sqrt

from build123d import (
    Align,
    Circle,
    Cylinder,
    Edge,
    Face,
    Pos,
    Rot,
    Shell,
    Solid,
    Wire,
    extrude,
)
from params import (
    axialChord,
    ductBoreDiameter,
    ductInletZ,
    ductOuterDiameter,
    ductSplitZ,
    flangeOuterDiameter,
    flangeStartZ,
    localHubDiameter,
    m0Hub,
    m0Mid,
    m0Tip,
    m1Hub,
    m1Mid,
    m1Tip,
    maximumThickness,
    minimumRowGap,
    nozzleClock,
    nozzleCount,
    nozzleLean,
    nozzleLeZ,
    outerOverlap,
    rootOverlap,
    rotorFrontZ,
    rowBackZ,
    rowFrontZ,
    sectionMidRadius,
    sectionRootRadius,
    sectionTipRadius,
    trailingThickness,
)

# Dependency formulas keep the single-parameter edit tests coherent.
duct_length = ductSplitZ - ductInletZ
bore_radius = ductBoreDiameter / 2
flange_thickness = ductSplitZ - flangeStartZ
pitch_degrees = 360.0 / nozzleCount
row_length = rowBackZ - rowFrontZ
trailing_z = nozzleLeZ + axialChord
root_attachment_radius = sectionRootRadius - rootOverlap
outer_attachment_radius = ductBoreDiameter / 2 + outerOverlap
nose_radius = maximumThickness / 2

assert 0 < ductBoreDiameter < ductOuterDiameter, "Duct requires a positive wall"
assert flangeOuterDiameter > ductOuterDiameter, "Flange must project beyond duct"
assert ductInletZ < flangeStartZ < ductSplitZ, "Flange must have positive length"
assert ductInletZ < rowFrontZ < rowBackZ < ductSplitZ, "Hub must stay inside duct"
assert rotorFrontZ - rowBackZ >= minimumRowGap, "Frozen row gap must be preserved"
assert rowFrontZ < nozzleLeZ < trailing_z < rowBackZ, "Vanes must stay in the row"
assert 0 < trailingThickness <= maximumThickness, "Positive nozzle thickness required"
assert 0 < nose_radius < axialChord, "Nose must fit the axial chord"
assert 0 < root_attachment_radius < localHubDiameter / 2, "Root overlap required"
assert sectionRootRadius < sectionMidRadius < sectionTipRadius <= bore_radius, (
    "Radial anchors must be ordered inside the bore"
)
assert bore_radius < outer_attachment_radius < ductOuterDiameter / 2, "Outer attachment must overlap the casing"
assert nozzleCount >= 1 and nozzleCount.is_integer(), "Nozzle count must be integral"
assert abs(nozzleLean) < 1e-12, "Only the specified zero-lean placement is authorized"


def slopes(radius):
    """Linear radial regeneration; hold anchor values over the hidden overlaps."""
    if radius <= sectionRootRadius:
        return m0Hub, m1Hub
    if radius >= sectionTipRadius:
        return m0Tip, m1Tip
    if radius <= sectionMidRadius:
        u = (radius - sectionRootRadius) / (sectionMidRadius - sectionRootRadius)
        return m0Hub + u * (m0Mid - m0Hub), m1Hub + u * (m1Mid - m1Hub)
    u = (radius - sectionMidRadius) / (sectionTipRadius - sectionMidRadius)
    return m0Mid + u * (m0Tip - m0Mid), m1Mid + u * (m1Tip - m1Mid)


def camber_length(xi, m0, m1):
    """Exact arclength of the quadratic developed meanline."""
    delta = m1 - m0
    if abs(delta) < 1e-12:
        return axialChord * xi * sqrt(1 + m0 * m0)
    m = m0 + delta * xi
    primitive = (m * sqrt(1 + m * m) + asinh(m)) / 2
    initial = (m0 * sqrt(1 + m0 * m0) + asinh(m0)) / 2
    return axialChord * (primitive - initial) / delta


def xi_at_length(length, m0, m1):
    lo, hi = 0.0, 1.0
    for _ in range(42):
        mid = (lo + hi) / 2
        if camber_length(mid, m0, m1) < length:
            lo = mid
        else:
            hi = mid
    return (lo + hi) / 2


def wrapped_point(radius, xi, side, m0, m1, length):
    """Normal offset in (z,s_theta), then wrap each OFFSET point."""
    s = camber_length(xi, m0, m1)
    if s <= nose_radius:
        half = sqrt(max(0.0, nose_radius**2 - (s - nose_radius) ** 2))
    else:
        half = (
            maximumThickness + (trailingThickness - maximumThickness) * (s - nose_radius) / (length - nose_radius)
        ) / 2
    m = m0 + (m1 - m0) * xi
    normal_scale = side * half / sqrt(1 + m * m)
    z = nozzleLeZ + axialChord * xi - m * normal_scale
    s_theta = axialChord * (m0 * xi + (m1 - m0) * xi * xi / 2) + normal_scale
    theta_deg = degrees(s_theta / radius) + nozzleClock
    return radius * cos(radians(theta_deg)), radius * sin(radians(theta_deg)), z


def section(radius):
    m0, m1 = slopes(radius)
    length = camber_length(1.0, m0, m1)
    nose_xi = xi_at_length(nose_radius, m0, m1)
    # Cosine spacing resolves the nose apex without rounding the taper junction.
    nose = [xi_at_length(nose_radius * (1 - cos(pi * i / 64)), m0, m1) for i in range(33)]
    nose[0] = 0.0
    nose[-1] = nose_xi
    body = [nose_xi + (1 - nose_xi) * i / 32 for i in range(33)]

    def point(xi, side):
        return wrapped_point(radius, xi, side, m0, m1, length)

    def nose_join_tangent(side, direction):
        p = point(nose_xi, side)
        m = m0 + (m1 - m0) * nose_xi
        return (-direction * m * p[1] / radius, direction * m * p[0] / radius, direction)

    clock = radians(nozzleClock)
    leading_tangent = (-sin(clock), cos(clock), -m0)
    # Separate nose/body edges retain the specified slope break. The TE is a
    # straight segment in the developed plane, hence a curved edge after wrapping.
    return Wire(
        [
            Edge.make_spline(
                [point(xi, 1) for xi in nose],
                tangents=[leading_tangent, nose_join_tangent(1, 1)],
            ),
            Edge.make_spline([point(xi, 1) for xi in body]),
            Edge.make_spline([point(1.0, 1 - i / 4) for i in range(9)]),
            Edge.make_spline([point(xi, -1) for xi in reversed(body)]),
            # Build both nose splines outward from the LE. Endpoint tangent
            # scaling otherwise distorts the lower apex; Wire orients closure.
            Edge.make_spline(
                [point(xi, -1) for xi in nose],
                tangents=[tuple(-v for v in leading_tangent), nose_join_tangent(-1, 1)],
            ),
        ]
    )


# Annular primary bodies are extruded profiles, not capped or thickened shells.
duct = Pos(0, 0, ductInletZ) * extrude(Circle(ductOuterDiameter / 2) - Circle(bore_radius), amount=duct_length)
flange = Pos(0, 0, flangeStartZ) * extrude(
    Circle(flangeOuterDiameter / 2) - Circle(bore_radius), amount=flange_thickness
)
hub = Pos(0, 0, rowFrontZ) * Cylinder(
    localHubDiameter / 2,
    row_length,
    align=(Align.CENTER, Align.CENTER, Align.MIN),
)

# Loft primary nozzle bodies through regenerated cylindrical sections. End caps
# lie wholly inside the positive overlaps and disappear in the stationary union.
radial_intervals = [
    (root_attachment_radius, sectionRootRadius, 2),
    (sectionRootRadius, sectionMidRadius, 7),
    (sectionMidRadius, sectionTipRadius, 7),
    (sectionTipRadius, outer_attachment_radius, 4),
]
vane_faces = []
first_wire = None
last_wire = None
for radial_start, radial_end, station_count in radial_intervals:
    wires = [
        section(radial_start + (radial_end - radial_start) * i / (station_count - 1)) for i in range(station_count)
    ]
    vane_faces.extend(Shell.make_loft(wires, ruled=False).faces())
    if first_wire is None:
        first_wire = wires[0]
    last_wire = wires[-1]
vane_faces.extend([Face.make_surface(first_wire), Face.make_surface(last_wire)])
vane = Solid(Shell(vane_faces))
assert vane.is_valid, "Cylindrical-section vane must form a valid closed solid"

# These nine bodies are the primary nozzle row, with no subsidiary details.
nozzles = [Rot(0, 0, i * pitch_degrees) * vane for i in range(int(nozzleCount))]
datum = duct.fuse(flange, hub, *nozzles).clean()
assert datum.is_valid, "Stationary blockout must be valid"
assert len(datum.solids()) == 1, "Hub, vanes, and casing must be connected"
