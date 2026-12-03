"""Rotor 37: unchanged purchased bodies and the capped full-annulus air region."""

from pathlib import Path

from build123d import Align, Box, Pos, import_step

inletZ = -41.9
outletZ = 106.7
fluidSeed = (216.0, 0.0, -20.0)

here = Path(__file__).resolve().parent
casing = import_step(here / "inputs" / "casing.step")
rotor = import_step(here / "inputs" / "rotor.step")
hub_front = import_step(here / "inputs" / "hub_front.step")
hub_rear = import_step(here / "inputs" / "hub_rear.step")

# All joint frames coincide in the supplied source frame. Keep the four imports
# untouched, including the casing and hub material beyond the fluid end planes.
physicalBodies = [casing, rotor, hub_front, hub_rear]
assert all(len(body.solids()) == 1 for body in physicalBodies)

# The temporary stock derives its transverse size entirely from the casing.
# Oversizing it avoids tangencies at the casing's exterior; only the component
# containing fluidSeed survives, so the stock contributes just the two end caps.
casingBounds = casing.bounding_box()
stock = Pos(casingBounds.center().X, casingBounds.center().Y, inletZ) * Box(
    2.0 * casingBounds.size.X,
    2.0 * casingBounds.size.Y,
    outletZ - inletZ,
    align=(Align.CENTER, Align.CENTER, Align.MIN),
)
# Fuse only the temporary cutter to close the zero-gap hub/rotor butt seats.
# The separately delivered imports above are not modified by this operation.
wallTool = casing.fuse(hub_front, hub_rear, rotor)
voids = stock - wallTool
annularComponents = [solid for solid in voids.solids() if solid.is_inside(fluidSeed)]
assert len(annularComponents) == 1, "Expected one seeded full-annulus air component"
air = annularComponents[0]

result = [casing, rotor, hub_front, hub_rear, air]
placements = {
    name: [
        [1.0, 0.0, 0.0, 0.0],
        [0.0, 1.0, 0.0, 0.0],
        [0.0, 0.0, 1.0, 0.0],
        [0.0, 0.0, 0.0, 1.0],
    ]
    for name in ("casing", "rotor", "hub_front", "hub_rear", "air")
}
joints = {
    name: {"origin": [0.0, 0.0, 0.0], "axis": [0.0, 0.0, 1.0]}
    for name in ("rotorSpin", "frontHubFixed", "rearHubFixed", "airFixed")
}
