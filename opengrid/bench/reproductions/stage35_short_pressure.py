"""Prospective Stage 35 short-only fixed outlet-pressure diagnostic guest and file replay."""

import argparse
import base64
import gzip
import hashlib
import json
import os
import re
import runpy
import shutil
import signal
import subprocess
import sys
import tempfile
import time
from pathlib import Path

HERE = Path(__file__).resolve().parent
OBSFILE = HERE / "stage35_pressure_observer.py"
OBS = runpy.run_path(str(OBSFILE))
PHASE = "09e6611ac8fc29f5ce86d320d260f06e81513e07210baf4f218467c57b3fc1eb"
KEY = bytes.fromhex("f758f1fb7141cff98b772c26fa18a16a9744304894d34da2c31795042e9288f0")
SCOPE = "stage35-public-fine-44-fixed-outlet-pressure-short-only/1"
SOURCE_ISSUE = "7a5bce1a-6dd2-5b09-be89-312ba55c58c2"
ELF = "e0e8e2aa723911ab4ed2a836c6dbe9f47f2ff4243d3e2c79908d53697e236c66"
FINE_HISTORY = "9a3635c989d02a3a10038cdcab44574b2ac2f74fcafcdc6c04df85ccc5b15756"
TERM_GRACE = 2
FINE_INPUTS = {
    "mesh.su2": "48287a042712b6e014f7ab4945a68ce4456129a0fd1feb4eb084e343611f8dee",
    "case/zone_1_warm.cfg": "eeec15318dd95315a582030cce5fa294af94810719360582672cc8eea2343ca0",
    "case/zone_2_warm.cfg": "618d23a7707e7b52fe5ee987fbc1596cd14dc8b41ddecb5c41ed78d2096c5712",
    "case/inlet_leak.dat": "f726fb5d800ea9c37938944b7114fa857ddf54276b8a5353748e0926a3a1d599",
    "case/inlet_leak_0.dat": "f726fb5d800ea9c37938944b7114fa857ddf54276b8a5353748e0926a3a1d599",
}
FINE_SIZES = (977359481, 611669870)


def need(ok, reason):
    if not ok:
        raise ValueError(reason)


def sha(path):
    with path.open("rb") as stream:
        h = hashlib.sha256()
        for chunk in iter(lambda: stream.read(1024 * 1024), b""):
            h.update(chunk)
    return h.hexdigest()


def read(path, pin):
    need(path.is_file() and not path.is_symlink() and sha(path) == pin, f"Missing or changed bound file {path}")
    return json.loads(path.read_bytes())


def verify_openssl(raw, signature):
    # The stock guest provides the OS OpenSSL with ca-certificates; the Python cryptography wheel is optional.
    with tempfile.TemporaryDirectory() as t:
        d = Path(t)
        (d / "key").write_bytes(bytes.fromhex("302a300506032b6570032100") + KEY)
        (d / "data").write_bytes(raw)
        (d / "sig").write_bytes(signature)
        v = subprocess.run(
            [
                "openssl",
                "pkeyutl",
                "-verify",
                "-pubin",
                "-keyform",
                "DER",
                "-inkey",
                str(d / "key"),
                "-rawin",
                "-in",
                str(d / "data"),
                "-sigfile",
                str(d / "sig"),
            ],
            check=False,
            capture_output=True,
            timeout=5,
        )
        need(v.returncode == 0, "Invalid engineering coordinator signature")


def signed(envelope):
    from binascii import Error

    need(set(envelope) == {"grant", "signature_base64"}, "Missing independent signed short grant")
    body = envelope["grant"]
    raw = json.dumps(body, sort_keys=True, separators=(",", ":"), allow_nan=False).encode()
    try:
        signature = base64.b64decode(envelope["signature_base64"], validate=True)
    except Error as exc:
        raise ValueError("Invalid engineering coordinator signature") from exc
    need(len(signature) == 64, "Invalid engineering coordinator signature")
    try:
        from cryptography.exceptions import InvalidSignature
        from cryptography.hazmat.primitives.asymmetric.ed25519 import Ed25519PublicKey
    except ImportError:
        verify_openssl(raw, signature)
    else:
        try:
            Ed25519PublicKey.from_public_bytes(KEY).verify(signature, raw)
        except InvalidSignature as exc:
            raise ValueError("Invalid engineering coordinator signature") from exc
    return body


