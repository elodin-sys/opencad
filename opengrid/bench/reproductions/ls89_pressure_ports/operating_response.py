"""Compare two public LS-89 operating settings on the original coarse pressure-port layout."""

import argparse
import csv
import hashlib
import json
import math
import re
import sys
from pathlib import Path

HERE = Path(__file__).resolve().parent
FIXTURE_SHA = "b269ada1e918f6d923f3706b28510ac79f41a7ce570745550a39c6d4506225b0"


def digest(data):
    return hashlib.sha256(data).hexdigest()


def read_surface(path):
    """Read one SU2 planar surface. Its signature permits different node and edge order."""
    return surface_fields(path.read_text())


def surface_fields(text, *, validate_flow=False):
    """Decode an uncompressed native planar surface and fingerprint its geometry."""
    lines = text.splitlines()
    variables = next((line for line in lines if line.startswith("VARIABLES")), "")
    if not variables:
        raise ValueError("Missing native surface variables")
    names = next(csv.reader([variables.split("=", 1)[1].strip()], skipinitialspace=True))
    if any(names.count(k) != 1 for k in ("x", "y", "Pressure")):
        raise ValueError("Expected x, y and static Pressure in the surface")
    zones = [i for i, line in enumerate(lines) if line.startswith("ZONE")]
    if len(zones) != 1:
        raise ValueError("Expected one planar surface zone")
    i = zones[0]
    head = re.fullmatch(r"ZONE\s+NODES=\s*(\d+),\s*ELEMENTS=\s*(\d+),\s*DATAPACKING=POINT,\s*ZONETYPE=FELINESEG\s*", lines[i])
    if not head:
        raise ValueError("Expected a point-packed line-element zone")
    n, e = map(int, head.groups())
    data = [s.split() for s in lines[i + 1:] if s.strip()]
    if n < 1 or len(data) != n + e:
        raise ValueError("Truncated surface")
    coords, pressures = [], {}
    ix, iy, ip = (names.index(k) for k in ("x", "y", "Pressure"))
    for row in data[:n]:
        if len(row) != len(names):
            raise ValueError("Truncated surface point")
        if validate_flow:
            numeric = dict(zip(names, map(float, row), strict=True))
            if not all(map(math.isfinite, numeric.values())) or min(numeric["Density"], numeric["Temperature"]) <= 0:
                raise ValueError("Nonphysical native surface field")
        x, y, p = (float(row[j]) for j in (ix, iy, ip))
        if not all(map(math.isfinite, (x, y, p))) or p <= 0 or (x, y) in pressures:
            raise ValueError("Duplicate coordinate or invalid static pressure")
        coords.append((x, y))
        pressures[x, y] = p
    edges = []
    for row in data[n:]:
        if len(row) != 2:
            raise ValueError("Expected two vertices per edge")
        a, b = map(int, row)
        if a == b or min(a, b) < 1 or max(a, b) > n:
            raise ValueError("Invalid edge indices")
        edges.append(sorted((coords[a - 1], coords[b - 1])))
    topology = json.dumps([sorted(coords), sorted(edges)], separators=(",", ":"), allow_nan=False).encode()
    return digest(topology), pressures


def force_bounds(ports_xy_m, bands):
    """Bound both components of the closed pressure integral, including coordinate rounding."""
    area2 = sum(x * ports_xy_m[(i + 1) % len(bands)][1] - y * ports_xy_m[(i + 1) % len(bands)][0]
                for i, (x, y) in enumerate(ports_xy_m))
    if area2 == 0:
        raise ValueError("Degenerate instrument polygon")
    sign = 1 if area2 > 0 else -1
    result = [[0.0, 0.0], [0.0, 0.0]]
    allowance = 0.0
    for i, (low, high) in enumerate(bands):
        j = (i + 1) % len(bands)
        before, after = ports_xy_m[i - 1], ports_xy_m[j]
        for component, weight in zip(result, (sign * (before[1] - after[1]) / 2, sign * (after[0] - before[0]) / 2)):
            component[0] += min(weight * low, weight * high)
            component[1] += max(weight * low, weight * high)
        allowance += 0.5e-6 / 2 * max(abs(bands[i - 1][0] - bands[j][1]), abs(bands[i - 1][1] - bands[j][0]))
    return [[a - allowance, b + allowance] for a, b in result]


