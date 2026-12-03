"""Compare the physical power balance on matching intervals of two sliding-mesh histories."""
import argparse
import csv
import gzip
import hashlib
import io
import json
import math
from bisect import bisect_left
from pathlib import Path

HERE = Path(__file__).resolve().parent
FILES = {
    "startup": {
        "stock": ("stock.csv.gz", "8962989542dedc8b103d05b662acfc0c08ad02b73a82e71fcc89378ef93220ad"),
        "midpoint": ("midpoint.csv.gz", "140992bd0825b5aa234fa400fc73cd2cbba43d9393e9b5157a3548c39b480b0a"),
    },
    "developed": {
        "stock": ("developed-stock.csv.gz", "20efd0c51edbda7926b22b475bda17e4d08bb192a471a8f2d01221e64c8751c9"),
        "midpoint": ("developed-midpoint.csv.gz", "6ba630d1b986668a72fd43d72e2528f4590bb2729d3e415ffcc1ac5700d88029"),
    },
}
COLUMNS = ("time", "energy_in", "energy_out", "stress_power", "wall_power", "dissipation",
           "kinetic_energy", "mass_in", "mass_out", "torque")
TRANSPORT = "momentum_transport_power"
FRACTION = 0.05


def read(path, pin=None):
    data = path.read_bytes()
    if path.suffix == ".gz":
        data = gzip.decompress(data)
    digest = hashlib.sha256(data).hexdigest()
    if pin is not None and digest != pin:
        raise ValueError(f"History identity changed at {path}")
    table = csv.DictReader(io.StringIO(data.decode("utf-8")))
    fields = table.fieldnames or []
    if len(fields) != len(set(fields)) or not set(COLUMNS).issubset(fields):
        raise ValueError(f"Missing or duplicate history columns in {path}")
    rows = []
    for line, values in enumerate(table, start=2):
        if None in values or any(values[name] is None for name in fields):
            raise ValueError(f"Ragged history row {line} at {path}")
        row = {key: float(values[key]) for key in COLUMNS}
        if TRANSPORT in fields:
            row[TRANSPORT] = float(values[TRANSPORT])
        if not all(map(math.isfinite, row.values())) or rows and row["time"] <= rows[-1]["time"]:
            raise ValueError(f"Nonfinite value or unordered time at {path}:{line}")
        rows.append(row)
    if len(rows) < 2:
        raise ValueError("At least two native times are needed for a storage rate")
    return digest, rows


def same_time(a, b):
    return abs(a-b) <= 8*max(math.ulp(a), math.ulp(b))


def match(stock, candidate):
    """Only compare a contiguous native window, preserving each arm's own storage times."""
    times = [row["time"] for row in stock]
    insertion = bisect_left(times, candidate[0]["time"])
    starts = [i for i in {insertion-1, insertion} if 0 <= i < len(stock)
              and same_time(times[i], candidate[0]["time"])]
    if len(starts) != 1:
        raise ValueError("Candidate start does not uniquely identify a stock time")
    reference = stock[starts[0]:starts[0]+len(candidate)]
    if len(reference) != len(candidate) or not all(same_time(a["time"], b["time"])
                                                   for a, b in zip(reference, candidate)):
        raise ValueError("The two native windows have different times or a missing update")
    return reference


def interval(first, last):
    def mean(key):
        return (first[key]+last[key])/2
    fluid = -mean("energy_in")-mean("energy_out")
    wall = mean("wall_power")
    dissipation = mean("dissipation")
    storage = (last["kinetic_energy"]-first["kinetic_energy"])/(last["time"]-first["time"])
    gap = math.fsum([fluid, mean("stress_power"), -wall, -dissipation, -storage])
    if TRANSPORT in first and TRANSPORT in last:
        numerical = (first[TRANSPORT] + last[TRANSPORT]) / 2
        numerical_reason = None
    else:
        numerical = None
        numerical_reason = (
            "native history has no momentum-transport column; numerical kinetic-energy loss is unavailable, not zero"
        )
    power_scale = max(abs(fluid), abs(wall), abs(dissipation), 1e-12)
    if numerical is not None and not math.isfinite(numerical):
        raise ValueError("Nonfinite numerical kinetic-energy loss")
    if not all(map(math.isfinite,(fluid,wall,dissipation,storage,gap,power_scale))):
        raise ValueError("Nonfinite power derived from the native interval")
    return {"physical_gap_W":gap, "fluid_power_W":fluid, "stress_work_W":mean("stress_power"),
            "wall_work_W":wall, "dissipation_W":dissipation, "kinetic_storage_W":storage,
            "numerical_kinetic_energy_loss_W":numerical,
            "numerical_kinetic_energy_loss_reason":numerical_reason,
            "percent_of_power_scale":100*abs(gap)/power_scale,
            "within_five_percent_interval_scale":abs(gap) <= FRACTION*power_scale}


def compare(stock, candidate):
    stock = match(stock, candidate)
    observations = []
    for i in range(1, len(candidate)):
        before = interval(stock[i-1], stock[i])
        after = interval(candidate[i-1], candidate[i])
        observations.append({"end_time_s":candidate[i]["time"], "stock":before, "candidate":after,
            "absolute_gap_reduction_W":abs(before["physical_gap_W"])-abs(after["physical_gap_W"]),
            "kinetic_storage_change_W":after["kinetic_storage_W"]-before["kinetic_storage_W"],
            "net_work_before_storage_change_W":((after["physical_gap_W"]+after["kinetic_storage_W"])
                                                -(before["physical_gap_W"]+before["kinetic_storage_W"]))})
    final = {key:candidate[-1][key]-stock[-1][key] for key in ("mass_in","mass_out","torque")}
    return {"native_times":len(candidate), "start_time_s":candidate[0]["time"], "intervals":observations,
            "terminal_candidate_minus_stock":final, "full_revolutions_assessed":False,
            "scope":"Matched observed intervals. Complete-revolution validation uses the ordinary OpenCAD sliding-mesh postprocessor."}


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--phase", choices=tuple(FILES), help="Archived trial to replay (default: startup).")
    parser.add_argument("--stock", type=Path, help="Original native history.csv or history.csv.gz.")
    parser.add_argument("--candidate", type=Path, help="Matched trial history.csv or history.csv.gz.")
    args = parser.parse_args()
    if (args.stock is None) != (args.candidate is None):
        parser.error("Supply both native histories for a new comparison.")
    if args.phase and args.stock:
        parser.error("Select an archived phase or supply a pair of native histories.")
    try:
        if args.stock:
            stock_hash, stock = read(args.stock)
            candidate_hash, candidate = read(args.candidate)
        else:
            archives = FILES[args.phase or "startup"]
            name, pin = archives["stock"]
            stock_hash, stock = read(HERE/name,pin)
            name, pin = archives["midpoint"]
            candidate_hash, candidate = read(HERE/name,pin)
        result = compare(stock, candidate)
        result.update(stock_csv_sha256=stock_hash, candidate_csv_sha256=candidate_hash)
        print(json.dumps(result,indent=2,allow_nan=False))
    except (OSError, EOFError, ValueError, OverflowError, csv.Error) as exc:
        parser.exit(2, f"{exc}\n")


if __name__ == "__main__":
    main()
