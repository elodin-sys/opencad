"""The second receipt edition must establish the arm, actual recipient and physical row."""
import copy
import hashlib
import json

import numpy as np
import pytest

from rotor37_wall_startup import one_update, periodic_receivers as pr


def packet_fixture():
    theta = np.deg2rad(10.)
    xyz = np.array([[1., 0., 0.], [1., 0., 1.], [np.cos(theta), np.sin(theta), 0.],
                    [np.cos(theta), np.sin(theta), 1.], [3., 4., 5.], [4., 5., 6.]])
    markers = {"hub_static": [4], "shroud": [], "hub": [], "blade": [0, 1, 2, 3, 4],
               "first": [0, 1], "second": [2, 3]}
    ranks = [dict(rank=i, mode="on", active=0, passive_moving=0, active_periodic=0,
                  stationary=0, owned_rows=0, moving_periodic_receivers=[]) for i in range(8)]
    # The inverse local marker (one) is eliminated by the packet from sender two.
    for point, rank, sender in [(0, 0, 2), (1, 1, 1), (2, 2, 0), (3, 1, 1)]:
        eliminated = point < 2
        r = ranks[rank]
        r["owned_rows"] += 1
        r["active"] += not eliminated
        r["active_periodic"] += not eliminated
        r["passive_moving"] += eliminated
        r["moving_periodic_receivers"].append(dict(global_id=point, local_periodic_index=1 if eliminated else 2,
                                                    sender_periodic_index=2 if eliminated else 1,
                                                    source_mpi_rank=sender, physically_eliminated=eliminated))
    ranks[3].update(owned_rows=2, stationary=1)
    return ranks, xyz, markers, "(first,second,0,0,0,0,0,10,0,0,0)", dict(
        verified_pairs=2, verified_global_vertices=4, cross_rank_pairs=1, max_geometry_error_m=0.)


def test_identify_remote_owned_receiver_and_protect_passive():
    ranks, *geometry = packet_fixture()
    assert pr.verify_geometry(ranks, *geometry)["cross_rank_pairs"] == 1
    ranks[0]["moving_periodic_receivers"][0]["source_mpi_rank"] = 1
    with pytest.raises(ValueError, match="sender MPI rank"):
        pr.verify_geometry(ranks, *geometry)


def test_reversed_physical_assignment_fails_even_with_consistent_counts():
    ranks, *geometry = packet_fixture()
    for rank in ranks:
        rank["active"], rank["passive_moving"] = rank["passive_moving"], rank["active"]
        rank["active_periodic"] = rank["active"]
        for row in rank["moving_periodic_receivers"]:
            row["physically_eliminated"] = not row["physically_eliminated"]
    with pytest.raises(ValueError, match="physical periodic receiver"):
        pr.verify_geometry(ranks, *geometry)


def test_bound_receipt_cannot_swap_arm_remove_packets_or_substitute_binary(tmp_path):
    dat = tmp_path / "peak"
    dat.mkdir()
    ranks, *geometry = packet_fixture()
    pins = {}
    for i, row in enumerate(ranks):
        name = f"moving-wall-row-r{i}.json"
        content = json.dumps(row).encode()
        (dat / name).write_bytes(content)
        pins[name] = hashlib.sha256(content).hexdigest()
    issue = dict(registration=pr.WITNESSED_REGISTRATION, seed=pr.STARTING_FIELDS["stock"],
                 elf=pr.WITNESSED_ELF, command=["-e", "R37_MOVING_WALL_ROW=on", pr.WITNESSED_ELF])
    issue_path = tmp_path / "issue.json"
    issue_path.write_text(json.dumps(issue))
    record = dict(admissible=True, registration=issue["registration"], source=issue["seed"],
                  native_guest={"elf_sha256": issue["elf"]}, matrix_per_rank=ranks,
                  independently_verified_seams=geometry[-1], evidence_sha256=pins)
    assert pr.witnessed(record) and pr.read_packets(dat, record, "stock") == ranks
    with pytest.raises(ValueError, match="wrong arm"):
        pr.read_packets(dat, record, "variant")
    stripped = {k:v for k,v in record.items() if k not in pr.EXTENSIONS}
    stripped["arm"] = "stock"
    with pytest.raises(ValueError, match="incomplete coupled-row receipt"):
        one_update.issue_inputs(dat, stripped, "stock")
    issue_path.write_text(json.dumps({**issue, "elf": "1" * 64}))
    with pytest.raises(ValueError, match="not issued"):
        pr.read_packets(dat, record, "stock")
    issue_path.write_text(json.dumps(issue))
    altered = copy.deepcopy(record)
    altered["matrix_per_rank"][0]["rank"] = 7
    with pytest.raises(ValueError, match="misattributed"):
        pr.read_packets(dat, altered, "stock")
    (dat / "moving-wall-row-r1.json").write_text("{}")
    with pytest.raises(ValueError, match="changed"):
        pr.read_packets(dat, record, "stock")
    del record["evidence_sha256"]["moving-wall-row-r1.json"]
    with pytest.raises(ValueError, match="incomplete coupled MPI"):
        pr.read_packets(dat, record, "stock")
