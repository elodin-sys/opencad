"""Optional, occurrence-scoped checkpoint custody for an ordinary steady two-row SU2 guest.

This module is copied beside the generated driver only on requested levels. It is also a
standalone file-only verifier: python -m opencad.sim.su2_checkpoints PATH --sha256 SHA.
"""

import argparse
import csv
import hashlib
import json
import math
import os
import re
import shutil
import struct
import tempfile
import time
import uuid
from pathlib import Path


def need(ok, reason):
    if not ok:
        raise ValueError(reason)


COLD_ROWS = "cold_first_order_rows"
SEARCH_STEP = "completed_search_step"
FAILED_WARM = "failed_warm_final"
SEARCH_HISTORIES = ("step.csv", "history_0.csv", "history_1.csv")


def row_request(request, max_bytes):
    need(
        isinstance(request, dict) and set(request) == {"mesh_sha256", "zones"},
        "cold rows require an original mesh SHA-256 and zone-local GIDs",
    )
    need(
        isinstance(request["mesh_sha256"], str) and re.fullmatch(r"[0-9a-f]{64}", request["mesh_sha256"]),
        "invalid requested mesh SHA-256",
    )
    zones = request["zones"]
    need(isinstance(zones, dict) and zones and zones.keys() <= {"0", "1"}, "invalid cold row zones")
    byte_count = 0
    for zone, ids in zones.items():
        need(
            isinstance(ids, list) and ids and all(type(i) is int and i >= 0 for i in ids) and len(set(ids)) == len(ids),
            "expected distinct nonnegative zone-local GIDs",
        )
        byte_count += len(ids) * (104 if zone == "0" else 80)
    need(byte_count < max_bytes, "selected native rows exceed byte limit")
    return zones


def options(value, kind, cases, levels, rows):
    if value is None:
        return {}
    if isinstance(value, str):
        try:
            value = read_json(Path(value).expanduser())
        except (ValueError, OSError) as exc:
            raise ValueError(f"stage_checkpoints needs a readable JSON request file: {exc}") from exc
    need(
        kind == "stage" and rows == 2 and isinstance(value, list) and value,
        "stage_checkpoints requires a nonempty list on a two-row stage",
    )
    out = {}
    for spec in value:
        need(isinstance(spec, dict), "invalid stage checkpoint request")
        modes = set(spec) & {
            "failed_final_from_step",
            "completed_fixed_final",
            "final_outer",
            COLD_ROWS,
            SEARCH_STEP,
            FAILED_WARM,
        }
        need(
            len(modes) == 1 and set(spec) == modes | {"case", "level", "max_bytes"},
            "use one checkpoint mode plus case, level and max_bytes",
        )
        (mode,) = modes
        key = (spec["case"], spec["level"])
        need(
            all(isinstance(v, str) for v in key) and key[0] in cases and key[1] in levels and key not in out,
            "checkpoint must select a unique actual case and level",
        )
        need(type(spec["max_bytes"]) is int and spec["max_bytes"] > 0, "invalid checkpoint byte limit")
        if mode == COLD_ROWS:
            row_request(spec[mode], spec["max_bytes"])
        elif mode in ("completed_fixed_final", FAILED_WARM):
            need(spec[mode] is True, "invalid final checkpoint request")
        else:
            need(
                type(spec[mode]) is int and spec[mode] >= (1 if mode == "final_outer" else 0),
                "invalid stage checkpoint index",
            )
        out[key] = dict(spec)
    return out


def stage(directory, cases, requests, label, image, mesh_hash, driver):
    """Bind only fresh ordinary jobs. The historical physical solve key is unaffected."""
    selected = {}
    for case in cases:
        spec = requests.get((case["id"], label))
        if spec is None or not case["run"]:
            continue
        need(
            not ({"failed_final_from_step", SEARCH_STEP} & spec.keys()) or case.get("target"),
            "search donor capture needs a target-flow search",
        )
        if "completed_fixed_final" in spec:
            need(not case.get("target") and (case.get("p_out") or case.get("fixed")), "requires a fixed pressure case")
        if "final_outer" in spec:
            templates = [directory / case["dir"] / n for n in ("final.cfg", "warm.cfg", "case.cfg")]
            current = next((p for p in templates if p.is_file()), None)
            need(current is not None, "no actual SU2 final template for checkpoint preflight")
            number_deck(current.read_text(), spec["final_outer"])
        digest = mesh_hash(directory / "mesh.su2")
        if COLD_ROWS in spec:
            need(spec[COLD_ROWS]["mesh_sha256"] == digest, "cold row GIDs belong to a different mesh")
        token = uuid.uuid4().hex
        selected[case["dir"]] = {
            **spec,
            "case": case["dir"],
            "key": case["key"],
            "occurrence": token,
            "image": image,
            "mesh_sha256": digest,
        }
    if not selected:
        return driver, []
    shutil.copyfile(__file__, directory / "su2_checkpoints.py")
    for case in cases:
        if case["dir"] in selected:
            case["stage_checkpoint"] = selected[case["dir"]]
    pull = []
    for name, spec in selected.items():
        base = f"{name}/stage-checkpoint-{spec['occurrence']}"
        pull.extend([base + "/*", base + ".json"])
    return instrument(driver, failed_warm=any(FAILED_WARM in spec for spec in selected.values())), pull


