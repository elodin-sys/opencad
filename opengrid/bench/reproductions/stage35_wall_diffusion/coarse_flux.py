"""Replay outward mass and total-energy flux changes on three measured coarse Stage 35 rows."""
import argparse
from fractions import Fraction
from hashlib import sha256
import json
import math
from pathlib import Path
import runpy
import sys

HERE = Path(__file__).resolve().parent
SOURCE = HERE / "ninth-update.json"
PACKET_SHA256 = "e50af893f20d0a36878540be7e1aaab7b2fc1ff5d90a86d6e5be05a1bad80843"
# -I omits the script directory from sys.path. Load the existing exact row solver by path.
ROWS = runpy.run_path(str(HERE / "gas_rows.py"))
SITES = {"2406669", "2406412", "2406161"}
FLUX_KEYS = {"outward_mass_kg_s", "outward_energy_W"}


def number(value):
    if type(value) not in (float, int) or not math.isfinite(value):
        raise ValueError("Flux inputs must be finite JSON numbers")
    return Fraction(value)


def unique_keys(pairs):
    result = {}
    for key, value in pairs:
        if key in result:
            raise ValueError(f"Repeated JSON key {key!r}")
        result[key] = value
    return result


def temperature(state, k):
    density, *momentum, energy = state
    if density <= 0:
        raise ValueError("The frozen change gives nonpositive density")
    kinetic = sum(v*v for v in momentum) / (2*density*density)
    return float((energy/density - kinetic - k) / ROWS["CV"])


def replay(raw, proposed=None):
    if sha256(raw).hexdigest() != PACKET_SHA256:
        raise ValueError("Coarse rows do not match the #243 input packet")
    packet = json.loads(raw)
    if proposed is None:
        proposed = packet["cap_face_flux_change"]
    if not isinstance(proposed, dict) or not proposed.keys() <= SITES:
        raise ValueError(f"Expected changes keyed by the measured sites {sorted(SITES)}")
    result = {}
    for gid, site in packet["native_sites"].items():
        flux = proposed.get(gid, dict.fromkeys(FLUX_KEYS, 0))
        if not isinstance(flux, dict) or flux.keys() != FLUX_KEYS:
            raise ValueError(f"Site {gid} requires {sorted(FLUX_KEYS)}")
        # A positive outward residual enters the implicit right-hand side with a minus sign.
        rhs = [-number(flux[k]) for k in ("outward_mass_kg_s", "outward_energy_W")]
        block = [[Fraction(coef) for coef in row] for row in site["density_energy_block"]]
        drho, denergy = ROWS["solve"](block, rhs)
        state = list(map(Fraction, site["accepted_conserved"]))
        k = Fraction(site["sst_k_J_kg"])
        native = temperature(state, k)
        if abs(native - site["measured_U9_K"]) > 5e-5:
            raise ValueError(f"Native temperature disagrees with the original history at {gid}")
        alpha = Fraction(site["relaxation"])
        state[0] += alpha*drho
        state[4] += alpha*denergy
        changed = temperature(state, k)
        raw_fractions = [abs((Fraction(x) + dx) / Fraction(u)) for x, dx, u in
                         zip(site["native_density_energy_direction"], (drho, denergy),
                             site["working_density_energy"], strict=True)]
        result[gid] = {"native_K": native, "frozen_K": changed, "difference_K": changed - native,
                       "within_original_20pct_component_guard": max(raw_fractions) <= Fraction(0.2)}
    return result


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    alternatives = parser.add_mutually_exclusive_group()
    alternatives.add_argument("--flux", type=Path, help="Signed outward flux changes, keyed by site")
    alternatives.add_argument("--zero", action="store_true", help="Use the unmodified native flux at all sites")
    args = parser.parse_args()
    try:
        flux = json.loads(args.flux.read_bytes(), object_pairs_hook=unique_keys) if args.flux else ({} if args.zero else None)
        if args.flux and not isinstance(flux, dict):
            raise ValueError("Expected a JSON object keyed by the measured sites")
        sites = replay(SOURCE.read_bytes(), flux)
    except (OSError, ValueError, ArithmeticError) as exc:
        print(exc, file=sys.stderr)
        return 2
    print(json.dumps({"frozen_coarse_U9": sites}, indent=2, allow_nan=False))
    return int(any(v["frozen_K"] < 100 or not v["within_original_20pct_component_guard"] for v in sites.values()))


if __name__ == "__main__":
    sys.exit(main())

