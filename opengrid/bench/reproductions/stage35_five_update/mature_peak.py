"""Replay the eight native updates from the separately registered Stage 35 mature peak donor."""
import base64
import csv
import hashlib
import io
import json
import math
import struct
import zipfile
from pathlib import Path

from stage35_mature_interface.check import RELATIVE_LIMITS, mass_energy
from stage35_pressure_window import check as pressure_window

HERE = Path(__file__).resolve().parent
EVIDENCE = HERE / "mature-peak-evidence.json"
HISTORIES = HERE / "mature-peak-native.zip"
EVIDENCE_SHA256 = "e6daedf5a6da0d044e0f4ffdc2d22fbcb52899e44719dd55438145235d009fc3"
TIPS = ("2406162", "2406416")
HISTORY_FILES = ("run.csv", "history_0.csv", "history_1.csv")
FINE_DONOR = HERE / "fine-peak-donor.json"
FINE_DONOR_SHA256 = "f590df3d5897fb38dc4d7d06eff1f145a4f5e8cb004086023e222e37af366857"
FINE_HISTORIES = HERE / "fine-peak-native.zip"
FINE_HISTORIES_SHA256 = "4e39caac49dabf4a9984652ec566da71befababaca2e2e97c26721f37dd93905"
FINE_ENROLLMENT = "1729d46666541a011f8853880f548d7b5d25752ee80b3199f20a81b34a1bc7ba"


def temperature(row, zone):
    width = 13 if zone == 0 else 10
    values = struct.unpack(f"<{width}d", base64.b64decode(row, validate=True))
    rho, mx, my, mz, energy, k, omega = values[3:10]
    if not all(map(math.isfinite, values)) or rho <= 0 or k < 0 or omega <= 0:
        raise ValueError("Invalid dimensional gas or SST row")
    pressure = 0.4 * (energy - (mx * mx + my * my + mz * mz) / (2 * rho) - rho * k)
    if pressure <= 0:
        raise ValueError("Invalid static pressure in minimum or tip row")
    return pressure / (rho * 287.058)


def authentic_rows(archive, role, name, digest):
    with archive.open(f"{role}/{name}") as stream:
        raw = stream.read(200_001)
    if len(raw) > 200_000 or hashlib.sha256(raw).hexdigest() != digest:
        raise ValueError(f"Changed native history for {role}/{name}")
    return native_history(raw, 8)


def native_history(raw, updates):
    content = raw.decode("ascii")
    reader = csv.reader(io.StringIO(content), skipinitialspace=True)
    columns = [key.strip() for key in next(reader, [])]
    if len(set(columns)) != len(columns):
        raise ValueError("Duplicate native history column")
    rows = [dict(zip(columns, values, strict=True)) for values in reader]
    if [float(r["Outer_Iter"]) for r in rows] != list(range(updates)):
        raise ValueError(f"Expected {updates} consecutive native updates")
    return content, rows


def zones(records, floor_K, *, donor=False, cold_id_limit=None):
    if len(records) != 2:
        raise ValueError("Expected the complete archived rotor and stator censuses")
    report = []
    for zone, rec in enumerate(records):
        value = temperature(rec["minimum_sst_row_le_f64"], zone)
        stored = rec["minimum_K"] if donor else rec["min_K"]
        if not math.isclose(value, stored, rel_tol=0, abs_tol=2e-10):
            raise ValueError("Packed minimum-state operands disagree with the whole-zone receipt")
        cold = rec["cold_count"]
        if not 0 <= cold <= rec["points"] or bool(cold) != (value < floor_K):
            raise ValueError("Archived cold count disagrees with the minimum")
        expected_ids = cold if cold_id_limit is None else min(cold, cold_id_limit)
        if not donor and (rec["invalid_rows"] or len(rec["cold_ids"]) != expected_ids):
            raise ValueError("Invalid archived native census")
        report.append({"zone": ("rotor", "stator")[zone], "points": rec["points"], "minimum_K": value,
                       "minimum_id": rec["minimum_id"] if donor else rec["min_id"], "cold_count": cold})
    return report


def probe_temperatures(rows, tips, final_tips, floor_K):
    probes = {}
    for index, gid in enumerate(tips, start=1):
        values = [float(r[f"AP{index}_T"]) for r in rows]
        end_K = temperature(final_tips[gid], 0)
        if not all(math.isfinite(v) and v > 0 for v in values) or abs(values[-1] - end_K) > 1e-5:
            raise ValueError("Terminal native probe and packed conservative state disagree")
        probes[gid] = {"eight_readings_K": values, "terminal_K": end_K,
                       "first_update_at_or_above_floor": next((i for i, v in enumerate(values, 1) if v >= floor_K), None)}
    return probes


