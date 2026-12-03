"""Explicit M9 full machine validation. The ordinary SU2 dispatcher presents each prepared wave."""

import argparse
import hashlib
import json
import math
import os
import re
import shlex
import stat
import subprocess
import sys
import tempfile
import time
from pathlib import Path

HERE = Path(__file__).resolve().parent
ROOT = HERE.parents[2]
sys.path[:0] = [str(HERE), str(ROOT / "src")]
import campaign_qualification as gate

from opencad.schemas import OperatingCase, Simulation
from opencad.sim import remote, runtime, su2
from opencad.truth import __main__ as truth_cli
from opencad.truth import machine as truth_machine

MACHINES = {
    "ls-89": ("cascadeRans", "cascade", {"MUR43", "MUR47", "MUR235"}),
    "rotor-37": ("rotorRans", "rotor", {"choke", "peak", "nearstall"}),
}
FLOW_CONTROLS = {
    "rotor-37": {"steady-restart-pair", "moving-wall-step", "hub-inlet", "matched-thermal"},
    "ls-89": {"blade-mach-ladder", "mean-heat-ladder", "pressure-load"},
}
PUBLIC_FREEZE = HERE.parents[3] / "cfd" / "method-freeze.json"


def encoded(data):
    return json.dumps(data, sort_keys=True, separators=(",", ":"), allow_nan=False).encode()


def fingerprint(data):
    return hashlib.sha256(encoded(data)).hexdigest()


def simulation_identity(sim, cases):
    gate.require(
        isinstance(sim, Simulation)
        and set(sim.cases) == set(cases)
        and all(isinstance(c, OperatingCase) and c.id == name for name, c in cases.items()),
        "Expected the ordinary simulation and its exact typed operating cases",
    )
    # Same canonical object as order 111's method-freeze simulation_identity.
    return fingerprint(
        {
            "simulation": sim.model_dump(mode="json", exclude={"description"}),
            "operating_cases": [c.model_dump(mode="json") for c in cases.values()],
        }
    )


def inlet_profile(deck):
    # SU2 reads option values after stripping comments. Active single-row profiles must live in the guest case.
    options = {}
    for line in deck.splitlines():
        name, sep, value = line.split("%", 1)[0].partition("=")
        if sep and name.strip() in {"SPECIFIED_INLET_PROFILE", "INLET_FILENAME"}:
            gate.require(name.strip() not in options, f"Ambiguous native option: {name.strip()}")
            options[name.strip()] = value.strip()
    if options.get("SPECIFIED_INLET_PROFILE", "NO") == "NO":
        return None
    name = options.get("INLET_FILENAME", "")
    gate.require(
        options["SPECIFIED_INLET_PROFILE"] == "YES"
        and re.fullmatch(r"[A-Za-z0-9_.-]+", name)
        and name not in (".", ".."),
        "Unsupported or missing specified inlet profile",
    )
    return name


def platform_name(value):
    if isinstance(value, dict):
        value = f"{value['os']}/{value['architecture']}"
    gate.require(value in ("linux/amd64", "linux/arm64"), "Unknown or unobserved solver image platform")
    return value


def local_image(image, rt):
    """Read the actual local image store; the ordinary runner does not select an explicit platform."""
    gate.require(rt in runtime.RUNTIMES, "Unsupported local runtime")
    try:
        info = subprocess.run([rt, "image", "inspect", image], capture_output=True, timeout=15, check=True)
    except subprocess.SubprocessError as exc:
        raise ValueError(f"Could not identify the local {rt} solver image") from exc
    return inspected_image(json.loads(info.stdout), rt)


def inspected_image(info, rt):
    if isinstance(info, list):
        gate.require(len(info) == 1, "Expected one inspected local solver image")
        info = info[0]
    if rt == "container":
        variants = info["variants"]
        gate.require(len(variants) == 1, "Unspecified local platform on a multi-variant Apple image")
        architecture = platform_name(variants[0]["platform"])
        gate.require(platform_name(variants[0]["config"]) == architecture, "Inconsistent Apple image platform")
        selected = gate.digest(variants[0]["digest"].removeprefix("sha256:"))
        digest = gate.digest(info["id"].removeprefix("sha256:"))
        gate.require(
            info["configuration"]["descriptor"]["digest"] == "sha256:" + digest, "Inconsistent Apple image index"
        )
    else:
        # Docker's immutable config ID is available for local builds without any repository digest.
        architecture = platform_name({"os": info["Os"], "architecture": info["Architecture"]})
        gate.require(
            os.environ.get("DOCKER_DEFAULT_PLATFORM", architecture) == architecture,
            "The default Docker run platform differs from the inspected image",
        )
        digest = selected = gate.digest(info["Id"].removeprefix("sha256:"))
    return digest, architecture, selected