def instrument(driver, *, failed_warm=False):
    # Leave the previous released driver bytes intact in unconfigured jobs. Anchors occur once in both guest editions.
    anchors = {
        'cfg = json.load(open("cases.json"))': "from su2_checkpoints import Recorder\n",
        '    progress("case", case=d, run=bool(c["run"]))': '    checkpoint = Recorder(d, c["stage_checkpoint"]) if c.get("stage_checkpoint") and c["run"] else None\n',
        '                starts.append((p, "step%d" % k))': "                if checkpoint is not None:\n                    checkpoint.remember(k, steps[k])\n",
        '        with open(os.path.join(d, "log.su2"), "w") as log:': '        if checkpoint is not None:\n            checkpoint.before(name, attempt, ranks, globals().get("start"), globals().get("k"))\n',
        '        progress("postprocess", case=d, config=name, attempt=attempt, code=code, ranks=int(ranks))': "        if checkpoint is not None:\n            checkpoint.after(name, code)\n",
    }
    for anchor, prefix in anchors.items():
        need(driver.count(anchor) == 1, "checkpoint guest integration changed: " + anchor)
        driver = driver.replace(anchor, prefix + anchor)
    # Only requested jobs use this instrumentation. The first-final child PID joins the
    # actual external supervisor's samples even if a retry starts in the same directory.
    if 'p = subprocess.Popen(["mpirun"' in driver:
        anchor = '            hist = os.path.join(d, os.path.splitext(name)[0] + ".csv"'
        need(driver.count(anchor) == 1, "cannot identify the active guest launcher")
        driver = driver.replace(
            anchor, "            if checkpoint is not None:\n                checkpoint.launched(p.pid)\n" + anchor
        )
    else:
        anchor = '            code = subprocess.call(["mpirun", "-np", ranks, "SU2_CFD", name], cwd=d, stdout=log, stderr=subprocess.STDOUT)'
        need(driver.count(anchor) == 1, "cannot identify the active guest launcher")
        driver = driver.replace(
            anchor,
            anchor.replace("code = subprocess.call", "p = subprocess.Popen")
            + "\n            if checkpoint is not None:\n                checkpoint.launched(p.pid)\n            code = p.wait()",
        )
    if failed_warm:
        # The original instruments remain byte-identical for previously enrolled jobs.
        stop = "stopped" if "            stopped = None" in driver else "None"
        callback = "            checkpoint.after(name, code)"
        complete = '        progress("case_complete", case=d, code=code, retries=attempt)'
        need(driver.count(callback) == driver.count(complete) == 1, "missing failed-final handback sites")
        driver = driver.replace(callback, f"            checkpoint.after(name, code, {stop}, watched)")
        driver = driver.replace(
            complete, "        if checkpoint is not None:\n            checkpoint.finished()\n" + complete
        )
    return driver


def read_json(path):
    return json.loads(path.read_bytes())


def stamp(path):
    st = path.lstat()
    need(path.is_file() and not path.is_symlink(), "checkpoint input must be a regular file: " + str(path))
    return st.st_dev, st.st_ino, st.st_size, st.st_mtime_ns, st.st_ctime_ns


def info(path):
    before = stamp(path)
    digest = hashlib.sha256()
    with path.open("rb") as stream:
        for block in iter(lambda: stream.read(1 << 20), b""):
            digest.update(block)
    need(stamp(path) == before, "file changed during capture: " + str(path))
    return {"bytes": before[2], "sha256": digest.hexdigest()}


def setting(text, key, default=None):
    vals = re.findall(r"^\s*" + key + r"\s*=\s*([^%\n\r]+)", text, re.MULTILINE)
    need(len(vals) <= 1 and (vals or default is not None), "missing/duplicate SU2 option " + key)
    return (vals[0] if vals else default).strip()


def names(text):
    vals = setting(text, "CONFIG_LIST").strip("() ").split(",")
    out = [s.strip() for s in vals]
    need(
        len(out) == len(set(out)) == 2 and all(re.fullmatch(r"[a-zA-Z0-9_-]+\.cfg", s) for s in out),
        "need two locally named native zones",
    )
    return out


def cold_fields(zone):
    fields = ["x", "y", "z", "Density", "Momentum_x", "Momentum_y", "Momentum_z", "Energy", "Turb_Kin_Energy", "Omega"]
    if zone == 0:
        fields += ["Grid_Velocity_x", "Grid_Velocity_y", "Grid_Velocity_z"]
    return fields


def field_header(stream, zone):
    raw = stream.read(20)
    need(len(raw) == 20, "partial SU2 field header")
    magic, nvar, npoint, _, _ = struct.unpack("<5i", raw)
    fields = cold_fields(zone)
    need(magic == 535532 and nvar == len(fields) and npoint > 0, "unexpected two-zone SST field header")
    for name in fields:
        raw_name = stream.read(33)
        need(len(raw_name) == 33 and raw_name.split(b"\0", 1)[0] == name.encode(), "wrong zone or compact SST schema")
    return npoint, fields


def binary(path, zone):
    size = stamp(path)[2]
    with path.open("rb") as stream:
        count, fields = field_header(stream, zone)
        need(size == stream.tell() + 8 * len(fields) * count, "unexpected two-zone SST field extent")
    return size


def cold_history(path):
    """Count the complete native steady outer sequence, and retain its boundary rows for the host."""
    before = stamp(path)
    digest = hashlib.sha256()
    count = 0
    last = b""
    with path.open("rb") as f:
        head = f.readline()
        digest.update(head)
        names = [v.strip() for v in next(csv.reader([head.decode("ascii")], skipinitialspace=True))]
        axes = ("Time_Iter", "Outer_Iter", "Inner_Iter")
        need(
            head.endswith(b"\n") and all(names.count(k) == 1 for k in axes), "missing or ambiguous native history axes"
        )
        indices = [names.index(k) for k in axes]
        for raw in f:
            vals = next(csv.reader([raw.decode("ascii")], skipinitialspace=True))
            need(
                raw.endswith(b"\n") and len(vals) == len(names) and [int(vals[j]) for j in indices] == [0, count, 0],
                "incomplete or nonconsecutive cold history",
            )
            digest.update(raw)
            last = raw
            count += 1
    need(stamp(path) == before, "history changed during capture")
    return {"rows": count, "bytes": before[2], "sha256": digest.hexdigest()}, head + last


def cold_deck(master, zones):
    checks = {
        "MULTIZONE": "YES",
        "RESTART_SOL": "NO",
        "MUSCL_FLOW": "NO",
        "WRT_ZONE_HIST": "YES",
        "MUSCL_TURB": "NO",
        "TIME_DOMAIN": "NO",
        "INNER_ITER": "1",
        "HISTORY_WRT_FREQ_OUTER": "1",
        "HISTORY_WRT_FREQ_INNER": "1",
        "WRT_RESTART_COMPACT": "YES",
        "WRT_RESTART_OVERWRITE": "YES",
        "RESTART_FILENAME": "restart.dat",
        "MULTIZONE_ADAPT_FILENAME": "YES",
        "RELAXATION": "NO",
    }
    # Multizone decks inherit the master settings unless a zone supplies its own value.
    mandatory = {"MULTIZONE", "RESTART_SOL", "MUSCL_FLOW", "WRT_ZONE_HIST", "RESTART_FILENAME"}
    for key, expected in checks.items():
        parent = setting(master, key, None if key in mandatory else expected)
        need(parent == expected and all(setting(z, key, parent) == expected for z in zones), "unexpected cold " + key)
    mesh = setting(master, "MESH_FILENAME")
    need(all(setting(z, "MESH_FILENAME", mesh) == mesh for z in zones), "different cold zone mesh")
    n = int(setting(master, "OUTER_ITER"))
    freq = setting(master, "OUTPUT_WRT_FREQ")
    # A single normal rolling-pair write can then only be the final write.
    need(
        n > 0
        and re.fullmatch(r"\s*\(?\s*\d+(?:\s*,\s*\d+)?\s*\)?\s*", freq)
        and int(re.search(r"\d+", freq)[0]) >= n
        and all(
            setting(z, "OUTPUT_WRT_FREQ", freq) == freq and int(setting(z, "OUTER_ITER", str(n))) == n for z in zones
        ),
        "cold capture requires final-only original output",
    )
    return n


