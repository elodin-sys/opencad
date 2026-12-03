"""Opposed flush pressure ports through the downstream tube wall."""

from math import sqrt

from build123d import Align, Compound, Cylinder, Pos, Rot
from params import (
    rearSupportZ,
    tapCount,
    tapDiameter,
    tapPhase,
    tapStep,
    tapZ,
    tubeFrontZ,
    tubeInnerDiameter,
    tubeOuterDiameter,
    tubeRearZ,
    tubeWall,
)


def apply(body):
    """Subtract one compound of short radial cutters, leaving the bore untouched."""
    overrun = 0.02
    bore_radius = tubeInnerDiameter / 2.0
    outer_radius = tubeOuterDiameter / 2.0
    tap_radius = tapDiameter / 2.0

    assert 0.0 < bore_radius < outer_radius, "infeasible: tube radii must be positive and ordered"
    assert tubeWall > 0.0, "infeasible: tube wall must be positive"
    assert 0.0 < tap_radius < bore_radius, "infeasible: tap radius must be positive and smaller than the bore"
    assert tapCount > 0.0 and float(tapCount).is_integer(), "infeasible: tapCount must be a positive integer"
    assert 0.0 < tapStep <= 360.0 and (tapCount - 1.0) * tapStep < 360.0, (
        "infeasible: tap spacing must be positive and must not repeat a radial axis"
    )
    assert tubeFrontZ + 0.1 < tapZ - tap_radius and tapZ + tap_radius < tubeRearZ - 0.1, (
        "infeasible: pressure ports must stay clear of the tube ends"
    )
    assert tapZ + tap_radius < rearSupportZ - 0.1 < tubeRearZ, (
        "infeasible: pressure ports must remain upstream of the undisturbed rear support"
    )
    assert bore_radius - sqrt(bore_radius**2 - tap_radius**2) < overrun, (
        "infeasible: inner cutter overrun must clear the curved bore across the entire tap"
    )

    # Each cutter ends in air on both sides of its own wall patch. The inner
    # overrun clears the bore's curvature; no cutter traverses the central axis.
    cutters = [
        Rot(0.0, 0.0, tapPhase + i * tapStep)
        * Pos(bore_radius - overrun, 0.0, tapZ)
        * Rot(0.0, 90.0, 0.0)
        * Cylinder(
            tap_radius,
            outer_radius - bore_radius + 2.0 * overrun,
            align=(Align.CENTER, Align.CENTER, Align.MIN),
        )
        for i in range(int(tapCount))
    ]
    tool = Compound(cutters)
    return body - tool
