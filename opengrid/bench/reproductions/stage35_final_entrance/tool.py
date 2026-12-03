"""Render or receive a prospectively registered Stage 35 first-final checkpoint."""

import argparse
import difflib
import hashlib
import json
import re
from pathlib import Path

HERE = Path(__file__).resolve().parent
OBSERVED_SOURCE = "5a1b4172f9d4afb664d80e85aa60f6089eea41da2047633621e89c89521a0134"
FRAGMENT = "66c8747ad56a44ef4eb3773ae8d9dbb097a953f4e4db847278eb3ecca1d8179a"
PROFILE_KEYS = (
    "slot",
    "issue_id",
    "case",
    "ranks",
    "driver_sha256",
    "elf_sha256",
    "mesh_sha256",
    "solve_key",
    "decks",
    "zones",
    "max_bytes",
    "reserve_bytes",
)
BRANCH = "            native_commands[cfg,attempt]=list(args[1])"
CALL = (
    '            if cfg=="run.cfg" and attempt==0 and launch_count==1:\n'
    '                capture(ENTRANCE, ENTRANCE_PIN, case, common, list(args[1]), base/"final-entrance")\n'
    # The ordinary late-checkpoint recorder finalizes the output cadence after the solver progress event.
    # Bind the observer's winning and first-native deck copies to the actual bytes at MPI launch.
    '                emitted = base/"final-entrance"/"run.cfg"\n'
    '                shutil.copyfile(emitted, starts[(cfg, attempt)][0]/cfg)\n'
    '                if first_rec is not None:\n'
    '                    shutil.copyfile(emitted, base/"first-native"/"master.cfg")\n'
    '                    first_rec["decks"]["master"] = sha(emitted)\n'
)
RESULT = '        r["pressure_before_ramp"]='
ANCHOR = '        if leaf.name=="attempt-1" and (base/"final-entrance/manifest.json").is_file():r["first_final_entrance_sha256"]=sha(base/"final-entrance/manifest.json")\n'


def require(condition, why):
    if not condition:
        raise ValueError(why)


def checked_bytes(path, expected):
    raw = path.read_bytes()
    require(hashlib.sha256(raw).hexdigest() == expected, f"unexpected SHA-256 for {path.name}")
    return raw


def ordered_profile(profile, expected):
    canonical = json.dumps(profile, sort_keys=True, separators=(",", ":"), allow_nan=False).encode()
    require(hashlib.sha256(canonical).hexdigest() == expected, "different registered profile")
    require(set(profile) == set(PROFILE_KEYS), "incomplete or unexpected profile")
    p = {k: profile[k] for k in PROFILE_KEYS}
    require(p["case"] == "peak" and p["slot"] in ("0.64/peak", "local-public-two-zone/peak"), "ineligible public slot")
    require(p["ranks"] == (368 if p["slot"] == "0.64/peak" else 1), "wrong enrolled rank count")
    require(isinstance(p["issue_id"], str) and re.fullmatch(r"[a-zA-Z0-9_-]+", p["issue_id"]), "invalid issue ID")
    require(all(type(p[k]) is int and p[k] > 0 for k in ("max_bytes", "reserve_bytes")), "uncapped profile")
    decks = sorted(p["decks"])
    require(
        decks in (["run.cfg", "zone_1.cfg", "zone_2.cfg"], ["run.cfg", "zone_1_warm.cfg", "zone_2_warm.cfg"]),
        "wrong decks",
    )
    require(
        all(
            re.fullmatch(r"[0-9a-f]{64}", x)
            for x in [p["driver_sha256"], p["elf_sha256"], p["mesh_sha256"], p["solve_key"], *p["decks"].values()]
        ),
        "invalid digest",
    )
    p["decks"] = {k: p["decks"][k] for k in decks}
    require(len(p["zones"]) == 2, "need two complete zones")
    formatted = []
    for z in p["zones"]:
        require(set(z) == {"points", "fields"} and type(z["points"]) is int and z["points"] > 0, "invalid zone")
        names = z["fields"]
        require(
            isinstance(names, list)
            and len(names) == len(set(names))
            and all(
                x in names
                for x in ("x", "y", "Density", "Momentum_x", "Momentum_y", "Energy", "Turb_Kin_Energy", "Omega")
            ),
            "incomplete conserved fields",
        )
        formatted.append({"points": z["points"], "fields": names})
    p["zones"] = formatted
    return p


