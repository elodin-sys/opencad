"""Hash-bound compressor-map reduction for SU2 speedline studies.

The map is postprocessing evidence, not a solver. It preserves every raw point,
separates numerical/input/operator/model-form terms, and labels a steady branch
boundary as a numerical proxy rather than physical rotating stall.
"""

from __future__ import annotations

import csv
import hashlib
import html
import json
import math
from collections import defaultdict
from pathlib import Path
from typing import Any

from opencad.io import dump_json
from opencad.paths import REPO_ROOT
from opencad.sim import calibration as calibration_api
from opencad.sim import study
from opencad.sim.measurement import OPERATORS, OperatorSpec, corrected_compressor_conditions
from opencad.sim.su2_terminal import qualify as qualify_terminal

SCHEMA = 1
METHOD_REV = "compressor-map-1"
METRICS = ("mass_flow", "total_pressure_ratio", "total_temperature_ratio", "isentropic_efficiency")
CALIBRATION_QUANTITIES = {
    "corrected_mass_flow_kgs": "corrected_mass_flow",
    "total_pressure_ratio": "total_pressure_ratio",
    "isentropic_efficiency": "isentropic_efficiency",
}


def _canonical(value: Any) -> bytes:
    return json.dumps(value, sort_keys=True, separators=(",", ":"), allow_nan=False).encode()


def _sha(value: Any) -> str:
    return hashlib.sha256(_canonical(value)).hexdigest()


def _bound_simulation(result: dict[str, Any]) -> dict[str, Any]:
    run_fields = (
        "case",
        "level",
        "label",
        "cells",
        "status",
        "branch_status",
        "branch_reason",
        "conditions",
        "values",
        "inlet",
        "outlet",
        "observable_station_source",
        "observable_station_reduction",
        "physical_boundary_reductions",
        "boundary_mass_conservation",
        "interior_station_report",
        "numerical",
        "station_reductions",
        "row_reductions",
        "interface_conservation",
        "outlet_pressure",
        "search_boundary",
        "result_hashes",
        "terminal_admission",
    )
    return {
        "status": result.get("status"),
        "solver": {key: (result.get("solver") or {}).get(key) for key in ("name", "image", "digest")},
        "method_identity": result.get("method_identity"),
        "runs": [{key: run.get(key) for key in run_fields if key in run} for run in result.get("runs") or []],
    }


def _uncertainty_value(config: dict[str, Any], component: str, quantity: str, value: float) -> float | None:
    raw = ((config.get("uncertainty") or {}).get(component) or {}).get(quantity)
    if raw is None:
        return None
    if isinstance(raw, (int, float)):
        return abs(float(raw))
    if set(raw) == {"absolute"}:
        return abs(float(raw["absolute"]))
    if set(raw) == {"relative"}:
        return abs(float(value)) * abs(float(raw["relative"]))
    raise ValueError(f"uncertainty.{component}.{quantity} needs one of absolute or relative")


def _condition(run: dict[str, Any], config: dict[str, Any]) -> dict[str, float] | None:
    c = run.get("conditions") or {}
    values = run.get("values") or {}
    speed = c.get("speed_rpm")
    p0 = c.get("inlet_total_pressure_pa") or (run.get("inlet") or {}).get("p0")
    t0 = c.get("inlet_total_temperature_k") or (run.get("inlet") or {}).get("t0")
    flow = values.get("mass_flow")
    if not all(isinstance(x, (int, float)) and math.isfinite(float(x)) and float(x) > 0 for x in (speed, p0, t0, flow)):
        return None
    corrected = corrected_compressor_conditions(float(flow), float(speed), float(p0), float(t0))
    design_speed = float(config["design_speed_rpm"])
    return {
        **corrected,
        "speed_pct": 100.0 * corrected["corrected_speed_rpm"] / design_speed,
        "inlet_total_pressure_pa": float(p0),
        "inlet_total_temperature_k": float(t0),
    }


