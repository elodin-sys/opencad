"""Connected duct cavity, retaining the integral carrier and radial stator row."""

from math import atan2, degrees, hypot

from build123d import Align, Box, Cylinder, Pos, Rot
from params import (
    carrierOuterDiameter,
    carrierRearZ,
    fabricationTolerance,
    flangeOuterDiameter,
    flangeRearZ,
    motorDiameter,
    motorLength,
    rearSupportZ,
    rotorBladeRearZ,
    rotorHubRearZ,
    sleeveInnerDiameter,
    tubeFrontZ,
    tubeInnerDiameter,
    tubeOuterDiameter,
    tubeRearZ,
    vaneChord,
    vaneCount,
    vanePhase,
    vaneSeedInnerRadius,
    vaneSeedOuterRadius,
    vaneThickness,
    webRearZ,
)


def apply(body):
    """Cut the connected flow and sleeve cavities once, preserving the stock skin."""
    overrun = 0.02
    bore_radius = tubeInnerDiameter / 2.0
    tube_radius = tubeOuterDiameter / 2.0
    carrier_radius = carrierOuterDiameter / 2.0
    sleeve_radius = sleeveInnerDiameter / 2.0
    half_vane = vaneThickness / 2.0
    vane_rear = tubeFrontZ + vaneChord

    assert vaneCount > 0.0 and float(vaneCount).is_integer(), "infeasible: vaneCount must be a positive integer"
    vane_step = 360.0 / vaneCount
    assert vaneThickness > 0.0 and vaneChord > 0.0, "infeasible: vane thickness and chord must be positive"
    assert fabricationTolerance > 0.0, "infeasible: fabrication tolerance must be positive"
    assert (
        0.0 < sleeve_radius < vaneSeedInnerRadius < carrier_radius < bore_radius < vaneSeedOuterRadius < tube_radius
    ), "infeasible: sleeve, vane seeds, carrier and tube radii must be ordered with positive overlaps"
    assert flangeOuterDiameter > tubeOuterDiameter, "infeasible: flange must project beyond the tube"
    assert tubeFrontZ < flangeRearZ < tubeRearZ, (
        "infeasible: flange thickness and remaining tube length must be positive"
    )
    assert tubeFrontZ < webRearZ < carrierRearZ < tubeRearZ, "infeasible: web and sleeve axial lengths must be positive"
    assert webRearZ < vane_rear < tubeRearZ, "infeasible: vanes must span the web and end inside the tube"
    assert max(carrierRearZ, vane_rear) < rearSupportZ < tubeRearZ, "infeasible: rear support station must be bare tube"
    assert hypot(vaneSeedInnerRadius, half_vane) < carrier_radius, (
        "infeasible: vane inner corners must overlap the carrier by positive volume"
    )
    assert hypot(vaneSeedOuterRadius, half_vane) < tube_radius, (
        "infeasible: vane outer corners must remain inside the tube wall"
    )
    assert 2.0 * degrees(atan2(half_vane, vaneSeedInnerRadius)) < vane_step, (
        "infeasible: adjacent vane sectors must not intersect"
    )
    assert 0.0 < motorDiameter < sleeveInnerDiameter, "infeasible: motor must have positive sleeve clearance"
    assert motorLength > 0.0 and webRearZ + motorLength < tubeRearZ, "infeasible: motor must fit before the open outlet"
    assert rotorHubRearZ < tubeFrontZ, "infeasible: hub must have positive axial clearance to the carrier"
    assert rotorBladeRearZ < tubeFrontZ, "infeasible: blade row must have positive axial clearance to the vanes"

    # Extend both the bore and its front protection into upstream air. The
    # protected carrier contains the entire unperforated web for motorBores.
    front = tubeFrontZ - overrun
    protected = Pos(0.0, 0.0, front) * Cylinder(
        carrier_radius,
        carrierRearZ - front,
        align=(Align.CENTER, Align.CENTER, Align.MIN),
    )
    vane_masks = [
        Rot(0.0, 0.0, vanePhase + i * vane_step)
        * Pos(vaneSeedInnerRadius, 0.0, front)
        * Box(
            vaneSeedOuterRadius - vaneSeedInnerRadius,
            vaneThickness,
            vane_rear - front,
            align=(Align.MIN, Align.CENTER, Align.MIN),
        )
        for i in range(int(vaneCount))
    ]
    for mask in vane_masks:
        protected = protected + mask

    bore = Pos(0.0, 0.0, front) * Cylinder(
        bore_radius,
        tubeRearZ + overrun - front,
        align=(Align.CENTER, Align.CENTER, Align.MIN),
    )
    annular_cavity = bore - protected

    # This blind floor is the motor seat. Never overrun it into the front web.
    # Extending to the outlet overlaps the downstream flow cavity so their
    # union is one connected cutter, including when carrier and vane ends vary.
    sleeve_cavity = Pos(0.0, 0.0, webRearZ) * Cylinder(
        sleeve_radius,
        tubeRearZ + overrun - webRearZ,
        align=(Align.CENTER, Align.CENTER, Align.MIN),
    )
    cavity_tool = annular_cavity + sleeve_cavity
    return body - cavity_tool
