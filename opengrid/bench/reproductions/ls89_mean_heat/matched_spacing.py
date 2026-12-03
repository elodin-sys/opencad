"""Replay two matched MUR235 heat profiles and their simultaneous engineering stability."""

import argparse
import csv
import gzip
import hashlib
import io
import json
import sys
from pathlib import Path
from types import SimpleNamespace

import numpy as np

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from ls89_mean_heat import blade_spacing, stability

FIXTURE = Path(__file__).with_name("matched-spacing-140.json.gz")
FIXTURE_SHA = "259d9e1604b61c9528dfe91b98092ac35523d6f99ed761f82542ae1eacf58cf0"
ROLES = ("middle", "fine")
UPDATES = (101, 2501, 3251, 4501)


def require(test, reason):
    if not test:
        raise ValueError(reason)


def load():
    raw = FIXTURE.read_bytes()
    require(hashlib.sha256(raw).hexdigest() == FIXTURE_SHA, "Different MUR235 matched-spacing fixture")
    return json.loads(gzip.decompress(raw))


def coverage(middle, fine):
    """Measure the length inside ±5% of the fine HTC on the full physical wall."""
    curves = []
    for profile in (middle, fine):
        x, h = (np.asarray(profile[k], dtype=float) for k in ("arc_mm", "htc_W_m2K"))
        require(
            x.ndim == 1
            and h.shape == x.shape
            and len(x) >= 2
            and np.isfinite(x).all()
            and np.isfinite(h).all()
            and (h >= 0).all()
            and (np.diff(x) > 0).all(),
            "Invalid blade heat profile",
        )
        curves.append((x, h))
    require(np.array_equal(curves[0][0][[0, -1]], curves[1][0][[0, -1]]), "Incomplete common blade coverage")
    x = np.union1d(curves[0][0], curves[1][0])
    m, f = (np.interp(x, xx, yy) for xx, yy in curves)
    x = blade_spacing.split_crossings(x, m - 1.05 * f, m - 0.95 * f, m - f)
    m, f = (np.interp(x, xx, yy) for xx, yy in curves)
    delta = m - f
    midpoint_m = 0.5 * (m[1:] + m[:-1])
    midpoint_f = 0.5 * (f[1:] + f[:-1])
    inside = (midpoint_m >= 0.95 * midpoint_f) & (midpoint_m <= 1.05 * midpoint_f)
    widths = np.diff(x)
    good = float(widths[inside].sum())
    total = float(x[-1] - x[0])
    return {
        "blade_length_mm": total,
        "within_5pct_mm": good,
        "outside_5pct_mm": float(widths[~inside].sum()),
        "within_5pct_percent": 100 * good / total,
        "whole_blade_within_5pct": bool(inside.all()),
        "mean_absolute_difference_W_m2K": float(np.trapezoid(abs(delta), x) / total),
    }


def intervals(common):
    updates = np.flatnonzero(common) + 1
    return [[int(s[0]), int(s[-1])] for s in np.split(updates, np.flatnonzero(np.diff(updates) != 1) + 1) if s.size]


