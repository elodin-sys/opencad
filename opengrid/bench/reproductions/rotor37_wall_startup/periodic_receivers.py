"""Authenticate the coupled row's MPI witnesses and recover its physical periodic receivers."""
import json
import math

import numpy as np
from scipy.spatial import cKDTree

from rotor37_wall_startup import check as wall


STARTING_FIELDS = {
    "stock": "0744272bbde8185c9fac2f9f4d28a5812062238b31f0a6e0257cf1780d9ef080",
    "variant": "c1ff68bce9fd65c3276b76ef0c1e5b4202b34d451f46e5363de6c1e31c92e432",
}
WITNESSED_ELF = "054068d0c057cfcf5778293bc8f3f16a1a56c30854a85494aa83ddaa30d5b91e"
WITNESSED_REGISTRATION = "181fb2d6171c52c5c1007c33d19bd1da7df2b08af1e8c5b7d87b8d55c344920b"
EXTENSIONS = {"matrix_per_rank", "independently_verified_seams", "evidence_sha256"}


def witnessed(record):
    return (bool(EXTENSIONS.intersection(record)) or "arm" not in record
            or record.get("registration") == WITNESSED_REGISTRATION
            or record["native_guest"]["elf_sha256"] == WITNESSED_ELF)


def read_packets(directory, record, role):
    wall.need(EXTENSIONS <= record.keys(), "incomplete coupled-row receipt")
    issue = json.loads((directory.parent / "issue.json").read_bytes())
    guest = record["native_guest"]
    wall.need(issue["seed"] == record["source"] == STARTING_FIELDS[role], "wrong arm or changed starting field")
    wall.need(issue["elf"] == guest["elf_sha256"] and issue["registration"] == record["registration"]
              and issue["command"][-1] == issue["elf"] and "R37_MOVING_WALL_ROW=on" in issue["command"],
              "coupled row was not issued with this executable and registration")
    if record["registration"] == WITNESSED_REGISTRATION:
        wall.need(issue["elf"] == WITNESSED_ELF, "different executable for enrolled coupled rows")
    pins = record["evidence_sha256"]
    ranks = record["matrix_per_rank"]
    wall.need(len(ranks) == 8 and set(pins) == {f"moving-wall-row-r{i}.json" for i in range(8)},
              "incomplete coupled MPI rank evidence")
    for rank, report in enumerate(ranks):
        name = f"moving-wall-row-r{rank}.json"
        raw = json.loads(wall.checked(directory / name, pins[name]).read_bytes())
        wall.need(report == raw and raw["rank"] == rank and raw["mode"] == "on",
                  "misattributed coupled MPI rank evidence")
        counts = [raw[k] for k in ("active", "active_periodic", "passive_moving", "stationary", "owned_rows")]
        wall.need(all(type(k) is int and k >= 0 for k in counts) and raw["active_periodic"] <= raw["active"]
                  and raw["active"] + raw["stationary"] + raw["passive_moving"] <= raw["owned_rows"]
                  and len(raw["moving_periodic_receivers"]) == raw["active_periodic"] + raw["passive_moving"],
                  "inconsistent owned or periodic receiver counts")
    return ranks


def verify_geometry(ranks, xyz, markers, periodic, expected):
    """Pair global vertices by deck transform, then verify actual ownership, sender and matrix status."""
    parts = [s.strip() for s in periodic.strip("() ").split(",")]
    wall.need(len(parts) == 11 and parts[0] != parts[1], "expected one periodic marker pair")
    args = np.array(parts[2:], dtype=float)
    wall.need(np.all(np.isfinite(args)) and np.all(args[3:5] == 0), "unsupported periodic frame")
    stationary = set(markers["hub_static"]) | set(markers["shroud"])
    moving = (set(markers["blade"]) | set(markers["hub"])) - stationary
    first, second = [np.array(sorted(moving.intersection(markers[name])), dtype=int) for name in parts[:2]]
    wall.need(len(first) == len(second) >= 2 and not set(first).intersection(second), "ambiguous moving seam")
    angle = np.deg2rad(args[5])
    co, si = np.cos(angle), np.sin(angle)
    rotation = np.array([[co, -si, 0.], [si, co, 0.], [0., 0., 1.]])
    transformed = (xyz[first] - args[:3]) @ rotation.T + args[:3] + args[6:]
    distances, indices = cKDTree(xyz[second]).query(transformed, k=2)
    partners = second[indices[:, 0]]
    error = float(max(distances[:, 0]))
    wall.need(error < 1e-10 and np.all(distances[:, 1] > 2e-10) and len(set(partners)) == len(first),
              "ambiguous or mislocated global periodic partners")
    found = {}
    for rank in ranks:
        passive = 0
        for row in rank["moving_periodic_receivers"]:
            point = row["global_id"]
            wall.need(type(point) is int and point not in found, "duplicate or invalid owned receiver")
            found[point] = rank["rank"], row
            passive += row["physically_eliminated"] is True
        wall.need(passive == rank["passive_moving"], "rank's observed eliminated-row count differs")
    wall.need(set(found) == set(first) | set(second), "incomplete global periodic receiver coverage")
    remote = 0
    for point, partner in zip(first, partners):
        r1, a = found[point]
        r2, b = found[partner]
        for row, local, sender, eliminated in ((a, 1, 2, True), (b, 2, 1, False)):
            wall.need(row["local_periodic_index"] == local and row["sender_periodic_index"] == sender
                      and row["physically_eliminated"] is eliminated, "wrong physical periodic receiver")
        wall.need(a["source_mpi_rank"] == r2 and b["source_mpi_rank"] == r1, "wrong periodic sender MPI rank")
        remote += int(r1 != r2)
    wall.need(sum(r["active"] for r in ranks) == len(moving) - len(first)
              and sum(r["stationary"] for r in ranks) == len(stationary)
              and sum(r["owned_rows"] for r in ranks) == len(xyz), "incomplete native matrix-row coverage")
    counts = dict(verified_pairs=len(first), verified_global_vertices=len(found), cross_rank_pairs=remote)
    wall.need(all(expected.get(k) == v for k, v in counts.items())
              and math.isclose(expected["max_geometry_error_m"], error, abs_tol=1e-15),
              "independent periodic data disagree with signed receipt")
    return {**counts, "max_geometry_error_m": error}
