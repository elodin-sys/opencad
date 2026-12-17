"""disc-shaft-rotor-shaft: plain solid D20 x 800 steel shaft on the +z axis."""

from build123d import Align, Cylinder

shaftDiameter = 20.0
shaftLength = 800.0

discSeatStart = 395.0
discSeatEnd = 405.0

assert shaftDiameter > 0, "infeasible: shaftDiameter must be positive"
assert discSeatEnd > discSeatStart, "infeasible: disc seat must have positive width"
assert shaftLength > discSeatEnd, "infeasible: shaftLength must extend past the disc seat end (z = 405)"

shaftBody = Cylinder(
    shaftDiameter / 2,
    shaftLength,
    align=(Align.CENTER, Align.CENTER, Align.MIN),
)

result = shaftBody