def pair_writes(stream):
    pattern = rb"\|SU2 binary restart\s*\|restart_([01])\.dat\s*\|\s*"
    lines = {}
    for line in stream:
        match = re.fullmatch(pattern, line)
        if match:
            zone = match[1]
            need(zone not in lines, "duplicate terminal pair write")
            lines[zone] = line
    need(lines.keys() == {b"0", b"1"}, "missing native terminal pair write")
    return b"".join(lines.values())


def cold_volume(path, zone, gids):
    before = stamp(path)
    with path.open("rb") as stream:
        npoint, fields = field_header(stream, zone)
        header = stream.tell()
        width = 8 * len(fields)
        need(before[2] == header + npoint * width, "partial native cold volume")
        rows = bytearray()
        for gid in gids:
            need(gid < npoint, "requested cold GID outside native zone")
            stream.seek(header + gid * width)
            raw = stream.read(width)
            need(len(raw) == width, "short native row")
            rows.extend(raw)
    need(stamp(path) == before, "native field changed during row capture")
    return {"original_bytes": before[2], "points": npoint, "fields": fields}, bytes(rows)


def number_deck(text, j):
    need(
        setting(text, "MULTIZONE") == "YES"
        and setting(text, "WRT_ZONE_HIST", "NO") == "YES"
        and all(
            setting(text, key, "1") == "1" for key in ("INNER_ITER", "HISTORY_WRT_FREQ_OUTER", "HISTORY_WRT_FREQ_INNER")
        )
        and setting(text, "TIME_DOMAIN", "NO") == "NO"
        and setting(text, "WRT_RESTART_OVERWRITE", "YES") == "YES"
        and setting(text, "RELAXATION", "NO") == "NO"
        and setting(text, "MULTIZONE_ADAPT_FILENAME", "YES") == "YES",
        "unsupported steady multizone output settings",
    )
    need(
        setting(text, "OUTPUT_FILES").replace(" ", "").strip("()") == "RESTART,SURFACE_TECPLOT_ASCII"
        and setting(text, "RESTART_FILENAME") == "restart.dat",
        "unsupported output roster/stem",
    )
    frequencies = setting(text, "OUTPUT_WRT_FREQ")
    need(
        re.fullmatch(r"(?:[1-9][0-9]*|\(\s*[1-9][0-9]*(?:\s*,\s*[1-9][0-9]*)?\s*\))", frequencies),
        "ambiguous original restart/surface frequency",
    )
    raw = [int(v) for v in re.findall(r"\d+", frequencies)]
    last = int(setting(text, "OUTER_ITER")) - 1
    need(
        len(raw) in (1, 2) and raw[0] > last and 0 < j < last < 2 * j,
        "requires one interior write and a distinct later final; existing restart cadence must be final-only",
    )
    text, n = re.subn(r"(?m)^\s*OUTPUT_WRT_FREQ\s*=.*$", f"OUTPUT_WRT_FREQ= ( {j}, {raw[-1]} )", text)
    need(n == 1, "ambiguous writer cadence")
    if re.search(r"(?m)^\s*WRT_RESTART_OVERWRITE\s*=", text):
        return re.sub(r"(?m)^\s*WRT_RESTART_OVERWRITE\s*=.*$", "WRT_RESTART_OVERWRITE= NO", text)
    return text.rstrip("\n") + "\nWRT_RESTART_OVERWRITE= NO\n"


def history(path, target):
    """Retain actual bytes through the target, and prove at least one later complete outer in the same invocation."""
    out = bytearray()
    with path.open("rb") as f:
        head = f.readline()

        def row(raw):
            return next(csv.reader([raw.decode("ascii")], skipinitialspace=True))

        h = [v.strip().strip('"') for v in row(head)]
        need(all(h.count(x) == 1 for x in ("Time_Iter", "Outer_Iter")), "missing/ambiguous time and outer indices")
        out.extend(head)
        for j in range(target + 2):
            raw = f.readline()
            vals = row(raw)
            need(
                raw.endswith(b"\n")
                and len(vals) == len(h)
                and int(vals[h.index("Time_Iter")]) == 0
                and int(vals[h.index("Outer_Iter")]) == j,
                "missing, discontinuous or terminal-only outer witness",
            )
            if j <= target:
                out.extend(raw)
    return bytes(out)


def boot_id():
    path = Path("/proc/sys/kernel/random/boot_id")
    return path.read_text().strip() if path.is_file() else None


def process_birth(pid):
    try:
        # /proc/<pid>/stat field 22. The last ')' closes the process name.
        return int(Path(f"/proc/{pid}/stat").read_text().rsplit(")", 1)[1].split()[19])
    except (OSError, ValueError, IndexError):
        return None


