"""Read native terminal states and integrate the registered Stage 35 signed mass-flow planes."""

import math
import struct
import sys
from itertools import islice
from pathlib import Path

import numpy as np

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))
import stage35_thermal

ZONES = (("inlet", "mixout1", "hub_leak1"), ("mixin2", "outlet"))
BLADES = (36, 46)
SIGN = {"inlet": -1, "mixout1": 1, "hub_leak1": -1, "mixin2": -1, "outlet": 1}
COUNTS = (2541800, 1952157)
PROBES = (2406162, 2406416, 2406161)
HEALTHY = (529012, 1049721, 1570430)
PROBE_FIELDS = ("T", "P", "RHO", "U", "V", "W", "K", "OMEGA")


def need(ok, message):
    if not ok:
        raise ValueError(message)


def marker_faces(mesh):
    faces = {}
    zone = None
    with mesh.open("rb") as f:
        for line in f:
            if line.startswith(b"IZONE="):
                zone = int(line.split(b"=")[1]) - 1
                need(zone in (0, 1), "unexpected native zone")
            if not line.startswith(b"MARKER_TAG="):
                continue
            marker = line.split(b"=")[1].strip().decode()
            if zone is None or marker not in ZONES[zone]:
                continue
            label, count = next(f).split(b"=")
            need(label.strip() == b"MARKER_ELEMS" and marker not in faces, "ambiguous native flow plane")
            count = int(count)
            rows = np.loadtxt(islice(f, count), dtype=np.int64, ndmin=2)
            need(rows.shape == (count, 5) and count > 0 and np.all(rows[:, 0] == 9), "incomplete native quad plane")
            faces[marker] = rows[:, 1:]
    need(faces.keys() == SIGN.keys(), "missing native flow plane")
    return faces


def native(path, fields, expected_points):
    with path.open("rb") as f:
        magic, nvar, points, _, _ = struct.unpack("<5i", f.read(20))
        need((magic, nvar, points) == (535532, len(fields), expected_points), "wrong native zone or edition")
        names = tuple(f.read(33).split(b"\0")[0].decode() for _ in fields)
        offset = f.tell()
    need(names == fields and path.stat().st_size == offset + 8 * nvar * points, "wrong or truncated native fields")
    return np.memmap(path, dtype="<f8", mode="r", offset=offset, shape=(points, nvar))


def states(rows, ids):
    out = {}
    for i in ids:
        _, _, _, rho, mx, my, mz, energy, k, omega = rows[i, :10]
        if rho <= 0 or not np.isfinite(rows[i]).all():
            out[str(i)] = dict.fromkeys(PROBE_FIELDS, math.nan)
            continue
        vel = np.array([mx, my, mz]) / rho
        p = 0.4 * (energy - 0.5 * (mx * vel[0] + my * vel[1] + mz * vel[2]) - rho * k)
        out[str(i)] = dict(zip(PROBE_FIELDS, [p / (287.058 * rho), p, rho, *vel, k, omega], strict=True))
    return out


def signed_flow(name, zone, faces, rows):
    # Attempt 37 sums the four oriented median-dual vertex area contributions
    # on each native quadrilateral, using each vertex's own momentum and grid velocity.
    field = rows[faces]
    xyz = field[:, :, :3]
    center = xyz.mean(axis=1)[:, None, :]
    next_mid = 0.5 * (xyz + np.roll(xyz, -1, axis=1))
    prev_mid = 0.5 * (xyz + np.roll(xyz, 1, axis=1))
    area = 0.5 * (np.cross(next_mid - xyz, center - xyz) + np.cross(center - xyz, prev_mid - xyz))
    normal = area.sum(axis=1)
    if name == "hub_leak1":
        radial = center[:, 0].copy()
        radial[:, 2] = 0.0
        radial /= np.linalg.norm(radial, axis=1)[:, None]
        orientation = np.einsum("ij,ij->i", normal, radial) * SIGN[name]
    else:
        orientation = normal[:, 2] * SIGN[name]
    need(np.all(orientation > 0) or np.all(orientation < 0), "inconsistent native winding on " + name)
    area *= math.copysign(1.0, orientation[0])
    absolute = np.sum(area * field[:, :, 4:7], axis=2)
    grid = np.sum(area * field[:, :, 3, None] * field[:, :, 10:13], axis=2) if zone == 0 else 0.0
    factor = BLADES[zone] * SIGN[name]
    return {"absolute": float(factor * absolute.sum()), "relative": float(factor * (absolute - grid).sum())}


def measure(case, returns, *, expected_counts=COUNTS, probe_ids=PROBES, healthy_ids=HEALTHY, cold_sample_limit=0):
    faces = marker_faces(case.parent / "mesh.su2")
    zones = []
    planes = {}
    for z, labels in enumerate(ZONES):
        fields = stage35_thermal.BASE_FIELDS + (stage35_thermal.GRID_VELOCITY if z == 0 else ())
        name = f"restart_{z}.dat"
        thermal = stage35_thermal.scan(case / name, returns[name], fields)
        points = thermal["points"] if expected_counts is None else expected_counts[z]
        rows = native(case / name, fields, points)
        incoming = native(case / f"initial_{z}.dat", fields, points)
        invalid_sst = 0
        cold_sites = {}
        for start in range(0, len(rows), 32768):
            a = rows[start : start + 32768]
            need(
                np.array_equal(a[:, :3], incoming[start : start + len(a), :3]),
                "terminal coordinates differ from input edition",
            )
            invalid_sst += int(np.count_nonzero((a[:, 8] < 0) | (a[:, 9] <= 0)))
            if len(cold_sites) < cold_sample_limit:
                rho = a[:, 3]
                with np.errstate(all="ignore"):
                    kinetic = 0.5 * np.einsum("ij,ij->i", a[:, 4:7], a[:, 4:7]) / rho**2
                    temperatures = (a[:, 7] / rho - kinetic - a[:, 8]) * (0.4 / 287.058)
                hits = np.flatnonzero((rho > 0) & np.isfinite(temperatures) & (temperatures < stage35_thermal.FLOOR_K))
                for i in hits[:cold_sample_limit - len(cold_sites)]:
                    cold_sites[str(start + i)] = float(temperatures[i])
        thermal["invalid_sst_rows"] = invalid_sst
        if cold_sample_limit:
            thermal["cold_site_sample_K"] = cold_sites
        for label in labels:
            need(np.all((faces[label] >= 0) & (faces[label] < points)), "out-of-range native flow face on " + label)
            planes[label] = signed_flow(label, z, faces[label], rows)
        if z == 0:
            probes = states(rows, probe_ids)
            healthy = {i: {"p": v["P"], "T": v["T"], "rho": v["RHO"]} for i, v in states(rows, healthy_ids).items()}
        zones.append(thermal)
    return zones, planes, probes, healthy