def _level_rows(runs: list[dict[str, Any]], metric: str) -> list[dict[str, Any]]:
    rows = []
    for run in sorted(runs, key=lambda row: -float(row.get("level") or 0)):
        value = (run.get("values") or {}).get(metric)
        if run.get("status") != "ok" or not isinstance(value, (int, float)) or not math.isfinite(float(value)):
            continue
        numerical = (run.get("numerical") or {}).get(metric) or {}
        rows.append(
            {
                "label": str(run.get("label") or run.get("level")),
                "factor": float(run.get("level") or 1.0),
                "regions": {},
                "value": float(value),
                "last": float(value),
                "u_iteration": float(numerical.get("u_iteration") or 0.0),
                "drift": numerical.get("drift"),
                "cells": run.get("cells"),
                "dim": 3,
            }
        )
    return rows


def _point(
    simulation: str,
    case: str,
    order: int,
    runs: list[dict[str, Any]],
    expected_levels: int,
    config: dict[str, Any],
    calibration: calibration_api.Calibration,
    *,
    require_terminal: bool = False,
    level_labels: list[str] | None = None,
) -> dict[str, Any]:
    finest = min(
        (r for r in runs if r.get("status") == "ok"), key=lambda r: float(r.get("level") or math.inf), default=None
    )
    if finest is None:
        last = min(runs, key=lambda r: float(r.get("level") or math.inf), default={})
        return {
            "simulation": simulation,
            "case": case,
            "order": order,
            "classification": last.get("branch_status") or "numerical_failure",
            "reason": last.get("branch_reason") or last.get("error") or "no successful mesh level",
            "search_boundary": last.get("search_boundary"),
        }
    condition = _condition(finest, config)
    if condition is None:
        return {
            "simulation": simulation,
            "case": case,
            "order": order,
            "classification": "missing",
            "reason": "speed, inlet totals, or mass flow missing",
        }
    tolerance = float(config.get("refinement_tolerance", 0.05))
    studies = {
        metric: study(
            _level_rows(runs, metric),
            expected=expected_levels,
            tolerance=tolerance,
            formal_order=float(config.get("formal_order", 2.0)),
        )
        for metric in METRICS
    }
    terminals = [{**r["terminal_admission"], "case": case, "level": r["label"]}
                 for r in runs if r.get("terminal_admission") and r.get("label") is not None]
    terminal_ok = True
    if require_terminal or terminals:
        labels = [t["level"] for t in terminals]
        expected = level_labels if level_labels is not None else [r.get("label") or "" for r in runs]
        terminal_ok = (len(labels) == len(set(labels)) == len(expected) == expected_levels and set(labels) == set(expected)
                       and all(t["status"] == "admitted" for t in terminals))
        studies = {metric: qualify_terminal(s, terminals, expected) for metric, s in studies.items()}
    values = dict(finest["values"])
    values["corrected_mass_flow_kgs"] = condition["corrected_mass_flow_kgs"]
    values["corrected_speed_rpm"] = condition["corrected_speed_rpm"]
    values["speed_pct"] = condition["speed_pct"]
    interface = finest.get("interface_conservation") or []
    interface_defect = max(
        (float(row.get(key) or 0.0) for row in interface for key in ("mass", "total_enthalpy", "axial_momentum")),
        default=0.0,
    )
    intervals = {}
    uncertainty_complete = True
    for metric, calibration_quantity in CALIBRATION_QUANTITIES.items():
        value = float(values[metric])
        source_metric = "mass_flow" if metric == "corrected_mass_flow_kgs" else metric
        u_num = float(studies[source_metric].get("u_numerical") or 0.0)
        if metric == "corrected_mass_flow_kgs" and values["mass_flow"]:
            u_num *= value / float(values["mass_flow"])
        u_input = _uncertainty_value(config, "input", metric, value)
        u_operator = _uncertainty_value(config, "operator", metric, value)
        uncertainty_complete &= u_input is not None and u_operator is not None
        intervals[metric] = calibration_api.calibrated_interval(
            value,
            calibration_quantity,
            calibration,
            u_numerical=u_num,
            u_input=float(u_input or 0.0),
            u_operator=float(u_operator or 0.0),
            interface_defect=interface_defect,
        )
        intervals[metric]["components"].update(
            numerical_1sigma=u_num,
            input_1sigma=u_input,
            operator_1sigma=u_operator,
        )
    classification = finest.get("branch_status") or ("stable" if finest.get("converged") else "censored")
    reason = finest.get("branch_reason") or ""
    if not terminal_ok:
        classification, reason = "censored", "incomplete adaptive terminal qualification across the mesh ladder"
    return {
        "simulation": simulation,
        "case": case,
        "order": order,
        "classification": classification,
        "reason": reason,
        "level": finest.get("label"),
        "cells": finest.get("cells"),
        "outlet_pressure_pa": finest.get("outlet_pressure"),
        "values": values,
        "studies": studies,
        "intervals": intervals,
        "uncertainty_complete": uncertainty_complete,
        "interface_conservation": interface,
        "row_reductions": finest.get("row_reductions") or [],
        "station_reductions": finest.get("station_reductions") or [],
        "search_boundary": finest.get("search_boundary"),
    }


