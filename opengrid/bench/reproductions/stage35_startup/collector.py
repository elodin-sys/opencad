"""Stage and read the bounded U201-to-U222 Stage 35 startup diagnostic."""

import argparse
import csv
import gzip
import hashlib
import io
import json
import math
import os
import re
import shutil
import struct
import sys
from decimal import Decimal
from pathlib import Path

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE.parent))
from stage35_thermal import BASE_FIELDS, FLOOR_K, GRID_VELOCITY, scan

REFERENCE_SHA = "cca63dd25a268424fb5e6fc9e511af412ca6f983632708eec266deb7b2dd5424"
COUNTERS = ["Time_Iter", "Outer_Iter", "Inner_Iter"]
RESIDUALS = ["rms[" + var + "]" for var in ("Rho", "RhoU", "RhoV", "RhoW", "RhoE", "k", "w")]
N = 21
FIRST = 201


def require(condition, message):
    if not condition:
        raise ValueError(message)


def digest(blob):
    return hashlib.sha256(blob).hexdigest()


def file_sha(path):
    with path.open("rb") as stream:
        return hashlib.file_digest(stream, "sha256").hexdigest()


def reference():
    raw = (HERE / "reference.json").read_bytes()
    require(digest(raw) == REFERENCE_SHA, "Changed Stage 35 input and site reference")
    return json.loads(raw)


def deck(source, spec):
    out = dict(source)
    for name, before, after in (
        ("run.cfg", "RESTART_SOL= NO", "RESTART_SOL= YES"),
        ("run.cfg", "CFL_NUMBER= 10", "CFL_NUMBER= 100"),
        ("run.cfg", "OUTER_ITER= 201", "OUTER_ITER= 21"),
        (
            "zone_1.cfg",
            "RAMP_MOTION_FRAME_COEFF= (0.0, 20.0, 3000)",
            "RAMP_MOTION_FRAME_COEFF= (120.21967533333334, 19, 2660)",
        ),
    ):
        require(out[name].splitlines().count(before) == 1, "Missing or ambiguous native setting: " + before)
        out[name] = out[name].replace(before + "\n", after + "\n")
    # The actual baseline zone history contains ITER and the seven RMS_RES columns.
    probes = [
        f"{name} : Probe{{TEMPERATURE}}[{', '.join(map(str, site['xyz']))}]" for name, site in spec["sites"].items()
    ]
    out["zone_1.cfg"] += "\nHISTORY_OUTPUT= ( ITER, RMS_RES, CUSTOM )\nCUSTOM_OUTPUTS= '" + "; ".join(probes) + "'\n"
    return out


def prepare(input_dir, donor, out):
    spec = reference()
    sources = {name: input_dir / name for name in spec["input_sha256"]}
    hashes = dict(spec["input_sha256"])
    for zone in spec["zones"]:
        i = zone["number"]
        name = f"window/initial_{i}.dat"
        sources[name] = donor / f"restart_{i}.dat"
        hashes[name] = zone["U201_sha256"]
    for name, path in sources.items():
        require(file_sha(path) == hashes[name], "Original input digest mismatch: " + name)
    expected = deck(spec["source_decks"], spec)
    # Hard links make a normal self-contained transfer layout without duplicating the huge fields.
    # The ordinary native decks only read mesh, profiles and initial_*.dat.
    out.mkdir()
    try:
        (out / "window").mkdir()
        for name, path in sources.items():
            dest = out / name
            if dest.name in expected:
                dest.write_text(expected[dest.name])
            else:
                os.link(path, dest)
    except BaseException:
        shutil.rmtree(out)
        raise
    return {
        "prepared": str(out),
        "solver_workdir": "window",
        "original_sha256": hashes,
        "issued_deck_sha256": {name: digest(text.encode()) for name, text in expected.items()},
        "required_image": spec["image"],
        "required_ranks": spec["ranks"],
    }


