"""Evidence for the optional campaign claim on the registered Stage 35 U1→U2 restart."""

import json

from . import check, donor_state

CLAIM = "stage-35/coupled-restart-continuity"
ARMS = ("uninterrupted", "resumed")
STATES = ("restart_0.dat", "restart_1.dat", "surface_flow_0.dat", "surface_flow_1.dat")
OUTPUTS = (*check.HISTORIES, *STATES)

# Additional exact input/output bindings from #110 release 17195dd9… and #43 stock receipt eaf2a771….
U0 = (
    "ec6104d62ff2b481b0e02a0068b66ff5340e87f2d8f769c9f6b5fdabe8762bc5",
    "052da9fca4c301a8560f9386f27c4612d9ec7177d866c0f75fc26f02ae302020",
)
STOCK_MASTER = "fa9da2dfd3f697080e0a293a53f4702ed5016f2f191e21a16ee3e64334a5787a"
ZONE_DECKS = (
    "4e3b4c1f56d4eeaa1859b4571dcdf9f7bdc387426450b1b6a9ff5941e9191647",
    "618d23a7707e7b52fe5ee987fbc1596cd14dc8b41ddecb5c41ed78d2096c5712",
)
# Original U1 captures two rotor probes. The U2 rotor deck adds AP3 to CUSTOM_OUTPUTS.
U1_ROTOR_DECK = "ec84283e08557c65a0b84f991c424f7a03b6284cbba7f771f6f3ba66d7ed4003"
SURFACES = {
    "surface_flow_0.dat": "8877e47dbbb64af975d7eba2b47b6ecc20dfa44dfa1e98e7d730d056c0c04708",
    "surface_flow_1.dat": "fbb0652c69d629c696ed4e28c32aaef657539debf851b4f3e8041a31b2cb9239",
}


def inputs(role, provenance, resumed_deck):
    pair = U0 if role == "uninterrupted" else [provenance["restart_input_sha256"][str(i)] for i in range(2)]
    leak = provenance["original_leak_file_sha256"]
    return {
        "mesh.su2": provenance["mesh_sha256"],
        "inlet_leak.dat": leak,
        "inlet_leak_0.dat": leak,
        "initial_0.dat": pair[0],
        "initial_1.dat": pair[1],
        "run.cfg": STOCK_MASTER if role == "uninterrupted" else resumed_deck,
        "zone_1_warm.cfg": ZONE_DECKS[0],
        "zone_2_warm.cfg": ZONE_DECKS[1],
    }


def terminal_pins(provenance):
    return {**provenance["records"]["uninterrupted"]["full_U2_restart_pair_sha256"], **SURFACES}


def native_record(arm, issue, returned, role, release_pin, precursor, elf, expected_inputs):
    if precursor is None:
        authorized = issue.get("campaign_release_sha256") == release_pin and not (
            {"study_release_sha256", "calibration_entry_sha256"} & (issue.keys() | returned.keys())
        )
    else:
        authorized = "campaign_release_sha256" not in (issue.keys() | returned.keys()) and all(
            issue.get(k) == returned.get(k) == precursor[k]
            for k in ("study_release_sha256", "calibration_entry_sha256")
        )
        authorized = authorized and all(
            record.get("method_sha256", precursor["method_sha256"]) == precursor["method_sha256"]
            for record in (issue, returned)
        )
    identity = issue["occurrence_id"]
    if (
        issue["schema"] != "opengrid.stage35-restart-issue/1"
        or returned["schema"] != "opengrid.stage35-restart-return/1"
        or not authorized
        or returned["issue_sha256"] != arm["issue"]["sha256"]
        or not isinstance(identity, str)
        or not identity
        or returned["occurrence_id"] != identity
        or issue["role"] != role
        or returned["role"] != role
    ):
        raise ValueError("Stage restart source, occurrence, or issue/return role differs")
    if issue["inputs_sha256"] != expected_inputs or returned["loaded_inputs_sha256"] != expected_inputs:
        raise ValueError("Wrong observed entering pair, mesh, hub injection, donor shards, or native decks")
    if (
        returned["rank_elf_sha256"] != {str(i): elf for i in range(8)}
        or type(returned["native_exit_code"]) is not int
        or returned["native_exit_code"] != 0
    ):
        raise ValueError("Need eight observed ranks of the enrolled ELF and a successful native exit")
    return identity