class Recorder:
    def __init__(self, directory, spec):
        self.d, self.spec = Path(directory), spec
        self.dest = self.d / ("stage-checkpoint-" + spec["occurrence"])
        self.witness = self.dest.with_suffix(".json")
        started = read_json(self.d / "started.json")
        need(
            re.fullmatch(r"[a-f0-9]{32}", spec["occurrence"])
            and self.d.name == spec["case"]
            and started["hash"] == spec["key"]
            and started.get("stage_checkpoint") == spec
            and not os.path.lexists(self.dest)
            and not os.path.lexists(self.witness),
            "different or occupied stage checkpoint occurrence",
        )
        self.donor = self.active = self.search_before = None
        self.produced = self.search_launch = self.producer = None
        self.seen = False
        self.warm_launches = 0

    def remember(self, k, measurement):
        if SEARCH_STEP in self.spec:
            if k == self.spec[SEARCH_STEP] and not self.seen:
                self.seen = True
                active = {**(self.producer or {}), "mode": SEARCH_STEP, "index": k, "measurement": measurement}
                try:
                    need(
                        "capture_error" not in active and self.produced is not None,
                        active.get("capture_error", "missing successful native producer"),
                    )
                    active["output_pair"] = self.produced
                    master = (self.d / "step.cfg").read_text()
                    files = {n: self.d / n for n in ("step.cfg", *names(master), *SEARCH_HISTORIES, "log.su2")}
                    need(
                        sum(stamp(p)[2] for p in files.values()) < self.spec["max_bytes"], "producer exceeds byte limit"
                    )
                    check_search_step(self.d, self.spec, active)
                    self.publish("captured", active, files)
                except (ValueError, OSError, UnicodeError, csv.Error, StopIteration) as exc:
                    # A failed observation must not change the controller's outcome.
                    try:
                        self.publish("unverified", {"mode": SEARCH_STEP, "index": k, "reason": str(exc)}, {})
                    except (ValueError, OSError):
                        pass  # The host already reports a missing/partial witness as unverified.
            return
        if self.spec.get("failed_final_from_step") != k:
            return
        need(measurement.get("code") == 0 and not measurement.get("stalled"), "invalid accepted search donor")
        states = [info(self.d / f"step{k}_{z}.dat") for z in (0, 1)]
        need(self.produced == states, "search handoff differs from the fresh native pair")
        master = (self.d / "step.cfg").read_text()
        self.donor = {
            "index": k,
            "measurement": measurement,
            "state": states,
            "decks": {n: (self.d / n).read_bytes() for n in ["step.cfg", *names(master)]},
            "history": (self.d / "step.csv").read_bytes(),
            "producer": self.producer,
            "native_outputs": {
                n: (self.d / n).read_bytes()
                for n in ("log.su2", "history_0.csv", "history_1.csv")
                if (self.d / n).is_file() and stamp(self.d / n) != self.search_before.get(n)
            },
        }

    def before(self, cfg, attempt, ranks, start, step=None):
        if FAILED_WARM not in self.spec:
            return self.prepare(cfg, attempt, ranks, start, step)
        try:
            self.prepare(cfg, attempt, ranks, start, step)
        except (OSError, ValueError) as exc:
            # The observation must never stop a healthy run or its ordinary retry.
            self.active = {
                "mode": FAILED_WARM,
                "arguments": ["mpirun", "-np", str(ranks), "SU2_CFD", cfg],
                "attempt": attempt,
                "capture_error": str(exc),
            }

    def prepare(self, cfg, attempt, ranks, start, step):
        self.active = None
        self.search_before = None
        selected = self.spec.get(SEARCH_STEP, self.spec.get("failed_final_from_step"))
        if cfg == "step.cfg" and step is not None and step == selected and not self.seen:
            self.produced = self.producer = None
            self.search_launch = {"arguments": ["mpirun", "-np", str(ranks), "SU2_CFD", cfg], "attempt": attempt}
            try:
                self.search_before = {
                    n: stamp(self.d / n) if (self.d / n).exists() else None
                    for n in (*SEARCH_HISTORIES, "restart_0.dat", "restart_1.dat", "log.su2")
                }
                native = shutil.which("SU2_CFD")
                need(native is not None, "missing native executable")
                self.search_launch.update(
                    master_sha256=info(self.d / cfg)["sha256"], native_binary=info(Path(native).resolve())
                )
                if SEARCH_STEP in self.spec:
                    master = (self.d / cfg).read_text()
                    mesh = (self.d / setting(master, "MESH_FILENAME")).resolve()
                    self.search_launch.update(
                        guest_boot_id=boot_id(),
                        mesh_sha256=info(mesh)["sha256"],
                        zone_sha256={n: info(self.d / n)["sha256"] for n in names(master)},
                    )
            except (ValueError, OSError) as exc:
                if SEARCH_STEP not in self.spec:
                    raise
                self.search_launch["capture_error"] = str(exc)
                self.producer = self.search_launch
        if SEARCH_STEP in self.spec:
            return
        cold = COLD_ROWS in self.spec
        if cold and not self.seen and cfg in {"step.cfg", "run.cfg"}:
            self.seen = True
            self.publish("cold_start_not_run", {"mode": COLD_ROWS, "phase": "start.cfg"}, {})
        if cfg != ("start.cfg" if cold else "run.cfg") or self.seen:
            return
        text = (self.d / cfg).read_text()
        failed_warm = FAILED_WARM in self.spec
        if failed_warm:
            if setting(text, "RESTART_SOL", "NO") != "YES":
                return
            self.warm_launches += 1
        else:
            self.seen = True
            need(attempt == 0, "missed original first-final launch")
        zonefiles = names(text)
        active = {
            "arguments": ["mpirun", "-np", str(ranks), "SU2_CFD", cfg],
            "guest_boot_id": boot_id(),
            "attempt": attempt,
            "source_master_sha256": info(self.d / cfg)["sha256"],
            "mode": next(
                k
                for k in (COLD_ROWS, "final_outer", "failed_final_from_step", "completed_fixed_final", FAILED_WARM)
                if k in self.spec
            ),
            "zone_decks": zonefiles,
            "selected_start": None if failed_warm else start,
            "prehistory": {
                f: stamp(self.d / f) if (self.d / f).exists() else None
                for f in ("run.csv", "history_0.csv", "history_1.csv")
            },
        }
        binary_path = Path(shutil.which("SU2_CFD") or "").resolve()
        if failed_warm:
            active["binary_stamp"] = stamp(binary_path)
        else:
            active["native_binary"] = info(binary_path)
        if cold:
            active["phase"] = cfg
            active["mesh_stamp"] = stamp((self.d / setting(text, "MESH_FILENAME")).resolve())
            active["intended_updates"] = cold_deck(text, [(self.d / z).read_text() for z in zonefiles])
            active["prehistory"] = {
                n: stamp(self.d / n) if (self.d / n).exists() else None
                for n in ("start.csv", "history_0.csv", "history_1.csv", "restart_0.dat", "restart_1.dat")
            }
        elif active["mode"] != "final_outer":
            k = self.spec.get("failed_final_from_step")
            if active["mode"] == "failed_final_from_step" and (not self.donor or not start or start[1] != f"step{k}"):
                self.publish("different_search_donor", active, {})
                return
            need(
                setting(text, "RESTART_SOL") == "YES" and setting(text, "SOLUTION_FILENAME") == "initial.dat",
                "unexpected loaded source",
            )
        else:
            need(
                setting(text, "RESTART_SOL") == "YES"
                and setting(text, "SOLUTION_FILENAME") == "initial.dat"
                and setting(text, "WRT_RESTART_COMPACT", "YES") == "YES",
                "expected a warm compact two-zone final",
            )
            for zfile in zonefiles:
                ztext = (self.d / zfile).read_text()
                for key in (
                    "OUTPUT_FILES",
                    "OUTPUT_WRT_FREQ",
                    "WRT_RESTART_OVERWRITE",
                    "WRT_RESTART_COMPACT",
                    "RESTART_FILENAME",
                    "TIME_DOMAIN",
                    "MULTIZONE_ADAPT_FILENAME",
                    "RELAXATION",
                    "INNER_ITER",
                    "WRT_ZONE_HIST",
                    "HISTORY_WRT_FREQ_OUTER",
                    "HISTORY_WRT_FREQ_INNER",
                ):
                    need(
                        not re.search(r"(?m)^\s*" + key + r"\s*=", ztext),
                        "per-zone output overrides cannot be certified",
                    )
            need(not list(self.d.glob("restart_[01]_*.dat")), "existing numbered snapshots would collide")
            changed = number_deck(text, self.spec["final_outer"])
        if failed_warm:
            # Native SU2 reads initial_*.dat; the controller may replace both just after this call.
            # Stamp here and hash only on failure. Successful finals do not copy or scan full fields.
            for name in zonefiles:
                zone = (self.d / name).read_text()
                for key in ("SOLUTION_FILENAME", "RESTART_SOL", "MESH_FILENAME", "MULTIZONE_ADAPT_FILENAME"):
                    expected = setting(text, key, "YES" if key == "MULTIZONE_ADAPT_FILENAME" else None)
                    need(setting(zone, key, expected) == expected, "different zone input: " + key)
            need(setting(text, "MULTIZONE_ADAPT_FILENAME", "YES") == "YES", "unexpected zone naming")
            active["input_stamps"] = [stamp(self.d / f"initial_{z}.dat") for z in (0, 1)]
            active["mesh_stamp"] = stamp((self.d / setting(text, "MESH_FILENAME")).resolve())
        elif not cold:
            paths = [self.d / f"initial_{z}.dat" for z in (0, 1)]
            active["sizes"] = [binary(p, z) for z, p in enumerate(paths)]
            total = sum(active["sizes"])
            need(total < self.spec["max_bytes"], "two full fields exceed checkpoint budget")
            need(
                shutil.disk_usage(self.d).free
                >= (3 * total if active["mode"] == "final_outer" else total) + self.spec["max_bytes"] - total,
                "insufficient space for original writer plus numbered pairs and bounded metadata",
            )
            active["loaded"] = [info(p) for p in paths]
        if not failed_warm:
            need(
                info((self.d / setting(text, "MESH_FILENAME")).resolve())["sha256"] == self.spec["mesh_sha256"],
                "actual native mesh differs from the enrolled mesh",
            )
        active["profiles"] = {}
        for z, zfile in enumerate(zonefiles):
            source = (self.d / zfile).read_text()
            if setting(source, "SPECIFIED_INLET_PROFILE", setting(text, "SPECIFIED_INLET_PROFILE", "NO")) == "YES":
                inlet = setting(source, "INLET_FILENAME", setting(text, "INLET_FILENAME", "inlet.dat"))
                need(re.fullmatch(r"[\w.-]+", inlet) and inlet not in (".", ".."), "unsupported inlet filename")
                base = Path(inlet)
                for profile in (self.d / inlet, self.d / f"{base.stem}_{z}{base.suffix}"):
                    if profile.is_file():
                        active["profiles"][profile.name] = info(profile)
        active["zone_sha256"] = {n: info(self.d / n)["sha256"] for n in zonefiles}
        if active["mode"] == "failed_final_from_step":
            need(active["loaded"] == self.donor["state"], "actual loaded pair differs from selected successful step")
        elif active["mode"] == "final_outer":
            (self.d / cfg).write_text(changed)
        active["master_sha256"] = info(self.d / cfg)["sha256"]
        self.active = active

    def launched(self, pid):
        active = self.active if self.active is not None else self.search_launch if self.search_before else None
        if active is not None:
            active["launcher_pid"] = pid
            active["launched_ns"] = time.monotonic_ns()
            active["launcher_start_ticks"] = process_birth(pid)

    def after(self, cfg, code, stopped=None, watched=None):
        if cfg == "step.cfg" and self.search_before and code == 0:
            returned = time.monotonic_ns()
            try:
                need(
                    all((self.d / n).is_file() and stamp(self.d / n) != old for n, old in self.search_before.items()),
                    "nominated step did not produce fresh history and both volumes",
                )
                for z in (0, 1):
                    binary(self.d / f"restart_{z}.dat", z)
                self.produced = [info(self.d / f"restart_{z}.dat") for z in (0, 1)]
            except (ValueError, OSError) as exc:
                if SEARCH_STEP not in self.spec:
                    raise
                self.search_launch["capture_error"] = str(exc)
            self.producer = self.search_launch | {"native_exit": code, "returned_ns": returned}
        a = self.active
        if not a or cfg != a["arguments"][-1]:
            return
        self.active = None
        a["returned_ns"] = time.monotonic_ns()
        a["native_exit"] = code
        if a["mode"] == FAILED_WARM:
            if code == 0 or stopped is not None:
                return
            self.seen = True
            try:
                need("capture_error" not in a, a.get("capture_error", "invalid launch"))
                self.capture(a, code, watched)
            except (OSError, ValueError, KeyError) as exc:
                self.failure_status(
                    "unverified",
                    {"mode": FAILED_WARM, "attempt": a["attempt"], "native_exit": code, "reason": str(exc)},
                )
            return
        try:
            self.capture(a, code)
        except (ValueError, OSError, UnicodeError, csv.Error, StopIteration) as exc:
            if self.dest.exists():
                raise
            a["reason"] = str(exc)
            self.publish("unverified", a, {})

    def failure_status(self, status, a):
        try:
            self.publish(status, a, {})
        except (OSError, ValueError):
            pass  # The host reports an incomplete or undersized witness as unverified.

    def finished(self):
        if FAILED_WARM in self.spec and not self.seen:
            self.failure_status("no_failed_warm_final", {"mode": FAILED_WARM, "warm_launches": self.warm_launches})

    def capture_failed_warm(self, a, files, watched):
        inputs = [self.d / f"initial_{z}.dat" for z in (0, 1)]
        need([stamp(p) for p in inputs] == a["input_stamps"], "entering pair changed since launch")
        a["sizes"] = [binary(p, z) for z, p in enumerate(inputs)]
        files.update({f"zone-{z}.bin": p for z, p in enumerate(inputs)})
        if watched and watched[1] and (watched[0] / "manifest.json").is_file():
            diag = watched[0] / "manifest.json"
            first = read_json(diag)
            need(
                first["config"] == "run.cfg"
                and first["attempt"] == a["attempt"]
                and first["exit_code"] == a["native_exit"]
                and first["deck_sha256"] == a["master_sha256"],
                "different failure text record",
            )
            a["failure_diagnostic"] = {"path": f"{diag.parent.name}/manifest.json", **info(diag)}
        size = sum(stamp(p)[2] for p in files.values())
        need(
            size < self.spec["max_bytes"] and shutil.disk_usage(self.d).free >= size,
            "insufficient failure packet budget or space",
        )
        master = files["run.cfg"].read_text()
        mesh = (self.d / setting(master, "MESH_FILENAME")).resolve()
        native = Path(shutil.which("SU2_CFD") or "").resolve()
        need(stamp(native) == a["binary_stamp"] and stamp(mesh) == a["mesh_stamp"], "mesh or solver replaced")
        need(info(mesh)["sha256"] == self.spec["mesh_sha256"], "different mesh from enrolled study")
        a["native_binary"] = info(native)
        self.publish("captured", a, files)

    def capture(self, a, code, watched=None):
        master = a["arguments"][-1]
        files = {name: self.d / name for name in [master, *a["zone_decks"], *a["profiles"]]}
        need(info(files[master])["sha256"] == a["master_sha256"], "native master changed during run")
        need(
            all(info(files[n]) == meta for n, meta in a["profiles"].items())
            and all(info(files[n])["sha256"] == h for n, h in a["zone_sha256"].items()),
            "native zone/profile changed during run",
        )
        if a["mode"] == FAILED_WARM:
            self.capture_failed_warm(a, files, watched)
            return
        if a["mode"] == COLD_ROWS:
            self.cold_capture(a, code, {n: files[n] for n in [master, *a["zone_decks"]]})
            return
        files["log.su2"] = self.d / "log.su2"
        if a["mode"] != "final_outer":
            if a["mode"] == "completed_fixed_final" and code:
                self.publish("first_final_failed", a, {})
                return
            if a["mode"] == "failed_final_from_step" and not code:
                self.publish("first_final_succeeded", a, {})
                return
            if a["mode"] == "failed_final_from_step":
                files.update({"source-" + n: b for n, b in self.donor["decks"].items()})
                files["source-step.csv"] = self.donor["history"]
                files.update({"source-" + n: b for n, b in self.donor["native_outputs"].items()})
                a["search_step"] = {k: self.donor[k] for k in ("index", "measurement", "state", "producer")}
            for n, before in a["prehistory"].items():
                if (self.d / n).is_file() and stamp(self.d / n) != before:
                    files[n] = self.d / n
            for z in (0, 1):
                source = self.d / f"initial_{z}.dat"
                need(info(source) == a["loaded"][z], "loaded initial field changed")
                files[f"zone-{z}.bin"] = source
        else:
            j = self.spec["final_outer"]
            numbered = [self.d / f"restart_{z}_{j:06d}.dat" for z in (0, 1)]
            # Prevent a later retry from being mistaken for this first normal invocation.
            if not all(p.is_file() for p in numbered):
                self.publish("incomplete_or_unreached", a, {})
                if code == 0:
                    self.remove_terminal_duplicates()
                return
            raw = (self.d / "log.su2").read_text(errors="replace")
            prefix = history(self.d / "run.csv", j)
            need(stamp(self.d / "run.csv") != a["prehistory"]["run.csv"], "old master history")
            for z, p in enumerate(numbered):
                need(
                    binary(p, z) == a["sizes"][z]
                    and len(
                        re.findall(
                            r"^\|SU2 binary restart \+ iter\s*\|" + re.escape(p.name) + r"\s*\|", raw, re.MULTILINE
                        )
                    )
                    == 1,
                    "different, partial, duplicate or terminal-only numbered volume",
                )
                files[f"zone-{z}.bin"] = p
            a["completed_outer"] = j
            a["rows"] = j + 1
            files["history-prefix.csv"] = prefix
            for z in (0, 1):
                zn = f"history_{z}.csv"
                need(stamp(self.d / zn) != a["prehistory"][zn], "old zone history: " + zn)
                files[f"history-{z}-prefix.csv"] = history(self.d / zn, j)
        self.publish("captured", a, files)
        if a["mode"] == "final_outer" and code == 0:
            self.remove_terminal_duplicates()

    def cold_capture(self, a, code, files):
        a["histories"] = {}
        for name in ("start.csv", "history_0.csv", "history_1.csv"):
            path = self.d / name
            if path.is_file() and stamp(path) != a["prehistory"][name]:
                witness, last = cold_history(path)
                a["histories"][name] = witness
                files["terminal-" + name] = last
        if code:
            self.publish("cold_start_failed", a, {})
            return
        need(
            len(a["histories"]) == 3 and all(v["rows"] == a["intended_updates"] for v in a["histories"].values()),
            "cold master and both zone histories did not reach the requested endpoint",
        )
        mesh = (self.d / setting((self.d / "start.cfg").read_text(), "MESH_FILENAME")).resolve()
        need(stamp(mesh) == a["mesh_stamp"], "native mesh changed during cold capture")
        with (self.d / "log.su2").open("rb") as stream:
            files["native-writes.log"] = pair_writes(stream)
        a["volumes"] = {}
        for z in (0, 1):
            name = f"restart_{z}.dat"
            path = self.d / name
            need(stamp(path) != a["prehistory"][name], "stale cold native field")
            gids = self.spec[COLD_ROWS]["zones"].get(str(z), [])
            meta, rows = cold_volume(path, z, gids)
            a["volumes"][str(z)] = meta
            if gids:
                files[f"zone-{z}.rows"] = rows
        self.publish("captured", a, files)

    def remove_terminal_duplicates(self):
        # The preflight excludes all pre-existing numbered files. Remove only this invocation's
        # extra native copies that the still-present rolling terminal proves are redundant.
        for z in (0, 1):
            for p in self.d.glob(f"restart_{z}_*.dat"):
                if re.fullmatch(rf"restart_{z}_[0-9]{{6,}}\.dat", p.name) and info(p) == info(
                    self.d / f"restart_{z}.dat"
                ):
                    p.unlink()

    def publish(self, status, a, files):
        limit = self.spec["max_bytes"]
        with tempfile.TemporaryDirectory(dir=self.d) as tmp:
            root = Path(tmp) / "packet"
            root.mkdir()
            used = 0
            for name, source in files.items():
                size = len(source) if isinstance(source, bytes) else stamp(source)[2]
                used += size
                need(used < limit, "checkpoint payload exceeds its byte limit")
                dest = root / name
                if isinstance(source, bytes):
                    dest.write_bytes(source)
                elif a["mode"] == "final_outer" and name.startswith("zone-"):
                    # Unique to this completed invocation. The rolling/final solver files stay untouched.
                    os.link(source, dest)
                else:
                    shutil.copyfile(source, dest)
            records = {p.name: info(p) for p in root.iterdir()}
            if status == "captured" and a["mode"] in ("completed_fixed_final", "failed_final_from_step"):
                need([records[f"zone-{z}.bin"] for z in (0, 1)] == a["loaded"], "copied first-failure input differs")
            if status == "captured" and a["mode"] == FAILED_WARM:
                need(
                    [stamp(self.d / f"initial_{z}.dat") for z in (0, 1)] == a["input_stamps"],
                    "entering pair changed during copy",
                )
                a["loaded"] = [records[f"zone-{z}.bin"] for z in (0, 1)]
            manifest = {"schema": 1, "status": status, "identity": self.spec, "invocation": a, "files": records}
            raw = (json.dumps(manifest, sort_keys=True, allow_nan=False) + "\n").encode()
            need(used + len(raw) <= limit, "checkpoint receipt exceeds its byte limit")
            (root / "manifest.json").write_bytes(raw)
            need(not self.dest.exists(), "occupied checkpoint destination")
            root.rename(self.dest)
            # The independent host read binds the returned bytes to this guest-side measurement.
            with self.witness.open("x") as stream:
                json.dump(
                    {"occurrence": self.spec["occurrence"], "manifest_sha256": hashlib.sha256(raw).hexdigest()}, stream
                )
        if a["mode"] == "final_outer" and status == "captured":
            j = self.spec["final_outer"]
            for z in (0, 1):
                (self.d / f"restart_{z}_{j:06d}.dat").unlink()


