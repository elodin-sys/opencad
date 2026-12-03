"""Private candidate: check spatial resolution of the reported piecewise-linear curve."""
import numpy as np
from opencad.sim import study


def qualify(rows, profiles, mean_study, *, expected, tolerance, formal_order):
    """Give every finest coordinate and interpolant breakpoint a spatial ladder on common physical coordinates."""
    out = dict(mean_study, unresolved_because=list(mean_study.get("unresolved_because") or []))
    def decline(reason):
        out["resolved"] = False
        out["unresolved_because"].append(reason)
        out["series_discretisation"] = {"status": "unavailable", "reason": reason}
        return out

    if expected < 2 or len(rows) != expected or len({row["label"] for row in rows}) != expected:
        return decline("incomplete or duplicate curve mesh levels")
    if set(profiles) != {row["label"] for row in rows}:
        return decline("missing or foreign curve levels")
    levels = []
    for row in rows:
        p = profiles[row["label"]]
        x, y = np.asarray(p["x"], dtype=float), np.asarray(p["y"], dtype=float)
        if x.ndim != 1 or y.shape != x.shape or len(x) < 2 or not np.all(np.isfinite(x) & np.isfinite(y)) or not np.all(np.diff(x) > 0):
            return decline("curve coordinates/values must be finite and strictly ordered")
        levels.append((x, y))
    # Inspect the union of native interpolation breakpoints over the finest support.
    # Clamping an unavailable endpoint would silently invent a corresponding coarse measurement.
    left, right = levels[-1][0][[0, -1]]
    if any(x[0] > left or x[-1] < right for x, _ in levels):
        return decline("a coarser curve does not cover the complete finest physical interval")
    if any(a["factor"] <= b["factor"] or (a.get("cells") and b.get("cells") and a["cells"] >= b["cells"]) for a,b in zip(rows, rows[1:])):
        return decline("curve grids do not refine globally in the supplied order")
    stations = np.unique(np.concatenate([x[(x >= left) & (x <= right)] for x, _ in levels]))
    values = np.column_stack([np.interp(stations, x, y) for x, y in levels])
    u, resolved = [], []
    for sequence in values:
        # Only spatial uncertainty is estimated here. Temporal behavior remains covered by the original gate.
        local = [dict(row, value=float(v), u_iteration=0.0, drift=None) for row,v in zip(rows,sequence,strict=True)]
        st = study(local, expected=expected, tolerance=tolerance, formal_order=formal_order)
        u.append(st.get("u_discretisation"))
        resolved.append(st.get("resolved") is True)
    count = resolved.count(False)
    out["series_discretisation"] = {"status": "qualified" if not count else "unresolved", "x":stations.tolist(),
                                    "u_discretisation":u, "resolved":resolved, "unresolved_stations":count}
    if count:
        out["resolved"] = False
        out["unresolved_because"].append(f"curve spatial tolerance missed at {count} of {len(stations)} stations")
    return out
