"""BabyJet T1 rest assembly, using only the five supplied STEP solids.

All joint axes and reference directions agree at rest, so the frame composition
requires translations only. The air is the seed-containing boolean complement
of the actual placed bodies, bounded by the mathematical IN and OUT planes.
"""

from pathlib import Path

from build123d import Align, Box, Compound, Location, Pos, import_step

here = Path(__file__).resolve().parent

# Joint origins are in each input STEP's own frame. Compose outward from the
# datum; all rest angles/offsets are zero and every axis is +Z with +X reference.
bodyOffsetZ = {"inlet_nozzle_duct": 0.0}
bodyOffsetZ["exit_support_duct"] = bodyOffsetZ["inlet_nozzle_duct"] + 46.0 - 46.0
bodyOffsetZ["load_machine"] = bodyOffsetZ["exit_support_duct"] + 54.0 - 0.0
bodyOffsetZ["shaft"] = bodyOffsetZ["load_machine"] + 0.0 - 0.0
bodyOffsetZ["turbine_rotor"] = bodyOffsetZ["shaft"] - 40.0 - 14.0

# Insertion order is the required export order. Do not rebuild any input solid.
inputFiles = {
    "inlet_nozzle_duct": "inputs/babyjet-t1-inlet-nozzle-duct.step",
    "turbine_rotor": "inputs/babyjet-t1-turbine-rotor.step",
    "exit_support_duct": "inputs/babyjet-t1-exit-support-duct.step",
    "shaft": "inputs/shaft.step",
    "load_machine": "inputs/load_machine.step",
}
bodies = {}
for bodyName, fileName in inputFiles.items():
    inputSolids = import_step(here / fileName).solids()
    assert len(inputSolids) == 1, f"expected exactly one input solid for {bodyName}"
    bodies[bodyName] = inputSolids[0].moved(Location((0.0, 0.0, bodyOffsetZ[bodyName])))

# The bounding stock is derived from the placed duct walls; its axial limits
# are the two specified mathematical caps. It is only a boolean tool, never
# a physical cap or a substituted cylindrical centerbody.
inletCapZ = -64.0
outletCapZ = 126.0
fluidSeed = (35.0, 0.0, -58.0)
wallBounds = Compound([bodies["inlet_nozzle_duct"], bodies["exit_support_duct"]]).bounding_box()
fluidStock = Pos(wallBounds.min.X, wallBounds.min.Y, inletCapZ) * Box(
    wallBounds.size.X,
    wallBounds.size.Y,
    outletCapZ - inletCapZ,
    align=(Align.MIN, Align.MIN, Align.MIN),
)

# Fuse a disposable subtraction tool so nominally contacting flange/shaft/seat
# faces cannot leave artificial fluid seams. The five placed solids above are
# retained separately and unchanged for export.
occupiedTool = bodies["inlet_nozzle_duct"].fuse(
    bodies["exit_support_duct"],
    bodies["turbine_rotor"],
    bodies["shaft"],
    bodies["load_machine"],
)
voids = fluidStock - occupiedTool
airPieces = [solid for solid in voids.solids() if solid.is_inside(fluidSeed)]
assert len(airPieces) == 1, "air must have exactly one connected component containing its seed"
air = airPieces[0]
assert air.is_valid, "derived air must be a valid solid"
assert 1400000.0 <= air.volume <= 1600000.0, "derived air is outside the contract's provisional volume band"

# Export exactly one solid per body, including the real open central cavities
# in the derived air. No mechanical bodies or fluid bodies are fused here.
result = [bodies[name] for name in inputFiles] + [air]
bodyOffsetZ["air"] = 0.0
placements = {
    name: [
        [1.0, 0.0, 0.0, 0.0],
        [0.0, 1.0, 0.0, 0.0],
        [0.0, 0.0, 1.0, bodyOffsetZ[name]],
        [0.0, 0.0, 0.0, 1.0],
    ]
    for name in [*inputFiles, "air"]
}

jointOriginZ = {
    "ductSplit": 46.0,
    "loadMount": 54.0,
    "shaftSpin": 54.0,
    "rotorOnShaft": 14.0,
    "airFixed": 0.0,
}
joints = {name: {"origin": [0.0, 0.0, z], "axis": [0.0, 0.0, 1.0]} for name, z in jointOriginZ.items()}
