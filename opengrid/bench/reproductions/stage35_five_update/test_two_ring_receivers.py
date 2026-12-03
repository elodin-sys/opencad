import hashlib
import json
import sys
from pathlib import Path

import numpy as np
import pytest

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))
from stage35_five_update import check, fixed_sites, two_ring_candidate
from stage35_five_update import two_ring_wall_match as wall


def test_issued_pair_uses_distinct_solvers_and_occurrences():
    reference = json.loads(check.checked(check.HERE / "reference.json", check.REFERENCE).read_bytes())["historical_37"]
    stock = {"elf": reference["stock"]["elf_sha256"]}
    elf = reference["on"]["elf_sha256"]
    staged = {
        "binary": elf,
        "stock": "stock return",
        "optional_mode_off": reference["off"]["sha256"]["receipt.json"],
        "mode_on_witness": reference["on"]["sha256"]["case/wall-ranks.json"],
    }
    comp = {"elf": elf, "issue": "candidate occurrence", "same_mesh_stock_observations_sha256": staged["stock"]}
    wall.check_editions(reference, stock, "stock occurrence", comp, staged, "stock return")
    with pytest.raises(ValueError, match="Same native occurrence"):
        wall.check_editions(reference, stock, comp["issue"], comp, staged, "stock return")
    with pytest.raises(ValueError, match="solver"):
        wall.check_editions(reference, stock, "stock occurrence", comp | {"elf": stock["elf"]}, staged, "stock return")
    with pytest.raises(ValueError, match="untreated return"):
        wall.check_editions(
            reference, stock, "stock occurrence", comp, staged | {"stock": "other return"}, "stock return"
        )


def test_matched_donor_and_physics_accept_only_passive_probes(tmp_path):
    stock, case = tmp_path / "stock", tmp_path / "treated"
    stock.mkdir()
    case.mkdir()
    coords = two_ring_candidate.anchors()[0]
    base = "SOLVER=RANS\nCUSTOM_OUTPUTS= 'AP1_T : Probe{TEMPERATURE}[0, 0, 0]'\n"
    additions = "".join(
        f"; AP{i}_T : Probe{{TEMPERATURE}}[{', '.join(format(x, '.17g') for x in coords[str(gid)])}]"
        for i, gid in enumerate(wall.EXTRA_SITES, 4)
    )
    zone = "zone_1_warm.cfg"
    (stock / zone).write_text(base)
    (case / zone).write_text(base[:-2] + additions + "'\n")
    (case / "initial_0.dat").write_bytes(b"same transferred rotor")

    def digest(p):
        return hashlib.sha256(p.read_bytes()).hexdigest()

    original = {zone: digest(stock / zone), "initial_0.dat": digest(case / "initial_0.dat")}
    issued = original | {zone: digest(case / zone)}
    assert wall.same_input_pair(original, original, issued, stock, case, coords) == wall.EXTRA_SITES
    with pytest.raises(ValueError, match="transfer"):
        wall.same_input_pair(original, original | {"initial_0.dat": "other"}, issued, stock, case, coords)
    with pytest.raises(ValueError, match="donor"):
        wall.same_input_pair(original, original, issued | {"initial_0.dat": "other"}, stock, case, coords)
    (case / zone).write_text((case / zone).read_text().replace("SOLVER=RANS", "SOLVER=EULER"))
    with pytest.raises(ValueError, match="physics"):
        wall.same_input_pair(original, original, issued | {zone: digest(case / zone)}, stock, case, coords)


def test_fixed_receiver_uses_conserved_state_and_true_support():
    rows = np.zeros((4, 13))
    rows[:, :3] = [[0, 0, 0], [1, 0, 0], [1, 1, 0], [0, 1, 0]]
    rows[:, 3] = [1, 2, 1, 2]
    rows[:, 4] = [0, 20, 0, 20]
    rows[:, 7] = [200000, 500000, 200000, 500000]
    rows[:, 8] = [1, 3, 1, 3]
    site = {"nodes": [0, 1, 2, 3], "weights": [0.25] * 4, "xyz_residual_m": 0.0}
    out = fixed_sites.sample(rows, site, [0.5, 0.5, 0.0])
    assert out["conservative_K"] == pytest.approx(0.4 / 287.058 * ((350000 - 3.5) / 1.5 - 0.5 * (10 / 1.5) ** 2))
    assert out["temperature_interpolation_K"] != pytest.approx(out["conservative_K"])
    for bad, reason in [
        (site | {"weights": [0.2] * 4}, "weights"),
        (site | {"nodes": [0, 0, 2, 3]}, "nodes"),
        (site | {"xyz_residual_m": 0.2}, "locate"),
    ]:
        with pytest.raises(ValueError, match=reason):
            fixed_sites.sample(rows, bad, [0.5, 0.5, 0.0])


