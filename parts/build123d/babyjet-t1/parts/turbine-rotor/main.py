"""Candidate A turbine rotor; millimetres/degrees in the specified own frame."""

import math
from math import asinh, cos, degrees, pi, radians, sin, sqrt

from build123d import Align, Cylinder, Edge, Face, Pos, Rot, Shell, Solid, Wire

rotorDiameter = 100.0
hubDiameter = 40.0
hubLength = 32.0
shaftBoreDiameter = 6.0
bladeCount = 10.0
bladePitch = 360.0 / bladeCount
sectionHubRadius = 20.0
sectionMidRadius = 35.0
sectionTipRadius = rotorDiameter / 2.0
coreSpan = sectionTipRadius - sectionHubRadius
axialChord = 30.0
leadingEdgeZ = 1.0
trailingEdgeZ = leadingEdgeZ + axialChord
leadingEdgeRadius = 1.1
maxThickness = 2.0 * leadingEdgeRadius
trailingEdgeThickness = 0.8
rootOverlap = 0.5
rootInnerRadius = sectionHubRadius - rootOverlap
leadingEdgeClock = 0.0
leanAngle = 0.0
hubM0 = 0.145292477100192
hubM1 = -0.20655815918808229
midM0 = 0.286314572745407
midM1 = -0.39148941149286026
tipM0 = 0.55094816793897994
tipM1 = -0.83689481181461522
casingBoreDiameter = 106.0
casingOuterDiameter = 114.0
nominalTipGap = (casingBoreDiameter - rotorDiameter) / 2.0
shaftStartZ = 14.0
shaftEndZ = 54.0
shaftLength = shaftEndZ - shaftStartZ
shaftEngagement = min(hubLength, shaftEndZ) - max(0.0, shaftStartZ)
adapterSleeveDiameter = 20.0
adapterFlangeDiameter = 34.0
hubMetalInlet = math.degrees(math.atan(hubM0))
hubMetalExit = math.degrees(math.atan(hubM1))
hubStagger = math.degrees(math.atan((hubM0 + hubM1) / 2.0))
hubTrueChord = axialChord * math.sqrt(1.0 + ((hubM0 + hubM1) / 2.0) ** 2)
midMetalInlet = math.degrees(math.atan(midM0))
midMetalExit = math.degrees(math.atan(midM1))
midStagger = math.degrees(math.atan((midM0 + midM1) / 2.0))
midTrueChord = axialChord * math.sqrt(1.0 + ((midM0 + midM1) / 2.0) ** 2)
tipMetalInlet = math.degrees(math.atan(tipM0))
tipMetalExit = math.degrees(math.atan(tipM1))
tipStagger = math.degrees(math.atan((tipM0 + tipM1) / 2.0))
tipTrueChord = axialChord * math.sqrt(1.0 + ((tipM0 + tipM1) / 2.0) ** 2)

assert 0.0 < shaftBoreDiameter < hubDiameter, "infeasible hub/bore diameters"
assert hubLength > 0.0, "infeasible hub length"
assert 0.0 < rootOverlap < sectionHubRadius, "positive internal overlap required"
assert rootInnerRadius < hubDiameter / 2.0, "root must penetrate the hub"
assert sectionHubRadius < sectionMidRadius < sectionTipRadius, "unordered stations"
assert 0.0 < trailingEdgeThickness < maxThickness, "infeasible thickness taper"
assert 0.0 < leadingEdgeRadius < axialChord / 4.0, "infeasible nose radius"
assert 0.0 < leadingEdgeZ < trailingEdgeZ < hubLength, "infeasible chord envelope"
assert bladeCount >= 2.0 and bladeCount.is_integer(), "integer blade count required"
assert 0.0 < shaftStartZ < hubLength < shaftEndZ, "infeasible shaft engagement"
assert shaftBoreDiameter < adapterSleeveDiameter < hubDiameter, "sleeve reservation"
assert shaftBoreDiameter < adapterFlangeDiameter < hubDiameter, "flange reservation"
assert rotorDiameter < casingBoreDiameter < casingOuterDiameter, "casing clearance"
assert abs(leanAngle) < 1.0e-12, "nonzero lean requires assembly review"

# These are interface reservations and an interior datum, not extra bodies.
connectionReservations = {
    "adapterSleeveDiameter": adapterSleeveDiameter,
    "adapterFlangeDiameter": adapterFlangeDiameter,
    "shaftEngagement": shaftEngagement,
}
joints = {"rotorOnShaft": {"origin": (0.0, 0.0, shaftStartZ), "axis": (0, 0, 1)}}

hub = Cylinder(hubDiameter / 2.0, hubLength, align=(Align.CENTER, Align.CENTER, Align.MIN))
bore_tool = Pos(0.0, 0.0, -0.02) * Cylinder(
    shaftBoreDiameter / 2.0,
    hubLength + 0.04,
    align=(Align.CENTER, Align.CENTER, Align.MIN),
)
datum = hub - bore_tool
assert datum.is_valid, "invalid datum body"
assert len(datum.solids()) == 1, "datum must be one solid"


def section_parameters(radius):
    """Linear Candidate A parameters; root and sacrificial tip hold endpoints."""
    anchors = (
        (sectionHubRadius, hubM0, hubM1),
        (sectionMidRadius, midM0, midM1),
        (sectionTipRadius, tipM0, tipM1),
    )
    for pair_index in range(len(anchors) - 1):
        low, high = anchors[pair_index], anchors[pair_index + 1]
        if radius <= high[0]:
            fraction = max(0.0, (radius - low[0]) / (high[0] - low[0]))
            m0 = low[1] + fraction * (high[1] - low[1])
            m1 = low[2] + fraction * (high[2] - low[2])
            return m0, m1, axialChord, maxThickness, leadingEdgeRadius, trailingEdgeThickness
    return tipM0, tipM1, axialChord, maxThickness, leadingEdgeRadius, trailingEdgeThickness