def table(raw, first, expected, issues=None):
    if issues is not None and raw and not raw.endswith((b"\n", b"\r")):
        raw = raw[: raw.rfind(b"\n") + 1]
        issues.append("Incomplete trailing native line")
    # SU2 pads its quoted names with spaces on each side of the comma.
    rd = csv.reader(io.StringIO(raw.decode("ascii")), skipinitialspace=True)
    header = [x.strip() for x in next(rd, [])]
    require(header == expected, "Wrong or reordered native history columns")
    rows = []
    for offset, row in enumerate(rd):
        require(len(row) == len(header) and offset < N, "Incomplete or extra native history row")
        values = dict(zip(header, row, strict=True))
        require(
            [float(values[k]) for k in COUNTERS] == [0, first + offset, 0], "Native iteration counter out of sequence"
        )
        for name in header:
            float(values[name])
        rows.append(values)
    return rows


def baseline(spec):
    raw = gzip.decompress((HERE / "stations.csv.gz").read_bytes())
    require(digest(raw) == spec["reference_csv_sha256"], "Changed 368-rank station overlap")
    header = [s.strip() for s in next(csv.reader(io.StringIO(raw.decode("ascii")), skipinitialspace=True))]
    rows = table(raw, FIRST, header)
    require(len(rows) == N and len(header) == 63, "Missing original stations")
    return header, rows


def summarize_site(raw, initial):
    samples = [{"update": FIRST, "temperature_K": initial}]
    first_invalid = None
    for i, text in enumerate(raw, FIRST + 1):
        measured = float(text)
        if not math.isfinite(measured):
            first_invalid = first_invalid or i
            continue
        samples.append({"update": i, "temperature_K": measured})
    peak = max(samples, key=lambda v: v["temperature_K"])
    minimum = min(samples, key=lambda v: v["temperature_K"])
    return {
        "U201_K": initial,
        "first_nonfinite_update": first_invalid,
        "first_below_100K": next((p["update"] for p in samples if p["temperature_K"] < FLOOR_K), None),
        "peak": peak,
        "peak_rise_from_U201_K": peak["temperature_K"] - initial,
        "minimum": minimum,
        "history_K": [float(x) if math.isfinite(float(x)) else None for x in raw],
    }


def selections(log, sites):
    matched = {k: [] for k in sites}
    native_success = False
    with log.open(errors="replace") as stream:
        for line in stream:
            native_success |= "Exit Success (SU2_CFD)" in line
            hit = re.search(r"\bProbe (\w+) is using global point (\d+), distance from target location is (\S+)", line)
            if hit and hit[1] in matched:
                matched[hit[1]].append((int(hit[2]), hit[3]))
    confirmed = {
        name: len(hits) == 1 and hits[0][0] == sites[name]["gid"] and float(hits[0][1]) == 0
        for name, hits in matched.items()
    }
    return native_success, confirmed


def terminal_rows(path, sites, expected_count):
    # Independent fixed native GID read, after authenticating the complete binary in scan().
    fields = BASE_FIELDS + GRID_VELOCITY
    rows = {}
    with path.open("rb") as f:
        require(
            struct.unpack("<5i", f.read(20))[:3] == (535532, len(fields), expected_count), "Wrong terminal rotor layout"
        )
        require([f.read(33).split(b"\0")[0].decode() for _ in fields] == list(fields), "Wrong terminal rotor channels")
        for name, site in sites.items():
            f.seek(20 + 33 * len(fields) + 8 * len(fields) * site["gid"])
            vals = struct.unpack("<13d", f.read(8 * len(fields)))
            require(list(vals[:3]) == site["xyz"], "Terminal coordinate mismatch for " + name)
            x, y = vals[:2]
            gx, gy = vals[10:12]
            radius2 = x * x + y * y
            omega = (x * gy - y * gx) / radius2 if radius2 > 0 else None
            rho, mx, my, mz, energy, k = vals[3:9]
            if all(math.isfinite(x) for x in vals) and rho > 0:
                temp = (energy / rho - 0.5 * sum((v / rho) ** 2 for v in (mx, my, mz)) - k) * (0.4 / 287.058)
            else:
                temp = None
            rows[name] = {
                "temperature_K": temp if temp is not None and math.isfinite(temp) else None,
                "grid_speed_rad_s": omega if omega is not None and math.isfinite(omega) else None,
            }
    return rows


