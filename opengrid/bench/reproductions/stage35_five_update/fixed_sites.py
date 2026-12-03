"""Read the original physical blade locations on an independently verified relocated rotor."""

import argparse
import json
import math
import sys
from itertools import islice
from pathlib import Path
from zipfile import ZipFile

import numpy as np

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))
from stage35_five_update import check, fixed_site_custody, measure, two_ring_candidate, two_ring_twelve

ROTOR_FIELDS = measure.stage35_thermal.BASE_FIELDS + measure.stage35_thermal.GRID_VELOCITY


def sample(rows, site, original_xyz):
    """Interpolate the seven conserved quantities, then independently interpolate nodal temperature."""
    ids, weights = site["nodes"], np.asarray(site["weights"], dtype=float)
    check.need(
        len(ids) in (1, 4)
        and len(set(ids)) == len(ids)
        and all(type(i) is int and 0 <= i < len(rows) for i in ids)
        and weights.shape == (len(ids),)
        and np.isfinite(weights).all()
        and ((0 <= weights) & (weights <= 1)).all()
        and abs(weights.sum() - 1) < 2e-12,
        "Invalid interpolation nodes or weights",
    )
    native = rows[ids, :10]
    check.need(np.isfinite(native).all() and (native[:, 3] > 0).all(), "Nonfinite or invalid native state at receiver")
    distance = math.dist(weights @ native[:, :3], original_xyz)
    check.need(
        distance <= 1e-6 and math.isclose(distance, site["xyz_residual_m"], rel_tol=1e-7, abs_tol=2e-15),
        "Interpolation does not locate the registered physical site",
    )
    conserved = native[:, 3:10].copy()
    conserved[:, 5:7] *= conserved[:, 0, None]  # SU2 stores specific k and omega in these restart columns.

    def temperature(q):
        rho, mx, my, mz, energy, rhok, _ = q
        return 0.4 / 287.058 * ((energy - rhok) / rho - 0.5 * ((mx / rho) ** 2 + (my / rho) ** 2 + (mz / rho) ** 2))

    return {
        "conservative_K": float(temperature(weights @ conserved)),
        "temperature_interpolation_K": float(weights @ np.array([temperature(q) for q in conserved])),
        "xyz_residual_m": distance,
    }


def blade_support(mesh, sites):
    faces = {tuple(sorted(s["nodes"])) for s in sites.values() if len(s["nodes"]) == 4}
    vertices = {s["nodes"][0] for s in sites.values() if len(s["nodes"]) == 1}
    with mesh.open("rb") as stream:
        zone = None
        for line in stream:
            if line.startswith(b"IZONE="):
                zone = int(line.split(b"=")[1])
            if zone != 1 or line.strip() != b"MARKER_TAG= blade1":
                continue
            name, value = next(stream).split(b"=")
            check.need(name.strip() == b"MARKER_ELEMS", "Missing blade1 face count")
            count = int(value)
            for face in islice(stream, count):
                ns = list(map(int, face.split()))
                check.need(len(ns) == 5 and ns[0] == 9, "Unexpected native blade1 connectivity")
                vertices.difference_update(ns[1:])
                faces.discard(tuple(sorted(ns[1:])))
            check.need(not faces and not vertices, "Physical receiver is outside native blade1 connectivity")
            return
    raise ValueError("Missing rotor blade1 marker")


def bind_native_return(path, pin, transfer, transfer_pin):
    returned = check.read_json(check.checked(path, pin))
    issue = check.read_json(check.checked(path.parent / "issue.json", returned["issue_sha256"]))
    check.need(
        issue["sampling_manifest_sha256"] == returned["sampling_manifest_sha256"]
        and issue["inputs"]["../mesh.su2"] == transfer["candidate_mesh_sha256"]
        and issue["inputs"]["initial_0.dat"] == transfer["candidate_rotor"]["sha256"]
        and issue["inputs"]["initial_1.dat"] == transfer["stator"]["sha256"],
        "Different issued mesh, sampling or donor for this native return",
    )
    sampling = check.read_json(
        check.checked(path.parent.parent / "sampling.json", returned["sampling_manifest_sha256"])
    )
    check.need(
        sampling["source_receivers_sha256"] == transfer_pin
        and sampling["source_mesh_sha256"] == transfer["candidate_mesh_sha256"]
        and sampling["U0_rotor_sha256"] == transfer["candidate_rotor"]["sha256"]
        and sampling["U0_stator_sha256"] == transfer["stator"]["sha256"],
        "Different fixed receiver geometry or transfer at native issue",
    )
    return returned["native_output_sha256"]["restart_0.dat"]


