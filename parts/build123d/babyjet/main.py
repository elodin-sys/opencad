"""BabyJet rest assembly: immutable STEP bodies and the closed external air region.

All mechanical inputs already use the assembly frame. The joint-frame offsets
cancel their parent anchors, so every rest placement is the identity. Only the
derived air body uses new booleans; its closure tools are never physical bodies.
"""

from pathlib import Path

from build123d import Align, Compound, Cylinder, Pos, import_step

here = Path(__file__).resolve().parent

# Ordered exactly as AssemblyContract.parts. Import only these staged STEP files.
inputFiles = {
    "stator_duct": "babyjet-stator-duct.step",
    "rotor": "babyjet-rotor.step",
    "inlet_duct": "babyjet-inlet-duct.step",
    "motor_fixed": "motor_fixed.step",
    "drive_train": "drive_train.step",
    "adapter_sleeve": "adapter_sleeve.step",
    "adapter_flange": "adapter_flange.step",
    "rotor_screw_1": "rotor_screw_1.step",
    "rotor_screw_2": "rotor_screw_2.step",
    "rotor_screw_3": "rotor_screw_3.step",
    "flange_bolt_1": "flange_bolt_1.step",
    "flange_bolt_2": "flange_bolt_2.step",
    "flange_bolt_3": "flange_bolt_3.step",
    "flange_bolt_4": "flange_bolt_4.step",
    "motor_screw_1": "motor_screw_1.step",
    "motor_screw_2": "motor_screw_2.step",
    "base_supports": "base_supports.step",
    "clamp_inlet": "clamp_inlet.step",
    "clamp_outlet": "clamp_outlet.step",
    "guard": "guard.step",
    "instruments": "instruments.step",
}
bodies = {}
for bodyName, fileName in inputFiles.items():
    imported = import_step(here / "inputs" / fileName)
    inputSolids = imported.solids()
    assert len(inputSolids) == 1, f"expected one input solid: {bodyName}"
    bodies[bodyName] = inputSolids[0]

# Contract dimensions, used only to bound the analysis air and close fit cavities.
ductBore = 106.0
rotorHubDiameter = 40.0
carrierDiameter = 44.0
inletCapZ = -60.0
outletCapZ = 120.0
hubFrontZ = -5.0
hubRearZ = 25.0
carrierFrontZ = 35.0
carrierRearZ = 55.0

# The bore cylinder closes all four radial tap openings at the bore surface.
# Its end faces are mathematical inlet/outlet caps, with no exported end plates.
flowEnvelope = Pos(0, 0, inletCapZ) * Cylinder(
    ductBore / 2,
    outletCapZ - inletCapZ,
    align=(Align.CENTER, Align.CENTER, Align.MIN),
)

# Full external hub closes blind adapter pockets and attachment-hole leakage.
# Full carrier closes the connected shaft/web/rear-sleeve leakage path and the
# motor-mount holes. These tools leave all mechanical source solids untouched.
fullRotorHub = Pos(0, 0, hubFrontZ) * Cylinder(
    rotorHubDiameter / 2,
    hubRearZ - hubFrontZ,
    align=(Align.CENTER, Align.CENTER, Align.MIN),
)
fullCarrier = Pos(0, 0, carrierFrontZ) * Cylinder(
    carrierDiameter / 2,
    carrierRearZ - carrierFrontZ,
    align=(Align.CENTER, Align.CENTER, Align.MIN),
)

# Subtract the real blades/vanes and every contracted wetted body. The closure
# tools cover internal hardware: only shaft z25..35 and motor z55..89 remain
# exposed. Main annulus, 3 mm blade-tip gap and inter-row flow stay open.
wettedNames = (
    "inlet_duct",
    "stator_duct",
    "rotor",
    "drive_train",
    "motor_fixed",
    "adapter_sleeve",
    "adapter_flange",
    "rotor_screw_1",
    "rotor_screw_2",
    "rotor_screw_3",
    "motor_screw_1",
    "motor_screw_2",
)
wettedTools = Compound([bodies[name] for name in wettedNames] + [fullRotorHub, fullCarrier])
airRegion = flowEnvelope - wettedTools
airSolids = airRegion.solids()
assert len(airSolids) == 1, "external air must be exactly one connected solid"
air = airSolids[0]

# Never fuse physical bodies with one another or with the fluid.
result = [bodies[name] for name in inputFiles] + [air]
placements = {
    name: [
        [1.0, 0.0, 0.0, 0.0],
        [0.0, 1.0, 0.0, 0.0],
        [0.0, 0.0, 1.0, 0.0],
        [0.0, 0.0, 0.0, 1.0],
    ]
    for name in [*inputFiles, "air"]
}

# Joint axes are declared on their parent frames in assembly coordinates.
# rotorSpin is the sole revolute joint; the housing remains in the fixed group.
jointOriginZ = {
    "rotorSpin": 38.0,
    "rotorAttachment": 0.0,
    "inletFlange": 35.0,
    "motorMount": 39.0,
    "adapter_sleeveFixed": 0.0,
    "adapter_flangeFixed": 0.0,
    "rotor_screw_1Fixed": 0.0,
    "rotor_screw_2Fixed": 0.0,
    "rotor_screw_3Fixed": 0.0,
    "flange_bolt_1Fixed": 35.0,
    "flange_bolt_2Fixed": 35.0,
    "flange_bolt_3Fixed": 35.0,
    "flange_bolt_4Fixed": 35.0,
    "motor_screw_1Fixed": 35.0,
    "motor_screw_2Fixed": 35.0,
    "base_supportsFixed": 35.0,
    "clamp_inletFixed": 35.0,
    "clamp_outletFixed": 35.0,
    "guardFixed": 35.0,
    "instrumentsFixed": 35.0,
    "airFixed": 35.0,
}
joints = {name: {"origin": [0.0, 0.0, z], "axis": [0.0, 0.0, 1.0]} for name, z in jointOriginZ.items()}
