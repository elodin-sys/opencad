"""Terminal mesh-relative hub injection. Also runs standalone beside the generated SU2 driver."""
import csv
import hashlib
import json
import math
import os
import re
import shutil
import struct
from pathlib import Path


def _require(condition, reason):
    if not condition:
        raise ValueError(reason)


def _settings(path):
    options = {}
    for line in path.read_text().splitlines():
        key, equal, value = line.partition("%")[0].partition("=")
        if equal:
            options[key.strip()] = value.strip()
    return options


def _history(directory):
    digest = hashlib.sha256()
    with (directory / "history.csv").open("rb") as stream:
        header, last = stream.readline(), None
        digest.update(header)
        for line in stream:
            digest.update(line)
            if line.strip():
                last = line
    _require(b"Outer_Iter" in header and last is not None, "missing terminal multizone history rows")
    columns, values = ([x.strip() for x in next(csv.reader([line.decode()], skipinitialspace=True))] for line in (header, last))
    _require(len(columns) == len(set(columns)) == len(values), "ambiguous or incomplete terminal history row")
    return digest.hexdigest(), dict(zip(columns, values))


def _stage_balance(support, stations, row, injection):
    """Signed, same-row mass residual for normal axial ports. No time averaging."""
    try:
        counts = support["row_blade_counts"]
        _require(len(counts) >= 2 and all(type(n) is int and n > 0 for n in counts)
                 and counts[support["zone"]] == support["blade_count"], "missing row blade counts")
        n = len(counts)
        ports = ["inlet", *(s for i in range(1, n) for s in (f"mixout{i}", f"mixin{i + 1}")), "outlet"]
        _require(stations == ports, "unverified axial inlet and outlet marker order")
        time_iter, outer_iter = int(row["Time_Iter"]), int(row["Outer_Iter"])
        _require(min(time_iter, outer_iter) >= 0, "invalid terminal iteration")
        inlet = counts[0] * float(row[f"MassFlowIn_1[{n - 1}]"])
        outlet = counts[-1] * float(row[f"MassFlowOut_{n}[{n - 1}]"])
        _require(inlet != 0, "zero terminal inlet flow")
        residual = outlet - inlet - injection
        percent = 100 * residual / inlet
        _require(all(map(math.isfinite, (inlet, outlet, residual, percent))), "nonfinite terminal station balance")
        return {"status": "measured", "time_iter": time_iter, "outer_iter": outer_iter, "station_markers": stations,
                "row_blade_counts": counts, "inlet_kg_s": inlet, "outlet_kg_s": outlet, "out_minus_in_minus_hub_kg_s": residual,
                "percent_of_inlet": percent}
    except (KeyError, ValueError, TypeError, IndexError, OverflowError) as exc:
        return {"status": "unavailable", "reason": str(exc)}


def geometry(zone, blade_count, zones, markers):
    """Existing sorted SU2 zone-local marker roster and matching inward nodal area vectors."""
    marker = f"hub_leak{zone + 1}"
    strip = zones[zone].get("leak") or {}
    return {"zone": zone, "marker": marker, "blade_count": blade_count, "row_blade_counts": [z.get("blade_count") for z in zones],
            "node_ids": markers.get(marker), **({"geometry_error": strip["hub_area_unavailable"]} if strip.get("hub_area_unavailable") else {}),
            "xyz": strip.get("xyz"), "dual_normals_m2": strip.get("dual_normals_m2")}


