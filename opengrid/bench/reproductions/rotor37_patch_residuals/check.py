"""Replay the five gas residuals on the measured Rotor 37 test patch."""

import argparse
import gzip
import hashlib
import json
import math
import re
import struct
import sys
from pathlib import Path

HERE = Path(__file__).resolve().parent
FIXTURE_SHA = "cc2e4b1caad19970c2a0c2b5086c3c99b10a39db89902f5d1a8b7a85ab0a9188"
ORDERS = ("ascending", "descending")
EQUATIONS = ("mass", "momentum_x", "momentum_y", "momentum_z", "energy")
QUIET = "375431"
NEIGHBORS = ("2644792", "2676556", "2676589", "2676590", "2676624", "2702560", "2708388")
QUIET_LIMIT = 3.5233833873941185e-13


def require(ok, message):
    if not ok:
        raise ValueError(message)


def digest(raw):
    return hashlib.sha256(raw).hexdigest()


def native_rows(raw, local_ids):
    """Check all eight local stencils and extract the signed right hand side."""
    lines = iter(raw.decode("ascii").splitlines())
    marker, occurrence, rank, ranks, count = next(lines).split()
    require(
        marker == "R37SPARSE1" and re.fullmatch("[0-9a-f]{32}", occurrence) and (rank, ranks) == ("0", "1"),
        "Unexpected native observation",
    )
    require(
        set(local_ids.values()) == {QUIET, *NEIGHBORS} and len(local_ids) == 8,
        "Expected the eight original point identities",
    )
    nodes, faces, seen = {}, {key: {} for key in local_ids}, set()
    rhs = {}
    for line in lines:
        kind, local, *fields = line.split()
        require(kind in ("N", "E"), "Unknown native record")
        if kind == "N":
            require(local not in seen, "Duplicate point")
            seen.add(local)
        if local not in local_ids:
            continue
        if kind == "E":
            neighbor, sign, *normal, before, after = fields
            require(
                len(normal) == 3
                and sign in ("-1", "1")
                and neighbor not in faces[local]
                and (before, after) == ("0", "0"),
                "Different native face or fallback branch",
            )
            xyz = tuple(map(float, normal))
            require(all(map(math.isfinite, xyz)) and math.hypot(*xyz) > 0, "Invalid face normal")
            faces[local][neighbor] = [int(sign), *xyz]
        else:
            v = list(map(float, fields))
            require(
                len(v) == 27
                and all(map(math.isfinite, v))
                and v[0] > 0
                and v[1] == 0
                and v[8] > 0
                and v[13] >= 0
                and v[20:25] == [0.0] * 5
                and v[25] >= 100
                and v[26] > 0,
                "Invalid thermodynamic or residual state",
            )
            nodes[local] = v[:8]
            rhs[local_ids[local]] = [-value for value in v[15:20]]
    require(
        len(seen) == int(count) and nodes.keys() == local_ids.keys() and all(len(rows) == 6 for rows in faces.values()),
        "Missing native points or faces",
    )
    geometry = json.dumps([nodes, faces], sort_keys=True, separators=(",", ":"), allow_nan=False).encode()
    return occurrence, digest(geometry), rhs


def squared(rows):
    require(
        rows.keys() == {QUIET, *NEIGHBORS} and all(len(v) == 5 and all(map(math.isfinite, v)) for v in rows.values()),
        "Wrong residual roster",
    )
    return [math.fsum(rows[key][i] ** 2 for key in NEIGHBORS) for i in range(5)]


def compare(states, arm, replacement=None):
    stock = states["U51"]
    base = squared(stock)
    require(all(x > 0 for x in base), "Zero baseline in a requested component")
    if arm == "two-step-contact":
        first, last = states["C1"], states["C2"]
        middle, final = squared(first), squared(last)
        components = [b <= a <= ref for a, b, ref in zip(middle, final, base, strict=True)]
        quiet = abs(last[QUIET][0]) <= min(QUIET_LIMIT, max(abs(states[k][QUIET][0]) for k in ("U50", "U51")))
        extra = {
            "first_squared_ratio_to_stock": dict(zip(EQUATIONS, (v / r for v, r in zip(middle, base)))),
            "first_quiet_mass_kg_s": first[QUIET][0],
            "entering_quiet_mass_kg_s": states["U50"][QUIET][0],
        }
    else:
        last = replacement if replacement is not None else states[arm]
        final = squared(last)
        components = [b < ref for b, ref in zip(final, base, strict=True)]
        quiet = struct.pack("!5d", *last[QUIET]) == struct.pack("!5d", *stock[QUIET])
        extra = {}
    return {
        "passed": all(components) and quiet,
        "quiet_control_passed": quiet,
        "quiet_mass_kg_s": last[QUIET][0],
        "stock_quiet_mass_kg_s": stock[QUIET][0],
        "failed_components": [k for k, ok in zip(EQUATIONS, components) if not ok],
        "squared_ratio_to_stock": dict(zip(EQUATIONS, (v / r for v, r in zip(final, base)))),
        **extra,
    }


def main(argv=None):
    p = argparse.ArgumentParser(description=__doc__)
    selection = p.add_mutually_exclusive_group()
    selection.add_argument(
        "--arm", choices=("two-step-contact", "masked_contact", "masked_five"), default="two-step-contact"
    )
    selection.add_argument(
        "--native",
        nargs=4,
        metavar=("ASC_FILE", "ASC_SHA", "DESC_FILE", "DESC_SHA"),
        help="Compare two independently identified native returns against their own stored controls",
    )
    args = p.parse_args(argv)
    try:
        raw = (HERE / "observations.json.gz").read_bytes()
        require(digest(raw) == FIXTURE_SHA, "Changed public patch fixture")
        fixture = json.loads(gzip.decompress(raw))
        arm = "new-native" if args.native else args.arm
        results, occurrences = {}, set()
        for index, order in enumerate(ORDERS):
            base = fixture[order]
            replacement = None
            if args.native:
                name, pin = args.native[2 * index : 2 * index + 2]
                raw = Path(name).read_bytes()
                require(digest(raw) == pin, "Native observation differs from supplied SHA")
                epoch, geometry, replacement = native_rows(raw, base["local_ids"])
                require(
                    geometry == base["geometry_sha256"] and epoch not in occurrences,
                    "Different patch geometry, wrong ordering or reused occurrence",
                )
                occurrences.add(epoch)
            results[order] = compare(base["states"], arm, replacement)
        report = {"arm": arm, "orders": results, "full_grid_assessed": False}
        code = int(not all(r["passed"] for r in results.values()))
    except (OSError, ValueError, TypeError, KeyError, StopIteration, OverflowError, EOFError) as exc:
        code, report = 2, {"unavailable": str(exc)}
    print(json.dumps(report, indent=2, allow_nan=False))
    return code


if __name__ == "__main__":
    sys.exit(main())
