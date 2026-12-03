"""Axial shaft clearance and separate motor mounting bores through the web."""

from math import cos, pi, radians, sin

from build123d import Align, Compound, Cylinder, Pos
from params import (
    carrierOuterDiameter,
    carrierRearZ,
    motorMountHoleCount,
    motorMountHoleDiameter,
    motorMountPcd,
    motorMountPhase,
    shaftDiameter,
    shaftHoleDiameter,
    sleeveInnerDiameter,
    tubeFrontZ,
    webRearZ,
)


def apply(body):
    """Subtract one compound of overrun tools from the existing front web."""
    overrun = 0.02
    face_clearance = 0.1
    shaft_radius = shaftHoleDiameter / 2.0
    hole_radius = motorMountHoleDiameter / 2.0
    pitch_radius = motorMountPcd / 2.0
    sleeve_radius = sleeveInnerDiameter / 2.0
    carrier_radius = carrierOuterDiameter / 2.0

    assert tubeFrontZ < webRearZ, "infeasible: web must have positive axial thickness"
    assert webRearZ + overrun + face_clearance < carrierRearZ, (
        "infeasible: bore tools must stop clear of the carrier rear face"
    )
    assert 0.0 < shaftDiameter < shaftHoleDiameter, "infeasible: shaft must have positive bore clearance"
    assert 0.0 < sleeve_radius < carrier_radius, "infeasible: sleeve must retain a positive carrier wall"
    assert shaft_radius + face_clearance < sleeve_radius, (
        "infeasible: shaft tool must overrun into the sleeve cavity clear of its wall"
    )
    assert hole_radius > 0.0 and pitch_radius > 0.0, "infeasible: mounting diameter and PCD must be positive"
    assert motorMountHoleCount > 0.0 and float(motorMountHoleCount).is_integer(), (
        "infeasible: motorMountHoleCount must be a positive integer"
    )
    assert pitch_radius - hole_radius > shaft_radius, (
        "infeasible: mounting bores must retain positive ligaments to the shaft bore"
    )
    assert pitch_radius + hole_radius + face_clearance < sleeve_radius, (
        "infeasible: mounting tools must overrun into the sleeve cavity clear of its wall"
    )
    if motorMountHoleCount > 1.0:
        assert 2.0 * pitch_radius * sin(pi / motorMountHoleCount) > motorMountHoleDiameter, (
            "infeasible: adjacent mounting bores must retain positive ligaments"
        )

    # Derive depth and pitch from their primary parameters so independent edits
    # do not depend on the nominal derived literals in the shared foundation.
    front = tubeFrontZ - overrun
    depth = webRearZ - tubeFrontZ + 2.0 * overrun
    step = 360.0 / motorMountHoleCount
    tools = [Pos(0.0, 0.0, front) * Cylinder(shaft_radius, depth, align=(Align.CENTER, Align.CENTER, Align.MIN))]
    for i in range(int(motorMountHoleCount)):
        angle = radians(motorMountPhase + i * step)
        tools.append(
            Pos(pitch_radius * cos(angle), pitch_radius * sin(angle), front)
            * Cylinder(hole_radius, depth, align=(Align.CENTER, Align.CENTER, Align.MIN))
        )

    return body - Compound(tools)
