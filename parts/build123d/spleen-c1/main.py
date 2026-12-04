from pathlib import Path

from build123d import Align, Box, Location, import_step

inletX = -53.328181
outletX = 71.421671
enclosureYMin = -30.0
enclosureYMax = 20.0
spanMin = 0.0
span = 165.0

assert outletX > inletX, "infeasible: outletX must exceed inletX"
assert enclosureYMax > enclosureYMin, "infeasible: enclosure y range is empty"
assert span > 0, "infeasible: span must be positive"

here = Path(__file__).resolve().parent
blade = import_step(here / "inputs" / "blade.step").moved(Location((0.0, 0.0, 0.0)))

enclosure = Location((inletX, enclosureYMin, spanMin)) * Box(
    outletX - inletX,
    enclosureYMax - enclosureYMin,
    span,
    align=(Align.MIN, Align.MIN, Align.MIN),
)
passage = enclosure - blade

identity = [
    [1.0, 0.0, 0.0, 0.0],
    [0.0, 1.0, 0.0, 0.0],
    [0.0, 0.0, 1.0, 0.0],
    [0.0, 0.0, 0.0, 1.0],
]

result = [passage, blade]
placements = {
    "passage": [row[:] for row in identity],
    "blade": [row[:] for row in identity],
}
joints = {
    "bladeFixed": {"origin": [0.0, 0.0, 0.0], "axis": [0.0, 0.0, 1.0]},
}