def _speedline(
    points: list[dict[str, Any]], config: dict[str, Any], calibration: calibration_api.Calibration
) -> dict[str, Any]:
    stable = [p for p in points if p.get("classification") == "stable" and p.get("values")]
    stable.sort(key=lambda p: p["order"])
    flows = [float(p["values"]["corrected_mass_flow_kgs"]) for p in stable]
    prs = [float(p["values"]["total_pressure_ratio"]) for p in stable]
    back_pressures = [p.get("outlet_pressure_pa") for p in stable]
    flow_tol = float(config.get("monotonic_flow_tolerance_rel", 0.002))
    pr_tol = float(config.get("monotonic_pr_tolerance_rel", 0.002))
    order_ok = bool(stable) and all(
        flows[i] <= flows[i - 1] * (1.0 + flow_tol) and prs[i] >= prs[i - 1] * (1.0 - pr_tol)
        for i in range(1, len(stable))
    )
    pressure_order_ok = all(
        back_pressures[i] is None
        or back_pressures[i - 1] is None
        or float(back_pressures[i]) >= float(back_pressures[i - 1])
        for i in range(1, len(stable))
    )
    choke = sorted(stable, key=lambda p: float(p["values"]["corrected_mass_flow_kgs"]), reverse=True)[:2]
    choke_delta = (
        abs(float(choke[0]["values"]["corrected_mass_flow_kgs"]) - float(choke[1]["values"]["corrected_mass_flow_kgs"]))
        / max(float(choke[0]["values"]["corrected_mass_flow_kgs"]), 1e-30)
        if len(choke) == 2
        else None
    )
    choke_ok = choke_delta is not None and choke_delta <= float(config.get("choke_plateau_tolerance_rel", 0.01))
    boundary = min(stable, key=lambda p: float(p["values"]["corrected_mass_flow_kgs"]), default=None)
    operating = max(stable, key=lambda p: float(p["values"]["isentropic_efficiency"]), default=None)
    if config.get("operating_flow_kgs") is not None and stable:
        target = float(config["operating_flow_kgs"])
        operating = min(stable, key=lambda p: abs(float(p["values"]["corrected_mass_flow_kgs"]) - target))
    boundary_interval = None
    boundary_calibrated = None
    boundary_uncertainty_complete = False
    stall_margin = None
    if boundary:
        flow = float(boundary["values"]["corrected_mass_flow_kgs"])
        u_num = float(boundary["studies"]["mass_flow"].get("u_numerical") or 0.0)
        unstable_flows = [
            float((p.get("search_boundary") or {}).get("mass_flow"))
            for p in points
            if (p.get("search_boundary") or {}).get("mass_flow") is not None
        ]
        bracket = min((abs(v - flow) for v in unstable_flows), default=0.0)
        half = max(2.0 * u_num, bracket)
        boundary_interval = [flow - half, flow + half]
        boundary_input = _uncertainty_value(config, "input", "numerical_stall_proxy_flow", flow)
        boundary_operator = _uncertainty_value(config, "operator", "numerical_stall_proxy_flow", flow)
        boundary_uncertainty_complete = boundary_input is not None and boundary_operator is not None
        boundary_calibrated = calibration_api.calibrated_interval(
            flow,
            "numerical_stall_proxy_flow",
            calibration,
            u_numerical=max(u_num, 0.5 * bracket),
            u_input=float(boundary_input or 0.0),
            u_operator=float(boundary_operator or 0.0),
        )
        if operating:
            op_flow = float(operating["values"]["corrected_mass_flow_kgs"])
            stall_margin = 100.0 * (op_flow - flow) / max(op_flow, 1e-30)
    speed = float(stable[0]["values"]["speed_pct"]) if stable else float(points[0].get("speed_pct") or 0.0)
    return {
        "speed_pct": speed,
        "points": points,
        "stable_points": len(stable),
        "ordered_throttle": {
            "ok": order_ok and pressure_order_ok,
            "flow_pr": order_ok,
            "back_pressure": pressure_order_ok,
        },
        "choke": {
            "ok": choke_ok,
            "relative_flow_difference": choke_delta,
            "point_cases": [p["case"] for p in choke],
        },
        "stability_boundary": {
            "kind": "steady_numerical_branch_proxy",
            "physical_stall_validated": False,
            "case": boundary.get("case") if boundary else None,
            "corrected_mass_flow_kgs": float(boundary["values"]["corrected_mass_flow_kgs"]) if boundary else None,
            "numerical_interval": boundary_interval,
            "calibrated": boundary_calibrated,
            "uncertainty_complete": boundary_uncertainty_complete,
            "stall_margin_proxy_pct": stall_margin,
        },
        "operating_case": operating.get("case") if operating else None,
    }