def check_search_step(path, identity, active):
    master = (path / "step.cfg").read_text()
    measurement = active["measurement"]
    need(
        active["mode"] == SEARCH_STEP
        and active["index"] == identity[SEARCH_STEP]
        and active["native_exit"] == measurement["code"] == 0
        and measurement["stalled"] is False,
        "different pressure step or unsuccessful producer",
    )
    tokens = [s.strip() for s in setting(master, "MARKER_GILES").strip("() ").split(",")]
    need(tokens.count("outlet") == 1, "expected one native stage outlet")
    outlet = tokens.index("outlet")
    need(
        len(tokens) > outlet + 2
        and tokens[outlet + 1] == "STATIC_PRESSURE_1D"
        and float(tokens[outlet + 2]) == float(format(measurement["p"], ".9g")),
        "different applied outlet pressure",
    )
    argv = active["arguments"]
    need(
        len(argv) == 5
        and argv[:2] == ["mpirun", "-np"]
        and int(argv[2]) > 0
        and argv[3:] == ["SU2_CFD", "step.cfg"]
        and type(active["attempt"]) is int
        and 0 <= active["attempt"] < 3
        and active["launcher_pid"] > 0
        and 0 < active["launched_ns"] < active["returned_ns"],
        "different native launcher, retry or launch interval",
    )
    need(
        active["native_binary"]["bytes"] > 0
        and re.fullmatch(r"[a-f0-9]{64}", active["native_binary"]["sha256"])
        and active["mesh_sha256"] == identity["mesh_sha256"]
        and active["master_sha256"] == info(path / "step.cfg")["sha256"]
        and active["zone_sha256"] == {n: info(path / n)["sha256"] for n in names(master)},
        "different native mesh, binary identity or deck",
    )
    need(
        len(active["output_pair"]) == 2
        and all(p["bytes"] > 0 and re.fullmatch(r"[a-f0-9]{64}", p["sha256"]) for p in active["output_pair"]),
        "missing native restart identities",
    )
    updates = int(setting(master, "OUTER_ITER"))
    need(
        updates > 0
        and stamp(path / "log.su2")[2] > 0
        and all(cold_history(path / n)[0]["rows"] == updates for n in SEARCH_HISTORIES),
        "incomplete native step log or master/zone histories",
    )


