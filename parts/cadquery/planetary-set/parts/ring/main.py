import cadquery as cq

# isort: split
import math

faceWidth = 10.0
outerRadius = 58.0
toothCount = 48
gearModule = 2.0
pressureAngle = 20.0
profileShift = 0.0
pitchRadius = gearModule * toothCount / 2
tipRadius = pitchRadius - gearModule
rootRadius = pitchRadius + 1.25 * gearModule
baseRadius = pitchRadius * math.cos(math.radians(pressureAngle))
spaceWidening = 0.05
toothThickness = gearModule * (math.pi / 2 - 2 * profileShift * math.tan(math.radians(pressureAngle))) - spaceWidening
spaceWidth = math.pi * gearModule - toothThickness
pitchAngle = 360.0 / toothCount
toothPhase = 0.0
flankPoints = 14

assert faceWidth > 0, "infeasible: face width must be positive"
assert 0 < baseRadius < tipRadius < pitchRadius < rootRadius < outerRadius, (
    "infeasible: the ring requires an involute bore and material behind the roots"
)
assert toothThickness > 0 and spaceWidth > 0, "infeasible: invalid pitch widths"
assert flankPoints >= 4, "infeasible: cubic flanks require four or more samples"

annulus = cq.Workplane("XY").circle(outerRadius).circle(tipRadius).extrude(faceWidth)


def involute(roll):
    return roll - math.atan(roll)


pitchRoll = math.tan(math.radians(pressureAngle))
outerRoll = math.sqrt((rootRadius / baseRadius) ** 2 - 1)
baseHalfAngle = spaceWidth / (2 * pitchRadius) + involute(pitchRoll)
assert 0 < baseHalfAngle - involute(outerRoll) < baseHalfAngle < math.radians(pitchAngle / 2), (
    "infeasible: adjacent cutter profiles overlap or the root land disappears"
)


def flank_point(sample):
    roll = outerRoll * sample / (flankPoints - 1)
    radius = baseRadius * math.sqrt(1 + roll**2)
    angle = baseHalfAngle - involute(roll)
    return radius * math.cos(angle), radius * math.sin(angle)


upperFlank = [flank_point(sample) for sample in range(flankPoints)]
lowerFlank = [(radial, -transverse) for radial, transverse in upperFlank]
overrun = 0.02
spaceTool = (
    cq.Workplane("XY", origin=(0, 0, -overrun))
    .spline(lowerFlank)
    .threePointArc((rootRadius, 0), upperFlank[-1])
    .spline(upperFlank[-2::-1], includeCurrent=True)
    .close()
    .extrude(faceWidth + 2 * overrun)
    .val()
)
cutters = cq.Compound.makeCompound(
    [spaceTool.rotate((0, 0, 0), (0, 0, 1), toothPhase + (index + 0.5) * pitchAngle) for index in range(toothCount)]
)
result = annulus.cut(cutters, clean=True)