def arc_primitive(slope):
    return (slope * sqrt(1.0 + slope * slope) + asinh(slope)) / 2.0


def camber_arclength(x, m0, m1, chord):
    gradient = (m1 - m0) / chord
    if abs(gradient) < 1.0e-12:
        return x * sqrt(1.0 + m0 * m0)
    return (arc_primitive(m0 + gradient * x) - arc_primitive(m0)) / gradient


def axial_at_arclength(s, m0, m1, chord):
    """Invert the exact quadratic-camber arclength with Newton iteration."""
    length = camber_arclength(chord, m0, m1, chord)
    x = chord * s / length
    for _ in range(9):
        slope = m0 + (m1 - m0) * x / chord
        x -= (camber_arclength(x, m0, m1, chord) - s) / sqrt(1.0 + slope * slope)
    return x


def wrapped_offset(radius, s, normal_offset):
    """Normal offset in (z,s_theta), then the specified cylindrical wrap."""
    m0, m1, chord, _, _, _ = section_parameters(radius)
    x = axial_at_arclength(s, m0, m1, chord)
    slope = m0 + (m1 - m0) * x / chord
    normal_scale = normal_offset / sqrt(1.0 + slope * slope)
    z = leadingEdgeZ + x - slope * normal_scale
    s_theta = m0 * x + (m1 - m0) * x * x / (2.0 * chord) + normal_scale
    theta_deg = degrees(s_theta / radius) + leadingEdgeClock
    angle = radians(theta_deg)
    assert -1.0e-7 <= z <= hubLength + 1.0e-7, "blade skin leaves axial envelope"
    return (radius * cos(angle), radius * sin(angle), z)


def section_wire(radius):
    """Five matching spline edges; never blend the nose/taper slope break."""
    m0, m1, chord, full_max, nose_radius, te_thickness = section_parameters(radius)
    length = camber_arclength(chord, m0, m1, chord)
    nose_steps = 24
    taper_steps = 40
    edge_steps = 8
    nose_parameters = [i / nose_steps for i in range(nose_steps + 1)]
    taper_parameters = [i / taper_steps for i in range(taper_steps + 1)]
    edge_parameters = [i / edge_steps for i in range(edge_steps + 1)]
    sides = {}
    for side in (1.0, -1.0):
        nose = []
        taper = []
        for u in nose_parameters:
            angle = pi * u / 2.0
            s = nose_radius * (1.0 - cos(angle))
            nose.append(wrapped_offset(radius, s, side * nose_radius * sin(angle)))
        for u in taper_parameters:
            s = nose_radius + (length - nose_radius) * u
            half_thickness = (full_max + (te_thickness - full_max) * u) / 2.0
            taper.append(wrapped_offset(radius, s, side * half_thickness))
        sides[side] = (nose, taper)
    te_points = [wrapped_offset(radius, length, te_thickness * (0.5 - u)) for u in edge_parameters]
    curves = (
        (sides[1.0][0], nose_parameters),
        (sides[1.0][1], taper_parameters),
        (te_points, edge_parameters),
        (list(reversed(sides[-1.0][1])), taper_parameters),
        (list(reversed(sides[-1.0][0])), nose_parameters),
    )
    return Wire([Edge.make_spline(points, parameters=params) for points, params in curves])


# Split the radial skin at each interpolation derivative break. Matching profile
# edges keep the leading-edge, nose/taper, and trailing-edge correspondences.
tip_overrun = 0.10
radial_bands = (
    (rootInnerRadius, sectionHubRadius, 2),
    (sectionHubRadius, sectionMidRadius, 6),
    (sectionMidRadius, sectionTipRadius, 6),
    (sectionTipRadius, sectionTipRadius + tip_overrun, 2),
)
skin_faces = []
end_wires = []
for inner, outer, intervals in radial_bands:
    wires = [section_wire(inner + (outer - inner) * i / intervals) for i in range(intervals + 1)]
    skin_faces.extend(Shell.make_loft(wires, ruled=False).faces())
    end_wires.append((wires[0], wires[-1]))

# These nonplanar caps are sacrificial: the inner one is buried in the hub,
# and the outer one is removed by the exact cylindrical tip trim.
root_cap = Face.make_surface(end_wires[0][0])
outer_cap = Face.make_surface(end_wires[-1][1])
raw_blade = Solid(Shell([*skin_faces, root_cap, outer_cap]))
assert raw_blade.is_valid and raw_blade.volume > 0.0, "invalid wrapped blade shell"
tip_tool = Pos(0.0, 0.0, -0.02) * Cylinder(
    rotorDiameter / 2.0,
    hubLength + 0.04,
    align=(Align.CENTER, Align.CENTER, Align.MIN),
)
blade = raw_blade & tip_tool
assert blade.is_valid and len(blade.solids()) == 1, "invalid trimmed blade"
assert (blade & hub).volume > 0.1, "positive blade/hub overlap required"

blades = [Rot(0.0, 0.0, k * bladePitch) * blade for k in range(int(bladeCount))]
result = datum.fuse(*blades)
assert result.is_valid, "invalid fused rotor"
assert len(result.solids()) == 1, "rotor must be one connected solid"
assert result.bounding_box().min.Z >= -1.0e-5, "rotor extends upstream of datum A"
assert result.bounding_box().max.Z <= hubLength + 1.0e-5, "rotor exceeds hub rear"