def fine_census(records, expected_points, floor_K):
    if [row["points"] for row in records] != expected_points:
        raise ValueError("The fine census does not cover both complete original zones")
    inputs = []
    for row in records:
        low = row["minimum"]
        listed = row["first_cold_ids"]
        if (not 0 <= low["id"] < row["points"] or sorted(set(listed)) != listed
                or any(not 0 <= gid < row["points"] for gid in listed)):
            raise ValueError("Invalid native point IDs in the fine census")
        inputs.append({"minimum_sst_row_le_f64": low["le_f64"], "min_K": low["K"], "min_id": low["id"],
                       "cold_count": row["cold_count"], "cold_ids": listed, "invalid_rows": row["invalid_rows"],
                       "points": row["points"]})
    return zones(inputs, floor_K, cold_id_limit=64)


def fine_temperature(role, floor_K, donor=FINE_DONOR, histories=FINE_HISTORIES):
    raw = donor.read_bytes()
    if hashlib.sha256(raw).hexdigest() != FINE_DONOR_SHA256:
        raise ValueError("The original fine mature peak donor has changed")
    original = json.loads(raw)
    records = original["original_zones"]
    tip_ids = [str(gid) for gid in original["three_original"]]
    if ([zone["sha256"] for zone in records] != original["donor_sha256"]
            or records[0]["first_cold_ids"] != original["three_original"] or not original["completed"]):
        raise ValueError("The fine donor does not match the original native source")
    source_sha = FINE_DONOR_SHA256
    history_rows = None
    if role != "donor":
        records, history_rows, source_sha = fine_arm(role, histories, original["donor_sha256"])
    summary = fine_census(records, original["points"], floor_K)
    spots = records[0]["spots"]
    watched = tip_ids + [str(gid) for gid in original["eight_healthy"]]
    selected = {gid: temperature(spots[gid]["le_f64"], 0) for gid in watched}
    if any(abs(value - spots[gid]["K"]) > 2e-10 for gid, value in selected.items()):
        raise ValueError("Fine probe state disagrees with its whole-volume receipt")
    probes = ({gid: {"terminal_K": selected[gid]} for gid in tip_ids} if history_rows is None else
              probe_temperatures(history_rows, tip_ids, {gid: spots[gid]["le_f64"] for gid in tip_ids}, floor_K))
    return {"grid": "fine", "arm": role, "original_updates": 12500, "additional_updates": 0 if role == "donor" else 8,
            "floor_K": floor_K, "temperature_pass": all(zone["cold_count"] == 0 for zone in summary),
            "zones": summary, "original_tips": probes, "healthy_endpoint_K": {str(g): selected[str(g)] for g in original["eight_healthy"]},
            "full_native_sha256": [zone["sha256"] for zone in records], "receipt_sha256": source_sha,
            "census_source": "Original complete rotor and stator scans. This replay recomputes the archived minima and selected points."}


def fine_arm(role, histories, donor_hashes):
    if not histories.is_file():
        raise ValueError(f"No independently received fine {role} arm is packaged")
    if hashlib.sha256(histories.read_bytes()).hexdigest() != FINE_HISTORIES_SHA256:
        raise ValueError("The original fine native temperature packet has changed")
    with zipfile.ZipFile(histories) as archive:
        assessment = json.loads(archive.read("coordinator-assess.json"))
        outcome_bytes = archive.read("partial-stock-status.json")
        status = json.loads(outcome_bytes)
        manifest_bytes = archive.read("partial-stock-manifest.json")
        refusal_bytes = archive.read("native-refusal.json")
        if (assessment["partial_stock"] != status or hashlib.sha256(outcome_bytes).hexdigest() != assessment["partial_stock_receipt_sha256"]
                or status["status"] != "verified_stock_evidence_from_aborted_occurrence" or status["paired_result"] is not False
                or status["native_rows"] != 8 or hashlib.sha256(manifest_bytes).hexdigest() != status["manifest_sha256"]
                or hashlib.sha256(refusal_bytes).hexdigest() != status["native-refusal.json"]
                or hashlib.sha256(archive.read("native-exit.json")).hexdigest() != status["native_exit_sha256"]):
            raise ValueError("Unverified fine stock handback")
        manifest = json.loads(manifest_bytes)
        event = json.loads(refusal_bytes)["event"]
        if event["role"] != "candidate" or event["rc"] == 0:
            raise ValueError("Missing fine candidate stop")
        if role == "candidate":
            raise ValueError(f"Fine candidate ended with native exit {event['rc']} after {event['visible_rows']} "
                             "visible rows. Their point temperatures and the eight-update whole-zone endpoint are unavailable.")
        if role != "stock":
            raise ValueError(f"Unknown fine arm: {role}")
        start_bytes = archive.read("start.json")
        start = json.loads(start_bytes)
        if (start["row"] != FINE_ENROLLMENT or hashlib.sha256(start_bytes).hexdigest() != manifest["start.json"]["sha256"]
                or [zone["sha256"] for zone in start["actual_donor"]] != donor_hashes):
            raise ValueError("Fine run does not identify the original donor and issued comparison")
        source_sha = manifest["stock/receipt.json"]["sha256"]
        data = archive.read("stock/receipt.json")
        receipt = json.loads(data)
        if (hashlib.sha256(data).hexdigest() != source_sha or receipt["row"] != FINE_ENROLLMENT
                or receipt["arm"] != role):
            raise ValueError(f"Invalid fine {role} receipt")
        physical = receipt["physical"]
        records = physical["zone"]
        ids = receipt["active"]["active_rank_to_cpu"]
        if receipt["active"]["code"] != 0 or set(ids) != {str(i) for i in range(368)} or len(set(ids.values())) != 368:
            raise ValueError(f"Incomplete native rank coverage in fine {role}")
        if any(zone["sha256"] != physical["raw_native"][f"restart_{i}.dat"]["sha256"] for i, zone in enumerate(records)):
            raise ValueError(f"Fine {role} census lacks its original native file digest")
        name = "history_0.csv"
        _, rows = authentic_rows(archive, role, name, physical["raw_native"][name]["sha256"])
    return records, rows, source_sha


