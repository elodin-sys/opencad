from pathlib import Path

import cadquery as cq


def read_solid(filename):
    path = Path(__file__).resolve().parent / "inputs" / filename
    (solid,) = cq.importers.importStep(str(path)).solids().vals()
    return solid


base = read_solid("planetary-set-base.step")
ring = read_solid("planetary-set-ring.step")
sun = read_solid("planetary-set-sun.step")
carrier = read_solid("planetary-set-carrier.step")
planet = read_solid("planetary-set-planet.step")

identity = cq.Location()
carrier_frame = cq.Location(0, 0, 10)
planet_phase = cq.Location((0, 0, 0), (0, 0, 1), 15)
instances = [
    ("base", base, identity),
    ("ring", ring, identity),
    ("sun", sun, identity),
    ("carrier", carrier, carrier_frame),
]
for name, pin_x, pin_y in (
    ("planet1", 36, 0),
    ("planet2", -18, 31.176915),
    ("planet3", -18, -31.176915),
):
    pin_frame = carrier_frame * cq.Location(pin_x, pin_y, -10)
    instances.append((name, planet, pin_frame * planet_phase))

result = []
placements = {}
for name, solid, frame in instances:
    result.append(solid.moved(frame))
    transform = frame.wrapped.Transformation()
    rows = [[transform.Value(row, column) for column in range(1, 5)] for row in range(1, 4)]
    placements[name] = rows + [[0, 0, 0, 1]]