def replay(records, updates, *, geometry=None):
    """Use the original indexed native rows, engineering windows and the two measured physical curves."""
    require(set(records) == set(ROLES) and updates, "Need two source-bound roles and at least one surface")
    geometry = load()["geometry"] if geometry is None else geometry
    masks, sources = {}, {}
    for role in ROLES:
        record = records[role]
        require(
            all(
                record["source"][key] == geometry[role][key]
                for key in ("run.cfg", "input/initial.dat", "input/mesh.su2")
            ),
            "Wrong mesh, starting field or convergence deck on a paired role",
        )
        columns = record["columns"]
        required = set(stability.REQUIRED)
        require(
            required.issubset(columns) and len({len(v) for v in columns.values()}) == 1, "Incomplete monitor columns"
        )
        rows = (dict(zip(columns, row, strict=True)) for row in zip(*columns.values(), strict=True))
        monitor = stability.assess_stability(rows)
        count = monitor["rows"]
        require(1 <= count <= 4501 and all(type(u) is int and 1 <= u <= count for u in updates), "Unavailable update")
        masks[role] = np.zeros(count, dtype=bool)
        for lo, hi in monitor["passing_intervals"]:
            masks[role][lo - 1 : hi] = True
        sources[role] = record["source"]
    common_length = min(max(updates), *(len(v) for v in masks.values()))
    joint = masks["middle"][:common_length] & masks["fine"][:common_length]
    result = {}
    for u in updates:
        profiles = [records[r]["profiles"][str(u)] for r in ROLES]
        require(all(p["update"] == u for p in profiles), "Different native surface updates")
        monitors = {}
        for role in ROLES:
            columns = records[role]["columns"]
            native = {name: columns[name][u - 1] for name in stability.MONITORS}
            eligible = u > stability.START_INDEX
            movement = None
            if eligible:
                heat = np.array(columns["HF"][u - stability.WINDOW - 1 : u])
                movement = float(np.sum(abs(np.diff(heat)) / np.maximum(abs(heat[1:]), 0.1)))
            monitors[role] = {
                "eligible": eligible,
                "native_cauchy": native,
                "heat_variation_fraction": movement,
                "four_native_cauchy_below_stop_limit": eligible and max(native.values()) < stability.NATIVE_LIMIT,
            }
        result[str(u)] = {
            **coverage(*profiles),
            "native_surface_sha256": {r: p["surface_sha256"] for r, p in zip(ROLES, profiles, strict=True)},
            "monitors": monitors,
            "engineering_stability": {r: bool(masks[r][u - 1]) for r in ROLES},
            "both_engineering_stable": bool(joint[u - 1]),
        }
    return {
        "case": "LS-89 public MUR235",
        "updates": result,
        "source": sources,
        "joint_engineering_intervals_inclusive": intervals(joint),
        "third_mesh_observed": False,
        "three_grid_uncertainty_established": False,
    }


def stored_file(folder, name, digests):
    path = folder / name
    with path.open("rb") as f:
        require(hashlib.file_digest(f, "sha256").hexdigest() == digests[name], "SHA-256 mismatch on " + name)
    return path


def decoded(path):
    with gzip.open(path, "rb") if path.suffix == ".gz" else path.open("rb") as stream:
        raw = stream.read(16 * 1024 * 1024 + 1)
    require(len(raw) <= 16 * 1024 * 1024, "Native return exceeds the 16 MiB per-file read limit")
    return raw


def read_columns(raw, count=None):
    table = csv.reader(io.StringIO(raw.decode()), skipinitialspace=True)
    header = [k.strip() for k in next(table, [])]
    keep = [*stability.REQUIRED, "Avg_Massflow(outlet)"]
    require(len(header) == len(set(header)) and set(keep).issubset(header), "Missing or duplicate native column")
    at = [header.index(k) for k in keep]
    columns = {k: [] for k in keep}
    for row in table:
        require(len(row) == len(header), "Truncated history row")
        for key, i in zip(keep, at, strict=True):
            columns[key].append(float(row[i]))
    length = len(columns["HF"])
    require(0 < length <= 4501 and (count is None or count <= length), "Mismatched native history and surface")
    return columns


