"""BabyJet integral six-blade rotor, millimetres and degrees.

The origin is the nominal row front on the rotation axis; +z is downstream.
This is CAD geometry for the proposed machined POM part, not a spin release.
"""

import math

from build123d import Align, Compound, Cylinder, Plane, Pos, Rectangle, Rot, extrude

hubDiameter = 40.0
hubFrontZ = -5.0
hubRearZ = 25.0
bladeCount = 6.0
bladeChord = 24.0
bladeThickness = 4.0
bladePitch = -45.0
bladeCenterZ = 10.0
bladeRootCoordinate = 16.0
bladeTipCoordinate = 51.0
bladeStartAngle = 0.0
tipDiameter = 100.0
sleevePocketDiameter = 20.5
sleevePocketFrontZ = 5.0
flangePocketDiameter = 34.5
flangeShoulderZ = 22.0
attachmentHoleDiameter = 3.5
attachmentPcd = 28.0
attachmentCount = 3.0
attachmentStartAngle = 0.0

hubLength = hubRearZ - hubFrontZ
bladeRadialSpan = bladeTipCoordinate - bladeRootCoordinate
bladeSpacing = 360.0 / bladeCount
attachmentSpacing = 360.0 / attachmentCount
bladeAxialProjection = bladeChord * abs(math.cos(math.radians(bladePitch))) + bladeThickness * abs(
    math.sin(math.radians(bladePitch))
)
bladeFrontZ = bladeCenterZ - bladeAxialProjection / 2.0
bladeRearZ = bladeCenterZ + bladeAxialProjection / 2.0
rootCornerRadius = math.sqrt(
    bladeRootCoordinate**2
    + (
        (
            bladeChord * abs(math.sin(math.radians(bladePitch)))
            + bladeThickness * abs(math.cos(math.radians(bladePitch)))
        )
        / 2.0
    )
    ** 2
)

assert hubDiameter > 0.0 and hubLength > 0.0, "infeasible: hub must have positive size"
assert bladeCount >= 2.0 and bladeCount == int(bladeCount), "infeasible: bladeCount must be an integer of at least two"
assert attachmentCount >= 1.0 and attachmentCount == int(attachmentCount), (
    "infeasible: attachmentCount must be a positive integer"
)
assert 3.5 <= bladeThickness < bladeChord, "infeasible: blade true thickness must be at least 3.5 mm and below chord"
assert -90.0 < bladePitch < 0.0, "infeasible: blades require negative signed pitch"
assert 0.0 < bladeRootCoordinate < hubDiameter / 2.0 < tipDiameter / 2.0, (
    "infeasible: radial stations must allow hub overlap and exposed blades"
)
assert bladeTipCoordinate > tipDiameter / 2.0 and bladeRadialSpan > 0.0, (
    "infeasible: seed must extend beyond the final cylindrical tip trim"
)
assert hubFrontZ < bladeFrontZ < bladeRearZ < flangeShoulderZ < hubRearZ, (
    "infeasible: blades must fit axially ahead of the flange shoulder"
)
assert rootCornerRadius < hubDiameter / 2.0, "infeasible: all inner blade corners require positive hub overlap"
bladeTangentialHalfSpan = (
    bladeChord * abs(math.sin(math.radians(bladePitch))) + bladeThickness * abs(math.cos(math.radians(bladePitch)))
) / 2.0
assert bladeTangentialHalfSpan < hubDiameter / 2.0 * math.sin(math.radians(bladeSpacing / 2.0)), (
    "infeasible: blade tangential span closes the interblade gap at the hub"
)
assert hubFrontZ < sleevePocketFrontZ < flangeShoulderZ, (
    "infeasible: sleeve floor and flange shoulder must leave a front web"
)
assert 0.0 < sleevePocketDiameter < flangePocketDiameter < hubDiameter, (
    "infeasible: pockets must be nested inside the hub"
)
assert attachmentHoleDiameter > 0.0, "infeasible: attachment holes need positive diameter"
assert sleevePocketDiameter + attachmentHoleDiameter < attachmentPcd, (
    "infeasible: attachment bores must clear the sleeve pocket"
)
assert attachmentPcd + attachmentHoleDiameter < flangePocketDiameter, (
    "infeasible: attachment bores must open within the flange pocket"
)

# Datum body: the physical hub front is z=-5, distinct from the row origin.
hub = Pos(0.0, 0.0, hubFrontZ) * Cylinder(
    hubDiameter / 2.0,
    hubLength,
    align=(Align.CENTER, Align.CENTER, Align.MIN),
)
# Local sketch x is the true-normal thickness direction; local y is chord.
# At theta=0 these are (0,+cos(pitch),-sin(pitch)) and
# (0,+sin(pitch),+cos(pitch)); the plane normal is the radial +x axis.
bladePlane = Plane(
    origin=(bladeRootCoordinate, 0.0, bladeCenterZ),
    x_dir=(0.0, math.cos(math.radians(bladePitch)), -math.sin(math.radians(bladePitch))),
    z_dir=(1.0, 0.0, 0.0),
)
bladeSection = bladePlane * Rectangle(bladeThickness, bladeChord)
seedBlade = extrude(bladeSection, amount=bladeRadialSpan)
rotor = hub
for bladeIndex in range(int(bladeCount)):
    bladeAngle = bladeStartAngle + bladeIndex * bladeSpacing
    rotor = rotor + Rot(0.0, 0.0, bladeAngle) * seedBlade

# The generous end overrun avoids coincident axial trim faces.
toolOverrun = 0.02
tipLimit = Pos(0.0, 0.0, hubFrontZ - toolOverrun) * Cylinder(
    tipDiameter / 2.0,
    hubLength + 2.0 * toolOverrun,
    align=(Align.CENTER, Align.CENTER, Align.MIN),
)
rotor = rotor & tipLimit

# Preserve the blind sleeve floor and flange shoulder exactly. The sleeve
# continues 0.02 mm into the flange cavity; the flange opens beyond the rear.
sleeveTool = Pos(0.0, 0.0, sleevePocketFrontZ) * Cylinder(
    sleevePocketDiameter / 2.0,
    flangeShoulderZ - sleevePocketFrontZ + toolOverrun,
    align=(Align.CENTER, Align.CENTER, Align.MIN),
)
flangeTool = Pos(0.0, 0.0, flangeShoulderZ) * Cylinder(
    flangePocketDiameter / 2.0,
    hubRearZ - flangeShoulderZ + toolOverrun,
    align=(Align.CENTER, Align.CENTER, Align.MIN),
)
cutters = [sleeveTool, flangeTool]
for attachmentIndex in range(int(attachmentCount)):
    attachmentAngle = math.radians(attachmentStartAngle + attachmentIndex * attachmentSpacing)
    attachmentTool = Pos(
        attachmentPcd / 2.0 * math.cos(attachmentAngle),
        attachmentPcd / 2.0 * math.sin(attachmentAngle),
        hubFrontZ - toolOverrun,
    ) * Cylinder(
        attachmentHoleDiameter / 2.0,
        flangeShoulderZ - hubFrontZ + 2.0 * toolOverrun,
        align=(Align.CENTER, Align.CENTER, Align.MIN),
    )
    cutters.append(attachmentTool)

# Only integral rotor material remains: no adapter, shaft, bearing or housing.
result = rotor - Compound(cutters)
assert result.is_valid, "kernel: rotor must be a valid B-rep"
assert len(result.solids()) == 1, "kernel: rotor must be one fused solid"
