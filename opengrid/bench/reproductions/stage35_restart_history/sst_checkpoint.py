"""Qualification of the original Stage 35 historical-k and ring checkpoint at the accepted U1."""

import json
import math
import re
import struct
import uuid
from pathlib import Path

from . import donor_state

FORMAT = "SSTK0001"
HEADER = struct.Struct("<8s64s13Q")
FIELDS = ["zone", "rank", "ranks", "dim", "points", "owned", "outer", "inner", "time", "gids", "gas", "sst", "payload"]
COUNTS = [2541800, 1952157]
MODES = ("writer", "identity", "prior_k")


def require(condition, message):
    if not condition:
        raise ValueError(message)


def precursor_pair(plan):
    studies = plan["precursors"]
    require(
        set(plan) == {"component", "resumed_deck_sha256", "donor_state", "sst_checkpoint", "precursors"}
        and plan["sst_checkpoint"] == FORMAT
        and plan["donor_state"] == donor_state.FORMAT
        and isinstance(studies, dict)
        and set(studies) == {"checkpoint", "uninterrupted"},
        "Declare both checkpoint formats and their separately registered controls",
    )
    earlier, later = studies["checkpoint"], studies["uninterrupted"]
    for study in (earlier, later):
        require(isinstance(study, dict) and type(study.get("attempt")) is int, "Invalid Stage precursor")
    require(0 < earlier["attempt"] < later["attempt"], "Crossed checkpoint and uninterrupted authorities")
    for key in ("method_sha256", "calibration_entry_sha256", "study_release_sha256"):
        require(earlier[key] != later[key], "Checkpoint and control need independent source identities")
    return earlier, later


def read_packet(raw, epoch, zone, rank):
    require(len(raw) >= HEADER.size, "Truncated SST checkpoint")
    magic, e, *values = HEADER.unpack_from(raw)
    h = dict(zip(FIELDS, values, strict=True))
    require(
        magic == FORMAT.encode()
        and re.fullmatch("[0-9a-f]{64}", epoch)
        and e == epoch.encode()
        and values[:4] == [zone, rank, 8, 3]
        and 0 < h["owned"] <= h["points"] <= 5_000_000
        and values[6:9] == [0, 0, 0]
        and len(raw) == HEADER.size + 8 * h["points"],
        "SST checkpoint epoch, rank, zone, source update or size differs",
    )
    payload = memoryview(raw)[HEADER.size :]
    require(
        donor_state.fnv64(payload) == h["payload"]
        and all(math.isfinite(x) and x >= 0 for (x,) in struct.iter_unpack("<d", payload)),
        "Invalid historical k or native payload checksum",
    )
    return h


def actual_k(raw, epoch, mode, h, recorded):
    prefix = ["SSTKACK1", epoch, mode, *(str(h[k]) for k in ("zone", "rank", "ranks", "points", "owned"))]
    hashes = [h[k] for k in ("gids", "gas", "sst", "payload")]
    current, consumed = recorded["current_k"], recorded["consumed"]
    require(
        type(current) is int
        and 0 <= current < 2**64
        and type(consumed) is int
        and consumed == (current if mode == "identity" else h["payload"])
        and raw == (" ".join(prefix + [f"{v:016x}" for v in [*hashes, current, consumed]]) + "\n").encode(),
        "Native SST read lacks exact accepted state, selected scalar, rank or mode",
    )
    return current != h["payload"]


def raw_record(directory, arm, role, earlier, originals, elf, inputs, previous, pinned):
    # The later prospective release authenticates each earlier issue, return and independent readback.
    for key, name in (("issue", "issue"), ("return", "return"), ("verified", "verify")):
        require(arm[key]["sha256"] == originals[role][name], "Different native role or earlier evidence")
    files = [pinned(directory, arm[n]) for n in ("issue", "return", "verified")]
    require(
        files == [files[0].parent / n for n in ("issue.json", "return.json", "verify.json")],
        "Crossed native return directory",
    )
    issue, returned, verified = [json.loads(path.read_bytes()) for path in files]
    occurrence = issue["occurrence"]
    require(
        str(uuid.UUID(occurrence, version=4)) == occurrence
        and issue["role"] == returned["role"] == role
        and returned["issue_sha256"] == arm["issue"]["sha256"]
        and verified["return_sha256"] == arm["return"]["sha256"]
        and issue["release"] == returned["study_release"] == earlier["study_release_sha256"]
        and issue["enrollment"] == returned["registration"] == earlier["calibration_entry_sha256"]
        and issue["source"] == inputs
        and issue["previous"] == previous
        and type(returned["native_exit"]) is int
        and returned["native_exit"] == 0
        and returned["rank_elf_sha256"] == dict.fromkeys(map(str, range(8)), elf)
        and returned["accepted"] is True
        and returned["physics"]["physically_readable"] is True,
        "Original Stage checkpoint input, role, exit, rank or signed readback differs",
    )
    return issue, returned