def identity(method=None):
    freeze = json.loads((method or PUBLIC_FREEZE).read_bytes())
    fields = {k: freeze[k] for k in ("schema", "files", "identities")}
    gate.require(fingerprint(fields) == freeze["freeze_sha256"], "Published method freeze does not recompute")
    paths = [Path(m.__file__).resolve() for m in (su2, remote, runtime, gate, truth_cli, truth_machine)] + [
        Path(__file__).resolve()
    ]
    return freeze["freeze_sha256"], fingerprint({p.relative_to(ROOT).as_posix(): gate.sha(p) for p in paths})


class Rejected(SystemExit):
    """Propagate an explicit campaign refusal through the generic assembly's solver-error recovery."""

    def __init__(self, code, reason):
        super().__init__(code)
        self.reason = reason


def screen(release, requested=None):
    code, report = gate.assess(release, requested=requested)
    if code or not report["campaign_short_gate_passed"]:
        raise Rejected(code or 2, report)
    return report


class WaveAdmission:
    def __init__(self, case, release, directory, wait, method=None):
        self.case, self.release, self.directory, self.wait = case, release, directory.resolve(), wait
        self.method = (method or PUBLIC_FREEZE).resolve(strict=True)
        self.cache = {}
        self.freeze, self.producer = identity(self.method)

    def validate_owner(self):
        release_path, review_path, review_pin, _ = gate.authority(self.release)
        edition = gate.json_record(release_path, self.release)["machines"][self.case]
        machine = edition["production"]
        gate.require(self.freeze == machine["freeze_sha256"], "Qualified machine freeze differs from the checkout")
        observed = gate.json_record(review_path, review_pin)["machines"][self.case]
        if self.case == "rotor-37":
            writer = edition["controls"]["first-write"]["repair"]["origins"]
            self.writer_solvers = {machine["components"][source["component"]] for source in writer.values()}
        self.profiles = []
        self.admitted_levels = []
        for profile in machine["issue_profiles"]:
            if profile["producer_sha256"] != self.producer:
                continue
            witness = profile["native_image"]
            control, origin = witness["control"], witness["origin"]
            # A source observer, remapped initial field or historical reference is not the deployed gas solver.
            gate.require(
                control in FLOW_CONTROLS[self.case] and not origin.endswith("/reference"),
                "Expected a candidate native flow return for the deployed image",
            )
            arm = edition["controls"][control]["repair"]["origins"][origin]
            refs = observed[control]["repair"]["origins"][origin]
            gate.require(
                witness["record"] in ("issue", "return"), "Expected native issue or return image identity"
            )
            ref = refs[witness["record"]]
            receipt = gate.json_record(review_path.parent / ref["path"], ref["sha256"])
            raw = gate.value_at(receipt, witness["field"])
            platform = platform_name(gate.value_at(receipt, witness["platform_field"]))
            gate.require(isinstance(raw, str), "Native image witness must name an immutable image")
            image = gate.digest(raw.rsplit("sha256:", 1)[-1])
            # screen() already authenticated the issue->return chain and observed program against this component.
            self.profiles.append((profile, image, platform, machine["components"][arm["component"]]))
        gate.require(self.profiles, "No qualified native-image profile for this M9 owner and ordinary driver")
        self.verify_freeze()

    def verify_freeze(self):
        frozen = json.loads(self.method.read_bytes())
        self.method_identities = frozen["identities"]
        gate.require(
            frozen["files"]
            and all(not Path(name).is_absolute() and ".." not in Path(name).parts for name in frozen["files"]),
            "Method freeze needs checkout-relative source identities",
        )
        for name, expected in frozen["files"].items():
            gate.require(
                self.file_digest((ROOT / name).resolve(strict=True)) == expected,
                f"Method freeze input changed: {name}",
            )

    def file_digest(self, path):
        # Reuse a digest only for the same inode, contents version and size within this foreground invocation.
        def identity(st):
            return tuple(getattr(st, k) for k in ("st_dev", "st_ino", "st_size", "st_mtime_ns", "st_ctime_ns"))

        fd = os.open(path, os.O_RDONLY | os.O_NONBLOCK | os.O_NOFOLLOW)
        with os.fdopen(fd, "rb") as f:
            st = os.fstat(f.fileno())
            gate.require(stat.S_ISREG(st.st_mode), f"Nonregular native input: {path}")
            version = identity(st)
            if version not in self.cache:
                self.cache[version] = hashlib.file_digest(f, "sha256").hexdigest()
            gate.require(
                version == identity(os.fstat(f.fileno())) == identity(path.stat()),
                f"Native input changed while hashing: {path}",
            )
            return self.cache[version]

    def inventory(self, directory):
        files = {}
        for item in sorted(directory.rglob("*")):
            relative = item.relative_to(directory).as_posix()
            if item.is_symlink():
                link = os.readlink(item)
                target = item.resolve(strict=True)
                gate.require(
                    not os.path.isabs(link) and target.is_relative_to(directory) and target.is_file(),
                    f"Native link cannot be reproduced inside /case: {relative}",
                )
                files[relative] = {"link": link, "sha256": self.file_digest(target)}
            elif not item.is_dir():
                files[relative] = {"sha256": self.file_digest(item)}
        gate.require({"mesh.su2", "cases.json", "drive.py", "Allrun"} <= files.keys(), "Incomplete native level")
        return files

    def descriptor(self, sim, simulation_sha, level, job, rt, hosts):
        directory = level["dir"].resolve(strict=True)
        gate.require(
            job["case_dir"].resolve(strict=True) == directory and not self.directory.is_relative_to(directory),
            "Campaign receipts must be outside the actual guest directory",
        )
        files = self.inventory(directory)
        cases = json.loads((directory / "cases.json").read_bytes())["cases"]
        plan = level["cases"]
        expected = [{k: v for k, v in c.items() if k not in ("id", "key", "start")} for c in plan]
        gate.require(
            cases == expected and [c["dir"] for c in cases if c["run"]] == job["monitor"]["cases"],
            "Guest case roster differs from prepared job",
        )
        gate.require(
            {c["dir"] for c in cases} == MACHINES[self.case][2] and len(cases) == len(MACHINES[self.case][2]),
            "Incomplete or duplicated public campaign case roster",
        )
        for c in cases:
            gate.require(
                all(c["dir"] + "/" + n in files for n in ("case.cfg", "warm.cfg")), "Missing native case deck"
            )
            for deck in ("case.cfg", "warm.cfg", "final.cfg"):
                path = directory / c["dir"] / deck
                if path.is_file():
                    profile = inlet_profile(path.read_text())
                    if profile:
                        gate.require(
                            c["dir"] + "/" + profile in files and (path.parent / profile).stat().st_size,
                            f"Missing active prescribed inlet in {c['dir']}/{deck}: {profile}",
                        )
        image = job["image"]
        if hosts:
            specs = remote.parse_specs(hosts)
            gate.require(
                rt == "remote" and specs and all(h.size == "Standard_HB368rs_v5" for h in specs),
                "Expected the ordinary HB368 Azure runtime",
            )
            image_sha = gate.digest(image.partition("@sha256:")[2])
            platform = "linux/amd64"
            selected = None  # A local owner cannot inspect an AMD64 child manifest on an unprovisioned remote.
        else:
            image_sha, platform, selected = local_image(image, rt)
        solvers = {
            component for _, digest, arch, component in self.profiles if (digest, arch) == (image_sha, platform)
        }
        gate.require(
            len(solvers) == 1, "Actual image lacks an unambiguous issued and observed short solver identity"
        )
        solver = solvers.pop()
        if self.case == "rotor-37" and hosts and level["level"].label == "0.512":
            gate.require(
                self.writer_solvers == {solver},
                "Fourth-grid first-write observations used a different solver from the prepared image",
            )
        frozen = self.method_identities
        if (frozen.get("edition_type") == "case-scoped prospective execution and score"
                and frozen.get("scope", {}).get("case") == "rotor-37"):
            route = frozen["route"]
            gate.require(
                frozen["scope"] == {
                    "case": self.case, "simulation": sim.id, "arm": "supplied-cad", "backend": "build123d",
                }
                and rt == "remote"
                and hosts
                and all(str(host) == route["provider"] for host in remote.parse_specs(hosts))
                and route["ranks"] == remote.AZURE_CORES
                and job["cpus"] in (None, route["ranks"], str(route["ranks"]))
                and route["argv"] == job["argv"]
                and gate.digest(route["image"].partition("@sha256:")[2]) == image_sha,
                "Prepared job differs from the case-scoped method's frozen execution route",
            )
            gate.require(
                level["level"].label in frozen["mesh_sequence"]
                and [case["dir"] for case in cases] == frozen["ordered_cases"],
                "Prepared grid or operating-case order differs from the case-scoped method",
            )
        controls = {key: value for key, value in job.items() if key not in ("case_dir", "log")}
        return {
            "schema": "opengrid.m9-ordinary-level/1",
            "case": self.case,
            "simulation": sim.id,
            "level": level["level"].label,
            "freeze_sha256": self.freeze,
            "producer_sha256": self.producer,
            "simulation_sha256": simulation_sha,
            "runtime": rt,
            "remote": hosts,
            "image_sha256": image_sha,
            "platform": platform,
            "local_selected_image_sha256": selected,
            "solver_component_sha256": solver,
            "controls": controls,
            "solve_keys": {c["dir"]: c["key"] for c in plan},
            "files": files,
        }

    def publish(self, doc):
        data = encoded(doc)
        pin = hashlib.sha256(data).hexdigest()
        path = self.directory / (pin + ".json")
        # A concurrent coordinator must never see a partially written digest-named document.
        with tempfile.NamedTemporaryFile(dir=self.directory, prefix=".preparing-") as staged:
            staged.write(data)
            staged.flush()
            try:
                os.link(staged.name, path)
            except FileExistsError:
                gate.require(path.read_bytes() == data, "Previously written prepared issue differs")
        return path, pin

    def covered(self, pins):
        _, review_path, review_pin, later = gate.authority(self.release)
        observed = gate.json_record(review_path, review_pin).get("ordinary_issues", {}).get(self.case, {})
        return all(
            {p for p in (observed.get(pin), later.get((self.case, pin))) if p is not None} == {self.producer}
            for pin in pins
        )

    def __call__(self, name, sim, cases, wave, jobs, rt, hosts):
        try:
            self.check(name, sim, cases, wave, jobs, rt, hosts)
        except (ValueError, KeyError, OSError, TypeError, AttributeError, IndexError, RuntimeError) as exc:
            raise Rejected(2, str(exc)) from exc

    def check(self, name, sim, cases, wave, jobs, rt, hosts):
        sid, passage, opcases = MACHINES[self.case]
        gate.require(isinstance(sim, Simulation), "Expected the typed ordinary Simulation")
        gate.require(
            (name, sim.id, sim.solver) == (self.case, sid, "su2")
            and sim.settings.get("passage", "cascade") == passage
            and sim.physics == "cfd_compressible"
            and set(sim.cases) == opcases
            and len(sim.cases) == len(opcases),
            "Unexpected M9 machine or operating cases",
        )
        gate.require(
            wave and len(wave) == len(jobs) and len({p["level"].label for p in wave}) == len(wave),
            "Duplicate or missing M9 native level",
        )

        def documents():
            simulation_sha = simulation_identity(sim, cases)
            return [self.descriptor(sim, simulation_sha, p, j, rt, hosts) for p, j in zip(wave, jobs, strict=True)]

        requested_levels = {lv.label for lv in sim.levels()}
        gate.require(
            all(
                p["level"].label in requested_levels
                and j["monitor"]["level"] == p["level"].label
                and j["monitor"]["simulation"] == sim.id
                for p, j in zip(wave, jobs, strict=True)
            ),
            "Native level or job monitor differs from the qualified simulation",
        )
        original = documents()
        # A generic profile may authorize other issuers. This owner requires the actual simulation and
        # runtime image together in a single independently reviewed machine profile.
        for doc in original:
            required = {((name,), doc[name]) for name in ("simulation_sha256", "image_sha256")}
            gate.require(
                any(
                    required <= {(tuple(f["field"]), f["sha256"]) for f in p["fields"] if len(f["field"]) == 1}
                    for p, image, arch, _ in self.profiles
                    if (image, arch) == (doc["image_sha256"], doc["platform"]) and gate.profile_matches(p, doc)
                ),
                "The qualified machine profile does not bind this simulation and native image together",
            )
        records = [self.publish(doc) for doc in original]
        for (path, pin), doc in zip(records, original, strict=True):
            print(f"M9 prepared {name} level {doc['level']} {pin} {path}", flush=True)
        deadline = time.monotonic() + self.wait
        while not self.covered([pin for _, pin in records]):
            remaining = deadline - time.monotonic()
            if remaining <= 0:
                raise Rejected(
                    2, "Missing independent issue enrollment for the prepared M9 wave; no job submitted"
                )
            time.sleep(min(2, remaining))
        # Reuse the ordinary authority and all its physical controls; verify every planned job before the first submission.
        for path, pin in records:
            screen(self.release, (self.case, self.freeze, self.producer, path, pin))
        self.verify_freeze()
        gate.require(
            identity(self.method) == (self.freeze, self.producer) and documents() == original,
            "A prepared job or producer changed after enrollment; no job submitted",
        )
        self.admitted_levels.extend(pin for _, pin in records)