def _identity(
    simulations: dict[str, Any],
    definitions: list[dict[str, Any]],
    calibration: calibration_api.Calibration,
    operator: OperatorSpec,
) -> dict[str, Any]:
    expected = calibration.method_identity
    actual = []
    for definition in definitions:
        result = simulations.get(definition["id"]) or {}
        if definition.get("solver") != "su2":
            continue
        actual.append(result.get("method_identity") or {})
    expected_image = str(expected.get("image") or "")
    expected_base, _, expected_digest = expected_image.partition("@")

    def turbulence_name(value: Any) -> str:
        text = "".join(ch for ch in str(value).lower() if ch.isalnum())
        return text.replace("v2003m", "2003m")

    checks = {
        "operator": expected.get("measurement_operator") == f"{operator.id}@{operator.version}",
        "mesh_rev": bool(actual) and all(row.get("mesh_rev") == str(expected.get("mesh_rev")) for row in actual),
        "oh_rev": bool(actual) and all(row.get("oh_rev") == expected.get("oh_rev") for row in actual),
        "solve_rev": bool(actual) and all(row.get("solve_rev") == str(expected.get("solve_rev")) for row in actual),
        "turbulence": bool(actual)
        and all(
            turbulence_name(expected.get("turbulence")) in turbulence_name(row.get("turbulence")) for row in actual
        ),
        "solver_image": bool(actual)
        and all(
            row.get("image") == expected_base
            and (not expected_digest or str(row.get("digest") or "").removeprefix("@") == expected_digest)
            for row in actual
        ),
    }
    return {"ok": all(checks.values()), "checks": checks, "expected": expected, "actual": actual}


def _csv(path: Path, speedlines: list[dict[str, Any]], map_hash: str) -> None:
    fields = [
        "map_hash",
        "speed_pct",
        "case",
        "classification",
        "corrected_speed_rpm",
        "corrected_mass_flow_kgs",
        "total_pressure_ratio",
        "total_temperature_ratio",
        "isentropic_efficiency",
        "pr_interval_low",
        "pr_interval_high",
        "efficiency_interval_low",
        "efficiency_interval_high",
    ]
    with path.open("w", newline="") as fh:
        writer = csv.DictWriter(fh, fieldnames=fields)
        writer.writeheader()
        for line in speedlines:
            for point in line["points"]:
                values = point.get("values") or {}
                intervals = point.get("intervals") or {}
                pr = (intervals.get("total_pressure_ratio") or {}).get("interval") or [None, None]
                eff = (intervals.get("isentropic_efficiency") or {}).get("interval") or [None, None]
                writer.writerow(
                    {
                        "map_hash": map_hash,
                        "speed_pct": line["speed_pct"],
                        "case": point["case"],
                        "classification": point["classification"],
                        "corrected_speed_rpm": values.get("corrected_speed_rpm"),
                        "corrected_mass_flow_kgs": values.get("corrected_mass_flow_kgs"),
                        "total_pressure_ratio": values.get("total_pressure_ratio"),
                        "total_temperature_ratio": values.get("total_temperature_ratio"),
                        "isentropic_efficiency": values.get("isentropic_efficiency"),
                        "pr_interval_low": pr[0],
                        "pr_interval_high": pr[1],
                        "efficiency_interval_low": eff[0],
                        "efficiency_interval_high": eff[1],
                    }
                )