def read(path, pin, field_path=None, field_sha256=None, return_path=None, return_sha256=None, *, check_thermal=False):
    packet = check.read_json(check.checked(path, pin))
    if "receiver_manifest" in packet:
        check.need(return_path is None and field_sha256 is None, "Conflicting native return evidence")
        base, returned = packet["receiver_manifest"], packet["native_return"]
        return_path, return_sha256 = path.parent / returned["path"], returned["sha256"]
        path = path.parent / base["path"]
        packet = check.read_json(check.checked(path, base["sha256"]))

    if check_thermal:
        check.need(return_path is not None and field_path is None, "Thermal screening needs a complete native return")

    def record(name):
        r = packet[name]
        return check.read_json(check.checked(path.parent / r["path"], r["sha256"]))

    geometry = record("geometry")
    verified = record("transfer")
    projection = record("projection")
    coords = two_ring_candidate.anchors()[0]
    with ZipFile(check.checked(two_ring_twelve.PACKET, two_ring_twelve.PACKET_SHA256)) as archive:
        source = json.loads(archive.read("issue.json"))["inputs"]
    sites = verified["physical_sampling"]
    check.need(
        verified["admitted"] is True
        and projection["source_mesh_sha256"] == source["../mesh.su2"]
        and projection["source_zone_sha256"] == [source[k] for k in two_ring_candidate.INPUT_FIELDS]
        and verified["source_rotor"]["sha256"] == source["initial_0.dat"]
        and projection["candidate_restart_sha256"]
        == [verified["candidate_rotor"]["sha256"], verified["stator"]["sha256"]]
        and verified["stator"]["sha256"] == source["initial_1.dat"]
        and verified["candidate_mesh_sha256"] == geometry["mesh_sha256"]
        and geometry["other_bytes_identical"] is True
        and sites.keys() == coords.keys() == projection["sampled_receiver"].keys(),
        "Different physical sites, mesh, admitted transfer or original donors",
    )
    if return_path is not None:
        field_sha256 = bind_native_return(return_path, return_sha256, verified, packet["transfer"]["sha256"])
    mesh = check.checked(path.parent / packet["mesh"], geometry["mesh_sha256"])
    blade_support(mesh, sites)
    initial_pin = verified["candidate_rotor"]["sha256"]
    field = check.checked(path.parent / packet["rotor_initial"], initial_pin)
    stator_initial = check.checked(path.parent / packet["stator_initial"], verified["stator"]["sha256"])
    points = verified["candidate_rotor"]["points"]
    initial = measure.native(field, ROTOR_FIELDS, points)
    endpoint = None
    if field_sha256 is not None:
        check.need(field_sha256 != initial_pin, "Starting field cannot serve as an independent return")
    if field_path is not None:
        endpoint = measure.native(check.checked(field_path, field_sha256), ROTOR_FIELDS, points)
        for begin in range(0, points, 65536):
            check.need(
                np.array_equal(initial[begin : begin + 65536, :3], endpoint[begin : begin + 65536, :3]),
                "Returned rotor field has different native coordinates",
            )
    point_ids = np.array(sorted({i for site in sites.values() for i in site["nodes"]}), dtype=np.int64)
    thermal_zones = [{}, {}] if check_thermal else None
    sparse = None
    if return_path is not None and endpoint is None:
        sparse = fixed_site_custody.read_rows(return_path.parent, field_sha256, field, initial, point_ids,
                                            thermal=thermal_zones[0] if check_thermal else None)
    observed, later = {}, {}
    for gid, site in sites.items():
        projected = projection["sampled_receiver"][gid]
        check.need(
            math.dist(coords[gid], projected["source_xyz_m"]) < 1e-12
            and any(
                owner["nodes"] == site["nodes"] and owner["weights"] == site["weights"] for owner in projected["owners"]
            ),
            "Different projected face or canonical coordinates at " + gid,
        )
        initial_read = sample(initial, site, coords[gid])
        for name, projection_key in (
            ("conservative_K", "fixed_position_conserved_interpolated_K"),
            ("temperature_interpolation_K", "temperature_interpolated_K"),
        ):
            check.need(
                all(
                    math.isclose(initial_read[name], x, rel_tol=1e-12, abs_tol=1e-10)
                    for x in (site[name], projected[projection_key])
                ),
                "Unreproduced starting temperature at " + gid,
            )
        observed[gid] = initial_read
        if endpoint is not None:
            later[gid] = sample(endpoint, site, coords[gid])
        elif sparse is not None:
            local = site | {"nodes": np.searchsorted(point_ids, site["nodes"]).tolist()}
            later[gid] = sample(sparse, local, coords[gid])
    recorded = None
    if return_path is not None:
        returned = check.read_json(check.checked(return_path, return_sha256))
        check.checked(return_path.parent / "custody.json", returned["custody"]["sha256"])
        near = set(coords) - {str(i) for i in measure.HEALTHY}
        profiles = returned["physical_frozen_sites"]
        check.need(profiles.keys() == near, "Incomplete reported physical trajectory")
        lengths = set()
        recorded = {}
        for gid, values in profiles.items():
            trace = values["conservative_K_by_update"]
            linear = values["interpolated_T_by_update_K"]
            crossing = next((i for i, v in enumerate(trace, 1) if v < check.FLOOR_K), None)
            check.need(
                len(trace) == len(linear) > 0
                and all(math.isfinite(v) for v in trace + linear)
                and values["stencil"] == sites[gid]
                and math.isclose(values["candidate_U0_fixed_K"], observed[gid]["conservative_K"], abs_tol=1e-8)
                and math.isclose(values["terminal_native_fixed_K"], later[gid]["conservative_K"], abs_tol=1e-8)
                and abs(trace[-1] - later[gid]["conservative_K"]) < 2e-6
                and abs(linear[-1] - later[gid]["temperature_interpolation_K"]) < 2e-6
                and crossing == values["first_fixed_below_floor"],
                "Different reported trajectory or terminal receiver " + gid,
            )
            recorded[gid] = {
                "conservative_K_by_update": trace,
                "nodal_temperature_interpolation_K_by_update": linear,
                "first_fixed_below_floor": crossing,
            }
            lengths.add(len(trace))
        check.need(len(lengths) == 1, "Unequal reported trajectory lengths")
    thermal = {}
    status = "measured"
    if check_thermal:
        from stage35_five_update import fixed_site_thermal

        stator = measure.native(stator_initial, measure.stage35_thermal.BASE_FIELDS, verified["stator"]["points"])
        fixed_site_custody.read_rows(return_path.parent, returned["native_output_sha256"]["restart_1.dat"],
                                   stator_initial, stator, np.array([], dtype=np.int64), zone=1, thermal=thermal_zones[1])
        sampling = check.read_json(check.checked(return_path.parent.parent / "sampling.json",
                                                returned["sampling_manifest_sha256"]))
        thermal["thermal_screen"] = fixed_site_thermal.assess(return_path.parent, returned, sampling, initial,
                                                            recorded, thermal_zones)
        status = "pass" if thermal["thermal_screen"]["passed"] else "fail"
    return {
        **thermal,
        "producer_reduced_trajectories": recorded,
        "status": status,
        "candidate_mesh_sha256": geometry["mesh_sha256"],
        "rotor_U0_sha256": initial_pin,
        "starting_field": observed,
        "additional_rotor_sha256": field_sha256,
        "additional_field": later or None,
        "native_return_sha256": return_sha256,
        "scope": "Temperatures at fixed physical blade locations in the supplied full rotor fields. A separate native history or return must establish elapsed updates and between-snapshot crossings.",
    }


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--candidate", type=Path, required=True)
    parser.add_argument("--measurements-sha256", required=True)
    parser.add_argument(
        "--rotor-field", type=Path, help="An independent full native rotor snapshot on the admitted mesh"
    )
    origins = parser.add_mutually_exclusive_group()
    origins.add_argument("--rotor-sha256", help="Independently recorded digest of an unlabelled native snapshot")
    origins.add_argument(
        "--native-return", type=Path, help="Native verified.json binding the issued inputs, probes and output"
    )
    parser.add_argument("--return-sha256", help="Independent digest of the supplied native return")
    parser.add_argument("--check-thermal", action="store_true",
                        help="Check both complete native fields and the observed temperatures at every returned update.")
    args = parser.parse_args()
    if bool(args.native_return) != bool(args.return_sha256) or (
        not args.native_return and bool(args.rotor_field) != bool(args.rotor_sha256)
    ):
        parser.error("Supply --rotor-field with --rotor-sha256, or --native-return with --return-sha256")
    try:
        report = read(
            args.candidate,
            args.measurements_sha256,
            args.rotor_field,
            args.rotor_sha256,
            args.native_return,
            args.return_sha256, check_thermal=args.check_thermal,
        )
    except (ValueError, KeyError, IndexError, TypeError, OSError) as error:
        print(json.dumps({"status": "unavailable", "reason": str(error)}))
        raise SystemExit(2)
    print(json.dumps(report, allow_nan=False, indent=2))
    if args.check_thermal:
        raise SystemExit(0 if report["thermal_screen"]["passed"] else 1)
