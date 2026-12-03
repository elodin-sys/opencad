"""Stationary inlet duct in the unchanged assembly frame; dimensions in mm/deg."""

from math import cos, radians, sin

from build123d import Align, Compound, Cylinder, Pos, Rot

boreDiameter = 106.0
tubeOuterDiameter = 114.0
tubeFrontZ = -60.0
flangeFrontZ = 30.0
matingZ = 35.0
flangeOuterDiameter = 130.0
boltHoleDiameter = 4.5
boltPitchDiameter = 122.0
boltCount = 4.0
boltStartAngle = 45.0
boltStepAngle = 360.0 / boltCount
tapDiameter = 2.0
tapZ = -30.0
tapCount = 2.0
tapStartAngle = 0.0
tapStepAngle = 360.0 / tapCount
tubeLength = matingZ - tubeFrontZ
flangeThickness = matingZ - flangeFrontZ
wallThickness = (tubeOuterDiameter - boreDiameter) / 2.0
flangeOuterLigament = (flangeOuterDiameter - boltPitchDiameter - boltHoleDiameter) / 2.0
rotorTipRadius = 50.0
nominalTipGap = boreDiameter / 2.0 - rotorTipRadius

assert 0.0 < boreDiameter < tubeOuterDiameter < flangeOuterDiameter, (
    "infeasible: positive bore, tube wall and flange extension are required"
)
assert tubeFrontZ < flangeFrontZ < matingZ, "infeasible: flange must occupy the downstream end of the tube"
assert boltCount > 0.0 and boltCount.is_integer(), "infeasible: bolt count must be a positive integer"
assert tapCount > 0.0 and tapCount.is_integer(), "infeasible: tap count must be a positive integer"
assert boltHoleDiameter > 0.0 and tapDiameter > 0.0, "infeasible: hole diameters must be positive"
assert flangeOuterLigament > 0.0, "infeasible: bolt holes break out of flange"
assert boltPitchDiameter - boltHoleDiameter > tubeOuterDiameter, (
    "infeasible: bolt holes must remain outside the tube wall"
)
assert tubeFrontZ < tapZ - tapDiameter / 2.0, "infeasible: taps must remain downstream of the inlet rim"
assert tapZ + tapDiameter / 2.0 < flangeFrontZ, "infeasible: taps must remain upstream of the flange"
assert rotorTipRadius > 0.0 and nominalTipGap > 0.0, "infeasible: rotor reference must fit inside the unobstructed bore"

axialAlignment = (Align.CENTER, Align.CENTER, Align.MIN)
cutOverrun = 0.03

# Primary stock checkpoint: positive-volume overlap forms one integral body.
tubeStock = Pos(0.0, 0.0, tubeFrontZ) * Cylinder(tubeOuterDiameter / 2.0, tubeLength, align=axialAlignment)
flangeStock = Pos(0.0, 0.0, flangeFrontZ) * Cylinder(flangeOuterDiameter / 2.0, flangeThickness, align=axialAlignment)
datumStock = tubeStock + flangeStock

# One continuous air bore; the inlet is an annular rim, never a closing disc.
boreTool = Pos(0.0, 0.0, tubeFrontZ - cutOverrun) * Cylinder(
    boreDiameter / 2.0, tubeLength + 2.0 * cutOverrun, align=axialAlignment
)
boredDuct = datumStock - boreTool

# Four axial M4 clearance holes. Theta is measured from +x toward +y.
boltTools = []
for boltIndex in range(int(boltCount)):
    boltAngle = radians(boltStartAngle + boltIndex * boltStepAngle)
    boltTools.append(
        Pos(
            boltPitchDiameter / 2.0 * cos(boltAngle),
            boltPitchDiameter / 2.0 * sin(boltAngle),
            flangeFrontZ - cutOverrun,
        )
        * Cylinder(
            boltHoleDiameter / 2.0,
            flangeThickness + 2.0 * cutOverrun,
            align=axialAlignment,
        )
    )
drilledFlange = boredDuct - Compound(boltTools)

# Each radial cutter reaches slightly inside the curved bore, through one wall.
# No physical plugs, tap fittings, rotor or purchased fasteners are modelled.
tapCentreRadius = (boreDiameter + tubeOuterDiameter) / 4.0
tapTools = []
for tapIndex in range(int(tapCount)):
    tapAngle = tapStartAngle + tapIndex * tapStepAngle
    tapTools.append(
        Pos(
            tapCentreRadius * cos(radians(tapAngle)),
            tapCentreRadius * sin(radians(tapAngle)),
            tapZ,
        )
        * Rot(0.0, 0.0, tapAngle)
        * Rot(0.0, 90.0, 0.0)
        * Cylinder(tapDiameter / 2.0, wallThickness + 2.0 * cutOverrun)
    )
result = drilledFlange - Compound(tapTools)
result.label = "inletDuct"

assert result.is_valid, "kernel: duct must be a valid solid"
assert len(result.solids()) == 1, "kernel: tube and flange must form one solid"
