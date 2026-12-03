"""Reconstruct Stage 35 cap faces from the pre-crossing native U4 rotor rows and dual mesh metrics."""

import csv
import hashlib
import io
import json
import math
import struct
from pathlib import Path

from stage35_five_update.fine_candidate_abort import require

FIXTURE = Path(__file__).with_name("pre-crossing-cap.json")
FIXTURE_SHA256 = "d89675f7fd3702c6aa5a7b8668249df4036b3ea681c88f131083d4ab3626d9d6"
AP = {2406162: "AP1", 2406416: "AP2", 2406161: "AP3"}
DISTANT = (529012, 1049721, 1570430)
FIELDS = (
    "x",
    "y",
    "z",
    "Density",
    "Momentum_x",
    "Momentum_y",
    "Momentum_z",
    "Energy",
    "Turb_Kin_Energy",
    "Omega",
    "Grid_Velocity_x",
    "Grid_Velocity_y",
    "Grid_Velocity_z",
)
R_GAS = 287.058


def native_states(packet, coordinates):
    header = bytes.fromhex(packet["header_hex"])
    columns = [header[i : i + 33].split(b"\0")[0].decode() for i in range(20, len(header), 33)]
    require(
        len(header) == 449
        and tuple(columns) == FIELDS
        and struct.unpack("<5i", header[:20]) == (535532, 13, 2541800, 0, 0)
        and packet["source_bytes"] == 449 + 2541800 * 104,
        "Different native rotor field layout",
    )
    q = {}
    for gid, xyz in coordinates.items():
        values = struct.unpack("<13d", bytes.fromhex(packet["rows_hex"][str(gid)]))
        require(
            all(map(math.isfinite, values))
            and len(xyz) == 3
            and all(abs(a - b) < 2e-12 for a, b in zip(values[:3], xyz)),
            "Wrong native row or mesh point",
        )
        rho, energy, k = values[3], values[7], values[8]
        require(rho > 0, "Nonpositive native density")
        velocity = [v / rho for v in values[4:7]]
        pressure = (1.4 - 1.0) * (energy - 0.5 * math.fsum(v * v for v in values[4:7]) / rho - rho * k)
        require(pressure > 0, "Nonpositive native pressure")
        q[gid] = (pressure / (rho * R_GAS), *velocity, pressure, (energy + pressure) / rho)
    return q


def cap_edges(fixture):
    quads = [(int(k), q) for k, q in fixture["wall_quads_by_native_blade_ordinal"].items()]
    start, end = fixture["cap_quad_ordinals"]
    edges = set()
    for gid in (*AP, *DISTANT):
        touching = [(ordinal, q) for ordinal, q in quads if gid in q]
        require(len(touching) == 4 and all(len(set(q)) == 4 for _, q in touching), "Incomplete blade incidence")
        cap = [q for ordinal, q in touching if start <= ordinal < end]
        require(len(cap) == (4 if gid in AP else 0), "Wrong cap or protected blade point")
        neighbours = []
        for q in cap:
            k = q.index(gid)
            neighbours.extend((q[k - 1], q[(k + 1) % 4]))
        for other in set(neighbours):
            require(neighbours.count(other) == 2, "Incomplete pair of incident cap faces")
            edges.add(tuple(sorted((gid, other))))
    require(len(edges) == 10, "Expected ten distinct cap-interior edges")
    return sorted(edges)


def projected_face(center, peer, slope):
    jump = peer - center
    smooth = jump * jump + 1e-6
    return center + 0.5 * slope * (smooth + slope * jump) / (smooth + slope * slope)


def face_side(i, j, q, xyz, metrics):
    m = metrics[str(i)]
    normals = {int(k): v for k, v in m["outward_edge_area_m2"].items()}
    dx = [b - a for a, b in zip(xyz[i], xyz[j])]

    def dot(v):
        require(len(v) == 3, "Truncated mesh area vector")
        return math.fsum(a * b for a, b in zip(v, dx))

    require(j in normals and m["volume_m3"] > 0, "Missing physical edge or cell volume")
    projected = {k: dot(v) for k, v in normals.items()}
    wall = dot(m["inward_wall_area_m2"])
    face = []
    for c in range(5):
        value = q[i][c]
        flux = math.fsum(0.5 * (value + q[k][c]) * area for k, area in projected.items())
        face.append(projected_face(value, q[j][c], (flux - value * wall) / m["volume_m3"]))
    bounds = [(min(q[n][c] for n in (i, *normals)), max(q[n][c] for n in (i, *normals))) for c in (0, 4)]
    return q[i], face, bounds


def physical(pair):
    weights, enthalpies = [], []
    for center, face, _ in pair:
        if min(face[0], face[4]) <= 0:
            return False
        weights.append(math.sqrt(face[4] / (R_GAS * face[0])))
        delta_kinetic = 0.5 * math.fsum(face[i] ** 2 - center[i] ** 2 for i in (1, 2, 3))
        enthalpies.append(center[5] + (1.4 * R_GAS / (1.4 - 1.0)) * (face[0] - center[0]) + delta_kinetic)
    total = sum(weights)
    velocity = [sum(w * p[1][c] for w, p in zip(weights, pair)) / total for c in (1, 2, 3)]
    return sum(w * h for w, h in zip(weights, enthalpies)) / total > 0.5 * sum(v * v for v in velocity)