def test_blade_support_rejects_vertices_from_different_faces(tmp_path):
    path = tmp_path / "mesh.su2"
    path.write_text("IZONE= 1\nMARKER_TAG= blade1\nMARKER_ELEMS= 2\n9 11 12 13 14\n9 21 22 23 24\n")
    fixed_sites.blade_support(path, {"a": {"nodes": [12, 11, 14, 13]}, "b": {"nodes": [23]}})
    with pytest.raises(ValueError, match="outside"):
        fixed_sites.blade_support(path, {"a": {"nodes": [11, 12, 23, 24]}})


def test_native_return_binds_original_mesh_and_both_donors(tmp_path):
    def save(path, record):
        path.write_text(json.dumps(record))
        return hashlib.sha256(path.read_bytes()).hexdigest()

    trial = tmp_path / "native-7"
    trial.mkdir()
    transfer = {"candidate_mesh_sha256": "mesh", "candidate_rotor": {"sha256": "start"}, "stator": {"sha256": "stator"}}
    sampling = save(
        tmp_path / "sampling.json",
        {
            "source_receivers_sha256": "prior",
            "source_mesh_sha256": "mesh",
            "U0_rotor_sha256": "start",
            "U0_stator_sha256": "stator",
        },
    )
    issue = {
        "inputs": {"../mesh.su2": "mesh", "initial_0.dat": "start", "initial_1.dat": "stator"},
        "sampling_manifest_sha256": sampling,
    }
    ip = save(trial / "issue.json", issue)
    ret = {"issue_sha256": ip, "sampling_manifest_sha256": sampling, "native_output_sha256": {"restart_0.dat": "field"}}
    path = trial / "verified.json"
    assert fixed_sites.bind_native_return(path, save(path, ret), transfer, "prior") == "field"
    for key in issue["inputs"]:
        changed = issue | {"inputs": issue["inputs"] | {key: "another"}}
        pin = save(trial / "issue.json", changed)
        with pytest.raises(ValueError, match="Different issued"):
            fixed_sites.bind_native_return(path, save(path, ret | {"issue_sha256": pin}), transfer, "prior")
    with pytest.raises(ValueError, match="misattributed file issue"):
        fixed_sites.bind_native_return(path, save(path, ret), transfer, "prior")


@pytest.mark.parametrize("xor", [True, False])
def test_lossless_native_receiver_handles_block_boundaries_and_requires_an_exact_return(tmp_path, xor):
    import struct
    import zlib

    run = tmp_path / "native-7"
    kept = run / "retained"
    kept.mkdir(parents=True)

    def write(path, data):
        if not isinstance(data, bytes):
            data = json.dumps(data).encode()
        path.write_bytes(data)
        return hashlib.sha256(data).hexdigest()

    fields = fixed_sites.ROTOR_FIELDS
    initial = np.arange(13 * 5, dtype="<f8").reshape(5, 13)
    result = initial.copy()
    result[:, 3:] *= 2.0
    header = struct.pack("<5i", 535532, len(fields), 5, 0, 0) + b"".join(s.encode().ljust(33, b"\0") for s in fields)
    before = header + initial.tobytes()
    after = header + result.tobytes()
    file = tmp_path / "initial_0.dat"
    file.write_bytes(before)
    rotor = fixed_sites.measure.native(file, fields, 5)
    wire = bytearray()
    for i in range(0, len(after), 37):
        data = after[i : i + 37]
        if xor:
            delta = bytes(a ^ b for a, b in zip(before[i : i + 37], data, strict=True))
            data = b"".join(delta[k::8] for k in range(8))
        block = zlib.compress(data)
        wire.extend(struct.pack("<II", len(data), len(block)) + block)
    encoded_pin = write(kept / "rotor.blocks", bytes(wire))
    h = hashlib.sha256(after).hexdigest()
    info = {
        "path": "rotor.blocks",
        "encoding": "xor-byte-planes-zlib" if xor else "zlib",
        "size": len(after),
        "sha256": h,
        "reference": "initial_0.dat" if xor else None,
        "encoded_sha256": encoded_pin,
    }
    proc = write(run / "issue.json", {"epoch": 7})
    guest = write(
        run / "guest-receipt.json", {"epoch": 7, "files": {"restart_0.dat": {"size": len(after), "sha256": h}}}
    )
    custody = write(run / "custody.json", {"files": {"restart_0.dat": info}, "original_guest_receipt_sha256": guest})
    write(
        run / "exit.json", {"guest": 0, "container": 0, "stop": None, "issue_sha256": proc, "custody_sha256": custody}
    )
    ids = np.array([0, 2, 4])
    actual = fixed_sites.fixed_site_custody.read_rows(run, h, file, rotor, ids)
    np.testing.assert_array_equal(actual, result[ids])
    with pytest.raises(ValueError, match="Wrong native rotor"):
        fixed_sites.fixed_site_custody.read_rows(run, "other", file, rotor, ids)
    (kept / "rotor.blocks").write_bytes(bytes(wire[:-1]))
    with pytest.raises(ValueError, match="misattributed file"):
        fixed_sites.fixed_site_custody.read_rows(run, h, file, rotor, ids)