def shape(g, now):
    need(
        g.get("scope") == SCOPE
        and g.get("ordinary") is False
        and g.get("formal_arm") is False
        and g.get("allow_long") is False
        and g.get("provider_operations") is False
        and g.get("steps") == 44
        and g.get("fixed_window") == [0, 43]
        and g.get("requested_pa") == 100000
        and g.get("tolerance_pa") == 250
        and g.get("ranks") == 368
        and g.get("checkpoint_scope") in ("original-warning-occurrence", "new-matched-public-occurrence")
        and (g["checkpoint_scope"] == "original-warning-occurrence") == (g.get("original_issue") == SOURCE_ISSUE)
        and g.get("original_first_outer") == 8339
        and g.get("native_argv") == ["mpirun", "-np", "368", "SU2_CFD", "run.cfg"]
        and 0 < g["max_native_s"] <= 420
        and g["issued_epoch"] <= now < g["expires_epoch"]
        and g["new_issue"] not in (SOURCE_ISSUE, g["original_issue"])
        and g["sources"]
        == {
            name: sha(HERE / name)
            for name in ("stage35_pressure_window.py", "stage35_short_pressure.py", "stage35_pressure_observer.py")
        },
        "Registration does not authorize this exact, current short-only diagnostic",
    )


def entering(root, grant, plan, occurrence, *, hash_now=True):
    origin = read(root / "source-final-volumes.json", grant["source_final_volumes_sha256"])
    source = read(root / "source-occurrence.json", grant["source_occurrence_sha256"])
    need(
        origin["rows"] == 8339
        and origin["issue_id"] == source["issue_id"] == grant["original_issue"]
        and origin["boot_id"] == source["boot_id"] == grant["original_boot"]
        and source["vm_uuid"] == grant["original_vm"]
        and (grant["original_issue"] != SOURCE_ISSUE or source["vm_uuid"] == "8848352c-35ee-4733-8239-778ce335b3d8")
        and all(plan["input_sha256"].get(k) == h for k, h in FINE_INPUTS.items())
        and occurrence["issue_id"] == grant["new_issue"],
        "Wrong original checkpoint age, occurrence, VM or mesh",
    )
    files = origin["files"]
    need(set(files) == {"restart_0.dat", "restart_1.dat"}, "Two complete fields from one source handback required")
    refs = {}
    for i, role in enumerate(("rotor", "stator")):
        ref = files[f"restart_{i}.dat"]
        name = f"initial_{i}.dat"
        path = root / "case" / name
        need(
            path.is_file()
            and not path.is_symlink()
            and FINE_SIZES[i] == ref["bytes"] == path.stat().st_size
            and (not hash_now or sha(path) == ref["sha256"])
            and ref["sha256"] == plan["input_sha256"]["case/" + name] == plan["first"]["consumed"][name],
            "Missing, incomplete or mixed entering " + role + " field",
        )
        refs[role] = ref
    return {
        "status": "complete_entering_pair_verified" if hash_now else "bound_awaiting_original_full_hash_gate",
        "original_completed_outer": 8338,
        "source_issue": source["issue_id"],
        "source_boot": source["boot_id"],
        "source_occurrence_sha256": grant["source_occurrence_sha256"],
        "source_final_volumes_sha256": grant["source_final_volumes_sha256"],
        "files": refs,
    }


