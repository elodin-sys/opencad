"""FAN-01 rest assembly in the supplied rig frame, millimetres; flow is along +y."""

from pathlib import Path

from build123d import Align, Box, Cone, Pos, Rot, import_step

# All four STEP files already express their joint frames in the datum duct frame.
here = Path(__file__).resolve().parent


def only_solid(shape):
    (solid,) = shape.solids()
    return solid


duct = only_solid(import_step(here / "inputs/duct.step"))
rotor = only_solid(import_step(here / "inputs/rotor.step"))
shaft = only_solid(import_step(here / "inputs/shaft.step"))
hubDisc = only_solid(import_step(here / "inputs/hubDisc.step"))

axisX = -400.0
axisZ = 1515.0
domainHalfWidth = 600.0
inletCapY = -1010.0
outletCapY = 364.0
chamberWallY0 = -259.0
chamberWallThickness = 100.0
chamberWallY1 = chamberWallY0 + chamberWallThickness


def box_between_caps(y0, y1):
    """Square cross-section common to the chamber, wall and discharge region."""
    side = 2 * domainHalfWidth
    corner = Pos(axisX - domainHalfWidth, y0, axisZ - domainHalfWidth)
    return corner * Box(side, y1 - y0, side, align=(Align.MIN, Align.MIN, Align.MIN))


# The cone follows the diffuser mid-wall, not its outer surface. Cutting the actual
# duct out of the slab defines the mating surface, including the flange at y0.
diffuserExitY = -136.0
midRadiusStart = 251.0
midRadiusExit = 276.0
midSlope = (midRadiusExit - midRadiusStart) / (diffuserExitY - chamberWallY0)


def mid_radius(y):
    return midRadiusStart + midSlope * (y - chamberWallY0)


cutOverrun = 0.05
cutStart = chamberWallY0 - cutOverrun
cutEnd = chamberWallY1 + cutOverrun
midCone = (
    Pos(axisX, cutStart, axisZ)
    * Rot(-90, 0, 0)
    * Cone(
        mid_radius(cutStart),
        mid_radius(cutEnd),
        cutEnd - cutStart,
        align=(Align.CENTER, Align.CENTER, Align.MIN),
    )
)
wallStock = box_between_caps(chamberWallY0, chamberWallY1)
chamberWall = only_solid((wallStock - duct) - midCone)

# Fluid is the connected complement, not the union of every empty pocket. Once a
# cut seals off a pocket (the flange groove), later removals cannot reconnect it.
seed = (-388.9, -902.7, 1526.3)
air = box_between_caps(inletCapY, outletCapY)
for obstacle in (chamberWall, duct, rotor, shaft, hubDisc):
    remainder = air - obstacle
    (air,) = (s for s in remainder.solids() if s.is_inside(seed))

result = [duct, rotor, shaft, hubDisc, chamberWall, air]
identity = [[1, 0, 0, 0], [0, 1, 0, 0], [0, 0, 1, 0], [0, 0, 0, 1]]
placements = {name: identity for name in ("duct", "rotor", "shaft", "hubDisc", "chamberWall", "air")}


def axial_joint(y):
    return {"origin": [axisX, y, axisZ], "axis": [0, 1, 0]}


rotorDatumY = -363.5
joints = {
    "rotorSpin": axial_joint(rotorDatumY),
    "shaftOnRotor": axial_joint(rotorDatumY),
    "hubDiscOnRotor": axial_joint(rotorDatumY),
    "chamberWallFixed": axial_joint(chamberWallY0),
    "airFixed": axial_joint(rotorDatumY),
}