def recover_normals(level, zone, strip, origin, axis, kernel):
    """Recover an old host mesh's missing area vectors from its registered native hub quads."""
    import mmap

    import numpy as np

    if strip.get("dual_normals_m2") is not None:
        return
    marker = f"hub_leak{zone + 1}"
    try:
        ids = np.asarray(json.loads((level / "markers.json").read_bytes())[marker])
        xyz = np.asarray(strip["xyz"], float)
        _require(ids.ndim == 1 and ids.size > 0 and np.issubdtype(ids.dtype, np.integer) and ids[0] >= 0
                 and np.all(np.diff(ids) > 0) and xyz.shape == (ids.size, 3) and np.isfinite(xyz).all(),
                 "invalid saved hub marker roster")
        point_file = level / f"points_{zone}.npy"
        if point_file.exists():
            points = np.load(point_file, allow_pickle=False, mmap_mode="r")
            _require(np.array_equal(points[ids], xyz), "original zone coordinates differ from hub marker")
        with (level / "mesh.su2").open("rb") as stream, mmap.mmap(stream.fileno(), 0, access=mmap.ACCESS_READ) as mesh:
            pos = mesh.find(b"\nMARKER_TAG= " + marker.encode() + b"\n")
            _require(pos >= 0, "missing native hub marker")
            zone_pos = mesh.rfind(b"\nIZONE=", 0, pos)
            _require(zone_pos >= 0, "missing native SU2 zone")
            mesh.seek(zone_pos + 1)
            _require(int(mesh.readline().split(b"=")[1]) == zone + 1, "wrong native zone for hub marker")
            mesh.seek(pos + 1)
            mesh.readline()
            key, raw_count = mesh.readline().split(b"=")
            count = int(raw_count)
            _require(key.strip() == b"MARKER_ELEMS" and 0 < count == strip["faces"], "hub face count differs")
            faces = np.array([mesh.readline().split() for _ in range(count)], dtype=np.int64)
        _require(faces.shape == (count, 5) and np.all(faces[:, 0] == 9), "invalid native hub quadrilaterals")
        vertices, local = np.unique(faces[:, 1:], return_inverse=True)
        _require(np.array_equal(vertices, ids), "original hub faces differ from the saved marker roster")
        normals = np.asarray(kernel(xyz, local.reshape(count, 4), origin, axis))
        _require(normals.shape == xyz.shape and np.isfinite(normals).all() and np.all(np.any(normals, axis=1)),
                 "invalid native hub dual areas")
        strip["dual_normals_m2"] = normals.tolist()
    except (OSError, KeyError, IndexError, TypeError, ValueError, OverflowError) as exc:
        strip["hub_area_unavailable"] = str(exc)


def stage(level, zone, blade_count, zones):
    """Stage the standalone guest reader and its small hub-only subset of mesh metadata."""
    shutil.copyfile(__file__, level / "su2_leak_endpoint.py")
    try:
        markers = json.loads((level / "markers.json").read_bytes())
        _require(isinstance(markers, dict), "invalid marker roster")
    except (OSError, ValueError):
        markers = {}
    return geometry(zone, blade_count, zones, markers)


def capture(directory, support):
    """Read only the hub vertices of the winning zone restart. Positive flux enters the full annulus."""
    directory = Path(directory)
    try:
        zone, count, marker = (support[k] for k in ("zone", "blade_count", "marker"))
        _require(type(zone) is int and zone >= 0 and type(count) is int and count > 0, "invalid zone or blade count")
        _require(marker == f"hub_leak{zone + 1}", "unexpected injection marker")
        master = _settings(directory / "run.cfg")
        zones = [name.strip() for name in master.get("CONFIG_LIST", "").strip("() ").split(",")]
        _require(master.get("MULTIZONE") == "YES" and zone < len(zones), "missing multizone deck")
        name = zones[zone]
        _require(name and Path(name).name == name, "invalid zone deck")
        deck = {**master, **_settings(directory / name)}
        _require(deck.get("SYSTEM_MEASUREMENTS", "SI") == "SI" and deck.get("REF_DIMENSIONALIZATION") == "DIMENSIONAL",
                 "dimensional SI fields required")
        _require(deck.get("GRID_MOVEMENT") == "ROTATING_FRAME", "rotating zone required")
        _require(marker in [s.strip() for s in deck.get("MARKER_INLET", "").strip("() ").split(",")],
                 "hub marker absent from inlet deck")
        ids, xyz, normals = (support.get(k) for k in ("node_ids", "xyz", "dual_normals_m2"))
        _require(ids is not None and xyz is not None and normals is not None
                 and len(ids) > 0 and len(ids) == len(xyz) == len(normals), support.get("geometry_error") or "incomplete hub marker geometry")
        fields = ("x", "y", "z", "Density", "Momentum_x", "Momentum_y", "Momentum_z",
                  "Grid_Velocity_x", "Grid_Velocity_y", "Grid_Velocity_z")
        digest = hashlib.sha256()
        terms = []
        with (directory / f"restart_{zone}.dat").open("rb") as stream:
            header = stream.read(20)
            magic, nfields, npoints, _, _ = struct.unpack("<5i", header)
            _require(magic == 535532 and nfields >= len(fields) and npoints > 0 and
                     os.fstat(stream.fileno()).st_size == 20 + 33 * nfields + 8 * nfields * npoints,
                     "invalid native restart dimensions")
            names = [stream.read(33).split(b"\0")[0].decode("ascii") for _ in range(nfields)]
            _require(len(set(names)) == nfields and all(f in names for f in fields), "missing or duplicate native fields")
            columns = [names.index(f) for f in fields]
            offset = stream.tell()
            row = struct.Struct(f"<{nfields}d")
            previous = -1
            for node, point, area in zip(ids, xyz, normals):
                _require(type(node) is int and previous < node < npoints, "invalid or unsorted hub vertex")
                previous = node
                _require(len(point) == len(area) == 3 and all(math.isfinite(x) for x in (*point, *area))
                         and any(area), "invalid hub coordinate or area vector")
                stream.seek(offset + row.size * node)
                values = row.unpack(stream.read(row.size))
                x, y, z, rho, mx, my, mz, gx, gy, gz = [values[i] for i in columns]
                _require(all(map(math.isfinite, (x, y, z, rho, mx, my, mz, gx, gy, gz))) and rho > 0,
                         "nonfinite native marker data or nonpositive density")
                _require(all(math.isclose(v, q, rel_tol=1e-12, abs_tol=1e-12) for v, q in zip((x, y, z), point)),
                         "native coordinates differ from the hub marker")
                terms.append(math.fsum((m - rho * g) * a for m, g, a in zip((mx, my, mz), (gx, gy, gz), area)))
                digest.update(struct.pack("<q13d", node, x, y, z, rho, mx, my, mz, gx, gy, gz, *area))
        flow = count * math.fsum(terms)
        _require(math.isfinite(flow), "nonfinite integrated mass flow")
        history_sha, final = _history(directory)
        kinds = master.get("TURBOMACHINERY_KIND", "").strip("() ").replace(",", " ").split()
        stations = ([s.strip() for s in master.get("MARKER_TURBOMACHINERY", "").strip("() ").split(",")]
                    if kinds == ["AXIAL"] * len(zones) and len(zones) == len(support.get("row_blade_counts") or []) else None)
        return {"status": "measured", "marker": marker, "zone": zone, "blade_count": count, "vertices": len(ids),
                "mass_flow_kg_s": flow, "marker_sample_sha256": digest.hexdigest(), "history_sha256": history_sha,
                "stage_mass_balance": _stage_balance(support, stations, final, flow)}
    except (OSError, KeyError, IndexError, TypeError, ValueError, OverflowError, struct.error, csv.Error) as exc:
        return {"status": "unavailable", "reason": str(exc)}