def render(original, profile, profile_sha):
    original = checked_bytes(original, OBSERVED_SOURCE).decode()
    p = ordered_profile(profile, profile_sha)
    fragment = checked_bytes(HERE / "observer_fragment.py.in", FRAGMENT).decode()
    require(original.count(BRANCH) == original.count(RESULT) == 1, "observer enrollment sites differ")
    updated = original.replace(RESULT, ANCHOR + RESULT).replace(BRANCH, CALL + BRANCH)
    observer = (
        fragment.split("def verify(")[0]
        + "\nENTRANCE="
        + repr(p)
        + "\nENTRANCE_PIN="
        + repr(profile_sha)
        + "\n"
        + updated
    )
    compile(observer, "registered_observer.py", "exec")
    patch = "".join(
        difflib.unified_diff(
            original.splitlines(True),
            observer.splitlines(True),
            fromfile="a/registered_observer.py",
            tofile="b/registered_observer.py",
        )
    )
    return observer, patch


def receive(folder, profile, profile_sha, winner, winner_sha):
    p = ordered_profile(profile, profile_sha)
    signed = json.loads(checked_bytes(winner, winner_sha))
    require(
        signed["native_exit"] == 0 and signed["slot"] == p["slot"] and signed["issue_id"] == p["issue_id"],
        "successful winning occurrence differs",
    )
    require(signed["command"] == ["mpirun", "-np", str(p["ranks"]), "SU2_CFD", "run.cfg"], "wrong winner command")
    if "master_sha256" in signed:
        require(signed["master_sha256"] == p["decks"]["run.cfg"], "winning master differs from the captured first final")
    evidence = {k: signed[k] for k in ("slot", "issue_id", "vm_uuid", "boot_id")}
    require(all(isinstance(v, str) and v for v in evidence.values()), "missing winning occurrence identity")
    source = checked_bytes(HERE / "observer_fragment.py.in", FRAGMENT)
    # This exact qualified module is also the source of the generated guest.
    namespace = {}
    exec(compile(source, "registered-entrance-fragment", "exec"), namespace)  # noqa: S102 -- fixed in-tree SHA above
    return namespace["verify"](folder, p, profile_sha, evidence, signed["first_final_entrance_sha256"])


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    sub = parser.add_subparsers(dest="action", required=True)
    create = sub.add_parser("render")
    create.add_argument("--original-observer", type=Path, required=True)
    create.add_argument("--out", type=Path, required=True)
    verify = sub.add_parser("receive")
    verify.add_argument("--packet", type=Path, required=True)
    verify.add_argument("--winning-final", type=Path, required=True)
    verify.add_argument("--winning-sha256", required=True)
    for action in (create, verify):
        action.add_argument("--profile", type=Path, required=True)
        action.add_argument("--profile-sha256", required=True)
    args = parser.parse_args()
    try:
        profile = json.loads(args.profile.read_bytes())
        if args.action == "render":
            observer, patch = render(args.original_observer, profile, args.profile_sha256)
            args.out.mkdir()
            (args.out / "registered_observer.py").write_text(observer)
            (args.out / "observer.patch").write_text(patch)
            result = {
                "observer_sha256": hashlib.sha256(observer.encode()).hexdigest(),
                "profile_sha256": args.profile_sha256,
            }
        else:
            result = receive(args.packet, profile, args.profile_sha256, args.winning_final, args.winning_sha256)
    except (OSError, ValueError, TypeError, KeyError) as error:
        parser.exit(2, f"{error}\n")
    print(json.dumps(result, indent=2, allow_nan=False))


if __name__ == "__main__":
    main()