def native_pair(index, digest, fixture):
    """Load two verified captures using the enrolled meshes, warm starts and physical deck."""
    from opencad.sim import su2

    raw = index.read_bytes()
    require(hashlib.sha256(raw).hexdigest() == digest.lower(), "Different candidate manifest")
    manifest = json.loads(raw)
    require(
        (manifest["case"], manifest["condition"]) == ("ls-89", "MUR235") and set(manifest["roles"]) == set(ROLES),
        "Different public experiment",
    )
    update = manifest["update"]
    require(type(update) is int and 1 <= update <= 4501, "Unsupported update")
    result = {}
    for role in ROLES:
        request, geometry = manifest["roles"][role], fixture["geometry"][role]
        folder = index.parent / request["directory"]
        files = request["files"]
        required = {k: geometry[k] for k in ("input/mesh.su2", "input/initial.dat", "run.cfg")}
        for name, expected in required.items():
            require(files[name] == expected, "Different enrolled mesh, seed or applied deck")
            stored_file(folder, name, files)
        guest = json.loads(stored_file(folder, "guest.json", files).read_bytes())
        cores = guest["advancing_after_first_history"]
        require(
            guest["returncode"] == 0
            and guest["timed_out"] is False
            and guest["mesh_sha256"] == required["input/mesh.su2"]
            and guest["elf_sha256"] == fixture["elf_sha256"]
            and set(cores) == {str(i) for i in range(15)}
            and len(set(cores.values())) == 15
            and guest["distinct_all_ranks_cpu_samples_during_history"] > 0,
            "Wrong solver, mesh, incomplete return or rank binding",
        )
        base = f"surface_flow_{update - 1:06d}.dat"
        selected = []
        for name in ("history.csv", base):
            choices = [p for p in (name, name + ".gz") if p in files]
            require(len(choices) == 1, "Ambiguous or missing selected return: " + name)
            selected.append(choices[0])
        require(set(files) == set(required).union(selected, {"guest.json"}), "Unexpected return manifest files")
        history, surface = (decoded(stored_file(folder, name, files)) for name in selected)
        columns = read_columns(history, update)
        fields, edges = su2.read_tecplot_surface(SimpleNamespace(read_text=surface.decode))
        xy = np.column_stack((fields["x"], fields["y"]))
        h = hashlib.sha256(xy.astype("<f8").tobytes() + edges.astype("<i8").tobytes()).hexdigest()
        require(h == geometry["surface_geometry_sha256"], "Different or incomplete native surface geometry")
        ids = np.asarray(geometry["chart_rows"], dtype=int)
        flux = fields["Heat_Flux"][ids]
        require(np.isfinite(flux).all(), "Nonfinite wall heat")
        native_heat = float(np.dot(flux[:-1], geometry["dual_length_m"]))
        # Native Heat_Flux uses seven significant digits; each value is uncertain by
        # at most 0.5 of its final printed digit. The enrolled #140 row guard adds 0.001 W/m.
        half_digit = 0.5 * 10.0 ** (np.floor(np.log10(np.maximum(abs(flux[:-1]), 1.0e-300))) - 6)
        allowance = float(np.dot(half_digit, geometry["dual_length_m"])) + 0.001
        require(
            abs(native_heat - columns["HF"][update - 1]) <= allowance,
            "Native surface does not match the selected heat row",
        )
        result[role] = {
            "source": {
                **required,
                "guest.json": files["guest.json"],
                "history_sha256": hashlib.sha256(history).hexdigest(),
            },
            "columns": columns,
            "profiles": {
                str(update): {
                    "update": update,
                    "arc_mm": geometry["arc_mm"],
                    "htc_W_m2K": abs(flux) / (413.3 - 301.15),
                    "surface_sha256": hashlib.sha256(surface).hexdigest(),
                }
            },
        }
    return replay(result, [update], geometry=fixture["geometry"])


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--candidate", type=Path, help="manifest for two authenticated native returns")
    parser.add_argument("--candidate-sha256", help="independently supplied manifest SHA-256")
    args = parser.parse_args()
    if bool(args.candidate) != bool(args.candidate_sha256):
        parser.error("--candidate and --candidate-sha256 must be supplied together")
    try:
        packet = load()
        result = (
            native_pair(args.candidate, args.candidate_sha256, packet)
            if args.candidate
            else replay(packet["roles"], list(UPDATES), geometry=packet["geometry"])
        )
        print(json.dumps(result, indent=2, allow_nan=False))
    except (KeyError, OSError, ValueError, IndexError, OverflowError, csv.Error) as e:
        parser.error(str(e))


if __name__ == "__main__":
    main()