def _polyline(points: list[tuple[float, float]], xlim: tuple[float, float], ylim: tuple[float, float]) -> str:
    if not points:
        return ""
    x0, x1 = xlim
    y0, y1 = ylim
    return " ".join(
        f"{50 + 720 * (x - x0) / max(x1 - x0, 1e-30):.2f},{350 - 300 * (y - y0) / max(y1 - y0, 1e-30):.2f}"
        for x, y in points
    )


def _html(path: Path, artifact: dict[str, Any]) -> None:
    lines = artifact["speedlines"]
    points = [
        (float(p["values"]["corrected_mass_flow_kgs"]), float(p["values"]["total_pressure_ratio"]))
        for line in lines
        for p in line["points"]
        if p.get("classification") == "stable" and p.get("values")
    ]
    xlim = (min((x for x, _ in points), default=0.0), max((x for x, _ in points), default=1.0))
    ylim = (min((y for _, y in points), default=1.0), max((y for _, y in points), default=2.0))
    colours = ("#4cc9f0", "#f72585", "#fca311", "#90be6d", "#9b5de5")
    curves = []
    for i, line in enumerate(lines):
        curve = [
            (float(p["values"]["corrected_mass_flow_kgs"]), float(p["values"]["total_pressure_ratio"]))
            for p in line["points"]
            if p.get("classification") == "stable" and p.get("values")
        ]
        curve.sort()
        curves.append(
            f'<polyline fill="none" stroke="{colours[i % len(colours)]}" stroke-width="3" points="{_polyline(curve, xlim, ylim)}"/>'
        )
    payload = html.escape(json.dumps(artifact, indent=2))
    path.write_text(
        "<!doctype html><meta charset='utf-8'><title>Compressor map</title>"
        "<style>body{font:14px system-ui;background:#10141c;color:#e8edf5;margin:24px}svg{background:#171d28;border-radius:10px}"
        "code,pre{white-space:pre-wrap}.hold{color:#fca311}.pass{color:#90be6d}.fail{color:#f72585}</style>"
        f"<h1>Compressor map <span class='{artifact['decision'].lower()}'>{artifact['decision']}</span></h1>"
        f"<p>Hash <code>{artifact['map_hash']}</code>. Steady branch boundary is a numerical proxy, not physical stall.</p>"
        "<svg viewBox='0 0 800 400' width='100%' role='img'><text x='340' y='390' fill='white'>corrected mass flow (kg/s)</text>"
        "<text x='5' y='30' fill='white'>total pressure ratio</text>"
        + "".join(curves)
        + "</svg><details><summary>Bound data</summary><pre>"
        + payload
        + "</pre></details>"
    )


