"""Reduce a closed public coarse Rotor 37 station-4 acquisition to additive observations."""

from __future__ import annotations

import argparse
import csv
import hashlib
import json
import math
import re
import struct
from datetime import datetime
from pathlib import Path
from uuid import UUID

MESH = "50a26d7ef2db19f38a04e72e482bda72711ac616d7b16bcefe513336f80872f8"
DONOR = "67a0908bc9d12ec96640e932f77e917edbfdc36cad6b1314ac1b11c0bb1fee99"
DECK = "aae17984610e0b8a5af1a60aa8b041502384812225d3aae470fdefc786045110"
CARD = "07c0e801fbe194c2ada255a21261c5994d2bf9b1c06f30d2c166ebe96f9cb3ab"
HEADER = "854947172dabc8f5711f98a23f3d6ae6d9c6dbfe8dab378eaab196a31adcc354"
ORIGIN_HISTORY = "f2005599e7e05c78f45ffdfddc2a20de2d0739f0690959eb2051e70740ae4410"
DRIVER = "04368efae63ad52f39c03d27db3aa56e026ae08c8fb9cb9adc201f4a5ef427a0"
ORIGINAL_OCCURRENCE = "8d1762b0-8b80-53b2-9e6c-c61f566f8a16"
GUEST = "abf5b0f0bea3d4484636a56249f8938a9c5109f57c909b3772e6ad2eeb22a58e"
TEMPLATES = {
    "mesh.su2": MESH,
    "mesh.json": "e4018af553cff2c8cc80fe68314a368b2ce096c98a32ef54b5f61523902da6e3",
    "markers.json": "35b4a883ed1219b10ffdef99fa6da603a828b83ff92b556e716b982c4cf9f628",
    "peak/case.cfg": "9e164af72f61b09eb395b9264c4ff4fc9c0cc87192df25aac5d2b76aaa01ab22",
    "peak/warm.cfg": "b008031cd75990ee0c94cb3ab9bdc54f36efb04a2f5ab0f59c42088e57e20576",
}
HUB = "3096bbef860ed373341b4f4f54cabc552d9479b7529308eefc9ff1759c8cb715"
CENTERS = {"outer": 94.08602150537635, "middle": 50.89605734767025}
FIELDS = (
    "x",
    "y",
    "z",
    "Density",
    "Momentum_x",
    "Momentum_y",
    "Momentum_z",
    "Energy",
    "Nu_Tilde",
    "Grid_Velocity_x",
    "Grid_Velocity_y",
    "Grid_Velocity_z",
)
POINTS = 1_848_447


def need(ok, message):
    if not ok:
        raise ValueError(message)


def sha(path):
    with path.open("rb") as stream:
        return hashlib.file_digest(stream, "sha256").hexdigest()


def checked(path, digest):
    need(path.is_file() and sha(path) == digest, f"missing or changed native input: {path.name}")
    return path


def get(path):
    return json.loads(path.read_bytes())


def check_driver(source, occurrence):
    need(str(UUID(occurrence)) == occurrence, "noncanonical issue UUID")
    # The owner renders just the SIGTERM witness's occurrence into this source.
    call = f"wait_numbered(p,'{occurrence}')".encode("ascii")
    original = f"wait_numbered(p,'{ORIGINAL_OCCURRENCE}')".encode("ascii")
    need(source.count(call) == 1, "driver stop witness differs from the enrolled occurrence")
    need(hashlib.sha256(source.replace(call, original, 1)).hexdigest() == DRIVER, "changed native driver")


