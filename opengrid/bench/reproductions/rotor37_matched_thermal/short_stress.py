"""Read the registered three-update Rotor 37 turbulence-stress comparison."""
import runpy
from pathlib import Path

HERE = Path(__file__).resolve().parent
paired = runpy.run_path(str(HERE / "radial_outlet.py"))
thermal = paired["THERMAL"]
require = thermal["require"]
positive = thermal["positive"]
digest = thermal["digest"]
PACKET = HERE / "public-short-stress.json.gz"
PACKET_SHA256 = "afcb1412dffa95ce2a0b28ee42c93d5649243700091a4d783bb36b1a42aa8977"


def witness(source):
    for key in ("elf", "issue", "guest", "exit"):
        digest(source[key])
    ticks = source["active_cpu_ticks"]
    require(source["count"] == 8 and source["native_exit"] == 0 and set(ticks) == set(map(str, range(8)))
            and all(type(t) is int and t > 0 for t in ticks.values()), "incomplete native rank witness")


def airfoil(data, runs):
    digest(data["source"])
    arms = data["arms"]
    for role in ("stock", "candidate"):
        for switch in ("on", "off"):
            item = arms[f"{role}-{switch}"]
            require(item["elf"] == runs[role]["source"]["elf"] and item["points"] == 5233,
                    "airfoil used a different executable or mesh")
    stock = arms["stock-off"]["outputs"]
    candidate = arms["candidate-off"]["outputs"]
    for filename in ("history.csv", "restart_flow.dat", "surface_flow.dat",
                     "surface_flow_000001.dat", "surface_flow_000002.dat"):
        require(digest(stock[filename]) == candidate[filename], "option-off native parity failed")
    active = [digest(arms[name]["outputs"]["restart_flow.dat"]) for name in ("stock-on", "candidate-on")]
    require(len(set(active + [stock["restart_flow.dat"]])) == 3, "active closure fixture did not discriminate")


def strips(frame, inlet_temperature):
    groups = {}
    for row in frame["groups"]:
        prefix = f"{row['station']}/{round(5 * row['offset_pct'])}/{row['width_pct']:g}"
        for weight in ("mass", "area"):
            count = row["count"]
            value = row[f"{weight}_T0_sum"] / (row[weight] * inlet_temperature) if count else None
            groups[f"{prefix}/{weight}"] = (count, value)
    return groups


