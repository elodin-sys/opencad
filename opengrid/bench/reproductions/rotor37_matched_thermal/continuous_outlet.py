"""Replay the continuously matched Rotor 37 radial outlet against two same-phase controls."""
import json
import runpy
from pathlib import Path

HERE = Path(__file__).resolve().parent
radial = runpy.run_path(str(HERE / "radial_outlet.py"))
require = radial["require"]
positive = radial["positive"]
PACKET = HERE / "public-continuous-outlet.json.gz"
PACKET_SHA256 = "a263a16c62a7506733f93b9dd8d9238a8c94736c5a3a93e08f0b339a497f8965"
PHASES = ("6", "11", "16")


def boundary_calls(data):
    owners = data["owners"]
    require(set(owners) == {"2", "4"}, "both original outlet owners required")
    first = owners["2"]["calls"]
    require(owners["2"]["owned_vertices"] == 4556 and owners["4"]["owned_vertices"] == 4087,
            "wrong outlet partition")
    require(first == owners["4"]["calls"], "owners disagree about applied outlet pressure")
    expected = [0] * 4 + [i for i in range(1, 15) for _ in range(2)] + [15] * 3
    require([call["inner"] for call in first] == expected, "incomplete or reordered native boundary calls")
    maximum_error = 0.0
    for index, call in enumerate(first, 1):
        require(call["sequence"] == index and call["status"] == "matched"
                and call["branch"] in ("mixed-out", "area"), "incomplete or fallback boundary call")
        positive(call["anchor_Pa"])
        for key in ("native_modeled_bulk_Pa", "forward_bulk_Pa"):
            maximum_error = max(maximum_error, abs(positive(call[key]) - data["command_Pa"]))
    require(maximum_error <= 1e-6, "boundary calculation missed the original forward pressure precision")
    return {"calls": len(first), "owners": [2, 4], "modeled_command_Pa": data["command_Pa"],
            "maximum_forward_error_Pa": maximum_error,
            "first_last_midspan_datum_Pa": [first[0]["anchor_Pa"], first[-1]["anchor_Pa"]]}


def compare_control(baseline, phase, arm, point, stock_column):
    source = baseline["pairs"]
    samples = phase["samples"]
    require(set(samples) == set(source), "incomplete or foreign strip selectors")
    pairs = {}
    for key, original in source.items():
        measured = samples[key]
        require((measured is None) == (original is None), f"changed support for {key}")
        if original is None:
            pairs[key] = None
        else:
            require(len(measured) == 2 and measured[0] == original[0], f"changed faces for {key}")
            pairs[key] = [original[0], original[stock_column], measured[1]]
    bands, _ = radial["paired_bands"](pairs, {"stock": arm, "radial": point}, False)
    return {"bands": bands, "operating_point": arm,
            "actual_pressure_change_Pa": point["outlet_static_pressure_Pa"] - arm["outlet_static_pressure_Pa"],
            "corrected_flow_change_kg_s": point["corrected_inlet_kg_s"] - arm["corrected_inlet_kg_s"]}


def evaluate(data, baseline):
    require(data["schema"] == "opengrid.rotor37.continuous-outlet/1"
            and data["registration"]["attempt"] == 157
            and data["baseline_packet_sha256"] == radial["TRAJECTORY_SHA256"]
            and data["donor_sha256"] == baseline["donor_sha256"], "mismatched study or U242 donor")
    require(data["ranks"] == 8 and data["updates"] == 16 and data["native_rc"] == 0
            and data["native_stop"] is None and data["command_Pa"] == 138805.228
            and set(data["phases"]) == set(PHASES), "incomplete native run or changed pressure")
    flows = list(map(positive, data["native_inlet_kg_s"]))
    require(len(flows) == data["updates"], "incomplete native flow history")
    boundary = boundary_calls(data)
    _, controls = radial["evaluate_trajectory"](baseline)
    results = {}
    contacts = []
    for phase in PHASES:
        u = int(phase)
        sample = data["phases"][phase]
        raw = sample["arm"]
        point = radial["operating_point"](raw, u)
        issues = radial["trajectory_issues"](point, raw, flows[:u])
        comparisons = {}
        for name, role, column in (("stock", "stock", 1), ("fixed_radial", "radial", 2)):
            original = controls["observations"][phase]["operating_points"][role]
            pair = compare_control(baseline["phases"][phase], sample, original, point, column)
            comparisons[name] = pair
            if abs(pair["corrected_flow_change_kg_s"]) > 0.010:
                issues.append(f"corrected inlet split above 0.010 kg/s against {name}")
        bands = comparisons["stock"]["bands"]
        if bands["middle"]["radial_experiment"] != "overlaps":
            issues.append("protected middle lost rig interval")
        case_outlet = sample["outlet_state"]
        native_pressure = point["outlet_static_pressure_Pa"]
        require(set(case_outlet) == {"conserved", "primitive"}, "missing outlet reconstruction")
        for state in case_outlet.values():
            delta = positive(state["pressure_Pa"]) - native_pressure
            require(abs(delta - radial["THERMAL"]["number"](state["pressure_minus_native_Pa"])) <= 1e-9,
                    "outlet reconstruction belongs to a different station or update")
        outer = bands["outer"]
        contact = (not issues and outer["radial_experiment"] == "overlaps"
                   and outer["stock_experiment"] != "overlaps" and outer["paired_direction"]["cooler"] == outer["valid"])
        contacts.append(contact)
        results[phase] = {"operating_point": point, "issues": issues,
                          "achieved_minus_command_Pa": native_pressure - data["command_Pa"],
                          "exported_outlet": case_outlet, "comparisons": comparisons,
                          "casing_overlap": outer["radial_experiment"] == "overlaps", "matched_casing_contact": contact}

    if any(row["issues"] for row in results.values()):
        code, status = 1, "operating-controls-failed"
    elif any(one and two for one, two in zip(contacts, contacts[1:])):
        code, status = 0, "two-consecutive-matched-casing-contacts"
    elif any(contacts):
        code, status = 1, "single-provisional-casing-contact"
    else:
        code, status = 1, "observed-casing-mismatch"
    return code, {"status": status, "boundary": boundary, "observations": results,
                  "steady_window_verified": False, "score": None}


def main():
    try:
        packet = radial["load_packet"](PACKET, PACKET_SHA256)
        original = radial["load_packet"](radial["TRAJECTORY"], radial["TRAJECTORY_SHA256"])
        code, result = evaluate(packet, original)
    except (OSError, ValueError, TypeError, KeyError, IndexError, OverflowError, EOFError) as error:
        code, result = 2, {"status": "invalid-input", "reason": str(error), "score": None}
    print(json.dumps(result, indent=2, allow_nan=False))
    return code


if __name__ == "__main__":
    raise SystemExit(main())
