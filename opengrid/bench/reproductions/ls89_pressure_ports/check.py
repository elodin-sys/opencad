"""Read the 27 public pressure ports on the original versioned LS-89 MUR43 wall charts."""
import argparse
import gzip
import hashlib
import json
from pathlib import Path
import sys
import time

import numpy as np

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE.parent))
from historical_sources import verified

FIXTURE = HERE / "historical.json.gz"
FIXTURE_SHA = "491fae523e3e410df991dc00ebe746554c59e6aea8047121f327c13417b10c56"
ARMS = ("plain2d", "ew0p", "plain2d300", "ew300p", "bl25")
P01 = 143500.0
GAMMA = 1.4
LANDMARK_TOLERANCE_MM = 0.021
# Original MUR43 instrument polygon, including the reported pressure and coordinate uncertainty.
# The public pressure-force study computed these intervals independently from the raw instrument sheet.
LOAD_BOUNDS_N_M = {"axial": (2836.4099362500006, 2978.4413637500006),
                   "pitchwise": (1262.5647220000008, 1354.329078000001)}


def original():
    raw = gzip.decompress(FIXTURE.read_bytes())
    if hashlib.sha256(raw).hexdigest() != FIXTURE_SHA:
        raise ValueError("The public instrument fixture changed")
    return json.loads(raw)


def landmark_station(fixture, arm, knots):
    """Recover the physical shared trailing port only on its independently archived planar section."""
    geometry = fixture["nominal_geometry"]
    record = fixture["arms"][arm]
    if record["mesh_key"] != geometry["mesh_key"]:
        return None
    if record["archive_sha256"]["level-1/blade_rows.json"] != geometry["source_sha256"]["blade_rows.json"]:
        raise ValueError("Different native blade row ordering")
    target = np.asarray(fixture["ports_xy_s_mm"][fixture["trailing_port"]][:2])
    sides = geometry["sides_xy_mm"]
    stations = {}
    matches = []
    for side, sign in (("top", -1), ("bottom", 1)):
        wall = np.asarray(sides[side], dtype=float)
        pitch = fixture["pitch_mm"]
        wall = wall + [0.0, pitch * round((target[1] - wall[-1, 1]) / pitch)]
        edges = np.diff(wall, axis=0)
        lengths = np.linalg.norm(edges, axis=1)
        if np.any(lengths == 0):
            raise ValueError("Zero-length native wall segment")
        distance = np.r_[0.0, np.cumsum(lengths)]
        stations[side] = distance
        fractions = np.clip(np.sum((target - wall[:-1]) * edges, axis=1) / lengths**2, 0, 1)
        feet = wall[:-1] + fractions[:, None] * edges
        errors = np.linalg.norm(feet - target, axis=1)
        for i in np.flatnonzero(errors <= LANDMARK_TOLERANCE_MM):
            matches.append({"chart": side, "segment": int(i), "wall_distance_mm": float(errors[i]),
                            "s_mm": float(sign * (distance[i] + fractions[i] * lengths[i]))})
    reconstructed = np.r_[-stations["top"][::-1], stations["bottom"][1:]]
    if reconstructed.shape != knots.shape or not np.allclose(reconstructed, knots, atol=1e-11, rtol=0):
        raise ValueError("Retained planar vertices do not reconstruct the archived wall knots")
    if len(matches) != 1:
        raise ValueError("The trailing port lacks a unique physical segment within the original tolerance")
    return matches[0]