def evaluate(data):
    require(data["schema"] == "opengrid.rotor37.short-stress/1", "wrong comparison")
    source, runs = data["source"], data["roles"]
    for key in ("donor", "registration", "leak_profile", "native_preflight", "state_independent_reduction"):
        digest(source[key])
    require(source["mesh"] == thermal["MESH"] and source["pressure_Pa"] == 138805.228
            and set(runs) == {"stock", "candidate"}, "wrong mesh, pressure or arms")
    airfoil(data["airfoil"], runs)
    require(runs["stock"]["source"]["elf"] != runs["candidate"]["source"]["elf"], "identical arm executables")
    first = runs["stock"]["one_update"]
    witness(first)
    require(first["elf"] == runs["stock"]["source"]["elf"] and runs["stock"]["shared_prefix_native_columns"] == 56
            and runs["stock"]["u1_max_scaled_print_difference"] == 0, "unmatched independent stock U1")
    for arm in runs.values():
        witness(arm["source"])
        for key in ("step.cfg", "history.csv", "restart.dat"):
            digest(arm["source"][key])
        require([f["index"] for f in arm["frames"]] == [1, 2, 3]
                and len(arm["history_inlet_kg_s"]) == 3, "incomplete physical trajectory")

    observations, issues = [], []
    maximum_flow_difference = thermal["MAX_FLOW_SPREAD_KG_S"]
    for update in (1, 2, 3):
        station, selectors = {}, {}
        for role, arm in runs.items():
            frame = arm["frames"][update - 1]
            sample = thermal["snapshot"](frame)
            inlet = positive(frame["inlet"]["mass"]) * 36
            outlet = positive(frame["outlet"]["mass"]) * 36
            tin = positive(frame["inlet"]["T0_mass_sum"]) * 36 / inlet
            selectors[role] = strips(frame, tin)
            field_expected = update == 3 or (role == "stock" and update == 1)
            require(field_expected == (sample["healthy_field"] is not None), "missing or unexpected volume")
            if field_expected:
                error = thermal["number"](frame["volume_surface_max_ratio_difference"])
                require(0 <= error <= 1e-6, "conserved and surface temperatures disagree")
                if update == 3:
                    require(frame["field_health"]["restart_sha256"] == arm["source"]["restart.dat"],
                            "terminal field identity differs")
            leak = frame["measured_leak_kg_s"]
            require((leak is None) == (role == "stock" and update == 2), "changed signed hub measurement coverage")
            measured = None if leak is None else abs(inlet + positive(leak) - outlet) / inlet
            drift = thermal["spread"]([positive(x) for x in arm["history_inlet_kg_s"][:update]])
            if not (thermal["flow_in_band"](sample["flow"]) and drift <= maximum_flow_difference
                    and thermal["mass_balance_in_range"](sample["balance"])
                    and (measured is None or thermal["mass_balance_in_range"](measured))
                    and sample["healthy_field"] is not False):
                issues.append(f"{role} U{update} operating or gas-health check")
            station[role] = {"inlet_total_temperature_K": tin, "corrected_inlet_kg_s": sample["flow"],
                             "inlet_kg_s": inlet, "outlet_kg_s": outlet, "native_inlet_range_kg_s": drift,
                             "prescribed_mass_imbalance": sample["balance"], "measured_leak_kg_s": leak,
                             "measured_mass_imbalance": measured, "whole_volume_health": sample["healthy_field"],
                             "surface_sha256": sample["surface_sha256"]}
        stock, candidate = selectors["stock"], selectors["candidate"]
        require(stock.keys() == candidate.keys(), "changed probe definition")
        pairs = {}
        for key, (count, original) in stock.items():
            other_count, changed = candidate[key]
            require(count == other_count, "changed supported face count")
            pairs[key] = [count, original, changed] if count else None
        bands, _ = paired["paired_bands"](pairs, {"stock": station["stock"], "radial": station["candidate"]}, False)
        middle, casing = bands["middle"], bands["outer"]
        if middle["stock_inside"] != middle["valid"] or middle["radial_inside"] != middle["valid"]:
            issues.append(f"U{update} protected midspan outside experimental band")
        if abs(station["stock"]["corrected_inlet_kg_s"] - station["candidate"]["corrected_inlet_kg_s"]) > maximum_flow_difference:
            issues.append(f"U{update} stock and candidate flow split")
        center = pairs["outer/0/5/mass"]
        centered = {role: center[i] * station[role]["inlet_total_temperature_K"]
                    for i, role in enumerate(("stock", "candidate"), 1)}
        observations.append({"update": update, "stations": station, "centered_casing_K": centered,
                             "casing_change_range_K": casing["change_K"], "casing_resolved_ratio_sign": casing["paired_direction"],
                             "casing_inside_band": casing["radial_inside"], "casing_sampling_definitions": casing["valid"],
                             "casing_band_gap_K": casing["closest_gap_K"], "midspan_inside_band": middle["radial_inside"],
                             "midspan_sampling_definitions": middle["valid"]})
    if issues:
        code, status = 2, "short-window-controls-failed"
    elif all(obs["casing_inside_band"] == obs["casing_sampling_definitions"] for obs in observations):
        code, status = 0, "short-window-casing-in-band"
    else:
        code, status = 1, "short-window-casing-mismatch"
    return code, {"status": status, "issues": issues, "updates": observations, "steady_window_verified": False,
                  "score": None, "source": source}


def replay():
    return evaluate(paired["load_packet"](PACKET, PACKET_SHA256))

