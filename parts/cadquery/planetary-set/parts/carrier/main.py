import cadquery as cq

carrierDiameter = 88.0
carrierThickness = 5.0
centreHoleDiameter = 10.0
planetHoleDiameter = 8.0
planetOrbitRadius = 36.0
planetHoleCount = 3
planetHoleStartAngle = 0.0

assert carrierThickness > 0 and carrierDiameter > 0, "Disc dimensions must be positive"
assert min(centreHoleDiameter, planetHoleDiameter) > 0, "Bores must have positive diameters"
assert planetHoleCount >= 1 and int(planetHoleCount) == planetHoleCount, "Hole count must be a positive integer"
assert planetOrbitRadius + planetHoleDiameter / 2 < carrierDiameter / 2, "Planet bores must leave a rim land"
assert planetOrbitRadius > (centreHoleDiameter + planetHoleDiameter) / 2, "Planet bores must clear the centre bore"
if planetHoleCount > 1:
    import math

    assert 2 * planetOrbitRadius * math.sin(math.pi / planetHoleCount) > planetHoleDiameter, (
        "Planet bores must be separate"
    )

disc = cq.Workplane("XY").circle(carrierDiameter / 2).extrude(carrierThickness)
overrun = 0.02
drillDepth = carrierThickness + 2 * overrun
hubBored = disc.faces(">Z").workplane(offset=overrun).hole(centreHoleDiameter, depth=drillDepth)
planetPattern = (
    hubBored.faces(">Z")
    .workplane(offset=overrun)
    .polarArray(planetOrbitRadius, planetHoleStartAngle, 360.0, int(planetHoleCount))
)
result = planetPattern.hole(planetHoleDiameter, depth=drillDepth, clean=True)