def build(
    results_dir: Path,
    simulations: dict[str, Any],
    definitions: list[dict[str, Any]],
    config: dict[str, Any],
) -> dict[str, Any]:
    """Reduce completed SU2 runs and write deterministic JSON/CSV/HTML artifacts."""

    results_dir = Path(results_dir)
    if float(config.get("design_speed_rpm") or 0.0) <= 0 or float(config.get("design_flow_kgs") or 0.0) <= 0:
        raise ValueError("compressor_map needs positive design_speed_rpm and design_flow_kgs")
    if not config.get("calibration") or config.get("operator") not in OPERATORS:
        raise ValueError("compressor_map needs a calibration file and a measurement operator (measurement.OPERATORS)")
    calibration_path = Path(config["calibration"])
    if not calibration_path.is_absolute():
        calibration_path = REPO_ROOT / calibration_path
    calibration = calibration_api.load(calibration_path)
    operator = OPERATORS[config["operator"]]
    operator_source_hashes = {}
    for source in operator.source:
        path = Path(source)
        path = path if path.is_absolute() else REPO_ROOT / path
        if path.is_file():
            operator_source_hashes[source] = hashlib.sha256(path.read_bytes()).hexdigest()
    selected = [d for d in definitions if d.get("solver") == "su2" and d.get("settings", {}).get("compressor_map")]
    if not selected:
        raise ValueError("compressor_map has no participating SU2 simulation")
    points_by_speed: dict[float, list[dict[str, Any]]] = defaultdict(list)
    required_terminals = {}
    for definition in selected:
        result = simulations.get(definition["id"]) or {}
        by_case: dict[str, list[dict[str, Any]]] = defaultdict(list)
        for run in result.get("runs") or []:
            by_case[str(run.get("case"))].append(run)
        order = {str(case): i for i, case in enumerate(definition.get("cases") or [])}
        terminal_case = definition["settings"].get("adaptive_terminal_case")
        if terminal_case is not None:
            required_terminals[definition["id"]] = {"case": terminal_case, "levels": definition.get("level_labels"),
                                                    "count": definition.get("level_count")}
        for case, runs in by_case.items():
            point = _point(
                definition["id"],
                case,
                order.get(case, len(order)),
                runs,
                int(definition.get("level_count") or 1),
                config,
                calibration,
                require_terminal=case == terminal_case,
                level_labels=definition.get("level_labels"),
            )
            condition = next((_condition(run, config) for run in runs if _condition(run, config) is not None), None)
            speed_pct = float(
                point.get("values", {}).get("speed_pct")
                or (condition or {}).get("speed_pct")
                or definition["settings"].get("map_speed_pct")
                or 0.0
            )
            point["speed_pct"] = speed_pct
            points_by_speed[round(speed_pct, 6)].append(point)
    speedlines = [_speedline(points_by_speed[speed], config, calibration) for speed in sorted(points_by_speed)]
    required = [float(x) for x in config.get("required_speeds_pct") or []]
    present = [line["speed_pct"] for line in speedlines]
    speeds_ok = all(
        any(abs(actual - wanted) <= float(config.get("speed_tolerance_pct", 0.25)) for actual in present)
        for wanted in required
    )
    identity = _identity(simulations, selected, calibration, operator)
    operator_file = str(calibration.method_identity.get("measurement_operator_file") or "")
    identity["checks"]["operator_file"] = operator_file in operator_source_hashes
    identity["ok"] = all(identity["checks"].values())
    interface_checks = []
    for line in speedlines:
        for point in line["points"]:
            rows = point.get("interface_conservation") or []
            if rows:
                defects = {
                    key: max(float(row.get(key) or 0.0) for row in rows)
                    for key in ("mass", "total_enthalpy", "axial_momentum")
                }
                interface_checks.append(calibration_api.interface_release(defects, calibration))
    uncertainty_complete = all(
        point.get("uncertainty_complete")
        for line in speedlines
        for point in line["points"]
        if point.get("classification") == "stable"
    ) and all(line["stability_boundary"]["uncertainty_complete"] for line in speedlines)
    resolved = all(
        all((point.get("studies") or {}).get(metric, {}).get("resolved") for metric in METRICS)
        for line in speedlines
        for point in line["points"]
        if point.get("classification") == "stable"
    )
    utility = {"pressure_ratio": True, "efficiency": True, "boundary_flow": True}
    for line in speedlines:
        for point in line["points"]:
            if point.get("classification") != "stable":
                continue
            values = point["values"]
            utility["pressure_ratio"] &= 2.0 * float(
                point["studies"]["total_pressure_ratio"].get("u_numerical") or 0.0
            ) <= 0.015 * abs(float(values["total_pressure_ratio"]))
            utility["efficiency"] &= (
                2.0 * float(point["studies"]["isentropic_efficiency"].get("u_numerical") or 0.0) <= 0.01
            )
        boundary = line["stability_boundary"]
        if boundary["numerical_interval"] and boundary["corrected_mass_flow_kgs"]:
            utility["boundary_flow"] &= 0.5 * (
                boundary["numerical_interval"][1] - boundary["numerical_interval"][0]
            ) <= 0.025 * abs(boundary["corrected_mass_flow_kgs"])
        else:
            utility["boundary_flow"] = False
    hard_checks = {
        "required_speedlines": speeds_ok,
        "minimum_stable_points": all(
            line["stable_points"] >= int(config.get("minimum_stable_points", 4)) for line in speedlines
        ),
        "ordered_throttle": all(line["ordered_throttle"]["ok"] for line in speedlines),
        "choke_plateau": all(line["choke"]["ok"] for line in speedlines),
        "interface_limits": bool(interface_checks) and all(row["ok"] for row in interface_checks),
        "method_identity": identity["ok"],
    }
    if required_terminals:
        stable = {(p["simulation"], p["case"]) for line in speedlines for p in line["points"]
                  if p.get("classification") == "stable"}
        hard_checks["adaptive_terminal_cases"] = all((name, rule["case"]) in stable for name, rule in required_terminals.items())
    if not all(hard_checks.values()):
        decision = "FAIL"
    elif not (uncertainty_complete and resolved and all(utility.values())):
        decision = "HOLD"
    else:
        decision = "PASS"
    cycle_map, cycle_reason = None, None
    try:
        from opencad.sim.reduced.cycle import map_from_speedlines

        cycle_points = [
            {
                "speed_pct": point["values"]["speed_pct"],
                "status": "ok",
                "mass_flow": point["values"]["corrected_mass_flow_kgs"],
                "total_pressure_ratio": point["values"]["total_pressure_ratio"],
                "isentropic_efficiency": point["values"]["isentropic_efficiency"],
            }
            for line in speedlines
            for point in line["points"]
            if point.get("classification") == "stable"
        ]
        cycle_map = map_from_speedlines(cycle_points, float(config["design_flow_kgs"]))
    except ValueError as exc:
        cycle_reason = str(exc)
    bound_simulations = {d["id"]: _bound_simulation(simulations.get(d["id"]) or {}) for d in selected}
    bound = {
        "method_revision": METHOD_REV,
        "config": config,
        "calibration_hash": calibration.calibration_hash,
        "operator": operator.record(),
        "operator_source_hashes": operator_source_hashes,
        "simulations": bound_simulations,
    }
    if required_terminals:
        bound["adaptive_terminal_cases"] = required_terminals
    map_hash = _sha(bound)
    artifact = {
        "schema": SCHEMA,
        "status": "ok" if speedlines else "incomplete",
        "decision": decision,
        "map_hash": map_hash,
        "method_revision": METHOD_REV,
        "operator": operator.record(),
        "operator_source_hashes": operator_source_hashes,
        "calibration": {
            "id": calibration.id,
            "version": calibration.version,
            "hash": calibration.calibration_hash,
            "path": str(calibration_path),
        },
        "identity": identity,
        "quality": {
            "ok": all(hard_checks.values()),
            "checks": hard_checks,
            "uncertainty_complete": uncertainty_complete,
            "refinement_resolved": resolved,
            "decision_utility": utility,
            "interface_checks": interface_checks,
        },
        "speedlines": speedlines,
        "cycle_map": cycle_map,
        "cycle_map_deferred_because": cycle_reason,
        "source_hash": _sha(bound["simulations"]),
        "source_bindings": {name: _sha(result) for name, result in bound_simulations.items()},
    }
    if required_terminals:
        artifact["adaptive_terminal_cases"] = required_terminals
    json_path = results_dir / "compressor-map.json"
    csv_path = results_dir / "compressor-map.csv"
    html_path = results_dir / "map.html"
    dump_json(json_path, artifact)
    _csv(csv_path, speedlines, map_hash)
    _html(html_path, artifact)
    short = map_hash[:12]
    dump_json(results_dir / f"compressor-map-{short}.json", artifact)
    (results_dir / f"compressor-map-{short}.csv").write_bytes(csv_path.read_bytes())
    dump_json(
        results_dir / "calibration.json",
        {
            "calibration": artifact["calibration"],
            "operator": operator.record(),
            "identity": identity,
            "map_hash": map_hash,
            "decision": decision,
        },
    )
    return {
        "status": artifact["status"],
        "decision": decision,
        "map_hash": map_hash,
        "json": str(json_path),
        "csv": str(csv_path),
        "html": str(html_path),
        "quality": artifact["quality"],
        "identity": identity,
        "speedlines": len(speedlines),
    }