def engineering_stations(rows, original):
    def metrics(r):
        def col(key):
            return float(r[key])

        m_in, m_out = 36 * col("MassFlowIn_1[1]"), 46 * col("MassFlowOut_2[1]")
        rotor, stator = 36 * col("MassFlowOut_1[1]"), 46 * col("MassFlowIn_2[1]")
        pr = col("TotPressureOut_2[1]") / col("TotPressureIn_1[1]")
        tr = col("TotTemperatureOut_2[1]") / col("TotTemperatureIn_1[1]")
        power_r, power_s = rotor * col("TotalEnthalpyOut_1[1]"), stator * col("TotalEntahalpyIn_2[1]")
        return {
            "pressure_ratio": pr,
            "temperature_ratio": tr,
            "annulus_inlet_kg_s": m_in,
            "annulus_outlet_kg_s": m_out,
            "interface_mass_signed_pct": 100 * (rotor - stator) / max(abs(rotor), abs(stator)),
            "interface_enthalpy_flow_signed_pct": 100 * (power_r - power_s) / max(abs(power_r), abs(power_s)),
        }

    diffs = []
    for index, (a, b) in enumerate(zip(rows, original)):
        x, y = metrics(a), metrics(b)
        diffs.append({"update": FIRST + 1 + index, "measured": x, "reference": y, "delta": {k: x[k] - y[k] for k in x}})
    columns = [k for k in original[0] if k not in COUNTERS]
    return {
        "updates": diffs,
        "max_absolute_delta_by_native_column": {
            k: max((abs(float(a[k]) - float(b[k])) for a, b in zip(rows, original)), default=None) for k in columns
        },
    }


def read_case(case, log, exit_code, terminal_hashes=None):
    spec = reference()
    for name, content in deck(spec["source_decks"], spec).items():
        require((case / name).read_bytes() == content.encode(), "Changed prepared deck: " + name)
    hashes = dict(spec["input_sha256"])
    for zone in spec["zones"]:
        hashes[f"window/initial_{zone['number']}.dat"] = zone["U201_sha256"]
    sources = {
        name: (case.parent / name if name == "mesh.su2" else case / Path(name).name)
        for name in hashes
        if not name.endswith(".cfg")
    }
    for name, path in sources.items():
        require(file_sha(path) == hashes[name], "Incorrect mesh, leakage or entering field: " + name)
    master_header, original = baseline(spec)
    sites = spec["sites"]
    success, selected = selections(log, sites)
    histories, errors = {}, []
    for name, cols in (
        ("run.csv", master_header),
        ("history_0.csv", COUNTERS + RESIDUALS + list(sites)),
        ("history_1.csv", COUNTERS + RESIDUALS),
    ):
        path = case / name
        if not path.is_file() or path.stat().st_size == 0:
            histories[name] = []
            errors.append("Missing or empty " + name)
            continue
        require(path.stat().st_size <= 1_000_000, "Oversized " + name)
        file_issues = []
        histories[name] = table(path.read_bytes(), 0, cols, file_issues)
        errors.extend(name + ": " + problem for problem in file_issues)
    count = {n: len(v) for n, v in histories.items()}
    rows = histories["history_0.csv"]
    if not all(selected.values()):
        errors.append("Missing or incorrect zero-distance rotor probe identity")
    if not success or exit_code != 0:
        errors.append("Incomplete native process")
    if any(n != N for n in count.values()):
        errors.append("Incomplete native histories")
    thermal = {
        name: summarize_site([r[name] for r in rows], site["U201_K"]) for name, site in sites.items() if selected[name]
    }
    nonfinite = {
        name: [FIRST + 1 + i for i, r in enumerate(values) if any(not math.isfinite(float(v)) for v in r.values())]
        for name, values in histories.items()
    }
    if any(nonfinite.values()):
        errors.append("Nonfinite native history value")
    station = None
    if not nonfinite["run.csv"]:
        try:
            station = engineering_stations(histories["run.csv"], original)
            require(
                all(math.isfinite(v) for row in station["updates"] for v in row["delta"].values()),
                "Nonfinite station reduction",
            )
        except (OverflowError, ZeroDivisionError, ValueError):
            station = None
            errors.append("Invalid station operands")
    zones = []
    if success and exit_code == 0 and all(n == N for n in count.values()):
        paths = [case / f"restart_{i}.dat" for i in (0, 1)]
        if all(p.is_file() for p in paths):
            for i, p in enumerate(paths):
                expected = terminal_hashes[i] if terminal_hashes else file_sha(p)
                census = scan(p, expected, BASE_FIELDS + (GRID_VELOCITY if i == 0 else ()))
                require(census["points"] == spec["zones"][i]["points"], "Terminal zone size mismatch")
                zones.append(census)
            temps = terminal_rows(paths[0], sites, spec["zones"][0]["points"])
            nominal_speed = 220 * 1803.29513 / 3000
            speeds = {name: v["grid_speed_rad_s"] for name, v in temps.items()}
            if any(v is None for v in speeds.values()):
                errors.append("Invalid terminal rotor grid speed")
            if zones[0]["sha256"] == spec["zones"][0]["U201_sha256"]:
                errors.append("Entering U201 rotor file was supplied as the terminal U222 field")
            for name, t in thermal.items():
                value = temps[name]["temperature_K"]
                t["terminal_grid_speed_rad_s"] = speeds[name]
                t["terminal_minus_scheduled_grid_speed_rad_s"] = (
                    speeds[name] - nominal_speed if speeds[name] is not None else None
                )
                text = rows[-1][name].strip()
                t["terminal_conserved_K"] = value
                t["terminal_probe_minus_conserved_K"] = (
                    float(text) - value if value is not None and math.isfinite(float(text)) else None
                )
                if value is not None and math.isfinite(float(text)):
                    half = 0.5 * float(Decimal(1).scaleb(Decimal(text).as_tuple().exponent))
                    t["terminal_agrees_at_probe_print_precision"] = abs(float(text) - value) <= half + 16 * math.ulp(
                        value
                    )
        else:
            errors.append("Missing final native restart pair")
    verdict = "partial" if errors else "complete"
    crossings = [v["first_below_100K"] for v in thermal.values() if v["first_below_100K"] is not None]
    return {
        "observation": verdict,
        "native_exit_code": exit_code,
        "native_success_marker": success,
        "verified_entering_inputs": {name: hashes[name] for name in sources},
        "scheduled_U201_grid_speed_rad_s": 200 * 1803.29513 / 3000,
        "scheduled_U222_grid_speed_rad_s": 220 * 1803.29513 / 3000,
        "completed_rows": count,
        "issues": errors,
        "sites_at_zero_distance": selected,
        "sites": thermal,
        "first_observed_probe_below_100K": min(crossings, default=None),
        "nonfinite_updates": nonfinite,
        "stations": station,
        "terminal_whole_zones": zones,
        "terminal_digest_source": "supplied" if terminal_hashes else "computed from returned files",
        "terminal_whole_zones_at_or_above_100K": all(z["below_floor"] == 0 and z["invalid_rows"] == 0 for z in zones)
        if len(zones) == 2
        else None,
    }


