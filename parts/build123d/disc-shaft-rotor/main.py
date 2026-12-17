from pathlib import Path

from build123d import Location, import_step

discMidplaneZ = 400.0

here = Path(__file__).resolve().parent
frame = import_step(here / "inputs" / "frame.step")
shaft = import_step(here / "inputs" / "disc-shaft-rotor-shaft.step")
disc = import_step(here / "inputs" / "disc-shaft-rotor-disc.step")

identity = [[1, 0, 0, 0], [0, 1, 0, 0], [0, 0, 1, 0], [0, 0, 0, 1]]
discPlacement = [
    [1, 0, 0, 0],
    [0, 1, 0, 0],
    [0, 0, 1, discMidplaneZ],
    [0, 0, 0, 1],
]

placedDisc = disc.moved(Location((0, 0, discMidplaneZ)))

result = [frame, shaft, placedDisc]
placements = {
    "frame": identity,
    "shaft": identity,
    "disc": discPlacement,
}
joints = {
    "shaftSpin": {"origin": [0.0, 0.0, 0.0], "axis": [0.0, 0.0, 1.0]},
    "discMount": {"origin": [0.0, 0.0, discMidplaneZ], "axis": [0.0, 0.0, 1.0]},
}