def pressure_at(knots, mach, s):
    """Interpolate wall pressure. A clipped zero Mach supplies only a lower bound on pressure."""
    if s < knots[0] or s > knots[-1]:
        raise ValueError("Physical station outside the finite chart")
    j = int(np.searchsorted(knots, s))
    if j < len(knots) and knots[j] == s:
        ids, weights = [j], [1.]
    else:
        a, b = j - 1, j
        t = (s - knots[a]) / (knots[b] - knots[a])
        ids, weights = [a, b], [1 - t, t]
    local = mach[ids]
    pressures = P01 * (1 + (GAMMA - 1) / 2 * local**2)**(-GAMMA / (GAMMA - 1))
    estimate = float(np.dot(weights, pressures))
    if np.any(local == 0):
        return {"pressure_status": "lower_bound_only", "static_pressure_pa": None,
                "static_pressure_lower_bound_pa": estimate}
    return {"pressure_status": "available", "static_pressure_pa": estimate}


def observe(fixture, arm, series):
    record = fixture["arms"][arm]
    expected = np.asarray(fixture["signed_arc_mm"][record["mesh_key"]], dtype=float)
    knots = np.asarray(series["x"], dtype=float)
    mach = np.asarray(series["y"], dtype=float)
    if not np.array_equal(knots, expected) or not np.all(np.diff(knots) > 0):
        raise ValueError("Curve is not on the arm's original finite signed-distance chart")
    if mach.shape != knots.shape or not np.all(np.isfinite(mach)) or np.any(mach < 0):
        raise ValueError("Incomplete or invalid native Mach curve")
    tail = fixture["trailing_port"]
    landmark = landmark_station(fixture, arm, knots)
    ports = []
    for i, (x, y, s) in enumerate(fixture["ports_xy_s_mm"]):
        row = {"port": i + 1, "xy_mm": [x, y], "requested_s_mm": s}
        if knots[0] <= s <= knots[-1]:
            sample = s
            row["coverage"] = "signed_arc"
        elif i == tail and landmark is not None:
            sample = landmark["s_mm"]
            row.update(coverage="physical_landmark", landmark=landmark)
        else:
            row.update(coverage="unsupported", pressure_status="unavailable", static_pressure_pa=None)
            ports.append(row)
            continue
        row.update(sampled_s_mm=sample, **pressure_at(knots, mach, sample))
        ports.append(row)
    counts = {k: sum(p["coverage"] == k for p in ports) for k in ("signed_arc", "physical_landmark", "unsupported")}
    complete = all(p["pressure_status"] == "available" for p in ports)
    return {"status": "complete" if complete else "incomplete", "arm": arm, "condition": "MUR43",
            "counts": counts, "ports": ports, "planar_mesh_key": record["mesh_key"],
            "geometry_evidence": fixture["nominal_geometry"]["source_sha256"] if landmark else None,
            "official_score_assessed": False}


def candidate(index, pin, fixture):
    """The issuer's index associates the reduced curve with an independently identified original case directory."""
    packet = json.loads(verified(index, pin).read_bytes())
    arm = packet["arm"]
    if packet["case"] != "ls-89" or packet["condition"] != "MUR43" or arm not in ARMS:
        raise ValueError("Unsupported case, operating condition or chart arm")
    folder = (index.parent / packet["directory"]).resolve()
    files = packet["files"]
    record = fixture["arms"][arm]
    static = ("level-1/mesh.json", "level-1/blade_rows.json", "level-1/MUR43/case.cfg")
    required = {*static, "micro3d.json", "level-1/MUR43/done.json"}
    if set(files) != required:
        raise ValueError("Incomplete return file manifest")
    for name in required:
        verified(folder / name, files[name])
    for name in static:
        if files[name] != record["archive_sha256"][name]:
            raise ValueError(f"Returned chart, blade identity or operating deck differs at {name}")
    done = json.loads((folder / "level-1/MUR43/done.json").read_bytes())
    raw = json.loads((folder / "micro3d.json").read_bytes())
    if (done["code"] != 0 or raw["case"] != "MUR43" or raw["name"] != arm or
            raw["layers"] != record["layers"] or raw["cells"] != record["cells"]):
        raise ValueError("Failed or mismatched MUR43 return")
    return arm, raw["series"], files