class Owned:
    """Only the Popen object created by this entry can reach the stop callback."""

    def __init__(self, work, receipt, config, source, transport):
        self.work, self.receipt, self.source, self.transport = work, receipt, source, transport
        self.proc = None
        self.term_at = None
        self.kill_at = None
        self.config = config
        OBS["save"](receipt / "engineering-window.json", config)
        OBS["save"](receipt / "entering-fields.json", source)
        self.watch = OBS["FreshHistory"](
            receipt / "engineering-window.json",
            sha(receipt / "engineering-window.json"),
            work / "run.csv",
            receipt / "pressure",
            self.stop,
            closed_file_replay=transport == "closed-file-producer",
        )

    def attach(self, proc):
        need(self.proc is None and isinstance(proc, subprocess.Popen), "Need the newly created foreground child")
        self.proc = proc
        if self.transport == "native":
            # The original guest finished hashing every bound input and installed its rank guard before Popen.
            self.source = {**self.source, "status": "complete_entering_pair_verified"}
            OBS["save"](self.receipt / "entering-fields-verified.json", self.source)
        if proc.poll() is None:
            try:
                need(
                    os.getpgid(proc.pid) == proc.pid and proc.pid != os.getpgrp(), "Missing owned private process group"
                )
            except ProcessLookupError:
                need(proc.poll() is not None, "Lost foreground child")

    def signal(self, how):
        if self.proc.poll() is None:
            try:
                need(os.getpgid(self.proc.pid) == self.proc.pid, "Unexpected child process group")
                os.killpg(self.proc.pid, how)
            except ProcessLookupError:
                self.proc.poll()

    def stop(self):
        need(
            self.proc is not None and (self.receipt / "pressure/first-exclusion.json").is_file(),
            "Missing durable first error",
        )
        if self.proc.poll() is None and self.term_at is None:
            self.term_at = time.monotonic()
            self.signal(signal.SIGTERM)

    def poll(self):
        self.watch.poll()
        if (
            self.term_at is not None
            and self.kill_at is None
            and self.proc.poll() is None
            and time.monotonic() - self.term_at >= TERM_GRACE
        ):
            self.kill_at = time.monotonic()
            self.signal(signal.SIGKILL)

    def close(self, parent_ok):
        need(self.proc is not None and self.proc.poll() is not None, "Foreground child was not reaped")
        out = self.watch.finish(self.proc.wait())
        verdict = out["status"]
        intended = self.term_at is not None and self.proc.returncode in (-signal.SIGTERM, -signal.SIGKILL)
        if (
            not parent_ok
            or (self.proc.returncode != 0 and not intended)
            or not out["all_observed_window_inlet_outlet_positive"]
        ):
            verdict = "source_or_native_health_refused"
        report = {
            "entry_status": verdict,
            "pressure": out["status"],
            "native_or_fixture_exit": self.proc.returncode,
            "transport": self.transport,
            "sigterm_sent_to_owned_child": self.term_at is not None,
            "sigkill_escalation_sent": self.kill_at is not None,
            "complete_pressure_rows": out["window_rows_observed"],
            "first_error_native_outer": None,
            "original_reference_outer": None,
            "entering_fields": self.source["status"],
            "fault_adjacent_pair": "unavailable",
            "ordinary_or_formal_credit": False,
            "provider_operations": 0,
            "pressure_receipt_sha256": sha(self.receipt / "pressure/termination.json"),
        }
        if out["first_exclusion"]:
            i = out["first_exclusion"]["row"]["outer"]
            report["first_error_native_outer"] = i
            report["original_reference_outer"] = (
                (8339 + i if self.transport == "native" else None) if self.config["window"] == "native-short-44" else i
            )
            if self.transport == "native" and i == 0 and self.source["status"] == "complete_entering_pair_verified":
                report["fault_adjacent_pair"] = "verified entering pair"
        OBS["save"](self.receipt / "entry-return.json", report)
        return (
            1 if verdict == "fixed_window_excluded" else 0 if verdict == "fixed_pressure_subcheck_passed" else 2
        ), report


