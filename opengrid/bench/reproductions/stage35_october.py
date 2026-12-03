"""Replay the public October CFL controls and the rejected first-order change at the same rotor node."""

import csv
import hashlib
import io
import json
import math
import struct
from pathlib import Path

ROOT = Path(__file__).resolve().parents[3]
STUDY = (
    ROOT
    / "results/_spikes/opengrid/_recovery-review/m9-takeover/combined-budget-public-restarts-20261128/stage35-public-short-divergence"
)
CFL = STUDY / "october-132922/runs/public-peak-stress"
FIRST = STUDY / "cold-blade-cause"
CONTROL = {
    "low-8": "024a6b5285b2feb2a66353b1985dbe842fa9dbe4b9a283fb7640b96a8b4e4010",
    "high-8": "98d0ccdce008e1de8ab38ba2f4faa26cce5e03946921dcfd5e6ed289003f88d8",
    "low-25": "9d91b45fb8376ae60ada20d8a1f2f85d588c9148ba6575ff97eae706f65192e6",
    "high-25": "a98e7c3fa47174cfb451728b07b07053b7886a8fab8599df40b603da6adca619",
}


def require(valid, message):
    if not valid:
        raise ValueError(message)


def checked(path, pin):
    with path.open("rb") as f:
        require(hashlib.file_digest(f, "sha256").hexdigest() == pin, f"Changed native evidence: {path}")
    return path


def read_arm(directory, pin):
    decision = json.loads(checked(directory / "decision.json", pin).read_bytes())
    issue = json.loads(checked(directory / "issue.json", decision["issue_sha256"]).read_bytes())
    n = decision["rows"]
    require(
        decision["code"] == 0
        and decision["disposition"] == "finite_continuation"
        and decision["last_complete_finite_printed_outer"] == n - 1
        and (n == 8 or n == 25 and decision["matches_earlier_8_required_physics"] is True),
        "Missing complete native continuation or required earlier prefix",
    )
    tables = {}
    for name in ("run.csv", "history_0.csv", "history_1.csv"):
        path = checked(directory / "case" / name, decision["witness_files"]["case/" + name])
        rows = csv.reader(io.StringIO(path.read_text()), skipinitialspace=True)
        names = [c.strip() for c in next(rows)]
        values = [list(map(float, row)) for row in rows]
        require(
            len(set(names)) == len(names)
            and all(len(row) == len(names) and all(map(math.isfinite, row)) for row in values)
            and [row[names.index("Outer_Iter")] for row in values] == list(range(n)),
            "Invalid native history",
        )
        tables[name] = names, values
    field = decision["terminal_fields"]["0"]
    path = checked(directory / "case/restart_0.dat", field["sha256"])
    anchor = field["minimum"]
    with path.open("rb") as f:
        magic, width, count, _, _ = struct.unpack("<5i", f.read(20))
        names = [f.read(33).split(b"\0")[0].decode() for _ in range(width)]
        require(
            magic == 535532
            and width == 13
            and count == 896608
            and names == field["fields"]
            and anchor["node"] == 91540
            and path.stat().st_size == f.tell() + count * width * 8,
            "Different October rotor restart layout or hotspot",
        )
        f.seek(anchor["node"] * width * 8, 1)
        state = dict(zip(names, struct.unpack(f"<{width}d", f.read(8 * width)), strict=True))
    density = state["Density"]
    kinetic = sum(state["Momentum_" + axis] ** 2 for axis in "xyz") / (2 * density**2)
    internal = state["Energy"] / density - kinetic - state["Turb_Kin_Energy"]
    temperature = internal * 0.4 / 287.058
    require(
        math.isclose(temperature, anchor["temperature_k"], abs_tol=1e-10) and density == anchor["density"],
        "Temperature or density differs from the original native endpoint",
    )
    deck = directory.parents[2] / (directory.name + ".cfg")
    cfg = checked(deck, issue["guest_inputs"]["/work/case/run.cfg"]).read_text()
    return (
        tables,
        issue,
        cfg,
        {
            "temperature_K": temperature,
            "density_kg_m3": density,
            "internal_J_kg": internal,
            "native_s": decision["wall_s"],
        },
    )


def main():
    arms = {name: read_arm(CFL / name, pin) for name, pin in CONTROL.items()}
    prefixes = {}
    for role in ("low", "high"):
        a, b = (arms[f"{role}-{n}"][0] for n in (8, 25))
        differences = {}
        for name, (columns, short) in a.items():
            full_columns, full = b[name]
            require(columns == full_columns, "Native column roster changed")
            differences[name] = [
                key for i, key in enumerate(columns) if any(x[i] != y[i] for x, y in zip(short, full[:8], strict=True))
            ]
        require(
            not differences["history_0.csv"]
            and not differences["history_1.csv"]
            and set(differences["run.csv"]) == {"KELC_all[1]", "TPLC_all[1]"},
            "Different eight-row physical prefix",
        )
        prefixes[role] = differences
    pair = json.loads(
        checked(
            FIRST / "independent-native-return.json", "8445c32ac192a86c39c356891c70de195a1fef3c98f3e5f9bc2e57edc9221d7e"
        ).read_bytes()
    )
    require(
        pair["physics_comparison_eligible"] and pair["baseline_sha256"] == CONTROL["low-8"],
        "Unmatched first-order control",
    )
    trial = read_arm(FIRST / "runs/public-peak-first-order/same-donor-first-order-8", pair["decision_sha256"])
    original = arms["low-8"]
    for name, (_, issue, deck, _) in arms.items():
        require(issue["published_donor"] == original[1]["published_donor"], "CFL arms used different donors")
        if name.startswith("high"):
            low = arms[name.replace("high", "low")][2].splitlines()
            differences = [a.split("=")[0].strip() for a, b in zip(low, deck.splitlines(), strict=True) if a != b]
            require(differences == ["CFL_NUMBER", "CFL_ADAPT_PARAM"], "Unexpected high-CFL deck change")
    require(
        trial[1]["published_donor"] == original[1]["published_donor"]
        and original[2].count("MUSCL_FLOW= YES") == 1
        and trial[2] == original[2].replace("MUSCL_FLOW= YES", "MUSCL_FLOW= NO"),
        "Different first-order donor or intervention",
    )
    base, changed = original[3], trial[3]
    require(
        changed["internal_J_kg"] < base["internal_J_kg"]
        and changed["density_kg_m3"] > base["density_kg_m3"]
        and pair["comparison"]["internal_energy_up_and_density_excess_down"] is False
        and pair["comparison"]["flow_and_thermal_physically_credible_floor"] is False,
        "First-order rejection changed",
    )
    return {
        "october_hotspot_native_node": 91540,
        "finite_CFL_arms": {k: v[3] for k, v in arms.items()},
        "eight_row_prefix_differences": prefixes,
        "first_order_8": changed,
        "first_order_repair_screen": "rejected",
        "november_near_stall_cause_reproduced": False,
        "native_launches_in_replay": 0,
    }


if __name__ == "__main__":
    print(json.dumps(main(), indent=2, allow_nan=False))