def limit_side(center, face, bounds):
    theta, readings = 1.0, {}
    for idx, name, (lo, hi) in zip((0, 4), ("T_K", "p_Pa"), bounds):
        node, value = center[idx], face[idx]
        require(lo <= node <= hi and math.isfinite(value), "Invalid thermodynamic stencil")
        if value < lo or value > hi:
            bound = lo if value < lo else hi
            theta = min(theta, (bound - node) / (value - node))
        readings[name] = {"lo": lo, "hi": hi, "face": value, "margin": min(value - lo, hi - value)}
    return {"theta": theta, **readings}


def overshoot_control():
    # Two opposing excursions on a synthetic admissible face. Native first order returns the node.
    center = (300.0, 0.0, 0.0, 0.0, 100000.0, 310000.0)
    other = (302.0, 0.0, 0.0, 0.0, 99600.0, 310000.0)
    bounds = ((299.95, 302.0), (99600.0, 100003.0))
    face = (projected_face(300.0, 302.0, -0.9), 0.0, 0.0, 0.0, projected_face(100000.0, 99600.0, 120.0))
    enabled = limit_side(center, face, bounds)
    require(
        physical(((center, face, bounds), (other, other, bounds)))
        and enabled["T_K"]["margin"] < 0
        and enabled["p_Pa"]["margin"] < 0
        and 0 < enabled["theta"] < 1,
        "Synthetic overshoot failed",
    )
    return {"enabled_theta": enabled["theta"], "first_order_theta": limit_side(center, center, bounds)["theta"]}


def replay(crossing, window, reference, path=FIXTURE):
    raw = path.read_bytes()
    require(hashlib.sha256(raw).hexdigest() == FIXTURE_SHA256, "Changed pre-crossing U4 fixture")
    fixture = json.loads(raw)
    sources, native = fixture["sources"], fixture["native"]
    wire = (json.dumps(native, sort_keys=True, indent=2) + "\n").encode()
    require(
        hashlib.sha256(wire).hexdigest() == sources["native_row_packet"]
        and sources["original_mesh"] == reference["input_sha256"]["../mesh.su2"],
        "Different native packet or mesh",
    )
    history = window["history_csv"].encode("ascii")
    require(
        hashlib.sha256(history).hexdigest() == sources["U5_original_history"]
        and hashlib.sha256(b"".join(history.splitlines(keepends=True)[:5])).hexdigest()
        == fixture["history_0_U4_sha256"]
        and crossing["first_failed_accepted_update"] == 5,
        "Different original five-update history",
    )
    table = csv.reader(io.StringIO(window["history_csv"]), skipinitialspace=True)
    headings = [name.strip() for name in next(table)]
    rotor_rows = [dict(zip(headings, row)) for row in table]
    edges = cap_edges(fixture)
    metrics = fixture["metrics"]
    ends = {gid for edge in edges for gid in edge}
    ring = ends | {int(k) for m in metrics.values() for k in m["outward_edge_area_m2"]}
    xyz = {int(k): v for k, v in fixture["mesh_coordinates_m"].items()}
    require(
        set(map(int, metrics)) == ends and len(ring) == 33 and set(xyz) == ring | set(DISTANT),
        "Incomplete native stencil or healthy controls",
    )
    q = native_states(native, xyz)
    for gid, label in AP.items():
        require(
            all(
                math.isclose(q[gid][c], float(rotor_rows[3][f"{label}_{name}"]), rel_tol=1e-8, abs_tol=2e-8)
                for c, name in ((0, "T"), (4, "P"))
            ),
            "Different accepted U4 native center",
        )
    faces = {}
    for i, j in edges:
        pair = [face_side(i, j, q, xyz, metrics), face_side(j, i, q, xyz, metrics)]
        admitted = physical(pair)
        sides = {}
        for gid, (center, face, bounds) in zip((i, j), pair):
            require(limit_side(center, center, bounds)["theta"] == 1.0, "First-order node outside its ring")
            sides[str(gid)] = limit_side(center, face if admitted else center, bounds)
        faces[f"{i}-{j}"] = {"raw_admissible": admitted, "sides": sides}
    sides = [s for f in faces.values() for s in f["sides"].values()]
    affected = [k for k, f in faces.items() if any(s["theta"] < 1.0 for s in f["sides"].values())]
    apex = crossing["stock_native_rows"]["AP1"]
    thermal_pass = apex["next_accepted_K"] >= crossing["temperature_floor_K"]
    return {
        "status": "pass" if thermal_pass else "fail",
        "evidence_verified": True,
        "temperature_floor_K": crossing["temperature_floor_K"],
        "stock_apex_U4_K": q[2406162][0],
        "stock_apex_U5_K": apex["next_accepted_K"],
        "stock_U5_temperature_passed": thermal_pass,
        "eligible_edges": len(faces),
        "eligible_sides": len(sides),
        "possibly_triggered_cap_edges": affected,
        "unmeasured_incoming_fallback_counters": True,
        "closest_margin": {k: min(s[k]["margin"] for s in sides) for k in ("T_K", "p_Pa")},
        "native_probe_sites": {str(i): {"probe": p, "T_K": q[i][0], "p_Pa": q[i][4]} for i, p in AP.items()},
        "protected_blade_sites": {str(i): {"T_K": q[i][0], "p_Pa": q[i][4], "eligible_edges": 0} for i in DISTANT},
        "faces": faces,
        "manufactured_control": overshoot_control(),
        "native_field_sha256": native["source_sha256"],
        "sources": sources,
    }
