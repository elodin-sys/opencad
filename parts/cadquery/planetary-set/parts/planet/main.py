import cadquery as cq

# isort: split
import math

gearModule = 2.0
toothCount = 12
pressureAngle = 20.0
profileShift = 0.0
faceWidth = 10.0
toothThinning = 0.1
boreDiameter = 8.0
toothPhase = 0.0
flankPoints = 14
toothPitchAngle = 360.0 / toothCount
pitchRadius = gearModule * toothCount / 2
tipRadius = pitchRadius + gearModule * (1 + profileShift)
rootRadius = pitchRadius - gearModule * (1.25 - profileShift)
baseRadius = pitchRadius * math.cos(math.radians(pressureAngle))
pitchToothThickness = (
    gearModule * (math.pi / 2 + 2 * profileShift * math.tan(math.radians(pressureAngle))) - toothThinning
)

assert faceWidth > 0, "infeasible: face width must be positive"
assert gearModule > 0, "infeasible: gear module must be positive"
assert 0 < boreDiameter / 2 < rootRadius, "infeasible: bore must leave a hub"

assert toothCount >= 3 and int(toothCount) == toothCount, "infeasible: invalid tooth count"
assert 12 <= flankPoints <= 16 and int(flankPoints) == flankPoints, "infeasible: invalid flank samples"
assert 0 < pressureAngle < 90, "infeasible: invalid pressure angle"
assert rootRadius < baseRadius < pitchRadius < tipRadius, "infeasible: radii out of order"

pressure = math.radians(pressureAngle)
angularPitch = math.radians(toothPitchAngle)
baseHalfAngle = pitchToothThickness / (2 * pitchRadius) + math.tan(pressure) - pressure
tipRoll = math.sqrt((tipRadius / baseRadius) ** 2 - 1)
tipHalfAngle = baseHalfAngle - (tipRoll - math.atan(tipRoll))
assert 0 < tipHalfAngle < baseHalfAngle < angularPitch / 2, "infeasible: closed tip or root space"


def polar(radius, angle):
    return radius * math.cos(angle), radius * math.sin(angle)


def flank_point(center_angle, side, index):
    roll = tipRoll * index / (flankPoints - 1)
    radius = baseRadius * math.hypot(1, roll)
    half_angle = baseHalfAngle - (roll - math.atan(roll))
    return polar(radius, center_angle + side * half_angle)


phase = math.radians(toothPhase)
profile = cq.Workplane("XY").moveTo(*polar(rootRadius, phase - baseHalfAngle))
for tooth in range(int(toothCount)):
    center = phase + tooth * angularPitch
    lower = [flank_point(center, -1, index) for index in range(int(flankPoints))]
    upper = [flank_point(center, 1, index) for index in reversed(range(int(flankPoints)))]
    profile = (
        profile.lineTo(*lower[0])
        .spline(lower[1:], includeCurrent=True)
        .threePointArc(polar(tipRadius, center), upper[0])
        .spline(upper[1:], includeCurrent=True)
        .lineTo(*polar(rootRadius, center + baseHalfAngle))
        .threePointArc(
            polar(rootRadius, center + angularPitch / 2),
            polar(rootRadius, center + angularPitch - baseHalfAngle),
        )
    )

gear = profile.close().extrude(faceWidth)
result = gear.faces(">Z").workplane().hole(boreDiameter)
