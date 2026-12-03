"""The manufactured packet exercises custody and shape checks without a solver or public field archive."""

import hashlib
import importlib.util
import json
import struct
from pathlib import Path

import pytest

HERE = Path(__file__).resolve().parent
spec = importlib.util.spec_from_file_location("stage35_final_entrance_tool", HERE / "tool.py")
tool = importlib.util.module_from_spec(spec)
spec.loader.exec_module(tool)


def sha(data):
    return hashlib.sha256(data).hexdigest()


def packet(tmp_path):
    profiles = ["x", "y", "Density", "Momentum_x", "Momentum_y", "Energy", "Turb_Kin_Energy", "Omega"]
    root = tmp_path / "packet"
    root.mkdir()
    files = {}
    for name in ("run.cfg", "zone_1.cfg", "zone_2.cfg"):
        (root / name).write_text(name + "\n")
    decks = {p.name: sha(p.read_bytes()) for p in root.iterdir()}
    zones = []
    for i, n in enumerate((3, 4)):
        zones.append({"points": n, "fields": profiles})
        raw = (
            struct.pack("<5i", 535532, len(profiles), n, 0, 0)
            + b"".join(s.encode().ljust(33, b"\0") for s in profiles)
            + struct.pack("<d", 1.0) * n * len(profiles)
        )
        (root / f"zone{i}.bin").write_bytes(raw)
    for p in root.iterdir():
        files[p.name] = {"sha256": sha(p.read_bytes()), "bytes": p.stat().st_size}
    p = {
        "issue_id": "fixture",
        "case": "peak",
        "slot": "local-public-two-zone/peak",
        "ranks": 1,
        "max_bytes": 100000,
        "reserve_bytes": 100000,
        "decks": decks,
        "zones": zones,
        **{k: sha(k.encode()) for k in ("driver_sha256", "mesh_sha256", "elf_sha256", "solve_key")},
    }
    pin = sha(json.dumps(p, sort_keys=True, separators=(",", ":")).encode())
    ids = {"issue_id": "fixture", "slot": p["slot"], "boot_id": "fixture-boot", "vm_uuid": "fixture-host"}
    cmd = ["mpirun", "-np", "1", "SU2_CFD", "run.cfg"]
    data = {
        "schema": "opencad.public-final-entrance/1",
        "profile_sha256": pin,
        "identity": ids,
        "files": files,
        "command": cmd,
        "case": "peak",
        "solve_key": p["solve_key"],
        "mesh_sha256": p["mesh_sha256"],
        "solver_sha256": p["elf_sha256"],
        "driver_sha256": p["driver_sha256"],
    }
    (root / "manifest.json").write_text(json.dumps(data))
    w = tmp_path / "winning-final.json"
    w.write_text(
        json.dumps(
            {
                **ids,
                "command": cmd,
                "native_exit": 0,
                "first_final_entrance_sha256": sha((root / "manifest.json").read_bytes()),
            }
        )
    )
    return root, p, pin, w, sha(w.read_bytes())


def test_complete_entrance_packet(tmp_path):
    inputs = packet(tmp_path)
    assert tool.receive(*inputs)["files"]["zone0.bin"]["bytes"] > 0


@pytest.mark.parametrize(
    "mutation", ["truncated", "wrong_issue", "foreign_winner", "missing_anchor", "missing_zone", "changed_source"]
)
def test_entrance_packet_refuses(tmp_path, mutation):
    root, p, pin, w, anchor = packet(tmp_path)
    if mutation == "truncated":
        f = root / "zone1.bin"
        f.write_bytes(f.read_bytes()[:-8])
    elif mutation == "wrong_issue":
        p["issue_id"] = "other"
    elif mutation == "foreign_winner":
        anchor = "0" * 64
    elif mutation == "missing_anchor":
        winner = json.loads(w.read_bytes())
        del winner["first_final_entrance_sha256"]
        w.write_text(json.dumps(winner))
        anchor = sha(w.read_bytes())
    elif mutation == "missing_zone":
        (root / "zone0.bin").unlink()
    else:
        with pytest.raises(ValueError, match="unexpected SHA"):
            tool.render(w, p, pin)
        return
    with pytest.raises((ValueError, KeyError)):
        tool.receive(root, p, pin, w, anchor)

def test_winning_master_must_match_emitted_first_final(tmp_path):
    root, profile, pin, winner_path, _ = packet(tmp_path)
    winner = json.loads(winner_path.read_bytes())
    winner["master_sha256"] = sha(b"older master recorded before the output cadence changed")
    winner_path.write_text(json.dumps(winner))
    with pytest.raises(ValueError, match="winning master"):
        tool.receive(root, profile, pin, winner_path, sha(winner_path.read_bytes()))
    winner["master_sha256"] = profile["decks"]["run.cfg"]
    winner_path.write_text(json.dumps(winner))
    assert tool.receive(root, profile, pin, winner_path, sha(winner_path.read_bytes()))["case"] == "peak"
