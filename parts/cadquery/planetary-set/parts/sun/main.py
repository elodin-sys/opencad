import cadquery as cq

# isort: split
import math

teeth = 24
gearModule = 2.0
pressureAngle = 20.0
profileShift = 0.0
faceWidth = 10.0
toothThinning = 0.10
boreDiameter = 10.0
pitchRadius = gearModule * teeth / 2
tipRadius = pitchRadius + gearModule * (1 + profileShift)
rootRadius = pitchRadius - gearModule * (1.25 - profileShift)
baseRadius = pitchRadius * math.cos(math.radians(pressureAngle))
toothThickness = gearModule * (math.pi / 2 + 2 * profileShift * math.tan(math.radians(pressureAngle))) - toothThinning
flankPoints = 14

assert teeth >= 3 and teeth == int(teeth), "infeasible: integer tooth count required"
assert gearModule > 0 and faceWidth > 0, "infeasible: nonpositive module or face width"
assert 0 < pressureAngle < 90, "infeasible: pressure angle outside (0,90)"
assert 0 < boreDiameter < 2 * rootRadius, "infeasible: bore must fit inside root disk"
assert rootRadius < baseRadius < pitchRadius < tipRadius, "infeasible: radii unordered"
assert 12 <= flankPoints <= 16 and int(flankPoints) == flankPoints, "invalid flank count"

toothPitch = math.tau / teeth
pressureRad = math.radians(pressureAngle)
baseHalfAngle = toothThickness / (2 * pitchRadius) + math.tan(pressureRad) - pressureRad
tipRoll = math.sqrt((tipRadius / baseRadius) ** 2 - 1)
tipHalfAngle = baseHalfAngle - (tipRoll - math.atan(tipRoll))
assert 0 < tipHalfAngle < baseHalfAngle < toothPitch / 2, "infeasible: land or gap lost"


def polar(radius, angle):
    return (radius * math.cos(angle), radius * math.sin(angle))


def flank(centre, side):
    points = []
    for station in range(int(flankPoints)):
        roll = tipRoll * station / (flankPoints - 1)
        radius = baseRadius * math.hypot(1, roll)
        halfAngle = baseHalfAngle - (roll - math.atan(roll))
        points.append(polar(radius, centre + side * halfAngle))
    return points


profile = cq.Workplane("XY").moveTo(*polar(rootRadius, -baseHalfAngle))
for tooth in range(int(teeth)):
    centre = tooth * toothPitch
    rising = flank(centre, -1)
    falling = flank(centre, 1)[::-1]
    profile = (
        profile.lineTo(*rising[0])
        .spline(rising[1:], includeCurrent=True)
        .threePointArc(polar(tipRadius, centre), falling[0])
        .spline(falling[1:], includeCurrent=True)
        .lineTo(*polar(rootRadius, centre + baseHalfAngle))
        .threePointArc(
            polar(rootRadius, centre + toothPitch / 2),
            polar(rootRadius, centre + toothPitch - baseHalfAngle),
        )
    )

gearBlank = profile.close().extrude(faceWidth)
result = gearBlank.faces(">Z").workplane().hole(boreDiameter)
