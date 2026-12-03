"""Replay the measured startup offsets in four matched 101-update MUR235 histories."""
import gzip
import hashlib
import json
import math
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from ls89_mean_heat import crossed_grid

PACKET = Path(__file__).with_name("crossed-warm-128.json.gz")
SHA256 = "b30153f03b6f6e9150c21b56cf200d1d76783db38c3f845f60b6d78b92d9f813"


def read_packet():
    raw = gzip.decompress(PACKET.read_bytes())
    if hashlib.sha256(raw).hexdigest() != SHA256:
        raise ValueError("Unexpected warm-start measurements")
    return json.loads(raw)


def replay(packet):
    inputs = packet["roles"]
    if set(inputs) != {"middle-control", "middle-crossed", "fine-control", "fine-crossed"}:
        raise ValueError("Expected two warm pairs")
    for key in ("deck_sha256", "elf_sha256", "source_step_sha256", "ranks", "updates"):
        if len({v[key] for v in inputs.values()}) != 1:
            raise ValueError(f"Different {key} in matched comparison")
    measured = {}
    for name, r in inputs.items():
        measured[name] = crossed_grid.profile_measurements(r["terminal_arc_mm"], r["terminal_htc_W_m2K"])
        if r["updates"] != 101 or any(len(r[k]) != 101 for k in ("native_heat_W_m", "native_inlet_kg_s_m", "native_outlet_kg_s_m")):
            raise ValueError("Expected complete native histories")
    levels = {"m_wide": "middle-control", "m_thin": "middle-crossed", "f_wide": "fine-crossed", "f_thin": "fine-control"}
    for left, right in (("m_wide", "f_wide"), ("m_thin", "f_thin")):
        if inputs[levels[left]]["first_height_um"] != inputs[levels[right]]["first_height_um"]:
            raise ValueError("Different first heights in fixed-height comparison")
    if inputs[levels["m_thin"]]["first_height_um"] >= inputs[levels["m_wide"]]["first_height_um"]:
        raise ValueError("Reversed first heights")
    splits = {k: crossed_grid.split({r: measured[which][k] for r, which in levels.items()}) for k in measured["middle-control"]}
    pairs = {}
    for group in ("middle", "fine"):
        names = (group + "-control", group + "-crossed")
        a, b = (inputs[k] for k in names)
        if (a["initial_sha256"] != a["donor_sha256"] or b["donor_sha256"] != a["initial_sha256"] or
                b["initial_sha256"] == a["initial_sha256"] or a["mesh_sha256"] == b["mesh_sha256"] or
                a["blade_coordinates_sha256"] != b["blade_coordinates_sha256"] or a["terminal_arc_mm"] != b["terminal_arc_mm"] or
                a["grid_factor"] != b["grid_factor"]):
            raise ValueError("Warm pair does not identify a shared donor and fixed blade outline")
        err = []
        for x, y in zip(a["native_heat_W_m"], b["native_heat_W_m"], strict=True):
            if not (math.isfinite(x) and math.isfinite(y) and x > 0 and y > 0):
                raise ValueError("Invalid signed blade heat")
            err.append(100 * (y / x - 1))
        last_outside = max((i for i, d in enumerate(err, 1) if abs(d) > 1), default=0)
        changes = {}
        for probe, key in (("suction_15", "suction_15_W_m2K"), ("pressure_minus21_55", "pressure_minus21_55_W_m2K")):
            initial = b["start_probes"][probe] - a["start_probes"][probe]
            terminal = measured[names[1]][key] - measured[names[0]][key]
            changes[probe] = {"initial": initial, "at_101": terminal, "change_from_initial": terminal - initial}
        pairs[group] = {"first_update_within_1pct_through_101": last_outside + 1 if last_outside < 101 else None,
                        "whole_heat_difference_percent_at_101": err[-1], "local_changes_W_m2K": changes}
    return {"paired_warm_starts": pairs, "terminal_mesh_effects": splits}


if __name__ == "__main__":
    print(json.dumps(replay(read_packet()), indent=2, allow_nan=False))
