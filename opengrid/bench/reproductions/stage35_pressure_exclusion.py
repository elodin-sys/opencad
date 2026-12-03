"""Read a signed, deliberately stopped late-pressure diagnostic. Only a physical exclusion can be returned."""

import hashlib
import runpy
from pathlib import Path

HERE = Path(__file__).resolve().parent
GUEST = runpy.run_path(str(HERE / "stage35_short_pressure.py"))
OBSERVER = GUEST["OBS"]


def verify(folder, target, returned, origin, fields, master, phase, permit, occurrence):
    need, read = GUEST["need"], GUEST["read"]

    def member(name):
        return read(folder / name, returned[name])

    grant_name = "short-pressure-grant.json"
    need(returned[grant_name] == target["stop_grant_sha256"], "Different enrolled failure-only grant")
    grant = GUEST["signed"](member(grant_name))
    # A collected issue may have expired. The guest checked current time immediately before launch.
    GUEST["shape"](grant, grant["issued_epoch"])
    need(
        grant["phase_permit_sha256"] == returned["phase-permit.json"]
        and grant["issued_epoch"] < permit["latest_guest_finish_epoch"] <= grant["expires_epoch"]
        and 0 < permit["max_native_s"] <= grant["max_native_s"]
        and grant["new_issue"] == occurrence["issue_id"]
        and grant["new_boot"] == occurrence["boot_id"]
        and grant["original_issue"] == origin["issue_id"]
        and grant["original_boot"] == origin["boot_id"]
        and grant["source_final_volumes_sha256"] == target["origin_sha256"]
        and grant["source_actual_master_sha256"] == hashlib.sha256(master).hexdigest()
        and phase["solver_sha256"] == GUEST["ELF"]
        and all(phase["input_sha256"].get(k) == v for k, v in GUEST["FINE_INPUTS"].items()),
        "Stopped diagnostic does not belong to this solver, source or issue",
    )
    prefix = "short-pressure-result/"
    receipt = member(prefix + "entry-return.json")
    termination = member(prefix + "pressure/termination.json")
    witness = member(prefix + "pressure/first-exclusion.json")
    enrollment = member(prefix + "engineering-window.json")
    source = member(prefix + "entering-fields-verified.json")
    pair = {role: fields[f"initial_{z}.dat"] for z, role in enumerate(("rotor", "stator"))}
    code = receipt["native_or_fixture_exit"]
    need(
        enrollment == GUEST["config"](grant["new_issue"], "native-short-44", pair)
        and source["status"] == receipt["entering_fields"] == "complete_entering_pair_verified"
        and source["source_issue"] == grant["original_issue"]
        and source["source_boot"] == grant["original_boot"]
        and source["source_occurrence_sha256"] == grant["source_occurrence_sha256"]
        and source["source_final_volumes_sha256"] == target["origin_sha256"]
        and source["original_completed_outer"] == 8338
        and source["files"] == {role: origin["files"][f"restart_{z}.dat"] for z, role in enumerate(pair)}
        and receipt["transport"] == "native"
        and receipt["provider_operations"] == 0
        and receipt["ordinary_or_formal_credit"] is False
        and receipt["entry_status"] == receipt["pressure"] == termination["status"] == "fixed_window_excluded"
        and type(code) is int
        and code in (-15, -9)
        and code == termination["reaped_exit_code"]
        and receipt["sigterm_sent_to_owned_child"] is True
        and (code != -9 or receipt["sigkill_escalation_sent"] is True)
        and receipt["pressure_receipt_sha256"] == returned[prefix + "pressure/termination.json"]
        and termination["own_foreground_teardown_requested"] is True,
        "Missing owned native stop, entering fields or original pressure witness",
    )
    path = folder / "case/run.csv"
    need(
        path.is_file() and not path.is_symlink() and path.stat().st_size <= 48 * OBSERVER["MAX_LINE"],
        "Missing or oversized short native history",
    )
    raw = path.read_bytes()
    need(hashlib.sha256(raw).hexdigest() == returned["case/run.csv"], "Different native pressure prefix")
    binding = OBSERVER["Binding"](
        OBSERVER["SCOPE"],
        "native-short-44",
        100000,
        grant["new_issue"],
        returned[prefix + "engineering-window.json"],
        tuple(pair.values()),
    )
    observer = OBSERVER["Observer"](binding)
    observer.feed(raw)
    fresh = observer.finish(reaped_exit_code=code)
    need(
        fresh["first_exclusion"] is not None and fresh["all_observed_window_inlet_outlet_positive"],
        "The authentic native prefix does not establish a pressure failure with healthy flow",
    )

    # The live callback and replay read the same rows at different clock times.
    def physical(exclusion):
        return {k: v for k, v in exclusion.items() if k != "observed_elapsed_s"}

    live = termination["first_exclusion"]
    identity = observer._identity()
    need(
        all(termination[k] == v and witness[k] == v for k, v in identity.items())
        and {k: witness[k] for k in live} == live
        and physical(live) == physical(fresh["first_exclusion"])
        and all(
            termination[k] == fresh[k]
            for k in (
                "misses_observed",
                "worst_abs_seen_Pa",
                "after_already_available",
                "window_rows_observed",
                "unconsumed_partial_line_bytes",
                "input_error",
                "all_observed_window_inlet_outlet_positive",
            )
        )
        and receipt["complete_pressure_rows"] == fresh["window_rows_observed"]
        and receipt["first_error_native_outer"] == live["row"]["outer"]
        and receipt["original_reference_outer"] == 8339 + live["row"]["outer"],
        "Recorded first failure differs from the independently replayed native history",
    )
    rows = fresh["window_rows_observed"]
    return {
        "reference_range": [8339, 8382],
        "observed_reference_range": [8339, 8339 + rows - 1],
        "first_out_of_band_at": receipt["original_reference_outer"],
        "observed_rows": rows,
        "observed_misses": fresh["misses_observed"],
        "worst_error_Pa": fresh["worst_abs_seen_Pa"],
        "positive_inlet_and_outlet": True,
        "stopped_at_pressure_failure": True,
        "passed": False,
    }