def extent(values):
    return [min(values), max(values)]


def overlaps(a, b):
    return a[0] <= b[1] and b[0] <= a[1]


def compare(fixture, original, samples):
    ports = fixture["port_support"]
    low_p0, high_p0 = fixture["inlet_total_pa"]
    observed = fixture["measured"]
    force, changes, tap, guard = [], [], [], []
    for sample in samples:
        delta = [new - old for new, old in zip(sample, original, strict=True)]
        normalized = [new / high_p0 - old / low_p0 for new, old in zip(sample, original, strict=True)]
        def bands(values):
            return [extent([values[i] for i in port]) for port in ports]
        force.append(force_bounds(fixture["ports_xy_m"], bands(sample)))
        changes.append(force_bounds(fixture["ports_xy_m"], bands(delta)))
        ratios = bands(normalized)
        tap.append(ratios[fixture["primary_port"]])
        guard.append([overlaps(ratios[row["port"]], row["interval"]) for row in observed["control_changes"]])
    def union(intervals):
        return [min(v[0] for v in intervals), max(v[1] for v in intervals)]
    def components(groups):
        return [union(group) for group in zip(*groups, strict=True)]
    absolute = components(force)
    differential = components(changes)
    primary = union(tap)
    healthy = [all(rows) for rows in zip(*guard, strict=True)]
    result = {
        "snapshots": len(samples),
        "absolute_force_N_per_m": absolute,
        "minimum_absolute_underload_N_per_m": [max(0.0, m[0] - c[1]) for m, c in zip(observed["absolute"], absolute, strict=True)],
        "force_change_N_per_m": differential,
        "force_change_overlaps_experiment": [overlaps(c, m) for c, m in zip(differential, observed["changes"], strict=True)],
        "suction_tap_change": primary,
        "minimum_suction_change_shortfall": max(0.0, primary[0] - observed["primary"][1]),
        "healthy_pressure_taps_overlap_each_sample": healthy,
    }
    result["observed_disagreement"] = (any(not overlaps(c, m) for c, m in zip(absolute, observed["absolute"], strict=True))
                                       or not overlaps(primary, observed["primary"])
                                       or not all(result["force_change_overlaps_experiment"])
                                       or not all(healthy))
    return result


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--surface", type=Path, help="Compare one MUR45 SU2 surface on the original mesh with the saved MUR43 control")
    args = parser.parse_args(argv)
    try:
        raw = (HERE / "operating-response.json").read_bytes()
        if digest(raw) != FIXTURE_SHA:
            raise ValueError("The original port or pressure fixture changed")
        fixture = json.loads(raw)
        if args.surface:
            key, by_xy = read_surface(args.surface)
            if key != fixture["surface_topology_sha256"]:
                raise ValueError("The surface coordinates or connectivity differ from the original coarse mesh")
            samples = [[by_xy[tuple(xy)] for xy in fixture["sample_xy_m"]]]
            source = "individual surface supplied as MUR45; operating conditions and stationarity require independent verification"
        else:
            samples = fixture["high_pressures_pa"]
            source = "six archived MUR45 samples from continuation updates 501, 551, 601, 651, 701 and 751"
        report = compare(fixture, fixture["low_pressures_pa"], samples)
        report.update(source=source, measured=fixture["measured"])
        print(json.dumps(report, indent=2, allow_nan=False))
        return int(report["observed_disagreement"])
    except (OSError, KeyError, IndexError, StopIteration, TypeError, ValueError) as exc:
        print(json.dumps({"unavailable": str(exc)}))
        return 2


if __name__ == "__main__":
    sys.exit(main())
