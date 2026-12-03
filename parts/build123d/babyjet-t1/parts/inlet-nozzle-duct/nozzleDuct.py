"""Preserve the complete nozzle/duct family supplied by the shared datum.

The datum already builds the open casing, local hub, and nine attached Candidate A
vanes from the shared parameters. This group owns that coupled family, but must
not rebuild it or cut a full-span bore through the existing hub and attachments.
Returning the supplied body also preserves the flange and every boundary face.
"""

from params import (
    maximumThickness,
    minimumRowGap,
    rotorFrontZ,
    rowBackZ,
    trailingThickness,
)


def apply(body):
    """Accept compliant datum stock without changing its geometry or topology.

    The datum guards positive thickness before constructing its lofts, deriving
    the effective nose radius as maximumThickness / 2 for thickness edits. These
    checks retain the module's thickness and gap preconditions at its boundary.
    No manufacturing tools are needed for this already-complete feature family.
    """
    assert 0 < trailingThickness <= maximumThickness, "Positive nozzle thickness required"
    assert rotorFrontZ - rowBackZ >= minimumRowGap, "Frozen row gap must be preserved"
    assert body.is_valid, "Nozzle/duct datum must be a valid solid"
    assert len(body.solids()) == 1, "Casing, local hub, and nozzle vanes must be connected"
    return body
