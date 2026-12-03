"""Fixed exit duct in assembly coordinates; provisional carrier and joint overlaps.

Units are millimetres and degrees. Purchased and rotating hardware, reporting
planes, retention hardware and flow seals are deliberately absent from this solid.
"""

from build123d import Align, Circle, Plane, Pos, Rectangle, Rot, extrude, mirror

ductBoreDiameter = 106.0
ductOuterDiameter = 114.0
ductFrontZ = 46.0
ductRearZ = 126.0
flangeOuterDiameter = 130.0
flangeRearZ = 50.0
supportCount = 4.0
supportClockDeg = 0.0
supportFrontZ = 50.0
supportRearZ = 70.0
supportTangentialThickness = 2.0
wallOverlap = 0.5
carrierOverlap = 0.5
carrierOuterDiameter = 40.0
carrierInnerDiameter = 36.0
loadMachineDiameter = 36.0
loadMachineLength = 50.0
loadMachineFrontZ = 54.0
shaftDiameter = 6.0
sleeveReservationDiameter = 20.0
adapterFlangeReservationDiameter = 34.0
stationS3Z = 40.0
stationS9Z = 116.0

ductLength = ductRearZ - ductFrontZ
flangeThickness = flangeRearZ - ductFrontZ
ductWallThickness = (ductOuterDiameter - ductBoreDiameter) / 2.0
supportChord = supportRearZ - supportFrontZ
supportClockStep = 360.0 / supportCount
supportNominalInnerRadius = carrierOuterDiameter / 2.0
supportNominalOuterRadius = ductBoreDiameter / 2.0
supportInnerExtent = supportNominalInnerRadius - carrierOverlap
supportOuterExtent = supportNominalOuterRadius + wallOverlap
carrierWallThickness = (carrierOuterDiameter - carrierInnerDiameter) / 2.0
loadMachineRearZ = loadMachineFrontZ + loadMachineLength
loadSeatLength = min(supportRearZ, loadMachineRearZ) - max(supportFrontZ, loadMachineFrontZ)

assert 0.0 < ductBoreDiameter < ductOuterDiameter < flangeOuterDiameter, (
    "infeasible: duct and flange must be nested open annuli"
)
assert ductFrontZ < flangeRearZ <= supportFrontZ < supportRearZ < ductRearZ, (
    "infeasible: flange, supports and open outlet must retain their axial order"
)
assert supportCount == 4.0, "infeasible: exactly four structural supports are required"
assert 0.0 < supportTangentialThickness < carrierInnerDiameter, (
    "infeasible: supports require positive thickness and separate flow windows"
)
assert 0.0 < carrierInnerDiameter < carrierOuterDiameter < ductBoreDiameter, (
    "infeasible: carrier must be an open annulus inside the duct bore"
)
assert 0.0 < wallOverlap < ductWallThickness, (
    "infeasible: wall overlap must attach the support without piercing the duct"
)
assert 0.0 < carrierOverlap < carrierWallThickness, (
    "infeasible: carrier overlap must attach the support without piercing its seat"
)
assert carrierInnerDiameter / 2.0 < supportInnerExtent < supportOuterExtent, (
    "infeasible: support radial extent must preserve the carrier bore"
)
assert supportOuterExtent**2 + (supportTangentialThickness / 2.0) ** 2 < (ductOuterDiameter / 2.0) ** 2, (
    "infeasible: support corners must remain inside the duct outside diameter"
)
assert 0.0 < shaftDiameter < sleeveReservationDiameter < adapterFlangeReservationDiameter < carrierInnerDiameter, (
    "infeasible: the separate rotating-interface reservations need an open corridor"
)
assert 0.0 < loadMachineDiameter <= carrierInnerDiameter, (
    "infeasible: the purchased load envelope must not interfere with the carrier"
)
assert loadMachineLength > 0.0 and loadSeatLength > 0.0, (
    "infeasible: purchased envelope must have positive length and seat engagement"
)
assert supportFrontZ <= loadMachineFrontZ < supportRearZ < loadMachineRearZ < stationS9Z < ductRearZ, (
    "infeasible: purchased envelope and S9 must retain their specified axial order"
)
assert stationS3Z < ductFrontZ, "infeasible: S3 must remain upstream of the part"

# Open XY annuli; the model origin stays at the virtual rotor-front datum z=0.
openDuctWall = Pos(0.0, 0.0, ductFrontZ) * extrude(
    Circle(ductOuterDiameter / 2.0) - Circle(ductBoreDiameter / 2.0),
    amount=ductLength,
)
downstreamSplitFlange = Pos(0.0, 0.0, ductFrontZ) * extrude(
    Circle(flangeOuterDiameter / 2.0) - Circle(ductBoreDiameter / 2.0),
    amount=flangeThickness,
)
result = openDuctWall + downstreamSplitFlange

# Four straight structural plates. Mirror the first two across the datum planes
# before applying the common clock, keeping exact opposed support geometry.
supportZero = Pos(supportInnerExtent, 0.0, supportFrontZ) * extrude(
    Rectangle(
        supportOuterExtent - supportInnerExtent,
        supportTangentialThickness,
        align=(Align.MIN, Align.CENTER),
    ),
    amount=supportChord,
)
supportQuarter = Rot(0.0, 0.0, supportClockStep) * supportZero
fourStructuralSupports = (
    supportZero,
    supportQuarter,
    mirror(supportZero, about=Plane.YZ),
    mirror(supportQuarter, about=Plane.XZ),
)
for support in fourStructuralSupports:
    result = result + Rot(0.0, 0.0, supportClockDeg) * support

# Provisional open locating seat, without an axial shoulder at loadMachineFrontZ.
# Nominal hardware contact is only the shared z54..70 portion of this bore.
# Both 0.5 mm attachment overlaps are unioned, not counted as extra material.
provisionalOpenCarrier = Pos(0.0, 0.0, supportFrontZ) * extrude(
    Circle(carrierOuterDiameter / 2.0) - Circle(carrierInnerDiameter / 2.0),
    amount=supportChord,
)
result = result + provisionalOpenCarrier

# OUT is the open annular rim; S3, S9 and hardware reservations add no material.
assert result.is_valid, "kernel: the fixed duct must be valid"
assert len(result.solids()) == 1, "kernel: the fixed duct must be one connected solid"