def binaries(directory, writer, k_seal, epoch, pinned):
    parcels = k_seal["k_shards"]
    names = {f"k-z{z}-r{r}.bin": (z, r) for z in range(2) for r in range(8)}
    require(set(parcels) == set(names), "Incomplete SST shard roster")
    folder = (directory / writer["k_packets"]).resolve(strict=True)
    require({p.name for p in folder.iterdir()} == set(names), "Unsealed or mixed SST packet directory")
    owned = [0, 0]
    for name, (zone, rank) in names.items():
        packet = parcels[name]
        path = pinned(folder, {"path": name, "sha256": packet["sha256"]})
        require(path.stat().st_size == packet["bytes"] <= 40_000_176, "Wrong native SST shard length")
        h = read_packet(path.read_bytes(), epoch, zone, rank)
        require(h == packet["header"], "Changed native header or accepted field")
        owned[zone] += h["owned"]
    require(owned == k_seal["header_owned"] == COUNTS, "Incomplete physical zone ownership")
    return parcels


def reads(directory, arm, mode, issue, returned, link, ring_expected, packets, pinned):
    require(
        issue["bundle"] == link and issue["epoch"] == returned["ring_restore"]["epoch"], "Crossed writer and consumer"
    )
    ring = returned["ring_restore"]
    require(ring["manifest"] == link["ring"] and ring["native_restore_shards"] == 16, "Incomplete native ring restore")
    folders = {key: (directory / arm[key]).resolve(strict=True) for key in ("ring_ack", "k_ack")}
    native_dir = (directory / arm["issue"]["path"]).resolve(strict=True).parent
    require(
        folders == {"ring_ack": native_dir / "ring-ack", "k_ack": native_dir / "k-ack"},
        "Crossed role-specific receipt acquisition",
    )
    require(set(issue["empty_dirs"]) == {"ring-ack", "k-ack"}, "Missing original proof acquisition")
    expected_k = {n.replace("k-", "ack-", 1).replace(".bin", ".txt"): v["header"] for n, v in packets.items()}
    require(
        set(expected_k) == set(returned["actual_scalar"]) and set(ring_expected) == set(ring["receipts"]),
        "Missing native read",
    )
    changed = 0
    for key, expected in (("ring_ack", ring_expected), ("k_ack", expected_k)):
        folder = folders[key]
        require({p.name for p in folder.iterdir()} == set(expected), "Native acknowledgment roster differs")
        for name, value in expected.items():
            record = ring["receipts"][name] if key == "ring_ack" else returned["actual_scalar"][name]["sha256"]
            raw = pinned(folder, {"path": name, "sha256": record}).read_bytes()
            if key == "ring_ack":
                require(raw == value, "Ring read does not attest the writer's actual bytes")
            else:
                changed += actual_k(raw, issue["epoch"], mode, value, returned["actual_scalar"][name])
    require(changed > 0, "Historical and current k are identical on every rank")
    return changed


def ordinary_verdict(verdict, return_sha, occurrence, elf, later, native_accepted):
    require(
        verdict["return_sha256"] == return_sha
        and verdict["occurrence_id"] == occurrence
        and verdict["actual_elf"] == elf
        and verdict["row"] == later["calibration_entry_sha256"]
        and verdict["study_release"] == later["study_release_sha256"]
        and verdict["accepted"] is True
        and native_accepted is True,
        "Missing independent return from the ordinary native occurrence",
    )