def pressure_load(ports):
    if len(ports) != 27 or any(p["pressure_status"] != "available" for p in ports):
        return {"status": "unavailable", "reason": "All 27 physical tap pressures are required"}
    xy = np.asarray([p["xy_mm"] for p in ports], dtype=float) * 1e-3
    pressure = np.asarray([p["static_pressure_pa"] for p in ports])
    end = np.roll(xy, -1, axis=0)
    delta = end - xy
    area_twice = np.sum(xy[:, 0] * end[:, 1] - xy[:, 1] * end[:, 0])
    if area_twice == 0 or np.any(np.linalg.norm(delta, axis=1) == 0):
        raise ValueError("Degenerate tap polygon")
    inward_normal = np.sign(area_twice) * np.column_stack((-delta[:, 1], delta[:, 0]))
    loads = ((pressure + np.roll(pressure, -1)) / 2) @ inward_normal
    components = {}
    for (name, (low, high)), value in zip(LOAD_BOUNDS_N_M.items(), loads, strict=True):
        components[name] = {"force_N_m": float(value), "measured_interval_N_m": [low, high],
                            "within_interval": bool(low <= value <= high)}
    return {"status": "passed" if all(c["within_interval"] for c in components.values()) else "failed",
            "components": components}


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    options = parser.add_mutually_exclusive_group()
    options.add_argument("--arm", choices=ARMS, help="Read an original historical numerical return")
    options.add_argument("--startup-window", type=int, choices=(751, 4413), help="Verify the original cold factor-0.5 MUR43 failure window")
    parser.add_argument("--candidate", type=Path, help="Read a versioned return authenticated by its issuing manifest")
    parser.add_argument("--candidate-sha256")
    parser.add_argument("--pressure-load", action="store_true",
                        help="Compare axial and pitchwise pressure forces with the public MUR43 tap intervals")
    args = parser.parse_args()
    tic = time.monotonic()
    try:
        if not (args.arm or args.candidate or args.startup_window) or (args.arm and args.candidate):
            raise ValueError("Choose an original arm, a candidate, or a cold startup window")
        if bool(args.candidate) != bool(args.candidate_sha256):
            raise ValueError("Provide the candidate index and its independent SHA-256 together")
        if args.startup_window:
            sys.path.insert(0, str(HERE))
            from startup_window import replay
            report, code = replay(args.startup_window, args.candidate, args.candidate_sha256, pressure_load, args.pressure_load)
            report["replay_seconds"] = time.monotonic() - tic
            print(json.dumps(report, indent=2, allow_nan=False))
            return code
        fixture = original()
        if args.candidate:
            arm, series, inputs = candidate(args.candidate, args.candidate_sha256, fixture)
        else:
            arm = args.arm
            record = fixture["arms"][arm]
            series = {"x": fixture["signed_arc_mm"][record["mesh_key"]], "y": record["wall_mach"]}
            inputs = {"micro3d.json": record["archive_sha256"]["micro3d.json"]}
        report = observe(fixture, arm, series)
        report.update(return_sha256=inputs, instrument_sheet_sha256=fixture["instrument_sheet_sha256"],
                      source="candidate" if args.candidate else "historical", fixture_sha256=FIXTURE_SHA)
        code = 0 if report["status"] == "complete" else 1
        if args.pressure_load:
            report["pressure_load"] = pressure_load(report["ports"])
            report["coverage_status"] = report["status"]
            report["status"] = report["pressure_load"]["status"]
            code = {"passed": 0, "failed": 1, "unavailable": 2}[report["status"]]
    except (OSError, EOFError, KeyError, TypeError, ValueError, IndexError) as ex:
        report, code = {"status": "unavailable", "reason": str(ex), "official_score_assessed": False}, 2
    report["elapsed_seconds"] = round(time.monotonic() - tic, 6)
    print(json.dumps(report, allow_nan=False, indent=2))
    return code


if __name__ == "__main__":
    sys.exit(main())
