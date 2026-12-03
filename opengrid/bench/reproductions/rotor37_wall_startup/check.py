"""Read one changed-clearance Rotor 37 initial field before any solver update."""

import argparse
import gzip
import json
import re
import struct
import sys
from pathlib import Path

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE.parent))
from rotor37_matched_thermal.extract import checked, need, volume

STATIONARY = {"shroud", "hub_static"}
WALLS = STATIONARY | {"blade", "hub"}
OPEN = {"inlet", "outlet", "hub_leak"}
OMEGA = (0.0, 0.0, 1799.99645)
ENVELOPE_ALLOWANCE = 1e-8  # m/s, as enrolled in attempt 46.
REFERENCE = "f876106e4682b54d3289cecbd7fa5b1137c027b43c292b457f8a7da9ba187227"
SAMPLE = "c794d6e8d0d5afb7bd93c4a5354fbc169e6f743b421e05a206fba55c826773a4"


def field_health(rows, xyz):
    import numpy as np

    invalid = 0
    minimum_density = low = high = None
    for start in range(0, len(rows), 65536):
        block = rows[start : start + 65536]
        need(np.array_equal(block[:, :3], xyz[start : start + len(block)]),
             "restart coordinates do not match their target global point IDs")
        rho = block[:, 3]
        eligible = np.isfinite(block).all(axis=1) & (rho > 0)
        valid = block[eligible]
        with np.errstate(over="ignore", invalid="ignore", divide="ignore"):
            t = 0.4 / 287.058 * (valid[:, 7] / valid[:, 3]
                - 0.5 * np.square(valid[:, 4:7] / valid[:, 3, None]).sum(axis=1))
        invalid += int(len(block) - np.count_nonzero((t >= 100) & (t < 1000)))
        finite_density = rho[np.isfinite(rho)]
        if len(finite_density):
            v = float(finite_density.min())
            minimum_density = v if minimum_density is None else min(minimum_density, v)
        finite_t = t[np.isfinite(t)]
        if len(finite_t):
            lo, hi = float(finite_t.min()), float(finite_t.max())
            low = lo if low is None else min(low, lo)
            high = hi if high is None else max(high, hi)
    return {"points": len(rows), "invalid_points": invalid, "minimum_density_kg_m3": minimum_density,
            "static_temperature_range_K": [low, high]}


def assess(rows, xyz, markers, reference, *, full):
    import numpy as np
    from opencad.sim.su2_carry_walls import signatures

    health = field_health(rows, xyz)
    labels = sorted(markers)
    signatures_by_id = signatures(markers, labels, WALLS, len(rows))
    limits = {tuple(entry["markers"]): entry for entry in reference["wall_groups"]}
    checks = []
    nstationary = nshared = failed_shared = 0
    for signature, ids in signatures_by_id.items():
        tags = tuple(name for i, name in enumerate(labels) if signature & (1 << i))
        need(tags in limits, "unexpected target wall membership")
        bound = limits[tags]
        if full:
            need(len(ids) == bound["points"], "wrong point count in target wall class")
        a = rows[ids]
        stationary = bool(STATIONARY.intersection(tags))
        shared = stationary and bool(OPEN.intersection(tags))
        nominal = 0.0 if stationary else np.cross(OMEGA, xyz[ids])
        with np.errstate(over="ignore", invalid="ignore", divide="ignore"):
            slip = np.linalg.norm(a[:, 4:7] / a[:, 3, None] - nominal, axis=1)
            grid = np.linalg.norm(a[:, 9:12] - nominal, axis=1)
        if stationary:
            velocity_ok = (a[:, 4:7] == 0).all(axis=1) & (a[:, 9:12] == 0).all(axis=1)
            nstationary += len(ids)
        else:
            velocity_ok = ((slip <= bound["fluid_max_m_s"] + ENVELOPE_ALLOWANCE)
                           & (grid <= bound["grid_max_m_s"] + ENVELOPE_ALLOWANCE))
        failed = int((~(velocity_ok & (a[:, 8] == 0))).sum())
        if shared:
            nshared += len(ids)
            failed_shared += failed
        checks.append({"markers": tags, "points": len(ids), "failed_points": failed,
                       "max_fluid_error_m_s": float(slip.max()) if np.isfinite(slip).all() else None,
                       "max_grid_error_m_s": float(grid.max()) if np.isfinite(grid).all() else None})
    need({tuple(c["markers"]) for c in checks} == set(limits), "incomplete wall class coverage")
    failed_walls = sum(c["failed_points"] for c in checks)
    return {"passed": health["invalid_points"] == 0 and failed_walls == 0,
            "scope": "whole target startup field" if full else "portable selected rows only",
            "matched_throughflow_or_temperature_assessed": False, "field_health": health,
            "wall_points": sum(c["points"] for c in checks), "failed_wall_points": failed_walls,
            "stationary_points": nstationary, "stationary_open_points": nshared,
            "failed_stationary_open_points": failed_shared, "wall_groups": checks}


def native(level, restart, pin, reference):
    from opencad.sim.su2_carry_walls import native_layout

    need(level and restart and isinstance(pin, str) and re.fullmatch(r"[0-9a-f]{64}", pin),
         "supply the target level, candidate restart and independent SHA-256")
    checked(restart, pin)
    for name, digest in reference["target_sha256"].items():
        checked(level / name, digest)
    markers = json.loads((level / "markers.json").read_bytes())
    xyz = native_layout(level, markers)
    rows = volume(restart, points=reference["target_points"])
    report = assess(rows, xyz, markers, reference, full=True)
    report["restart_sha256"] = pin
    report["target_sha256"] = reference["target_sha256"]
    return report


def sample(role, reference):
    import numpy as np

    with gzip.open(checked(HERE / "sample.json.gz", SAMPLE)) as stream:
        saved = json.load(stream)
    state = saved["restarts"][role]
    rows = np.frombuffer(bytes.fromhex("".join(state["rows"])), dtype="<f8").reshape(-1, 12)
    markers = {}
    for index, tags in enumerate(saved["markers"]):
        for tag in tags:
            markers.setdefault(tag, []).append(index)
    report = assess(rows, np.array(saved["xyz"]), markers, reference, full=False)
    report["parent_restart_sha256"] = state["restart_sha256"]
    return report


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--level", type=Path)
    parser.add_argument("--restart", type=Path)
    parser.add_argument("--restart-sha256")
    parser.add_argument("--sample", choices=("original", "repaired"))
    args = parser.parse_args()
    try:
        reference = json.loads(checked(HERE / "reference.json", REFERENCE).read_bytes())
        if args.sample:
            need(not any((args.level, args.restart, args.restart_sha256)), "select a sample or native inputs")
            report = sample(args.sample, reference)
        else:
            report = native(args.level, args.restart, args.restart_sha256, reference)
    except (OSError, ValueError, ImportError, struct.error) as exc:
        print(json.dumps({"status": "unavailable", "reason": str(exc)}))
        return 2
    print(json.dumps(report, allow_nan=False))
    return 0 if report["passed"] else 1


if __name__ == "__main__":
    sys.exit(main())
