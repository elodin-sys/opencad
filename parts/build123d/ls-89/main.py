from pathlib import Path

from build123d import Align, Box, Location, import_step

inletX = -55.0
outletX = 53.0
enclosureYMin = -60.0
enclosureYMax = 20.0
spanMin = 0.0
span = 100.0

assert outletX > inletX, "infeasible: outletX must exceed inletX"
assert enclosureYMax > enclosureYMin, "infeasible: enclosure y range is empty"
assert span > 0, "infeasible: span must be positive"

here = Path(__file__).resolve().parent
vane = import_step(here / "inputs" / "vane.step").moved(Location((0.0, 0.0, 0.0)))

enclosure = Location((inletX, enclosureYMin, spanMin)) * Box(
    outletX - inletX,
    enclosureYMax - enclosureYMin,
    span,
    align=(Align.MIN, Align.MIN, Align.MIN),
)
passage = enclosure - vane

identity = [
    [1.0, 0.0, 0.0, 0.0],
    [0.0, 1.0, 0.0, 0.0],
    [0.0, 0.0, 1.0, 0.0],
    [0.0, 0.0, 0.0, 1.0],
]

result = [passage, vane]
placements = {
    "passage": [row[:] for row in identity],
    "vane": [row[:] for row in identity],
}
joints = {
    "vaneFixed": {"origin": [0.0, 0.0, 0.0], "axis": [0.0, 0.0, 1.0]},
}
