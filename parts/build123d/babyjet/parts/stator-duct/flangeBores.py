"""Four axial flange fixing bores on the diagonal pitch-circle pattern."""

from math import cos, pi, radians, sin

from build123d import Align, Compound, Cylinder, Pos
from params import (
    flangeHoleCount,
    flangeHoleDiameter,
    flangeHolePcd,
    flangeHolePhase,
    flangeOuterDiameter,
    flangeRearZ,
    tubeFrontZ,
    tubeOuterDiameter,
)


def apply(body):
    """Cut all four through bores with one compound of tools overrun into air."""
    overrun = 0.02
    face_clearance = 0.1
    hole_radius = flangeHoleDiameter / 2.0
    pitch_radius = flangeHolePcd / 2.0
    edge_ligament = flangeOuterDiameter / 2.0 - pitch_radius - hole_radius
    tube_ligament = pitch_radius - hole_radius - tubeOuterDiameter / 2.0

    assert tubeFrontZ < flangeRearZ, "infeasible: flange must have positive axial thickness"
    assert 0.0 < tubeOuterDiameter < flangeOuterDiameter, (
        "infeasible: tube and flange diameters must be positive and ordered"
    )
    assert hole_radius > 0.0 and pitch_radius > 0.0, "infeasible: bore diameter and PCD must be positive"
    assert flangeHoleCount > 0.0 and float(flangeHoleCount).is_integer(), (
        "infeasible: flangeHoleCount must be a positive integer"
    )
    assert edge_ligament > face_clearance, "infeasible: flange bores must retain a positive outer edge ligament"
    assert tube_ligament > face_clearance, "infeasible: flange bores must retain a positive ligament to the tube"
    if flangeHoleCount > 1.0:
        assert 2.0 * pitch_radius * sin(pi / flangeHoleCount) > flangeHoleDiameter, (
            "infeasible: adjacent flange bores must retain positive ligaments"
        )

    # Derive depth and angular step from the primary parameters so independent
    # edits do not depend on the shared foundation's nominal derived literals.
    front = tubeFrontZ - overrun
    depth = flangeRearZ - tubeFrontZ + 2.0 * overrun
    step = 360.0 / flangeHoleCount
    tools = []
    for i in range(int(flangeHoleCount)):
        angle = radians(flangeHolePhase + i * step)
        tools.append(
            Pos(pitch_radius * cos(angle), pitch_radius * sin(angle), front)
            * Cylinder(hole_radius, depth, align=(Align.CENTER, Align.CENTER, Align.MIN))
        )

    return body - Compound(tools)