def arm(archive, role, record, floor_K, balance_limit):
    if record["active_ranks"] != 368 or record["unique_sampled_cpus"] != 368:
        raise ValueError("The eight-update census lacks its 368-rank solver activity witness")
    rows = {}
    native_text = None
    for name in HISTORY_FILES:
        text, rows[name] = authentic_rows(archive, role, name, record["original_native_files"][name])
        if name == "run.csv":
            native_text = text
    terminal_zones = zones(record["terminal_zones"], floor_K)
    probes = probe_temperatures(rows["history_0.csv"], TIPS, record["final_tips"], floor_K)
    first_joint = next((i for i in range(1, 9) if all(p["eight_readings_K"][i-1] >= floor_K for p in probes.values())), None)
    station = []
    for r in rows["run.csv"]:
        mass, energy = mass_energy(r)
        station.append({"mass_gap_pct": 100 * mass["relative_gap"], "mass_pass": mass["within_limit"],
                        "energy_gap_pct": 100 * energy["relative_gap"], "energy_pass": energy["within_limit"]})
    pressure = pressure_window(io.StringIO(native_text), first=0, count=8)
    values = [float(v["PressureOut_2[1]"]) for v in rows["run.csv"]]
    pressure["measured_range_Pa"] = [min(values), max(values)]
    mass = record["signed_station_kg_s"]
    residual = mass["outlet"] - mass["inlet"] - mass["hub_leak1"]
    return {"native_seconds": record["native_time_s"], "active_ranks": record["active_ranks"],
            "unique_sampled_cpus": record["unique_sampled_cpus"], "receipt_sha256": record["receipt_sha256"],
            "original_native_file_sha256": record["original_native_files"], "original_tips": probes,
            "first_joint_tip_update_at_or_above_floor": first_joint, "terminal_zones": terminal_zones,
            "terminal_whole_zone_thermal_pass": all(z["cold_count"] == 0 and z["minimum_K"] >= floor_K for z in terminal_zones),
            "interface_by_update": station, "terminal_interface": station[-1],
            "historical_station_review": record["historical_station_review"], "early_outlet_pressure": pressure,
            "terminal_whole_stage": {"out_minus_in_minus_hub_kg_s": residual, "signed_pct": 100 * residual / mass["inlet"],
                                     "within_limit": abs(residual) <= balance_limit * mass["inlet"]}}


def replay(floor_K, balance_limit, evidence=EVIDENCE, histories=HISTORIES):
    blob = evidence.read_bytes()
    if hashlib.sha256(blob).hexdigest() != EVIDENCE_SHA256:
        raise ValueError("The original mature peak evidence has changed")
    source = json.loads(blob)
    if hashlib.sha256(histories.read_bytes()).hexdigest() != source["native_history_pack_sha256"]:
        raise ValueError("The original mature peak history pack has changed")
    donor = source["donor"]
    entering = {g: temperature(donor["tips"][g], 0) for g in TIPS}
    expected = {f"{role}/{n}" for role in ("stock", "candidate") for n in HISTORY_FILES}
    with zipfile.ZipFile(histories) as archive:
        if sorted(archive.namelist()) != sorted(expected):
            raise ValueError("Unexpected mature peak history members")
        arms = {role: arm(archive, role, rec, floor_K, balance_limit) for role, rec in source["arms"].items()}
    return {"scope": "Mature coarse peak, two eight-update native restarts from the same archived donor.",
            "operating_conditions": source["operating_conditions"], "provenance": source["provenance"],
            "limits": {"floor_K": floor_K, "interface_mass_pct": 100 * RELATIVE_LIMITS["mass"],
                       "interface_energy_pct": 100 * RELATIVE_LIMITS["energy"], "whole_stage_pct": 100 * balance_limit},
            "donor_tips_K": entering, "donor_zones": zones(donor["zones"], floor_K, donor=True),
            "donor_full_native_sha256": [v["full_native_sha256"] for v in donor["zones"]],
            "arms": arms, "candidate_minus_stock_tip_K": {
                g: arms["candidate"]["original_tips"][g]["terminal_K"] - arms["stock"]["original_tips"][g]["terminal_K"] for g in TIPS},
            "whole_zone_counts_source": "Two archived whole-volume scans per arm. This replay recomputes the selected minima and tips.",
            "steady_stage_assessed": False}