def pins(run, expected, mesh, issue):
    argv = issue["cmd"]
    need(
        argv[:2] == ["container", "run"]
        and argv[argv.index("--cpus") + 1] == "8"
        and "OPENCAD_RANKS=8" in argv
        and f"OPENCAD_PUBLIC_R37_THERMAL_OCCURRENCE={issue['occurrence']}" in argv
        and argv[-3:] == ["/audit/guest.py", "660", expected],
        "wrong native command or candidate ELF",
    )
    volumes = {}
    for i, token in enumerate(argv):
        if token == "-v":
            bits = argv[i + 1].split(":")
            need(len(bits) in (2, 3) and bits[1] not in volumes, "ambiguous guest mount")
            volumes[bits[1]] = bits

    def material(name, destination, digest):
        # The normal local guest overlays empty mountpoint placeholders with read-only files.
        # A transported return may materialize those exact bytes in the corresponding local path.
        binding = volumes.get(destination)
        if binding is not None:
            need(len(binding) == 3 and binding[2] == "ro", f"input mounted writable: {destination}")
            original = Path(binding[0])
            if original.is_file():
                return checked(original, digest)
        return checked(run / name, digest)

    need(mesh == MESH, "different public mesh for this registered radial operator")
    materials = {n: material(n, "/probe/" + n, v) for n, v in TEMPLATES.items()}
    material("peak/inlet_leak.dat", "/probe/peak/inlet_leak.dat", HUB)
    material("bin/SU2_CFD", "/opt/su2/bin/SU2_CFD", expected)
    material("previous/restart.dat", "/probe/previous/restart.dat", DONOR)
    material("audit/guest.py", "/audit/guest.py", GUEST)
    check_driver((run / "drive.py").read_bytes(), issue["occurrence"])
    checked(run / "peak/initial.dat", DONOR)
    checked(run / "peak/step.cfg", DECK)
    cards = get(run / "cases.json")["cases"]
    need(
        len(cards) == 2 and cards[0] == {"dir": "previous", "run": False, "p_out": 138363.414},
        "different start or case roster",
    )
    need(
        hashlib.sha256(json.dumps(cards[1], sort_keys=True, separators=(",", ":")).encode()).hexdigest() == CARD,
        "changed pressure, hub, rotor or stopping card",
    )
    return materials


def rank_witness(run, expected, issue):
    start = get(run / "rank-start.json")
    guest, exit_ = get(run / "guest.json"), get(run / "exit.json")
    need(
        exit_["code"] == guest["ret"] == 0 and exit_["fault"] is None and guest["fault"] is None,
        "native process failed or lacks a completed handback",
    )
    ids = {str(i) for i in range(8)}
    need(
        guest["all_eight_active"] is True
        and guest["elf_sha256"] == expected
        and datetime.fromisoformat(issue["start_utc"]).timestamp()
        <= start["epoch"]
        <= datetime.fromisoformat(exit_["end_utc"]).timestamp()
        and set(start["ranks"]) == set(guest["ranks"]) == ids
        and set(start["affinity"]) == set(guest["affinity"])
        and len(set(start["affinity"])) == 8,
        "missing eight executable-matched ranks",
    )
    pids = {}
    for k, a in start["ranks"].items():
        b = guest["ranks"][k]
        need(
            a["pid"] == b["pid"] > 0
            and a["first_ticks"] == b["first_ticks"] < a["ticks"] <= b["ticks"]
            and set(a["affinity"]) == set(b["affinity"]) == set(start["affinity"]),
            f"rank {k} custody mismatch",
        )
        pids[k] = a["pid"]
    need(len(set(pids.values())) == 8, "reused rank PID")
    return pids


def history(path):
    raw = path.read_bytes()
    lines = raw.splitlines(keepends=True)
    need(
        26 <= len(lines) <= 322 and all(line.endswith(b"\n") for line in lines),
        "incomplete or overlength native history",
    )
    need(hashlib.sha256(lines[0]).hexdigest() == HEADER, "different native history schema")
    table = csv.reader([s.decode("ascii") for s in lines], skipinitialspace=True)
    cols = [s.strip().strip('"') for s in next(table)]
    p, flow = [], []
    for n, row in enumerate(table):
        values = list(map(float, row))
        need(
            len(values) == len(cols)
            and all(map(math.isfinite, values))
            and values[cols.index("Inner_Iter")] == n
            and min(values[cols.index(k)] for k in ("MassFlowIn_1", "MassFlowOut_1", "PressureOut_1", "PressureIn_1"))
            > 0,
            f"invalid native update {n}",
        )
        p.append(values[cols.index("PressureOut_1")])
        flow.append(36 * values[cols.index("MassFlowIn_1")])
    return p[:25], flow, hashlib.sha256(b"".join(lines[:26])).hexdigest()


def station_faces(mesh):
    import numpy as np

    groups = {}
    with mesh.open("rb") as stream:
        for line in stream:
            if not line.startswith(b"MARKER_TAG="):
                continue
            side = line.split(b"=", 1)[1].strip().decode("ascii")
            if side not in ("inlet", "outlet"):
                continue
            count = next(stream).strip().split(b"=")
            need(
                side not in groups and count[0] == b"MARKER_ELEMS" and int(count[1]) == 8448,
                f"incomplete {side} marker",
            )
            cells = np.array([list(map(int, next(stream).split())) for _ in range(8448)])
            need(
                cells.shape == (8448, 5)
                and (cells[:, 0] == 9).all()
                and cells[:, 1:].min() >= 0
                and cells[:, 1:].max() < POINTS,
                "invalid public boundary connectivity",
            )
            groups[side] = cells[:, 1:]
            if len(groups) == 2:
                break
    need(len(groups) == 2, "missing native station markers")
    return groups


