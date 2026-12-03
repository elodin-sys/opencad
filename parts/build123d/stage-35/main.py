"""Stage 35: unchanged physical imports and one sealed annular air passage."""

from pathlib import Path

from build123d import Align, Box, Pos, SkipClean, import_step

inletZ = -25.0
outletZ = 110.0
fluidSeed = (210.0, 0.0, -15.0)

here = Path(__file__).resolve().parent
casing = import_step(here / "inputs" / "casing.step")
rotor = import_step(here / "inputs" / "rotor.step")
stator = import_step(here / "inputs" / "stator.step")
hub_front = import_step(here / "inputs" / "hub_front.step")
hub_rear = import_step(here / "inputs" / "hub_rear.step")

# Every joint has coincident origins, +z axes, +x references and zero rest angle.
# Thus the common source frame is already the required assembly frame.
physicalBodies = [casing, rotor, stator, hub_front, hub_rear]
assert all(len(body.solids()) == 1 for body in physicalBodies)
assert inletZ < outletZ

# Only the contract's axial caps contribute new passage faces. The transverse
# stock bounds come from the casing, extended beyond it to avoid tangencies.
# All wetted walls are the exact complements of the unmodified source solids.
casingBounds = casing.bounding_box()
stock = Pos(casingBounds.center().X, casingBounds.center().Y, inletZ) * Box(
    2.0 * casingBounds.size.X,
    2.0 * casingBounds.size.Y,
    outletZ - inletZ,
    align=(Align.CENTER, Align.CENTER, Align.MIN),
)

# Fuse only a temporary subtraction tool: all five output bodies remain exact
# imports. Closing solid-solid seats removes internal fins from the complement.
# Suppress same-domain face merging so adjacent wetted faces keep their physical
# owner seams at the hub-ring butt joints and casing/stator-liner joins.
with SkipClean():
    wallTool = casing.fuse(hub_front, hub_rear, rotor, stator)
    voids = stock - wallTool
passage = [solid for solid in voids.solids() if solid.is_inside(fluidSeed)]
assert len(passage) == 1, "Expected one seeded full-annulus passage"
air = passage[0]
assert air.is_valid, "The annular air solid must be valid"
assert air.is_inside((215.0, 0.0, 100.0)), "Outlet passage must remain connected"

result = [casing, rotor, stator, hub_front, hub_rear, air]
placements = {
    name: [
        [1.0, 0.0, 0.0, 0.0],
        [0.0, 1.0, 0.0, 0.0],
        [0.0, 0.0, 1.0, 0.0],
        [0.0, 0.0, 0.0, 1.0],
    ]
    for name in ("casing", "rotor", "stator", "hub_front", "hub_rear", "air")
}
joints = {
    name: {"origin": [0.0, 0.0, 0.0], "axis": [0.0, 0.0, 1.0]}
    for name in ("rotorSpin", "statorFixed", "hubFrontFixed", "hubRearFixed", "airFixed")
}