def launch(case, release, directory, wait, continuation, method=None):
    screen(release)
    checker = WaveAdmission(case, release, directory, wait, method)
    checker.validate_owner()
    checker.directory.mkdir(parents=True, exist_ok=True)
    token = su2.M9_WAVE_ADMISSION.set(checker)
    try:
        resume = shlex.join(
            [
                sys.executable,
                "-IB",
                str(Path(__file__).resolve()),
                "run",
                case,
                "--release-sha256",
                release,
                "--method-freeze",
                str(checker.method),
                "--receipts",
                str(checker.directory),
                "--wait-seconds",
                str(wait),
                "--continue",
            ]
        )
        result = truth_cli.main(
            [
                "run",
                case,
                "--arm",
                "supplied-cad",
                "--backend",
                "build123d",
                *(["--continue"] if continuation else []),
            ],
            machine_continue=resume,
        )
        print(
            json.dumps(
                {
                    "campaign_release_sha256": release,
                    "admitted_native_issues": checker.admitted_levels,
                    "truth_exit_code": result,
                }
            ),
            flush=True,
        )
        return result
    finally:
        su2.M9_WAVE_ADMISSION.reset(token)


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__)
    sub = parser.add_subparsers(dest="action", required=True)
    info = sub.add_parser("identity", help="Show the selected method freeze and actual producer digest")
    info.add_argument(
        "--machine", choices=MACHINES, help="Also identify the actual typed simulation and its operating cases"
    )
    p = sub.add_parser("run", help="Run a full LS-89 or Rotor 37 validation through the ordinary truth driver")
    p.add_argument("case", choices=MACHINES)
    p.add_argument("--release-sha256", required=True)
    p.add_argument("--receipts", type=Path, required=True)
    p.add_argument(
        "--wait-seconds",
        type=float,
        default=0,
        help="Maximum foreground wait per wave for independently collected issue digests",
    )
    p.add_argument("--continue", action="store_true", dest="continuation")
    for command in (info, p):
        command.add_argument(
            "--method-freeze",
            type=Path,
            help="Separately enrolled candidate freeze (defaults to cfd/method-freeze.json)",
        )
    a = parser.parse_args(argv)
    try:
        if a.action == "identity":
            f, p = identity(a.method_freeze)
            record = {"freeze_sha256": f, "producer_sha256": p}
            if a.machine:
                from opencad.contract import load_assembly

                contract = load_assembly(ROOT / "designs" / a.machine)
                sid = MACHINES[a.machine][0]
                sim = next((sim for sim in contract.simulations if sim.id == sid), None)
                record["simulation_sha256"] = simulation_identity(sim, {c.id: c for c in contract.operating_cases})
            print(json.dumps(record))
            return 0
        gate.require(math.isfinite(a.wait_seconds) and a.wait_seconds >= 0, "Invalid enrollment wait duration")
        return launch(a.case, a.release_sha256, a.receipts, a.wait_seconds, a.continuation, a.method_freeze)
    except Rejected as exc:
        print(json.dumps({"m9_admitted": False, "reason": exc.reason}, sort_keys=True), file=sys.stderr)
        return exc.code
    except (KeyError, ValueError, TypeError, AttributeError, IndexError, OSError, RuntimeError) as exc:
        print(json.dumps({"m9_admitted": False, "reason": str(exc)}), file=sys.stderr)
        return 2


if __name__ == "__main__":
    raise SystemExit(main())