def surface_stats(path):
    import numpy as np

    from opencad.sim.su2 import read_tecplot_surface

    s, faces = read_tecplot_surface(path)
    xyz = np.column_stack([s[k] for k in "xyz"])
    v = np.column_stack([s["Velocity_" + k] for k in "xyz"])
    rho, temp, p = s["Density"], s["Temperature"], s["Pressure"]
    need(
        faces.ndim == 2 and faces.shape[1] == 4 and faces.min() >= 0 and faces.max() < len(xyz),
        "invalid native surface connectivity",
    )
    need(
        all(np.isfinite(a).all() for a in (xyz, v, rho, temp, p)) and min(temp.min(), p.min(), rho.min()) > 0,
        "nonphysical or nonfinite native surface",
    )
    t0 = temp + np.sum(v**2, axis=1) / (2 * 287.058 * 1.4 / 0.4)
    p0 = p * (t0 / temp) ** 3.5
    result = {"surface_sha256": sha(path), "groups": []}
    for side, z in (("inlet", -0.0419), ("outlet", 0.1067)):
        f = faces[np.all(np.abs(xyz[faces, 2] - z) < 5e-7, axis=1)]
        need(len(f) == 8448, "incomplete native station face roster")
        q = xyz[f]
        area = 0.5 * np.abs(np.cross(q[:, 2] - q[:, 0], q[:, 3] - q[:, 1])[:, 2])
        mass = area * rho[f].mean(1) * v[f, 2].mean(1)
        need(area.min() > 0 and mass.min() >= 0 and mass.sum() > 0, "invalid station flux")
        ft = t0[f].mean(1)
        result[side] = {"mass": float(mass.sum())}
        if side == "inlet":
            result[side].update(
                T0_mass_sum=float((mass * ft).sum()), P0_energy_sum=float((mass * p0[f].mean(1) ** (2 / 7)).sum())
            )
            continue
        span = (np.linalg.norm(q.mean(1)[:, :2], axis=1) * 1000 - 191.425576) * 100 / (240.919 - 191.425576)
        for band, center in CENTERS.items():
            for offset in np.linspace(-2.0, 2.0, 21):
                for width in (2.5, 5.0):
                    take = np.abs(span - center - offset) <= width / 2
                    result["groups"].append(
                        {
                            "station": band,
                            "width_pct": width,
                            "offset_pct": float(offset),
                            "count": int(take.sum()),
                            "area": float(area[take].sum()),
                            "mass": float(mass[take].sum()),
                            "area_T0_sum": float((area[take] * ft[take]).sum()),
                            "mass_T0_sum": float((mass[take] * ft[take]).sum()),
                        }
                    )
    return result


def volume(path, *, points=POINTS):
    import numpy as np

    with path.open("rb") as f:
        magic, nfield, npoint, *_ = struct.unpack("<5i", f.read(20))
        need((magic, nfield, npoint) == (535532, len(FIELDS), points), "incorrect native SA binary shape")
        labels = tuple(f.read(33).split(b"\0")[0].decode("ascii") for _ in range(nfield))
        need(
            labels == FIELDS and path.stat().st_size == f.tell() + 8 * nfield * npoint,
            "truncated or changed native variables",
        )
        return np.memmap(f, dtype="<f8", mode="r", offset=f.tell(), shape=(npoint, nfield))


