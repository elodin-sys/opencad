"""Compare LS-89 layer spacing and overall refinement at identical native updates."""
import argparse
import gzip
import hashlib
import json
import math
from pathlib import Path

import numpy as np

FIXTURE = Path(__file__).with_name("crossed-125.json.gz")
FIXTURE_SHA256 = "be1ffdcfee25b1caae2373cb18b3490af4c3bd596c252873238374607ad2e3d9"
ROLES = ("m_wide", "m_thin", "f_wide", "f_thin")


def load_fixture(path=None):
    target = FIXTURE if path is None else path
    raw = gzip.decompress(target.read_bytes()) if target.suffix == ".gz" else target.read_bytes()
    if path is None and hashlib.sha256(raw).hexdigest() != FIXTURE_SHA256:
        raise ValueError("Unexpected LS-89 crossed-grid fixture")
    return json.loads(raw)


def profile_measurements(arc, heat):
    x = np.asarray(arc, dtype=float)
    y = np.asarray(heat, dtype=float)
    if x.ndim != 1 or x.size < 2 or x.shape != y.shape or not np.all(np.isfinite(x)) or not np.all(np.isfinite(y)):
        raise ValueError("Invalid wall profile")
    if not np.all(np.diff(x) > 0) or x[0] > -21.914 or x[-1] < 19.605:
        raise ValueError("Profile does not cover the registered blade positions")

    def mean(lo, hi):
        samples = np.r_[lo, x[(x > lo) & (x < hi)], hi]
        return float(np.trapezoid(np.interp(samples, x, y), samples) / (hi - lo))

    return {
        "suction_15_W_m2K": float(np.interp(15, x, y)),
        "pressure_minus21_55_W_m2K": float(np.interp(-21.55, x, y)),
        "suction_segment_W_m2K": mean(11.765, 19.605),
        "pressure_segment_W_m2K": mean(-21.914, -21.196),
        "whole_blade_W_m2K": mean(x[0], x[-1]),
    }


def split(values):
    mw, mt, fw, ft = (values[k] for k in ROLES)
    if not all(math.isfinite(v) for v in (mw, mt, fw, ft)):
        raise ValueError("Missing or nonfinite measurement")
    normal = (mt - mw, ft - fw)
    other = (fw - mw, ft - mt)
    return {
        "values": values, "nominal_change": ft - mw,
        "layer_at_middle": normal[0], "layer_at_fine": normal[1],
        "other_at_wide": other[0], "other_at_thin": other[1],
        "interaction": normal[1] - normal[0],
        "mean_layer_contribution": sum(normal) / 2,
        "mean_other_contribution": sum(other) / 2,
    }


def compare(packet, updates):
    grids = packet["roles"]
    if set(grids) != set(ROLES) or len({g["step_sha256"] for g in grids.values()}) != 1:
        raise ValueError("Expected four grids of the same blade")
    if len({g["mesh_sha256"] for g in grids.values()}) != 4:
        raise ValueError("Repeated mesh in crossed comparison")

    phases = {k: g["phases"][str(updates)] for k, g in grids.items()}
    for name in ("elf_sha256", "deck_sha256", "ranks"):
        if len({p[name] for p in phases.values()}) != 1:
            raise ValueError(f"Native comparison changed {name}")

    if not isinstance(phases["m_wide"]["ranks"], int) or phases["m_wide"]["ranks"] < 1:
        raise ValueError("Invalid rank count")
    for role in ROLES:
        g, p = grids[role], phases[role]
        if p["update_count"] != updates or p["cold_start"] is not True:
            raise ValueError("A common cold start and native update count are required")
        if set(g["ordered_wall_xy_sha256"]) != {"bottom", "top"}:
            raise ValueError("Both blade sides are required")
        hashes = [g["step_sha256"], g["mesh_sha256"], *g["ordered_wall_xy_sha256"].values(),
                  *[p[k] for k in ("elf_sha256","deck_sha256","surface_sha256","history_sha256")]]
        if any(not isinstance(v, str) or len(v) != 64 or any(c not in "0123456789abcdef" for c in v) for v in hashes):
            raise ValueError("Invalid input digest")

    endpoints = {(p["canonical_arc_mm"][0], p["canonical_arc_mm"][-1]) for p in phases.values()}
    if len(endpoints) != 1:
        raise ValueError("The whole-blade means require common physical endpoints")
    for width in ("wide", "thin"):
        if grids[f"m_{width}"]["first_height_um"] != grids[f"f_{width}"]["first_height_um"]:
            raise ValueError("First height changed within a fixed-height comparison")
    if grids["f_thin"]["first_height_um"] >= grids["f_wide"]["first_height_um"]:
        raise ValueError("Layer ordering is reversed")
    if grids["f_wide"]["overall_factor"] >= grids["m_wide"]["overall_factor"]:
        raise ValueError("Overall refinement ordering is reversed")
    for level in ("m", "f"):
        wide, thin = f"{level}_wide", f"{level}_thin"
        for key in ("overall_factor", "ordered_wall_xy_sha256"):
            if grids[wide][key] != grids[thin][key]:
                raise ValueError(f"Fixed-outline pair changed {key}")
        if phases[wide]["canonical_arc_mm"] != phases[thin]["canonical_arc_mm"]:
            raise ValueError("Fixed-outline pair changed its blade coordinates")

    physical = ("signed_wall_heat_W_m", "signed_gas_enthalpy_equal_inlet_flow_W_m", "inlet_flow_kg_s_m", "outlet_flow_kg_s_m")
    measurements = {k: {**profile_measurements(p["canonical_arc_mm"], p["heat_W_m2K"]),
                        **{name: p["port_and_wall"][name] for name in physical}}
                    for k, p in phases.items()}
    return {name: split({k: measurements[k][name] for k in ROLES}) for name in measurements["m_wide"]}


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--updates", type=int, choices=[65, 3951], default=3951)
    parser.add_argument("--input", type=Path, help="Replacement four-run packet, JSON or compressed JSON")
    options = parser.parse_args()
    try:
        print(json.dumps(compare(load_fixture(options.input), options.updates), indent=2, allow_nan=False))
    except (OSError, ValueError, TypeError, KeyError, IndexError) as err:
        parser.exit(2, f"Cannot compare this crossed-grid packet: {err}\n")