def main():
    ap = argparse.ArgumentParser(description=__doc__)
    sub = ap.add_subparsers(dest="command", required=True)
    prep = sub.add_parser("prepare")
    prep.add_argument("--input", type=Path, required=True)
    prep.add_argument("--donor", type=Path, required=True)
    prep.add_argument("--out", type=Path, required=True)
    sub.add_parser("reference")
    rd = sub.add_parser("read")
    rd.add_argument("--case", type=Path, required=True)
    rd.add_argument("--native-log", type=Path, required=True)
    rd.add_argument("--exit-code", type=int, required=True)
    rd.add_argument("--terminal-sha256", nargs=2, metavar=("ROTOR", "STATOR"))
    args = ap.parse_args()
    try:
        if args.command == "prepare":
            result = prepare(args.input, args.donor, args.out)
        elif args.command == "read":
            result = read_case(args.case, args.native_log, args.exit_code, args.terminal_sha256)
        else:
            spec = reference()
            _, ref = baseline(spec)
            result = {
                "first_update": FIRST + 1,
                "last_update": FIRST + len(ref),
                "required_image": spec["image"],
                "mesh_sha256": spec["input_sha256"]["mesh.su2"],
                "zones": spec["zones"],
                "sites": spec["sites"],
            }
        print(json.dumps(result, indent=2, allow_nan=False))
        return 1 if result.get("observation") == "partial" else 0
    except (OSError, ValueError, csv.Error, struct.error) as exc:
        print(json.dumps({"observation": "invalid", "reason": str(exc)}))
        return 2


if __name__ == "__main__":
    sys.exit(main())