def config(issue, window, pair=None):
    # The closed fine capture contains no immediately preceding restart pair.
    return {
        "scope": OBS["SCOPE"],
        "mode": "engineering-failure-only",
        "window": window,
        "steps": 44,
        "fixed_bounds": list(OBS["WINDOWS"][window][1:3]),
        "tolerance_Pa": 250,
        "target_Pa": 100000,
        "ordinary_job": False,
        "formal_arm": False,
        "issue": issue,
        "initial_fields_sha256": pair,
    }


def original_phase(path, owner):
    need(sha(path) == PHASE, "Changed enrolled D133 native guest")
    src = path.read_text()
    hooks = [
        ("                def observe():", "                owned.attach(proc)\n                def observe():"),
        (
            "                    nonlocal pending",
            "                    nonlocal pending\n                    owned.poll()",
        ),
        (
            '    n=meta["steps"]; require',
            '    if owned.term_at is not None and proc.returncode in (-signal.SIGTERM,-signal.SIGKILL): return\n    n=meta["steps"]; require',
        ),
    ]
    for old, new in hooks:
        need(src.count(old) == 1, "Unknown normal foreground wait boundary")
        src = src.replace(old, new)
    return compile(src, str(path), "exec")


def guest(root, out):
    grant_path = root / "short-pressure-grant.json"
    need(grant_path.is_file() and not grant_path.is_symlink(), "No signed future 44-row engineering occurrence")
    grant = signed(json.loads(grant_path.read_bytes()))
    shape(grant, time.time())
    need(
        root == Path("/case")
        and Path("/proc/sys/kernel/random/boot_id").read_text().strip() == grant["new_boot"]
        and len(os.sched_getaffinity(0)) == 368,
        "Requires the dedicated enrolled 368-rank guest",
    )
    permit = read(root / "phase-permit.json", grant["phase_permit_sha256"])
    plan = read(root / "phase-plan.json", permit["phase_plan_sha256"])
    occ = read(root / "occurrence.json", permit["occurrence_sha256"])
    need(
        occ["boot_id"] == grant["new_boot"]
        and permit["issue_id"] == occ["issue_id"] == grant["new_issue"]
        and permit["mode"] == plan["phase"] == "short"
        and plan["steps"] == 44
        and plan["pressure_pa"] == 100000
        and plan["solver_sha256"] == ELF
        and plan["first"]["command"] == grant["native_argv"]
        and plan["input_sha256"]["Allrun"] == "c5523de0c1ed3b6048eb5cf9bbfeb7c2cfd0f76fe15cf253c1c49c596457df34"
        and 0 < permit["max_native_s"] <= grant["max_native_s"]
        and permit["latest_guest_finish_epoch"] <= grant["expires_epoch"],
        "Wrong issue, binary, rank command, duration or phase",
    )
    master = (root / "case/run.cfg").read_bytes()
    need(
        re.findall(rb"(?m)^OUTER_ITER\s*=\s*(\d+)\s*$", master) == [b"44"]
        and re.findall(rb"(?m)^RESTART_SOL\s*=\s*(\w+)\s*$", master) == [b"YES"],
        "wrong native deck budget or initialization",
    )
    original = root / "source-actual-master.cfg"
    need(sha(original) == grant["source_actual_master_sha256"], "actual source master missing or changed")
    full = original.read_bytes()
    cut, n = re.subn(rb"(?m)^(OUTER_ITER[ \t]*=[ \t]*)[0-9]+([ \t]*)(?=\r?$)", rb"\g<1>44\2", full)
    need(
        n == 1 and cut == master and re.search(rb"outlet,\s*STATIC_PRESSURE_1D,\s*100000(?:\.0*)?\s*,", master),
        "shortened deck must preserve the actual 100 kPa source configuration",
    )
    for name, pin in plan["input_sha256"].items():
        f = root / name
        need(
            not Path(name).is_absolute()
            and ".." not in Path(name).parts
            and f.is_file()
            and not f.is_symlink()
            and (not name.startswith("tools/") or sha(f) == pin),
            "missing or changed normal-phase input " + name,
        )
    pair = entering(
        root, grant, plan, occ, hash_now=False
    )  # Original guest hashes every full input before spawning MPI.
    need(not (root / "case/run.csv").exists(), "Old native history present")
    out.mkdir(exist_ok=False)
    control = Owned(
        root / "case",
        out,
        config(occ["issue_id"], "native-short-44", {k: v["sha256"] for k, v in pair["files"].items()}),
        pair,
        "native",
    )
    phase = root / "tools/phase.py"
    program = original_phase(phase, control)
    ns = {"__name__": "enrolled_stage35_short_phase", "__file__": str(phase), "owned": control}
    exec(program, ns)  # noqa: S102 - exact SHA-checked guest with three bounded hooks
    try:
        ns["go"]("short")
    except Exception:
        if control.proc is not None and control.proc.poll() is not None:
            control.close(False)
        raise
    return control.close(True)


