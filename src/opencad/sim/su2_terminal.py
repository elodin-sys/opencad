"""Opt-in qualification of a returned single-row rotor search final. Also imported by the standalone guest."""
import hashlib
import math
from pathlib import Path
import re

MONITORS = {"mass_flow", "isentropic_efficiency", "total_pressure_ratio", "total_temperature_ratio", "exit_flow_angle"}
FILES = ("run.cfg", "history.csv", "surface_flow.dat", "log.su2")


def file_hash(path):
    with path.open("rb") as stream:
        h = hashlib.sha256()
        for chunk in iter(lambda: stream.read(1024 * 1024), b""):
            h.update(chunk)
        return h.hexdigest()


def capture(directory, identity, policy, inherited_peak, stopped, attempt):
    """Bind the cold-start reference and actual applied deck to the final surviving a correction or rollback."""
    record = {"schema": 1, "identity": identity, "policy": policy, "attempt": attempt,
              "inherited_peak": inherited_peak, "driver_stopped_at": stopped}
    record["files"] = {name: file_hash(Path(directory) / name) for name in FILES if (Path(directory) / name).is_file()}
    return record


def final_checks(policy, inherited_peak, series, residual):
    """Check the last consecutive scheduled windows and the window ending at the exact returned row."""
    n = len(residual)
    if (set(series) != MONITORS or n == 0 or any(len(v) != n for v in series.values())
        or not all(math.isfinite(x) for values in (residual, *series.values()) for x in values)
        or inherited_peak is not None and not (isinstance(inherited_peak, (float, int)) and math.isfinite(inherited_peak))):
        return {"status": "unverified", "reason": "incomplete physical or residual history"}
    window, hits, cadence = policy["window"], policy["hits"], policy["every"]
    begin = max(policy["start"], 2 * window)
    last = begin + (n - begin) // cadence * cadence if n >= begin else None
    if n < begin + (hits - 1) * cadence:
        return {"status": "not_admitted", "rows": n, "last_check": last, "final_check": n,
                "reason": "too few terminal iterations"}
    first = last - (hits - 1) * cadence
    checks = list(range(first, last + 1, cadence))
    if n != last:
        checks.append(n)
    indices = {"rows": n, "first_check": first, "last_check": last, "final_check": n}
    for i in checks:
        failed_window = "returned endpoint" if i > last else "scheduled checkpoint"
        peak = max(residual[:i])
        if inherited_peak is not None:
            peak = max(inherited_peak, peak)
        if policy["drop"] and math.fsum(residual[i-window:i])/window > peak - policy["drop"]:
            return {**indices, "status": "not_admitted", "failed_at": i, "failed_window": failed_window, "reason": "density residual drop"}
        for name, v in series.items():
            tail = v[i-window:i]
            mean = math.fsum(tail) / window
            change = abs(mean - math.fsum(v[i-2*window:i-window]) / window)
            sd = math.sqrt(math.fsum((x - mean)**2 for x in tail) / window)
            if change >= max(policy["bounds"][name] * window / 1000, policy["noise"] * sd):
                return {**indices, "status": "not_admitted", "failed_at": i, "failed_window": failed_window, "reason": name}
    return {**indices, "status": "admitted", "reason": "final physical and density checks passed"}


def verify(directory, done, started, key, case, label, policy, series, residual, indices):
    record = done.get("terminal_admission")
    unknown = {"status": "unverified", "reason": "missing or mismatched terminal evidence"}
    if not isinstance(record, dict) or record.get("schema") != 1 or done.get("code") != 0:
        return unknown
    identity = started.get("terminal_identity")
    if (not isinstance(identity, dict) or identity != record.get("identity") or identity.get("case") != case
        or identity.get("level") != label or identity.get("key") != key or started.get("hash") != key
        or not isinstance(identity.get("occurrence"), str) or not re.fullmatch(r"[a-f0-9]{32}", identity["occurrence"])
        or record.get("policy") != policy or "inherited_peak" not in record
        or record.get("outlet_pressure") != done.get("outlet_pressure") or type(done.get("outlet_pressure")) not in (float, int)
        or not math.isfinite(done["outlet_pressure"]) or done["outlet_pressure"] <= 0):
        return unknown
    files = record.get("files")
    if not isinstance(files, dict) or set(files) != set(FILES):
        return unknown
    try:
        if any(file_hash(Path(directory) / name) != files[name] for name in FILES):
            return {**unknown, "reason": "final output or applied deck changed"}
        deck = (Path(directory) / "run.cfg").read_text()
    except OSError:
        return {**unknown, "reason": "missing final output or applied deck"}
    pressures = re.findall(r"\boutlet,\s*STATIC_PRESSURE_1D,\s*(\d+(?:\.\d*)?(?:[Ee][+-]?\d+)?)\s*,", deck)
    if len(pressures) != 1 or float(pressures[0]) != float("%.9g" % done["outlet_pressure"]):
        return {**unknown, "reason": "final deck does not match the reported back pressure"}
    if len(indices) != len(residual) or any(x != i for i, x in enumerate(indices)):
        return {**unknown, "reason": "incomplete terminal iteration sequence"}
    return {**final_checks(policy, record["inherited_peak"], series, residual),
            "occurrence": identity["occurrence"], "driver_stopped_at": record.get("driver_stopped_at")}


def qualify(study, terminals, expected_labels):
    """Preserve mesh-only resolution, uncertainty and values. Require independently admitted contributing finals."""
    reasons = [f"{r['case']} level {r['level']}: {r['status']} ({r['reason']})" for r in terminals if r["status"] != "admitted"]
    labels = [r["level"] for r in terminals]
    if len(set(labels)) != len(labels) or sorted(labels) != sorted(expected_labels):
        reasons.append("missing or duplicate terminal mesh levels")
    return {**study, "mesh_resolved": study["resolved"], "terminal_admission": terminals,
            "resolved": False if reasons else study["resolved"], "unresolved_because": [*study.get("unresolved_because", []), *reasons]}
