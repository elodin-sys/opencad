from build123d import Cylinder

discThickness = 10.0
discOuterDiameter = 280.0
discBoreDiameter = 20.0

assert discThickness > 0, "infeasible: discThickness must be positive"
assert discOuterDiameter > 0, "infeasible: discOuterDiameter must be positive"
assert discBoreDiameter > 0, "infeasible: discBoreDiameter must be positive"
assert discBoreDiameter < discOuterDiameter, "infeasible: discBoreDiameter must be smaller than discOuterDiameter"

boreOverrun = 0.05

annulus = Cylinder(discOuterDiameter / 2, discThickness)
bore = Cylinder(discBoreDiameter / 2, discThickness + 2 * boreOverrun)

result = annulus - bore