def archived(name):
    if name in ("fine-first-miss", "fine-complete"):
        data = gzip.decompress((HERE / "public-stage35-pressure-window.csv.gz").read_bytes())
        need(hashlib.sha256(data).hexdigest() == FINE_HISTORY, "changed public warning fixture")
        return (
            data,
            "public-warning-44",
            SOURCE_ISSUE,
            {"status": "unavailable", "reason": "No returned checkpoint at source outer 8338."},
        )
    need(name == "healthy-complete", "Unknown fixed file fixture")
    source = read(
        HERE / "public-stage35-pressure-control.json",
        "f4dbdbc6ef303e85226f9928de5ecbfb402cc7c0d6b164b409277c043fc80b35",
    )
    data = gzip.decompress((HERE / "public-stage35-pressure-control.csv.gz").read_bytes())
    need(hashlib.sha256(data).hexdigest() == source["prefix_sha256"], "changed public healthy control")
    return data, "native-short-44", source["issue_sha256"], source


def fixture(name, out):
    data, window, issue, source = archived(name)
    out.mkdir(exist_ok=False)
    # Both transports enter Owned before the foreground child starts. Only the child producer differs.
    with tempfile.TemporaryDirectory(dir=out) as tmp:
        work = Path(tmp)
        stream = work / "input"
        stream.write_bytes(data)
        owner = Owned(work, out, config(issue, window, source.get("input_sha256")), source, "closed-file-producer")
        script = """import itertools,sys,time
with open(sys.argv[1],"rb") as s,open(sys.argv[2],"xb") as out:
    if sys.argv[3]=="fine-first-miss":
        out.writelines(itertools.islice(s,28));out.flush();time.sleep(5)
    out.write(s.read())
"""
        with subprocess.Popen(
            [sys.executable, "-IB", "-c", script, str(stream), str(work / "run.csv"), name], process_group=0
        ) as child:
            owner.attach(child)
            try:
                if name == "fine-first-miss":
                    latest = time.monotonic() + 3
                    while child.poll() is None:
                        need(time.monotonic() < latest, "file replay exceeded its deadline")
                        owner.poll()
                        time.sleep(0.002)
                else:
                    child.wait(timeout=2)  # Deliberately exercise the already-exited, all-bytes-arrived path.
                return owner.close(True)
            finally:
                if child.poll() is None:
                    owner.signal(signal.SIGKILL)
                    child.wait(timeout=1)


