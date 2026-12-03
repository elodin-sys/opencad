"""Passed stepped-cylinder stock in the unchanged assembly frame, in mm."""

from build123d import Align, Cylinder, Pos
from params import (
    flangeOuterDiameter,
    flangeRearZ,
    tubeFrontZ,
    tubeInnerDiameter,
    tubeOuterDiameter,
    tubeRearZ,
)

assert 0.0 < tubeInnerDiameter < tubeOuterDiameter, "infeasible: tube diameters must be positive and ordered"
assert flangeOuterDiameter > tubeOuterDiameter, "infeasible: flange must extend beyond the tube envelope"
assert tubeFrontZ < flangeRearZ < tubeRearZ, "infeasible: flange must lie at the front of a positive-length tube"

# Rebuild the passed blockout from parameters; the bores and flow sectors belong
# to feature modules. Both filled cylinders overlap throughout the flange.
tubeEnvelope = Pos(0.0, 0.0, tubeFrontZ) * Cylinder(
    radius=tubeOuterDiameter / 2.0,
    height=tubeRearZ - tubeFrontZ,
    align=(Align.CENTER, Align.CENTER, Align.MIN),
)
flangeEnvelope = Pos(0.0, 0.0, tubeFrontZ) * Cylinder(
    radius=flangeOuterDiameter / 2.0,
    height=flangeRearZ - tubeFrontZ,
    align=(Align.CENTER, Align.CENTER, Align.MIN),
)
datum = tubeEnvelope + flangeEnvelope