def verify_search_recovery(record, manifest, expected):
    """Join a captured producer to the separately returned ordinary pressure-search recovery."""
    need(info(manifest)["sha256"] == expected, "different pressure recovery manifest")
    recovery = read_json(manifest)
    active = record["invocation"]
    need(
        active["mode"] == SEARCH_STEP
        and recovery["role"] == "search_restart_only"
        and recovery["selection_index"] == active["index"]
        and recovery["measurement"] == active["measurement"]
        and recovery["commanded_pressure_pa"] == float(format(active["measurement"]["p"], ".9g")),
        "different recovery step or measurement",
    )
    shared = {"step.cfg", "step.csv", *active["zone_sha256"]}
    fields = [f"restart_{z}.dat" for z in (0, 1)]
    need(
        set(recovery["files"]) == shared | set(fields)
        and all(info(manifest.parent / n) == recovery["files"][n] == record["files"][n] for n in shared)
        and all(
            binary(manifest.parent / n, z) == active["output_pair"][z]["bytes"]
            and info(manifest.parent / n) == recovery["files"][n] == active["output_pair"][z]
            for z, n in enumerate(fields)
        ),
        "different physically returned search histories, decks or fields",
    )
    return recovery["selection_index"]


def verify(directory, expected):
    """A separately supplied manifest hash identifies the occurrence to verify."""
    path = Path(directory)
    need(info(path / "manifest.json")["sha256"] == expected, "checkpoint manifest identity mismatch")
    record = read_json(path / "manifest.json")
    identity = record["identity"]
    need(
        path.name == "stage-checkpoint-" + identity["occurrence"] and record["status"] == "captured",
        "checkpoint not captured for this occurrence",
    )
    if SEARCH_STEP in identity:
        need(sum(stamp(p)[2] for p in path.iterdir()) <= identity["max_bytes"], "producer exceeds byte limit")
    observed = {p.name: info(p) for p in path.iterdir() if p.name != "manifest.json"}
    if SEARCH_STEP in identity:
        need(observed == record["files"], "producer file inventory differs")
        master = (path / "step.cfg").read_text()
        need(set(observed) == {"step.cfg", *names(master), *SEARCH_HISTORIES, "log.su2"}, "incomplete producer packet")
        check_search_step(path, identity, record["invocation"])
        return record
    if COLD_ROWS in identity:
        a = record["invocation"]
        zones = row_request(identity[COLD_ROWS], identity["max_bytes"])
        need(
            observed == record["files"]
            and identity[COLD_ROWS]["mesh_sha256"] == identity["mesh_sha256"]
            and a["mode"] == COLD_ROWS
            and a["phase"] == "start.cfg"
            and a["arguments"][-1] == "start.cfg"
            and a["attempt"] == a["native_exit"] == 0
            and a["launcher_pid"] > 0
            and a["master_sha256"] == a["source_master_sha256"] == observed["start.cfg"]["sha256"],
            "invalid cold phase or packet identity",
        )
        master = (path / "start.cfg").read_text()
        names_ = names(master)
        n = cold_deck(master, [(path / v).read_text() for v in names_])
        need(
            a["intended_updates"] == n
            and a["zone_decks"] == names_
            and a["zone_sha256"] == {v: observed[v]["sha256"] for v in names_},
            "cold deck mismatch",
        )
        with (path / "native-writes.log").open("rb") as stream:
            pair_writes(stream)
        for hist in ("start.csv", "history_0.csv", "history_1.csv"):
            text = (path / ("terminal-" + hist)).read_bytes().splitlines(keepends=True)
            need(len(text) == 2, "missing native cold terminal history row")
            table = list(csv.reader([t.decode("ascii") for t in text], skipinitialspace=True))
            cols = [h.strip() for h in table[0]]
            need(
                len(cols) == len(table[1])
                and a["histories"][hist]["rows"] == n
                and all(
                    cols.count(k) == 1 and int(table[1][cols.index(k)]) == expected
                    for k, expected in (("Time_Iter", 0), ("Outer_Iter", n - 1), ("Inner_Iter", 0))
                ),
                "wrong cold terminal history",
            )
        samples = {}
        for zone, gids in zones.items():
            meta = a["volumes"][zone]
            width = 13 if zone == "0" else 10
            raw = (path / f"zone-{zone}.rows").read_bytes()
            need(
                len(raw) == 8 * width * len(gids)
                and meta["fields"] == cold_fields(int(zone))
                and max(gids) < meta["points"]
                and meta["original_bytes"] == 20 + width * (33 + meta["points"] * 8),
                "incomplete cold coordinate rows",
            )
            samples[zone] = {
                str(gid): {
                    field: val if math.isfinite(val) else str(val)
                    for field, val in zip(meta["fields"], row, strict=True)
                }
                for gid, row in zip(gids, struct.iter_unpack(f"<{width}d", raw), strict=True)
            }
        need(
            sum(f["bytes"] for f in observed.values()) + (path / "manifest.json").stat().st_size
            <= identity["max_bytes"],
            "cold handback exceeds requested limit",
        )
        return {**record, "samples": samples}
    need(
        observed == record["files"] and {"zone-0.bin", "zone-1.bin"} <= observed.keys(),
        "incomplete or different handback",
    )
    if FAILED_WARM in identity:
        a = record["invocation"]
        master = (path / "run.cfg").read_text()
        need(
            identity[FAILED_WARM] is True
            and a["mode"] == FAILED_WARM
            and a["native_exit"] != 0
            and a["arguments"][-1] == "run.cfg"
            and a["launcher_pid"] > 0
            and a["source_master_sha256"] == a["master_sha256"] == observed["run.cfg"]["sha256"]
            and setting(master, "RESTART_SOL") == "YES"
            and setting(master, "SOLUTION_FILENAME") == "initial.dat"
            and a["zone_decks"] == names(master)
            and a["zone_sha256"] == {n: observed[n]["sha256"] for n in names(master)}
            and a["profiles"] == {n: observed[n] for n in a["profiles"]}
            and a["loaded"] == [observed[f"zone-{z}.bin"] for z in (0, 1)]
            and sum(p["bytes"] for p in observed.values()) + (path / "manifest.json").stat().st_size
            <= identity["max_bytes"],
            "different failed final or entering fields",
        )
    for z in (0, 1):
        need(binary(path / f"zone-{z}.bin", z) == record["invocation"]["sizes"][z], "wrong volume")
    return record


