"""Replay the two observed Stage 35 wall diffusion edges using only Python's standard library."""
import argparse
import hashlib
import json
import math
import struct
import sys
from pathlib import Path


HERE = Path(__file__).resolve().parent
ORIGINAL = "e43f522320dee51bcdcf7be40032f2465a8bdcc3fe9a642b0b8f9909cc9bcff9"
SOURCE = "8cdd19d44e0b751bc01562254d4b9337c2a664c6805e8d1f6030ab54b575acea"
ROWS = (
    "4-8907632-visc-8898380", "5-8907632-visc-8898380",
    "4-6702244-visc-6660469", "5-6702244-visc-6660469",
)
AXES = "xyz"
FIELDS = (
    ["nprim"] + [f"{name}_{a}" for name in ("position", "grid_velocity") for a in AXES]
    + ["temperature"] + [f"velocity_{a}" for a in AXES]
    + ["pressure", "density", "enthalpy", "sound_speed", "mu", "mu_t", "conductivity", "cp",
       "k", "omega"]
    + [f"d{v}_{a}" for v in ("k", "omega", "temperature", "velocity_x", "velocity_y", "velocity_z") for a in AXES]
    + [f"vorticity_{a}" for a in AXES] + ["strain", "F1", "F2", "cross_diff", "volume", "wall_distance"]
)


def doubles(encoded, count):
    return struct.unpack(f">{count}d", bytes.fromhex(encoded))


def signed_diffusion(edge, wall_mu=None):
    owner, wall, normal, constants = edge
    delta = [wall[f"position_{a}"] - owner[f"position_{a}"] for a in AXES]
    mean_gradient = [(owner[f"dk_{a}"] + wall[f"dk_{a}"]) / 2 for a in AXES]
    def dot(left, right):
        return sum(a * b for a, b in zip(left, right))
    projection = dot(delta, normal) / max(dot(delta, delta), 1e-16)
    gradient = dot(mean_gradient, normal) - (dot(mean_gradient, delta) - (wall["k"] - owner["k"])) * projection
    def diffusivity(point, mu):
        sigma = point["F1"] * constants[0] + (1 - point["F1"]) * constants[1]
        return mu + sigma * point["mu_t"]
    return -0.5 * (diffusivity(owner, owner["mu"]) + diffusivity(wall, wall["mu"] if wall_mu is None else wall_mu)) * gradient


def agrees(left, right):
    return (math.isnan(left) and math.isnan(right)) or (
        math.isfinite(left) and math.isfinite(right) and math.isclose(left, right, rel_tol=2e-12, abs_tol=1e-23))


def value(x):
    return x if math.isfinite(x) else str(x)


def checked(raw):
    if hashlib.sha256(raw).hexdigest() != ORIGINAL:
        raise ValueError("Input packet digest differs")
    data = json.loads(raw)
    source = data["source_log_sha256"]
    if source != SOURCE:
        raise ValueError("Invalid original log reference")
    if [case["id"] for case in data["cases"]] != list(ROWS):
        raise ValueError("Expected both physical edges at both native outer indices")
    edges, readings = [], []
    for case in data["cases"]:
        kind, label, dim, constants, left, right, normal = case["kernel_input"].split()
        if (kind, label, dim) != ("visc", case["id"], "3"):
            raise ValueError("Different operation, location or dimension")
        endpoints = [dict(zip(FIELDS, doubles(text, len(FIELDS)))) for text in (left, right)]
        if any(point["nprim"] != 12 for point in endpoints):
            raise ValueError("Different SU2 primitive layout")
        edge = (*endpoints, doubles(normal, 3), doubles(constants, 23))
        measured = float(case["original_signed_term"])
        term = signed_diffusion(edge)
        if not agrees(measured, term):
            raise ValueError(f"Reconstructed diffusion differs from the native signed term at {label}")
        wall = endpoints[1]
        edges.append(edge)
        readings.append({"id": label, "wall_temperature_K": value(wall["temperature"]),
                         "wall_pressure_Pa": value(wall["pressure"]), "wall_viscosity_Pa_s": value(wall["mu"]),
                         "signed_diffusion": value(term)})
    restored = signed_diffusion(edges[1], edges[0][1]["mu"])
    introduced = signed_diffusion(edges[0], edges[1][1]["mu"])
    if not (agrees(restored, 3.7883350135392126e-11) and math.isnan(introduced)):
        raise ValueError("Original one-input experiment differs from the independent SU2 replay")
    def healthy(edge):
        wall = edge[1]
        return (all(math.isfinite(wall[k]) and wall[k] > 0 for k in ("mu", "pressure", "density"))
                and math.isfinite(signed_diffusion(edge)) and math.isfinite(wall["temperature"]) and wall["temperature"] >= 100)
    return {"packet_sha256": ORIGINAL, "source_log_sha256": source, "readings": readings,
            "later_edge_with_earlier_wall_viscosity": value(restored),
            "earlier_edge_with_later_wall_viscosity": value(introduced),
            "warm_control_passed_both_updates": all(healthy(edge) for edge in edges[2:]),
            "target_passed_both_updates": all(healthy(edge) for edge in edges[:2])}


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.parse_args()
    try:
        result = checked((HERE / "original.json").read_bytes())
    except (OSError, ValueError, KeyError, TypeError, struct.error) as exc:
        print(str(exc), file=sys.stderr)
        return 2
    print(json.dumps(result, indent=2, allow_nan=False))
    return 0 if result["warm_control_passed_both_updates"] and result["target_passed_both_updates"] else 1


if __name__ == "__main__":
    sys.exit(main())