def verify(directory, plan, observed, components, release_pin, pinned):
    samples, provenance = check.load_fixture()
    reference = samples["uninterrupted"]
    records = provenance["records"]
    if "sst_checkpoint" in plan or "precursors" in plan:
        from . import sst_checkpoint

        return sst_checkpoint.verify(directory, plan, observed, components, release_pin, pinned, reference, provenance)
    donor = "donor_state" in plan
    precursor = plan.get("precursor")
    if set(plan) != {"component", "resumed_deck_sha256"} | ({"donor_state"} if donor else set()) | (
        {"precursor"} if precursor else set()
    ) or set(observed) != set(ARMS) | ({"donor_writer"} if donor else set()):
        raise ValueError("Declare the Stage restart component, supported deck and both native occurrences")
    elf = components[plan["component"]]
    resumed_deck = plan["resumed_deck_sha256"]
    if resumed_deck not in {records[k]["input_deck_sha256"] for k in ("original", "carried")}:
        raise ValueError("Unsupported Stage restart deck for the original U1→U2 control")

    occurrence_ids, histories, fields_exact = set(), {}, {}
    target = terminal_pins(provenance)
    if donor:
        if plan["donor_state"] != donor_state.FORMAT or resumed_deck != records["carried"]["input_deck_sha256"]:
            raise ValueError("Unsupported donor-state format or resumed CFL")
        arm = observed["donor_writer"]
        issue = json.loads(pinned(directory, arm["issue"]).read_bytes())
        returned = json.loads(pinned(directory, arm["return"]).read_bytes())
        if "ring_bundle" in (issue.keys() | returned.keys()) or "read_receipts_sha256" in returned:
            raise ValueError("The donor writer cannot also restore a prior bundle")
        writer_inputs = inputs("uninterrupted", provenance, resumed_deck)
        writer_inputs["run.cfg"] = records["original"]["input_deck_sha256"]
        writer_inputs["zone_1_warm.cfg"] = U1_ROTOR_DECK
        occurrence_ids.add(
            native_record(arm, issue, returned, "donor_writer", release_pin, precursor, elf, writer_inputs)
        )
        u1 = [provenance["restart_input_sha256"][str(i)] for i in range(2)]
        bundle, shards, receipts = donor_state.writer(directory, arm, issue, returned, writer_inputs, u1, elf, pinned)
    for role in ARMS:
        arm = observed[role]
        issue = json.loads(pinned(directory, arm["issue"]).read_bytes())
        returned = json.loads(pinned(directory, arm["return"]).read_bytes())
        expected_inputs = inputs(role, provenance, resumed_deck)
        if donor and role == "resumed":
            if "archive" in arm:
                raise ValueError("Historical restart did not consume the donor-state bundle")
            if "ring_capture" in (issue.keys() | returned.keys()) or "written_shards_sha256" in returned:
                raise ValueError("The donor consumer cannot also capture the supplied bundle")
            expected_inputs.update(shards)
            donor_state.consumer(directory, arm, issue, returned, bundle, receipts, pinned)
        elif (
            {"ring_bundle", "ring_capture"} & (issue.keys() | returned.keys())
            or {"read_receipts_sha256", "written_shards_sha256"} & returned.keys()
            or "read_receipts" in arm
        ):
            raise ValueError("Unexpected donor state on a sidecar-free occurrence")
        if "archive" in arm:
            if precursor is not None:
                raise ValueError("An archived occurrence cannot stand in for the selected native precursor")
            # Existing originals have their own receipt formats. Recognize only their exact independently
            # recorded bytes and the same deployed native component. Never adapt a caller's source summary.
            label = arm["archive"]
            allowed = ("uninterrupted",) if role == "uninterrupted" else ("original", "carried")
            if label not in allowed or elf != provenance["native_executable_sha256"]:
                raise ValueError("Archived restart source or native implementation is ineligible")
            record = records[label]
            control = "independent_native_receipt_sha256" if role == "uninterrupted" else "independent_check_sha256"
            pinned(directory, arm["independent"])
            if (arm["issue"]["sha256"], arm["return"]["sha256"], arm["independent"]["sha256"]) != (
                record["issue_sha256"],
                record["receipt_sha256"],
                record[control],
            ) or (role == "resumed" and resumed_deck != record["input_deck_sha256"]):
                raise ValueError("Archive records or deck differ from the original native occurrence")
            identity = record["issue_sha256"]
            native_outputs = returned["result"]["outputs"] if role == "uninterrupted" else returned["outputs"]
        else:
            identity = native_record(arm, issue, returned, role, release_pin, precursor, elf, expected_inputs)
            native_outputs = returned["outputs_sha256"]
        if identity in occurrence_ids:
            raise ValueError("The resumed occurrence cannot supply its own uninterrupted control")
        occurrence_ids.add(identity)
        histories[role], fields_exact[role] = outputs(directory, arm, native_outputs, target, pinned)

    result = compare(reference, histories, fields_exact)
    if donor:
        result["donor_state"] = {**bundle, "installed_shards_verified": len(receipts)}
    return result


def outputs(directory, arm, native_outputs, target, pinned):
    """Rehash the native histories, surfaces and complete binary fields."""
    if set(arm["outputs"]) != set(OUTPUTS) or set(native_outputs) != set(OUTPUTS):
        raise ValueError("Need the three histories, both final restart files and both final surfaces")
    histories, fields_exact = {}, {}
    for name, item in arm["outputs"].items():
        if item["sha256"] != native_outputs[name]:
            raise ValueError(f"Native receipt did not produce {name}")
        path = pinned(directory, item)
        if name in check.HISTORIES:
            histories[name] = path.read_bytes().decode("ascii")
        else:
            fields_exact[name] = native_outputs[name] == target[name]
    return histories, fields_exact


def compare(reference, histories, fields_exact):
    # Compare both time rows against the sealed healthy comparator and enforce the original 60+31+7 headers.
    continuous = histories["uninterrupted"]
    reference_histories_exact = True
    for name in check.HISTORIES:
        expected, original_rows = check.parsed(reference[name], name, 2)
        columns, observed_rows = check.parsed(continuous[name], name, 2)
        if columns != expected:
            raise ValueError(f"{name} does not contain its original native columns in order")
        reference_histories_exact &= observed_rows == original_rows
    replay = check.compare(continuous, histories["resumed"])
    passed = (
        reference_histories_exact
        and replay["histories_exact"]
        and all(all(matches.values()) for matches in fields_exact.values())
    )
    result = {
        "passed": passed,
        "uninterrupted_histories_match_original": reference_histories_exact,
        "resumed_history_comparison": replay,
        "terminal_files_match_original": fields_exact,
        "uninterrupted_target_meets_whole_stage_mass_limit": False,
    }
    return result