def report(directory, spec, archive=None):
    target = directory / ("stage-checkpoint-" + spec["occurrence"])
    try:
        kept = archive / target.name if archive is not None else None
        if kept is not None and kept.is_dir() and not target.exists():
            target = kept
        started = read_json(directory / "started.json")
        need(started.get("stage_checkpoint") == spec, "different submitted occurrence")
        record = read_json(target / "manifest.json")
        need(record["identity"] == spec, "different returned occurrence")
        witness = directory / (target.name + ".json")
        if not witness.is_file() and archive is not None:
            witness = archive / witness.name
        observed = read_json(witness)
        digest = observed["manifest_sha256"]
        need(
            observed["occurrence"] == spec["occurrence"] and info(target / "manifest.json")["sha256"] == digest,
            "guest checkpoint witness differs from the received packet",
        )
        if record["status"] == "captured":
            verify(target, digest)
        if kept is not None and target != kept:
            archive.mkdir(exist_ok=True)
            need(not kept.exists(), "different packet already occupies the archive path")
            target.rename(kept)
            target = kept
        if archive is not None and witness.parent != archive:
            witness.rename(archive / witness.name)
        return {
            "status": record["status"],
            "path": str(target.relative_to(archive.parent)) if archive else target.name,
            "manifest_sha256": digest,
            "occurrence": spec["occurrence"],
        }
    except (ValueError, OSError, KeyError, TypeError) as exc:
        return {"status": "unverified", "reason": str(exc), "occurrence": spec["occurrence"]}


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("directory", type=Path)
    parser.add_argument("--sha256", required=True)
    parser.add_argument("--recovery", nargs=2, metavar=("MANIFEST", "SHA256"))
    args = parser.parse_args()
    result = verify(args.directory, args.sha256)
    if args.recovery:
        result["verified_recovery_step"] = verify_search_recovery(result, Path(args.recovery[0]), args.recovery[1])
    print(json.dumps(result, indent=2))
