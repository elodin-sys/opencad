"""Compare the rotor response in matched native histories for the public D133 pressure ramp."""

import csv
import hashlib
import io
import zipfile
from decimal import Decimal, InvalidOperation
from pathlib import Path

FIXTURE = Path(__file__).with_name("public-stage35-rotor-arrival.zip")
FIXTURE_SHA256 = "2b710dd9d5964754e0e8364a54ddf1294c0321d6a3f7a35eeb55d3783ce51c05"
PRESSURES = ("PressureIn_1", "PressureOut_1", "PressureIn_2", "PressureOut_2")
# Five consecutive increases in both quantities, with the calibrated #216 startup scatter.
WORK = "rotor_enthalpy_rise_J_kg"
RATIO = "rotor_total_pressure_ratio"
FLOORS = {WORK: Decimal("0.0563"), RATIO: Decimal("0.000000407421")}


def interval(value):
    half = Decimal("0.5").scaleb(value.as_tuple().exponent)
    return value, value - half, value + half


def difference(a, b):
    return a[0] - b[0], a[1] - b[2], a[2] - b[1]


def native_rows(raw):
    if not raw.endswith(b"\n"):
        raise ValueError("The last native history row is incomplete.")
    reader = csv.reader(io.StringIO(raw.decode("ascii")), skipinitialspace=True)
    header = [name.strip() for name in next(reader, ())]
    # TotalEntahalpyIn is the spelling in SU2 8.5's multizone history.
    names = (*PRESSURES, "TotalEnthalpyOut_1", "TotalEntahalpyIn_1",
             "TotPressureOut_1", "TotPressureIn_1", "MassFlowIn_1")
    if len(set(header)) != len(header) or not {"Outer_Iter", *(n + "[1]" for n in names)} <= set(header):
        raise ValueError("Expected unique native columns for both rows, rotor work, pressure and inlet flow.")
    rows = []
    try:
        for i, fields in enumerate(reader):
            row = dict(zip(header, map(Decimal, fields), strict=True))
            if not all(v.is_finite() for v in row.values()) or row["Outer_Iter"] != i:
                raise ValueError("Expected finite native rows with consecutive outer indices starting at zero.")
            obs = {key: interval(row[key + "[1]"]) for key in names}
            inlet, outlet = obs["TotPressureIn_1"], obs["TotPressureOut_1"]
            if min(inlet[1], outlet[1], *(obs[k][1] for k in PRESSURES)) <= 0:
                raise ValueError("Expected positive absolute rotor and stator pressures.")
            obs[WORK] = difference(obs["TotalEnthalpyOut_1"], obs["TotalEntahalpyIn_1"])
            obs[RATIO] = (outlet[0] / inlet[0], outlet[1] / inlet[2], outlet[2] / inlet[1])
            rows.append(obs)
    except (InvalidOperation, csv.Error) as exc:
        raise ValueError("Malformed SU2 numeric history.") from exc
    if len(rows) < 12:
        raise ValueError("Need the 12-update pilot prefix including the first outlet-pressure step.")
    return rows


def check_prefix(rows, pilot, role):
    # The four 1 Pa checks and two rotor limits are the #248 preflight used on both arms.
    limits = dict.fromkeys(PRESSURES, Decimal(1))
    limits.update({WORK: Decimal("0.06"), RATIO: Decimal("0.0000005")})
    for step, (observed, expected) in enumerate(zip(rows[:12], pilot, strict=True), 1):
        for key, bound in limits.items():
            if abs(observed[key][0] - expected[key][0]) > bound:
                raise ValueError(f"{role} differs from its original eight-rank pilot at U{step} ({key}).")


def first_five(flags):
    consecutive = 0
    for step, above_control in enumerate(flags, 1):
        consecutive = consecutive + 1 if above_control else 0
        if consecutive == 5:
            return step
    return None


def check(hold_path=None, rise_path=None):
    if (hold_path is None) != (rise_path is None):
        raise ValueError("Supply both the hold history and the raised-pressure history.")
    compressed = FIXTURE.read_bytes()
    if hashlib.sha256(compressed).hexdigest() != FIXTURE_SHA256:
        raise ValueError("The public Stage 35 pressure-arrival fixture differs from its authenticated edition.")
    with zipfile.ZipFile(io.BytesIO(compressed)) as z:
        hold_raw = Path(hold_path).read_bytes() if hold_path is not None else z.read("hold.csv")
        rise_raw = Path(rise_path).read_bytes() if rise_path is not None else z.read("rise.csv")
        hold, rise = native_rows(hold_raw), native_rows(rise_raw)
        reference = native_rows(z.read("reference-hold.csv"))
        check_prefix(hold, native_rows(z.read("pilot-hold.csv")), "Hold")
        check_prefix(rise, native_rows(z.read("pilot-rise.csv")), "Rise")

    count = min(len(hold), len(rise), len(reference))
    fixed, platform, both = [], [], []
    for h, r, c in zip(hold[:count], rise[:count], reference[:count], strict=True):
        delta = {k: difference(r[k], h[k]) for k in FLOORS}
        control = {k: difference(h[k], c[k]) for k in FLOORS}
        fixed.append(all(delta[k][1] > bound for k, bound in FLOORS.items()))
        platform.append(all(delta[k][1] > max(abs(v) for v in control[k][1:]) for k in FLOORS))
        both.append(fixed[-1] and platform[-1])
    first = first_five(both)
    return {
        "scope": "Experimental Stage 35 coarse public peak, original U8000 donor and pressure ramp",
        "inputs": "recorded #248 pair" if hold_path is None else "supplied native histories",
        "source_sha256": {"hold": hashlib.sha256(hold_raw).hexdigest(), "rise": hashlib.sha256(rise_raw).hexdigest(),
                          "public_fixture": FIXTURE_SHA256},
        "rows": {"hold": len(hold), "rise": len(rise), "reference_368_hold": len(reference), "compared": count},
        "rotor_response_detected": first is not None,
        "first_five_completed_update": {"pilot_scatter": first_five(fixed), "same_update_platform": first_five(platform),
                                        "both": first},
        "last_rise_minus_hold": {WORK: float(delta[WORK][0]), RATIO: float(delta[RATIO][0]),
                                 "stator_outlet_static_pressure_Pa": float(r["PressureOut_2"][0] - h["PressureOut_2"][0]),
                                 "annulus_inlet_flow_kg_s": float(36 * (r["MassFlowIn_1"][0] - h["MassFlowIn_1"][0]))},
        "last_local_minus_368_hold": {k: float(value[0]) for k, value in control.items()},
        "native_processes_launched": 0,
    }