def full_field(path, donor, marker, surf):
    import numpy as np

    data = volume(path)
    lo, hi, rmin = math.inf, -math.inf, math.inf
    for pos in range(0, POINTS, 65536):
        block = data[pos : pos + 65536]
        need(
            np.isfinite(block).all() and np.array_equal(block[:, :3], donor[pos : pos + 65536, :3]),
            "invalid field values or changed mesh coordinates",
        )
        rho = block[:, 3]
        need(rho.min() > 0, "nonpositive conserved density")
        t = 0.4 / 287.058 * (block[:, 7] / rho - 0.5 * np.square(block[:, 4:7] / rho[:, None]).sum(1))
        lo, hi, rmin = min(lo, float(t.min())), max(hi, float(t.max())), min(rmin, float(rho.min()))
    mass = {}
    for side in ("inlet", "outlet"):
        q = data[marker[side]]
        x = q[:, :, :3]
        a = 0.5 * np.cross(x[:, 2] - x[:, 0], x[:, 3] - x[:, 1])
        a[a[:, 2] < 0] *= -1
        rho = q[:, :, 3]
        velocity = q[:, :, 4:7] / rho[:, :, None]
        weights = rho.mean(1) * (a * velocity.mean(1)).sum(1)
        mass[side] = float(36 * weights.sum())
        need(abs(mass[side] - 36 * surf[side]["mass"]) < 1e-4, "conserved station mass disagrees with printed surface")
        speed2 = np.square(velocity).sum(axis=2)
        temp = 0.4 / 287.058 * (q[:, :, 7] / rho - 0.5 * speed2)
        face_t0 = (temp + speed2 / (2 * 287.058 * 1.4 / 0.4)).mean(1)
        if side == "inlet":
            inlet_t0 = np.average(face_t0, weights=weights)
            continue
        span = 100 * (1000 * np.linalg.norm(x.mean(1)[:, :2], axis=1) - 191.425576) / (240.919 - 191.425576)
        printed_inlet_t0 = surf["inlet"]["T0_mass_sum"] / surf["inlet"]["mass"]
        for group in surf["groups"]:
            if group["offset_pct"] != 0:
                continue
            take = np.abs(span - CENTERS[group["station"]]) <= group["width_pct"] / 2
            need(take.sum() == group["count"] > 0, "conserved/surface radial face counts differ")
            ratio = np.average(face_t0[take], weights=weights[take]) / inlet_t0
            printed = group["mass_T0_sum"] / group["mass"] / printed_inlet_t0
            need(abs(ratio - printed) < 1e-6, "conserved/surface radial thermal ratio differs")
    balance = abs(mass["inlet"] + 0.0505 - mass["outlet"]) / mass["inlet"]
    return {
        "minimum_temperature_K": lo,
        "maximum_temperature_K": hi,
        "minimum_density_kg_m3": rmin,
        "leak_adjusted_balance": balance,
        "points": POINTS,
        "restart_sha256": sha(path),
    }


def numbered(peak, stem, step, end):
    files = {}
    for f in peak.glob(stem + "_*.dat"):
        match = re.fullmatch(stem + r"_(\d{6})\.dat", f.name)
        need(match is not None, "unexpected " + stem + " checkpoint spelling")
        files[int(match[1])] = f
    need(set(files) == set(range(step, end + 1, step)) | {end}, "incomplete " + stem + " checkpoint roster")
    return files