def verify(directory, plan, observed, components, release_pin, pinned, reference, provenance):
    from . import qualification as ordinary

    earlier, later = precursor_pair(plan)
    require(set(observed) == {*MODES, "uninterrupted"}, "Need the writer, neutral, corrected and uninterrupted roles")
    elf = components[plan["component"]]
    deck = plan["resumed_deck_sha256"]
    require(deck == provenance["records"]["carried"]["input_deck_sha256"], "Wrong resumed CFL")
    cont = observed["uninterrupted"]
    require(
        set(cont) == {"study", "issue", "return", "verified", "outputs"}, "Unexpected source on the ordinary control"
    )
    require(cont["study"]["sha256"] == later["study_release_sha256"], "Wrong later registered study")
    later_release = json.loads(pinned(directory, cont["study"]).read_bytes())
    prior = later_release["original_117"]
    require(
        later_release["elf"] == elf
        and prior["calibration_entry_sha256"] == earlier["calibration_entry_sha256"]
        and prior["study_release_sha256"] == earlier["study_release_sha256"]
        and set(prior["originals"]) == set(MODES),
        "Later prospective source does not bind the earlier writer and two restart controls",
    )
    plain = ordinary.inputs("uninterrupted", provenance, deck)
    e, ret = [json.loads(pinned(directory, cont[n]).read_bytes()) for n in ("issue", "return")]
    verdict = json.loads(pinned(directory, cont["verified"]).read_bytes())
    ordinary_verdict(verdict, cont["return"]["sha256"], e["occurrence_id"], elf, later, ret["accepted"])

    require(
        e["prior_study"] == ret["prior_study"] == prior
        and all(
            k not in r
            for r in (e, ret)
            for k in ("ring_capture", "ring_bundle", "capture", "actual_scalar", "ring_restore")
        ),
        "Unexpected sidecar state on the ordinary reference",
    )
    ids = {ordinary.native_record(cont, e, ret, "uninterrupted", release_pin, later, elf, plain)}
    target = ordinary.terminal_pins(provenance)
    histories, fields = {}, {}
    histories["uninterrupted"], fields["uninterrupted"] = ordinary.outputs(
        directory, cont, ret["outputs_sha256"], target, pinned
    )
    resumed_inputs = ordinary.inputs("resumed", provenance, deck)
    entered = {
        **plain,
        "zone_1_warm.cfg": ordinary.U1_ROTOR_DECK,
        "run.cfg": provenance["records"]["original"]["input_deck_sha256"],
    }
    writer = observed["writer"]
    roles = {}
    previous = {}
    for mode in MODES:
        arm = observed[mode]
        issue, returned = raw_record(
            directory,
            arm,
            mode,
            earlier,
            prior["originals"],
            elf,
            entered if mode == "writer" else resumed_inputs,
            previous,
            pinned,
        )
        require(issue["occurrence"] not in ids and "archive" not in arm, "Duplicate native occurrence or archive")
        ids.add(issue["occurrence"])
        previous[mode] = arm["verified"]["sha256"]
        roles[mode] = issue, returned
    start, emitted = roles["writer"]
    u1 = [resumed_inputs[f"initial_{z}.dat"] for z in range(2)]
    producer = (directory / writer["issue"]["path"]).resolve(strict=True).parent
    require(
        pinned(directory, writer["k_bundle"]) == producer / "k-complete.json"
        and pinned(directory, writer["bundle"]) == producer / "ring/complete.json"
        and (directory / writer["k_packets"]).resolve(strict=True) == producer / "k-packets",
        "Crossed writer bundle",
    )
    epoch, ring_hashes, ring_expected = donor_state.bundle(directory, writer, entered, u1, elf, pinned)
    k_seal = json.loads(pinned(directory, writer["k_bundle"]).read_bytes())
    require(
        k_seal == emitted["capture"]
        and k_seal["epoch"] == start["epoch"] == epoch
        and k_seal["source"] == entered
        and k_seal["outputs"] == emitted["outputs"]
        and k_seal["ring_shards"] == ring_hashes,
        "Unbound SST writer or original U1 fields",
    )
    original_u1 = {**donor_state.U1_OBSERVATIONS, **{f"restart_{z}.dat": u1[z] for z in range(2)}}
    require(
        emitted["outputs"] == original_u1 and emitted["all_four_span_tables_equal"] is True,
        "Writer changed original U1",
    )
    ordinary.outputs(directory, writer, emitted["outputs"], original_u1, pinned)
    packets = binaries(directory, writer, k_seal, epoch, pinned)
    link = {
        "writer_issue": writer["issue"]["sha256"],
        "writer_return": writer["return"]["sha256"],
        "ring": writer["bundle"]["sha256"],
        "sst": writer["k_bundle"]["sha256"],
    }
    measures = {}
    directories = set()
    for mode in ("identity", "prior_k"):
        arm = observed[mode]
        issue, returned = roles[mode]
        require(issue["epoch"] == epoch, "Mixed producer epoch")
        for name in ("ring_ack", "k_ack"):
            directory_key = (directory / arm[name]).resolve(strict=True)
            require(directory_key not in directories, "Native read receipt directory reused across roles")
            directories.add(directory_key)
        measures[mode] = reads(directory, arm, mode, issue, returned, link, ring_expected, packets, pinned)
        if mode == "identity":
            source = json.loads((Path(__file__).with_name("examples") / "donor-state/provenance.json").read_bytes())
            require(
                arm["baseline"]["sha256"] == source["records"]["resumed"]["return_sha256"],
                "Incorrect original neutral control",
            )
            original = json.loads(pinned(directory, arm["baseline"]).read_bytes())
            require(
                returned["outputs"] == original["outputs_sha256"],
                "Neutral no longer reproduces the original seven-file fault",
            )
        key = "resumed" if mode == "prior_k" else "neutral"
        histories[key], fields[key] = ordinary.outputs(directory, arm, returned["outputs"], target, pinned)
    neutral_history = ordinary.check.compare(histories["uninterrupted"], histories.pop("neutral"))
    neutral_fields = fields.pop("neutral")
    require(
        not neutral_history["histories_exact"] and not any(neutral_fields.values()),
        "Neutral failed to preserve the original restart fault",
    )
    result = ordinary.compare(reference, histories, fields)
    result["sst_checkpoint"] = {
        "format": FORMAT,
        "owned_points": COUNTS,
        "sst_shards": len(packets),
        "installed_ring_shards_per_reader": len(ring_expected),
        "rank_zones_with_prior_k_different_from_current": measures,
        "rank_zones_that_consumed_a_different_k": {"identity": 0, "prior_k": measures["prior_k"]},
        "neutral_history": neutral_history,
        "neutral_terminal_files": neutral_fields,
    }
    return result