def reported(directory, done, key, support):
    """Verify the guest receipt belongs to the retained terminal history before reporting it on a fresh or cached run."""
    if type(done.get("code")) is not int or done["code"] != 0 or done.get("unresolved"):
        return {"status": "unavailable", "reason": "no successful terminal solve"}
    result = done.get("hub_injection_endpoint")
    if not isinstance(result, dict):
        return {"status": "unavailable", "reason": "terminal injection was not recorded"}
    if result.get("status") == "unavailable":
        return result
    try:
        _require(result.get("status") == "measured" and isinstance(key, str) and key and result["solve_key"] == key
                 and result["marker"] == support["marker"], "terminal injection receipt does not match this case")
        _require(all(type(result[k]) is int and result[k] == support[k] for k in ("zone", "blade_count"))
                 and result["zone"] >= 0 and result["blade_count"] > 0 and type(result["vertices"]) is int
                 and result["vertices"] == len(support["node_ids"]) == len(support["xyz"]) == len(support["dual_normals_m2"]) > 0,
                 "invalid terminal injection dimensions")
        _require(type(result["mass_flow_kg_s"]) in (float, int) and math.isfinite(result["mass_flow_kg_s"])
                 and all(re.fullmatch(r"[0-9a-f]{64}", result[k]) for k in ("marker_sample_sha256", "history_sha256")),
                 "incomplete terminal injection measurement")
        directory = Path(directory)
        if (directory / f"restart_{result['zone']}.dat").exists():
            current = capture(directory, support)
            _require(all(current.get(k) == result[k] for k in ("marker_sample_sha256", "history_sha256", "mass_flow_kg_s")),
                     "retained terminal field or history differs from the measurement")
            balance = current["stage_mass_balance"]
        else:
            digest, final = _history(directory)
            _require(result["history_sha256"] == digest, "retained terminal history changed")
            saved = result.get("stage_mass_balance") or {}
            balance = _stage_balance(support, saved.get("station_markers") if isinstance(saved, dict) else None,
                                     final, result["mass_flow_kg_s"])
        if json.dumps(balance, sort_keys=True) != json.dumps(result.get("stage_mass_balance"), sort_keys=True):
            balance = {"status": "unavailable", "reason": "terminal station receipt does not match the verified endpoint"}
    except (OSError, KeyError, TypeError, ValueError, OverflowError, csv.Error) as exc:
        return {"status": "unavailable", "reason": str(exc)}
    return {**result, "stage_mass_balance": balance}