def extract(run: Path, *, expected_elf: str, expected_mesh: str | None = None) -> dict:
    run = Path(run)
    peak = run / "peak"
    need(
        re.fullmatch(r"[0-9a-f]{64}", expected_elf) is not None,
        "must supply an independently expected executable SHA-256",
    )
    issue = get(run / "issue.json")
    need(
        all(re.fullmatch(r"[0-9a-f]{64}", issue[k]) for k in ("release", "registration")), "missing source registration"
    )
    occurrence = issue["occurrence"]
    files = pins(run, expected_elf, expected_mesh or MESH, issue)
    pids = rank_witness(run, expected_elf, issue)
    press, flow, prefix = history(peak / "history.csv")
    end = len(flow) - 1
    physical = list(run.glob("public-thermal-*.json"))
    need(len(physical) == 1, "need one terminal native recorder")
    witness = get(physical[0])
    need(
        witness["schema"]
        in ("opencad.local-eight-public-rotor-search-temperature/1", "opencad.public-rotor-search-temperature/1")
        and witness["occurrence"] == occurrence
        and witness["trial"] == 0
        and witness["ranks"] == 8
        and witness["history_rows"] == len(flow)
        and witness["history_sha256"] == sha(peak / "history.csv")
        and witness["outlet_pressure_Pa"] == 138805.228
        and witness["case_row_sha256"] == CARD
        and witness["executed_step_deck_sha256"] == DECK
        and witness["geometry_and_templates_sha256"] == TEMPLATES,
        "terminal recorder mismatches actual case/mesh/history",
    )
    control = get(run / "single-pass.json")
    need(
        control == witness["controller"]
        and control["p"] == 138805.228
        and control["start"] == 138363.414
        and control["code"] == 0
        and control["passes"] == 1
        and witness["retries_last_pass"] == 0,
        "wrong matched pressure occurrence",
    )
    measured = get(run / "pressure-response.json")
    positive = all(p > 138441.8858 for p in press[20:])
    need(
        measured["source_history_SHA256"] == ORIGIN_HISTORY
        and measured["exact_new_header_and_first_25_rows_sha256"] == prefix
        and measured["pressure_Pa"] == press[20:]
        and measured["propagated"] is positive,
        "inconsistent received pressure evidence",
    )
    surfaces, fields = numbered(peak, "surface_flow", 40, end), numbered(peak, "restart", 160, end)
    marker, donor = station_faces(files["mesh.su2"]), volume(peak / "initial.dat")
    records = []
    for i, surface in sorted(surfaces.items()):
        v = surface_stats(surface)
        v["index"] = i
        v["field_health"] = full_field(fields[i], donor, marker, v) if i in fields else None
        if i < end:
            note = get(run / f"station-{i:06d}.json")
            need(note["inner"] == i and note["surface_sha256"] == v["surface_sha256"], "station occurrence mismatch")
            if i in fields:
                need(note["restart_sha256"] == v["field_health"]["restart_sha256"], "station volume mismatch")
        records.append(v)
    health, surface_sha = records[-1]["field_health"], records[-1]["surface_sha256"]
    need(
        witness["thermal"]["surface_sha256"] == surface_sha == sha(peak / "surface_flow.dat")
        and sha(peak / "restart.dat") == health["restart_sha256"] == witness["volume_sha256"]
        and witness["volume_bytes"] == fields[end].stat().st_size
        and witness["surface_bytes"] == surfaces[end].stat().st_size,
        "incomplete terminal field pair",
    )
    request_file, delivery_file = run / "decision-request.json", run / "stop-delivered.json"
    sources = {
        name: sha(run / name)
        for name in (
            "issue.json",
            "cases.json",
            "rank-start.json",
            "guest.json",
            "exit.json",
            "drive.py",
            "peak/history.csv",
            "peak/log.su2",
            "peak/step.cfg",
            "single-pass.json",
            "pressure-response.json",
            physical[0].name,
        )
    }
    sources["guest_observer"] = GUEST
    sources.update({f"station-{i:06d}.json": sha(run / f"station-{i:06d}.json") for i in surfaces if i < end})
    request = get(request_file) if request_file.exists() else None
    acks = (peak / "log.su2").read_bytes().count(b"Interrupt signal (15) received")
    if request is None:
        need(positive and end == 320 and acks == 0 and not delivery_file.exists(), "unowned truncation or interrupt")
    else:
        sent = get(delivery_file)
        need(
            request["occurrence"] == occurrence
            and 0 <= request["inner"] < end
            and sent["request"] == request
            and sent["rank_pids"] == pids
            and acks == 8,
            "unbound or incomplete eight-rank stop",
        )
        if positive:
            need(
                request["reason"] in ("direct-nominal-flow", "steady-above-band", "steady-below-band")
                and request["inner"] in surfaces
                and request["surface_sha256"]
                == next(v["surface_sha256"] for v in records if v["index"] == request["inner"]),
                "stop lacks genuine surface anchor",
            )
        else:
            need(
                request["inner"] == 24
                and request["reason"] == "outlet-pressure-nonpropagating"
                and request["pressure_response_sha256"] == sources["pressure-response.json"],
                "wrong first-25 stop",
            )
        sources.update({f.name: sha(f) for f in (request_file, delivery_file)})
    return {
        "schema": "opengrid.rotor37.matched-thermal-native/1",
        "identity": {
            "elf_sha256": expected_elf,
            "mesh_sha256": MESH,
            "donor_sha256": DONOR,
            "deck_sha256": DECK,
            "case_row_sha256": CARD,
            "hub_profile_sha256": HUB,
            "occurrence": occurrence,
            "rank_pids": pids,
            "ranks": 8,
            "command": ["mpirun", "-np", "8", "SU2_CFD", "step.cfg"],
            "issue_command_sha256": hashlib.sha256(
                json.dumps(issue["cmd"], separators=(",", ":")).encode()
            ).hexdigest(),
            "fixed_pressure_Pa": 138805.228,
            "release_sha256": issue["release"],
            "registration_sha256": issue["registration"],
        },
        "sources": sources,
        "pressure_first25_pa": press,
        "history_inlet_kg_s": flow,
        "decision_request": request,
        "checkpoints": records,
        "terminal": {"index": end, "restart_sha256": health["restart_sha256"], "health": health},
    }


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--run", required=True, type=Path)
    parser.add_argument("--elf-sha256", required=True)
    args = parser.parse_args()
    print(json.dumps(extract(args.run, expected_elf=args.elf_sha256), allow_nan=False, separators=(",", ":")))