def retain_fields(src, fields_pin, occurrence_pin, dest):
    # An output candidate has no authority. The subsequent independent, signed issue binds both source records.
    origin = read(src / "final-volumes.json", fields_pin)
    occ = read(src / "occurrence.json", occurrence_pin)
    need(
        origin["rows"] == 8339
        and origin["issue_id"] == occ["issue_id"]
        and origin["boot_id"] == occ["boot_id"]
        and bool(occ["vm_uuid"])
        and set(origin["files"]) == {"restart_0.dat", "restart_1.dat"},
        "Need one completed two-zone checkpoint immediately before the fixed window",
    )
    need(not dest.exists() and not dest.is_symlink() and dest.parent.is_dir(), "Requires a new custody destination")
    for i, size in enumerate(FINE_SIZES):
        path = src / "case" / f"restart_{i}.dat"
        stamp = origin["files"][path.name]
        need(
            path.is_file() and path.resolve() == path and path.stat().st_size == stamp["bytes"] == size,
            "Missing or wrong-size complete entering field",
        )
    need(
        shutil.disk_usage(dest.parent).free > sum(FINE_SIZES), "Insufficient capacity to preserve both complete fields"
    )
    with tempfile.TemporaryDirectory(dir=dest.parent) as tmp:
        t = Path(tmp)
        for i in (0, 1):
            name = f"restart_{i}.dat"
            target = t / f"initial_{i}.dat"
            shutil.copyfile(src / "case" / name, target)
            stamp = origin["files"][name]
            need(
                target.stat().st_size == stamp["bytes"] and sha(target) == stamp["sha256"],
                "Changed native field during capture",
            )
            target.chmod(0o444)
        for source, name, pin in [
            ("final-volumes.json", "source-final-volumes.json", fields_pin),
            ("occurrence.json", "source-occurrence.json", occurrence_pin),
        ]:
            shutil.copyfile(src / source, t / name)
            read(t / name, pin)
        record = {
            "status": "preserved_source_pair_pending_independent_issue",
            "source_issue": occ["issue_id"],
            "source_boot": occ["boot_id"],
            "source_vm": occ["vm_uuid"],
            "completed_outer": 8338,
            "fields_sha256": fields_pin,
            "occurrence_sha256": occurrence_pin,
            "files": origin["files"],
            "ordinary_or_formal_credit": False,
            "provider_operations": 0,
        }
        OBS["save"](t / "custody.json", record)
        dest.mkdir(exist_ok=False)
        # Publish the custody receipt only once both verified files and their sources are in place.
        for path in sorted(t.iterdir(), key=lambda p: p.name == "custody.json"):
            path.rename(dest / path.name)
    return 0, record


def main(argv):
    p = argparse.ArgumentParser(description=__doc__, allow_abbrev=False)
    sub = p.add_subparsers(dest="mode", required=True)
    f = sub.add_parser("replay")
    f.add_argument("case", choices=("fine-first-miss", "fine-complete", "healthy-complete"))
    f.add_argument("--out", type=Path, required=True)
    c = sub.add_parser(
        "retain-entering", help="Preserve both already-completed source volumes and their common receipt"
    )
    c.add_argument("--source", type=Path, required=True)
    c.add_argument("--fields-sha256", required=True)
    c.add_argument("--occurrence-sha256", required=True)
    c.add_argument("--out", type=Path, required=True)
    sub.add_parser("native", help="Guest only, in an already authorized dedicated /case container")
    args = p.parse_args(argv)
    try:
        if args.mode == "replay":
            code, result = fixture(args.case, args.out.resolve())
        elif args.mode == "retain-entering":
            code, result = retain_fields(
                args.source.resolve(), args.fields_sha256, args.occurrence_sha256, args.out.resolve()
            )
        else:
            code, result = guest(Path("/case"), Path("/case/short-pressure-result"))
    except (OSError, KeyError, ValueError, TypeError, subprocess.SubprocessError, ImportError) as exc:
        code, result = (
            2,
            {
                "entry_status": "diagnostic_refused",
                "reason": str(exc),
                "ordinary_or_formal_credit": False,
                "provider_operations": 0,
            },
        )
    print(json.dumps(result, indent=2, allow_nan=False))
    return code


if __name__ == "__main__":
    raise SystemExit(main(sys.argv[1:]))
